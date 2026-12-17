from datetime import timedelta

try:
    from pytimeparse import parse as timeparse
except ImportError:
    timeparse = None
import math
import re
from typing import Any

# Upper bound for any parsed duration (~1000 years). Kept far below timedelta.max
# so that both timedelta() and downstream `datetime + delta` arithmetic stay in
# range. Anything above this is treated as invalid input rather than raising.
MAX_DURATION_SECONDS = 31_536_000_000


def _normalize_seconds(value: Any) -> int | float | None:
    """
    Validate a raw parsed seconds value.

    Returns None for anything that isn't a usable, positive, in-range number so
    callers never build a timedelta from it. Comparisons stay in Python numbers,
    so arbitrarily large ints are safe to check here.
    """
    if value is None or isinstance(value, bool):
        return None

    if not isinstance(value, (int, float)):
        try:
            value = float(value)
        except (TypeError, ValueError, OverflowError):
            return None

    if isinstance(value, float) and not math.isfinite(value):
        return None

    if value <= 0 or value > MAX_DURATION_SECONDS:
        return None

    return value


def parse_duration(duration_str: str) -> timedelta | None:
    """
    Parse a duration string into a timedelta using pytimeparse.

    Returns None when the input is unparseable, non-positive, or too large to
    represent (e.g. `99999999999999999999s`), so callers can show their normal
    "invalid duration" message instead of hitting an OverflowError.
    """
    if not duration_str:
        return None

    if timeparse is not None:
        try:
            seconds = timeparse(duration_str)
        except (ValueError, TypeError, OverflowError):
            return None
    else:
        seconds = parse_time_interval(duration_str)

    seconds = _normalize_seconds(seconds)
    if seconds is None:
        return None

    try:
        return timedelta(seconds=seconds)
    except (OverflowError, ValueError, OSError):
        return None


def parse_duration_and_reason(args: str | None) -> tuple[timedelta | None, str | None]:
    """
    Parse an argument string that may optionally start with a duration.
    Returns (timedelta or None, reason or None).
    """
    if not args:
        return None, None

    parts = args.strip().split(maxsplit=1)
    delta = parse_duration(parts[0])

    if delta is not None:
        reason = parts[1] if len(parts) > 1 else None
        return delta, reason
    else:
        return None, args.strip()


_SILENT_FLAG_RE = re.compile(r"(?:^|\s)--(?:silent|s)(?:\s|$)")


def parse_silent_flag(reason: str | None) -> tuple[bool, str | None]:
    """Parse --silent / --s from a moderation reason string."""
    if not reason:
        return False, None
    if not _SILENT_FLAG_RE.search(reason):
        return False, reason
    cleaned = _SILENT_FLAG_RE.sub(" ", reason).strip() or None
    return True, cleaned


def parse_message_flags(message: str) -> dict[str, Any]:
    """
    Parse flags from message string.

    Supported flags:
    - --mention: Enable mentions
    - --self_destruct [seconds]: Auto-delete message after specified seconds (5-60, default 5)

    Args:
        message: The message string containing flags

    Returns:
        Dict containing parsed flags and cleaned message
    """
    flags = {"mention": False, "self_destruct": None, "message": message}
    text = message

    if "--mention" in text:
        flags["mention"] = True
        text = text.replace("--mention", "").strip()

    destruct_match = re.search(r"--self_destruct(?:\s+(\d+))?", text)
    if destruct_match:
        if destruct_match.group(1):
            seconds = int(destruct_match.group(1))
            flags["self_destruct"] = max(5, min(seconds, 60))
        else:
            flags["self_destruct"] = 5
        text = re.sub(r"--self_destruct(?:\s+\d+)?", "", text).strip()

    flags["message"] = text
    return flags


def parse_time_interval(interval: str) -> int | None:
    """
    Parse interval string like '1h', '30m', '1d', '12h30m' to seconds.

    Args:
        interval: Time interval string

    Returns:
        Total seconds, or None if invalid or out of range
    """
    if not interval:
        return None

    total_seconds = 0
    pattern = r"(\d+)([dhms])"
    matches = re.findall(pattern, interval.lower())

    if not matches:
        return None

    multipliers = {"d": 86400, "h": 3600, "m": 60, "s": 1}

    for value, unit in matches:
        total_seconds += int(value) * multipliers.get(unit, 0)
        if total_seconds > MAX_DURATION_SECONDS:
            return None

    return total_seconds if total_seconds > 0 else None


def format_duration(delta: timedelta) -> str:
    """Format a timedelta into a human-readable string."""
    total_seconds = int(delta.total_seconds())

    if total_seconds <= 0:
        return "0s"

    parts = []

    weeks, remainder = divmod(total_seconds, 604800)
    days, remainder = divmod(remainder, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, seconds = divmod(remainder, 60)

    if weeks:
        parts.append(f"{weeks}w")
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if seconds:
        parts.append(f"{seconds}s")

    return " ".join(parts)


async def setup(bot):
    pass
