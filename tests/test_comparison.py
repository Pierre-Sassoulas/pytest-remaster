"""Tests for the Comparison type.

Like the tolerance_matcher tests, these build the object directly: its
rules are checked where it is written, before any golden_master runs.
"""

from __future__ import annotations

import pytest

from pytest_remaster import Comparison
from tests.helpers import InnerTest


def _same(actual: object, expected: object) -> bool:
    return actual == expected


def test_default_is_text_equality() -> None:
    comparison = Comparison()
    assert comparison.normalizers == ()
    assert comparison.normalize("apple  ") == "apple  "
    assert comparison.matcher_for("apple") is None


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"matcher": _same, "normalizers": [str.strip]}, "mutually exclusive"),
        ({"deserializer": int}, "deserializer requires matcher"),
        ({"roundtrip": True}, "roundtrip requires matcher and deserializer"),
        ({"matcher": _same, "roundtrip": True}, "roundtrip requires"),
    ],
)
def test_combination_that_makes_no_sense_fails_at_once(
    fields: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        Comparison(**fields)  # type: ignore[arg-type]


def test_matcher_is_returned_as_is_without_roundtrip() -> None:
    assert Comparison(matcher=_same).matcher_for("3") is _same


def test_roundtrip_matcher_sees_the_stored_actual() -> None:
    """The raw actual is replaced by what was written to the file."""
    seen: list[object] = []

    def remember(actual: object, expected: object) -> bool:
        seen.append((actual, expected))
        return True

    comparison = Comparison(deserializer=int, matcher=remember, roundtrip=True)
    matcher = comparison.matcher_for("3")
    assert matcher is not None
    assert matcher(3.4, 5)
    assert seen == [(3, 5)]


def test_output_comparison_replaces_the_shared_one(inner_test: InnerTest) -> None:
    """An output can go back to text equality under a shared matcher."""
    inner_test("""
        from pytest_remaster import CaseData, Comparison, Output

        def test_basket(golden_master, tmp_path):
            (tmp_path / "expected.count").write_text("3\\n")
            (tmp_path / "expected.fruit").write_text("apple\\n")
            golden_master.check_each(
                CaseData(input=tmp_path),
                runner=lambda case: {"count": 4, "fruit": "banana"},
                extractors={
                    ".count": lambda basket: basket["count"],
                    ".fruit": Output(
                        lambda basket: basket["fruit"], comparison=Comparison()
                    ),
                },
                comparison=Comparison(matcher=lambda actual, expected: True),
            )
        """).run("--no-remaster", failed=1)


def test_normalizers_apply_in_order() -> None:
    """Each normalizer receives the result of the one before."""
    shout_then_strip = Comparison(normalizers=[str.upper, str.strip])
    assert shout_then_strip.normalize("  apple ") == "APPLE"
    first_letter = Comparison(normalizers=[str.strip, lambda text: text[0]])
    assert first_letter.normalize("  apple ") == "a"
    assert (
        Comparison(normalizers=[lambda text: text[0], str.strip]).normalize("  apple ")
        == ""
    )


def test_normalizers_must_be_a_list() -> None:
    with pytest.raises(TypeError, match=r"normalizers=\[\.\.\.\]"):
        Comparison(normalizers=str.strip)  # type: ignore[arg-type]


CONFTEST = """
    import pytest

    from pytest_remaster import Comparison

    @pytest.fixture
    def golden_master(golden_master):
        golden_master.comparison = Comparison(normalizers=[str.lower])
        return golden_master
"""


def test_fixture_comparison_is_the_default(
    pytester: pytest.Pytester, inner_test: InnerTest
) -> None:
    """A conftest sets the comparison once for every check below it."""
    pytester.makeconftest(CONFTEST)
    inner_test("""
        def test_basket(golden_master, tmp_path):
            (tmp_path / "fruit.txt").write_text("apple\\n")
            (tmp_path / "expected_0.txt").write_text("banana\\n")
            golden_master.check("APPLE", tmp_path / "fruit.txt")
            golden_master.check_all(["BANANA"], tmp_path, suffix=".txt")
        """).run("--no-remaster", passed=1)


def test_call_comparison_wins_over_the_fixture(
    pytester: pytest.Pytester, inner_test: InnerTest
) -> None:
    """Comparison() on one call is strict again, whatever the fixture says."""
    pytester.makeconftest(CONFTEST)
    result = inner_test("""
        from pytest_remaster import Comparison

        def test_basket(golden_master, tmp_path):
            (tmp_path / "fruit.txt").write_text("apple\\n")
            golden_master.check(
                "APPLE", tmp_path / "fruit.txt", comparison=Comparison()
            )
        """).run("--no-remaster", failed=1)
    result.stdout.fnmatch_lines(["Mismatch at *fruit.txt:"])


def test_fixture_comparison_reaches_golden_case_test(
    pytester: pytest.Pytester, inner_test: InnerTest
) -> None:
    pytester.makeconftest(CONFTEST)
    (pytester.mkdir("cases") / "apple").mkdir()
    (pytester.path / "cases" / "apple" / "expected.txt").write_text("apple\n")
    inner_test("""
        from pathlib import Path

        from pytest_remaster import golden_case_test

        test_fruits = golden_case_test(
            Path(__file__).parent / "cases",
            lambda: {"apple": "APPLE"},
            extractors={".txt": lambda fruit: fruit},
        )
        """).run("--no-remaster", passed=1)
