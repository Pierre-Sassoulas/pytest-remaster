"""Tests for remaster=False on one check call."""

from __future__ import annotations

import pytest

from tests.helpers import InnerTest

TEST_PINNED_AND_FREE = """
    from pathlib import Path

    HERE = Path(__file__).parent

    def test_fruits(golden_master):
        with golden_master.collecting():
            golden_master.check("banana", HERE / "pinned.txt", remaster=False)
            golden_master.check("cherry", HERE / "free.txt")
    """


def test_pinned_file_is_kept_under_remaster(pytester: pytest.Pytester) -> None:
    """--remaster rewrites the other files, never the pinned one."""
    (pytester.path / "pinned.txt").write_text("apple\n")
    (pytester.path / "free.txt").write_text("grape\n")
    pytester.makepyfile(TEST_PINNED_AND_FREE)
    result = pytester.runpytest("--remaster")
    result.assert_outcomes(failed=1, errors=1)
    result.stdout.fnmatch_lines([
        "*-apple+banana",
        "*This check has remaster=False: update *pinned.txt by hand.*",
    ])
    result.stdout.no_fnmatch_line("*To update *pinned.txt, run:*")
    assert (pytester.path / "pinned.txt").read_text() == "apple\n"
    assert (pytester.path / "free.txt").read_text() == "cherry\n"


def test_pinned_file_that_matches_passes(pytester: pytest.Pytester) -> None:
    (pytester.path / "pinned.txt").write_text("banana\n")
    (pytester.path / "free.txt").write_text("cherry\n")
    pytester.makepyfile(TEST_PINNED_AND_FREE)
    pytester.runpytest("--remaster").assert_outcomes(passed=1)


def test_pinned_file_is_never_created(
    pytester: pytest.Pytester, inner_test: InnerTest
) -> None:
    result = inner_test("""
        from pathlib import Path

        def test_fruit(golden_master):
            golden_master.check(
                "banana", Path(__file__).parent / "pinned.txt", remaster=False
            )
        """).run("--remaster", failed=1)
    result.stdout.fnmatch_lines([
        "*does not exist. This check has remaster=False: create *pinned.txt by hand."
    ])
    assert not (pytester.path / "pinned.txt").exists()


def test_pin_ends_with_the_call(pytester: pytest.Pytester) -> None:
    """A later check in the same test remasters again."""
    pytester.makepyfile(
        """
        from pathlib import Path

        HERE = Path(__file__).parent

        def test_fruits(golden_master):
            with golden_master.collecting():
                golden_master.check("banana", HERE / "pinned.txt", remaster=False)
            golden_master.check("cherry", HERE / "free.txt")
        """
    )
    (pytester.path / "pinned.txt").write_text("banana\n")
    pytester.runpytest("--remaster").assert_outcomes(passed=1, errors=1)
    assert (pytester.path / "free.txt").read_text() == "cherry\n"


def test_known_bug_with_strict_xfail(
    pytester: pytest.Pytester, inner_test: InnerTest
) -> None:
    """The pinned file keeps the right answer while the code is wrong."""
    (pytester.path / "pinned.txt").write_text("banana\n")
    inner_test("""
        from pathlib import Path

        import pytest

        @pytest.mark.xfail(reason="the monkey eats the banana", strict=True)
        def test_fruit(golden_master):
            golden_master.check(
                "peel", Path(__file__).parent / "pinned.txt", remaster=False
            )
        """).run("--remaster", xfailed=1)
    assert (pytester.path / "pinned.txt").read_text() == "banana\n"


def test_check_each_pins_every_output(
    pytester: pytest.Pytester, inner_test: InnerTest
) -> None:
    case = pytester.mkdir("basket")
    (case / "expected.txt").write_text("apple\n")
    inner_test("""
        from pathlib import Path

        from pytest_remaster import CaseData

        def test_basket(golden_master):
            golden_master.check_each(
                CaseData(Path(__file__).parent / "basket"),
                runner=lambda case: "banana",
                extractors={".txt": lambda fruit: fruit, ".json": lambda fruit: 3},
                remaster=False,
            )
        """).run("--remaster", failed=1)
    assert (case / "expected.txt").read_text() == "apple\n"
    assert not (case / "expected.json").exists()


