"""Whether a check may write its expected files, and why not."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from typing import TYPE_CHECKING

# evaluate_xfail_marks is how pytest itself reads xfail marks (conditions,
# strings, run-time marks); rewriting it here would drift from pytest.
# pylint: disable-next=import-private-name
from _pytest.skipping import evaluate_xfail_marks

if TYPE_CHECKING:
    from _pytest.nodes import Item


class Pin:
    """Keep the running check from writing when it must not.

    A call with ``remaster=False`` is pinned, and so is every call of a
    test expected to fail: its output is wrong, and remastering would
    store the wrong answer.
    """

    def __init__(self, remaster: bool, node: Item | None = None) -> None:
        self._remaster = remaster
        self._node = node
        self.reason: str | None = None

    @property
    def writing(self) -> bool:
        """Whether a mismatch rewrites the file, rather than failing."""
        return self._remaster and self.reason is None

    @contextmanager
    def holding(self, remaster: bool) -> Generator[None]:
        """Pin the calls inside when *remaster* is False or the test xfails."""
        if self.reason is not None or (reason := self._reason_for(remaster)) is None:
            yield
            return
        self.reason = reason
        try:
            yield
        finally:
            self.reason = None

    def _reason_for(self, remaster: bool) -> str | None:
        if not remaster:
            return "This check has remaster=False"
        # Evaluated at each call, so an xfail added at run time counts too.
        if self._node is not None and evaluate_xfail_marks(self._node) is not None:
            return "This test is expected to fail (xfail)"
        return None
