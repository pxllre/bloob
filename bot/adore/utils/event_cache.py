"""Lightweight TTL cache for per-guild event config read on every message."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

T = TypeVar("T")

_MAX_ENTRIES = 512
_MISS = object()


class EventCache:
    """Short-lived in-memory cache with explicit guild invalidation."""

    def __init__(self, ttl: float = 45.0) -> None:
        self.ttl = ttl
        self._store: dict[str, tuple[float, Any]] = {}

    def _read(self, key: str) -> Any:
        entry = self._store.get(key)
        if not entry:
            return _MISS
        ts, value = entry
        if time.monotonic() - ts > self.ttl:
            self._store.pop(key, None)
            return _MISS
        return value

    def _write(self, key: str, value: Any) -> None:
        if len(self._store) >= _MAX_ENTRIES:
            oldest = min(self._store, key=lambda k: self._store[k][0])
            self._store.pop(oldest, None)
        self._store[key] = (time.monotonic(), value)

    async def get(
        self,
        key: str,
        loader: Callable[[], Awaitable[T]],
    ) -> T:
        cached = self._read(key)
        if cached is not _MISS:
            return cached
        value = await loader()
        self._write(key, value)
        return value

    def invalidate_guild(self, guild_id: str) -> None:
        prefix = f"{guild_id}:"
        for key in list(self._store):
            if key.startswith(prefix):
                self._store.pop(key, None)

    async def autoresponders(self, guild_id: str, loader: Callable[[], Awaitable[T]]) -> T:
        return await self.get(f"{guild_id}:autoresponders", loader)

    async def autoreacts(self, guild_id: str, loader: Callable[[], Awaitable[T]]) -> T:
        return await self.get(f"{guild_id}:autoreacts", loader)

    async def imgonly_channels(self, guild_id: str, loader: Callable[[], Awaitable[T]]) -> T:
        return await self.get(f"{guild_id}:imgonly", loader)

    async def honeypot_channels(self, guild_id: str, loader: Callable[[], Awaitable[T]]) -> T:
        return await self.get(f"{guild_id}:honeypot", loader)

    async def channel_reactions(
        self,
        guild_id: str,
        channel_id: int,
        loader: Callable[[], Awaitable[T]],
    ) -> T:
        return await self.get(f"{guild_id}:channelreact:{channel_id}", loader)

    async def leveling(self, guild_id: str, loader: Callable[[], Awaitable[T]]) -> T:
        return await self.get(f"{guild_id}:leveling", loader)

    async def sticky(
        self,
        guild_id: str,
        channel_id: int,
        loader: Callable[[], Awaitable[T]],
    ) -> T:
        return await self.get(f"{guild_id}:sticky:{channel_id}", loader)
