"""Lyrics lookup via the public LRCLIB API."""

from __future__ import annotations

import aiohttp

USER_AGENT = "bloob-bot/1.0 (https://bloob.lol)"
LRCLIB_BASE = "https://lrclib.net/api"


def _score_match(item: dict, artist: str | None, track: str | None) -> int:
    score = 0
    if artist:
        artist_name = item.get("artistName", "").lower()
        needle = artist.lower()
        if artist_name == needle:
            score += 10
        elif needle in artist_name:
            score += 5
    if track:
        track_name = item.get("trackName", "").lower()
        needle = track.lower()
        if track_name == needle:
            score += 10
        elif needle in track_name:
            score += 5
    return score


def _pick_best_match(results: list[dict], *, artist: str | None, track: str | None) -> dict | None:
    if not results:
        return None
    if not artist and not track:
        return results[0]
    return max(results, key=lambda item: _score_match(item, artist, track))


async def lookup_lyrics(
    *,
    query: str | None = None,
    artist: str | None = None,
    track: str | None = None,
) -> dict[str, str] | None:
    """Return lyrics metadata or None when no match is found."""
    search_q = query or " ".join(part for part in (artist, track) if part)
    if not search_q.strip():
        return None

    headers = {"User-Agent": USER_AGENT}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f"{LRCLIB_BASE}/search",
                params={"q": search_q[:240]},
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=12),
            ) as resp:
                if resp.status != 200:
                    return None
                results = await resp.json(content_type=None)
    except Exception:
        return None

    if not isinstance(results, list) or not results:
        return None

    best = _pick_best_match(results, artist=artist, track=track)
    if not best:
        return None

    lyrics = (best.get("plainLyrics") or "").strip()
    if len(lyrics) < 20:
        return None

    track_id = best.get("id")
    url = f"https://lrclib.net/{track_id}" if track_id else ""

    return {
        "lyrics": lyrics,
        "artist": best.get("artistName") or artist or "Unknown Artist",
        "title": best.get("trackName") or best.get("name") or track or "Unknown Title",
        "url": url,
        "album": best.get("albumName") or "",
        "duration": float(best.get("duration") or 0),
    }
