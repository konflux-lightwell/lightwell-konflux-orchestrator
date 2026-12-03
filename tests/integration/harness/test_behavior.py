"""The reactor applies the declared platform behavior, leaves seeded state alone, and fails loudly if it dies."""

from __future__ import annotations

import pytest

from import_orchestrator.clients import KubeClient

from .behavior import FAILS, STALLS, SUCCEEDS, Snapshot, Verdict
from .cluster import FakeCluster, SnapshotTestOutcome
from .wait import wait_for


def _run_status(kube: KubeClient, name: str) -> str | None:
    status = kube.get_pipelinerun_status(name)
    return status.status if status else None


@pytest.mark.parametrize(
    ("verdict", "expected"), [(SUCCEEDS, "True"), (FAILS, "False"), (STALLS, "Unknown")], ids=lambda v: str(v)
)
def test_pipelinerun_verdict(kube: KubeClient, cluster: FakeCluster, verdict: Verdict, expected: str) -> None:
    cluster.behaves(pipelinerun=verdict)

    run = cluster.pipelinerun()

    wait_for(lambda: _run_status(kube, run) == expected)


@pytest.mark.parametrize("outcome", ["passed", "failed", "pending", "none"])
def test_a_successful_run_gets_a_snapshot_with_the_declared_verdict(
    kube: KubeClient, cluster: FakeCluster, outcome: SnapshotTestOutcome
) -> None:
    cluster.behaves(snapshot=Snapshot(tests=outcome))

    run = cluster.pipelinerun()

    wait_for(lambda: kube.find_snapshot_by_pipelinerun(run))
    snapshot = kube.find_snapshot_by_pipelinerun(run)
    assert snapshot and kube.get_snapshot_test_status(snapshot) == outcome


@pytest.mark.parametrize("verdict", [FAILS, STALLS], ids=lambda v: str(v))
def test_a_run_that_does_not_succeed_gets_no_snapshot(kube: KubeClient, cluster: FakeCluster, verdict: Verdict) -> None:
    cluster.behaves(pipelinerun=verdict)

    run = cluster.pipelinerun()

    wait_for(lambda: _run_status(kube, run))  # the reactor has settled it
    assert kube.find_snapshot_by_pipelinerun(run) is None


def test_no_snapshot_is_created_when_the_behavior_says_so(kube: KubeClient, cluster: FakeCluster) -> None:
    cluster.behaves(snapshot=None)

    run = cluster.pipelinerun()

    wait_for(lambda: _run_status(kube, run) == "True")
    assert kube.find_snapshot_by_pipelinerun(run) is None


@pytest.mark.parametrize(
    ("verdict", "expected"), [(SUCCEEDS, "True"), (FAILS, "False"), (STALLS, "Unknown")], ids=lambda v: str(v)
)
def test_release_verdict(kube: KubeClient, cluster: FakeCluster, verdict: Verdict, expected: str) -> None:
    snapshot = cluster.snapshot_for(cluster.pipelinerun(succeeded=True))
    plan = cluster.has_release_plan()
    cluster.behaves(release=verdict)

    release = kube.create_release(snapshot, plan, "it-release-")

    assert release
    wait_for(lambda: len(cluster.releases_seen) == 1)  # the reactor has settled it
    wait_for(lambda: kube.get_release_status(release) == expected)
    if verdict is STALLS:  # "Unknown" is also what an untouched Release reports, so check the condition itself
        (condition,) = cluster.releases()[0]["status"]["conditions"]
        assert condition["reason"] == "Progressing"


def test_the_reactor_records_releases_before_they_can_be_pruned(kube: KubeClient, cluster: FakeCluster) -> None:
    snapshot = cluster.snapshot_for(cluster.pipelinerun(succeeded=True))
    plan = cluster.has_release_plan()
    cluster.behaves()

    release = kube.create_release(snapshot, plan, "it-release-")
    assert release
    wait_for(lambda: cluster.releases_seen)
    cluster.prune_release(release)

    (seen,) = cluster.releases_seen
    assert seen["spec"] == {"releasePlan": plan, "snapshot": snapshot}


def test_objects_that_already_have_a_status_are_left_alone(kube: KubeClient, cluster: FakeCluster) -> None:
    seeded = cluster.pipelinerun(succeeded=False)
    cluster.behaves(pipelinerun=SUCCEEDS)

    # Two later runs are settled, so the reactor has made at least one full pass over the seeded one.
    for _ in range(2):
        sentinel = cluster.pipelinerun()
        wait_for(lambda s=sentinel: _run_status(kube, s) == "True")  # type: ignore[misc]

    assert _run_status(kube, seeded) == "False"


def test_behavior_can_be_replaced_while_running(kube: KubeClient, cluster: FakeCluster) -> None:
    cluster.behaves(pipelinerun=SUCCEEDS)
    first = cluster.pipelinerun()
    wait_for(lambda: _run_status(kube, first) == "True")

    cluster.behaves(pipelinerun=FAILS)
    second = cluster.pipelinerun()

    wait_for(lambda: _run_status(kube, second) == "False")


def test_a_dead_reactor_fails_loudly_with_its_real_error(cluster: FakeCluster, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> list[dict]:
        raise RuntimeError("reactor exploded")

    monkeypatch.setattr(cluster, "pipelineruns", broken)
    cluster.behaves()

    with pytest.raises(RuntimeError, match="reactor exploded"):
        wait_for(cluster.check)  # check() returns None until the reactor has died, then raises
    cluster.stop()  # already reported once: teardown must not raise it again
