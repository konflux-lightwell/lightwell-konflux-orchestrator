# Multi-architecture python wheels pipeline (design)

## Summary

The python wheel lane builds every package single-arch (amd64) today. This design adds
amd64+arm64 wheel builds through a **Tekton matrix** — one wheels task fanned out per
platform, merged into a single OCI index — without changing the production
`python-build` pipeline until the whole path is proven end-to-end. It covers the
pipeline definition (`python-build-multi-arch`), the aggregate-only rule that shapes
every matrixed-result consumer (including the `attach-build-index` 0.3 change in
fath-cuan), and how the **python-builder CLI image** is referenced by the pipeline.

## Background

The production pipeline (`tekton/pipelines/python-build/python-build.yaml`, v0.2) is
deliberately single-arch and stays byte-identical to `main`, guarded by
`test_production_python_build_stays_single_arch`:
`clone-lightwell-builds → source-to-sdist → fromager-build-wheels → clamav-scan →
attach-build-index`, all tasks digest-pinned bundles. The multi-arch variant is a
**separate pipeline**; pipelines are submitted as `spec.pipelineSpec` (no Pipeline
objects), so adopting it is an orchestrator image rebuild + file swap — adoption is
covered in the rollout plan below.

## Goals

1. Build wheels on amd64 **and** arm64 in one PipelineRun, one component image per
   Snapshot (the multi-arch **index**).
2. Accept any platform count — including a single `linux/x86_64` entry — with
   single-arch runs reproducing today's production output.
3. No downstream contract change: every consumer after the index step (clamav,
   attach-build-index, pipeline results, release) keeps consuming scalars.
4. Production adoption behind explicit, per-target opt-in — never a silent flip.

Non-goals: s390x/ppc64le (until python-builder ships images for them), changing
RPAs/policies/service accounts, and release-side index handling (separate gates,
below).

## Design

### 1. Matrix fan-out over platforms

The wheels step of `python-build-multi-arch` is **one task** with a matrix
(AAP `container/0.2` shape):

```yaml
matrix:
  params:
    - name: PLATFORM
      value:
        - $(params.WHEELS_BUILD_PLATFORMS)   # array; one taskrun per entry
```

- `WHEELS_BUILD_PLATFORMS` (array, default `[linux/x86_64, linux-m2xlarge/arm64]`): the
  first entry is the **primary platform**. `linux/x86_64` runs in-cluster on an MPC localhost;
  `linux-m2xlarge/arm64` runs on an MPC-provisioned remote VM (SSH/rsync of workdir +
  SA registry credentials, `podman run $(params.PYTHON_BUILDER_IMAGE)`).
- The old dual-task design (`WHEELS_BUILD_PLATFORMS[0]` / `[1]` hardcoded) failed
  admission for 1-element arrays — *"non-existent param references"* — which is the
  retrocompat bug this design removes. The matrix accepts any count.

