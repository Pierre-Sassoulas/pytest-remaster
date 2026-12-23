"""Tests for check_inline(matcher=) and pattern_matcher."""

from __future__ import annotations

import enum
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

import pytest

import pytest_remaster
from pytest_remaster import (
    any_order,
    pattern_matcher,
    pattern_namespace,
    pattern_serializer,
    patterns,
)


def _write(pytester: pytest.Pytester, name: str, content: str) -> Path:
    """Write *content* as it is (``makefile`` would strip the last newline)."""
    path = pytester.path / name
    path.write_text(content, encoding="utf-8")
    return path


TEST_FRUITS = """
    from dataclasses import dataclass
    from pathlib import Path

    from pytest_remaster import pattern_matcher

    FRUITS = Path(__file__).parent / "fruits.txt"

    @dataclass
    class Fruit:
        name: str
        size: int

    def fruit(line):
        return Fruit(line.code, len(line.code))

    def test_fruits(golden_master):
        golden_master.check_inline(
            FRUITS,
            {"fruit": fruit},
            serializer=repr,
            matcher=pattern_matcher({"Fruit": Fruit}),
            placeholders={"long": "banana"},
        )
    """


def test_a_matching_pattern_is_left_alone(pytester: pytest.Pytester) -> None:
    """A comment saying less than the whole value passes and is not rewritten."""
    content = "apple  # fruit: Fruit(size=5)\nkiwi  # fruit: Fruit()\n"
    fruits = _write(pytester, "fruits.txt", content)
    pytester.makepyfile(TEST_FRUITS)
    pytester.runpytest("--remaster").assert_outcomes(passed=1)
    assert fruits.read_text() == content


def test_a_pattern_that_does_not_match_fails(pytester: pytest.Pytester) -> None:
    """Strict mode shows the pattern and what the serializer would write."""
    content = "apple  # fruit: Fruit(size=4)\n"
    fruits = _write(pytester, "fruits.txt", content)
    pytester.makepyfile(TEST_FRUITS)
    result = pytester.runpytest("--no-remaster")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines([
        "*fruits.txt:1: fruit: size: expected 4, got 5",
        "  expected: Fruit(size=4)",
        "  got:      Fruit(size=5)",
    ])
    assert fruits.read_text() == content


def test_remaster_rewrites_what_does_not_match(pytester: pytest.Pytester) -> None:
    """Remaster fixes the part that differs, and fills an empty comment."""
    fruits = _write(
        pytester, "fruits.txt", "apple  # fruit: Fruit(size=4)\nkiwi  # fruit:\n"
    )
    pytester.makepyfile(TEST_FRUITS)
    pytester.runpytest("--remaster").assert_outcomes(passed=1, errors=1)
    assert fruits.read_text() == (
        "apple  # fruit: Fruit(size=5)\nkiwi  # fruit: Fruit(name='kiwi', size=4)\n"
    )
    pytester.runpytest("--no-remaster").assert_outcomes(passed=1)


def test_the_failure_says_why_a_text_is_not_a_pattern(
    pytester: pytest.Pytester,
) -> None:
    """The reason given by the matcher comes before the two texts."""
    _write(pytester, "fruits.txt", "apple  # fruit: Fruit(size=\n")
    pytester.makepyfile(TEST_FRUITS)
    result = pytester.runpytest("--no-remaster")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines([
        "*fruits.txt:1: fruit: not a pattern: *",
        "  expected: Fruit(size=",
    ])


def test_the_matcher_reads_placeholders_as_their_value(
    pytester: pytest.Pytester,
) -> None:
    """A placeholder in a pattern stands for the current value."""
    content = "banana  # fruit: Fruit(name='{{ long }}')\n"
    fruits = _write(pytester, "fruits.txt", content)
    pytester.makepyfile(TEST_FRUITS)
    pytester.runpytest("--remaster").assert_outcomes(passed=1)
    assert fruits.read_text() == content


