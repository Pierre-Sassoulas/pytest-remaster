"""Tests for check_inline(max_width=): where remaster writes a comment."""

from __future__ import annotations

import pytest

from pytest_remaster.placement import only_follows
from tests.helpers import InnerTest

TEST_FRUITS = """
    from pathlib import Path

    def test_fruits(golden_master):
        golden_master.check_inline(
            Path(__file__).parent / "{name}",
            {{"size": lambda line: len(line.code), "shout": lambda line: "APPLE"}},
            max_width={max_width},
            version=(3, 14),
        )
    """


@pytest.mark.parametrize(
    ("max_width", "before", "after"),
    [
        pytest.param(None, "# +1: size:\napple\n", "# +1: size: 5\napple\n", id="off"),
        pytest.param(16, "# +1: size:\napple\n", "apple  # size: 5\n", id="fits"),
        pytest.param(
            15, "# +1: size:\napple\n", "# +1: size: 5\napple\n", id="one too many"
        ),
        pytest.param(
            15, "  apple  # size:\n", "  # +1: size: 7\n  apple\n", id="goes above"
        ),
        pytest.param(
            15, "apple  # size:\r\n", "# +1: size: 5\r\napple\r\n", id="line endings"
        ),
        pytest.param(
            15, "apple  # size:", "# +1: size: 5\napple", id="no last newline"
        ),
        pytest.param(16, "apple\n# -1: size:\n", "apple  # size: 5\n", id="from below"),
        pytest.param(
            21,
            "apple  # shout:  # size:\n",
            "# +1: size: 5\napple  # shout: APPLE\n",
            id="only what does not fit",
        ),
        pytest.param(
            5,
            "apple  # shout:  # size:\n",
            "# +2: shout: APPLE\n# +1: size: 5\napple\n",
            id="both above, in order",
        ),
        pytest.param(
            40,
            "# +1: shout:\napple  # size: 5\n",
            "apple  # size: 5  # shout: APPLE\n",
            id="after another",
        ),
        pytest.param(
            15,
            "apple  # size: 5\nfig # size: 9\n",
            "apple  # size: 5\nfig # size: 3\n",
            id="a matching comment never moves",
        ),
        pytest.param(
            30,
            "# +1: >=3.0: size:\napple\n",
            "apple  # >=3.0: size: 5\n",
            id="keeps the version",
        ),
        pytest.param(
            12,
            "fig  # +1: size:\napple\n",
            "fig\n# +1: size: 5\napple\n",
            id="from another line of code",
        ),
        pytest.param(
            99,
            "# +1: size:\napple # sweet\n",
            "# +1: size: 13\napple # sweet\n",
            id="not after another comment",
        ),
        pytest.param(
            99, "# +1: size:\n\nfig\n", "# +1: size: 0\n\nfig\n", id="about no code"
        ),
        pytest.param(
            99,
            "# +1: size:\napple \\\nfig\n",
            "# +1: size: 7\napple \\\nfig\n",
            id="not after a backslash",
        ),
        pytest.param(
            5,
            "apple \\\nfig  # size:\n",
            "apple \\\nfig  # size: 3\n",
            id="not between a backslash and its line",
        ),
        # What points at a line follows it, another check and version included.
        pytest.param(
            16,
            "# +3: size: 4\n# +1: size:\napple\nkiwi\n# 4: size: 4\n# 4: <3: size: 1\n",
            "# +2: size: 4\napple  # size: 5\nkiwi\n# 3: size: 4\n# 3: <3: size: 1\n",
            id="renumbers after a removal",
        ),
        pytest.param(
            5,
            "# +2: color: red\napple  # size:\nkiwi\n# -1: size: 4\n",
            "# +3: color: red\n# +1: size: 5\napple\nkiwi\n# -1: size: 4\n",
            id="renumbers after an addition",
        ),
        pytest.param(
            99,
            "# +1: color: red\n# +1: size:\napple\n",
            "# +1: color: red\n# +1: size: 5\napple\n",
            id="a line pointed at stays",
        ),
    ],
)
def test_remaster_places_the_comments(
    inner_test: InnerTest, max_width: int | None, before: str, after: str
) -> None:
    """A comment goes after its line when it fits, else above."""
    inner = inner_test(TEST_FRUITS.format(name="fruits.txt", max_width=max_width))
    fruits = inner.pytester.path / "fruits.txt"
    fruits.write_bytes(before.encode())
    inner.run("--remaster", passed=1, errors=1)
    assert fruits.read_bytes().decode() == after
    inner.run("--no-remaster", passed=1)