**The rule that shapes everything downstream:** results of a matrixed task become
arrays, and Tekton allows only **aggregate `[*]` consumption** (proven live: a
`MANIFEST_ARTIFACT[0]` reference was rejected with *"A matrixed pipelineTask can only
be consumed in aggregate using [*] notation"*). Every consumer therefore either takes
an array param or goes through the non-matrixed index step.

### 2. One mode switch: `WHEELS_BUILD_INDEX`

A single string param (default `"true"`) selects the mode; the platform tag suffix
follows it by construction (`IMAGE_APPEND_PLATFORM: $(params.WHEELS_BUILD_INDEX)`), so
the two flags cannot disagree (review fix — the former `WHEELS_APPEND_PLATFORM` is
gone):

- `"true"` (the default) — every platform publishes a **platform-suffixed** artifact;
  `build-wheels-index` (build-image-index 0.4.1) merges them into ONE multi-arch OCI
  index on the canonical `IMAGE` tag. Required when more than one platform is listed.
- `"false"` — single-arch mode: the sole artifact takes the canonical tag and the index
  step **forwards** the child's `IMAGE_DIGEST`/`IMAGE_REF`: output is digest-identical
  to production `python-build`, except `IMAGE_URL` takes build-image-index's
  repository-only form instead of `repo:tag` (nothing consumed the tag form; the delta
  is soaked on the stage lane before any production file swap). A single-arch run is
  an explicit opt-in (one platform + `"false"`), pinned by
  `test_single_arch_run_reproduces_production_shape`.

All downstream consumers — clamav-scan, attach-build-index, pipeline results — read
the index step's scalars, so the release contract keeps its shape whether the run is
single- or multi-arch.

### 3. Index children and platform metadata

Wheels artifacts are ORAS-published OCI images with **empty configs**, so
build-image-index cannot infer a child's platform — the index children carry **empty
`"platform"` entries**. A static `IMAGE_PLATFORM_MAP` cannot replace inference under
a matrix (indexed references fail admission for shorter arrays; PipelineRun params
cannot reference task results). Making children self-describe (stamping the OCI
config with the build platform at push time) is a python-builder change and is
**out of scope for this design**; any future stamping must also keep
`task-clamav-scan` classifying the artifacts as artifacts rather than container
images. Until self-description exists, per-child `os`/`architecture` metadata is
absent and platform-specific pulls of the index are not supported — the index is
consumed as a single digest.

### 4. The build index: aggregate `MANIFEST_ARTIFACT` (fath-cuan 0.3)

`attach-build-index` 0.2 takes a **scalar** `MANIFEST_ARTIFACT` — one Trusted Artifact
URI of the wheels build manifest (produced/cached PURL lists). Under the matrix there
is one per platform, and the aggregate-only rule leaves no legal scalar wiring:
`[*]` into a string param would silently fan the attach task out per platform, and an
empty manifest would attach a degraded index that still looks authoritative.

[fath-cuan#89](https://github.com/konflux-lightwell/fath-cuan/pull/89) types the param
as an **array** (task 0.3): the pipeline binds
`MANIFEST_ARTIFACT: [$(tasks.fromager-build-wheels.results.MANIFEST_ARTIFACT[*])]`,
the task restores and attaches the **first entry (primary platform)** — PURL lists are
`pkg:pypi` name/version pairs, arch-agnostic — and the fath-cuan CLI is untouched
(`--manifest-artifact` was only ever a presence selector). The pipeline resolves the
released `task-attach-build-index:0.3@sha256:3a0de1ed…` bundle; the interim
git-resolver wiring (SHA-pinned, never a mutable branch — a branch would let branch
pushers control code running with the production credentials) was retired once
#89's auto-release published the bundle.

### 5. Referencing the python-builder CLI image

The python-builder CLI image (`quay.io/light-factory/python-builder-cli`) carries the
Lightwell task CLIs (`lightwell-build-wheels`, `lightwell-source-to-sdist`). The
pipeline's `PYTHON_BUILDER_IMAGE` param (digest-pinned default) feeds
`source-to-sdist` and the wheels task; on MPC remote VMs the image is pulled by
`podman`, so the reference **must be a multi-arch index** — the legacy amd64-only pin
cannot serve remote arm64 legs. The orchestrator emits the param only when its
`--python-builder-image` flag is set (`ecosystems/python/pipelinerun.py`); otherwise
the YAML default applies.

- The multi-arch pipeline default is
  `quay.io/light-factory/python-builder-cli@sha256:eccc6a4e…` (built from
  python-builder main `4964ae5`): multi-arch amd64+arm64.
- Digest bumps are a release-driven, ordered step: python-builder merge → auto-release
  to `quay.io/light-factory` (releases have lagged main by days — poll the quay tag
  API, don't assume) → bump the pipeline default; task-bundle moves additionally
  update the digest assertions in `tests/test_multiarch_build_pipeline.py`.

### 6. Task bundle versioning and release wiring

The tasks consumed by the pipeline are versioned Tekton task bundles built via
`tekton-bundle-builder-oci-ta`:

| Bundle | Source repo · context | Version in this pipeline |
| --- | --- | --- |
| `task-source-to-sdist` | python-builder · `tekton/tasks/source-to-sdist/0.2` | `0.2@sha256:4cc15c18…` |
| `task-fromager-build-wheels-remote` | python-builder · `tekton/tasks/python-fromager-build-wheels-remote/0.1` | `0.1@sha256:f3f5db52…` |
| `task-attach-build-index` | fath-cuan · `tekton/task/attach-build-index/0.3` | `0.3@sha256:3a0de1ed…` (released by #89) |

Two wiring facts govern every version bump:

1. **PR builds are triggered by the in-repo `.tekton` PaC templates** (CEL path
   filters + `path-context`), not by konflux-release-data. A new task version must
   move both the templates and the tenants-config component context.
2. **The release side is konflux-release-data**: component `source.context` bump +
   RPA `product_version` and release tags on
   `quay.io/light-factory/tekton-catalog/task-<name>`. For 0.3 this is
   [konflux-release-data!26639](https://gitlab.cee.redhat.com/releng/konflux-release-data/-/merge_requests/26639),
   ordered **after** fath-cuan#89 so the `0.3` directory exists on main when the
   component points at it.

## Rollout plan

Gates between the pipeline merge and production multi-arch:

1. **Pipeline merge** — after one green multi-arch run.
2. **Orchestrator param plumbing** — the manifest builder emits a fixed param list;
   `WHEELS_BUILD_PLATFORMS` / `WHEELS_BUILD_INDEX` need CLI flags (or per-target
   defaults), emitting `WHEELS_*` only when non-default. Until then a baked-in
   multi-arch pipeline runs retrocompat single-arch.
3. **Integration tests become index-aware** — `python-verify-wheel`'s
   `package-version-check`/`wheel-check` read `dev.lightwell.*` annotations that live
   on per-platform children, not the index digest; they must detect an index and fan
   out over `manifests[]` (fails closed today).
4. **Release-side extract-filter** — the extract-filter pulls wheels from the
   component image; it must pull each index child and dedupe by filename with
   hash-equality.

Adoption is per target, never fleet-wide, and converges by replacing
`python-build.yaml`'s content **keeping `metadata.name: python-build`** (the
`dev.lightwell.pipeline: python-build` annotation and orchestrator fingerprint must
stay stable), then deleting the separate multi-arch file.

## References

- Pipeline + tests: `tekton/pipelines/python-build-multi-arch/`, `tests/test_multiarch_build_pipeline.py` (this PR)
- fath-cuan: [PR #89](https://github.com/konflux-lightwell/fath-cuan/pull/89) (aggregate `MANIFEST_ARTIFACT`, 0.3) — merged
- konflux-release-data: [!26639](https://gitlab.cee.redhat.com/releng/konflux-release-data/-/merge_requests/26639) (0.3 onboarding) — merged
- Diagrams corpus: `202612-lightwell-multiarch-rollout`, `202612-lightwell-konflux-orchestrator`, `202612-lightwell-konflux-cluster` (internal)
