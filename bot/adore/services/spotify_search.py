"""Spotify query parsing and tiered track search."""

from __future__ import annotations

import re

SPOTIFY_LINK_RE = re.compile(
    r"(?:https?://)?(?:open\.)?spotify\.com/(?:intl-[^/]+/)?(?P<kind>track|album|playlist|artist)/(?P<id>[a-zA-Z0-9]+)"
)
SPOTIFY_URI_RE = re.compile(r"spotify:(?P<kind>track|album|playlist|artist):(?P<id>[a-zA-Z0-9]+)")


def parse_spotify_reference(text: str) -> tuple[str, str] | None:
    """Return (kind, id) for Spotify track/album/playlist/artist links or URIs."""
    text = text.strip()
    match = SPOTIFY_LINK_RE.search(text) or SPOTIFY_URI_RE.search(text)
    if not match:
        return None
    return match.group("kind"), match.group("id")