def test_a_matching_comment_is_not_serialized(pytester: pytest.Pytester) -> None:
    """The usual case costs one match: the serializer is not even called."""
    _write(pytester, "fruits.txt", "apple  # fruit: Fruit(size=5)\n")
    pytester.makepyfile(TEST_FRUITS.replace("serializer=repr", "serializer=None"))
    pytester.runpytest("--no-remaster").assert_outcomes(passed=1)


def test_a_serializer_the_matcher_refuses_is_an_error(
    pytester: pytest.Pytester,
) -> None:
    """Remaster never writes a comment that would fail the next run."""
    content = "apple  # fruit:\n"
    fruits = _write(pytester, "fruits.txt", content)
    pytester.makepyfile(
        TEST_FRUITS.replace(
            "serializer=repr", "serializer=lambda fruit: repr(fruit).lower()"
        )
    )
    result = pytester.runpytest("--remaster")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines([
        "*fruits.txt:1: fruit: the serializer writes *fruit(name='apple', size=5)*"
    ])
    assert fruits.read_text() == content


@dataclass
class Cat:
    """A cat, to be matched."""

    name: str
    BEST: ClassVar[str] = "Felix"


CALLS: list[str] = []


def _boom(*_: object) -> bool:
    """Record that code written in a pattern was run."""
    CALLS.append("boom")
    return True


def _matches(pattern: str, value: object) -> bool:
    return pattern_matcher({"Cat": Cat, "boom": _boom})(pattern, value)


def _reason(pattern: str, value: object) -> str | None:
    """Return why *value* does not match, None when it does."""
    names = {"Cat": Cat, "Color": Color, "int": int, "Half": Half}
    try:
        return None if pattern_matcher(names)(pattern, value) else ""
    except AssertionError as error:
        return str(error)


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        ("Cat()", True),
        ("Cat(name='Felix')", True),
        ("Cat('Felix')", True),
        ("Cat(Cat.BEST)", True),
        ("Cat(name=_)", True),
        ("Cat() | None", True),
        ("None", False),
        ("_", True),
    ],
)
def test_pattern_matcher_matches_like_a_case(pattern: str, expected: bool) -> None:
    """The text is what would follow ``case`` in a match statement."""
    assert _matches(pattern, Cat("Felix")) is expected


def test_pattern_matcher_matches_sequences_and_mappings() -> None:
    """Sequence and mapping patterns work as in a match statement."""
    assert _matches("[Cat('Felix'), *_]", [Cat("Felix"), Cat("Tom")])
    assert _matches("{'pet': Cat()}", {"pet": Cat("Tom"), "age": 3})


@pytest.mark.parametrize(
    ("pattern", "reason"),
    [
        ("Cat(", "not a pattern: "),
        ("Cat(name=f'x')", "not a pattern: JoinedStr is not allowed"),
        ("int()", "not a usable pattern: name 'int' is not defined"),
        ("Cat() if True", "not a pattern: it must be a single pattern"),
        ("_:\n        pass\n    case _", "not a pattern: it must be a single"),
        ("cat", "the bare name 'cat' would match anything"),
        ("Cat(name=name)", "the bare name 'name' would match anything"),
        ("Cat() as cat", "the bare name 'cat' would match anything"),
        ("[Cat(), *rest]", "the bare name 'rest' would match anything"),
        ("{'pet': Cat(), **rest}", "the bare name 'rest' would match anything"),
        ("Dog()", "not a usable pattern: name 'Dog' is not defined"),
        ("Cat.WORST", "not a usable pattern: type object 'Cat' has no attribute"),
        ("Cat('Felix', 3)", "not a usable pattern: Cat() accepts 1 positional"),
    ],
)
def test_pattern_matcher_says_why_a_text_cannot_match(
    pattern: str, reason: str
) -> None:
    """A text that is not a safe pattern is refused with an explanation."""
    with pytest.raises(
        AssertionError, match=reason.replace("(", r"\(").replace(")", r"\)")
    ):
        _matches(pattern, Cat("Felix"))


