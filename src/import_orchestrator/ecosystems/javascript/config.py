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

from import_orchestrator.ecosystems.targets import ClusterTargets, Target

JAVASCRIPT_DEFAULT_DB_PATH = "./javascript_import_state.db"
PIPELINERUN_PREFIX = "javascript-validated-build-"
REMEDIATED_PIPELINERUN_PREFIX = "javascript-remediated-build-"

# Assess npm dependency-closure compliance against Lightwell validated Pulp
# (API content path; clients may use either form for install).
TL_NPM_REGISTRY_URL_PROD = "https://packages.redhat.com/api/pulp-content/lightwell/javascript/validated"
TL_NPM_REGISTRY_URL_STAGE = "https://packages.redhat.com/api/pulp-content/lightwell-stage/javascript/validated"
# CycloneDX purl repository_url uses the customer-facing distribution form
# (trailing slash), matching Maven Lightwell purls — not the /api/pulp-content/
# path used for assess installs.
SBOM_REPOSITORY_URL_VALIDATED_PROD = "https://packages.redhat.com/lightwell/javascript/validated/"
SBOM_REPOSITORY_URL_VALIDATED_STAGE = "https://packages.redhat.com/lightwell-stage/javascript/validated/"
SBOM_REPOSITORY_URL_REMEDIATED_STAGE = "https://packages.redhat.com/lightwell-stage/javascript/remediated/"

# Pipeline YAML relative to tekton/ (or TEKTON_PIPELINE_DIR).
VALIDATED_PIPELINE_SUBPATH = Path("pipelines") / "javascript-validated-build" / "javascript-validated-build.yaml"
REMEDIATED_PIPELINE_SUBPATH = Path("pipelines") / "javascript-remediated-build" / "javascript-remediated-build.yaml"


@dataclass(frozen=True, kw_only=True)
class JavaScriptTarget(Target):
    pipeline_subpath: Path = VALIDATED_PIPELINE_SUBPATH
    pipelinerun_prefix: str = PIPELINERUN_PREFIX
    tl_npm_registry_url: str = TL_NPM_REGISTRY_URL_PROD
    sbom_repository_url: str = SBOM_REPOSITORY_URL_VALIDATED_PROD
    include_assess: bool = True
    allow_publish_version_suffix: bool = False


_validated_stage = JavaScriptTarget(
    application="javascript-validated-stage",
    component="javascript-validated-stage-build",
    service_account="build-pipeline-javascript-validated-stage-build",
    tl_npm_registry_url=TL_NPM_REGISTRY_URL_STAGE,
    sbom_repository_url=SBOM_REPOSITORY_URL_VALIDATED_STAGE,
)
_validated = JavaScriptTarget(
    application="javascript-validated",
    component="javascript-validated-build",
    service_account="build-pipeline-javascript-validated-build",
)

STONE_PROD_P01 = ClusterTargets(
    namespace="lightwell-javascript-tenant",
    default_target="VALIDATED",
    image_repo_base="quay.io/redhat-user-workloads/lightwell-javascript-tenant",
    targets={
        "SCRATCH": replace(_validated_stage, skip_release=True, allow_publish_version_suffix=True),
        "VALIDATED_STAGE": _validated_stage,
        "VALIDATED": _validated,
        # Proof builds use the remediated stage pipeline without releasing or changing the publish version.
        "REMEDIATED_SCRATCH": JavaScriptTarget(
            application="javascript-remediated-stage",
            component="javascript-remediated-stage-build",
            service_account="build-pipeline-javascript-remediated-stage-build",
            pipeline_subpath=REMEDIATED_PIPELINE_SUBPATH,
            pipelinerun_prefix=REMEDIATED_PIPELINERUN_PREFIX,
            include_assess=False,
            sbom_repository_url=SBOM_REPOSITORY_URL_REMEDIATED_STAGE,
            skip_release=True,
        ),
        "REMEDIATED_STAGE": JavaScriptTarget(
            application="javascript-remediated-stage",
            component="javascript-remediated-stage-build",
            service_account="build-pipeline-javascript-remediated-stage-build",
            pipeline_subpath=REMEDIATED_PIPELINE_SUBPATH,
            pipelinerun_prefix=REMEDIATED_PIPELINERUN_PREFIX,
            include_assess=False,
            sbom_repository_url=SBOM_REPOSITORY_URL_REMEDIATED_STAGE,
        ),
    },
)
KFLUX_LW_P01 = ClusterTargets(
    namespace="lightwell-javascript-tenant",
    default_target="VALIDATED_STAGE",
    image_repo_base="quay.io/redhat-user-workloads/lightwell-javascript-tenant",
    targets={
        "SCRATCH": replace(_validated_stage, skip_release=True, allow_publish_version_suffix=True),
        "VALIDATED_STAGE": _validated_stage,
        "VALIDATED": _validated,
    },
)
CLUSTERS = {"stone-prod-p01": STONE_PROD_P01, "kflux-lw-p01": KFLUX_LW_P01}

