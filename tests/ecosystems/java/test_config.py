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

from import_orchestrator.ecosystems.java.config import (
    JAVA_DEFAULT_DB_PATH,
    PIPELINERUN_PREFIX,
    STONE_PROD_P01,
    VERIFICATION_PUBLIC_KEY_SECRET,
    pipeline_definition_path,
)


def test_java_default_db_path():
    assert JAVA_DEFAULT_DB_PATH == "./java_import_state.db"


def test_pipelinerun_prefix():
    assert PIPELINERUN_PREFIX == "pnc-import-"


def test_verification_public_key_secret():
    assert VERIFICATION_PUBLIC_KEY_SECRET == "verification-public-key"


def test_artifact_configs_has_required_keys():
    assert set(STONE_PROD_P01.targets.keys()) == {"VALIDATED", "REMEDIATED", "NOVEL", "STAGE"}


def test_artifact_configs_entries_have_required_fields():
    assert STONE_PROD_P01.image_repo_base == "quay.io/redhat-user-workloads/lightwell-poc-tenant"
    for target in STONE_PROD_P01.targets.values():
        assert target.application == target.component
        assert target.service_account == f"build-pipeline-{target.component}"


def test_stage_target_pins_its_gated_release_plan():
    """Only the STAGE target names a ReleasePlan, and it names the validated one.

    The stone-prod pnc-import-stage ReleasePlans are all auto-release: 'false',
    so a stage release can only be created against a named plan (LWLP-7108).
    Non-stage targets auto-release through their single unlabelled plan and
    must stay empty, matching the lw_targets convention on kflux-lw-p01.
    """
    assert STONE_PROD_P01.targets["STAGE"].release_plan == "pnc-import-java-pulp-validated-stage"
    for name, target in STONE_PROD_P01.targets.items():
        if name != "STAGE":
            assert target.release_plan == "", name


def test_pipeline_definition_path_default():
    path = pipeline_definition_path()
    assert path.name == "pnc-import.yaml"
    assert "tekton" in path.parts


def test_pipeline_definition_path_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("TEKTON_PIPELINE_DIR", str(tmp_path))
    path = pipeline_definition_path()
    assert path == tmp_path / "pipelines" / "pnc-import" / "pnc-import.yaml"
