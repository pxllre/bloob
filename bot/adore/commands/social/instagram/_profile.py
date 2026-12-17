"""Instagram profile lookup helper."""

from __future__ import annotations

import logging

log = logging.getLogger("bloob.instagram")


def _format_stat(profile: dict, key: str) -> str:
    value = profile.get(key, 0)
    if key == "posts" and profile.get("private") and value == 0:
        return "Private"
    return f"{value:,}"
