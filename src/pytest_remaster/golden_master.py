"""Golden master comparison with optional auto-regeneration."""

from __future__ import annotations

import itertools
import json
import re
import sys
import warnings
from collections.abc import Callable, Collection, Generator, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from pytest_remaster.comparison import Comparison
from pytest_remaster.discovery import CaseData
from pytest_remaster.inline import (
    InlineChanges,
    InlineLine,
    find_inline_lines,
    has_expectation,
    inline_changes,
    inline_keys,
    inline_mismatches,
    inline_pattern,
    read_lines,
    write_lines,
)
from pytest_remaster.placement import InlineFinder, only_follows, remaster_comments
from pytest_remaster.reporting import Report

if TYPE_CHECKING:
    from _pytest.config import Config


def _normalize_whitespace(text: str) -> str:
    # splitlines already ends a line at \r\n and \r.
    return "\n".join([line.rstrip() for line in text.splitlines()]).rstrip()


whitespace_normalizer = _normalize_whitespace
"""Built-in normalizer that strips trailing whitespace per line and
normalizes line endings to ``\\n``. Opt-in via
``Comparison(normalizers=[whitespace_normalizer])``."""


def _json_normalizer(text: str) -> str:
    return json.dumps(json.loads(text), indent=2, sort_keys=True, ensure_ascii=False)


json_normalizer = _json_normalizer
"""Built-in normalizer for JSON files. Re-parses and re-serializes with
consistent formatting. Opt-in via
``Comparison(normalizers=[json_normalizer])``."""


def json_serializer(
    *, indent: int = 2, sort_keys: bool = True, ensure_ascii: bool = False
) -> Callable[[Any], str]:
    """Return a serializer writing a value as human-reviewable JSON.

    The counterpart of ``deserializer=json.loads`` for numeric goldens::

        golden_master.check(
            metrics,
            golden_dir / "nominal.metrics.json",
            serializer=json_serializer(),
            comparison=Comparison(
                deserializer=json.loads,
                matcher=tolerance_matcher(TOLERANCES),
                roundtrip=True,
            ),
        )

    Args:
        indent: Indentation level. Default: 2.
        sort_keys: Sort object keys for a stable diff. Default: True.
        ensure_ascii: Escape non-ASCII characters. Default: False.

    """

    def _serialize(value: Any) -> str:
        return json.dumps(
            value, indent=indent, sort_keys=sort_keys, ensure_ascii=ensure_ascii
        )

    return _serialize


def mock_calls_serializer(name: str) -> Callable[[Any], str]:
    """Return a serializer that formats a mock's ``call_args_list``.

    Usage::

        golden_master.check(
            mock_obj.call_args_list,
            expected_path,
            serializer=mock_calls_serializer("subprocess"),
        )

    Produces one line per call, e.g.::

        subprocess(['sudo', 'reboot'], check=True)
        subprocess(['echo', 'done'])

    """

    def _serialize(call_args_list: Any) -> str:
        lines = []
        for call in call_args_list:
            parts = [repr(a) for a in call.args]
            parts.extend(f"{k}={v!r}" for k, v in call.kwargs.items())
            lines.append(f"{name}({', '.join(parts)})")
        return "\n".join(lines)

    return _serialize


def _placeholder_pairs(placeholders: Mapping[str, str] | None) -> list[tuple[str, str]]:
    """Return ``(marker, value)`` pairs, longest value first.

    Longest first, so a value never hides a longer one it is part of
    (a home directory inside a project directory).
    """
    if not placeholders:
        return []
    if empty := [name for name, value in placeholders.items() if not value]:
        msg = f"placeholders need a value to look for, {empty} have none"
        raise ValueError(msg)
    ordered = sorted(placeholders.items(), key=lambda item: len(item[1]), reverse=True)
    return [(f"{{{{ {name} }}}}", value) for name, value in ordered]


def _hide_dynamic(text: str, placeholders: Mapping[str, str] | None) -> str:
    """Replace every dynamic value in *text* by its ``{{ name }}`` marker."""
    for marker, value in _placeholder_pairs(placeholders):
        text = text.replace(value, marker)
    return text


def _show_dynamic(text: str, placeholders: Mapping[str, str] | None) -> str:
    """Replace every ``{{ name }}`` marker in *text* by its current value."""
    for marker, value in _placeholder_pairs(placeholders):
        text = text.replace(marker, value)
    return text


