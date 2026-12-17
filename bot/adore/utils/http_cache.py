"""Shared aiohttp session and bounded TTL caches for CDN assets (avatars, emojis, users).

Reusing a persistent ClientSession keeps TCP/TLS connections to cdn.discordapp.com warm,
and caching small avatar/emoji payloads avoids repeated downloads across /family tree,
/partner, and Create Quote calls.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from collections.abc import Mapping
from typing import Any, Generic, TypeVar

import aiohttp

log = logging.getLogger(__name__)

T = TypeVar("T")


class TTLCache(Generic[T]):
    """Simple bounded LRU + TTL cache."""

    def __init__(self, *, maxsize: int = 512, ttl: float = 300.0) -> None:
        self._maxsize = maxsize
        self._ttl = ttl
        self._store: OrderedDict[Any, tuple[float, T]] = OrderedDict()

    def get(self, key: Any) -> T | None:
        entry = self._store.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if expires_at <= time.monotonic():
            self._store.pop(key, None)
            return None
        self._store.move_to_end(key)
        return value

    def set(self, key: Any, value: T, *, ttl: float | None = None) -> None:
        expires_at = time.monotonic() + (self._ttl if ttl is None else ttl)
        self._store[key] = (expires_at, value)
        self._store.move_to_end(key)
        while len(self._store) > self._maxsize:
            self._store.popitem(last=False)

    def clear(self) -> None:
        self._store.clear()


# Cached raw image bytes keyed by URL (avatars, custom emojis, ring icons)
ASSET_CACHE: TTLCache[bytes] = TTLCache(maxsize=512, ttl=300.0)

# Cached fetched user info (display/readable name, avatar url) keyed by user_id
USER_META_CACHE: TTLCache[tuple[str, str]] = TTLCache(maxsize=512, ttl=300.0)

_fallback_session: aiohttp.ClientSession | None = None
_fallback_loop: asyncio.AbstractEventLoop | None = None


def create_http_session() -> aiohttp.ClientSession:
    """Create a pooled ClientSession suitable for CDN fetches."""
    connector = aiohttp.TCPConnector(limit=64, limit_per_host=32, ttl_dns_cache=300)
    timeout = aiohttp.ClientTimeout(total=5.0, connect=2.5)
    return aiohttp.ClientSession(connector=connector, timeout=timeout)


def get_http_session(bot: Any = None) -> aiohttp.ClientSession:
    """Return the bot's shared ClientSession, or a lazily created loop-local fallback."""
    session = getattr(bot, "http_session", None)
    if session is not None and not getattr(session, "closed", False):
        return session

    global _fallback_session, _fallback_loop
    loop = asyncio.get_running_loop()
    if _fallback_session is None or _fallback_session.closed or _fallback_loop is not loop:
        _fallback_session = create_http_session()
        _fallback_loop = loop
    return _fallback_session


async def fetch_bytes(
    url: str | None,
    *,
    bot: Any = None,
    timeout: float = 4.0,
    cache: bool = True,
) -> bytes | None:
    """Download raw bytes from ``url`` using the shared session and optional TTL cache."""
    if not url:
        return None
    if cache:
        cached = ASSET_CACHE.get(url)
        if cached is not None:
            return cached

    session = get_http_session(bot)
    req_timeout = aiohttp.ClientTimeout(total=timeout)
    try:
        async with session.get(url, timeout=req_timeout) as resp:
            if resp.status == 200:
                data = await resp.read()
                if data and cache:
                    ASSET_CACHE.set(url, data)
                return data
    except Exception:
        return None
    return None


async def fetch_many_bytes(
    urls: Mapping[Any, str],
    *,
    bot: Any = None,
    timeout: float = 3.5,
    concurrency: int = 24,
    cache: bool = True,
) -> dict[Any, bytes]:
    """Concurrently fetch multiple URLs, serving cached items immediately."""
    results: dict[Any, bytes] = {}
    pending: list[tuple[Any, str]] = []

    for key, url in urls.items():
        if not url:
            continue
        if cache:
            cached = ASSET_CACHE.get(url)
            if cached is not None:
                results[key] = cached
                continue
        pending.append((key, url))

    if not pending:
        return results

    session = get_http_session(bot)
    sem = asyncio.Semaphore(concurrency)
    req_timeout = aiohttp.ClientTimeout(total=timeout)

    async def _one(key: Any, url: str) -> tuple[Any, bytes | None]:
        async with sem:
            try:
                async with session.get(url, timeout=req_timeout) as resp:
                    if resp.status == 200:
                        data = await resp.read()
                        if data and cache:
                            ASSET_CACHE.set(url, data)
                        return key, data
            except Exception:
                log.exception("_one failed")
        return key, None

    pairs = await asyncio.gather(*(_one(k, u) for k, u in pending))
    for key, data in pairs:
        if data:
            results[key] = data
    return results
