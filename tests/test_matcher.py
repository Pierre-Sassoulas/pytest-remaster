"""Tests for the matcher and deserializer hooks of GoldenMaster."""

from __future__ import annotations

from tests.helpers import InnerTest


def test_matcher_within_tolerance_passes(inner_test: InnerTest) -> None:
    """check() with matcher passes within tolerance and never touches the file."""
    inner_test("""
        import math
        from pathlib import Path

        from pytest_remaster import Comparison

        def close(actual, expected):
            golden = [float(x) for x in expected.split()]
            return all(
                math.isclose(a, g, abs_tol=0.5) for a, g in zip(actual, golden)
            ) and len(actual) == len(golden)

        def test_tolerance(golden_master, tmp_path):
            expected = tmp_path / "expected.txt"
            expected.write_text("1.0 2.0\\n")
            golden_master.check(
                [1.1, 2.0],
                expected,
                serializer=lambda vals: " ".join(f"{v:.6g}" for v in vals),
                comparison=Comparison(matcher=close),
            )
            # Within tolerance: golden untouched, no churn even in remaster mode
            assert expected.read_text() == "1.0 2.0\\n"
        """).run("--remaster", passed=1)


def test_matcher_beyond_tolerance_fails(inner_test: InnerTest) -> None:
    """check() with matcher fails with string diff when matcher returns False."""
    result = inner_test("""
        import math
        from pathlib import Path

        from pytest_remaster import Comparison

        def close(actual, expected):
            golden = [float(x) for x in expected.split()]
            return all(
                math.isclose(a, g, abs_tol=0.5) for a, g in zip(actual, golden)
            )

        def test_tolerance(golden_master, tmp_path):
            expected = tmp_path / "expected.txt"
            expected.write_text("1.0 2.0\\n")
            golden_master.check(
                [3.0, 2.0],
                expected,
                serializer=lambda vals: " ".join(f"{v:.6g}" for v in vals),
                comparison=Comparison(matcher=close),
            )
        """).run("--no-remaster", failed=1)
    result.stdout.fnmatch_lines(["*Mismatch at*", "*--remaster*"])


def test_matcher_assertion_error_detail(inner_test: InnerTest) -> None:
    """A matcher raising AssertionError gets its message into the failure.

    The message appears verbatim between the ``Mismatch at`` header and the
    ``--remaster`` hint, *replacing* the unified diff.
    """
    result = inner_test("""
        from pathlib import Path

        from pytest_remaster import Comparison

        def explain(actual, expected):
            raise AssertionError("row 3: golden=1.0 actual=3.0 tol=0.5")

        def test_detail(golden_master, tmp_path):
            expected = tmp_path / "expected.txt"
            expected.write_text("1.0\\n")
            golden_master.check([3.0], expected, comparison=Comparison(matcher=explain))
        """).run("--no-remaster", failed=1)
    result.stdout.fnmatch_lines([
        "*Mismatch at *expected.txt:*",
        "*row 3: golden=1.0 actual=3.0 tol=0.5*",
        "To update *expected.txt, run:",
        "pytest --remaster *",
    ])
    # The AssertionError message replaces the unified diff
    result.stdout.no_fnmatch_line("*+++ actual*")


def test_matcher_mismatch_remaster_rewrites(inner_test: InnerTest) -> None:
    """check() with matcher rewrites the golden in remaster mode (bless flow)."""
    result = inner_test("""
        from pathlib import Path

        from pytest_remaster import Comparison

        def test_bless(golden_master, tmp_path):
            expected = tmp_path / "expected.txt"
            expected.write_text("1.0\\n")
            golden_master.check(
                [3.0],
                expected,
                serializer=lambda vals: " ".join(f"{v:.6g}" for v in vals),
                comparison=Comparison(matcher=lambda actual, exp: False),
            )
            # Rewritten with the serializer output
            assert expected.read_text() == "3\\n"
        """).run("--remaster", passed=1, errors=1)
    result.stdout.fnmatch_lines(["*updated*please review*", "*updated: *expected.txt*"])


