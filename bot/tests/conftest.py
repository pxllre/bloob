"""Pytest configuration and shared fixtures for Bloob economy tests."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest_asyncio


# ============================================================================
# Mocks
# ============================================================================
class MockConnection:
    """Mock asyncpg connection."""

    def __init__(self):
        self._transactions: list[MockTransaction] = []
        self._data: dict[str, Any] = {}
        self.queries: list[tuple] = []

    async def execute(self, query: str, *args) -> str:
        self.queries.append((query, args))
        return ""

    async def fetch(self, query: str, *args) -> list[MockRecord]:
        self.queries.append((query, args))
        return []

    async def fetchrow(self, query: str, *args) -> MockRecord | None:
        self.queries.append((query, args))
        return None

    async def fetchval(self, query: str, *args):
        self.queries.append((query, args))
        return None

    def transaction(self):
        tx = MockTransaction()
        self._transactions.append(tx)
        return tx


class MockTransaction:
    """Mock asyncpg transaction context manager."""

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


class _AcquireContext:
    """Async context manager returned by MockPool.acquire()."""

    def __init__(self, conn: MockConnection):
        self._conn = conn

    async def __aenter__(self):
        return self._conn

    async def __aexit__(self, *args):
        pass


class MockPool:
    """Mock asyncpg pool."""

    def __init__(self):
        self._conn = MockConnection()
        # Support code that accesses self.pg.pool.acquire()
        self.pool = self

    def acquire(self):
        return _AcquireContext(self._conn)

    async def execute(self, query: str, *args) -> str:
        return await self._conn.execute(query, *args)

    async def fetch(self, query: str, *args) -> list[MockRecord]:
        return await self._conn.fetch(query, *args)

    async def fetchrow(self, query: str, *args) -> MockRecord | None:
        return await self._conn.fetchrow(query, *args)

    async def fetchval(self, query: str, *args):
        return await self._conn.fetchval(query, *args)


@dataclass
class MockRecord:
    """Mock asyncpg record that supports dict-style access."""

    _data: dict[str, Any] = field(default_factory=dict)

    def __getitem__(self, key: str):
        return self._data.get(key)

    def get(self, key: str, default=None):
        return self._data.get(key, default)

    def keys(self):
        return self._data.keys()


class MockRedis:
    """Mock Redis with optional enabled flag."""

    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self._store: dict[str, Any] = {}
        self.deleted_keys: list[str] = []

    async def get(self, key: str):
        return self._store.get(key)

    async def set(self, key: str, value: Any, *, ttl: int | None = None):
        self._store[key] = value

    async def delete(self, key: str):
        self.deleted_keys.append(key)
        self._store.pop(key, None)


class MockBot:
    """Minimal mock bot for economy model tests."""

    def __init__(self):
        self.pg = MockPool()
        self.redis = MockRedis(enabled=True)
        self.usersdb = MockUserModel()
        self.economydb = MockUserModel()  # cross-model calls only need ensure()


class MockUserModel:
    """Mock usersdb / economydb for cross-model calls."""

    async def ensure(self, *user_ids):
        pass

    async def get_gambling_economy(self, user_id: str):
        return {"wallet": 10000, "bank": 5000, "bank_capacity": 100000}


# ============================================================================
# Fixtures
# ============================================================================
@pytest_asyncio.fixture
async def bot():
    return MockBot()


@pytest_asyncio.fixture
async def economy_model(bot):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from database.models.economy import EconomyModel

    model = EconomyModel(bot)
    model._ensured_uids.add(123456789)
    return model
