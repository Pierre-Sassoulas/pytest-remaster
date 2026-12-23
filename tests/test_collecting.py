"""Tests for the collecting() failure-aggregation context manager."""

from __future__ import annotations

from tests.helpers import InnerTest


def test_collecting_reports_all_mismatches(inner_test: InnerTest) -> None:
    """Every failing check() inside collecting() is reported in one failure."""
    result = inner_test("""
        from pathlib import Path

        def test_collect(golden_master, tmp_path):
            (tmp_path / "a.txt").write_text("old a\\n")
            (tmp_path / "b.txt").write_text("old b\\n")
            with golden_master.collecting():
                golden_master.check("new a", tmp_path / "a.txt")
                golden_master.check("new b", tmp_path / "b.txt")
                golden_master.check("c", tmp_path / "missing.txt")
        """).run("--no-remaster", failed=1)
    result.stdout.fnmatch_lines([
        "*3 golden master mismatches:*",
        "*Mismatch at *a.txt:*",
        "*Mismatch at *b.txt:*",
        "*Expected file *missing.txt does not exist*",
    ])


def test_collecting_all_pass(inner_test: InnerTest) -> None:
    """collecting() is a no-op when every check() matches."""
    inner_test("""
        from pathlib import Path

        def test_collect(golden_master, tmp_path):
            (tmp_path / "a.txt").write_text("a\\n")
            (tmp_path / "b.txt").write_text("b\\n")
            with golden_master.collecting():
                golden_master.check("a", tmp_path / "a.txt")
                golden_master.check("b", tmp_path / "b.txt")
        """).run("--no-remaster", passed=1)


def test_collecting_single_mismatch_singular(inner_test: InnerTest) -> None:
    """A single collected mismatch is reported with a singular header."""
    result = inner_test("""
        from pathlib import Path

        def test_collect(golden_master, tmp_path):
            (tmp_path / "a.txt").write_text("old\\n")
            with golden_master.collecting():
                golden_master.check("new", tmp_path / "a.txt")
        """).run("--no-remaster", failed=1)
    result.stdout.fnmatch_lines(["*1 golden master mismatch:*"])


def test_collecting_matcher_detail(inner_test: InnerTest) -> None:
    """Matcher AssertionError details from several scenarios are aggregated."""
    result = inner_test("""
        from pathlib import Path

        from pytest_remaster import Comparison

        def explain(actual, expected):
            raise AssertionError(f"golden={expected} actual={actual} tol=0.5")

        def test_collect(golden_master, tmp_path):
            (tmp_path / "nominal.txt").write_text("1.0\\n")
            (tmp_path / "degraded.txt").write_text("2.0\\n")
            with golden_master.collecting():
                shown = Comparison(matcher=explain)
                golden_master.check(3.0, tmp_path / "nominal.txt", comparison=shown)
                golden_master.check(4.0, tmp_path / "degraded.txt", comparison=shown)
        """).run("--no-remaster", failed=1)
    result.stdout.fnmatch_lines([
        "*golden=1.0 actual=3.0 tol=0.5*",
        "*golden=2.0 actual=4.0 tol=0.5*",
    ])


def test_collecting_remaster_unaffected(inner_test: InnerTest) -> None:
    """In remaster mode, collecting() changes nothing.

    Files are updated and assert_remastered() reports them at teardown.
    """
    result = inner_test("""
        from pathlib import Path

        def test_collect(golden_master, tmp_path):
            (tmp_path / "a.txt").write_text("old a\\n")
            (tmp_path / "b.txt").write_text("old b\\n")
            with golden_master.collecting():
                golden_master.check("new a", tmp_path / "a.txt")
                golden_master.check("new b", tmp_path / "b.txt")
            assert (tmp_path / "a.txt").read_text() == "new a\\n"
            assert (tmp_path / "b.txt").read_text() == "new b\\n"
        """).run("--remaster", passed=1, errors=1)
    result.stdout.fnmatch_lines(["*updated*a.txt*", "*updated*b.txt*"])


def test_collecting_exception_propagates(inner_test: InnerTest) -> None:
    """A non-mismatch exception in the body propagates unchanged."""
    result = inner_test("""
        from pathlib import Path

        def test_collect(golden_master, tmp_path):
            (tmp_path / "a.txt").write_text("old\\n")
            with golden_master.collecting():
                golden_master.check("new", tmp_path / "a.txt")
                raise ValueError("simulation crashed")
        """).run("--no-remaster", failed=1)
    result.stdout.fnmatch_lines(["*ValueError: simulation crashed*"])


def test_collecting_check_all_count_mismatch(inner_test: InnerTest) -> None:
    """check_all() count mismatches are collected too."""
    result = inner_test("""
        from pathlib import Path

        def test_collect(golden_master, tmp_path):
            (tmp_path / "expected_0.txt").write_text("a\\n")
            (tmp_path / "expected_1.txt").write_text("b\\n")
            (tmp_path / "other.txt").write_text("old\\n")
            with golden_master.collecting():
                golden_master.check_all(["a"], tmp_path, suffix=".txt")
                golden_master.check("new", tmp_path / "other.txt")
        """).run("--no-remaster", failed=1)
    result.stdout.fnmatch_lines([
        "*2 golden master mismatches:*",
        "*Expected 2 results but got 1*",
        "*Mismatch at *other.txt:*",
    ])


def test_collecting_nested_reports_at_outermost_exit(inner_test: InnerTest) -> None:
    """Nested collecting() blocks defer everything to the outermost exit."""
    result = inner_test("""
        from pathlib import Path

        def test_nested(golden_master, tmp_path):
            (tmp_path / "outer.txt").write_text("old\\n")
            (tmp_path / "inner.txt").write_text("old\\n")
            with golden_master.collecting():
                golden_master.check("new", tmp_path / "outer.txt")
                # A helper wrapping its own collecting() must not flush
                # early nor degrade the outer block to fail-fast
                with golden_master.collecting():
                    golden_master.check("new", tmp_path / "inner.txt")
                golden_master.check("new", tmp_path / "missing.txt")
        """).run("--no-remaster", failed=1)
    result.stdout.fnmatch_lines([
        "*3 golden master mismatches:*",
        "*Mismatch at *outer.txt:*",
        "*Mismatch at *inner.txt:*",
        "*missing.txt does not exist*",
    ])
