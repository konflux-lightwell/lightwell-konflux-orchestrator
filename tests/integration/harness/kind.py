"""A real Kubernetes API server for integration tests, provided by kind.

Only the CRDs the orchestrator uses are installed (permissive schemas, see ``crds/``). No Tekton or Konflux
controllers run, so nothing executes: tests play the controllers by creating and patching objects.

The orchestrator's client authenticates with a bearer token and cannot use kind's client certificates, so the
tests talk to the cluster through ``kubectl proxy``, which handles credentials and serves plain HTTP.

Every ``kind`` and ``kubectl`` call uses a kubeconfig of its own, created for the session. The user's
kubeconfig (``$KUBECONFIG`` or ``~/.kube/config``) is never read or changed, so its current context stays
put and a production config cannot be edited by a test run.

Environment:
  KIND_CLUSTER                 reuse this existing kind cluster; it is not deleted afterwards. It is found
                               through the container runtime, whatever kubeconfig it was created with
  KIND_EXPERIMENTAL_PROVIDER   passed to kind; defaults to ``podman`` when docker is absent
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml

from import_orchestrator.clients import KubeClient

CRD_DIR = Path(__file__).parent / "crds"
# The Konflux UI only appears in links the orchestrator logs; nothing is fetched from it.
UI_NS_BASE = "https://konflux-ui.invalid/ns"


def run(*cmd: str, env: dict[str, str] | None = None) -> str:
    """Run a command and return its stdout; raise ``RuntimeError`` with its stderr on failure."""
    result = subprocess.run(cmd, capture_output=True, text=True, check=False, env=env)
    if result.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed ({result.returncode}): {result.stderr.strip()}")
    return result.stdout


class Kind:
    """Runs ``kind`` and ``kubectl`` against one cluster, through the session's own kubeconfig."""

    def __init__(self, cluster: str, kubeconfig: Path):
        self.cluster = cluster
        self.kubeconfig = kubeconfig
        self.context = f"kind-{cluster}"
        self.env = dict(os.environ, KUBECONFIG=str(kubeconfig))  # also covers any call that misses the flag
        if "KIND_EXPERIMENTAL_PROVIDER" not in self.env and not shutil.which("docker") and shutil.which("podman"):
            self.env["KIND_EXPERIMENTAL_PROVIDER"] = "podman"

    def kind(self, *args: str) -> str:
        return run("kind", *args, "--name", self.cluster, env=self.env)

    def kubectl(self, *args: str) -> str:
        return run("kubectl", "--kubeconfig", str(self.kubeconfig), "--context", self.context, *args, env=self.env)

    def kubectl_cmd(self, *args: str) -> list[str]:
        """The command line for a long-running ``kubectl``, such as ``proxy``."""
        return ["kubectl", "--kubeconfig", str(self.kubeconfig), "--context", self.context, *args]


def _warm_up_crds(k8s: Kind, timeout: float = 60.0) -> None:
    """Wait until each custom resource can actually be listed.

    ``Established`` only means the CRD is registered. The API server initialises each resource's storage
    lazily and answers 429 until then, which on a slow runner lands on whichever request comes first.
    """
    for crd in sorted(CRD_DIR.glob("*.yaml")):
        resource = yaml.safe_load(crd.read_text())["metadata"]["name"]  # e.g. releases.appstudio.redhat.com
        deadline = time.monotonic() + timeout
        while True:
            try:
                k8s.kubectl("get", resource, "--namespace", "default")
                break
            except RuntimeError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(1)


@pytest.fixture(scope="session")
def kind_cluster(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Kind]:
    """Yield a kind cluster with the test CRDs installed and ready."""
    for tool in ("kind", "kubectl"):
        if not shutil.which(tool):
            pytest.skip(f"{tool} not found on PATH")

    existing = os.environ.get("KIND_CLUSTER")
    k8s = Kind(existing or f"orch-it-{uuid.uuid4().hex[:8]}", tmp_path_factory.mktemp("kind") / "kubeconfig")
    try:  # a create that fails or is interrupted half-way still has its cluster deleted
        if existing:
            k8s.kubeconfig.write_text(k8s.kind("get", "kubeconfig"))
        else:
            k8s.kind("create", "cluster", "--kubeconfig", str(k8s.kubeconfig), "--wait", "120s")
        for crd in sorted(CRD_DIR.glob("*.yaml")):
            k8s.kubectl("apply", "-f", str(crd))
        k8s.kubectl("wait", "--for=condition=Established", "--timeout=60s", "crd", "--all")
        _warm_up_crds(k8s)
        yield k8s
    finally:
        if not existing:
            k8s.kind("delete", "cluster", "--kubeconfig", str(k8s.kubeconfig))


@pytest.fixture(scope="session")
def cluster_api(kind_cluster: Kind) -> Iterator[str]:
    """Yield the URL of an authenticated, plain-HTTP ``kubectl proxy`` to the cluster."""
    proc = subprocess.Popen(
        kind_cluster.kubectl_cmd("proxy", "--port=0"),
        env=kind_cluster.env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        assert proc.stdout is not None
        line = proc.stdout.readline()
        match = re.search(r"127\.0\.0\.1:(\d+)", line)
        if not match:
            raise RuntimeError(f"kubectl proxy did not start: {line!r}")
        yield f"http://127.0.0.1:{match.group(1)}"
    finally:
        proc.terminate()
        proc.wait(timeout=10)


@pytest.fixture
def namespace(kind_cluster: Kind) -> Iterator[str]:
    """Yield a fresh namespace, deleted after the test."""
    name = f"it-{uuid.uuid4().hex[:8]}"
    kind_cluster.kubectl("create", "namespace", name)
    try:
        yield name
    finally:
        kind_cluster.kubectl("delete", "namespace", name, "--wait=false")


@pytest.fixture
def kube(cluster_api: str, namespace: str, monkeypatch: pytest.MonkeyPatch) -> KubeClient:
    """A real ``KubeClient`` pointed at the kind cluster, scoped to the test namespace."""
    monkeypatch.setenv("KONFLUX_TOKEN", "unused-behind-kubectl-proxy")
    return KubeClient(namespace, cluster_api, ui_ns_base=UI_NS_BASE)
