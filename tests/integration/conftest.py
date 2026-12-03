"""Integration-test configuration: marks the tests here by kind and exposes the harness fixtures.

Everything under tests/integration is ``integration`` (deselected by default). On top of that, tests under
``scenarios/`` are ``scenario`` and tests under ``harness/`` are ``harness``, so the two can be run apart.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from .harness.cluster import cluster
from .harness.kind import cluster_api, kind_cluster, kube, namespace
from .harness.orchestrate import orchestrate, state_db

__all__ = ["cluster", "cluster_api", "kind_cluster", "kube", "namespace", "orchestrate", "state_db"]

_HERE = Path(__file__).parent
_SCENARIOS = _HERE / "scenarios"
_HARNESS = _HERE / "harness"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark each test under tests/integration by the directory it lives in."""
    for item in items:
        if _HERE not in item.path.parents:
            continue
        item.add_marker(pytest.mark.integration)
        if _SCENARIOS in item.path.parents:
            item.add_marker(pytest.mark.scenario)
        elif _HARNESS in item.path.parents:
            item.add_marker(pytest.mark.harness)
