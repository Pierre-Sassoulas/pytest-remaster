"""Built-in serializers and normalizers for golden master files."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any


def _normalize_whitespace(text: str) -> str:
    # splitlines already ends a line at \r\n and \r.
    return "\n".join([line.rstrip() for line in text.splitlines()]).rstrip()


whitespace_normalizer = _normalize_whitespace
"""Built-in normalizer that strips trailing whitespace per line and
normalizes line endings to ``\\n``. Opt-in via
``Comparison(normalizers=[whitespace_normalizer])``."""


def _json_normalizer(text: str) -> str:
    return json.dumps(json.loads(text), indent=2, sort_keys=True, ensure_ascii=False)


json_normalizer = _json_normalizer
"""Built-in normalizer for JSON files. Re-parses and re-serializes with
consistent formatting. Opt-in via
``Comparison(normalizers=[json_normalizer])``."""


def json_serializer(
    *, indent: int = 2, sort_keys: bool = True, ensure_ascii: bool = False
) -> Callable[[Any], str]:
    """Return a serializer writing a value as human-reviewable JSON.

    The counterpart of ``deserializer=json.loads`` for numeric goldens::

        golden_master.check(
            metrics,
            golden_dir / "nominal.metrics.json",
            serializer=json_serializer(),
            comparison=Comparison(
                deserializer=json.loads,
                matcher=tolerance_matcher(TOLERANCES),
                roundtrip=True,
            ),
        )

    Args:
        indent: Indentation level. Default: 2.
        sort_keys: Sort object keys for a stable diff. Default: True.
        ensure_ascii: Escape non-ASCII characters. Default: False.

    """

    def _serialize(value: Any) -> str:
        return json.dumps(
            value, indent=indent, sort_keys=sort_keys, ensure_ascii=ensure_ascii
        )

    return _serialize


def mock_calls_serializer(name: str) -> Callable[[Any], str]:
    """Return a serializer that formats a mock's ``call_args_list``.

    Usage::

        golden_master.check(
            mock_obj.call_args_list,
            expected_path,
            serializer=mock_calls_serializer("subprocess"),
        )

    Produces one line per call, e.g.::

        subprocess(['sudo', 'reboot'], check=True)
        subprocess(['echo', 'done'])

    """

    def _serialize(call_args_list: Any) -> str:
        lines = []
        for call in call_args_list:
            parts = [repr(a) for a in call.args]
            parts.extend(f"{k}={v!r}" for k, v in call.kwargs.items())
            lines.append(f"{name}({', '.join(parts)})")
        return "\n".join(lines)

    return _serialize