@pytest.mark.parametrize(
    ("max_width", "before", "after"),
    [
        pytest.param(
            99,
            "# +1: size:\nx = '''\nfig'''\n",
            "# +1: size: 7\nx = '''\nfig'''\n",
            id="not after an opened string",
        ),
        pytest.param(
            99,
            "# +1: size:\nx = f'''\nfig{1}'''\n",
            "# +1: size: 8\nx = f'''\nfig{1}'''\n",
            id="nor an opened f-string",
        ),
        pytest.param(
            5,
            "x = '''\nfig'''  # size:\n",
            "x = '''\nfig'''  # size: 6\n",
            id="not inside a string",
        ),
        pytest.param(
            99,
            "# +1: size:\nx = (\n",
            "# +1: size: 5\nx = (\n",
            id="nothing moves in a broken file",
        ),
        pytest.param(
            99, "# +1: size:\nx = 'fig'\n", "x = 'fig'  # size: 9\n", id="else moves"
        ),
    ],
)
def test_moving_a_comment_never_changes_python_code(
    inner_test: InnerTest, max_width: int, before: str, after: str
) -> None:
    """A comment stays where it is rather than become a part of a string."""
    inner = inner_test(TEST_FRUITS.format(name="fruits.py", max_width=max_width))
    fruits = inner.pytester.path / "fruits.py"
    fruits.write_text(before, encoding="utf-8")
    inner.run("--remaster", passed=1, errors=1)
    assert fruits.read_text(encoding="utf-8") == after
    inner.run("--no-remaster", passed=1)


TEST_LINES = """
    from pathlib import Path

    import pytest

    FRUITS = Path(__file__).parent / "fruits.txt"

    def find(text, line):
        names = [name.split("#")[0].strip() for name in text.splitlines()]
        if not names[line.lineno - 1]:
            pytest.fail("no fruit on this line")
        return f"{{names[line.lineno - 1]}} on {{line.lineno}}"

    def test_fruits(golden_master):
        before = FRUITS.read_text()
        golden_master.check_inline(
            FRUITS,
            {{"fruit": lambda line: find({text}, line)}},
            max_width=30,
        )
    """
MOVING = "# +1: fruit:\napple\nkiwi  # fruit: kiwi on 3\n"


def test_line_numbers_in_values_follow_a_move(inner_test: InnerTest) -> None:
    """One run is enough, for the comment that moved and those below it."""
    inner = inner_test(TEST_LINES.format(text="line.path.read_text()"))
    fruits = inner.pytester.path / "fruits.txt"
    fruits.write_text(MOVING, encoding="utf-8")
    result = inner.run("--remaster", passed=1, errors=1)
    result.stdout.no_fnmatch_line("*once more*")
    assert fruits.read_text(encoding="utf-8") == (
        "apple  # fruit: apple on 1\nkiwi  # fruit: kiwi on 2\n"
    )
    inner.run("--no-remaster", passed=1)


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(MOVING, id="the runner fails"),
        pytest.param(MOVING + "fig  # fruit: fig on 4\n", id="another fruit"),
        pytest.param(
            "apple\n# -1: fruit:\nkiwi  # fruit: kiwi on 3\n", id="below its line"
        ),
    ],
)
def test_a_runner_that_does_not_read_again_is_not_trusted(
    inner_test: InnerTest, content: str
) -> None:
    """Its values are about the old lines: a second run is asked for."""
    inner = inner_test(TEST_LINES.format(text="before"))
    fruits = inner.pytester.path / "fruits.txt"
    fruits.write_text(content, encoding="utf-8")
    result = inner.run("--remaster", passed=1, errors=1)
    result.stdout.fnmatch_lines(["*fruits.txt: some lines moved*once more"])
    assert "kiwi  # fruit: kiwi on 3" in fruits.read_text(encoding="utf-8")
    inner.run("--remaster", passed=1, errors=1)
    inner.run("--no-remaster", passed=1)


@pytest.mark.parametrize(
    ("expected", "actual", "follows"),
    [
        ("Fruit(line=3)", "Fruit(line=2)", True),
        ("Fruit(line=3, size=9)", "Fruit(line=2, size=9)", True),
        ("Fruit(line=3)", "Fruit(line=4)", False),
        ("Fruit(line=3, size=9)", "Fruit(line=2, size=8)", False),
        ("Fruit(line=3)", "Cat(line=2)", False),
        ("3", "[2, 2]", False),
    ],
)
def test_only_follows(expected: str, actual: str, follows: bool) -> None:
    """Line 3 is now line 2: nothing else may change."""
    changed = {(1, "fruit"): (expected, actual, "")}
    assert only_follows(changed, {3: 2}) is follows
