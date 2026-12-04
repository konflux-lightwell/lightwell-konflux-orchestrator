"""Declarative description of how the platform responds, and the reactor that applies it.

A scenario states the platform's behavior in one line::

    cluster.behaves(pipelinerun=SUCCEEDS, snapshot=Snapshot(tests="failed"), release=SUCCEEDS)

and a background reactor then answers whatever the orchestrator creates, the way the real controllers would:
it settles each new PipelineRun and Release once, and creates the Snapshot for a PipelineRun that succeeded.

The reactor only reacts to objects that have no status yet, so state a test seeds directly (for example a
PipelineRun created already failed) is never overwritten. If the reactor thread dies, the error is kept and
raised by ``FakeCluster.check()``/``stop()``, so a broken fake fails the test with its real error and not as an
unexplained timeout.
"""

from __future__ import annotations

import enum
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .cluster import FakeCluster, SnapshotTestOutcome


class Verdict(enum.Enum):
    """How a PipelineRun or Release ends."""

    SUCCEEDS = "succeeds"
    FAILS = "fails"
    STALLS = "stalls"  # reports that it is still running and never finishes


SUCCEEDS = Verdict.SUCCEEDS
FAILS = Verdict.FAILS
STALLS = Verdict.STALLS


@dataclass(frozen=True)
class Snapshot:
    """The Snapshot created for a PipelineRun that succeeded, with its integration-test verdict."""

    tests: SnapshotTestOutcome = "passed"


@dataclass(frozen=True)
class Behavior:
    """What the platform does with what the orchestrator creates.

    ``snapshot=None`` means no Snapshot is ever created for a successful run.
    """

    pipelinerun: Verdict = SUCCEEDS
    snapshot: Snapshot | None = Snapshot()
    release: Verdict = SUCCEEDS


def _has_status(obj: dict[str, Any]) -> bool:
    return bool((obj.get("status") or {}).get("conditions"))


class Reactor:
    """Background thread that applies a :class:`Behavior` to new PipelineRuns and Releases."""

    def __init__(self, cluster: FakeCluster, behavior: Behavior, interval: float = 0.05):
        self.behavior = behavior
        self.error: BaseException | None = None
        self.releases_seen: list[dict[str, Any]] = []
        self._cluster = cluster
        self._interval = interval
        self._handled: set[tuple[str, str]] = set()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="fake-platform")

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=10)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._react()
            except Exception as exc:  # surfaced by FakeCluster.check()/stop()
                self.error = exc
                return
            self._stop.wait(self._interval)

    def _is_new(self, kind: str, obj: dict[str, Any]) -> bool:
        key = (kind, obj["metadata"]["name"])
        if key in self._handled or _has_status(obj):
            return False
        self._handled.add(key)
        return True

    def _react(self) -> None:
        behavior = self.behavior  # read once: it may be replaced while we run
        cluster = self._cluster
        for run in cluster.pipelineruns():
            if not self._is_new("pipelinerun", run):
                continue
            name = run["metadata"]["name"]
            if behavior.pipelinerun is SUCCEEDS:
                cluster.complete_pipelinerun(name)
                if behavior.snapshot is not None:
                    cluster.snapshot_for(name, tests=behavior.snapshot.tests)
            elif behavior.pipelinerun is FAILS:
                cluster.fail_pipelinerun(name)
            else:
                cluster.set_pipelinerun_status(name, "Unknown", reason="Running")
        for release in cluster.releases():
            if not self._is_new("release", release):
                continue
            self.releases_seen.append(release)  # kept because the orchestrator may prune it afterwards
            name = release["metadata"]["name"]
            if behavior.release is SUCCEEDS:
                cluster.complete_release(name)
            elif behavior.release is FAILS:
                cluster.fail_release(name)
            else:
                cluster.progress_release(name)
