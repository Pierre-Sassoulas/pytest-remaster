"""Test case discovery: find directories or files and return CaseData."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Collection

    from _pytest.mark.structures import MarkDecorator, ParameterSet

    Marks = Callable[[Path], "MarkDecorator | Collection[MarkDecorator]"]


@dataclass(frozen=True, repr=False)
class CaseData:
    """A discovered test case with input path and expected output helpers."""

    input: Path

    def __repr__(self) -> str:
        return f"CaseData({self.input.name})"

    def expected(self, index: int | None = None, suffix: str = "") -> Path:
        """Return the expected output path.

        With index: returns ``input / expected_{index}{suffix}`` (directory mode).
        With suffix only: returns ``input / expected{suffix}`` (directory mode)
        or replaces input extension (file mode).
        """
        if index is not None:
            return self.input / f"expected_{index}{suffix}"
        if suffix:
            if self.input.suffix:
                return self.input.with_suffix(suffix)
            return self.input / f"expected{suffix}"
        msg = "expected() requires index or suffix"
        raise ValueError(msg)


def _is_leaf_directory(path: Path) -> bool:
    """Default predicate: a directory containing only files (no subdirs)."""
    # scandir knows each entry's type without a stat per file.
    with os.scandir(path) as entries:
        return all(entry.is_file() for entry in entries)


def _case_id(path: Path, root: Path) -> str:
    """Return the id of *path*, relative to *root* (os.path is faster than Path)."""
    return os.path.relpath(path, root)


def _param(path: Path, root: Path, marks: Marks | None) -> ParameterSet:
    """Return the pytest parameter of one case, with its marks if any."""
    return pytest.param(
        CaseData(input=path),
        id=_case_id(path, root),
        marks=marks(path) if marks else (),
    )


def discover_test_cases(
    base_dir: str | Path,
    *,
    is_case: Callable[[Path], bool] = _is_leaf_directory,
    marks: Marks | None = None,
) -> list[ParameterSet]:
    """Find test case directories under base_dir.

    Args:
        base_dir: Root directory to search.
        is_case: Predicate that returns True if a directory is a test case.
            Default: directories containing only files (leaf directories).
        marks: Optional function receiving a case path and returning the
            pytest marks of that case (one mark, or a collection, empty for
            none): e.g. a ``pytest.mark.xfail`` read from a file of the
            case. A test marked xfail never remasters its files.

    Returns ``pytest.param(CaseData(...), id=relative_path)`` for each case,
    ready to use with ``@pytest.mark.parametrize``.

    """
    base_dir = Path(base_dir)
    return _discover_test_cases_recursive(base_dir, base_dir, is_case, marks)


def _discover_test_cases_recursive(
    base_dir: Path, root: Path, is_case: Callable[[Path], bool], marks: Marks | None
) -> list[ParameterSet]:
    result: list[ParameterSet] = []
    for entry in sorted(base_dir.iterdir()):
        if not entry.is_dir():
            continue
        if is_case(entry):
            result.append(_param(entry, root, marks))
        else:
            result.extend(_discover_test_cases_recursive(entry, root, is_case, marks))
    return result


def discover_test_files(
    base_dir: str | Path, pattern: str = "*.py", *, marks: Marks | None = None
) -> list[ParameterSet]:
    """Find files matching a glob pattern under base_dir.

    Returns ``pytest.param(CaseData(input=path), id=relative_path)`` for each
    matching file, ready to use with ``@pytest.mark.parametrize``. *marks*
    gives each file its pytest marks, as in :func:`discover_test_cases`.
    """
    base_dir = Path(base_dir)
    return [_param(p, base_dir, marks) for p in sorted(base_dir.rglob(pattern))]