def _inline_matcher(
    matcher: Callable[[str, Any], bool] | None, placeholders: Mapping[str, str] | None
) -> Callable[[str, Any], bool] | None:
    """Return *matcher* reading the placeholders as their value."""
    if matcher is None:
        return None
    return lambda text, value: matcher(_show_dynamic(text, placeholders), value)


def _inline_update(
    matcher: Callable[[str, Any], bool] | None,
    serializer: Callable[[Any], str],
    placeholders: Mapping[str, str] | None,
) -> Callable[[str, Any], str | None] | None:
    """Return how to rewrite a part of a comment, None if *matcher* cannot."""
    if (update := getattr(matcher, "update", None)) is None:
        return None

    def update_text(text: str, value: Any) -> str | None:
        updated = update(_show_dynamic(text, placeholders), value, serializer)
        return None if updated is None else _hide_dynamic(updated, placeholders)

    return update_text


def _build_override_chain(base: str | Path, **dimensions: str) -> list[Path]:
    """Build a priority-ordered list of override paths from *base* and *dimensions*.

    Generates every non-empty subset of *dimensions* (most specific first)
    and inserts the values as dot-separated segments between the stem and
    the suffix of *base*.  Key insertion order determines priority.

    Example::

        _build_override_chain(
            "a.txt",
            version="312", platform="linux", implementation="cpython",
        )
        # [a.312.linux.cpython.txt,
        #  a.312.linux.txt,
        #  a.312.cpython.txt,
        #  a.312.txt,
        #  a.linux.cpython.txt,
        #  a.linux.txt,
        #  a.cpython.txt]

    """
    base = Path(base)
    return [_override_path(base, dimensions, keys) for keys in _key_subsets(dimensions)]


def _key_subsets(dimensions: Mapping[str, str]) -> Iterator[tuple[str, ...]]:
    """Yield every non-empty subset of the keys, in override chain order."""
    keys = list(dimensions)
    # From all dimensions down to single dimension
    for size in range(len(keys), 0, -1):
        yield from itertools.combinations(keys, size)


def _override_path(
    base: Path, dimensions: Mapping[str, str], keys: Collection[str]
) -> Path:
    """Return the override of *base* for the given subset of *dimensions*."""
    if not keys:
        return base
    segment = ".".join(value for key, value in dimensions.items() if key in keys)
    return base.parent / f"{base.stem}.{segment}{base.suffix}"


def _split_target(
    base: Path, dimensions: Mapping[str, str], compare_path: Path, split: set[str]
) -> Path:
    """Return the override splitting *compare_path* further on *split*.

    Keeps the dimensions of the compared override and adds the split ones,
    so the new file is more specific than the one it replaces and wins
    the next resolution.
    """
    compared = next(
        (
            set(keys)
            for keys in _key_subsets(dimensions)
            if _override_path(base, dimensions, keys) == compare_path
        ),
        set(),
    )
    return _override_path(base, dimensions, compared | split)


def resolve_with_override(base: str | Path, override: str | Path | None = None) -> Path:
    """Return *override* if it exists on disk, otherwise *base*.

    Used for version-specific file resolution: *override* is an exact-match
    file (e.g. ``a.314.txt`` for Python 3.14) and *base* is the generic
    fallback (e.g. ``a.txt``).
    """
    if override is not None and Path(override).exists():
        return Path(override)
    return Path(base)


class MalformedTestCase(Exception):
    """Raised when a discovered test case directory is missing required files."""


@dataclass(frozen=True)
class Output:
    """Per-output spec for :meth:`GoldenMaster.check_each`.

    Lets each suffix use its own serialization and comparison — e.g. a CSV
    DataFrame next to a JSON metrics file::

        golden_master.check_each(
            case,
            runner=run,
            extractors={
                ".csv": Output(
                    lambda r: r.df,
                    serializer=dataframe_serializer(),
                    comparison=Comparison(
                        deserializer=dataframe_deserializer(),
                        matcher=tolerance_matcher(TOL),
                        roundtrip=True,
                    ),
                ),
                ".stdout": lambda r: r.out,  # bare callable still accepted
            },
        )

    ``serializer``, ``comparison`` and ``name`` each fall back to the
    shared ``check_each`` keyword argument when left out. A
    :class:`Comparison` is one decision: an output with its own never
    mixes it with the shared one.

    ``name`` overrides the expected file name (default
    ``expected{suffix}`` via ``case.expected()``); a callable receives the
    :class:`CaseData` — e.g. ``lambda case: f"{case.input.name}.csv"``.
    """

    extract: Callable[[Any], Any]
    serializer: Callable[[Any], str] | None = None
    comparison: Comparison | None = None
    name: str | Callable[[CaseData], str] | None = None


