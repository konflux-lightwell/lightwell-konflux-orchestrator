"""The kind harness provides a working API server, and leaves the user's kubeconfig alone."""

from __future__ import annotations

import json
import os
from pathlib import Path

from import_orchestrator.clients import KubeClient

from .kind import Kind


def test_client_creates_and_reads_a_pipelinerun(kube: KubeClient, kind_cluster: Kind, namespace: str) -> None:
    name = kube.create_pipelinerun(
        {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {"generateName": "smoke-"},
            "spec": {"pipelineRef": {"name": "noop"}},
        }
    )
    assert name and name.startswith("smoke-")

    # No controller is installed, so the run has no status yet: there is nothing to report.
    assert kube.get_pipelinerun_status(name) is None

    # Play the controller: mark the run Succeeded.
    patch = {"status": {"conditions": [{"type": "Succeeded", "status": "True"}]}}
    kind_cluster.kubectl(
        "--namespace", namespace, "patch", "pipelinerun", name, "--type=merge", "--patch", json.dumps(patch)
    )
    status = kube.get_pipelinerun_status(name)
    assert status is not None and status.is_successful


def test_the_users_kubeconfig_is_not_touched(kind_cluster: Kind) -> None:
    users = [Path(p).expanduser() for p in os.environ.get("KUBECONFIG", "~/.kube/config").split(os.pathsep) if p]

    assert kind_cluster.kubeconfig not in users
    assert kind_cluster.context in kind_cluster.kubeconfig.read_text()
    if not os.environ.get("KIND_CLUSTER"):  # a reused cluster may well be in the user's config already
        for path in users:
            assert not path.is_file() or kind_cluster.context not in path.read_text()
