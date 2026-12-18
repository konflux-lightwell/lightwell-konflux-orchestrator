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


def test_wheels_step_fans_out_over_build_platforms():
    spec = _pipeline_spec(MULTIARCH_PIPELINE)
    tasks = _tasks(spec)
    # The static per-arch task pair is gone: one matrixed task serves any
    # number of platforms, including the single-platform retrocompat case.
    assert "fromager-build-wheels-secondary" not in tasks
    task = tasks["fromager-build-wheels"]
    reference = {param["name"]: param["value"] for param in task["taskRef"]["params"]}
    inputs = _inputs(task)
    assert task["taskRef"]["resolver"] == "bundles"
    assert reference["name"] == "python-fromager-build-wheels-remote"
    # The released 0.1 bundle from python-builder#185's tenant auto-release,
    # pinned by digest.
    assert reference["bundle"] == (
        "quay.io/light-factory/tekton-catalog/task-fromager-build-wheels-remote:0.1"
        "@sha256:f3f5db5250f0f1fe89e81c897de6009ac2d0c2e69af230103e8275ed02c08ba2"
    )
    assert "$(params." not in reference["bundle"]
    # AAP container/0.2 matrix shape: PLATFORM moves out of params and fans
    # out one taskrun per WHEELS_BUILD_PLATFORMS entry.
    assert task["matrix"] == {"params": [{"name": "PLATFORM", "value": ["$(params.WHEELS_BUILD_PLATFORMS)"]}]}
    assert "PLATFORM" not in inputs
    # The platform suffix follows the single mode switch, so the flags cannot
    # disagree: multi-arch mode suffixes every child, single-arch mode keeps
    # the canonical tag.
    assert inputs["IMAGE_APPEND_PLATFORM"] == "$(params.WHEELS_BUILD_INDEX)"
    assert inputs["PYTHON_BUILDER_IMAGE"] == "$(params.PYTHON_BUILDER_IMAGE)"
    assert inputs["SDISTS_ARTIFACT"] == "$(tasks.source-to-sdist.results.SDISTS_ARTIFACT)"


def test_index_merges_all_platform_artifacts():
    spec = _pipeline_spec(MULTIARCH_PIPELINE)
    task = _tasks(spec)["build-wheels-index"]
    reference = {param["name"]: param["value"] for param in task["taskRef"]["params"]}
    inputs = _inputs(task)
    assert task["taskRef"]["resolver"] == "bundles"
    assert reference["name"] == "build-image-index"
    assert "$(params." not in reference["bundle"]
    assert inputs["IMAGE"] == "$(params.IMAGE)"
    # The forwarding flag lets single-platform runs skip index generation and
    # reproduce python-build's output shape.
    assert inputs["ALWAYS_BUILD_INDEX"] == "$(params.WHEELS_BUILD_INDEX)"
    assert inputs["IMAGES"] == ["$(tasks.fromager-build-wheels.results.IMAGE_REF[*])"]
    assert task["runAfter"] == ["fromager-build-wheels"]
    # No static platform map: indexed references fail admission for shorter
    # arrays, so a map cannot survive the matrix. Index children carry empty
    # platform entries while the config stamping is reverted
    # (python-builder#204); self-description returns with python-builder#203
    # — still without a map.
    assert "IMAGE_PLATFORM_MAP" not in inputs


def test_defaults_are_multi_arch():
    spec = _pipeline_spec(MULTIARCH_PIPELINE)
    defaults = {param["name"]: param.get("default") for param in spec["params"]}
    # Multi-arch by default: a PipelineRun setting no platform params builds
    # both platforms and merges them into one OCI index. WHEELS_BUILD_INDEX
    # is the single mode switch; the dropped WHEELS_APPEND_PLATFORM flag
    # followed it, so the flags cannot disagree.
    assert defaults["WHEELS_BUILD_PLATFORMS"] == ["linux/x86_64", "linux-m2xlarge/arm64"]
    assert defaults["WHEELS_BUILD_INDEX"] == "true"
    assert "WHEELS_APPEND_PLATFORM" not in defaults


