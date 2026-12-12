"""Duration parsing."""

import math
import re

_PATTERN = re.compile(r"^\s*(\d+(?:\.\d+)?|\.\d+)\s*(ms|s)?\s*$")


def parse_duration(value: str | int | float) -> float:
    """Return seconds for `3s`, `1.5s`, `500ms`, or a bare number (seconds)."""
    if isinstance(value, bool):
        raise ValueError(f"invalid duration: {value!r}")
    if isinstance(value, (int, float)):
        seconds = float(value)
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError(f"invalid duration: {value!r}")
        return seconds
    match = _PATTERN.match(str(value))
    if not match:
        raise ValueError(f"invalid duration: {value!r}")
    number = float(match.group(1))
    return number / 1000 if match.group(2) == "ms" else number
