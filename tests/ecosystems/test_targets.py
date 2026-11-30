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

import argparse

import pytest

from import_orchestrator.ecosystems.java.ecosystem import JavaEcosystem
from import_orchestrator.ecosystems.python.ecosystem import PythonEcosystem
from import_orchestrator.ecosystems.python_sdist.ecosystem import PythonSdistEcosystem


@pytest.mark.parametrize("suffix", ["", "-STAGE"])
@pytest.mark.parametrize(
    ("eco", "base_target", "app", "ref", "build_type"),
    [
        (JavaEcosystem("kflux-lw-p01"), "VALIDATED", "java-validated", "quay.io/src:tag@sha256:abcd", None),
        (JavaEcosystem("kflux-lw-p01"), "REMEDIATED", "java-remediated", "quay.io/src:tag@sha256:abcd", None),
        (JavaEcosystem("kflux-lw-p01"), "NOVEL", "java-novel", "quay.io/src:tag@sha256:abcd", None),
        (PythonEcosystem("kflux-lw-p01"), "VALIDATED", "python-validated", "demo==1", "Validated"),
        (PythonEcosystem("kflux-lw-p01"), "REMEDIATED", "python-remediated", "demo==1", "Backport"),
        (PythonEcosystem("kflux-lw-p01"), "NOVEL", "python-novel", "demo==1", "Novel"),
        (PythonSdistEcosystem("kflux-lw-p01"), "MIRROR", "python-sdist-mirror", "demo==1", None),
    ],
)
def test_lw_pipeline_and_identity_share_target(eco, base_target, app, ref, build_type, suffix, monkeypatch):
    monkeypatch.setenv("BUILD_CONFIGS_REPO_URL", "https://example.test/build-configs.git")
    monkeypatch.setenv("PIPELINE_GIT_URL", "https://example.test/orchestrator.git")
    monkeypatch.setenv("PIPELINE_GIT_REVISION", "a" * 40)
    monkeypatch.setattr(
        "import_orchestrator.ecosystems.python_sdist.ecosystem.resolve_canonical_source",
        lambda package, version: {"type": "pypi-sdist"},
    )
    args = argparse.Namespace()
    target = f"{base_target}{suffix}"
    option = "artifact_type" if eco.name == "java" else "target"
    setattr(args, option, target)
    assert eco.targets[target].preserve_snapshot
    identity = eco.request_identity(ref, args)
    assert identity["target"] == (base_target.lower() if eco.name == "java" else base_target)
    assert eco.target_skip_release(target) is (not suffix)
    assert not eco.target_skip_release(target, app)
    manifest = eco.build_pipelinerun(ref, args)
    namespace = "lightwell-java-tenant" if eco.name == "java" else "lightwell-python-tenant"
    assert manifest["metadata"]["namespace"] == identity["namespace"] == namespace
    for label in ("application", "component"):
        assert manifest["metadata"]["labels"][f"appstudio.openshift.io/{label}"] == identity[label] == app
    assert identity["release_plan"] == (f"{app}-to-stage" if suffix else "")
    params = {p["name"]: p["value"] for p in manifest["spec"]["params"]}
    assert params["IMAGE"].split(":")[0] == f"quay.io/redhat-user-workloads/{namespace}/{app}/{app}"
    assert manifest["spec"]["taskRunTemplate"]["serviceAccountName"] == f"build-pipeline-{app}"
    if build_type:
        assert params["BUILD_TYPE"] == build_type


def test_environment_target_must_exist_on_selected_cluster(monkeypatch):
    monkeypatch.setenv("LIGHTWELL_PYTHON_TARGET", "NOVEL-STAGE")
    parser = argparse.ArgumentParser()
    PythonEcosystem("stone-prod-p01").register_cli(parser.add_subparsers())
    with pytest.raises(SystemExit):
        parser.parse_args(["python", "trigger", "demo==1"])
    args = parser.parse_args(["python", "trigger", "demo==1", "--target", "SCRATCH"])
    assert args.target == "SCRATCH"
    assert args.ecosystem.target_skip_release(args.target)


@pytest.mark.parametrize(
    ("ecosystem", "cluster", "default", "targets"),
    [
        (JavaEcosystem, "stone-prod-p01", "STAGE", {"STAGE", "VALIDATED", "REMEDIATED", "NOVEL"}),
        (
            PythonEcosystem,
            "stone-prod-p01",
            "REMEDIATED",
            {"VALIDATED", "VALIDATED-STAGE", "REMEDIATED", "NOVEL", "SCRATCH"},
        ),
        (PythonSdistEcosystem, "stone-prod-p01", "MIRROR", {"MIRROR", "MIRROR-STAGE", "SCRATCH"}),
        (PythonSdistEcosystem, "kflux-lw-p01", "MIRROR", {"MIRROR", "MIRROR-STAGE"}),
        (
            JavaEcosystem,
            "kflux-lw-p01",
            "VALIDATED",
            {"VALIDATED", "VALIDATED-STAGE", "REMEDIATED", "REMEDIATED-STAGE", "NOVEL", "NOVEL-STAGE"},
        ),
        (
            PythonEcosystem,
            "kflux-lw-p01",
            "REMEDIATED",
            {"VALIDATED", "VALIDATED-STAGE", "REMEDIATED", "REMEDIATED-STAGE", "NOVEL", "NOVEL-STAGE", "SCRATCH"},
        ),
    ],
)
def test_cluster_target_choices_and_defaults(ecosystem, cluster, default, targets):
    instance = ecosystem(cluster)
    assert instance.default_target == default
    assert set(instance.targets) == targets
    for name, target in instance.targets.items():
        assert target.preserve_snapshot == (cluster == "kflux-lw-p01" and name != "SCRATCH")
