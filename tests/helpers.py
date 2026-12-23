"""Helpers shared by the plugin tests."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import pytest


@dataclass(frozen=True)
class InnerRun:
    """A test file written in the pytester directory, ready to run."""

    pytester: pytest.Pytester

    def run(self, *args: str, **outcomes: int) -> pytest.RunResult:
        """Run pytest with ``args`` and check the outcomes (``passed=1``...)."""
        result = self.pytester.runpytest(*args)
        result.assert_outcomes(**outcomes)
        return result


InnerTest = Callable[[str], InnerRun]
"""The ``inner_test`` fixture: write a test file, get an ``InnerRun``."""
