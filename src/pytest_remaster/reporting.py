"""What a test says about its expected files: mismatches and updates."""

from __future__ import annotations

import difflib
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from _pytest.config import Config


class Report:
    """Fail the test on a mismatch, or once its expected files were updated.

    ``updated`` lists what was written or deleted, one line per file.
    """

    def __init__(self, config: Config | None = None) -> None:
        self.updated: list[str] = []
        self._config = config
        self._collecting_depth = 0
        self._mismatches: list[str] = []

    @staticmethod
    def hint(action: str) -> str:
        """Tell how to fix a mismatch."""
        return f"Run with --remaster to {action}."

    @contextmanager
    def collecting(self) -> Generator[None]:
        """Record the failures of the block, report them at the outermost exit."""
        self._collecting_depth += 1
        try:
            yield
        finally:
            self._collecting_depth -= 1
            if self._collecting_depth == 0:
                mismatches = self._mismatches[:]
                self._mismatches.clear()
            else:
                mismatches = []
        if mismatches:
            count = len(mismatches)
            pytest.fail(
                f"{count} golden master mismatch{'es' if count > 1 else ''}:\n\n"
                + "\n\n".join(mismatches),
                pytrace=False,
            )

    def fail(self, message: str) -> None:
        """Fail immediately, or record the failure inside collecting()."""
        if self._collecting_depth:
            self._mismatches.append(message)
        else:
            pytest.fail(message, pytrace=False)

    def assert_remastered(self) -> None:
        """Fail if any expected file was updated."""
        if self.updated:
            summary = "\n".join(self.updated)
            self.updated.clear()
            pytest.fail(
                f"Expected files updated, please review the changes:\n{summary}",
                pytrace=False,
            )

    def mismatch(
        self,
        actual_str: str,
        expected_str: str | None,
        compare_path: Path,
        write_path: Path,
        *,
        detail: str | None = None,
    ) -> None:
        """Fail because *compare_path* is missing or differs from the actual text."""
        if expected_str is None:
            self.fail(
                f"Expected file {compare_path} does not exist. "
                + self.hint(f"create {write_path}")
            )
            return
        if detail is not None:
            self.fail(
                f"Mismatch at {compare_path}:\n{detail}\n"
                + self.hint(f"update {write_path}")
            )
            return
        diff_lines = list(
            difflib.unified_diff(
                expected_str.splitlines(keepends=True),
                actual_str.splitlines(keepends=True),
                fromfile=str(compare_path),
                tofile="actual",
            )
        )
        diff_text = self._maybe_truncate(diff_lines)
        self.fail(
            f"Mismatch at {compare_path}:\n{diff_text}\n"
            + self.hint(f"update {write_path}")
        )

    _VERBOSE_NO_TRUNCATE = 2

    def _maybe_truncate(self, lines: list[str]) -> str:
        if self._config is None:
            return "".join(lines)
        raw_lines = self._config.getini("truncation_limit_lines")
        raw_chars = self._config.getini("truncation_limit_chars")
        if raw_lines is None and raw_chars is None:
            return "".join(lines)
        max_lines = int(raw_lines or 0)
        max_chars = int(raw_chars or 0)
        verbose = self._config.get_verbosity(self._config.VERBOSITY_ASSERTIONS)
        if verbose >= self._VERBOSE_NO_TRUNCATE or max_lines == max_chars == 0:
            return "".join(lines)
        if 0 < max_lines < len(lines):
            hidden = len(lines) - max_lines
            truncated = lines[:max_lines]
            truncated.append(
                f"\n...diff truncated ({hidden} lines hidden), use '-vv' to show\n"
            )
            return "".join(truncated)
        return "".join(lines)
