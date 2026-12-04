"""The ``orchestrate`` wrapper fails loudly instead of hanging, keeps every request on the test cluster, and
reports what the command printed and stored."""

from __future__ import annotations

import pytest

from import_orchestrator import clusters
from import_orchestrator.ecosystems import ECOSYSTEMS
from import_orchestrator.models import Phase, PhaseStatus

from .behavior import FAILS, STALLS
from .cluster import FakeCluster
from .orchestrate import LeakedRequestError

RUN = ["python", "run", "ntplib==0.4.0", "--target", "REMEDIATED"]


def test_a_loop_that_never_ends_fails_with_a_timeout(cluster: FakeCluster, orchestrate) -> None:
    cluster.behaves(pipelinerun=STALLS)  # the build never finishes

    with pytest.raises(TimeoutError, match="stuck loop"):
        orchestrate(*RUN, timeout=2)


def test_a_dead_fake_platform_fails_the_run_with_its_real_error(
    cluster: FakeCluster, orchestrate, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> list[dict]:
        raise RuntimeError("reactor exploded")

    monkeypatch.setattr(cluster, "pipelineruns", broken)
    cluster.behaves()

    with pytest.raises(RuntimeError, match="reactor exploded"):
        orchestrate(*RUN, timeout=10)


def test_a_failed_run_still_reports_through_the_same_channels(cluster: FakeCluster, orchestrate) -> None:
    cluster.behaves(pipelinerun=FAILS)

    outcome = orchestrate(*RUN, "--max-retries", "0")

    assert outcome.exit_code == 1
    assert outcome.payload["pipelinerun_name"]  # a build really was submitted, and then failed
    assert outcome.payload["status"] == "failed"  # stdout carries only the JSON result...
    assert "Failed" in outcome.stderr  # ...and progress goes to stderr
    assert outcome.phases == {Phase.INTAKE: PhaseStatus.FAILED}


@pytest.mark.parametrize("name", list(clusters.CLUSTERS))
def test_every_cluster_is_the_test_cluster(
    cluster_api: str, namespace: str, orchestrate, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    assert clusters.cluster_endpoints(name).api == cluster_api
    assert clusters.cluster_endpoints(name).archive_api == ""
    for ecosystem in ECOSYSTEMS:
        if name in ecosystem.clusters:
            assert ecosystem(name).namespace == namespace

    monkeypatch.delenv("KONFLUX_TOKEN")  # some clusters resolve differently without a token
    assert clusters.cluster_endpoints(name).api == cluster_api


def test_a_request_to_a_real_cluster_fails_the_run(
    cluster: FakeCluster, orchestrate, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(clusters.CLUSTERS, clusters.DEFAULT_CLUSTER, clusters.STONE_PROD_P01)  # one we missed
    cluster.behaves()

    with pytest.raises(LeakedRequestError, match="api.stone-prod-p01"):
        orchestrate(*RUN, timeout=10)
