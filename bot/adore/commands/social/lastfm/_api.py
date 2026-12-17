"""Last.fm's API for /lastfm: one shared session, at most 4 requests a second (Last.fm asks for no
more than 5), a retry when Last.fm itself hiccups, and a short in-memory cache per request."""

from __future__ import annotations

import asyncio
import hashlib
import os
import time
from typing import Any

import aiohttp

API = "https://ws.audioscrobbler.com/2.0/"
# Last.fm's grey star for something without a picture
NO_IMAGE = "2a96cbd8b46e442fc41c2b86b821562f"

PERIODS = {
    "7day": "the last 7 days",
    "1month": "the last month",
    "3month": "the last 3 months",
    "6month": "the last 6 months",
    "12month": "the last year",
    "overall": "all time",
}


class LastfmError(Exception):
    """Last.fm said no; the message is written for the user."""


class NotFound(LastfmError):
    pass


def as_list(value: Any) -> list:
    """Last.fm sends a single item as an object instead of a list of one."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def image(images: Any) -> str:
    """The largest real picture in a Last.fm image list."""
    best = ""
    for img in as_list(images):
        url = (img or {}).get("#text") or ""
        if url and NO_IMAGE not in url:
            best = url
    return best


def text(value: Any) -> str:
    """Last.fm wraps some names as {"#text": ...} and sends others as strings."""
    if isinstance(value, dict):
        return value.get("#text") or value.get("name") or ""
    return value or ""


class Lastfm:
    def __init__(self) -> None:
        self.key = os.getenv("LASTFM_API_KEY", "").strip()
        self.secret = os.getenv("LASTFM_SECRET", "").strip()
        self._session: aiohttp.ClientSession | None = None
        self._lock = asyncio.Lock()
        self._last = 0.0
        self._cache: dict[str, tuple[float, dict]] = {}

    @property
    def enabled(self) -> bool:
        return bool(self.key and self.secret)

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    def _http(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=15), headers={"User-Agent": "bloob (Discord bot)"}
            )
        return self._session

    def _sign(self, params: dict[str, str]) -> str:
        base = "".join(k + params[k] for k in sorted(params))
        return hashlib.md5((base + self.secret).encode()).hexdigest()

    async def call(self, method: str, *, ttl: float = 0, signed: bool = False, **params: Any) -> dict:
        """One API call; ``ttl`` seconds keeps the answer for the same call."""
        query = {"method": method, "api_key": self.key}
        query.update({k: str(v) for k, v in params.items() if v is not None and v != ""})
        if signed:
            query["api_sig"] = self._sign(query)
        query["format"] = "json"
        cache_key = "&".join(f"{k}={v}" for k, v in sorted(query.items()))
        if ttl:
            hit = self._cache.get(cache_key)
            if hit and hit[0] > time.monotonic():
                return hit[1]

        for attempt in range(3):
            async with self._lock:
                wait = 0.25 - (time.monotonic() - self._last)
                if wait > 0:
                    await asyncio.sleep(wait)
                self._last = time.monotonic()
            try:
                async with self._http().get(API, params=query) as resp:
                    data = await resp.json(content_type=None)
            except (aiohttp.ClientError, TimeoutError, ValueError):
                await asyncio.sleep(1 + attempt)
                continue
            if not isinstance(data, dict):
                await asyncio.sleep(1 + attempt)
                continue
            if "error" in data:
                code = data.get("error")
                if code == 6:
                    raise NotFound(data.get("message") or "Not found on Last.fm")
                if code == 17:
                    raise LastfmError("That **Last.fm** profile keeps its listening history private")
                if code in (8, 11, 16, 29) and attempt < 2:
                    await asyncio.sleep(1 + attempt)
                    continue
                raise LastfmError(data.get("message") or "Last.fm couldn't do that right now")
            if ttl:
                if len(self._cache) > 4000:
                    now = time.monotonic()
                    self._cache = {k: v for k, v in self._cache.items() if v[0] > now}
                self._cache[cache_key] = (time.monotonic() + ttl, data)
            return data
        raise LastfmError("**Last.fm** didn't answer. Try again in a moment")

    # ---- login: Last.fm's approve screen, then the session ------------------

    async def token(self) -> str:
        return (await self.call("auth.getToken"))["token"]

    def approve_url(self, token: str) -> str:
        return f"https://www.last.fm/api/auth/?api_key={self.key}&token={token}"

    async def session_name(self, token: str) -> str | None:
        """The username once the token is approved; None while it isn't yet."""
        try:
            data = await self.call("auth.getSession", signed=True, token=token)
        except LastfmError:
            return None
        return ((data.get("session") or {}).get("name")) or None

    # ---- reads ----------------------------------------------------------------

    async def user(self, username: str) -> dict:
        return (await self.call("user.getInfo", user=username, ttl=300))["user"]

    async def recent(self, username: str, *, limit: int = 50, page: int = 1, since: int | None = None) -> dict:
        data = await self.call(
            "user.getRecentTracks", user=username, limit=limit, page=page, extended=1, **{"from": since}
        )
        return data.get("recenttracks") or {}

    async def top(self, kind: str, username: str, period: str = "overall", *, limit: int = 50, page: int = 1) -> dict:
        """``kind`` artists, albums or tracks."""
        method = {"artists": "user.getTopArtists", "albums": "user.getTopAlbums", "tracks": "user.getTopTracks"}[kind]
        data = await self.call(method, user=username, period=period, limit=limit, page=page, ttl=120)
        return data.get(f"top{kind}") or {}

    async def artist(self, name: str, username: str | None = None) -> dict:
        data = await self.call("artist.getInfo", artist=name, username=username, autocorrect=1, ttl=300)
        return data.get("artist") or {}

    async def album(self, artist: str, name: str, username: str | None = None) -> dict:
        data = await self.call("album.getInfo", artist=artist, album=name, username=username, autocorrect=1, ttl=300)
        return data.get("album") or {}

    async def track(self, artist: str, name: str, username: str | None = None) -> dict:
        data = await self.call("track.getInfo", artist=artist, track=name, username=username, autocorrect=1, ttl=300)
        return data.get("track") or {}

    async def loved(self, username: str, *, limit: int = 50) -> dict:
        data = await self.call("user.getLovedTracks", user=username, limit=limit, ttl=120)
        return data.get("lovedtracks") or {}

    async def search(self, kind: str, query: str) -> dict | None:
        """The best match for an album or track typed without its artist."""
        data = await self.call(f"{kind}.search", **{kind: query}, limit=1, ttl=600)
        matches = as_list(((data.get("results") or {}).get(f"{kind}matches") or {}).get(kind))
        return matches[0] if matches else None