@pytest.mark.parametrize(
    "pattern",
    [
        "boom()",
        "Cat(name=boom())",
        "Cat(boom('Felix'))",
        "Cat() if boom()",
        "Cat(name=f'{boom()}')",
        "Cat(name=(yes := boom()))",
        "Cat(name=boom() or 'Felix')",
        "Cat(name=boom.__call__)",
        "boom.__globals__",
        "__import__('os')",
        "__builtins__.open",
        "open('fruit')",
        "print()",
        "{boom(): _}",
        "[*boom()]",
        "-boom.real",
        "1 + boom.imag",
        "lambda: boom()",
        "_: boom()  #",
        "_:\n        boom()\n    case _",
        "_:\n        pass\nboom()\nmatch _:\n    case _",
        "_:\n        pass\n@boom\ndef f():\n    pass\nmatch _:\n    case _",
        "Cat()\x00",
        "(" * 5000,
    ],
)
def test_pattern_matcher_never_runs_what_a_pattern_says(pattern: str) -> None:
    """Whatever the text, no code of it runs: it matches or is refused."""
    CALLS.clear()
    for subject in (Cat("Felix"), _boom, 1, [Cat("Tom")], {"pet": Cat("Tom")}):
        try:
            matched = _matches(pattern, subject)
        except AssertionError:
            matched = False
        assert not matched
    assert not CALLS


def test_pattern_matcher_does_not_give_the_builtins() -> None:
    """A pattern only sees the names of its namespace."""
    with pytest.raises(AssertionError, match="name 'int' is not defined"):
        pattern_matcher({})("int()", 1)
    assert pattern_matcher({"int": int})("int()", 1)


class Color(enum.Enum):
    """A color, to be written with its name."""

    RED = 1


@dataclass
class Kitten(Cat):
    """A cat the namespace does not know."""

    toy: str = "ball"


class Half:  # pylint: disable=too-few-public-methods
    """A class giving an attribute its instances do not have."""

    __match_args__ = ("left", "right")
    left = 1


NAMESPACE = pattern_namespace(Cat=Cat, Color=Color)


@pytest.mark.parametrize(
    ("value", "pattern"),
    [
        (None, "None"),
        (True, "True"),
        (3, "3"),
        (-1.5, "-1.5"),
        (2 - 1j, "(2-1j)"),
        ("it's", '"it\'s"'),
        (b"apple", "b'apple'"),
        (math.nan, "float()"),
        (-math.inf, "float()"),
        (complex("nanj"), "complex()"),
        (..., "EllipsisType()"),
        (NotImplemented, "NotImplementedType()"),
        (Color.RED, "Color.RED"),
        (Cat("Felix"), "Cat(name='Felix')"),
        (Kitten("Tom"), "Cat(name='Tom', toy='ball')"),
        ([Cat("Felix"), 1], "[Cat(name='Felix'), 1]"),
        ((1, (2, None)), "[1, [2, None]]"),
        (
            {"pet": Cat("Tom"), 1: [Color.RED]},
            "{'pet': Cat(name='Tom'), 1: [Color.RED]}",
        ),
        ({(1, 2): "pair"}, "dict()"),
        ({"apple", "kiwi"}, "set()"),
        (ValueError("no fruit"), "ValueError()"),
        (len, "object()"),
    ],
)
def test_pattern_serializer_writes_a_pattern_that_matches(
    value: object, pattern: str
) -> None:
    """Every value is written as a pattern the matcher accepts for it."""
    assert pattern_serializer(NAMESPACE)(value) == pattern
    assert pattern_matcher(NAMESPACE)(pattern, value)


def test_pattern_serializer_asks_custom_first() -> None:
    """The custom function writes its own types, and leaves the rest."""

    def custom(value: object, serialize: Callable[[object], str]) -> str | None:
        if isinstance(value, Cat):
            return f"Cat({serialize(value.name)})"
        return None

    serialize = pattern_serializer(NAMESPACE, custom)
    assert serialize([Cat("Felix"), Color.RED]) == "[Cat('Felix'), Color.RED]"
    assert pattern_matcher(NAMESPACE)(
        "[Cat('Felix'), Color.RED]", [Cat("Felix"), Color.RED]
    )


