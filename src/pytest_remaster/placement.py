"""Where remaster writes inline expectations: after the code or above it."""

from __future__ import annotations

import re
import tokenize
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from pytest_remaster.inline import (
    applies,
    code_before,
    expectations,
    rewrite_lines,
    target_line,
)


@dataclass(frozen=True)
class InlineFinder:
    """How the expectations of one ``check_inline`` call are recognised.

    Attributes:
        pattern: The pattern of one expectation comment.
        comment: The comment marker.
        version: The version conditions are read against.
        after_code: Whether a comment only counts after some code.

    """

    pattern: re.Pattern[str]
    comment: str
    version: tuple[int, ...]
    after_code: bool


@dataclass(frozen=True)
class _Comment:
    """An expectation remaster has just written."""

    lineno: int
    start: int
    end: int
    text: str
    """The comment without the line it points at: ``# total: 5``."""


@dataclass
class _Moves:
    """What changes place."""

    cut: dict[int, list[_Comment]] = field(default_factory=dict)
    """The comments to remove, by the line they are on."""
    after: dict[int, list[str]] = field(default_factory=dict)
    """The comments to add at the end of a line."""
    above: dict[int, list[str]] = field(default_factory=dict)
    """The comments to add above a line, each on its own line."""


def _python_strings(lines: list[str]) -> Iterator[tuple[int, int]]:
    """Yield the first and last line of every string of a python file.

    Raises:
        SyntaxError, tokenize.TokenError: The file is not valid python.

    """
    opened: list[int] = []
    for token in tokenize.generate_tokens(iter([*lines, ""]).__next__):
        name = tokenize.tok_name[token.type]
        if name.endswith("STRING_START"):  # an f-string, since python 3.12
            opened.append(token.start[0])
        elif name.endswith("STRING_END"):
            yield opened.pop(), token.end[0]
        elif name == "STRING":
            yield token.start[0], token.end[0]


def _closed_places(path: Path, lines: list[str]) -> tuple[set[int], set[int]]:
    r"""Return the lines where no comment can be added, after and above.

    A comment added inside a string would change it, and one added after a
    ``\`` or below it would break the statement.
    """
    everywhere = set(range(1, len(lines) + 1))
    after = {n for n in everywhere if lines[n - 1].rstrip("\r\n").endswith("\\")}
    above = {n + 1 for n in after}
    if path.suffix in {".py", ".pyi"}:
        try:
            strings = list(_python_strings(lines))
        except (SyntaxError, tokenize.TokenError):
            return everywhere, everywhere
        for first, last in strings:
            after.update(range(first, last))
            above.update(range(first + 1, last + 1))
    return after, above


def _ending(raw: str) -> str:
    return raw[len(raw.rstrip("\r\n")) :]


