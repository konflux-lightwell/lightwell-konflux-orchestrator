"""Run the real ``orchestrator`` command line against the kind cluster, in this process.

A scenario passes the command's arguments exactly as a user would type them::

    outcome = orchestrate("python", "run", "ntplib==0.4.0", "--target", "REMEDIATED")

Only the environment is adapted, never the command:

* the environment variables the Python ecosystem reads are set, and the ones that could change its behavior
  are cleared, so a developer's shell cannot leak into a test;
* every cluster the command can select is pointed at the kind cluster, with no KubeArchive;
* any HTTP request to a host other than the local proxy fails the test, so an address the redirect missed
  can never reach a real cluster;
* every ecosystem's namespace, on every cluster, is the test's own namespace (the real ones are fixed names);
* the state database is a temporary file, passed with the command's own ``--db`` flag;
* the loop's sleep is replaced by a short one that also enforces a deadline and re-raises any error from the
  fake platform. A loop that never ends therefore fails the test with ``TimeoutError`` instead of hanging, and
  a fake that died fails it with its real error.

The command runs on the test's own thread, which is what the SQLite state database requires.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
import requests

from import_orchestrator import cli, clusters
from import_orchestrator.ecosystems import ECOSYSTEMS
from import_orchestrator.engine import orchestrator as orchestrator_module

from .cluster import FakeCluster
from .kind import UI_NS_BASE
from .outcome import Outcome

# Required by the Python ecosystem: where the build configuration lives. It is only passed to the pipeline as a
# parameter and nothing is cloned in these tests, so any valid HTTPS URL will do.
BUILD_CONFIGS_REPO_URL = "https://example.com/build-configs.git"
# Settings that change what the orchestrator does; cleared so the machine running the tests cannot affect it.
AMBIENT = ("BUILD_CONFIGS_REVISION", "BUILD_CONFIGS_LOCAL_PATH", "AI_ASSISTED", "AI_MODELS", "WHEEL_SERVER_URL")

LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})

DEFAULT_TIMEOUT = 60.0
POLL_SECONDS = 0.05  # replaces the real poll interval (30s by default)


class _Clock:
    """Stands in for the ``time`` module inside the orchestrator loop.

    Only ``sleep`` changes; everything else is the real ``time`` module, so new uses of it keep working.
    """

    def __init__(self, cluster: FakeCluster, timeout: float, guard: _LocalOnly):
        self._cluster = cluster
        self._guard = guard
        self._timeout = timeout
        self._deadline = time.monotonic() + timeout

    def sleep(self, _seconds: float) -> None:
        self._cluster.check()
        self._guard.check()
        if time.monotonic() > self._deadline:
            raise TimeoutError(f"the orchestrator did not reach a terminal state within {self._timeout}s (stuck loop?)")
        time.sleep(POLL_SECONDS)

    def __getattr__(self, name: str) -> Any:
        return getattr(time, name)


class LeakedRequestError(AssertionError):
    """An HTTP request went to a host other than the test cluster."""


class _LocalOnly:
    """Stands in for ``requests``' transport and refuses any request that does not go to the local proxy.

    The refusal is also recorded, so the test fails even if the orchestrator catches the error and carries on.
    """

    def __init__(self, send: Callable[..., requests.Response]):
        self._send = send
        self.leaked: list[str] = []

    def send(self, adapter: requests.adapters.HTTPAdapter, request: requests.PreparedRequest, **kwargs: Any):
        if urlsplit(request.url).hostname not in LOCAL_HOSTS:
            self.leaked.append(f"{request.method} {request.url}")
            raise LeakedRequestError(f"request outside the test cluster: {request.method} {request.url}")
        return self._send(adapter, request, **kwargs)

    def check(self) -> None:
        if self.leaked:
            raise LeakedRequestError(f"requests outside the test cluster: {self.leaked}")


@pytest.fixture
def state_db(tmp_path: Path) -> Path:
    """Where the orchestrator keeps its state during the test."""
    return tmp_path / "state.db"


@pytest.fixture
def orchestrate(
    cluster_api: str,
    namespace: str,
    cluster: FakeCluster,
    state_db: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> Callable[..., Outcome]:
    """Run the command line with the given arguments and return its :class:`Outcome`."""
    for name in AMBIENT:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BUILD_CONFIGS_REPO_URL", BUILD_CONFIGS_REPO_URL)
    monkeypatch.setenv("KONFLUX_TOKEN", "unused-behind-kubectl-proxy")
    # Every command looks its cluster up in this table, so redirecting its entries covers them all.
    test_cluster = clusters.ClusterEndpoints(api=cluster_api, ui_ns_base=UI_NS_BASE, archive_api="")
    for name in clusters.CLUSTERS:
        monkeypatch.setitem(clusters.CLUSTERS, name, test_cluster)
    monkeypatch.setattr(clusters, "KFLUX_LW_P01_PROXY", test_cluster)  # chosen when there is no token
    # Each ecosystem reads its namespace from its per-cluster targets when the command line is built.
    for ecosystem in ECOSYSTEMS:
        for name, targets in ecosystem.clusters.items():
            monkeypatch.setitem(ecosystem.clusters, name, replace(targets, namespace=namespace))
    guard = _LocalOnly(requests.adapters.HTTPAdapter.send)

    def send(adapter: requests.adapters.HTTPAdapter, request: requests.PreparedRequest, **kwargs: Any):
        return guard.send(adapter, request, **kwargs)

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)

    def run(*argv: str, timeout: float = DEFAULT_TIMEOUT) -> Outcome:
        monkeypatch.setattr(orchestrator_module, "time", _Clock(cluster, timeout, guard))
        monkeypatch.setattr(sys, "argv", ["orchestrator", "--db", str(state_db), *argv])
        capsys.readouterr()  # discard output from earlier calls in the same test
        exit_code = cli.main()
        captured = capsys.readouterr()
        guard.check()
        return Outcome.collect(exit_code, captured.out, captured.err, state_db)

    return run