def test_pattern_serializer_needs_a_class_of_the_namespace() -> None:
    """A value no name can describe is an error, not a wildcard."""
    with pytest.raises(ValueError, match="neither Cat nor one of its base classes"):
        pattern_serializer({})(Cat("Felix"))


def test_pattern_namespace_gathers_the_classes_of_a_package() -> None:
    """Builtin classes, the classes of the modules' package, extra names."""
    namespace = pattern_namespace(pytest_remaster, cat=Cat)
    assert namespace["int"] is int
    assert namespace["ValueError"] is ValueError
    assert namespace["EllipsisType"] is type(...)
    assert namespace["GoldenMaster"] is pytest_remaster.GoldenMaster
    assert namespace["cat"] is Cat
    assert "print" not in namespace  # a function
    assert "Path" not in vars(pytest_remaster) or "Path" not in namespace
    assert "int" not in pattern_namespace(builtins=False)


def test_pattern_matcher_compiles_a_pattern_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The same comment on a thousand lines is parsed and compiled once."""
    compiled = []
    compile_pattern = patterns._compile_pattern  # pylint: disable=protected-access

    def counting(text: str, scope: dict[str, object]) -> Callable[[object], bool]:
        compiled.append(text)
        return compile_pattern(text, scope)

    monkeypatch.setattr(patterns, "_compile_pattern", counting)
    matcher = pattern_matcher({"Cat": Cat})
    assert all(matcher("Cat(name='Felix')", Cat("Felix")) for _ in range(1000))
    assert compiled == ["Cat(name='Felix')"]


@pytest.mark.parametrize(
    ("pattern", "value", "reason"),
    [
        ("5", 4, ""),
        ("5 | 6", 4, ""),
        ("Cat('Tom')", Cat("Felix"), "name: expected 'Tom', got 'Felix'"),
        ("Cat(name='Tom')", Cat("Felix"), "name: expected 'Tom', got 'Felix'"),
        ("Cat(name='A' | 'B')", Cat("C"), "name: expected 'A' | 'B', got 'C'"),
        ("Cat()", 3, "expected Cat, got int"),
        ("[int(3)]", [4], "[0]: expected 3, got 4"),
        ("[Cat()]", 3, "expected a list, got int"),
        ("[Cat()]", "Tom", "expected a list, got str"),
        ("[1]", [1, 2], "expected 1 item, got 2"),
        ("[1, 2, *_]", [1], "expected at least 2 items, got 1"),
        ("[1, *_, 2]", [1, 5, 3], "[2]: expected 2, got 3"),
        ("{'pet': 1}", [], "expected a dict, got list"),
        ("{'age': 1, 'pet': 1}", {"age": 1}, "no key 'pet'"),
        ("{-1: [1, 2]}", {-1: [1, 3]}, "[-1][1]: expected 2, got 3"),
        ("{Color.RED: 1}", {Color.RED: 2}, f"[{Color.RED!r}]: expected 1, got 2"),
        ("Half(1, 2)", Half(), "Half has no attribute 'right'"),
        (
            "{'pets': [Cat(), Cat(name='Tom')]}",
            {"pets": [Cat("Felix"), Cat("Kitty")]},
            "['pets'][1].name: expected 'Tom', got 'Kitty'",
        ),
    ],
)
def test_pattern_matcher_names_the_part_that_differs(
    pattern: str, value: object, reason: str
) -> None:
    """The first part that does not match is given with its path."""
    assert _reason(pattern, value) == reason


@pytest.mark.parametrize(
    ("pattern", "values", "reason"),
    [
        ("[1, 2, 3]", [3, 1, 2], None),
        ("[1, *_]", [3, 2, 1], None),
        ("[]", [], None),
        # The wide pattern must leave the only 1 to the narrow one.
        ("[int(), 1]", [1, 2], None),
        ("[int(), 1 | 2, 1]", [1, 2, 3], None),
        ("[1, 1]", [1, 2], "[1]: expected 1, got 2"),
        ("[1, 2]", [2, 3], "[1]: expected 1, got 3"),
        ("[1, 2]", [3, 4], "no item left for 1"),
        ("[1, 2]", [2], "expected 2 items, got 1"),
        (
            "[Cat('A'), Cat('B')]",
            [Cat("B"), Cat("C")],
            "[1].name: expected 'A', got 'C'",
        ),
    ],
)
def test_any_order(pattern: str, values: list[object], reason: str | None) -> None:
    """Each pattern needs an item of its own, wherever it is."""
    assert _reason(pattern, any_order(values)) == reason


def test_any_order_inside_a_value() -> None:
    """The order is free where any_order is, and only there."""
    pattern = "{'pets': [1, 2] | None}"
    assert _reason(pattern, {"pets": any_order([2, 1])}) is None
    assert _reason(pattern, {"pets": [2, 1]})
    assert _reason("[[1, 2], [3, 4]]", any_order([[3, 4], [1, 2]])) is None
    assert _reason("[[1, 2], [3, 4]]", any_order([[4, 3], [1, 2]]))


def test_any_order_is_written_sorted() -> None:
    """The text does not depend on the order of the values."""
    serialize = pattern_serializer(NAMESPACE)
    assert serialize(any_order(["kiwi", "apple"])) == "['apple', 'kiwi']"
    assert serialize(["kiwi", "apple"]) == "['kiwi', 'apple']"


@pytest.mark.parametrize(
    ("pattern", "value", "updated"),
    [
        ("Cat(name = 'Tom')", Cat("Felix"), "Cat(name = 'Felix')"),
        ("[Cat('A'), Cat(),  *_]", [Cat("B"), Cat("C")], "[Cat('B'), Cat(),  *_]"),
        ("[1, _, 3]", [4, 5, 6], "[4, _, 6]"),
        ("{'é': 'à', 'pet': 1}", {"é": "à", "pet": 2}, "{'é': 'à', 'pet': 2}"),
        ("[_, 1 | 2]", [0, 3], "[_, 3]"),
        ("[Color.RED, Cat()]", [1, Cat("A")], "[1, Cat()]"),
        # Another shape: that part is written whole, the rest is kept.
        ("[_, Cat()]", [0, Color.RED], "[_, Color.RED]"),
        ("{'a': [1], 'b': _}", {"a": [1, 2], "b": 3}, "{'a': [1, 2], 'b': _}"),
        ("Cat(name='A')", 3, "3"),
        (
            "[Cat('B'), Cat(name='A')]",
            any_order([Cat("C"), Cat("B")]),
            "[Cat('B'), Cat(name='C')]",
        ),
        ("5", 5, "5"),
        # Not usable as it is: only the whole value can be written.
        ("Dog(name='A')", Cat("A"), None),
        ("Cat(", Cat("A"), None),
    ],
)
def test_update_keeps_what_matches(
    pattern: str, value: object, updated: str | None
) -> None:
    """Only the parts that differ change, the rest is kept to the letter."""
    matcher = pattern_matcher(NAMESPACE)
    assert matcher.update(pattern, value, pattern_serializer(NAMESPACE)) == updated


def test_update_gives_up_on_a_serializer_that_does_not_match() -> None:
    """A wrong serializer cannot make it loop."""
    matcher = pattern_matcher(NAMESPACE)
    assert matcher.update("[1, 2]", [1, 3], lambda _: "4") is None


def test_remaster_keeps_the_rest_of_a_pattern(pytester: pytest.Pytester) -> None:
    """The placeholder and the detail of a comment survive its update."""
    fruits = _write(
        pytester,
        "fruits.txt",
        "banana  # fruit: Fruit(size=4, name='{{ long }}' | 'kiwi')\n",
    )
    pytester.makepyfile(TEST_FRUITS)
    pytester.runpytest("--remaster").assert_outcomes(passed=1, errors=1)
    assert fruits.read_text() == (
        "banana  # fruit: Fruit(size=6, name='{{ long }}' | 'kiwi')\n"
    )
    pytester.runpytest("--no-remaster").assert_outcomes(passed=1)
