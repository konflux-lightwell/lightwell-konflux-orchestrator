"""A Request whose every step succeeds runs from build to release through the real command line.

| scenario                  | platform                | expected                                     |
|---------------------------|-------------------------|----------------------------------------------|
| a_request_runs_to_release | every step succeeds     | all four phases succeed, then it is pruned   |
"""

from __future__ import annotations

from import_orchestrator.constants import FINGERPRINT_LABEL
from import_orchestrator.ecosystems.python.ecosystem import PythonEcosystem
from import_orchestrator.models import Fingerprint, Phase, PhaseStatus, RequestState

from ..harness.cluster import APPLICATION_LABEL

TARGET = "REMEDIATED"
APPLICATION = PythonEcosystem().targets[TARGET].application  # on the default cluster
RUN = ["python", "run", "ntplib==0.4.0", "--target", TARGET]  # the Request, exactly as a user types it


def test_a_request_runs_to_release(cluster, orchestrate):
    """
    Given a platform where every step succeeds and the application has a release plan
    When the Request is run
    Then the build, snapshot, integration tests and release all succeed
    And the Release and Snapshot are pruned, while the build is left to the platform's own pruner
    """
    cluster.has_release_plan("stage-plan", application=APPLICATION)
    cluster.behaves()

    outcome = orchestrate(*RUN)

    assert outcome.exit_code == 0
    assert outcome.payload["status"] == RequestState.SUCCESS.value
    assert outcome.phases == {
        Phase.INTAKE: PhaseStatus.SUCCESS,
        Phase.SNAPSHOT: PhaseStatus.SUCCESS,
        Phase.INTEGRATION_TESTS: PhaseStatus.SUCCESS,
        Phase.RELEASE: PhaseStatus.SUCCESS,
    }

    # The build the orchestrator submitted is the ecosystem's real one, for the Request asked for.
    (build,) = cluster.pipelineruns()
    fingerprint = Fingerprint.from_request(outcome.request).hash()
    assert build["metadata"]["labels"][FINGERPRINT_LABEL] == fingerprint
    assert build["metadata"]["labels"][APPLICATION_LABEL] == APPLICATION
    assert {"name": "PACKAGE", "value": "ntplib"} in build["spec"]["params"]
    assert {"name": "VERSION", "value": "0.4.0"} in build["spec"]["params"]
    assert build["spec"]["pipelineSpec"]["tasks"]  # the real pipeline definition, not a stand-in
    assert outcome.payload["pipelinerun_name"] == build["metadata"]["name"]

    # The Release targets the Snapshot that was found and the application's release plan.
    (release,) = cluster.releases_seen
    assert release["spec"]["releasePlan"] == "stage-plan"
    assert release["spec"]["snapshot"] == outcome.payload["snapshot_name"]
    assert release["metadata"]["labels"][FINGERPRINT_LABEL] == fingerprint
    assert outcome.payload["release_name"] == release["metadata"]["name"]

    # Once the Request is done, its Release and Snapshot are removed to free quota.
    assert cluster.releases() == []
    assert cluster.snapshots() == []
    assert outcome.request.pruned_at is not None
