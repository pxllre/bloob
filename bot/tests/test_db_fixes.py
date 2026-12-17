"""Regression tests for database-layer fixes (cache poisoning, JSONB encoding, transfers, SQL keys, lock order)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))

from conftest import MockBot, MockRecord  # noqa: E402
from database.models import _sql  # noqa: E402
from database.models._sql import checked_columns, decode_json  # noqa: E402


def _columns_pg(table_columns: dict[str, list[str]]):
    """A pg double that answers information_schema lookups and records other queries."""

    class _PG:
        def __init__(self):
            self.queries: list[tuple] = []

        async def fetch(self, query, *args):
            if "information_schema.columns" in query:
                return [MockRecord({"column_name": c}) for c in table_columns.get(args[0], [])]
            self.queries.append((query, args))
            return []

        async def execute(self, query, *args):
            self.queries.append((query, args))
            return "UPDATE 1"

        async def fetchrow(self, query, *args):
            self.queries.append((query, args))
            return None

        async def fetchval(self, query, *args):
            self.queries.append((query, args))
            return None

    return _PG()


@pytest.fixture(autouse=True)
def _clear_column_cache():
    _sql._COLUMN_CACHE.clear()
    yield
    _sql._COLUMN_CACHE.clear()


# --------------------------------------------------------------------------- helpers


def test_decode_json_handles_legacy_double_encoded_values():
    assert decode_json('{"a": 1}', {}) == {"a": 1}
    assert decode_json({"a": 1}, {}) == {"a": 1}
    assert decode_json(None, {}) == {}
    assert decode_json("not json", []) == []


@pytest.mark.asyncio
async def test_checked_columns_quotes_known_and_rejects_unknown():
    pg = _columns_pg({"t": ["id", "name", "level"]})
    assert await checked_columns(pg, "t", ["name", "level"], protected=("id",)) == ['"name"', '"level"']
    with pytest.raises(ValueError):
        await checked_columns(pg, "t", ["name = 1; DROP TABLE t; --"])
    with pytest.raises(ValueError):
        await checked_columns(pg, "t", ["id"], protected=("id",))


# --------------------------------------------------------------------------- guild cache


@pytest.mark.asyncio
async def test_guild_create_clears_negative_cache():
    from database.models.guild import GuildModel

    bot = MockBot()
    rows: dict[int, dict] = {}
    conn = bot.pg._conn

    async def fetchrow(query, *args):
        return MockRecord(rows[args[0]]) if args[0] in rows else None

    async def execute(query, *args):
        if query.startswith("INSERT INTO guilds"):
            rows[args[0]] = {"guild_id": args[0], "prefix": ","}
        return "INSERT 0 1"

    conn.fetchrow, conn.execute = fetchrow, execute

    model = GuildModel(bot)
    assert await model.get("42") == {}  # caches {"_exists": False}
    created = await model.ensure("42")
    assert created.get("guild_id") == 42
    assert (await model.get("42")).get("guild_id") == 42


@pytest.mark.asyncio
async def test_set_security_rejects_unknown_column_before_sql():
    from database.models.guild import GuildModel

    bot = MockBot()
    bot.pg = _columns_pg({"guild_security": ["guild_id", "antinuke_enabled"]})
    model = GuildModel(bot)

    async def ensure(_gid):
        return {"guild_id": 1}

    model.ensure = ensure
    with pytest.raises(ValueError):
        await model.set_security("1", **{"antinuke_enabled) VALUES (1); --": True})
    assert not bot.pg.queries

    await model.set_security("1", antinuke_enabled=True)
    (query, args), *_ = bot.pg.queries
    assert '"antinuke_enabled"' in query and args == (1, True)


# --------------------------------------------------------------------------- JSONB


@pytest.mark.asyncio
async def test_log_event_passes_metadata_as_object(economy_model):
    calls = []

    async def fetchval(query, *args):
        calls.append((query, args))
        return 7

    economy_model.pg._conn.fetchval = fetchval
    await economy_model.log_event(
        123456789,
        "coinflip",
        bet_amount=10,
        payout_amount=20,
        profit=10,
        multiplier=2.0,
        metadata={"choice": "heads"},
    )
    insert_args = next(a for q, a in calls if "INSERT INTO economy_history" in q)
    assert insert_args[6] == {"choice": "heads"}


@pytest.mark.asyncio
async def test_history_decodes_legacy_string_metadata(economy_model):
    from datetime import UTC, datetime

    economy_model.redis.enabled = False

    async def fetch(query, *args):
        return [
            MockRecord(
                {
                    "id": 1,
                    "event_type": "coinflip",
                    "bet_amount": 10,
                    "payout_amount": 20,
                    "profit": 10,
                    "multiplier": 2.0,
                    "metadata": '{"choice": "tails"}',
                    "block_hash": "a" * 64,
                    "created_at": datetime.now(UTC),
                }
            )
        ]

    economy_model.pg._conn.fetch = fetch
    rows = await economy_model.get_user_history(123456789)
    assert rows[0]["metadata"] == {"choice": "tails"}


# --------------------------------------------------------------------------- transfers


@pytest.mark.asyncio
@pytest.mark.parametrize(("receiver", "amount", "error"), [("5", 100, "self_transfer"), ("6", 0, "invalid_amount")])
async def test_user_atomic_transfer_rejects_self_and_non_positive(receiver, amount, error):
    from database.models.user import UserModel

    bot = MockBot()
    model = UserModel(bot)
    result = await model.atomic_transfer("5", receiver, amount)
    assert result == {"success": False, "error": error}
    assert not bot.pg._conn.queries


# --------------------------------------------------------------------------- lock order


@pytest.mark.asyncio
async def test_upgrade_business_locks_business_before_wallet():
    from database.models.business import BusinessModel

    bot = MockBot()
    order: list[str] = []

    async def fetchrow(query, *args):
        if "FROM businesses" in query:
            order.append("businesses")
            return MockRecord({"owner_id": 1, "level": 1, "tier": "lemonade"})
        if "FROM user_gambling_economy" in query:
            order.append("user_gambling_economy")
            return MockRecord({"wallet": 0})
        return None

    bot.pg._conn.fetchrow = fetchrow
    await BusinessModel(bot).upgrade_business(10, 1)
    assert order == ["businesses", "user_gambling_economy"]
