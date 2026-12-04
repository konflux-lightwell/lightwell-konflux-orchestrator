"""Each ``FakeCluster`` verb produces what the real client reads as the intended state.

These check the fake against the orchestrator's own parsing (``KubeClient``), not just against the API
server: a verb that stored an object the client misreads would make every scenario built on it meaningless.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
import requests

from import_orchestrator.clients import KubeClient
from import_orchestrator.constants import FINGERPRINT_LABEL

from .cluster import APPLICATION_LABEL, FakeCluster, SnapshotTestOutcome


@pytest.mark.parametrize(
    ("succeeded", "expected"),
    [(True, "True"), (False, "False"), (None, None)],
    ids=["succeeded", "failed", "no-status-yet"],
)
def test_pipelinerun_status(
    kube: KubeClient, cluster: FakeCluster, succeeded: bool | None, expected: str | None
) -> None:
    name = cluster.pipelinerun(succeeded=succeeded)

    status = kube.get_pipelinerun_status(name)

    assert (status.status if status else None) == expected


def test_snapshot_is_found_by_its_pipelinerun_and_carries_the_application(
    kube: KubeClient, cluster: FakeCluster
) -> None:
    run = cluster.pipelinerun(succeeded=True)

    snapshot = cluster.snapshot_for(run)

    assert kube.find_snapshot_by_pipelinerun(run) == snapshot
    assert kube.get_snapshot_application(snapshot) == cluster.application


def test_snapshot_takes_the_application_of_its_pipelinerun(kube: KubeClient, cluster: FakeCluster) -> None:
    run = cluster.pipelinerun(succeeded=True, labels={APPLICATION_LABEL: "other-app"})

    snapshot = cluster.snapshot_for(run)

    assert kube.get_snapshot_application(snapshot) == "other-app"
    cluster.has_release_plan("default-app-plan")  # the cluster's default application: must not match
    other_plan = cluster.has_release_plan("other-app-plan", application="other-app")
    assert kube.find_release_plan_for_snapshot(snapshot) == other_plan


def test_snapshot_inherits_the_request_fingerprint_from_its_pipelinerun(kube: KubeClient, cluster: FakeCluster) -> None:
    run = cluster.pipelinerun(succeeded=True, labels={FINGERPRINT_LABEL: "abc123"})

    snapshot = cluster.snapshot_for(run)

    assert kube.get_snapshot_fingerprint(snapshot) == "abc123"


@pytest.mark.parametrize("outcome", ["passed", "failed", "pending", "none"])
def test_snapshot_test_outcome_is_read_back_unchanged(
    kube: KubeClient, cluster: FakeCluster, outcome: SnapshotTestOutcome
) -> None:
    snapshot = cluster.snapshot_for(cluster.pipelinerun(succeeded=True), tests=outcome)

    assert kube.get_snapshot_test_status(snapshot) == outcome


def test_release_plan_is_resolved_for_the_snapshots_application(kube: KubeClient, cluster: FakeCluster) -> None:
    snapshot = cluster.snapshot_for(cluster.pipelinerun(succeeded=True))
    plan = cluster.has_release_plan("stage-plan")

    assert kube.find_release_plan_for_snapshot(snapshot) == plan


def test_operator_driven_release_plan_is_not_resolved_automatically(kube: KubeClient, cluster: FakeCluster) -> None:
    snapshot = cluster.snapshot_for(cluster.pipelinerun(succeeded=True))
    cluster.has_release_plan("prod-plan", auto_release=False)

    assert kube.find_release_plan_for_snapshot(snapshot) is None


def test_release_status_follows_the_verbs(kube: KubeClient, cluster: FakeCluster) -> None:
    snapshot = cluster.snapshot_for(cluster.pipelinerun(succeeded=True))
    plan = cluster.has_release_plan()
    release = kube.create_release(snapshot, plan, "it-release-")
    assert release

    assert kube.get_release_status(release) == "Unknown"  # no controller has touched it
    cluster.progress_release(release)
    assert kube.get_release_status(release) == "Unknown"  # Progressing is not a failure
    cluster.complete_release(release)
    assert kube.get_release_status(release) == "True"
    cluster.fail_release(release, message="registry unreachable")
    assert kube.get_release_status(release) == "False"
    assert "registry unreachable" in (kube.get_release_failure_detail(release) or "")


def test_pruned_objects_are_gone_for_the_client(kube: KubeClient, cluster: FakeCluster) -> None:
    run = cluster.pipelinerun(succeeded=True)
    snapshot = cluster.snapshot_for(run)
    release = kube.create_release(snapshot, cluster.has_release_plan(), "it-release-")
    assert release

    cluster.prune_release(release)
    cluster.prune_snapshot(snapshot)
    cluster.prune_pipelinerun(run)

    assert kube.get_release_status(release) is None
    assert kube.get_snapshot(snapshot) is None
    assert kube.find_snapshot_by_pipelinerun(run) is None
    assert kube.get_pipelinerun_status(run) is None


# -- the HTTP layer (no cluster needed) -------------------------------------------------------------------


def _response(status: int, body: dict[str, Any], headers: dict[str, str] | None = None) -> requests.Response:
    resp = requests.Response()
    resp.status_code = status
    resp._content = json.dumps(body).encode()
    resp.headers.update(headers or {})
    return resp


def test_transient_throttling_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter([_response(429, {}, {"Retry-After": "1"}), _response(503, {}), _response(200, {"items": [1]})])
    sleeps: list[float] = []
    monkeypatch.setattr(requests, "request", lambda *a, **kw: next(answers))
    monkeypatch.setattr("tests.integration.harness.cluster.time.sleep", sleeps.append)

    items = FakeCluster("http://api", "ns").pipelineruns()

    assert items == [1]
    assert sleeps == [1.0, 0.5]  # honours Retry-After, falls back to a short delay


def test_http_errors_include_the_response_body(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(requests, "request", lambda *a, **kw: _response(404, {"message": "no such thing"}))

    with pytest.raises(requests.HTTPError, match="no such thing"):
        FakeCluster("http://api", "ns").pipelineruns()
