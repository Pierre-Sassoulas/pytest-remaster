"""Tests for the pandas serialization helpers (pytest-remaster[pandas])."""

from __future__ import annotations

import math

import pytest

import pytest_remaster
from tests.helpers import InnerTest

pd = pytest.importorskip("pandas")

# pylint: disable-next=wrong-import-position
from pytest_remaster import dataframe_deserializer, dataframe_serializer  # noqa: E402


def test_serializer_writes_csv_at_fixed_precision() -> None:
    df = pd.DataFrame({"w_bess_kw": [1234.5678, 2.0]})
    text = dataframe_serializer()(df)
    assert "1234.57" in text  # %.6g
    assert "1234.5678" not in text


def test_serializer_writes_what_to_csv_writes() -> None:
    # Existing goldens must stay byte-identical: every float corner case,
    # columns that are not numpy floats, and a repeated column name.
    df = pd.DataFrame(
        [
            [math.nan, 1.5, 3, "a,b", 0.25],
            [math.inf, -0.0, 4, 'say "hi"', None],
            [-math.inf, 1e-300, 5, None, 1234567.0],
        ],
        columns=["apple", "banana", "cherries", "note", "apple"],
    )
    df["kiwi"] = pd.array([0.5, None, 2.0], dtype="Float64")
    df.index = [0.1, 0.25, 1e9]
    for float_format in ("%.6g", "%.3f"):
        assert dataframe_serializer(float_format)(df) == df.to_csv(
            float_format=float_format
        )


def test_round_trip_yields_column_mapping() -> None:
    df = pd.DataFrame({"w_bess_kw": [1.25, 2.0], "hz": [50.0, 50.001]})
    columns = dataframe_deserializer()(dataframe_serializer()(df))
    assert columns == {"w_bess_kw": [1.25, 2.0], "hz": [50.0, 50.001]}


def test_round_trip_preserves_nan_gaps() -> None:
    df = pd.DataFrame({"w_bess_kw": [1.0, math.nan, 2.0]})
    columns = dataframe_deserializer()(dataframe_serializer()(df))
    series = columns["w_bess_kw"]
    assert [series[0], series[2]] == [1.0, 2.0]
    assert math.isnan(series[1])


def test_unknown_attribute_still_raises() -> None:
    with pytest.raises(AttributeError, match="no attribute 'nonsense'"):
        _ = pytest_remaster.nonsense


def test_nan_gap_golden_end_to_end(inner_test: InnerTest) -> None:
    """A time-series gap survives the full golden cycle.

    Bless stores the gap as an empty CSV cell; a within-tolerance drift
    elsewhere breaks the string fast path so the matcher actually runs,
    and the gap row compares equal. A number appearing in the gap fails
    regardless of tolerance — no silent hole-masking.
    """
    inner_test("""
        import math
        import pandas as pd
        from pytest_remaster import (
            Comparison,
            GoldenMaster,
            dataframe_deserializer,
            dataframe_serializer,
            tolerance_matcher,
        )

        KWARGS = dict(
            serializer=dataframe_serializer(),
            comparison=Comparison(
                deserializer=dataframe_deserializer(),
                matcher=tolerance_matcher({"*_kw": 0.5}),
                roundtrip=True,
            ),
        )

        def test_gap(tmp_path):
            golden = tmp_path / "nominal.csv"
            GoldenMaster(remaster=True).check(
                pd.DataFrame({"w_bess_kw": [1.0, math.nan, 2.0]}), golden, **KWARGS
            )
            # The gap is stored as an empty cell, read back as NaN
            assert "\\n1,\\n" in golden.read_text()

            checker = GoldenMaster(remaster=False)
            # Drift within tolerance elsewhere: fast path broken, matcher
            # runs, the gap row compares equal — scenario stays green
            checker.check(
                pd.DataFrame({"w_bess_kw": [1.1, math.nan, 2.0]}), golden, **KWARGS
            )

            # A number in the gap fails regardless of tolerance
            try:
                checker.check(
                    pd.DataFrame({"w_bess_kw": [1.0, 7.0, 2.0]}), golden, **KWARGS
                )
                raise RuntimeError("should have failed")
            except BaseException as exc:
                assert "w_bess_kw[1]" in str(exc)
                assert "golden=nan actual=7" in str(exc)
        """).run("--no-remaster", passed=1)


