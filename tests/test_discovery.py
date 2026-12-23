"""Tests for test case discovery."""

from __future__ import annotations

import pytest

from tests.helpers import InnerTest


def test_discover_test_cases(inner_test: InnerTest) -> None:
    """discover_test_cases() finds leaf directories."""
    inner_test("""
        from pathlib import Path
        from pytest_remaster import discover_test_cases

        def test_discover(tmp_path):
            # Create hierarchy: base/a/case1/ and base/a/case2/ and base/b/
            (tmp_path / "a" / "case1").mkdir(parents=True)
            (tmp_path / "a" / "case1" / "command").write_text("hello")
            (tmp_path / "a" / "case2").mkdir(parents=True)
            (tmp_path / "a" / "case2" / "command").write_text("bye")
            (tmp_path / "b").mkdir()
            (tmp_path / "b" / "command").write_text("help")

            cases = discover_test_cases(tmp_path)
            # Returns pytest.param objects; extract the path from .values[0]
            names = [c.values[0].input.name for c in cases]
            assert sorted(names) == ["b", "case1", "case2"]

            # CaseData.expected() works for directory cases
            case = cases[0].values[0]
            assert case.expected(0).name == "expected_0"
            assert case.expected(1, ".txt").name == "expected_1.txt"
            # IDs are relative paths
            ids = [c.id for c in cases]
            assert sorted(ids) == ["a/case1", "a/case2", "b"]

            # Custom is_case: directory with a subdirectory is still a case
            (tmp_path / "c").mkdir()
            (tmp_path / "c" / "input.py").write_text("pass")
            (tmp_path / "c" / "subpkg").mkdir()
            (tmp_path / "c" / "subpkg" / "__init__.py").write_text("")
            custom = discover_test_cases(
                tmp_path, is_case=lambda p: any(p.glob("*.py"))
            )
            custom_names = [c.values[0].input.name for c in custom]
            assert "c" in custom_names
        """).run(passed=1)


def test_discover_test_files(inner_test: InnerTest) -> None:
    """discover_test_files() finds files matching a pattern."""
    inner_test("""
        from pathlib import Path
        from pytest_remaster import discover_test_files

        def test_discover(tmp_path):
            (tmp_path / "a.py").write_text("pass")
            (tmp_path / "b.txt").write_text("hello")
            (tmp_path / "sub").mkdir()
            (tmp_path / "sub" / "c.py").write_text("pass")

            py_files = discover_test_files(tmp_path, "*.py")
            # Returns pytest.param objects; extract the path from .values[0]
            names = [p.values[0].input.name for p in py_files]
            assert sorted(names) == ["a.py", "c.py"]

            # CaseData.expected() works for file cases
            case = py_files[0].values[0]
            assert case.expected(suffix=".txt").name == "a.txt"
            # IDs are relative paths
            ids = [p.id for p in py_files]
            assert sorted(ids) == ["a.py", "sub/c.py"]
        """).run(passed=1)


def test_discover_test_cases_marks(
    pytester: pytest.Pytester, inner_test: InnerTest
) -> None:
    """A case's own file decides its marks; the test body stays a plain loop."""
    cases = pytester.mkdir("cases")
    for fruit in ("apple", "banana"):
        (cases / fruit).mkdir()
        (cases / fruit / "expected.txt").write_text(f"{fruit}\n")
    (cases / "banana" / "known_bug.txt").write_text("the monkey ate it")
    result = inner_test("""
        from pathlib import Path

        import pytest

        from pytest_remaster import discover_test_cases

        def known_bug(path):
            reason = path / "known_bug.txt"
            if not reason.exists():
                return ()
            return pytest.mark.xfail(reason=reason.read_text(), strict=True)

        @pytest.mark.parametrize(
            "case",
            discover_test_cases(Path(__file__).parent / "cases", marks=known_bug),
        )
        def test_fruit(case, golden_master):
            eaten = case.input.name == "banana"
            golden_master.check(
                "peel" if eaten else case.input.name, case.expected(suffix=".txt")
            )
        """).run("--remaster", "-rx", passed=1, xfailed=1)
    result.stdout.fnmatch_lines(["*XFAIL*banana*the monkey ate it"])
    assert (cases / "banana" / "expected.txt").read_text() == "banana\n"


def test_discover_test_files_marks(
    pytester: pytest.Pytester, inner_test: InnerTest
) -> None:
    pytester.makefile(".txt", apple="", banana="")
    inner_test("""
        from pathlib import Path

        import pytest

        from pytest_remaster import discover_test_files

        def skip_banana(path):
            if "banana" in path.name:
                return [pytest.mark.skip(reason="no banana")]
            return []

        @pytest.mark.parametrize(
            "case",
            discover_test_files(Path(__file__).parent, "*.txt", marks=skip_banana),
        )
        def test_fruit(case):
            pass
        """).run(passed=1, skipped=1)
