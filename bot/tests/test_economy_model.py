"""Tests for EconomyModel - wallet, bank, transfers, atomic operations."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest


# ---------------------------------------------------------------------------
# Wallet & Bank
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_get_economy_returns_defaults_when_no_row(economy_model):
    """If user has no row, return wallet=0, bank=0, bank_capacity=100000."""
    data = await economy_model.get_economy(999999)
    assert data == {"wallet": 0, "bank": 0, "bank_capacity": 100000}


@pytest.mark.asyncio
async def test_add_wallet_positive(economy_model):
    """Adding coins increases wallet."""

    async def fake_fetchval(q, *a):
        return 1500

    economy_model.pg.fetchval = fake_fetchval
    result = await economy_model.add_wallet(123456789, 500)
    assert result == 1500


@pytest.mark.asyncio
async def test_add_wallet_negative_capped_at_zero(economy_model):
    """Removing more than available clamps at 0 via GREATEST."""

    async def fake_fetchval(q, *a):
        return 0

    economy_model.pg.fetchval = fake_fetchval
    result = await economy_model.add_wallet(123456789, -9999)
    assert result == 0


@pytest.mark.asyncio
async def test_atomic_deduct_wallet_success(economy_model):
    """Deduct when wallet has enough funds."""
    row = {"wallet": 5000}

    async def fake_fetchrow(q, *a):
        return row

    async def fake_execute(q, *a):
        row["wallet"] = 3000

    async def fake_fetchval(q, *a):
        return row["wallet"]

    # Mocks must be set on the connection returned by pool.acquire()
    conn = economy_model.pg.pool._conn
    conn.fetchrow = fake_fetchrow
    conn.execute = fake_execute
    conn.fetchval = fake_fetchval

    result = await economy_model.atomic_deduct_wallet(123456789, 2000, reason="test_bet")
    assert result["success"] is True
    assert result["deducted"] == 2000
    assert result["wallet"] == 3000


@pytest.mark.asyncio
async def test_atomic_deduct_wallet_insufficient(economy_model):
    """Deduct fails when wallet is too low."""

    async def fake_fetchrow(q, *a):
        return {"wallet": 500}

    async def fake_fetchval(q, *a):
        return 500

    conn = economy_model.pg.pool._conn
    conn.fetchrow = fake_fetchrow
    conn.fetchval = fake_fetchval

    result = await economy_model.atomic_deduct_wallet(123456789, 2000)
    assert result["success"] is False
    assert result["error"] == "insufficient_wallet"


@pytest.mark.asyncio
async def test_atomic_deposit_success(economy_model):
    """Deposit moves coins from wallet to bank."""
    state = {"wallet": 5000, "bank": 1000, "bank_capacity": 100000}

    async def fake_fetchrow(q, *a):
        return state

    async def fake_execute(q, *a):
        state["wallet"] -= 2000
        state["bank"] += 2000

    conn = economy_model.pg.pool._conn
    conn.fetchrow = fake_fetchrow
    conn.execute = fake_execute

    result = await economy_model.atomic_deposit(123456789, 2000)
    assert result["success"] is True
    assert result["deposited"] == 2000
    assert result["wallet"] == 3000
    assert result["bank"] == 3000


@pytest.mark.asyncio
async def test_atomic_deposit_bank_full(economy_model):
    """Deposit fails when bank is at capacity."""

    async def fake_fetchrow(q, *a):
        return {"wallet": 5000, "bank": 99000, "bank_capacity": 100000}

    conn = economy_model.pg.pool._conn
    conn.fetchrow = fake_fetchrow

    result = await economy_model.atomic_deposit(123456789, 5000)
    assert result["success"] is False
    assert result["error"] == "bank_full"
    assert result["max_allowed"] == 1000


@pytest.mark.asyncio
async def test_atomic_withdraw_success(economy_model):
    """Withdraw moves coins from bank to wallet."""
    state = {"wallet": 1000, "bank": 5000}

    async def fake_fetchrow(q, *a):
        return state

    async def fake_execute(q, *a):
        state["wallet"] += 2000
        state["bank"] -= 2000

    conn = economy_model.pg.pool._conn
    conn.fetchrow = fake_fetchrow
    conn.execute = fake_execute

    result = await economy_model.atomic_withdraw(123456789, 2000)
    assert result["success"] is True
    assert result["withdrawn"] == 2000
    assert result["wallet"] == 3000
    assert result["bank"] == 3000


@pytest.mark.asyncio
async def test_atomic_transfer_success(economy_model):
    """Transfer moves coins between two users."""
    sender = {"wallet": 5000}
    receiver = {"wallet": 1000}

    async def fake_fetchval(q, *a):
        return sender["wallet"]

    async def fake_execute(q, *a):
        # Simple heuristic: sender update has '-' , receiver has '+'
        if "wallet -" in q or "wallet = wallet -" in q:
            sender["wallet"] -= 2000
        elif "wallet +" in q or "wallet = wallet +" in q:
            receiver["wallet"] += 2000

    conn = economy_model.pg.pool._conn
    conn.fetchval = fake_fetchval
    conn.execute = fake_execute

    result = await economy_model.atomic_transfer(111, 222, 2000)
    assert result["success"] is True
    assert result["transferred"] == 2000
    assert sender["wallet"] == 3000
    assert receiver["wallet"] == 3000


@pytest.mark.asyncio
async def test_atomic_transfer_self_fails(economy_model):
    """Transfer to yourself is rejected immediately."""
    result = await economy_model.atomic_transfer(111, 111, 500)
    assert result["success"] is False
    assert result["error"] == "self_transfer"


@pytest.mark.asyncio
async def test_atomic_transfer_negative_amount_fails(economy_model):
    """Transfer of zero or negative amount is rejected."""
    result = await economy_model.atomic_transfer(111, 222, 0)
    assert result["success"] is False
    assert result["error"] == "invalid_amount"


@pytest.mark.asyncio
async def test_claim_daily_success(economy_model):
    """Daily claim rewards coins and increments streak."""
    daily_state = {"last_claimed": None, "streak": 0}
    wallet = 1000
    exec_count = 0

    async def fake_fetchrow(q, *a):
        return daily_state

    async def fake_execute(q, *a):
        nonlocal wallet, exec_count
        exec_count += 1
        # Only update daily state on the second execute (the ON CONFLICT UPDATE)
        if "user_gambling_daily" in q and "ON CONFLICT DO UPDATE" in q and "EXCLUDED" in q:
            daily_state["last_claimed"] = datetime.now(UTC)
            daily_state["streak"] = 1
        elif "user_gambling_economy" in q and "wallet +" in q:
            wallet += 2200

    async def fake_fetchval(q, *a):
        return wallet

    conn = economy_model.pg.pool._conn
    conn.fetchrow = fake_fetchrow
    conn.execute = fake_execute
    conn.fetchval = fake_fetchval

    result = await economy_model.claim_daily(123456789)
    assert result["success"] is True
    # Base 2000 + streak bonus 200 = 2200 for streak 1
    assert result["reward"] == 2200
    assert result["streak"] == 1


@pytest.mark.asyncio
async def test_claim_daily_cooldown(economy_model):
    """Daily claim within 24 hours returns cooldown error."""
    now = datetime.now(UTC)
    daily_state = {"last_claimed": now, "streak": 1}

    async def fake_fetchrow(q, *a):
        return daily_state

    conn = economy_model.pg.pool._conn
    conn.fetchrow = fake_fetchrow

    result = await economy_model.claim_daily(123456789)
    assert result["success"] is False
    assert result["error"] == "cooldown"
    assert "time_left_seconds" in result


@pytest.mark.asyncio
async def test_add_bank_capacity(economy_model):
    """Bank capacity increases correctly."""

    async def fake_fetchval(q, *a):
        return 150000

    economy_model.pg.fetchval = fake_fetchval
    result = await economy_model.add_bank_capacity(123456789, 50000)
    assert result == 150000


@pytest.mark.asyncio
async def test_add_bank_with_overflow(economy_model):
    """Excess bank deposits overflow into wallet."""
    state = {"bank": 95000, "bank_capacity": 100000, "wallet": 1000}

    async def fake_fetchrow(q, *a):
        return state

    async def fake_execute(q, *a):
        if "bank = bank +" in q:
            state["bank"] += 5000
        if "wallet = wallet +" in q:
            state["wallet"] += 2000

    conn = economy_model.pg.pool._conn
    conn.fetchrow = fake_fetchrow
    conn.execute = fake_execute

    bank_added, wallet_added = await economy_model.add_bank_with_overflow(123456789, 7000)
    assert bank_added == 5000
    assert wallet_added == 2000
