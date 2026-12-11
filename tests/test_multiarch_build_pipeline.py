"""Contract tests for the standalone multi-arch wheels test pipeline.

The production python-build pipeline is deliberately untouched by the
multi-arch experiment: python-build-multi-arch.yaml is a separate pipeline
exercised only through manually submitted PipelineRuns (Konflux tenants
cannot create Pipeline objects). These tests pin both halves of that
contract: the new pipeline's wiring, and the invariant the production
pipeline keeps its single-arch shape.
"""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
MULTIARCH_DIR = ROOT / "tekton/pipelines/python-build-multi-arch"
MULTIARCH_PIPELINE = MULTIARCH_DIR / "python-build-multi-arch.yaml"
MANUAL_RUN = MULTIARCH_DIR / "manual-test-pipelinerun.yaml"
PRODUCTION_PIPELINE = ROOT / "tekton/pipelines/python-build/python-build.yaml"


class UniqueKeyLoader(yaml.SafeLoader):
    """YAML loader that rejects duplicate mapping keys instead of silently overwriting."""

    def construct_mapping(self, node, deep=False):
        mapping = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in mapping:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    f"found duplicate key {key!r}",
                    key_node.start_mark,
                )
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, UniqueKeyLoader.construct_mapping)


def _document(path):
    return yaml.load(path.read_text(), Loader=UniqueKeyLoader)


def _pipeline_spec(path):
    return _document(path)["spec"]


def _tasks(spec):
    return {task["name"]: task for task in spec["tasks"]}


def _inputs(task):
    return {param["name"]: param["value"] for param in task["params"]}


def test_parameter_and_result_names_are_unique():
    spec = _pipeline_spec(MULTIARCH_PIPELINE)
    scopes = [("pipeline", spec)]
    for task in spec["tasks"]:
        scopes.append((task["name"], task))
        scopes.append((f"{task['name']}.taskRef", task.get("taskRef", {})))
    for scope, definition in scopes:
        for field in ("params", "results"):
            names = [entry["name"] for entry in definition.get(field, [])]
            assert len(names) == len(set(names)), f"Duplicate {field} names in {scope}: {names}"


def test_wheels_steps_resolve_the_remote_task_from_the_pr_branch():
    spec = _pipeline_spec(MULTIARCH_PIPELINE)
    for name, platform_index in (
        ("fromager-build-wheels", 0),
        ("fromager-build-wheels-secondary", 1),
    ):
        task = _tasks(spec)[name]
        reference = {param["name"]: param["value"] for param in task["taskRef"]["params"]}
        inputs = _inputs(task)
        assert task["taskRef"]["resolver"] == "git"
        assert reference["url"] == "https://github.com/fabriziosta/python-builder"
        assert reference["revision"] == "fromager-build-wheels-remote"
        assert reference["pathInRepo"] == (
            "tekton/tasks/python-fromager-build-wheels-remote/0.1/python-fromager-build-wheels-remote.yaml"
        )
        assert all("$(params." not in value for value in reference.values())
        assert inputs["PLATFORM"] == f"$(params.WHEELS_BUILD_PLATFORMS[{platform_index}])"
        assert inputs["IMAGE_APPEND_PLATFORM"] == "true"
        assert inputs["PYTHON_BUILDER_IMAGE"] == "$(params.PYTHON_BUILDER_IMAGE)"
        assert inputs["SDISTS_ARTIFACT"] == "$(tasks.source-to-sdist.results.SDISTS_ARTIFACT)"


def test_index_merges_both_platform_artifacts():
    spec = _pipeline_spec(MULTIARCH_PIPELINE)
    task = _tasks(spec)["build-wheels-index"]
    reference = {param["name"]: param["value"] for param in task["taskRef"]["params"]}
    inputs = _inputs(task)
    assert task["taskRef"]["resolver"] == "bundles"
    assert reference["name"] == "build-image-index"
    assert "$(params." not in reference["bundle"]
    assert inputs["IMAGE"] == "$(params.IMAGE)"
    assert inputs["ALWAYS_BUILD_INDEX"] == "true"
    assert inputs["IMAGES"] == [
        "$(tasks.fromager-build-wheels.results.IMAGE_REF)",
        "$(tasks.fromager-build-wheels-secondary.results.IMAGE_REF)",
    ]
    # Wheels artifacts are ORAS OCI images with empty configs, so the index
    # must pin each child's os/arch explicitly.
    assert inputs["IMAGE_PLATFORM_MAP"] == [
        "$(tasks.fromager-build-wheels.results.IMAGE_REF)=linux/amd64",
        "$(tasks.fromager-build-wheels-secondary.results.IMAGE_REF)=linux/arm64",
    ]