def test_check_all_keeps_extra_files(
    pytester: pytest.Pytester, inner_test: InnerTest
) -> None:
    case = pytester.mkdir("basket")
    (case / "expected_0.txt").write_text("apple\n")
    (case / "expected_1.txt").write_text("banana\n")
    result = inner_test("""
        from pathlib import Path

        def test_basket(golden_master):
            golden_master.check_all(
                ["apple"],
                Path(__file__).parent / "basket",
                suffix=".txt",
                remaster=False,
            )
        """).run("--remaster", failed=1)
    result.stdout.fnmatch_lines(["*This check has remaster=False: clean up by hand."])
    assert (case / "expected_1.txt").exists()


def test_check_inline_keeps_the_comments(pytester: pytest.Pytester) -> None:
    source = pytester.path / "basket.py"
    source.write_text("2 + 3  # total: 6\n")
    pytester.makepyfile(
        test_basket="""
        from pathlib import Path

        def total(line):
            return sum(int(number) for number in line.code.split("+"))

        def test_basket(golden_master):
            golden_master.check_inline(
                Path(__file__).parent / "basket.py", {"total": total}, remaster=False
            )
        """
    )
    result = pytester.runpytest("--remaster", "test_basket.py")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines([
        "*basket.py:1: total: expected '6', got '5'",
        "*This check has remaster=False: update *basket.py by hand.",
    ])
    assert source.read_text() == "2 + 3  # total: 6\n"


def test_xfail_test_never_remasters(
    pytester: pytest.Pytester, inner_test: InnerTest
) -> None:
    """No remaster=False needed: an expected failure is never stored."""
    (pytester.path / "banana.txt").write_text("banana\n")
    inner_test("""
        from pathlib import Path

        import pytest

        @pytest.mark.xfail(reason="the monkey eats the banana", strict=True)
        def test_monkey(golden_master):
            golden_master.check("peel", Path(__file__).parent / "banana.txt")
        """).run("--remaster", xfailed=1)
    assert (pytester.path / "banana.txt").read_text() == "banana\n"


def test_xfail_added_at_run_time_never_remasters(
    pytester: pytest.Pytester, inner_test: InnerTest
) -> None:
    (pytester.path / "banana.txt").write_text("banana\n")
    inner_test("""
        from pathlib import Path

        import pytest

        def test_monkey(golden_master, request):
            request.applymarker(pytest.mark.xfail(reason="hungry", strict=True))
            golden_master.check("peel", Path(__file__).parent / "banana.txt")
        """).run("--remaster", xfailed=1)
    assert (pytester.path / "banana.txt").read_text() == "banana\n"


def test_xfail_whose_condition_is_false_remasters(
    pytester: pytest.Pytester, inner_test: InnerTest
) -> None:
    (pytester.path / "banana.txt").write_text("banana\n")
    inner_test("""
        from pathlib import Path

        import pytest

        @pytest.mark.xfail(False, reason="only on the moon")
        def test_monkey(golden_master):
            golden_master.check("peel", Path(__file__).parent / "banana.txt")
        """).run("--remaster", passed=1, errors=1)
    assert (pytester.path / "banana.txt").read_text() == "peel\n"


def test_runxfail_shows_why_the_file_is_kept(
    pytester: pytest.Pytester, inner_test: InnerTest
) -> None:
    """--runxfail shows the failure; the file still holds the right answer."""
    (pytester.path / "banana.txt").write_text("banana\n")
    result = inner_test("""
        from pathlib import Path

        import pytest

        @pytest.mark.xfail(reason="the monkey eats the banana")
        def test_monkey(golden_master):
            golden_master.check("peel", Path(__file__).parent / "banana.txt")
        """).run("--remaster", "--runxfail", failed=1)
    result.stdout.fnmatch_lines([
        "*This test is expected to fail (xfail): update *banana.txt by hand."
    ])
    assert (pytester.path / "banana.txt").read_text() == "banana\n"
