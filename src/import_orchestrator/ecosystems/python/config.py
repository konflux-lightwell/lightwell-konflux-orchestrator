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

import os
from dataclasses import dataclass, replace
from pathlib import Path

from import_orchestrator.ecosystems.targets import ClusterTargets, Target, lw_targets

PYTHON_DEFAULT_DB_PATH = "./python_import_state.db"
PIPELINERUN_PREFIX = "python-build-"


@dataclass(frozen=True)
class PythonTarget(Target):
    build_type: str = "Backport"
    # Per-target wheel cache. None falls back to WHEEL_SERVER_URL (production).
    wheel_server_url: str | None = None
    # Secret mounted for wheel cache reads. None keeps the pipeline default (production read secret).
    pulp_secret_name: str | None = None


def _stage_wheel_server(name: str) -> str | None:
    """Stage targets use the stage wheel cache; others keep the production default."""
    return STAGE_WHEEL_SERVER_URL if name.endswith("-STAGE") else None


def _stage_pulp_secret(name: str) -> str | None:
    """Stage targets read the cache with the stage credential; others keep the pipeline default."""
    return STAGE_PULP_SECRET_NAME if name.endswith("-STAGE") else None


def _lw_build_targets(build_type: str, *names: str) -> dict[str, PythonTarget]:
    targets = lw_targets("python", names, target_type=PythonTarget)
    return {
        name: replace(
            target,
            build_type=build_type,
            wheel_server_url=_stage_wheel_server(name),
            pulp_secret_name=_stage_pulp_secret(name),
        )
        for name, target in targets.items()
    }


# Wheel cache server URL pointing to the Lightwell validated Python repository.
WHEEL_SERVER_URL = os.environ.get(
    "WHEEL_SERVER_URL",
    "https://packages.redhat.com/lightwell/python/validated/simple/",
)

# Wheel cache used by the -STAGE targets. Stage builds publish to the lightwell-stage Pulp domain, so
# they must resolve cached wheels from there: a wheel cached from production can carry different bytes
# under a filename that already exists in stage (LWLP-7393). Points at the stage landing repository
# because that is where stage releases publish, so cached bytes match what is already staged.
STAGE_WHEEL_SERVER_URL = os.environ.get(
    "STAGE_WHEEL_SERVER_URL",
    "https://packages.redhat.com/api/pypi/lightwell-stage/python/validated-landing/simple/",
)

# Secret holding the read-only credential for the lightwell-stage Pulp domain (keys: username, password).
# The production read secret is forbidden on stage, so stage builds must mount this one.
STAGE_PULP_SECRET_NAME = os.environ.get("STAGE_PULP_SECRET_NAME", "lightwell-pulp-stage-read-secret")

# Scratch exercises version rewriting without lightwell-builds lineage tags.
SCRATCH = replace(PythonTarget.for_application("scratch-build"), build_type="Scratch", skip_release=True)

STONE_PROD_P01 = ClusterTargets(
    namespace="lightwell-python-tenant",
    default_target="REMEDIATED",
    image_repo_base="quay.io/redhat-user-workloads/lightwell-python-tenant",
    targets={
        "VALIDATED": replace(PythonTarget.for_application("python-validated"), build_type="Validated"),
        "VALIDATED-STAGE": replace(
            PythonTarget.for_application("python-validated-stage"),
            build_type="Validated",
            wheel_server_url=STAGE_WHEEL_SERVER_URL,
            pulp_secret_name=STAGE_PULP_SECRET_NAME,
        ),
        "REMEDIATED": PythonTarget.for_application("remediated-build"),
        "NOVEL": replace(PythonTarget.for_application("python-novel"), build_type="Novel"),
        "SCRATCH": SCRATCH,
    },
)
KFLUX_LW_P01 = ClusterTargets(
    namespace="lightwell-python-tenant",
    default_target="REMEDIATED",
    image_repo_base="quay.io/redhat-user-workloads/lightwell-python-tenant",
    targets={
        **_lw_build_targets("Validated", "VALIDATED", "VALIDATED-STAGE"),
        **_lw_build_targets("Backport", "REMEDIATED", "REMEDIATED-STAGE"),
        **_lw_build_targets("Novel", "NOVEL", "NOVEL-STAGE"),
        "SCRATCH": replace(
            PythonTarget.for_application("python-scratch-build"), build_type="Scratch", skip_release=True
        ),
    },
)
CLUSTERS = {"stone-prod-p01": STONE_PROD_P01, "kflux-lw-p01": KFLUX_LW_P01}

# Base of the per-package lightwell-builds source repositories. Each package
# lives at "<repo_base>/pypi.org-<package>".
LIGHTWELL_BUILDS_REPO_BASE = "https://gitlab.cee.redhat.com/lightwell/lightwell-builds"

# Secret bound to the git-auth workspace. The clone task uses it to authenticate
# against the lightwell-builds git repositories.
GIT_AUTH_SECRET = "lightwell-builds-git-auth"


def pipeline_definition_path() -> Path:
    """Return the path to the python-build pipeline definition.

    Configurable via TEKTON_PIPELINE_DIR; otherwise falls back to the repo layout.
    """
    if pipeline_dir := os.environ.get("TEKTON_PIPELINE_DIR"):
        return Path(pipeline_dir) / "pipelines" / "python-build" / "python-build.yaml"
    # config.py -> python/ -> ecosystems/ -> import_orchestrator/ -> src/ -> project root
    project_root = Path(__file__).resolve().parents[4]
    return project_root / "tekton" / "pipelines" / "python-build" / "python-build.yaml"
