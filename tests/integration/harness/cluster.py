"""Primitive verbs for playing the platform's controllers against the kind API server.

Nothing in the cluster executes pipelines, builds Snapshots or completes Releases, so tests do it by creating
and patching objects. ``FakeCluster`` offers one verb per thing a controller does and sets only the fields the
orchestrator reads (``status.conditions``, labels, the test-results annotation). It holds no scenario logic and
no timing: a verb does one thing, immediately.

Names are returned as plain strings; use the read methods to inspect objects.

``behaves(...)`` starts a background reactor that answers what the orchestrator creates (see ``behavior.py``).
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from typing import Any, Literal

import pytest
import requests

from import_orchestrator.constants import FINGERPRINT_LABEL

from .behavior import SUCCEEDS, Behavior, Reactor, Snapshot, Verdict

TEKTON = "/apis/tekton.dev/v1"
APPSTUDIO = "/apis/appstudio.redhat.com/v1alpha1"
BUILD_PIPELINERUN_LABEL = "appstudio.openshift.io/build-pipelinerun"
APPLICATION_LABEL = "appstudio.openshift.io/application"
AUTO_RELEASE_LABEL = "release.appstudio.openshift.io/auto-release"
TEST_STATUS_ANNOTATION = "test.appstudio.openshift.io/status"

# A freshly installed CRD (or a busy server) can answer these transiently.
TRANSIENT_STATUSES = frozenset({429, 503})
TRANSIENT_RETRIES = 20

SnapshotTestOutcome = Literal["passed", "failed", "pending", "none"]
ConditionStatus = Literal["True", "False", "Unknown"]


class FakeCluster:
    def __init__(self, api_url: str, namespace: str, application: str = "it-app"):
        self.api_url = api_url
        self.namespace = namespace
        self.application = application
        self._reactor: Reactor | None = None

    # -- HTTP ---------------------------------------------------------------------------------------------

    def _url(self, base: str, plural: str, name: str = "") -> str:
        url = f"{self.api_url}{base}/namespaces/{self.namespace}/{plural}"
        return f"{url}/{name}" if name else url

    def _request(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        """Call the API, retrying transient throttling; errors carry the response body."""
        for attempt in range(TRANSIENT_RETRIES):
            resp = requests.request(method, url, timeout=30, **kwargs)
            if resp.status_code in TRANSIENT_STATUSES and attempt < TRANSIENT_RETRIES - 1:
                try:
                    delay = float(resp.headers.get("Retry-After", ""))
                except ValueError:
                    delay = 0.5
                time.sleep(min(delay, 5.0))
                continue
            try:
                resp.raise_for_status()
            except requests.HTTPError as exc:
                raise requests.HTTPError(f"{exc}: {resp.text[:500]}", response=resp) from exc
            return resp.json() if resp.content else {}
        raise AssertionError("unreachable")

    def _create(self, base: str, plural: str, body: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", self._url(base, plural), json=body)

    def _get(self, base: str, plural: str, name: str) -> dict[str, Any]:
        return self._request("GET", self._url(base, plural, name))

    def _list(self, base: str, plural: str) -> list[dict[str, Any]]:
        return self._request("GET", self._url(base, plural)).get("items", [])

    def _patch_status(self, base: str, plural: str, name: str, conditions: list[dict[str, str]]) -> None:
        self._request(
            "PATCH",
            self._url(base, plural, name),
            data=json.dumps({"status": {"conditions": conditions}}),
            headers={"Content-Type": "application/merge-patch+json"},
        )

    def _delete(self, base: str, plural: str, name: str) -> None:
        self._request("DELETE", self._url(base, plural, name))

    @staticmethod
    def _condition(type_: str, status: str, reason: str = "", message: str = "") -> dict[str, str]:
        return {"type": type_, "status": status, "reason": reason, "message": message}

    # -- reads --------------------------------------------------------------------------------------------

    def pipelineruns(self) -> list[dict[str, Any]]:
        return self._list(TEKTON, "pipelineruns")

    def snapshots(self) -> list[dict[str, Any]]:
        return self._list(APPSTUDIO, "snapshots")

    def releases(self) -> list[dict[str, Any]]:
        return self._list(APPSTUDIO, "releases")

    # -- PipelineRuns -------------------------------------------------------------------------------------

    def pipelinerun(self, *, succeeded: bool | None = None, labels: dict[str, str] | None = None) -> str:
        """Create a PipelineRun, as the orchestrator would, and return its name.

        ``succeeded`` True/False also sets the final condition; None leaves it without a status, as a run
        that no controller has picked up yet.
        """
        body = {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {"generateName": "it-build-", "labels": labels or {}},
            "spec": {"pipelineRef": {"name": "noop"}},
        }
        name: str = self._create(TEKTON, "pipelineruns", body)["metadata"]["name"]
        if succeeded is True:
            self.complete_pipelinerun(name)
        elif succeeded is False:
            self.fail_pipelinerun(name)
        return name

    def set_pipelinerun_status(self, name: str, status: ConditionStatus, reason: str = "", message: str = "") -> None:
        self._patch_status(TEKTON, "pipelineruns", name, [self._condition("Succeeded", status, reason, message)])

    def complete_pipelinerun(self, name: str) -> None:
        self.set_pipelinerun_status(name, "True", reason="Succeeded")

    def fail_pipelinerun(self, name: str, message: str = "boom") -> None:
        self.set_pipelinerun_status(name, "False", reason="Failed", message=message)

    # -- ReleasePlans -------------------------------------------------------------------------------------

    def has_release_plan(
        self, name: str = "it-plan", *, application: str | None = None, auto_release: bool = True
    ) -> str:
        """Create a ReleasePlan for the application; ``auto_release=False`` marks it operator-driven."""
        body = {
            "apiVersion": "appstudio.redhat.com/v1alpha1",
            "kind": "ReleasePlan",
            "metadata": {"name": name, "labels": {} if auto_release else {AUTO_RELEASE_LABEL: "false"}},
            "spec": {"application": application or self.application},
        }
        self._create(APPSTUDIO, "releaseplans", body)
        return name

    # -- Snapshots ----------------------------------------------------------------------------------------

    def snapshot_for(self, pipelinerun: str, tests: SnapshotTestOutcome = "passed") -> str:
        """Create the Snapshot Konflux derives from a build PipelineRun and return its name.

        Mirrors Konflux: the Snapshot is linked to the run by label, takes its application from the run's
        application label (falling back to the cluster's default), and inherits the
        ``custom.appstudio.openshift.io/`` labels (the Request fingerprint). ``tests`` sets the overall
        test verdict: "passed" and "failed" record a results annotation, "none" is a passing verdict with no
        scenario having run, and "pending" leaves the verdict unset.
        """
        run_labels = self._get(TEKTON, "pipelineruns", pipelinerun)["metadata"].get("labels") or {}
        application = run_labels.get(APPLICATION_LABEL, self.application)
        labels = {BUILD_PIPELINERUN_LABEL: pipelinerun, APPLICATION_LABEL: application}
        if FINGERPRINT_LABEL in run_labels:
            labels[FINGERPRINT_LABEL] = run_labels[FINGERPRINT_LABEL]

        metadata: dict[str, Any] = {"generateName": "it-snapshot-", "labels": labels}
        conditions = []
        if tests != "pending":
            conditions.append(self._condition("AppStudioTestSucceeded", "False" if tests == "failed" else "True"))
        if tests in ("passed", "failed"):
            results = [{"scenario": "it-scenario", "status": "TestPassed" if tests == "passed" else "TestFail"}]
            metadata["annotations"] = {TEST_STATUS_ANNOTATION: json.dumps(results)}
        body = {
            "apiVersion": "appstudio.redhat.com/v1alpha1",
            "kind": "Snapshot",
            "metadata": metadata,
            "spec": {"application": application},
            "status": {"conditions": conditions},
        }
        name: str = self._create(APPSTUDIO, "snapshots", body)["metadata"]["name"]
        return name

    # -- Releases -----------------------------------------------------------------------------------------

    def set_release_status(self, name: str, status: Literal["True", "False"], reason: str, message: str = "") -> None:
        self._patch_status(APPSTUDIO, "releases", name, [self._condition("Released", status, reason, message)])

    def progress_release(self, name: str) -> None:
        """Mark a Release in flight: ``Released=False`` with reason ``Progressing`` (not a failure)."""
        self.set_release_status(name, "False", "Progressing")

    def complete_release(self, name: str) -> None:
        self.set_release_status(name, "True", "Succeeded")

    def fail_release(self, name: str, message: str = "boom") -> None:
        self.set_release_status(name, "False", "Failed", message)

    # -- platform behavior --------------------------------------------------------------------------------

    def behaves(
        self,
        *,
        pipelinerun: Verdict = SUCCEEDS,
        snapshot: Snapshot | None = Snapshot(),
        release: Verdict = SUCCEEDS,
    ) -> None:
        """Start (or update) the reactor that plays the platform; see ``Behavior`` for the meaning."""
        behavior = Behavior(pipelinerun=pipelinerun, snapshot=snapshot, release=release)
        if self._reactor is None:
            self._reactor = Reactor(self, behavior)
            self._reactor.start()
        else:
            self._reactor.behavior = behavior

    @property
    def releases_seen(self) -> list[dict[str, Any]]:
        """Every Release the reactor settled, as it was created (the orchestrator may prune them later)."""
        return list(self._reactor.releases_seen) if self._reactor else []

    def check(self) -> None:
        """Raise the reactor's error if it died. Raised once, so teardown does not repeat it."""
        if self._reactor is not None and self._reactor.error is not None:
            error, self._reactor.error = self._reactor.error, None
            raise error

    def stop(self) -> None:
        """Stop the reactor and raise its error, if it died and nobody has seen it yet."""
        if self._reactor is not None:
            self._reactor.stop()
            self.check()

    # -- pruning ------------------------------------------------------------------------------------------

    def prune_pipelinerun(self, name: str) -> None:
        """Delete a PipelineRun, as the platform's Tekton pruner does."""
        self._delete(TEKTON, "pipelineruns", name)

    def prune_snapshot(self, name: str) -> None:
        """Delete a Snapshot, as the platform (or the orchestrator's own pruning) does."""
        self._delete(APPSTUDIO, "snapshots", name)

    def prune_release(self, name: str) -> None:
        self._delete(APPSTUDIO, "releases", name)


@pytest.fixture
def cluster(cluster_api: str, namespace: str) -> Iterator[FakeCluster]:
    """A ``FakeCluster`` for the test namespace; its reactor, if started, is stopped afterwards."""
    fake = FakeCluster(cluster_api, namespace)
    try:
        yield fake
    finally:
        fake.stop()
