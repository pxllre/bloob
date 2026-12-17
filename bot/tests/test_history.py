"""Tests for BloobChain economy history ledger."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest


@pytest.mark.asyncio
async def test_compute_block_hash_deterministic(economy_model):
    """Same inputs must produce the same SHA-256 hash."""
    h1 = economy_model._compute_block_hash(1, "coinflip", 100, 50, "2024-01-01T00:00:00+00:00", None)
    h2 = economy_model._compute_block_hash(1, "coinflip", 100, 50, "2024-01-01T00:00:00+00:00", None)
    assert h1 == h2
    assert len(h1) == 64  # SHA-256 hex length


@pytest.mark.asyncio
async def test_compute_block_hash_different_inputs(economy_model):
    """Different inputs must produce different hashes."""
    h1 = economy_model._compute_block_hash(1, "coinflip", 100, 50, "2024-01-01T00:00:00+00:00", None)
    h2 = economy_model._compute_block_hash(1, "coinflip", 100, 51, "2024-01-01T00:00:00+00:00", None)
    assert h1 != h2


@pytest.mark.asyncio
async def test_compute_block_hash_previous_hash_chaining(economy_model):
    """Previous hash should affect the new block hash."""
    h1 = economy_model._compute_block_hash(1, "coinflip", 100, 50, "2024-01-01T00:00:00+00:00", None)
    h2 = economy_model._compute_block_hash(1, "coinflip", 100, 50, "2024-01-01T00:00:00+00:00", "abc123")
    assert h1 != h2


@pytest.mark.asyncio
async def test_log_event_returns_row_id(economy_model):
    """log_event should return a positive row id on success."""

    async def fake_fetchval(q, *a):
        return 42

    async def fake_fetchrow(q, *a):
        return {"block_hash": "prev_hash_123"}

    economy_model.pg.fetchval = fake_fetchval
    economy_model.pg.fetchrow = fake_fetchrow

    row_id = await economy_model.log_event(
        123456789,
        "coinflip",
        bet_amount=100,
        payout_amount=200,
        profit=100,
        multiplier=2.0,
        metadata={"choice": "heads"},
    )
    assert row_id == 42


@pytest.mark.asyncio
async def test_log_event_invalidation_clears_cache(economy_model):
    """log_event should clear public and user history caches."""

    async def fake_fetchval(q, *a):
        return 1

    async def fake_fetchrow(q, *a):
        return {"block_hash": "prev"}

    economy_model.pg.fetchval = fake_fetchval
    economy_model.pg.fetchrow = fake_fetchrow

    await economy_model.log_event(123456789, "slots", bet_amount=100, payout_amount=0, profit=-100)

    assert "economy:history:public:wins" in economy_model.redis.deleted_keys
    assert "economy:history:user:123456789" in economy_model.redis.deleted_keys


@pytest.mark.asyncio
async def test_get_public_wins_cached(economy_model):
    """get_public_wins should return cached data if available."""
    cached = [{"user_id": 1, "profit": 100, "event_type": "coinflip"}]
    economy_model.redis._store["economy:history:public:wins:all:1:50"] = cached

    result = await economy_model.get_public_wins(limit=50)
    assert result == cached


@pytest.mark.asyncio
async def test_get_public_wins_db_fallback(economy_model):
    """get_public_wins should query DB when cache is empty."""
    from tests.conftest import MockRecord

    async def fake_fetch(q, *a):
        return [
            MockRecord(
                {
                    "user_id": 1,
                    "event_type": "coinflip",
                    "bet_amount": 100,
                    "payout_amount": 200,
                    "profit": 100,
                    "multiplier": 2.0,
                    "metadata": {},
                    "block_hash": "abc",
                    "created_at": datetime.now(UTC),
                }
            )
        ]

    economy_model.pg.fetch = fake_fetch

    result = await economy_model.get_public_wins(limit=10)
    assert len(result) == 1
    assert result[0]["profit"] == 100


@pytest.mark.asyncio
async def test_get_user_history_cached(economy_model):
    """get_user_history should return cached data if available."""
    cached = [{"id": 1, "event_type": "dice", "profit": -50}]
    economy_model.redis._store["economy:history:user:123456789:all:20"] = cached

    result = await economy_model.get_user_history(123456789, limit=20)
    assert result == cached


@pytest.mark.asyncio
async def test_verify_chain_valid(economy_model):
    """verify_chain should report valid when hashes match."""
    from tests.conftest import MockRecord

    now = datetime.now(UTC)
    block_hash = economy_model._compute_block_hash(1, "coinflip", 100, 50, now.isoformat(), None)

    async def fake_fetch(q, *a):
        return [
            MockRecord(
                {
                    "id": 1,
                    "user_id": 1,
                    "event_type": "coinflip",
                    "payout_amount": 100,
                    "profit": 50,
                    "previous_hash": None,
                    "block_hash": block_hash,
                    "created_at": now,
                }
            )
        ]

    economy_model.pg.fetch = fake_fetch

    report = await economy_model.verify_chain(1, limit=10)
    assert report["valid"] is True
    assert report["blocks_checked"] == 1
    assert report["broken_at_block"] is None


@pytest.mark.asyncio
async def test_verify_chain_detects_tampering(economy_model):
    """verify_chain should detect when a block hash doesn't match."""
    from tests.conftest import MockRecord

    now = datetime.now(UTC)

    async def fake_fetch(q, *a):
        return [
            MockRecord(
                {
                    "id": 1,
                    "user_id": 1,
                    "event_type": "coinflip",
                    "payout_amount": 100,
                    "profit": 50,
                    "previous_hash": None,
                    "block_hash": "TAMPERED_HASH",
                    "created_at": now,
                }
            )
        ]

    economy_model.pg.fetch = fake_fetch

    report = await economy_model.verify_chain(1, limit=10)
    assert report["valid"] is False
    assert report["broken_at_block"] == 1


