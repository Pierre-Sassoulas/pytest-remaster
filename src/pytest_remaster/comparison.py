"""How an actual value is compared with its expected file."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Comparison:
    """How an actual value is compared with the text of its expected file.

    With no argument, the two texts must be equal. *normalizers* clean
    both texts first; a *matcher* replaces the equality with a function
    of your own::

        golden_master.check(
            apple_weights,
            golden_dir / "apples.json",
            serializer=json_serializer(),
            comparison=Comparison(
                deserializer=json.loads,
                matcher=tolerance_matcher({"*_kg": 0.5}),
                roundtrip=True,
            ),
        )

    The fields are one decision, so a combination that makes no sense
    fails here, where it is written, with a :class:`ValueError`.

    Args:
        normalizers: Functions applied in order to both the actual and
            the expected text before comparing them, each to the result
            of the one before. The normalized text is also what a
            remaster writes. Mutually exclusive with *matcher*.
        deserializer: Parses the expected file text back into a value
            for *matcher*. Requires *matcher*.
        matcher: Replaces text equality. Called with the actual value
            (before serialization) and the expected value (the file
            text, deserialized when *deserializer* is given). Returns
            True on match. May raise :class:`AssertionError` instead of
            returning False; its message is then shown in place of the
            text diff. When the serialized actual equals the file text,
            the values match without calling the matcher.
        roundtrip: Pass ``deserializer(serializer(actual))`` to the
            matcher instead of the raw actual value, so both sides carry
            the storage precision and serialization rounding can never
            trip a tight tolerance. Requires *matcher* and *deserializer*.

    """

    normalizers: Sequence[Callable[[str], str]] = ()
    deserializer: Callable[[str], Any] | None = None
    matcher: Callable[[Any, Any], bool] | None = None
    roundtrip: bool = False

    def __post_init__(self) -> None:
        if callable(self.normalizers):
            msg = "normalizers is a list of functions: normalizers=[...]"
            raise TypeError(msg)
        object.__setattr__(self, "normalizers", tuple(self.normalizers))
        if self.matcher is not None and self.normalizers:
            msg = "matcher and normalizers are mutually exclusive"
            raise ValueError(msg)
        if self.deserializer is not None and self.matcher is None:
            msg = "deserializer requires matcher"
            raise ValueError(msg)
        if self.roundtrip and (self.matcher is None or self.deserializer is None):
            msg = "roundtrip requires matcher and deserializer"
            raise ValueError(msg)

    def normalize(self, text: str) -> str:
        """Return *text* after every normalizer, applied in order."""
        for normalizer in self.normalizers:
            text = normalizer(text)
        return text

    def matcher_for(self, actual_str: str) -> Callable[[Any, Any], bool] | None:
        """Return the matcher to call for an actual value stored as *actual_str*.

        With *roundtrip*, the matcher receives the stored actual, parsed
        only if the matcher runs.
        """
        matcher, deserializer = self.matcher, self.deserializer
        if not self.roundtrip or matcher is None or deserializer is None:
            return matcher

        def _match(_actual: Any, expected: Any) -> bool:
            return matcher(deserializer(actual_str), expected)

        return _match