# Recipe monorepo under Lightwell build-configs (calunga-javascript).
DEFAULT_SOURCE_GIT_URL = "https://gitlab.cee.redhat.com/lightwell/lightwell-builds/build-configs/calunga-javascript"
DEFAULT_SOURCE_REVISION = "main"

# Secret bound to the git-auth workspace. The clone task uses it to authenticate
# against gitlab.cee.redhat.com (same secret name as the python ecosystem).
GIT_AUTH_SECRET = "lightwell-builds-git-auth"


DEFAULT_BUILDER_IMAGE = (
    "quay.io/light-factory/npm-builder:"
    "962429496a53e574da7a8c25bb98bdae97dbb165@"
    "sha256:c3059797d464b8499e60a1e9bbdd5082e79a602f3155050e629bfa04cb5569e9"
)

DEFAULT_TASK_BUILD_NPM_PACKAGE_BUNDLE = (
    "quay.io/light-factory/tekton-catalog/task-build-npm-package:"
    "0.1-1797008123@"
    "sha256:43ffb76420dc5d37f70de043a771cce6fa08fd99b4be09485d2b920bf99e09b4"
)

DEFAULT_TASK_ASSESS_NPM_COMPLIANCE_BUNDLE = (
    "quay.io/light-factory/tekton-catalog/task-assess-npm-compliance:"
    "0.1-1797008108@"
    "sha256:ab8c512b130eb25e172b6f853cb6e6c051e6ce31353d68c480152ee909cf14a0"
)

# Optional basic-auth Secret for gated TL registry reads (proxy + assess mounts).
DEFAULT_PULP_READ_SECRET_NAME = "lightwell-pulp-read-secret"

# basic-auth Secret (username=oauth2, password=token) for npm-onboarding-priority.
# Write secret: validated release flush / dead-letter push.
# Read-only secret: validated SCRATCH dry-run clone/fetch (no write token in the pod).
# Remediated targets keep the dual-registry proxy but pass does-not-exist so no
# priority token is mounted and enqueue is skipped.
DEFAULT_PRIORITY_GIT_AUTH_SECRET_NAME = "lightwell-npm-onboarding-priority-git-auth"
DEFAULT_PRIORITY_GIT_AUTH_SECRET_NAME_READONLY = "lightwell-npm-onboarding-priority-git-auth-readonly"
PRIORITY_GIT_AUTH_SECRET_NAME_DISABLED = "does-not-exist"

# Dual-registry proxy for prefer-Lightwell installs (default off).
DEFAULT_DUAL_REGISTRY_PROXY = "0"


def pipeline_definition_path(pipeline_subpath: Path) -> Path:
    """Resolve the selected target's pipeline YAML under TEKTON_PIPELINE_DIR or the repository."""
    if pipeline_dir := os.environ.get("TEKTON_PIPELINE_DIR"):
        return Path(pipeline_dir) / pipeline_subpath
    project_root = Path(__file__).resolve().parents[4]
    return project_root / "tekton" / pipeline_subpath


def package_dir(package: str, version: str) -> str:
    """Return the recipe path ``packages/<name>/<version>`` for a package ref."""
    return f"packages/{package}/{version}"


# --- Kueue scheduling workaround -----------------------------------------------
# stone-prod-p01 queues PipelineRuns through one shared LocalQueue. The
# tekton-kueue webhook classifies each PipelineRun with CEL and drops
# everything without a Pipelines-as-Code event label onto 'konflux-default'
# (400). The shared Konflux config cannot be customized for Lightwell (it is a
# shared workload; per-tenant changes get dismissed), so to keep the small
# javascript-tenant fleet from starving behind the python-tenant fleet we stamp
# a push event-type label and land in 'konflux-post-merge-build' (700).
#
# This is a deliberate spoof: these are not Pipelines-as-Code builds, and any
# tooling keying off the label will observe a push event. Set
# LIGHTWELL_JS_KUEUE_EVENT_TYPE="" to stop stamping the label (e.g. if a
# Lightwell-dedicated tier or config ever lands).
KUEUE_EVENT_TYPE_ENV = "LIGHTWELL_JS_KUEUE_EVENT_TYPE"
KUEUE_EVENT_TYPE_LABEL = "pipelinesascode.tekton.dev/event-type"
KUEUE_EVENT_TYPE_DEFAULT = "push"
