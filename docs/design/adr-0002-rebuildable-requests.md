# Rebuildable requests: fold the source revision into the fingerprint

## Status

Proposed. Follows ADR-0001 (fingerprinting + reconcile) and LWLP-6202. Precondition for
safely re-landing reconcile (PR #182, reverted in #192).

## Problem

The Request fingerprint (ADR-0001) is `namespace, application, component, pipeline,
release_plan, target, artifact`. `artifact` is a stable string (eg `pyyaml==1.0.1`) and
`pipeline` is a prefix name, so neither changes when a package's source is fixed in place.
Reconcile then adopts the existing build, and a retry-exhausted package stays blocked.
That gap forced the #182 revert.

## Decision

Add **`source_ref`**, the commit of the code actually built, to the Request identity and
to `Fingerprint.hash()`. A new commit is a new Request with a fresh retry budget. The same
commit reuses the Request, so resume and dedup still work. "Blocked" attaches to a revision.

That fresh budget applies when a caller submits the `package==version` again.
`calunga-javascript` detect already resubmits on a recipe change. `calunga-python` emits
new `versions` entries only, so a Python fix waits for another caller.

`source_ref` is the commit of the smallest unit that warrants a rebuild. Each ecosystem
resolves it; the engine stays neutral.

| Ecosystem | `source_ref` |
|-----------|--------------|
| **python** | `git ls-remote` of the ref `python-build` clones on `pypi.org-<name>`: `--builds-tag` / `--builds-ref`, default `<name>/<version>`. The same mirror also has `baseline/<version>` and `novel-head/<version>` (balor-fianna); those count when the caller passes them. This commit is the Snapshot `source.git.revision`. |
| **javascript** | `git log -1 -- packages/<name>/<version>/` in `calunga-javascript` at `--source-revision` (CI: `$CI_COMMIT_SHA`, default `main`). The clone revision is shared, so the subtree commit is the per-package signal. |
| **java**, **python-sdist** | `""`. Java's artifact is already a digest. python-sdist creates the mirror commit, so there is no ref yet. |

`Fingerprint.hash()` appends `source_ref` only when it is non-empty, so Java, python-sdist,
and existing Requests keep their label. Python and JavaScript labels change once on rollout.

## Reconcile and detect

With `source_ref` in the fingerprint, reconcile adopts only a build of the same revision.
Re-landing #182 depends on this ADR.

`calunga-javascript` CI passes `--source-revision $CI_COMMIT_SHA`, so a recipe change
arrives as a new `source_ref`. Python CI does not surface an in-place version edit or a
balor-fianna push onto `baseline/` or `novel-head/`.

## Out of scope

- `calunga-python` detect for same-version edits, and a balor-fianna resubmit after those tag pushes.
- Rewiring JavaScript so Snapshot `source.git.revision` is per-package.
- A pipeline or task-bundle digest as a rebuild trigger.

## Implementation sketch

1. Add `source_ref` to `Fingerprint.hash()` (append when non-empty) and to the golden test.
2. Add it to `build_request_identity` and the store unique key. `source_repo` is the repo URL and stays out of the hash.
3. Resolvers as in the table. A resolution failure fails ingest.