@pytest.mark.asyncio
async def test_verify_chain_empty(economy_model):
    """verify_chain should handle users with no history."""

    async def fake_fetch(q, *a):
        return []

    economy_model.pg.fetch = fake_fetch

    report = await economy_model.verify_chain(999999, limit=10)
    assert report["valid"] is True
    assert report["blocks_checked"] == 0


# ============================================================================
# Public explorer reads (bloob.lol /transactions and /hash/<code>)
# ============================================================================
VALID_HASH = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
VALID_CODE = "829232824261652"


def _ledger_row(**overrides):
    row = {
        "id": 7,
        "event_type": "coinflip",
        "bet_amount": 100,
        "payout_amount": 200,
        "profit": 100,
        "multiplier": 2.0,
        "previous_hash": "prev",
        "block_hash": VALID_HASH,
        "created_at": datetime(2026, 10, 25, tzinfo=UTC),
    }
    row.update(overrides)
    return row


@pytest.mark.asyncio
async def test_get_transaction_by_code_attaches_tx_identity(economy_model):
    """A resolved block carries its tx code/url and never a user identity."""

    async def fake_fetchrow(q, *a):
        return _ledger_row()

    economy_model.pg.fetchrow = fake_fetchrow

    item = await economy_model.get_transaction_by_code(VALID_CODE)
    assert item["tx_code"] == VALID_CODE
    assert item["tx_url"] == f"https://bloob.lol/hash/{VALID_CODE}"
    assert "user_id" not in item
    assert "metadata" not in item


@pytest.mark.asyncio
async def test_get_transaction_by_code_rejects_malformed_codes(economy_model):
    """Codes that cannot exist must not reach the database."""
    queries = []

    async def spy_fetchrow(q, *a):
        queries.append(q)
        return _ledger_row()

    economy_model.pg.fetchrow = spy_fetchrow

    for bad in ("", "123", "82923282426165x", "9999999999999999"):
        assert await economy_model.get_transaction_by_code(bad) is None
    assert queries == []


@pytest.mark.asyncio
async def test_get_transaction_by_code_missing_returns_none(economy_model):
    async def fake_fetchrow(q, *a):
        return None

    economy_model.pg.fetchrow = fake_fetchrow
    assert await economy_model.get_transaction_by_code("111111111111111") is None


@pytest.mark.asyncio
async def test_get_transaction_by_code_is_cached(economy_model):
    async def fake_fetchrow(q, *a):
        return _ledger_row()

    economy_model.pg.fetchrow = fake_fetchrow
    first = await economy_model.get_transaction_by_code(VALID_CODE)

    async def explode(q, *a):
        raise AssertionError("cached lookup should not hit the database")

    economy_model.pg.fetchrow = explode
    assert await economy_model.get_transaction_by_code(VALID_CODE) == first


@pytest.mark.asyncio
async def test_get_explorer_feed_slices_extra_row_into_has_more(economy_model):
    async def fake_fetch(q, *a):
        return [_ledger_row(id=1), _ledger_row(id=2), _ledger_row(id=3)]

    economy_model.pg.fetch = fake_fetch

    feed = await economy_model.get_explorer_feed(limit=2, offset=4)
    assert len(feed["items"]) == 2
    assert feed["has_more"] is True
    assert feed["offset"] == 4
    assert all("user_id" not in item for item in feed["items"])


@pytest.mark.asyncio
async def test_get_explorer_feed_requests_one_row_past_the_page(economy_model):
    captured = {}

    async def fake_fetch(q, *a):
        captured["sql"] = q
        captured["args"] = a
        return []

    economy_model.pg.fetch = fake_fetch

    feed = await economy_model.get_explorer_feed(limit=10, offset=30)
    assert feed["has_more"] is False
    # params, then limit + 1, then offset
    assert captured["args"][-2:] == (11, 30)


@pytest.mark.asyncio
async def test_get_explorer_feed_transfer_alias_expands(economy_model):
    captured = {}

    async def fake_fetch(q, *a):
        captured["sql"] = q
        captured["args"] = a
        return []

    economy_model.pg.fetch = fake_fetch
    await economy_model.get_explorer_feed(event_filter="transfer_in", limit=5)

    assert "event_type = ANY" in captured["sql"]
    assert captured["args"][0] == ["transfer_in", "transfer_out"]


@pytest.mark.asyncio
async def test_get_explorer_feed_outcome_filters_profit(economy_model):
    captured = []

    async def fake_fetch(q, *a):
        captured.append((q, a))
        return []

    economy_model.pg.fetch = fake_fetch

    await economy_model.get_explorer_feed(outcome="losses", limit=5)
    assert "profit < 0" in captured[-1][0]
    assert captured[-1][1] == (6, 0)

    await economy_model.get_explorer_feed(outcome="all", limit=5)
    assert "WHERE" not in captured[-1][0]
    assert captured[-1][1] == (6, 0)


@pytest.mark.asyncio
async def test_get_explorer_event_types_collapses_transfer_pair(economy_model):
    async def fake_fetch(q, *a):
        return [
            {"event_type": "transfer_in"},
            {"event_type": "transfer_out"},
            {"event_type": "coinflip"},
            {"event_type": "business_income"},
        ]

    economy_model.pg.fetch = fake_fetch
    assert await economy_model.get_explorer_event_types() == ["business_income", "coinflip", "transfer"]
