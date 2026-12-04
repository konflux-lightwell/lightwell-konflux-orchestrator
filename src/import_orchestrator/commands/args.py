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

from __future__ import annotations

import argparse
import os

# Environment variable gating cluster reconciliation. Opt-in (default off) while
# known correctness gaps remain: the fingerprint omits builds_ref, so reconcile can
# adopt a stale PipelineRun for a re-triggered cumulative build, and the snapshot/release
# lookups are live-only where the intake lookup also reads KubeArchive. Until those are
# fixed, reconciliation must be explicitly enabled per run. Read once here, at the CLI
# layer, as the default for ``--enable-reconciliation``; the resolved value is then
# propagated via ``args.enable_reconciliation`` so nothing downstream re-reads the env.
RECONCILIATION_ENV_VAR = "LIGHTWELL_ENABLE_RECONCILIATION"


def reconciliation_enabled() -> bool:
    """Return True only when ``LIGHTWELL_ENABLE_RECONCILIATION`` is set to ``true`` (any case).

    Defaults to False so the standard orchestrate/run workflows keep their previous,
    cluster-reconciliation-free behavior unless an operator opts in. Used solely as the
    default for the ``--enable-reconciliation`` CLI flag, which can override it either way.
    """
    return os.environ.get(RECONCILIATION_ENV_VAR, "").strip().lower() == "true"


def add_reconciliation_arg(parser: argparse.ArgumentParser) -> None:
    """Add the shared ``--enable-reconciliation`` flag to a run/orchestrate parser.

    Follows the repository convention of exposing a tunable both as a CLI flag and a
    ``LIGHTWELL_*`` environment variable: the env var ``LIGHTWELL_ENABLE_RECONCILIATION``
    supplies the default, and ``--enable-reconciliation`` / ``--no-enable-reconciliation``
    override it either way for a single invocation.
    """
    parser.add_argument(
        "--enable-reconciliation",
        action=argparse.BooleanOptionalAction,
        default=reconciliation_enabled(),
        help=(
            "Reconcile cached Request state from the cluster before each run loop "
            "(opt-in; default: off, or LIGHTWELL_ENABLE_RECONCILIATION env var)."
        ),
    )