class _File:
    """The lines of a file, and the comments that change place in it."""

    def __init__(self, lines: list[str], finder: InlineFinder) -> None:
        self.moves = _Moves()
        self._lines = lines
        self._finder = finder
        signed = re.compile(rf"{re.escape(finder.comment)}[ \t]*(?P<line>[+-][0-9]+):")
        self._pointers = [
            list(self._find_pointers(signed, lineno, raw))
            for lineno, raw in enumerate(lines, start=1)
        ]

    def _find_pointers(
        self, signed: re.Pattern[str], lineno: int, raw: str
    ) -> Iterator[tuple[re.Match[str], int]]:
        """Yield what points at a line by its number, with that line.

        The comments of another check count when they are relative
        (``# +1: other: 5``): they must follow the lines too.
        """
        known = expectations(raw, self._finder.pattern, self._finder.after_code)
        for match in known:
            if match["line"] is not None:
                yield match, target_line(match, lineno)
        for match in signed.finditer(raw):
            if not any(one.start() <= match.start() < one.end() for one in known):
                yield match, target_line(match, lineno)

    def pointed_at(self) -> set[int]:
        """Return every line a comment points at."""
        return {target for pointers in self._pointers for _, target in pointers}

    def comments(
        self, changed: Collection[tuple[int, str]]
    ) -> dict[int, list[_Comment]]:
        """Return the *changed* comments, by the line they are about."""
        found: dict[int, list[_Comment]] = {}
        for lineno, raw in enumerate(self._lines, start=1):
            for match in expectations(
                raw, self._finder.pattern, self._finder.after_code
            ):
                target = target_line(match, lineno)
                if (target, match["label"]) in changed and applies(
                    match, self._finder.version
                ):
                    found.setdefault(target, []).append(
                        _Comment(lineno, *match.span(), self._text(match))
                    )
        return found

    def _text(self, match: re.Match[str]) -> str:
        condition = f"{match['op']}{match['version']}: " if match["version"] else ""
        text = f"{self._finder.comment} {condition}{match['label']}: {match['value']}"
        return text.rstrip()

    def code(self, lineno: int) -> str:
        """Return the text of a line before its expectations."""
        return code_before(self._lines[lineno - 1], self._finder.pattern)

    def has_comment(self, lineno: int) -> bool:
        """Whether the code of a line may end with an ordinary comment."""
        return self._finder.comment in self.code(lineno)

    def _renumbered(
        self, lineno: int, moved_to: dict[int, int]
    ) -> Iterator[tuple[int, int, str]]:
        """Yield the edits of a line whose comments point at a moved line."""
        for match, target in self._pointers[lineno - 1]:
            if target not in moved_to:
                continue
            new, old = moved_to[target], target
            if relative := match["line"][0] in "+-":
                new, old = new - moved_to[lineno], old - lineno
            if new != old:
                yield *match.span("line"), f"{new:+d}" if relative else str(new)

    def render(self, lineno: int, moved_to: dict[int, int] | None = None) -> str:
        """Return a line with its moves done, without its line ending.

        *moved_to* gives the new number of every line, for the comments
        pointing at one.
        """
        text = self._lines[lineno - 1].rstrip("\r\n")
        edits = [(one.start, one.end, "") for one in self.moves.cut.get(lineno, ())]
        # The line number inside a removed comment goes with it.
        cut = [range(start, end) for start, end, _ in edits]
        edits += [
            edit
            for edit in self._renumbered(lineno, moved_to or {})
            if not any(edit[0] in removed for removed in cut)
        ]
        # From the end, so that the positions left to edit stay right.
        for start, end, new in sorted(edits, reverse=True):
            before, rest = text[:start], text[end:]
            text = f"{before}{new}{rest}" if new or rest.strip() else before.rstrip()
        if added := self.moves.after.get(lineno):
            text = "  ".join([text.rstrip(), *added])
        return text

    def new_numbers(self) -> dict[int, int]:
        """Return the new number of every line, those that disappear left out."""
        moved_to: dict[int, int] = {}
        count = 0
        for lineno in range(1, len(self._lines) + 1):
            count += len(self.moves.above.get(lineno, ()))
            if not self.moves.cut.get(lineno) or self.render(lineno).strip():
                count += 1
                moved_to[lineno] = count
        return moved_to

    def _write_above(self, lineno: int) -> Iterator[str]:
        """Yield the lines added above *lineno*, indented like it."""
        raw = self._lines[lineno - 1]
        indent = raw[: len(raw) - len(raw.lstrip())]
        # The last line may have no ending: use the one of the file.
        ending = _ending(raw) or _ending(self._lines[0]) or "\n"
        mark = self._finder.comment
        above = self.moves.above.get(lineno, [])
        for distance, text in zip(range(len(above), 0, -1), above, strict=True):
            yield f"{indent}{mark} +{distance}:{text.removeprefix(mark)}{ending}"

    def write(self) -> list[str]:
        """Return the lines of the file with every move done."""
        moved_to = self.new_numbers()
        written: list[str] = []
        for lineno in moved_to:
            written.extend(self._write_above(lineno))
            written.append(
                self.render(lineno, moved_to) + _ending(self._lines[lineno - 1])
            )
        return written


