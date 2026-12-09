# Reconcile scope: dedup ongoing requests, reconcile history on demand

This proposal defines what the orchestrator does when the same input is submitted across
multiple invocations. It scopes reconciliation to work that is still in progress, and keeps
the decision of whether an artifact should be built out of the orchestrator.

## Status

Proposed. Follows ADR-0001 (fingerprinting and reconcile) and LWLP-6202.

## Problem

The orchestrator is meant to run from a scheduled job that receives the same set of
artifacts each time. It therefore needs to recognise work it has already handled, using the
Request fingerprint (ADR-0001), and avoid acting on it twice.

ADR-0001 reconcile adopts any Request whose fingerprint already exists on the cluster,
without distinguishing a Request that is still in progress from one that has reached a
terminal state. Those are two different concerns:

- **Not duplicating ongoing work.** While a build or release is in flight, a second
  invocation must reconcile onto it rather than start a parallel one.
- **Deciding whether to build an artifact.** Whether a finished artifact should be built
  again is a judgement about intent, not about cluster state.

Treating both with a single "adopt anything that matches" rule makes the orchestrator the
authority on both. In particular, a Request that has finished — whether it succeeded or
failed with no retries left — is adopted on every subsequent run and never acted on again.
This proposal separates the two concerns.

## Goals

1. **Never duplicate ongoing requests.** A resubmitted fingerprint that matches an
   in-progress Request reconciles onto it; no new PipelineRuns or Releases are created.
2. **Resume across invocations**, including when the database is lost between runs of a
   scheduled job.
3. **The orchestrator is not the judge of whether to build.** A deliberate submission is
   always honoured, even when the artifact has been built before and nothing has changed.

## Decision

Reconciliation is split into two modes. The Request fingerprint (ADR-0001) is unchanged.

### A. Dedup ongoing requests (default, in `run`)

Before triggering work, reconcile matches only **unfinished** Requests with the same
fingerprint. A Request is *finished* when its latest Attempt has reached a terminal state:
released successfully, or failed with no retriable path left (retries exhausted, or a
non-retriable error). A Request is *ongoing* in every other state — in intake, awaiting a
snapshot, awaiting integration tests, awaiting release, or failed with retry budget
remaining.

- An **ongoing** match is adopted: the invocation reconciles onto it and does not create
  duplicate resources (goal 1).
- A **finished** match is not adopted. A fingerprint whose Request has finished is handled
  as a new Request with a fresh retry budget. This keeps deliberate re-submission possible
  (goal 3) while still guaranteeing in-progress work is never duplicated.

### B. Reconcile from history (explicit CLI)

The `reconcile` command from ADR-0001 reconstructs state from the database and the cluster
for resume and database-loss recovery (goal 2). It gains an **`--until`** window flag so a
scheduled caller can bound how far back it reconciles — for example, only Requests from the
last hour — rather than replaying all history. The window defaults to **6 hours**; a caller
passes `--until` to widen or narrow it.

## Where build decisions live

Because mode A does not dedup finished work, deciding whether to build an artifact belongs
to the caller that submits it, not to the orchestrator:

- `calunga-python` emits new `versions` entries, producing one Request per new version.
- `calunga-javascript` detect resubmits when a recipe changes.
- `balor-fianna` submits a novel build by invoking `run` for a specific package version (for
  example, after pushing a new `novel-head/<version>` or `baseline/<version>` ref for that
  package); each such submission is the caller deciding to build.
- A rebuild that is not driven by a source change (for example, a build- or release-pipeline
  fix) is a deliberate resubmission by whoever owns that change.

Concretely, the orchestrator does not prevent a previously built artifact from being built
again. Gating that is the caller's responsibility, consistent with goal 3.

## Retry horizon

Under mode A, retries are scoped to a single ongoing Request's lifecycle, so there is no
need to time-bound retries. A scheduled caller that wants to limit how far back it looks
uses the `--until` window on mode B together with a resubmission.

## Out of scope

- Classifying which failures are retriable versus terminal. The "finished" predicate depends
  on that classification, but its details are covered by error triage (ADR-0001).
- Caller-side logic that decides when to submit or resubmit an artifact; that lives in detect
  and the ecosystem callers.
- Concurrency and locking between simultaneous orchestrator runs (as in ADR-0001).

## Implementation sketch

1. In reconcile and adoption, filter cluster matches to **unfinished** Requests. Define the
   "finished" predicate over the terminal AttemptPhase states.
2. Add `--until` to the `reconcile` command, defaulting the window to 6 hours.
3. Leave the `Fingerprint` and its golden test untouched.