def test_matcher_with_deserializer(inner_test: InnerTest) -> None:
    """Deserializer parses the expected file before the matcher sees it."""
    inner_test("""
        import json
        import math
        from pathlib import Path

        from pytest_remaster import Comparison

        def close(actual, expected):
            # actual arrives unserialized, expected deserialized from file text
            assert isinstance(actual, dict)
            assert isinstance(expected, dict)
            return all(
                math.isclose(actual[k], expected[k], abs_tol=0.5) for k in expected
            ) and actual.keys() == expected.keys()

        def test_deserializer(golden_master, tmp_path):
            expected = tmp_path / "expected.json"
            expected.write_text('{"w_bess_kw": 1.0}\\n')
            golden_master.check(
                {"w_bess_kw": 1.2},
                expected,
                serializer=json.dumps,
                comparison=Comparison(
                    deserializer=json.loads,
                    matcher=close,
                ),
            )
        """).run("--no-remaster", passed=1)


def test_matcher_missing_file_no_remaster(inner_test: InnerTest) -> None:
    """check() with matcher and missing golden fails without calling the matcher."""
    result = inner_test("""
        from pathlib import Path

        from pytest_remaster import Comparison

        def boom(actual, expected):
            raise RuntimeError("matcher must not be called when golden is missing")

        def test_missing(golden_master, tmp_path):
            golden_master.check(
                [1.0], tmp_path / "expected.txt", comparison=Comparison(matcher=boom)
            )
        """).run("--no-remaster", failed=1)
    result.stdout.fnmatch_lines(["*does not exist. To create *", "pytest --remaster *"])
    result.stdout.no_fnmatch_line("*matcher must not be called*")


def test_matcher_normalizer_mutually_exclusive(inner_test: InnerTest) -> None:
    """check() rejects matcher combined with normalizer."""
    inner_test("""
        from pathlib import Path

        from pytest_remaster import Comparison

        def test_exclusive(golden_master, tmp_path):
            try:
                golden_master.check(
                    "x",
                    tmp_path / "expected.txt",
                    comparison=Comparison(
                        normalizers=[str.strip],
                        matcher=lambda a, e: True,
                    ),
                )
                assert False, "should have raised"
            except ValueError as exc:
                assert "mutually exclusive" in str(exc)
        """).run("--no-remaster", passed=1)


def test_deserializer_requires_matcher(inner_test: InnerTest) -> None:
    """check() rejects deserializer without matcher."""
    inner_test("""
        import json
        from pathlib import Path

        from pytest_remaster import Comparison

        def test_requires(golden_master, tmp_path):
            try:
                golden_master.check(
                    "x",
                    tmp_path / "expected.txt",
                    comparison=Comparison(deserializer=json.loads),
                )
                assert False, "should have raised"
            except ValueError as exc:
                assert "deserializer requires matcher" in str(exc)
        """).run("--no-remaster", passed=1)


def test_deserializer_receives_rstripped_text(inner_test: InnerTest) -> None:
    """The deserializer gets the golden file text already rstrip()-ed."""
    inner_test("""
        from pathlib import Path

        from pytest_remaster import Comparison

        def parse(text):
            assert text == "1.0", repr(text)
            return float(text)

        def test_rstrip(golden_master, tmp_path):
            expected = tmp_path / "expected.txt"
            expected.write_text("1.0  \\n\\n")
            golden_master.check(
                1.0,
                expected,
                comparison=Comparison(deserializer=parse, matcher=lambda a, e: a == e),
            )
        """).run("--no-remaster", passed=1)


