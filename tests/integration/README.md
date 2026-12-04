# Integration tests

These tests run the real `orchestrator` command line against a real Kubernetes API server (a
[kind](https://kind.sigs.k8s.io/) cluster) while a fake platform plays the Tekton, Integration Service and
Release controllers. They exist to catch bugs that unit tests with mocked clients cannot: wrong API paths, labels
that never match, and loops that wait forever for something that will not arrive.

They are **not** end-to-end tests. Only the CRDs the orchestrator uses are installed (with permissive schemas),
no controller runs, and no pipeline executes. The tasks in the pipelines are not tested here. The CRDs also
have no status subresource, so a status written through the main resource is kept, where a real cluster would
drop it; the orchestrator only reads status, so this does not hide its bugs today.

## Running

Needs `kind` and `kubectl` on `PATH`, plus docker or podman (podman is detected when docker is absent).

| command                          | runs                                                    |
|----------------------------------|---------------------------------------------------------|
| `tox -e integration`             | everything below, on one cluster (this is what CI runs) |
| `tox -e integration-scenarios`   | only the scenarios: the loop while changing the orchestrator |
| `tox -e integration-harness`     | only the self-tests of `harness/`: run them when you change it |

The tests are deselected from the default `pytest` and `tox` runs. To select them directly:
`pytest tests/integration -m integration` (or `-m scenario`, `-m harness`).

Creating a cluster takes most of the time of a run. To skip it, create one once and reuse it; a cluster you
provide is never deleted by the tests:

```bash
kind create cluster --name dev
KIND_CLUSTER=dev pytest tests/integration -m scenario
kind delete cluster --name dev
```

The tests use a kubeconfig of their own and never change yours, so your current context stays put. A reused
cluster is found by name, whichever kubeconfig it was created with.

`KIND_EXPERIMENTAL_PROVIDER` is passed to kind as is. Each test gets its own namespace, so tests do not see
each other's objects.

## Layout

```
tests/integration/
  conftest.py       marks tests by directory (integration, scenario, harness) and exposes the fixtures
  scenarios/        one file per behavior; these are the tests to read first
  harness/          support code, and the self-tests that sit next to it
```

## Reading a scenario

A scenario states the Request as the exact arguments a user would type, and the platform's behavior in one line.
See `scenarios/test_successful_request.py`:

```python
RUN = ["python", "run", "ntplib==0.4.0", "--target", "REMEDIATED"]


def test_a_request_runs_to_release(cluster, orchestrate):
    cluster.has_release_plan("stage-plan", application=APPLICATION)
    cluster.behaves()  # every step succeeds

    outcome = orchestrate(*RUN)

    assert outcome.exit_code == 0
```

Each file starts with a table of its scenarios, and each test with a Given/When/Then docstring.

## Writing a scenario

A scenario gives the fake platform a behavior, runs a Request, and checks what happened. Add it to the file
for that behavior under `scenarios/` (or create one), and add a row to the table at the top of the file.

```python
def test_failing_integration_tests_stop_the_release(cluster, orchestrate):
    cluster.has_release_plan(application=APPLICATION)  # what exists in the cluster
    cluster.behaves(snapshot=Snapshot(tests="failed"))  # how the platform responds

    outcome = orchestrate("python", "run", "ntplib==0.4.0", "--target", "REMEDIATED")  # the Request

    assert outcome.exit_code == 1  # what the user sees
    assert outcome.phases[Phase.INTEGRATION_TESTS] is PhaseStatus.FAILED  # what was recorded
    assert cluster.releases_seen == []  # what happened in the cluster
```

Pass the Request exactly as a user would type it, and assert on what can be observed (exit code, stdout, phases,
objects in the cluster) rather than on internals. `behaves` makes every step succeed unless you say otherwise.
For setups it can't express, such as a run that has already failed or a Snapshot that was deleted, call the
individual verbs on `cluster`. Both are listed in the [reference](#reference).

## What `orchestrate` adapts

Only the environment, never the command: the cluster URL, every ecosystem's namespace, a temporary state
database, the settings the Python ecosystem requires (and clearing the ones that change behavior, so your shell
cannot leak in), and the loop's sleep, which becomes short and enforces a deadline.

## Debugging

- `TimeoutError: ... stuck loop?` means the orchestrator kept waiting for something the fake platform never
  produced. This is the failure the suite is built to catch; check which object the loop was waiting for.
- An error from the fake platform (for example an HTTP error with the API server's message) is re-raised in the
  test, so it appears as the failure and not as a timeout.
- `outcome.stderr` has the orchestrator's progress output; print it when a scenario fails unexpectedly.
- Set `KIND_CLUSTER` and use `kubectl --context kind-<name> get pipelineruns,snapshots,releases -A` to look at
  what was left behind (namespaces are deleted after each test, so inspect while it runs or add a pause).

## Reference

### `cluster.behaves(...)`

Starts the background platform. The reactor answers only objects that have no status, so anything a test
creates directly is left alone.

| argument      | values                                                                         |
|---------------|--------------------------------------------------------------------------------|
| `pipelinerun` | `SUCCEEDS`, `FAILS`, or `STALLS` (reports running and never finishes)          |
| `snapshot`    | `Snapshot(tests="passed" / "failed" / "pending" / "none")`, or `None` for none |
| `release`     | `SUCCEEDS`, `FAILS`, or `STALLS`                                               |

### `cluster` verbs and reads

| call                                              | does                                                           |
|---------------------------------------------------|----------------------------------------------------------------|
| `has_release_plan(name, application=, auto_release=)` | creates a ReleasePlan; `auto_release=False` marks it operator-driven |
| `pipelinerun(succeeded=, labels=)`                | creates a PipelineRun, optionally already succeeded or failed  |
| `complete_pipelinerun(name)` / `fail_pipelinerun(name)` | settles a PipelineRun                                    |
| `snapshot_for(pipelinerun, tests=)`               | creates the Snapshot Konflux derives from a build              |
| `progress_release(name)` / `complete_release(name)` / `fail_release(name)` | moves a Release along                 |
| `prune_pipelinerun(name)` / `prune_snapshot(name)` / `prune_release(name)` | deletes the object            |
| `pipelineruns()` / `snapshots()` / `releases()`   | lists what is in the cluster now                               |
| `releases_seen`                                   | every Release the reactor settled, even if since pruned        |

### `outcome`

| field       | holds                                                      |
|-------------|------------------------------------------------------------|
| `exit_code` | the command's exit code                                    |
| `payload`   | the JSON document printed on stdout                        |
| `phases`    | each recorded phase and its status, from the state database |
| `request`   | the Request as stored in the state database                |
| `stdout`    | the raw standard output                                    |
| `stderr`    | the progress output                                        |