def test_single_arch_run_reproduces_production_shape():
    spec = _pipeline_spec(MULTIARCH_PIPELINE)
    tasks = _tasks(spec)
    # The single-arch mode is an explicit opt-in — a PipelineRun passing
    # WHEELS_BUILD_PLATFORMS: [linux/x86_64] and WHEELS_BUILD_INDEX: "false" —
    # and still reproduces the production python-build shape: the matrix fans
    # the one entry out to a single wheels taskrun, the platform suffix and
    # the index build both follow the same switch (so the sole artifact takes
    # the canonical tag with no suffix and the index step forwards it), and
    # every downstream consumer keeps reading the index step's scalars.
    wheels = tasks["fromager-build-wheels"]
    assert wheels["matrix"] == {"params": [{"name": "PLATFORM", "value": ["$(params.WHEELS_BUILD_PLATFORMS)"]}]}
    assert _inputs(wheels)["IMAGE_APPEND_PLATFORM"] == "$(params.WHEELS_BUILD_INDEX)"
    assert _inputs(tasks["build-wheels-index"])["ALWAYS_BUILD_INDEX"] == "$(params.WHEELS_BUILD_INDEX)"
    results = {result["name"]: result["value"] for result in spec["results"]}
    for result_name in ("IMAGE_URL", "IMAGE_DIGEST", "IMAGE_REF"):
        assert results[result_name] == f"$(tasks.build-wheels-index.results.{result_name})"


def test_attach_build_index_consumes_the_aggregate_manifest():
    spec = _pipeline_spec(MULTIARCH_PIPELINE)
    task = _tasks(spec)["attach-build-index"]
    reference = {param["name"]: param["value"] for param in task["taskRef"]["params"]}
    inputs = _inputs(task)
    # The released 0.3 bundle from fath-cuan#89's tenant auto-release (the
    # aggregate MANIFEST_ARTIFACT task), pinned by digest.
    assert task["taskRef"]["resolver"] == "bundles"
    assert reference["name"] == "attach-build-index"
    assert reference["bundle"] == (
        "quay.io/light-factory/tekton-catalog/task-attach-build-index:0.3"
        "@sha256:3a0de1ed39cae30d7939dfac50dc36fd8422d5c44bc7031f4a6ab732ec86d50c"
    )
    assert "$(params." not in reference["bundle"]
    # Matrixed wheels results flow in aggregate — the fath-cuan 0.3 task types
    # MANIFEST_ARTIFACT as an array and attaches the primary platform's entry.
    assert inputs["MANIFEST_ARTIFACT"] == ["$(tasks.fromager-build-wheels.results.MANIFEST_ARTIFACT[*])"]
    assert inputs["IMAGE_REF"] == "$(tasks.build-wheels-index.results.IMAGE_REF)"
    assert inputs["FATH_CUAN_IMAGE"] == "$(params.FATH_CUAN_IMAGE)"
    when = task["when"][0]
    assert when["input"] == "$(params.BUILD_TYPE)"
    assert when["operator"] == "notin"
    assert when["values"] == ["Scratch"]


def test_downstream_consumes_the_index_scalars():
    spec = _pipeline_spec(MULTIARCH_PIPELINE)
    tasks = _tasks(spec)
    results = {result["name"]: result["value"] for result in spec["results"]}

    scan = _inputs(tasks["clamav-scan"])
    assert scan["image-digest"] == "$(tasks.build-wheels-index.results.IMAGE_DIGEST)"
    assert scan["image-url"] == "$(tasks.build-wheels-index.results.IMAGE_URL)"

    attach_inputs = _inputs(tasks["attach-build-index"])
    assert attach_inputs["IMAGE_REF"] == "$(tasks.build-wheels-index.results.IMAGE_REF)"

    for result_name in ("IMAGE_URL", "IMAGE_DIGEST", "IMAGE_REF"):
        assert results[result_name] == f"$(tasks.build-wheels-index.results.{result_name})"
    assert results["BUILD_INDEX_ATTACHED_REF"] == ("$(tasks.attach-build-index.results.BUILD_INDEX_ATTACHED_REF)")
    assert results["BUILD_INDEX_DIGEST"] == "$(tasks.attach-build-index.results.BUILD_INDEX_DIGEST)"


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
