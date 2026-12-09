"""
Copyright (C) 2026 Lightwell

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

         http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from import_orchestrator.constants import FINGERPRINT_LABEL, MAX_QUOTA_DEFERRALS
from import_orchestrator.database import WorkflowDatabase
from import_orchestrator.ecosystems.java.pipelinerun import TriggerError
from import_orchestrator.engine import ImportTrigger, RequestView
from import_orchestrator.engine.errors import QuotaDeferred
from import_orchestrator.models import ClusterResource, Fingerprint, Phase, PhaseStatus, Request, RequestState
from tests.helpers import require_id


def _identity(ref: str) -> dict[str, str]:
    return {
        "namespace": "ns",
        "application": "app",
        "component": "comp",
        "pipeline": "import-pnc",
        "release_plan": "rp",
        "target": "remediated",
        "artifact": ref,
    }


def _seed_request(db: WorkflowDatabase, ref: str) -> Request:
    request, _ = db.get_or_create_request(**_identity(ref))
    return request


def _seed_running(db: WorkflowDatabase, ref: str) -> Request:
    """Seed a Request whose latest attempt has an in-flight intake."""
    request = _seed_request(db, ref)
    attempt = db.create_attempt(require_id(request))
    db.upsert_phase(
        require_id(attempt),
        Phase.INTAKE,
        PhaseStatus.RUNNING,
        reference_type=ClusterResource.PIPELINE_RUN,
        reference_id=f"pr-{ref}",
    )
    return request


def _seed_failed_intake(db: WorkflowDatabase, ref: str) -> Request:
    """Seed a Request whose latest attempt failed at intake (retriable)."""
    request = _seed_request(db, ref)
    attempt = db.create_attempt(require_id(request))
    db.upsert_phase(require_id(attempt), Phase.INTAKE, PhaseStatus.FAILED, error_message="boom")
    return request


@pytest.fixture
def db(tmp_path: Path):
    db_path = tmp_path / "test.db"
    with WorkflowDatabase(db_path) as database:
        yield database


@pytest.fixture
def mock_kube():
    kube = MagicMock()
    kube.create_pipelinerun.return_value = "pnc-import-xxx"
    return kube


@pytest.fixture
def mock_build():
    return MagicMock(return_value={"kind": "PipelineRun"})


@pytest.fixture
def trigger(db: WorkflowDatabase, mock_kube: MagicMock, mock_build: MagicMock):
    view = RequestView(db, skip_release=False)
    return ImportTrigger(
        view=view,
        kube=mock_kube,
        build_pipelinerun=mock_build,
        max_parallel=5,
        max_retries=3,
    )


class TestTriggerNextBatch:
    """Test the trigger_next_batch method."""

    def test_triggers_up_to_available_slots(self, trigger: ImportTrigger, db: WorkflowDatabase, mock_build: MagicMock):
        """Verify that imports are triggered up to the available capacity."""
        # 3 already in-flight (intake RUNNING)
        for i in range(3):
            _seed_running(db, f"inflight{i}")
        # 5 fresh pending requests (no attempt yet)
        for i in range(5):
            _seed_request(db, f"tag{i}")

        # 5 max - 3 in-flight = 2 slots available
        triggered = trigger.trigger_next_batch()
        assert triggered == 2

        # The two triggered requests now have a RUNNING intake with a reference.
        running_intakes = [
            r
            for r in db.list_requests()
            if (p := db.latest_phase_map(require_id(r)).get(Phase.INTAKE)) is not None
            and p.status == PhaseStatus.RUNNING
            and r.artifact.startswith("tag")
        ]
        assert len(running_intakes) == 2
        assert mock_build.call_count == 2

    def test_returns_zero_when_no_slots(self, trigger: ImportTrigger, db: WorkflowDatabase):
        """Verify that no imports are triggered when capacity is full."""
        for i in range(5):
            _seed_running(db, f"inflight{i}")
        _seed_request(db, "tag-pending")

        triggered = trigger.trigger_next_batch()
        assert triggered == 0

        # Pending request still has no attempt.
        pending = next(r for r in db.list_requests() if r.artifact == "tag-pending")
        assert db.attempt_count(require_id(pending)) == 0

    def test_handles_trigger_failure(self, trigger: ImportTrigger, db: WorkflowDatabase, mock_kube: MagicMock):
        """Verify that trigger failures are recorded on the intake phase."""
        request = _seed_request(db, "tag-fail")
        mock_kube.create_pipelinerun.side_effect = TriggerError("connection refused")

        triggered = trigger.trigger_next_batch()
        assert triggered == 0

        intake = db.latest_phase_map(require_id(request))[Phase.INTAKE]
        assert intake.status == PhaseStatus.FAILED
        assert intake.error_message is not None
        assert "connection refused" in intake.error_message

    def test_quota_deferral_records_no_phase(
        self, trigger: ImportTrigger, db: WorkflowDatabase, mock_kube: MagicMock, capsys
    ):
        """A quota rejection is transient: no phase is recorded and no retry slot
        is burned, so the request stays pending for a later poll."""
        request = _seed_request(db, "tag-quota")
        mock_kube.create_pipelinerun.side_effect = QuotaDeferred(
            "PipelineRun creation deferred: 403 Forbidden: exceeded quota: pr-count"
        )

        assert trigger.trigger_next_batch() == 0

        assert "DEFERRED (quota, 1)" in capsys.readouterr().err
        assert Phase.INTAKE not in db.latest_phase_map(require_id(request))

    def test_quota_deferral_escalates_to_failure_at_cap(
        self, trigger: ImportTrigger, db: WorkflowDatabase, mock_kube: MagicMock
    ):
        """A quota condition that never clears must not spin the run forever:
        past MAX_QUOTA_DEFERRALS the deferral is recorded as a retriable
        FAILED intake (bounded like any other trigger failure)."""
        request = _seed_request(db, "tag-quota-forever")
        mock_kube.create_pipelinerun.side_effect = QuotaDeferred("exceeded quota: pr-count")

        for _ in range(MAX_QUOTA_DEFERRALS):
            trigger.trigger_next_batch()

        intake = db.latest_phase_map(require_id(request))[Phase.INTAKE]
        assert intake.status == PhaseStatus.FAILED
        assert intake.error_message is not None
        assert "namespace quota" in intake.error_message

    def test_logs_full_admission_webhook_error(
        self, trigger: ImportTrigger, db: WorkflowDatabase, mock_kube: MagicMock, capsys
    ):
        """Validation details after the API URL must remain visible in batch logs."""
        request = _seed_request(db, "vcrpy==9.0.0")
        details = (
            'admission webhook "pipelinerun-kueue-defaulter.tekton-kueue.io" denied the request: '
            'parameter names must be unique: "BUILD_TYPE", pipelineSpec.tasks[4].params[8].name\n'
            'parameter names must be unique: "MANIFEST_ARTIFACT", pipelineSpec.tasks[4].params[4].name\n'
            'parameter names must be unique: "ociArtifactExpiresAfter", pipelineSpec.tasks[2].params[9].name\n'
            'parameter names must be unique: "ociStorage", pipelineSpec.tasks[2].params[8].name'
        )
        message = (
            "failed to create PipelineRun: 400 Client Error: Bad Request for url: "
            "https://api.stone-prod-p01.wcfb.p1.openshiftapps.com:6443/apis/tekton.dev/v1/"
            f"namespaces/lightwell-python-tenant/pipelineruns: {details}"
        )
        mock_kube.create_pipelinerun.side_effect = TriggerError(message)

        assert trigger.trigger_next_batch() == 0

        assert f"ERROR: Failed to trigger vcrpy==9.0.0: {message}" in capsys.readouterr().err
        intake = db.latest_phase_map(require_id(request))[Phase.INTAKE]
        assert intake.status == PhaseStatus.FAILED
        assert intake.error_message == f"PipelineRun trigger failed: {message}"

    def test_records_failure_when_kube_returns_no_name(
        self, trigger: ImportTrigger, db: WorkflowDatabase, mock_kube: MagicMock
    ):
        """A None PipelineRun name is a failure recorded on the intake phase."""
        request = _seed_request(db, "tag-none")
        mock_kube.create_pipelinerun.return_value = None

        triggered = trigger.trigger_next_batch()
        assert triggered == 0

        intake = db.latest_phase_map(require_id(request))[Phase.INTAKE]
        assert intake.status == PhaseStatus.FAILED
        assert intake.error_message is not None
        assert "PipelineRun creation failed" in intake.error_message

    def test_records_intake_reference_on_success(
        self, trigger: ImportTrigger, db: WorkflowDatabase, mock_kube: MagicMock, capsys
    ):
        """A successful trigger records the PipelineRun as the intake reference."""
        request = _seed_request(db, "tag-ok")
        mock_kube.create_pipelinerun.return_value = "pnc-import-12345"

        triggered = trigger.trigger_next_batch()
        assert triggered == 1

        intake = db.latest_phase_map(require_id(request))[Phase.INTAKE]
        assert intake.status == PhaseStatus.RUNNING
        assert intake.reference_type == ClusterResource.PIPELINE_RUN
        assert intake.reference_id == "pnc-import-12345"

        captured = capsys.readouterr()
        assert "PipelineRun: pnc-import-12345" in captured.err
        assert captured.out == ""

    def test_triggers_retry_candidate_as_new_attempt(self, trigger: ImportTrigger, db: WorkflowDatabase):
        """A failed import is retried as a brand-new Attempt; history is preserved."""
        request = _seed_failed_intake(db, "tag-retry")
        assert db.attempt_count(require_id(request)) == 1

        triggered = trigger.trigger_next_batch()
        assert triggered == 1

        # A second Attempt now exists with a RUNNING intake.
        assert db.attempt_count(require_id(request)) == 2
        intake = db.latest_phase_map(require_id(request))[Phase.INTAKE]
        assert intake.status == PhaseStatus.RUNNING

    def test_resumes_past_carried_forward_intake(
        self, trigger: ImportTrigger, db: WorkflowDatabase, mock_kube: MagicMock
    ):
        """A retry whose intake already succeeded resumes without a new PipelineRun."""
        request = _seed_request(db, "tag-resume")
        attempt = db.create_attempt(require_id(request))
        db.upsert_phase(
            require_id(attempt),
            Phase.INTAKE,
            PhaseStatus.SUCCESS,
            reference_type=ClusterResource.PIPELINE_RUN,
            reference_id="pr-resume",
        )
        # The release failed, so the request is FAILED and retriable.
        db.upsert_phase(
            require_id(attempt),
            Phase.RELEASE,
            PhaseStatus.FAILED,
            reference_type=ClusterResource.RELEASE,
            reference_id="rel-resume",
            error_message="release failed",
        )

        triggered = trigger.trigger_next_batch()
        assert triggered == 0  # resumed, not re-triggered

        # No new PipelineRun was submitted; the new attempt carried intake SUCCESS forward.
        mock_kube.create_pipelinerun.assert_not_called()
        assert db.attempt_count(require_id(request)) == 2
        latest = db.latest_phase_map(require_id(request))
        assert latest[Phase.INTAKE].status == PhaseStatus.SUCCESS
        # The failed release was NOT carried forward; only settled phases are.
        assert Phase.RELEASE not in latest

    def test_does_not_retry_once_attempts_exhausted(self, trigger: ImportTrigger, db: WorkflowDatabase):
        """Once attempts exceed max_retries the failed request is not retried."""
        request = _seed_request(db, "tag-exhausted")
        for _ in range(4):  # max_retries=3 -> 4th attempt is the last allowed
            attempt = db.create_attempt(require_id(request))
            db.upsert_phase(require_id(attempt), Phase.INTAKE, PhaseStatus.FAILED, error_message="boom")

        view = trigger.view
        assert view.state(request) == RequestState.FAILED
        assert trigger.trigger_next_batch() == 0
        assert db.attempt_count(require_id(request)) == 4  # unchanged

    def test_trigger_error_from_build_is_recorded_and_batch_survives(
        self, trigger: ImportTrigger, db: WorkflowDatabase, mock_build: MagicMock
    ):
        """An expected TriggerError from the manifest builder is recorded as a
        failed intake and does not abort the rest of the batch."""
        bad = _seed_request(db, "bad-ref")
        good = _seed_request(db, "good-ref")

        def build(ref: str) -> dict:
            if ref == "bad-ref":
                raise TriggerError("malformed ref")
            return {"kind": "PipelineRun"}

        mock_build.side_effect = build

        # The bad ref fails but the good ref is still triggered in the same batch.
        triggered = trigger.trigger_next_batch()
        assert triggered == 1

        bad_intake = db.latest_phase_map(require_id(bad))[Phase.INTAKE]
        assert bad_intake.status == PhaseStatus.FAILED
        assert bad_intake.error_message is not None
        assert "malformed ref" in bad_intake.error_message
        assert db.latest_phase_map(require_id(good))[Phase.INTAKE].status == PhaseStatus.RUNNING

    def test_unexpected_build_error_propagates(
        self, trigger: ImportTrigger, db: WorkflowDatabase, mock_build: MagicMock
    ):
        """An unexpected (non-TriggerError) error from the manifest builder is a
        programming bug: it propagates immediately instead of being swallowed and
        retried every poll."""
        _seed_request(db, "bad-ref")

        mock_build.side_effect = ValueError("malformed ref")

        with pytest.raises(ValueError, match="malformed ref"):
            trigger.trigger_next_batch()


class TestFingerprintStamping:
    """The intake PipelineRun is stamped with the Request fingerprint (LWLP-2511)."""

    def test_intake_manifest_carries_fingerprint_label(
        self, trigger: ImportTrigger, db: WorkflowDatabase, mock_kube: MagicMock, mock_build: MagicMock
    ):
        """The submitted manifest carries the fingerprint under the shared label,
        matching the Request's own fingerprint hash (AC #2, AC #5)."""
        mock_build.return_value = {"kind": "PipelineRun", "metadata": {"labels": {"existing": "kept"}}}
        request = _seed_request(db, "pkg==1.0.0")

        assert trigger.trigger_next_batch() == 1

        manifest = mock_kube.create_pipelinerun.call_args.args[0]
        labels = manifest["metadata"]["labels"]
        assert labels[FINGERPRINT_LABEL] == Fingerprint.from_request(request).hash()
        # Existing labels from the ecosystem builder are preserved.
        assert labels["existing"] == "kept"

    def test_fingerprint_label_uses_custom_appstudio_prefix(
        self, trigger: ImportTrigger, db: WorkflowDatabase, mock_kube: MagicMock
    ):
        """AC #3: the ``custom.appstudio.openshift.io/`` prefix is what makes
        Konflux carry the label onto the Snapshot and integration-test PipelineRuns,
        so no orchestrator code stamps those directly."""
        assert FINGERPRINT_LABEL.startswith("custom.appstudio.openshift.io/")

    def test_fingerprint_label_added_when_builder_omits_metadata(
        self, trigger: ImportTrigger, db: WorkflowDatabase, mock_kube: MagicMock, mock_build: MagicMock
    ):
        """A builder that returns no metadata/labels block still gets a stamped label."""
        mock_build.return_value = {"kind": "PipelineRun"}
        _seed_request(db, "pkg==2.0.0")

        assert trigger.trigger_next_batch() == 1

        manifest = mock_kube.create_pipelinerun.call_args.args[0]
        assert FINGERPRINT_LABEL in manifest["metadata"]["labels"]


class TestRecovery:
    def test_recovers_phase_less_attempt(self, trigger: ImportTrigger, db: WorkflowDatabase, mock_kube: MagicMock):
        """A latest Attempt with no intake phase (e.g. a crash between creating the
        Attempt and recording its intake) is reused and re-triggered, not stacked."""
        request = _seed_request(db, "tag-bare")
        bare = db.create_attempt(require_id(request))  # committed Attempt, no intake phase yet
        assert db.attempt_count(require_id(request)) == 1
        mock_kube.create_pipelinerun.return_value = "pnc-import-recovered"

        triggered = trigger.trigger_next_batch()
        assert triggered == 1

        # The bare Attempt was reused rather than a second one created.
        assert db.attempt_count(require_id(request)) == 1
        intake = db.latest_phase_map(require_id(request))[Phase.INTAKE]
        assert intake.status == PhaseStatus.RUNNING
        assert intake.attempt_id == bare.id
