"""Polling helper for tests that wait on a background reactor."""

from __future__ import annotations

import time
from collections.abc import Callable


def wait_for(condition: Callable[[], object], *, timeout: float = 15.0, interval: float = 0.05) -> None:
    """Poll until ``condition()`` is truthy. Exceptions it raises propagate; a timeout raises ``TimeoutError``."""
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise TimeoutError(f"condition not met within {timeout}s")
        time.sleep(interval)
