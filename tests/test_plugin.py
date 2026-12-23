"""Basic tests for the pytest-remaster plugin."""

from __future__ import annotations

import pytest

from tests.helpers import InnerTest


def test_remaster_option_default(inner_test: InnerTest) -> None:
    """The --remaster CLI option defaults to None (falls back to ini)."""
    inner_test("""
        def test_default(pytestconfig):
            assert pytestconfig.getoption("remaster") is None
        """).run(passed=1)


def test_remaster_ini_default(inner_test: InnerTest) -> None:
    """The remaster-by-default ini option defaults to True."""
    inner_test("""
        def test_ini(pytestconfig):
            assert pytestconfig.getini("remaster-by-default") is True
        """).run(passed=1)


def test_remaster_flag_enables(inner_test: InnerTest) -> None:
    """Passing --remaster sets the option to True."""
    inner_test("""
        def test_flag(pytestconfig):
            assert pytestconfig.getoption("remaster") is True
        """).run("--remaster", passed=1)


def test_no_remaster_flag_disables(inner_test: InnerTest) -> None:
    """Passing --no-remaster sets the option to False."""
    inner_test("""
        def test_flag(pytestconfig):
            assert pytestconfig.getoption("remaster") is False
        """).run("--no-remaster", passed=1)


def test_remaster_fixture(inner_test: InnerTest) -> None:
    """The remaster fixture resolves CLI > ini correctly."""
    inner_test("""
        def test_fixture_default(remaster):
            assert remaster is True
        """).run(passed=1)


def test_remaster_fixture_no_remaster(inner_test: InnerTest) -> None:
    """The remaster fixture returns False with --no-remaster."""
    inner_test("""
        def test_fixture_off(remaster):
            assert remaster is False
        """).run("--no-remaster", passed=1)


def test_remaster_ini_override(
    pytester: pytest.Pytester, inner_test: InnerTest
) -> None:
    """Setting remaster-by-default=false in ini changes the default."""
    pytester.makeini(
        """
        [pytest]
        remaster-by-default = false
        """
    )
    inner_test("""
        def test_fixture_ini_false(remaster):
            assert remaster is False
        """).run(passed=1)


def test_remaster_marker_enables(
    pytester: pytest.Pytester, inner_test: InnerTest
) -> None:
    """@pytest.mark.remaster turns remastering on over a strict ini."""
    pytester.makeini(
        """
        [pytest]
        remaster-by-default = false
        """
    )
    inner_test("""
        import pytest

        @pytest.mark.remaster
        def test_marked(remaster):
            assert remaster is True

        def test_unmarked(remaster):
            assert remaster is False
        """).run("--strict-markers", passed=2)


def test_remaster_marker_false_pins_strict(inner_test: InnerTest) -> None:
    """remaster(False) keeps one test strict under remaster-by-default=true."""
    inner_test("""
        import pytest

        @pytest.mark.remaster(False)
        def test_pinned(remaster):
            assert remaster is False

        def test_default(remaster):
            assert remaster is True
        """).run("--strict-markers", passed=2)


def test_cli_wins_over_marker(inner_test: InnerTest) -> None:
    """Explicit --remaster overrides remaster(False): deliberate runs always can."""
    inner_test("""
        import pytest

        @pytest.mark.remaster(False)
        def test_pinned(remaster):
            assert remaster is True

        @pytest.mark.remaster
        def test_marked(remaster):
            assert remaster is True
        """).run("--remaster", "--strict-markers", passed=2)

    inner_test("""
        import pytest

        @pytest.mark.remaster
        def test_marked(remaster):
            assert remaster is False
        """).run("--no-remaster", "--strict-markers", passed=1)


def test_remaster_marker_on_class(
    pytester: pytest.Pytester, inner_test: InnerTest
) -> None:
    """The marker applies to every test of a marked class."""
    pytester.makeini(
        """
        [pytest]
        remaster-by-default = false
        """
    )
    inner_test("""
        import pytest

        @pytest.mark.remaster
        class TestSuite:
            def test_inherits(self, remaster):
                assert remaster is True
        """).run("--strict-markers", passed=1)