class _Chooser:
    """Decide where every changed comment goes."""

    def __init__(
        self, file: _File, closed: tuple[set[int], set[int]], max_width: int
    ) -> None:
        self._file = file
        self._no_after, self._no_above = closed
        self._max_width = max_width
        self._pointed_at = file.pointed_at()

    def fits(self, lineno: int) -> bool:
        """Whether a line, with the moves decided so far, is short enough."""
        return len(self._file.render(lineno)) <= self._max_width

    def _move_above(self, target: int, comment: _Comment) -> None:
        self._file.moves.above.setdefault(target, []).append(comment.text)
        self._file.moves.cut.setdefault(comment.lineno, []).append(comment)

    def choose(self, target: int, comments: list[_Comment]) -> None:
        """Move the *comments* about the line *target*, if they need to."""
        # Without its own first: each one then takes the room that is left.
        own = [comment for comment in comments if comment.lineno == target]
        cut = self._file.moves.cut.setdefault(target, [])
        cut.extend(own)
        for comment in own:
            cut.remove(comment)
            if not self.fits(target) and target not in self._no_above:
                self._move_above(target, comment)
        for comment in comments:
            if comment.lineno != target:
                self._bring(target, comment)

    def _bring(self, target: int, comment: _Comment) -> None:
        """Move a *comment* written on another line closer to *target*."""
        alone = not self._file.code(comment.lineno)
        if alone and comment.lineno in self._pointed_at:
            return  # its line would disappear with it
        # After an ordinary comment, it could be read as the end of it.
        if target not in self._no_after and not self._file.has_comment(target):
            after = self._file.moves.after.setdefault(target, [])
            after.append(comment.text)
            if self.fits(target):
                self._file.moves.cut.setdefault(comment.lineno, []).append(comment)
                return
            after.pop()
        if not alone and target not in self._no_above:
            self._move_above(target, comment)


def remaster_comments(
    path: Path,
    lines: list[str],
    finder: InlineFinder,
    changed: Mapping[tuple[int, str], tuple[str, str, str]],
    max_width: int | None,
) -> tuple[list[str], dict[int, int]]:
    """Return *lines* with the *changed* comments holding the actual values.

    Also return the new number of every line that has another one now.

    With *max_width*, they also go where they are best read: at the end of
    the line they are about when that line stays within *max_width*
    characters, else on a ``# +1:`` line above it. A comment stays where it
    is when it is already alone on a line and does not fit, or when moving
    it would change the code. The comments pointing at a line that moved
    are renumbered.

    *changed* is what :func:`inline_changes` returns.
    """
    actuals = {key: actual for key, (_, actual, _) in changed.items()}
    lines = rewrite_lines(
        lines, finder.pattern, finder.version, actuals, finder.after_code
    )
    if max_width is None:
        return lines, {}
    file = _File(lines, finder)
    chooser = _Chooser(file, _closed_places(path, lines), max_width)
    for target, comments in file.comments(changed).items():
        if file.code(target):  # else there is nowhere better to go
            chooser.choose(target, comments)
    moved = {old: new for old, new in file.new_numbers().items() if old != new}
    return file.write(), moved


_NUMBER = re.compile(r"\d+")


def only_follows(
    changed: Mapping[tuple[int, str], tuple[str, str, str]], moved: Mapping[int, int]
) -> bool:
    """Whether every change is the number of a line that *moved*.

    ``Fruit(line=3)`` becoming ``Fruit(line=2)`` when line 3 is now line 2.
    """
    return all(
        _NUMBER.sub("0", expected) == _NUMBER.sub("0", actual)
        and all(
            old == new or moved.get(int(old)) == int(new)
            for old, new in zip(
                _NUMBER.findall(expected), _NUMBER.findall(actual), strict=True
            )
        )
        for expected, actual, _ in changed.values()
    )
