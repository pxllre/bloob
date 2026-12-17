from __future__ import annotations

import math


def xp_for_level(level: int) -> int:
    """Total XP needed to reach a given level (Level 0 is 0 XP, curve is 10 * level^2)."""
    if level <= 0:
        return 0
    return 10 * level * level


def level_from_xp(xp: int) -> int:
    """Highest level fully paid for by a given amount of XP."""
    if xp <= 0:
        return 0
    return math.isqrt(xp // 10)


def progress(xp: int) -> tuple[int, int, int]:
    """(level, xp_into_level, xp_needed_for_level) for a total XP figure."""
    level = level_from_xp(xp)
    floor_xp = xp_for_level(level)
    ceil_xp = xp_for_level(level + 1)
    return level, xp - floor_xp, ceil_xp - floor_xp
