"""Tests for the built-in serializer factories."""

from __future__ import annotations

from tests.helpers import InnerTest


def test_json_serializer(inner_test: InnerTest) -> None:
    """json_serializer() writes sorted, indented JSON that json.loads round-trips."""
    inner_test("""
        import json
        from pytest_remaster import Comparison, json_serializer

        def test_serializer(golden_master, tmp_path):
            expected = tmp_path / "expected.json"
            expected.write_text('{\\n  "a": 1,\\n  "b": [2.5]\\n}\\n')
            golden_master.check(
                {"b": [2.5], "a": 1},
                expected,
                serializer=json_serializer(),
                comparison=Comparison(
                    deserializer=json.loads,
                    matcher=lambda actual, golden: actual == golden,
                ),
            )
        """).run("--no-remaster", passed=1)
