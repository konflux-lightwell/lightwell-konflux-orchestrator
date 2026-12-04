"""What a run of the orchestrator left behind: its exit code, what it printed, and the state it recorded."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from import_orchestrator.database import WorkflowDatabase
from import_orchestrator.models import Phase, PhaseStatus, Request


@dataclass(frozen=True)
class Outcome:
    exit_code: int
    payload: dict[str, Any]  # the result the command printed as JSON on stdout
    request: Request  # the single Request in the state database, as it is after the run
    phases: dict[Phase, PhaseStatus]  # that Request's latest Attempt, one entry per phase it reached
    stdout: str
    stderr: str

    @classmethod
    def collect(cls, exit_code: int, stdout: str, stderr: str, state_db: Path) -> Outcome:
        """Build the outcome of one run of a single Request.

        stdout must be exactly one JSON document: it is the command's machine-readable result, and progress
        output belongs on stderr.
        """
        try:
            payload = json.loads(stdout)
        except ValueError as exc:
            raise AssertionError(f"stdout is not a single JSON document: {stdout!r}\nstderr:\n{stderr}") from exc
        with WorkflowDatabase(state_db) as db:
            requests = db.list_requests()
            assert len(requests) == 1, f"expected one Request in the state database, found {len(requests)}"
            (request,) = requests
            assert request.id is not None
            phases = {phase: attempt_phase.status for phase, attempt_phase in db.latest_phase_map(request.id).items()}
        return cls(exit_code, payload, request, phases, stdout, stderr)
