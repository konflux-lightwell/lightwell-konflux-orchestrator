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
from pathlib import Path

from import_orchestrator.ecosystems.targets import ClusterTargets, Target, lw_targets

JAVA_DEFAULT_DB_PATH = "./java_import_state.db"
VERIFICATION_PUBLIC_KEY_SECRET = "verification-public-key"
PIPELINERUN_PREFIX = "pnc-import-"

STONE_PROD_P01 = ClusterTargets(
    namespace="lightwell-poc-tenant",
    default_target="STAGE",
    image_repo_base="quay.io/redhat-user-workloads/lightwell-poc-tenant",
    targets={
        "VALIDATED": Target.for_application("pnc-import"),
        "REMEDIATED": Target.for_application("pnc-import-remediated"),
        "NOVEL": Target.for_application("pnc-import-novel"),
        # Every pnc-import-stage ReleasePlan is gated behind auto-release:
        # 'false' (konflux-release-data !!23425), so stage releases can only
        # be created by naming the ReleasePlan; the application-level lookup
        # refuses auto-release: 'false' plans by design (LWLP-7108). CT stage
        # imports carry validated content, so STAGE pins the validated stage
        # plan, mirroring the <target>-to-stage convention on kflux-lw-p01.
        "STAGE": Target.for_application("pnc-import-stage", release_plan="pnc-import-java-pulp-validated-stage"),
    },
)
KFLUX_LW_P01 = ClusterTargets(
    namespace="lightwell-java-tenant",
    default_target="VALIDATED",
    image_repo_base="quay.io/redhat-user-workloads/lightwell-java-tenant",
    targets=lw_targets(
        "java",
        ("VALIDATED", "VALIDATED-STAGE", "REMEDIATED", "REMEDIATED-STAGE", "NOVEL", "NOVEL-STAGE"),
        target_type=Target,
    ),
)
CLUSTERS = {"stone-prod-p01": STONE_PROD_P01, "kflux-lw-p01": KFLUX_LW_P01}


def pipeline_definition_path() -> Path:
    """Return the path to the pnc-import pipeline definition.

    Configurable via TEKTON_PIPELINE_DIR; otherwise falls back to the repo layout.
    """
    if pipeline_dir := os.environ.get("TEKTON_PIPELINE_DIR"):
        return Path(pipeline_dir) / "pipelines" / "pnc-import" / "pnc-import.yaml"
    # config.py -> java/ -> ecosystems/ -> import_orchestrator/ -> src/ -> project root
    project_root = Path(__file__).resolve().parents[4]
    return project_root / "tekton" / "pipelines" / "pnc-import" / "pnc-import.yaml"