def test_integration_with_check(inner_test: InnerTest) -> None:
    """DataFrame golden: bless, drift within tolerance, drift beyond."""
    inner_test("""
        import math
        import pandas as pd
        from pytest_remaster import (
            Comparison,
            GoldenMaster,
            dataframe_deserializer,
            dataframe_serializer,
            tolerance_matcher,
        )

        KWARGS = dict(
            serializer=dataframe_serializer(),
            comparison=Comparison(
                deserializer=dataframe_deserializer(),
                matcher=tolerance_matcher({"hz": 1e-3, "*_kw": 0.5}),
                roundtrip=True,
            ),
        )

        def test_dataframe_golden(tmp_path):
            golden = tmp_path / "nominal.csv"
            df = pd.DataFrame({"w_bess_kw": [1.0, math.nan], "hz": [50.0, 50.0]})

            GoldenMaster(remaster=True).check(df, golden, **KWARGS)
            assert golden.exists()

            checker = GoldenMaster(remaster=False)
            drifted = pd.DataFrame(
                {"w_bess_kw": [1.4, math.nan], "hz": [50.0005, 50.0]}
            )
            checker.check(drifted, golden, **KWARGS)

            broken = pd.DataFrame({"w_bess_kw": [9.0, math.nan], "hz": [50.0, 50.0]})
            try:
                checker.check(broken, golden, **KWARGS)
                raise RuntimeError("should have failed")
            except BaseException as exc:
                assert "w_bess_kw[0]" in str(exc)
                assert "tol=0.5" in str(exc)
        """).run("--no-remaster", passed=1)


def test_named_index_compared_with_index_col_none() -> None:
    """Naming the index makes the time axis comparable.

    With index_col=None it round-trips as a regular column under its own
    tolerance key — the documented escape from the index footgun.
    """
    df = pd.DataFrame({"w_bess_kw": [1.0, 2.0]}, index=[0.0, 0.5])
    df.index.name = "t_s"
    columns = dataframe_deserializer(index_col=None)(dataframe_serializer()(df))
    assert columns == {"t_s": [0.0, 0.5], "w_bess_kw": [1.0, 2.0]}


def test_scenario_outputs_full_cycle(pytester: pytest.Pytester) -> None:
    """golden_case_test + scenario_outputs: bless, tolerate, fail."""
    pytester.makepyfile(
        """
        import math
        from pathlib import Path

        import pandas as pd

        from pytest_remaster import (
            golden_case_test, scenario_outputs, tolerance_matcher,
        )

        SCENARIOS = Path(__file__).parent / "scenarios"


        def run():
            return {
                "nominal": (
                    pd.DataFrame({"w_bess_kw": [1.0, math.nan]}),
                    {"max_w_bess_kw": 1.0},
                ),
            }


        test_scenarios = golden_case_test(
            SCENARIOS,
            run,
            extractors=scenario_outputs(
                tolerance_matcher({"*w_bess_kw": 0.5})
            ),
        )
        """
    )
    scenarios = pytester.path / "scenarios"
    (scenarios / "nominal").mkdir(parents=True)

    # first run blesses <case>-named goldens and fails for review
    result = pytester.runpytest("--remaster")
    result.assert_outcomes(passed=1, errors=1)
    assert (scenarios / "nominal" / "nominal.csv").exists()
    assert (scenarios / "nominal" / "nominal.metrics.json").exists()

    # second run is green, goldens untouched
    result = pytester.runpytest("--no-remaster")
    result.assert_outcomes(passed=1)


def test_scenario_outputs_drift_fails_with_row_report(
    pytester: pytest.Pytester,
) -> None:
    """Beyond tolerance, the failure names the column and row."""
    pytester.makepyfile(
        """
        from pathlib import Path

        import pandas as pd

        from pytest_remaster import (
            golden_case_test, scenario_outputs, tolerance_matcher,
        )

        SCENARIOS = Path(__file__).parent / "scenarios"


        def run():
            return {"nominal": (pd.DataFrame({"w_bess_kw": [9.0]}), {"m": 0.0})}


        test_scenarios = golden_case_test(
            SCENARIOS,
            run,
            extractors=scenario_outputs(
                tolerance_matcher({"*w_bess_kw": 0.5})
            ),
        )
        """
    )
    scenarios = pytester.path / "scenarios"
    case = scenarios / "nominal"
    case.mkdir(parents=True)
    (case / "nominal.csv").write_text(",w_bess_kw\n0,1\n")
    (case / "nominal.metrics.json").write_text('{\n  "m": 0.0\n}\n')

    result = pytester.runpytest("--no-remaster")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*w_bess_kw[[]0[]]:*tol=0.5*"])