class GoldenMaster:
    """Golden master comparison with optional auto-regeneration.

    ``comparison`` is how every check of this object compares, unless
    the check says otherwise. Set it once for all the tests of a
    directory by overriding the fixture in a ``conftest.py``::

        @pytest.fixture
        def golden_master(golden_master):
            golden_master.comparison = Comparison(
                normalizers=[whitespace_normalizer]
            )
            return golden_master

    ``request`` is the pytest request of the running test. The fixture
    gives it, so that a mismatch can say the command that remasters this
    test. ``config`` is deprecated and will be removed in 1.0: give
    ``request``, which holds it.
    """

    def __init__(
        self,
        remaster: bool,
        config: Config | None = None,
        *,
        split: str | Sequence[str] | None = None,
        comparison: Comparison | None = None,
        request: pytest.FixtureRequest | None = None,
    ) -> None:
        if config is not None:
            warnings.warn(
                "GoldenMaster(config=...) is deprecated and will be removed in"
                " pytest-remaster 1.0, use GoldenMaster(request=request) instead.",
                DeprecationWarning,
                stacklevel=2,
            )
        elif request is not None:
            config = request.config
        self.comparison = comparison or Comparison()
        self._remaster = remaster
        self._split = split
        self._report = Report(config, request.node.nodeid if request else None)

    @contextmanager
    def collecting(self) -> Generator[None]:
        """Defer mismatch failures and report them all at exit.

        Inside the context, a failing ``check()`` records its failure
        instead of failing the test immediately, so every comparison runs.
        On exit, a single failure lists all recorded mismatches. Useful
        when one expensive run produces many files to check::

            with golden_master.collecting():
                for name, result in results.items():
                    golden_master.check(result, GOLDEN_DIR / f"{name}.csv")

        Remaster mode is unaffected: updates are aggregated at fixture
        teardown by :meth:`assert_remastered` as usual.

        Blocks nest: helpers may wrap their checks in ``collecting()``
        while the caller holds its own block; everything is reported once,
        at the outermost exit.
        """
        with self._report.collecting():
            yield

    def assert_remastered(self) -> None:
        """Fail if any golden masters were updated during this test.

        Called automatically by the ``golden_master`` fixture at teardown.
        """
        self._report.assert_remastered()

    def check(
        self,
        actual: Any | Callable[[], Any],
        expected_path: str | Path,
        *,
        override_path: str | Path | None = None,
        dimensions: dict[str, str] | None = None,
        serializer: Callable[[Any], str] = str,
        comparison: Comparison | None = None,
        placeholders: Mapping[str, str] | None = None,
    ) -> None:
        """Compare one actual value against one expected file.

        Args:
            actual: The actual value, or a callable that produces it.
            expected_path: Path to the expected output file (generic base).
            override_path: Optional single override path.  Mutually exclusive
                with *dimensions*.
            dimensions: Mapping of dimension names to values (e.g.
                ``{"version": "312", "platform": "linux"}``).  Generates a
                priority-ordered chain of override paths from most to least
                specific.  Mutually exclusive with *override_path*.
            serializer: Converts actual value to string. Default: str().
            comparison: How the actual value is compared with the file.
                Default: the ``comparison`` of this object, which is the
                equality of the two texts unless you changed it. See
                :class:`Comparison`.
            placeholders: Mapping of a name to a value that changes from
                one machine or run to the next (a temporary directory, a
                home directory). The value is written to the expected
                file as ``{{ name }}``, and read back as the current
                value, so the file is the same everywhere.

        """
        expected_path = Path(expected_path)
        comparison = comparison or self.comparison
        if override_path is not None and dimensions is not None:
            msg = "override_path and dimensions are mutually exclusive"
            raise ValueError(msg)

        chain = self._resolve_chain(expected_path, override_path, dimensions)
        actual_value, actual_str = self._resolve_actual(
            actual, expected_path, serializer
        )
        matcher = comparison.matcher_for(actual_str)
        self._check_resolved(
            actual_value,
            _hide_dynamic(actual_str, placeholders),
            expected_path,
            chain,
            dimensions=dimensions,
            split=self._split_keys(dimensions),
            normalizer=comparison.normalize if comparison.normalizers else None,
            deserializer=self._reading_dynamic(
                comparison.deserializer, matcher, placeholders
            ),
            matcher=matcher,
        )

    @staticmethod
    def _reading_dynamic(
        deserializer: Callable[[str], Any] | None,
        matcher: Callable[[Any, Any], bool] | None,
        placeholders: Mapping[str, str] | None,
    ) -> Callable[[str], Any] | None:
        """Return a deserializer putting the current dynamic values back.

        A matcher compares values, so it must not see ``{{ name }}`` markers.
        """
        if matcher is None or not placeholders:
            return deserializer

        def _deserialize(text: str) -> Any:
            text = _show_dynamic(text, placeholders)
            return deserializer(text) if deserializer else text

        return _deserialize

    def _split_keys(self, dimensions: dict[str, str] | None) -> set[str] | None:
        """Return the dimension names to split on for this check, if any."""
        if self._split is None or dimensions is None:
            return None
        if self._split == "all":
            return set(dimensions)
        names = [self._split] if isinstance(self._split, str) else list(self._split)
        if unknown := set(names) - set(dimensions):
            msg = (
                f"remaster split names unknown dimensions {sorted(unknown)};"
                f" the check has {list(dimensions)}"
            )
            raise ValueError(msg)
        return set(names)

    def _check_resolved(
        self,
        actual_value: Any,
        actual_str: str,
        expected_path: Path,
        chain: list[Path],
        *,
        dimensions: dict[str, str] | None,
        split: set[str] | None,
        normalizer: Callable[[str], str] | None,
        deserializer: Callable[[str], Any] | None,
        matcher: Callable[[Any, Any], bool] | None,
    ) -> None:
        # Resolution: first existing file in chain, else base
        compare_path = self._resolve_compare(expected_path, chain)

        try:
            expected_str = compare_path.read_text(encoding="utf-8").rstrip()
        except FileNotFoundError:
            expected_str = None

        # Both empty and no file: nothing to check
        if not actual_str and expected_str is None:
            return

        if matcher is not None:
            matched, detail = self._matcher_matches(
                actual_value, actual_str, expected_str, matcher, deserializer
            )
        else:
            matched = self._content_matches(actual_str, expected_str, normalizer)
            detail = None
        if matched:
            self._dedup_chain(compare_path, chain, expected_path, normalizer)
            return

        # override_path: always the override.  dimensions: the file that was
        # compared, so other environments reading it stay in sync (the base
        # file for a new test); split further on the split dimensions if any.
        if dimensions is None:
            write_path = chain[0] if chain else expected_path
        elif split is not None and expected_str is not None:
            write_path = _split_target(expected_path, dimensions, compare_path, split)
        else:
            write_path = compare_path
        if self._remaster:
            self._remaster_file(
                normalizer(actual_str) if normalizer else actual_str,
                expected_str,
                write_path,
            )
            self._dedup_chain(write_path, chain, expected_path, normalizer)
        else:
            self._report.mismatch(
                actual_str, expected_str, compare_path, write_path, detail=detail
            )

    @staticmethod
    def _resolve_chain(
        expected_path: Path,
        override_path: str | Path | None,
        dimensions: dict[str, str] | None,
    ) -> list[Path]:
        if dimensions is not None:
            return _build_override_chain(expected_path, **dimensions)
        if override_path is not None:
            return [Path(override_path)]
        return []

    @staticmethod
    def _resolve_compare(expected_path: Path, chain: Sequence[Path]) -> Path:
        """Return the first existing path of the chain, else the base."""
        for path in chain:
            if path.exists():
                return path
        return expected_path

    @staticmethod
    def _resolve_actual(
        actual: Any | Callable[[], Any],
        expected_path: Path,
        serializer: Callable[[Any], str],
    ) -> tuple[Any, str]:
        if callable(actual) and not isinstance(actual, str):
            try:
                actual = actual()
            except FileNotFoundError as exc:
                raise MalformedTestCase(
                    f"{expected_path.parent} — {exc.filename or exc}\n"
                    f"  (directory was discovered as a test case"
                    f" but appears malformed)"
                ) from exc
        return actual, serializer(actual).rstrip()

    @staticmethod
    def _matcher_matches(
        actual_value: Any,
        actual_str: str,
        expected_str: str | None,
        matcher: Callable[[Any, Any], bool],
        deserializer: Callable[[str], Any] | None,
    ) -> tuple[bool, str | None]:
        """Return (matched, failure_detail) from the matcher hook."""
        if expected_str is None:
            return False, None
        # Identical serialized content matches by definition (the serializer
        # is deterministic); the matcher only ever sees genuine drift.
        if actual_str == expected_str:
            return True, None
        expected_value = deserializer(expected_str) if deserializer else expected_str
        try:
            return bool(matcher(actual_value, expected_value)), None
        except AssertionError as exc:
            return False, str(exc)

    @staticmethod
    def _content_matches(
        actual_str: str,
        expected_str: str | None,
        normalizer: Callable[[str], str] | None,
    ) -> bool:
        if expected_str is None:
            return False
        actual_cmp = normalizer(actual_str) if normalizer else actual_str
        expected_cmp = normalizer(expected_str) if normalizer else expected_str
        return actual_cmp == expected_cmp

    def check_each(
        self,
        case: CaseData,
        *,
        runner: Callable[[CaseData], Any],
        extractors: Mapping[str, Callable[[Any], Any] | Output],
        serializer: Callable[[Any], str] = str,
        comparison: Comparison | None = None,
        placeholders: Mapping[str, str] | None = None,
    ) -> None:
        """Run a function on a case and check named outputs.

        Args:
            case: The test case.
            runner: Callable that takes the case and returns a result object.
            extractors: Mapping of file suffix to either an extractor
                function (receives the result from ``runner``, returns the
                value to compare) or an :class:`Output` spec carrying
                per-output serialization, comparison and file naming.
            serializer: Converts each value to string. Default: str().
            comparison: How each value is compared. See check().
            placeholders: Dynamic values stored as ``{{ name }}``. See check().

        *serializer* and *comparison* are defaults; an :class:`Output` with
        its own replaces them for that output.

        """
        try:
            result = runner(case)
        except FileNotFoundError as exc:
            raise MalformedTestCase(
                f"{case.input} — {exc.filename or exc}\n"
                f"  (directory was discovered as a test case but appears malformed)"
            ) from exc
        for suffix, output in self._outputs(extractors):
            self.check(
                output.extract(result),
                self._output_path(case, suffix, output.name),
                serializer=output.serializer or serializer,
                comparison=output.comparison or comparison,
                placeholders=placeholders,
            )

    def check_inline(
        self,
        path: str | Path,
        extractors: Mapping[str, Callable[..., Any]] | Callable[[Any, str], Any],
        *,
        key_pattern: str | None = None,
        runner: Callable[[InlineLine], Any] | None = None,
        serializer: Callable[[Any], str] = str,
        matcher: Callable[[str, Any], bool] | None = None,
        comment: str = "#",
        version: tuple[int, ...] = sys.version_info[:3],
        max_width: int | None = None,
        placeholders: Mapping[str, str] | None = None,
    ) -> None:
        """Compare actual values against expectations written in the input file.

        The expectations live in comments of the file under test, next to
        what they describe, instead of in a separate expected file::

            2 + 3  # total: 5
            4 + 4  # total: 8

        ::

            def total(line):
                return sum(int(number) for number in line.code.split("+"))

            golden_master.check_inline(path, {"total": total})

        Every ``# <key>: <value>`` comment whose key is in *extractors* is
        one expectation. On mismatch, remaster mode rewrites the comment in
        place, so writing ``# total:`` with no value is enough to add a
        new expectation.

        Args:
            path: The input file holding the expectation comments.
            extractors: Mapping of comment key to a function returning the
                actual value for a line. It receives the result of
                *runner*, or the :class:`InlineLine` when there is no
                runner. One line may carry several keys. A comment may
                give the key an argument, ``# size(cm): 5``: the function
                then receives it as a second positional argument, as text.
                With *key_pattern*, give one function instead of a
                mapping: it receives the result and the key.
            key_pattern: Regular expression of what a key looks like, for
                keys that cannot be listed in advance (a path such as
                ``leaves[0].color``). A comment then only counts after
                some code on the same line, or when it points at another
                line.
            runner: Optional callable run once per annotated line; its
                result is given to every extractor of that line.
            serializer: Converts each value to string. Default: str().
                The result must fit on one line.
            matcher: ``matcher(expected_text, actual_value) -> bool``, for
                comments saying less than the whole value: one that matches
                is kept, even under remaster. See :func:`pattern_matcher`,
                which also keeps the parts that match in one that does not.
            comment: The comment marker of the input file. Default: ``#``.
            version: The version that conditional expectations are read
                against. Default: the running interpreter. An expectation
                may start with a condition, ``# >=3.14: total: 5`` (one of
                ``>``, ``<``, ``>=``, ``<=``); it is checked and rewritten
                only when the condition holds, so one line can say
                something different for old and new versions.
            max_width: Let remaster choose where a comment it rewrites
                goes: at the end of its line of code when the line stays
                within this many characters, else on a ``# +1:`` line of
                its own above. A comment that still matches never moves.
                When lines moved, the file is checked a second time, to
                correct the values that are line numbers: *runner* must
                then read the file again, not reuse what it read before.
                Default: every comment stays where it is.
            placeholders: Dynamic values stored as ``{{ name }}``. See check().

        A comment may be about another line than its own: ``# +1: total: 5``
        is about the next line, ``# -2: total: 5`` about the line two
        above, ``# 12: total: 5`` about line 12. A long list of
        expectations can then be written above its line, one per line.

        Raises:
            MalformedTestCase: The file has no expectation comment, so the
                test would check nothing.

        """
        path = Path(path)
        finder = InlineFinder(
            inline_pattern(extractors, key_pattern, comment),
            comment,
            version,
            after_code=key_pattern is not None,
        )
        lines = read_lines(path)
        if not has_expectation(lines, finder.pattern, finder.after_code):
            raise MalformedTestCase(
                f"{path} — no inline expectation found (looked for "
                + inline_keys(extractors, key_pattern, comment)
                + ")"
            )

        def check(lines: list[str]) -> InlineChanges:
            return inline_changes(
                find_inline_lines(
                    path, lines, finder.pattern, version, finder.after_code
                ),
                extractors,
                runner,
                lambda value: _hide_dynamic(serializer(value), placeholders),
                _inline_matcher(matcher, placeholders),
                update=_inline_update(matcher, serializer, placeholders),
            )

        if not (changed := check(lines)):
            return
        if self._remaster:
            self._remaster_inline(
                path,
                remaster_comments(path, lines, finder, changed, max_width),
                changed,
                finder=finder,
                check=check,
            )
        else:
            self._report.fail(
                f"Mismatch at {path}:\n"
                + "\n".join(inline_mismatches(path, changed))
                + "\n"
                + self._report.hint(f"update {path}")
            )

    def _write_inline(
        self, path: Path, lines: list[str], changed: InlineChanges
    ) -> None:
        write_lines(path, lines)
        self._report.updated.extend(
            f"updated: {mismatch}" for mismatch in inline_mismatches(path, changed)
        )

    def _remaster_inline(
        self,
        path: Path,
        remastered: tuple[list[str], dict[int, int]],
        changed: InlineChanges,
        *,
        finder: InlineFinder,
        check: Callable[[list[str]], InlineChanges],
    ) -> None:
        """Write *path*, then fix the values that are the number of a moved line.

        They are found by a second *check*, once the file is written. The
        runner may have read the file before the lines moved, and be wrong
        about all of them now: nothing more is written unless every change
        is a number that followed its line.
        """
        lines, moved = remastered
        self._write_inline(path, lines, changed)
        if not moved:
            return
        try:
            again = check(lines)
        # Whatever a runner lost in its own file raises.
        except (Exception, pytest.fail.Exception):  # noqa: BLE001  # pylint: disable=broad-except
            again = None
        if again is None or not only_follows(again, moved):
            self._report.updated.append(
                f"{path}: some lines moved and the values could not be checked"
                " again, run --remaster once more"
            )
        elif again:
            # In place: another move would make other numbers wrong.
            lines, _ = remaster_comments(path, lines, finder, again, None)
            self._write_inline(path, lines, again)

    @staticmethod
    def _outputs(
        extractors: Mapping[str, Callable[[Any], Any] | Output],
    ) -> Iterator[tuple[str, Output]]:
        """Yield every suffix with its spec, bare extractors wrapped."""
        for suffix, spec in extractors.items():
            yield suffix, spec if isinstance(spec, Output) else Output(extract=spec)

    @staticmethod
    def _output_path(
        case: CaseData, suffix: str, name: str | Callable[[CaseData], str] | None
    ) -> Path:
        """Resolve the expected file for one check_each() output."""
        if name is None:
            return case.expected(suffix=suffix)
        filename = name if isinstance(name, str) else name(case)
        # Mirror CaseData.expected(): file-mode inputs (with a suffix) get a
        # sibling file, directory-mode inputs contain the file.
        if case.input.suffix:
            return case.input.parent / filename
        return case.input / filename

    def _remaster_file(
        self, actual_str: str, expected_str: str | None, write_path: Path
    ) -> None:
        if not actual_str:
            write_path.unlink(missing_ok=True)
            if expected_str is not None:
                self._report.updated.append(f"deleted: {write_path}")
        else:
            write_path.parent.mkdir(parents=True, exist_ok=True)
            existed = write_path.exists()
            write_path.write_text(actual_str + "\n", encoding="utf-8")
            action = "updated" if existed else "created"
            self._report.updated.append(f"{action}: {write_path}")

    def _dedup_chain(
        self,
        current: Path,
        chain: Sequence[Path],
        base: Path,
        normalizer: Callable[[str], str] | None,
    ) -> None:
        """Delete *current* if identical to any less-specific file."""
        if not current.exists() or current not in chain:
            return
        # Check against each less-specific override, then the base
        fallback_paths = chain[chain.index(current) + 1 :]
        candidates = [p for p in fallback_paths if p.exists()]
        candidates.append(base)
        current_content = current.read_text(encoding="utf-8").rstrip()
        if normalizer:
            current_content = normalizer(current_content)
        for candidate in candidates:
            if not candidate.exists() or candidate == current:
                continue
            candidate_content = candidate.read_text(encoding="utf-8").rstrip()
            if normalizer:
                candidate_content = normalizer(candidate_content)
            if current_content != candidate_content:
                continue
            if self._remaster:
                current.unlink()
                self._report.updated.append(f"deleted (redundant): {current}")
            else:
                self._report.fail(
                    f"{current} is identical to {candidate},"
                    f" remove the redundant override."
                )
            return

    def check_all(
        self,
        actuals: list[Any] | Callable[[], list[Any]],
        directory: str | Path,
        *,
        serializer: Callable[[Any], str] = str,
        comparison: Comparison | None = None,
        placeholders: Mapping[str, str] | None = None,
        suffix: str = "",
    ) -> None:
        """Compare multiple actuals against expected_0, expected_1, ... files.

        Args:
            actuals: List of values, or a callable returning a list.
            directory: Directory containing expected_N files.
            serializer: Converts each value to string. Default: str().
            comparison: How each value is compared. See check().
            placeholders: Dynamic values stored as ``{{ name }}``. See check().
            suffix: File extension (e.g. ``".json"``, ``".txt"``).

        """
        directory = Path(directory)
        if callable(actuals) and not isinstance(actuals, list):
            try:
                actuals = list(actuals())
            except FileNotFoundError as exc:
                raise MalformedTestCase(
                    f"{directory} — {exc.filename or exc}\n"
                    f"  (directory was discovered as a test case"
                    f" but appears malformed)"
                ) from exc

        existing = self._existing_expected(directory, suffix)

        for i, actual in enumerate(actuals):
            self.check(
                actual,
                directory / f"expected_{i}{suffix}",
                serializer=serializer,
                comparison=comparison,
                placeholders=placeholders,
            )

        self._trim_extra_expected(len(actuals), existing)

    @staticmethod
    def _existing_expected(directory: Path, suffix: str) -> list[Path]:
        """Return the expected_N files of *directory*, in index order."""
        pattern = rf"expected_\d+{re.escape(suffix)}$"

        def _index(path: Path) -> int:
            match = re.search(r"\d+", path.name)
            assert match is not None  # every name matched the \d+ pattern above
            return int(match.group())

        return sorted(
            (p for p in directory.iterdir() if re.match(pattern, p.name)), key=_index
        )

    def _trim_extra_expected(self, count: int, existing: list[Path]) -> None:
        """Delete (remaster) or report expected files beyond *count*."""
        if count >= len(existing):
            return
        if self._remaster:
            for extra in existing[count:]:
                extra.unlink()
                self._report.updated.append(f"deleted: {extra}")
        else:
            extra_files = [p.name for p in existing[count:]]
            self._report.fail(
                f"Expected {len(existing)} results but got {count}. "
                f"Extra files: {extra_files}. " + self._report.hint("clean up")
            )