def test_matcher_bless_round_trip(inner_test: InnerTest) -> None:
    """Blessing writes serializer(actual).rstrip() + newline.

    A strict re-check then passes through deserializer + matcher
    (the storage round-trip).
    """
    inner_test("""
        import math
        from pathlib import Path
        from pytest_remaster import Comparison, GoldenMaster

        def serialize(vals):
            return " ".join(f"{v:.6g}" for v in vals) + "\\n"

        def parse(text):
            return [float(x) for x in text.split()]

        def close(actual, expected):
            return len(actual) == len(expected) and all(
                math.isclose(a, e, rel_tol=1e-4) for a, e in zip(actual, expected)
            )

        def test_round_trip(tmp_path):
            expected = tmp_path / "expected.txt"
            actual = [1.25, 2.0]

            blesser = GoldenMaster(remaster=True)
            blesser.check(
                actual, expected, serializer=serialize,
                comparison=Comparison(deserializer=parse, matcher=close),
            )
            assert expected.read_text() == "1.25 2\\n"

            checker = GoldenMaster(remaster=False)
            checker.check(
                actual, expected, serializer=serialize,
                comparison=Comparison(deserializer=parse, matcher=close),
            )
        """).run("--no-remaster", passed=1)


def test_string_equality_fast_path_skips_matcher(inner_test: InnerTest) -> None:
    """Identical serialized content matches without consulting the matcher.

    This absorbs storage rounding for free: the golden holds %.6g of the
    blessed value, an unchanged actual serializes to the same text, and
    even an exact-equality matcher (which would fail on raw float vs
    parsed golden) never runs.
    """
    inner_test("""
        from pytest_remaster import Comparison

        def boom(actual, expected):
            raise RuntimeError("matcher must not run on identical content")

        def test_fast_path(golden_master, tmp_path):
            expected = tmp_path / "expected.txt"
            expected.write_text("1234.57\\n")  # %.6g of blessed 1234.5678
            golden_master.check(
                1234.5678,
                expected,
                serializer=lambda v: f"{v:.6g}",
                comparison=Comparison(matcher=boom),
            )
        """).run("--no-remaster", passed=1)


def test_roundtrip_matcher_sees_stored_precision(inner_test: InnerTest) -> None:
    """roundtrip=True passes deserializer(serializer(actual)) to the matcher.

    Both sides then carry the storage precision, so the tolerance table
    needs no extra slack for serialization rounding.
    """
    inner_test("""
        from pytest_remaster import Comparison

        def check_quantized(actual, expected):
            assert actual == 1.26, f"expected quantized 1.26, got {actual!r}"
            assert expected == 1.25
            return abs(actual - expected) < 0.02

        def test_roundtrip(golden_master, tmp_path):
            expected = tmp_path / "expected.txt"
            expected.write_text("1.25\\n")
            golden_master.check(
                1.2599999,  # full precision; %.3g storage is 1.26
                expected,
                serializer=lambda v: f"{v:.3g}",
                comparison=Comparison(
                    deserializer=float,
                    matcher=check_quantized,
                    roundtrip=True,
                ),
            )
        """).run("--no-remaster", passed=1)


def test_roundtrip_requires_matcher_and_deserializer(inner_test: InnerTest) -> None:
    """check() rejects roundtrip without matcher or without deserializer."""
    inner_test("""
        import pytest

        from pytest_remaster import Comparison

        def test_requires(golden_master, tmp_path):
            with pytest.raises(ValueError, match="roundtrip requires"):
                golden_master.check(
                    1.0,
                    tmp_path / "expected.txt",
                    comparison=Comparison(roundtrip=True),
                )
            with pytest.raises(ValueError, match="roundtrip requires"):
                golden_master.check(
                    1.0,
                    tmp_path / "expected.txt",
                    comparison=Comparison(
                        matcher=lambda a, e: True,
                        roundtrip=True,
                    ),
                )
        """).run("--no-remaster", passed=1)


def test_check_all_with_matcher(inner_test: InnerTest) -> None:
    """check_all() forwards matcher and deserializer to each check."""
    inner_test("""
        import math
        from pathlib import Path

        from pytest_remaster import Comparison

        def test_all(golden_master, tmp_path):
            (tmp_path / "expected_0.txt").write_text("1.0\\n")
            (tmp_path / "expected_1.txt").write_text("2.0\\n")
            golden_master.check_all(
                [1.2, 2.1],
                tmp_path,
                serializer=lambda v: f"{v:.6g}",
                comparison=Comparison(
                    deserializer=float,
                    matcher=lambda a, e: math.isclose(a, e, abs_tol=0.5),
                ),
                suffix=".txt",
            )
        """).run("--no-remaster", passed=1)