def test_downstream_consumes_the_index_scalars():
    spec = _pipeline_spec(MULTIARCH_PIPELINE)
    tasks = _tasks(spec)
    results = {result["name"]: result["value"] for result in spec["results"]}

    scan = _inputs(tasks["clamav-scan"])
    assert scan["image-digest"] == "$(tasks.build-wheels-index.results.IMAGE_DIGEST)"
    assert scan["image-url"] == "$(tasks.build-wheels-index.results.IMAGE_URL)"

    attach = tasks["attach-build-index"]
    attach_inputs = _inputs(attach)
    assert attach_inputs["IMAGE_REF"] == "$(tasks.build-wheels-index.results.IMAGE_REF)"
    assert attach_inputs["MANIFEST_ARTIFACT"] == "$(tasks.fromager-build-wheels.results.MANIFEST_ARTIFACT)"
    when = attach["when"][0]
    assert when["input"] == "$(params.BUILD_TYPE)"
    assert when["operator"] == "notin"
    assert when["values"] == ["Scratch"]

    for result_name in ("IMAGE_URL", "IMAGE_DIGEST", "IMAGE_REF"):
        assert results[result_name] == f"$(tasks.build-wheels-index.results.{result_name})"


def test_manual_pipelinerun_is_submit_ready():
    spec = _pipeline_spec(MULTIARCH_PIPELINE)
    run = _document(MANUAL_RUN)
    declared = {param["name"] for param in spec["params"]}
    required = {param["name"] for param in spec["params"] if param.get("default") is None}
    passed = {param["name"] for param in run["spec"]["params"]}
    assert required <= passed, f"manual run misses required params: {sorted(required - passed)}"
    assert passed <= declared, f"manual run passes unknown params: {sorted(passed - declared)}"

    reference = {param["name"]: param["value"] for param in run["spec"]["pipelineRef"]["params"]}
    assert reference["pathInRepo"] == "tekton/pipelines/python-build-multi-arch/python-build-multi-arch.yaml"
    assert run["spec"]["workspaces"] == [{"name": "git-auth", "secret": {"secretName": "lightwell-builds-git-auth"}}]
    assert run["spec"]["taskRunTemplate"]["serviceAccountName"] == "build-pipeline-python-scratch-build"
    assert run["metadata"]["labels"]["appstudio.openshift.io/application"] == "python-scratch-build"
    values = {param["name"]: param["value"] for param in run["spec"]["params"]}
    # No placeholder params may ship in a submit-ready run; build-configs point
    # at calunga-python, matching the production python-sdist-ingest default.
    assert "replace-me" not in values.values()
    assert values["BUILD_CONFIGS_REPO_URL"] == (
        "https://gitlab.cee.redhat.com/lightwell/lightwell-builds/build-configs/calunga-python"
    )


def test_production_python_build_stays_single_arch():
    spec = _pipeline_spec(PRODUCTION_PIPELINE)
    tasks = _tasks(spec)
    # The multi-arch plumbing must not leak into the production pipeline.
    assert "fromager-build-wheels-secondary" not in tasks
    assert "build-wheels-index" not in tasks
    wheels = tasks["fromager-build-wheels"]
    assert wheels["taskRef"]["resolver"] == "bundles"
    reference = {param["name"]: param["value"] for param in wheels["taskRef"]["params"]}
    assert reference["name"] == "python-fromager-build-wheels"
    declared = {param["name"] for param in spec["params"]}
    assert "WHEELS_BUILD_PLATFORMS" not in declared


def test_multiarch_pipeline_has_no_unbound_parameters_or_workspaces():
    spec = _pipeline_spec(MULTIARCH_PIPELINE)
    parameters = {param["name"] for param in spec["params"]}
    references = set(re.findall(r"\$\(params\.([\w-]+)\)", yaml.safe_dump(spec)))
    assert references <= parameters

    workspaces = {workspace["name"] for workspace in spec["workspaces"]}
    assert workspaces == {"git-auth"}
    tasks = _tasks(spec)
    for task in tasks.values():
        for binding in task.get("workspaces", []):
            assert binding["workspace"] in workspaces
        assert set(task.get("runAfter", [])) <= tasks.keys()
