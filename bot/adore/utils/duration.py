"""Duration strings, for commands that take a duration argument.

Strict parsing for duration tokens like ``1h``, ``30m``, ``12h30m``, ``3d``.
"""

from __future__ import annotations

import re
from datetime import timedelta

SECONDS = {
    "s": 1,
    "m": 60,
    "h": 3600,
    "d": 86400,
    "w": 604800,
}

_PART = r"(\d{1,7})\s*([smhdw])"
_PARTS = re.compile(_PART, re.IGNORECASE)
_WHOLE = re.compile(rf"^(?:{_PART}\s*)+$", re.IGNORECASE)

MAX_SECONDS = int(timedelta(days=3650).total_seconds())


def parse_duration(value: str | None) -> timedelta | None:
    """``"1h"`` -> one hour. None when the whole string is not a duration.

    Accepts several parts, so ``12h30m`` works. Rejects zero and anything past
    MAX_SECONDS.
    """
    if not value:
        return None

    token = value.strip()
    if not _WHOLE.match(token):
        return None

    total = 0
    for amount, unit in _PARTS.findall(token):
        total += int(amount) * SECONDS[unit.lower()]
        if total > MAX_SECONDS:
            return None

    return timedelta(seconds=total) if total > 0 else None


def format_duration(delta: timedelta) -> str:
    """A timedelta as ``1w2d3h``."""
    total = int(delta.total_seconds())
    if total <= 0:
        return "0s"

    out = []
    for unit in ("w", "d", "h", "m", "s"):
        size = SECONDS[unit]
        count, total = divmod(total, size)
        if count:
            out.append(f"{count}{unit}")

    return "".join(out) or "0s"
