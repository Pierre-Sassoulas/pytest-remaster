from __future__ import annotations

import pytest

from tests.helpers import InnerRun, InnerTest

pytest_plugins = ["pytester"]


@pytest.fixture
def inner_test(pytester: pytest.Pytester) -> InnerTest:
    """Write a test file in the pytester directory, then ``.run()`` it.

    ``inner_test(source).run("--remaster", passed=1, errors=1)`` replaces
    ``makepyfile`` + ``runpytest`` + ``assert_outcomes``.
    """

    def write(source: str) -> InnerRun:
        pytester.makepyfile(source)
        return InnerRun(pytester)

    return write
