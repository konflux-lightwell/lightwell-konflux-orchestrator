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
STONE_PROD_P01 = ClusterTargets(
    namespace="lightwell-javascript-tenant",
    default_target="VALIDATED",
    image_repo_base="quay.io/redhat-user-workloads/lightwell-javascript-tenant",
    targets={
        "SCRATCH": replace(_validated_stage, skip_release=True, allow_publish_version_suffix=True),
        "VALIDATED_STAGE": _validated_stage,
        "VALIDATED": JavaScriptTarget(
            application="javascript-validated",
            component="javascript-validated-build",
            service_account="build-pipeline-javascript-validated-build",
        ),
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
CLUSTERS = {"stone-prod-p01": STONE_PROD_P01}

# Recipe monorepo under Lightwell build-configs (calunga-javascript).
DEFAULT_SOURCE_GIT_URL = "https://gitlab.cee.redhat.com/lightwell/lightwell-builds/build-configs/calunga-javascript"
DEFAULT_SOURCE_REVISION = "main"

# Secret bound to the git-auth workspace. The clone task uses it to authenticate
# against gitlab.cee.redhat.com (same secret name as the python ecosystem).
GIT_AUTH_SECRET = "lightwell-builds-git-auth"


DEFAULT_BUILDER_IMAGE = (
    "quay.io/light-factory/npm-builder:"
    "e126c3198897a526fa21676149d25f5a3fb4c851@"
    "sha256:d2edaf6c35f5cf5ceb97f6019c6a5b56134af1ff090d876fe19d58c8d5da23f1"
)
DEFAULT_TASK_BUILD_NPM_PACKAGE_BUNDLE = (
    "quay.io/light-factory/tekton-catalog/task-build-npm-package:"
    "0.1-1796292034@"
    "sha256:80e9047e7762dbb4642f4fe66bb21241f5dd604f27dcece8ce9c70891c49e0a5"
)
DEFAULT_TASK_ASSESS_NPM_COMPLIANCE_BUNDLE = (
    "quay.io/konflux-ci/tekton-catalog/task-assess-npm-compliance:"
    "0.1-1793012461@"
    "sha256:08786871676181177e136089f6420a11309971364e81b4c49dd7db193227d6a2"
)

# Optional basic-auth Secret for gated TL registry reads (assess task mount).
DEFAULT_PULP_READ_SECRET_NAME = "lightwell-pulp-read-secret"


def pipeline_definition_path(pipeline_subpath: Path) -> Path:
    """Resolve the selected target's pipeline YAML under TEKTON_PIPELINE_DIR or the repository."""
    if pipeline_dir := os.environ.get("TEKTON_PIPELINE_DIR"):
        return Path(pipeline_dir) / pipeline_subpath
    project_root = Path(__file__).resolve().parents[4]
    return project_root / "tekton" / pipeline_subpath


def package_dir(package: str, version: str) -> str:
    """Return the recipe path ``packages/<name>/<version>`` for a package ref."""
    return f"packages/{package}/{version}"
