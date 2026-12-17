"""Economy, banking, gambling, and daily rewards database model for Bloob."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from typing import Any

from database.models._sql import decode_json

log = logging.getLogger("bloob.database.models.economy")


def _metadata(value: Any) -> dict[str, Any]:
    """Ledger metadata as a dict (older rows hold it double-encoded as a JSON string)."""
    value = decode_json(value, {})
    return value if isinstance(value, dict) else {}


DEFAULT_BANK_CAPACITY = 100_000
TRANSACTION_HASH_URL_BASE = "https://bloob.lol/hash"
TX_CODE_MODULUS = 1_000_000_000_000_000
TX_CODE_HEX_CHARS = 16
TX_CODE_LENGTH = 15


class EconomyModel:
    """Manages persistent user economy balances, transactions, and daily streaks."""

    def __init__(self, bot):
        self.bot = bot
        self._ensured_uids: set[int] = set()

    @property
    def pg(self):
        return self.bot.pg

    @property
    def redis(self):
        return self.bot.redis

    async def ensure(self, *user_ids: int) -> None:
        """Ensure foreign-key parent records in users and user_gambling_economy."""
        wanted = {int(uid) for uid in user_ids if int(uid) not in self._ensured_uids}
        if not wanted:
            return

        sorted_uids = sorted(wanted)
        # Ensure system_users + users parent rows via the shared user model
        # instead of inserting into users directly (keeps system_users in sync).
        for uid in sorted_uids:
            await self.bot.usersdb.ensure(str(uid))
        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    """INSERT INTO user_gambling_economy (user_id)
                       SELECT unnest($1::bigint[])
                       ON CONFLICT DO NOTHING""",
                    sorted_uids,
                )
                await conn.execute(
                    """INSERT INTO user_gambling_daily (user_id)
                       SELECT unnest($1::bigint[])
                       ON CONFLICT DO NOTHING""",
                    sorted_uids,
                )
        self._ensured_uids.update(wanted)

    async def get_economy(self, user_id: int) -> dict[str, int]:
        """Get user's economy data (wallet, bank, bank_capacity)."""
        uid = int(user_id)

        if self.redis and self.redis.enabled:
            try:
                cached = await self.redis.get(f"economy:{uid}")
                if isinstance(cached, dict):
                    cached_cap = int(cached.get("bank_capacity") or DEFAULT_BANK_CAPACITY)
                    if cached_cap > 1_000_000_000_000:
                        cached_cap = DEFAULT_BANK_CAPACITY
                    cached_cap = max(cached_cap, DEFAULT_BANK_CAPACITY)
                    return {
                        "wallet": int(cached.get("wallet", 0)),
                        "bank": int(cached.get("bank", 0)),
                        "bank_capacity": cached_cap,
                    }
            except Exception:
                log.exception("get_economy failed")

        return await self._load_economy(uid)

    async def _load_economy(self, user_id: int) -> dict[str, int]:
        uid = int(user_id)
        row = await self.pg.fetchrow(
            """SELECT wallet, bank, bank_capacity
               FROM user_gambling_economy
               WHERE user_id = $1""",
            uid,
        )

        if not row:
            data = {"wallet": 0, "bank": 0, "bank_capacity": DEFAULT_BANK_CAPACITY}
        else:
            raw_cap = int(row["bank_capacity"] or DEFAULT_BANK_CAPACITY)
            if raw_cap > 1_000_000_000_000:
                raw_cap = DEFAULT_BANK_CAPACITY
            raw_cap = max(raw_cap, DEFAULT_BANK_CAPACITY)
            data = {
                "wallet": int(row["wallet"]),
                "bank": int(row["bank"]),
                "bank_capacity": raw_cap,
            }

        if self.redis and self.redis.enabled:
            try:
                await self.redis.set(f"economy:{uid}", data, ttl=3600)
            except Exception:
                log.exception("_load_economy failed")

        return data

    async def invalidate_cache(self, *user_ids: int | str) -> None:
        """Invalidate cached economy data for one or more users."""
        if not user_ids:
            return
        if self.redis and self.redis.enabled:
            try:
                uids = {int(uid) for uid in user_ids if uid is not None}
                for uid in uids:
                    await self.redis.delete(f"economy:{uid}")
            except Exception:
                log.exception("invalidate_cache failed")

    async def _invalidate_cache(self, user_id: int | str) -> None:
        """Invalidate user's cached economy data."""
        await self.invalidate_cache(user_id)

    async def add_wallet(self, user_id: int, amount: int, conn: Any | None = None) -> int:
        """Atomically add or remove coins from user's wallet. Returns new wallet balance."""
        uid = int(user_id)
        amount = int(amount)
        if conn is None:
            await self.ensure(uid)
            executor = self.pg
        else:
            executor = conn

        new_wallet = await executor.fetchval(
            """INSERT INTO user_gambling_economy (user_id, wallet)
               VALUES ($1, GREATEST(0, $2))
               ON CONFLICT (user_id) DO UPDATE SET
                   wallet = GREATEST(0, user_gambling_economy.wallet + $2),
                   updated_at = NOW()
               RETURNING wallet""",
            uid,
            amount,
        )

        if conn is None:
            await self._invalidate_cache(uid)
        return int(new_wallet)

    async def atomic_deduct_wallet(
        self,
        user_id: int,
        amount: int,
        conn: Any | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Deduct coins only when the wallet has enough. Prevents over-betting races."""
        uid = int(user_id)
        amount = int(amount)
        if amount <= 0:
            return {"success": False, "error": "invalid_amount"}

        if conn is not None:
            row = await conn.fetchrow(
                """SELECT wallet
                   FROM user_gambling_economy
                   WHERE user_id = $1
                   FOR UPDATE""",
                uid,
            )
            if not row:
                return {"success": False, "error": "not_found"}

            wallet = int(row["wallet"])
            if wallet < amount:
                return {
                    "success": False,
                    "error": "insufficient_wallet",
                    "wallet": wallet,
                }

            new_wallet = wallet - amount
            await conn.execute(
                """UPDATE user_gambling_economy
                   SET wallet = $1, updated_at = NOW()
                   WHERE user_id = $2""",
                new_wallet,
                uid,
            )
            log.info(
                "Deducted %d coins from user %d (wallet: %d -> %d)%s",
                amount,
                uid,
                wallet,
                new_wallet,
                f" for {reason}" if reason else "",
            )
            return {"success": True, "deducted": amount, "wallet": new_wallet}

        await self.ensure(uid)

        async with self.pg.pool.acquire() as conn_acquired:
            async with conn_acquired.transaction():
                row = await conn_acquired.fetchrow(
                    """SELECT wallet
                       FROM user_gambling_economy
                       WHERE user_id = $1
                       FOR UPDATE""",
                    uid,
                )
                if not row:
                    return {"success": False, "error": "not_found"}

                wallet = int(row["wallet"])
                if wallet < amount:
                    return {
                        "success": False,
                        "error": "insufficient_wallet",
                        "wallet": wallet,
                    }

                new_wallet = wallet - amount
                await conn_acquired.execute(
                    """UPDATE user_gambling_economy
                       SET wallet = $1, updated_at = NOW()
                       WHERE user_id = $2""",
                    new_wallet,
                    uid,
                )

        await self._invalidate_cache(uid)
        log.info(
            "Deducted %d coins from user %d (wallet: %d -> %d)%s",
            amount,
            uid,
            wallet,
            new_wallet,
            f" for {reason}" if reason else "",
        )
        return {"success": True, "deducted": amount, "wallet": new_wallet}

    async def add_bank_with_overflow(self, user_id: int, amount: int) -> tuple[int, int]:
        """Add coins to user's bank up to bank_capacity; any excess overflows into wallet.

        Returns:
            tuple[int, int]: (bank_added, wallet_added)
        """
        uid = int(user_id)
        amount = int(amount)
        if amount <= 0:
            return (0, 0)
        await self.ensure(uid)
        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """SELECT bank, bank_capacity, wallet
                       FROM user_gambling_economy
                       WHERE user_id = $1
                       FOR UPDATE""",
                    uid,
                )
                if not row:
                    return (0, 0)
                bank = int(row["bank"])
                capacity = int(row["bank_capacity"])
                space = max(0, capacity - bank)
                bank_added = min(amount, space)
                wallet_added = amount - bank_added
                if bank_added > 0 or wallet_added > 0:
                    await conn.execute(
                        """UPDATE user_gambling_economy
                           SET bank = bank + $1,
                               wallet = wallet + $2,
                               updated_at = NOW()
                           WHERE user_id = $3""",
                        bank_added,
                        wallet_added,
                        uid,
                    )
        await self._invalidate_cache(uid)
        return (bank_added, wallet_added)

    async def deduct_wallet_loot(self, user_id: int, target_amount: int) -> int:
        """Atomically deduct up to target_amount from user's wallet. Returns actual deducted amount."""
        uid = int(user_id)
        target_amount = int(target_amount)
        if target_amount <= 0:
            return 0
        await self.ensure(uid)
        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """SELECT wallet
                       FROM user_gambling_economy
                       WHERE user_id = $1
                       FOR UPDATE""",
                    uid,
                )
                if not row:
                    return 0
                wallet = int(row["wallet"])
                to_deduct = min(wallet, target_amount)
                if to_deduct <= 0:
                    return 0
                await conn.execute(
                    """UPDATE user_gambling_economy
                       SET wallet = wallet - $1, updated_at = NOW()
                       WHERE user_id = $2""",
                    to_deduct,
                    uid,
                )
        await self._invalidate_cache(uid)
        return to_deduct

    async def deduct_bank_loot(self, user_id: int, target_amount: int) -> int:
        """Atomically deduct up to target_amount from user's bank. Returns actual deducted amount."""
        uid = int(user_id)
        target_amount = int(target_amount)
        if target_amount <= 0:
            return 0
        await self.ensure(uid)
        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """SELECT bank
                       FROM user_gambling_economy
                       WHERE user_id = $1
                       FOR UPDATE""",
                    uid,
                )
                if not row:
                    return 0
                bank = int(row["bank"])
                to_deduct = min(bank, target_amount)
                if to_deduct <= 0:
                    return 0
                await conn.execute(
                    """UPDATE user_gambling_economy
                       SET bank = bank - $1, updated_at = NOW()
                       WHERE user_id = $2""",
                    to_deduct,
                    uid,
                )
        await self._invalidate_cache(uid)
        return to_deduct

    async def add_bank_capacity(self, user_id: int, amount: int) -> int:
        """Atomically increase bank capacity for a user. Returns new bank capacity."""
        uid = int(user_id)
        amount = max(0, int(amount))
        await self.ensure(uid)

        new_cap = await self.pg.fetchval(
            """INSERT INTO user_gambling_economy (user_id, bank_capacity)
               VALUES ($1, GREATEST(100000, 100000 + $2))
               ON CONFLICT (user_id) DO UPDATE SET
                   bank_capacity = GREATEST(100000, COALESCE(user_gambling_economy.bank_capacity, 100000)) + $2,
                   updated_at = NOW()
               RETURNING bank_capacity""",
            uid,
            amount,
        )

        await self._invalidate_cache(uid)
        return int(new_cap or DEFAULT_BANK_CAPACITY)

    async def atomic_deposit(self, user_id: int, amount: int) -> dict[str, Any]:
        """Deposit coins from wallet to bank atomically."""
        uid = int(user_id)
        amount = int(amount)
        if amount <= 0:
            return {"success": False, "error": "invalid_amount"}

        await self.ensure(uid)

        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """SELECT wallet, bank, bank_capacity
                       FROM user_gambling_economy
                       WHERE user_id = $1
                       FOR UPDATE""",
                    uid,
                )

                if not row:
                    return {"success": False, "error": "not_found"}

                wallet = int(row["wallet"])
                bank = int(row["bank"])
                capacity = int(row["bank_capacity"])

                if wallet < amount:
                    return {"success": False, "error": "insufficient_wallet", "wallet": wallet}

                # If bank capacity is strictly bounded (e.g. capacity > 0)
                if capacity > 0 and (bank + amount) > capacity:
                    max_allowed = max(0, capacity - bank)
                    return {
                        "success": False,
                        "error": "bank_full",
                        "capacity": capacity,
                        "bank": bank,
                        "max_allowed": max_allowed,
                    }

                new_wallet = wallet - amount
                new_bank = bank + amount

                await conn.execute(
                    """UPDATE user_gambling_economy
                       SET wallet = $1, bank = $2, updated_at = NOW()
                       WHERE user_id = $3""",
                    new_wallet,
                    new_bank,
                    uid,
                )

        await self._invalidate_cache(uid)
        return {
            "success": True,
            "deposited": amount,
            "wallet": new_wallet,
            "bank": new_bank,
            "capacity": capacity,
        }

    async def atomic_withdraw(self, user_id: int, amount: int) -> dict[str, Any]:
        """Withdraw coins from bank to wallet atomically."""
        uid = int(user_id)
        amount = int(amount)
        if amount <= 0:
            return {"success": False, "error": "invalid_amount"}

        await self.ensure(uid)

        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """SELECT wallet, bank
                       FROM user_gambling_economy
                       WHERE user_id = $1
                       FOR UPDATE""",
                    uid,
                )

                if not row:
                    return {"success": False, "error": "not_found"}

                wallet = int(row["wallet"])
                bank = int(row["bank"])

                if bank < amount:
                    return {"success": False, "error": "insufficient_bank", "bank": bank}

                new_wallet = wallet + amount
                new_bank = bank - amount

                await conn.execute(
                    """UPDATE user_gambling_economy
                       SET wallet = $1, bank = $2, updated_at = NOW()
                       WHERE user_id = $3""",
                    new_wallet,
                    new_bank,
                    uid,
                )

        await self._invalidate_cache(uid)
        return {
            "success": True,
            "withdrawn": amount,
            "wallet": new_wallet,
            "bank": new_bank,
        }

    async def atomic_transfer(self, sender_id: int, receiver_id: int, amount: int) -> dict[str, Any]:
        """Atomically transfer coins from sender wallet to receiver wallet."""
        s_uid = int(sender_id)
        r_uid = int(receiver_id)
        amount = int(amount)

        if s_uid == r_uid:
            return {"success": False, "error": "self_transfer"}
        if amount <= 0:
            return {"success": False, "error": "invalid_amount"}

        await self.ensure(s_uid, r_uid)

        # Deterministic locking order by user_id to prevent deadlocks
        first_id, second_id = (s_uid, r_uid) if s_uid < r_uid else (r_uid, s_uid)

        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                # Lock both user rows
                await conn.execute(
                    """SELECT 1 FROM user_gambling_economy
                       WHERE user_id IN ($1, $2)
                       FOR UPDATE""",
                    first_id,
                    second_id,
                )

                sender_wallet = await conn.fetchval(
                    "SELECT wallet FROM user_gambling_economy WHERE user_id = $1",
                    s_uid,
                )
                sender_wallet = int(sender_wallet or 0)

                if sender_wallet < amount:
                    return {
                        "success": False,
                        "error": "insufficient_wallet",
                        "wallet": sender_wallet,
                    }

                new_sender = sender_wallet - amount

                await conn.execute(
                    """UPDATE user_gambling_economy
                       SET wallet = wallet - $1, updated_at = NOW()
                       WHERE user_id = $2""",
                    amount,
                    s_uid,
                )
                await conn.execute(
                    """UPDATE user_gambling_economy
                       SET wallet = wallet + $1, updated_at = NOW()
                       WHERE user_id = $2""",
                    amount,
                    r_uid,
                )

        await self._invalidate_cache(s_uid)
        await self._invalidate_cache(r_uid)

        return {
            "success": True,
            "transferred": amount,
            "sender_wallet": new_sender,
        }

    async def claim_daily(self, user_id: int, base_reward: int = 2_000) -> dict[str, Any]:
        """Claim daily coins with streak multiplier."""
        uid = int(user_id)
        await self.ensure(uid)

        now = datetime.now(UTC)

        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                # Ensure user_gambling_daily row exists so FOR UPDATE locks an actual row on first claim
                await conn.execute(
                    """INSERT INTO user_gambling_daily (user_id, last_claimed, streak)
                       VALUES ($1, NULL, 0)
                       ON CONFLICT (user_id) DO NOTHING""",
                    uid,
                )

                row = await conn.fetchrow(
                    """SELECT last_claimed, streak
                       FROM user_gambling_daily
                       WHERE user_id = $1
                       FOR UPDATE""",
                    uid,
                )

                current_streak = 0
                if row and row["last_claimed"]:
                    last_claimed = row["last_claimed"]
                    if last_claimed.tzinfo is None:
                        last_claimed = last_claimed.replace(tzinfo=UTC)

                    time_diff = now - last_claimed
                    hours_diff = time_diff.total_seconds() / 3600.0

                    # Cooldown is 24 hours
                    if hours_diff < 24.0:
                        next_claim = last_claimed + timedelta(hours=24)
                        time_left = int((next_claim - now).total_seconds())
                        return {
                            "success": False,
                            "error": "cooldown",
                            "next_claim_timestamp": int(next_claim.timestamp()),
                            "time_left_seconds": max(0, time_left),
                        }

                    # Maintain streak if claimed within 48 hours
                    if hours_diff <= 48.0:
                        current_streak = int(row["streak"] or 0)
                    else:
                        current_streak = 0

                new_streak = current_streak + 1
                bonus = min(6_000, new_streak * 200)
                reward = base_reward + bonus
                next_bonus = min(6_000, (new_streak + 1) * 200)
                next_reward = base_reward + next_bonus

                await conn.execute(
                    """INSERT INTO user_gambling_daily (user_id, last_claimed, streak)
                       VALUES ($1, $2, $3)
                       ON CONFLICT (user_id) DO UPDATE SET
                           last_claimed = EXCLUDED.last_claimed,
                           streak = EXCLUDED.streak""",
                    uid,
                    now,
                    new_streak,
                )

                new_wallet = await conn.fetchval(
                    """UPDATE user_gambling_economy
                       SET wallet = wallet + $1, updated_at = NOW()
                       WHERE user_id = $2
                       RETURNING wallet""",
                    reward,
                    uid,
                )

        await self._invalidate_cache(uid)

        return {
            "success": True,
            "reward": reward,
            "streak": new_streak,
            "next_reward": next_reward,
            "new_wallet": int(new_wallet or reward),
        }

    async def get_leaderboard(
        self, limit: int = 100, *, user_ids: Collection[int] | None = None, guild_id: int | str | None = None
    ) -> list[dict[str, Any]]:
        """Get economy leaderboard ordered by total wealth (wallet + bank)."""
        limit = max(1, min(int(limit), 1000))

        if self.redis and self.redis.enabled:
            cache_key = (
                f"leaderboard:economy:guild:{guild_id}:{limit}"
                if guild_id
                else (f"leaderboard:economy:{limit}" if user_ids is None else None)
            )
            if cache_key:
                try:
                    cached = await self.redis.get(cache_key)
                    if isinstance(cached, list):
                        return cached
                except Exception:
                    log.exception("get_leaderboard failed")

        if user_ids is not None:
            if not user_ids:
                return []
            rows = await self.pg.fetch(
                """SELECT user_id, wallet, bank, (wallet + bank) AS total,
                          RANK() OVER (ORDER BY (wallet + bank) DESC) AS rank
                   FROM user_gambling_economy
                   WHERE (wallet + bank) > 0 AND user_id = ANY($2::bigint[])
                   ORDER BY (wallet + bank) DESC, user_id ASC
                   LIMIT $1""",
                limit,
                list(user_ids),
            )
        else:
            rows = await self.pg.fetch(
                """SELECT user_id, wallet, bank, (wallet + bank) AS total,
                          RANK() OVER (ORDER BY (wallet + bank) DESC) AS rank
                   FROM user_gambling_economy
                   WHERE (wallet + bank) > 0
                   ORDER BY (wallet + bank) DESC, user_id ASC
                   LIMIT $1""",
                limit,
            )

        results = [
            {
                "user_id": int(row["user_id"]),
                "wallet": int(row["wallet"]),
                "bank": int(row["bank"]),
                "total": int(row["total"]),
                "rank": int(row["rank"]),
            }
            for row in rows
        ]

        if self.redis and self.redis.enabled and results:
            cache_key = (
                f"leaderboard:economy:guild:{guild_id}:{limit}"
                if guild_id
                else (f"leaderboard:economy:{limit}" if user_ids is None else None)
            )
            if cache_key:
                try:
                    await self.redis.set(cache_key, results, ttl=60 if guild_id else 120)
                except Exception:
                    log.exception("get_leaderboard failed")

        return results

    async def get_rank(self, user_id: int, *, user_ids: Collection[int] | None = None) -> int | None:
        """Get economy rank for a user by total wealth."""
        if user_ids is not None:
            if not user_ids or int(user_id) not in user_ids:
                return None
            rank = await self.pg.fetchval(
                """WITH ranked AS (
                       SELECT user_id, RANK() OVER (ORDER BY (wallet + bank) DESC) AS rank
                       FROM user_gambling_economy
                       WHERE (wallet + bank) > 0 AND user_id = ANY($2::bigint[])
                   )
                   SELECT rank FROM ranked WHERE user_id = $1""",
                int(user_id),
                list(user_ids),
            )
        else:
            rank = await self.pg.fetchval(
                """WITH ranked AS (
                       SELECT user_id, RANK() OVER (ORDER BY (wallet + bank) DESC) AS rank
                       FROM user_gambling_economy
                       WHERE (wallet + bank) > 0
                   )
                   SELECT rank FROM ranked WHERE user_id = $1""",
                int(user_id),
            )
        return int(rank) if rank is not None else None

    # -------------------------------------------------------- BloobChain History Ledger
    def _compute_block_hash(
        self,
        user_id: int,
        event_type: str,
        payout: int,
        profit: int,
        timestamp: str,
        previous_hash: str | None,
    ) -> str:
        """Compute a SHA-256 block hash for the BloobChain ledger."""
        payload = f"{user_id}:{event_type}:{payout}:{profit}:{timestamp}:{previous_hash or 'genesis'}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def _chain_timestamp(value: datetime | None) -> str:
        """Canonical timestamp format used for chain hashing (always UTC isoformat)."""
        if not value:
            return ""
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat()

    @staticmethod
    def _tx_code_from_hash(block_hash: str | None) -> str:
        """Build a short stable numeric transaction code from a block hash."""
        raw = (block_hash or "").strip().lower()
        if not raw:
            return "0" * TX_CODE_LENGTH
        try:
            code_num = int(raw[:TX_CODE_HEX_CHARS], 16) % TX_CODE_MODULUS
        except ValueError:
            digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
            code_num = int(digest[:TX_CODE_HEX_CHARS], 16) % TX_CODE_MODULUS
        return f"{code_num:0{TX_CODE_LENGTH}d}"

    def _attach_tx_identity(self, item: dict[str, Any]) -> dict[str, Any]:
        """Attach tx_code + tx_url fields used by economy history UIs."""
        block_hash = str(item.get("block_hash") or "")
        tx_code = self._tx_code_from_hash(block_hash)
        item["tx_code"] = tx_code
        item["tx_url"] = f"{TRANSACTION_HASH_URL_BASE}/{tx_code}"
        return item

    async def log_event(
        self,
        user_id: int,
        event_type: str,
        *,
        bet_amount: int = 0,
        payout_amount: int = 0,
        profit: int = 0,
        multiplier: float = 1.0,
        metadata: dict[str, Any] | None = None,
    ) -> int | None:
        """Log an economy event to the BloobChain ledger. Returns the new row id."""
        uid = int(user_id)
        await self.ensure(uid)

        now = datetime.now(UTC)
        now_iso = self._chain_timestamp(now)

        # Fetch previous hash for this user to maintain the chain
        prev_hash = await self.pg.fetchval(
            """SELECT block_hash FROM economy_history
               WHERE user_id = $1
               ORDER BY id DESC LIMIT 1""",
            uid,
        )

        block_hash = self._compute_block_hash(uid, event_type, payout_amount, profit, now_iso, prev_hash)

        row_id = await self.pg.fetchval(
            """INSERT INTO economy_history
               (user_id, event_type, bet_amount, payout_amount, profit,
                multiplier, metadata, previous_hash, block_hash, created_at)
               VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8, $9, $10)
               RETURNING id""",
            uid,
            event_type,
            int(bet_amount),
            int(payout_amount),
            int(profit),
            float(multiplier),
            metadata or {},  # the asyncpg jsonb codec encodes it; json.dumps here would store a string
            prev_hash,
            block_hash,
            now,
        )

        # Invalidate public caches so fresh data appears immediately
        if self.redis and self.redis.enabled:
            try:
                await self.redis.delete("economy:history:public:wins")
                await self.redis.delete(f"economy:history:user:{uid}")
            except Exception:
                log.exception("log_event failed")

        return int(row_id) if row_id else None

    async def get_user_history(
        self,
        user_id: int,
        limit: int = 20,
        event_type: str | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch a user's BloobChain history. Cached in Redis for speed."""
        uid = int(user_id)
        limit = max(1, min(int(limit), 100))

        cache_key = f"economy:history:user:{uid}:{event_type or 'all'}:{limit}"
        if self.redis and self.redis.enabled:
            try:
                cached = await self.redis.get(cache_key)
                if isinstance(cached, list):
                    hydrated: list[dict[str, Any]] = []
                    for item in cached:
                        row = dict(item) if isinstance(item, dict) else {}
                        if "block_hash" in row:
                            row = self._attach_tx_identity(row)
                        hydrated.append(row)
                    return hydrated
            except Exception:
                log.exception("get_user_history failed")

        if event_type:
            rows = await self.pg.fetch(
                """SELECT id, event_type, bet_amount, payout_amount, profit,
                          multiplier, metadata, block_hash, created_at
                   FROM economy_history
                   WHERE user_id = $1 AND event_type = $2
                   ORDER BY created_at DESC
                   LIMIT $3""",
                uid,
                event_type,
                limit,
            )
        else:
            rows = await self.pg.fetch(
                """SELECT id, event_type, bet_amount, payout_amount, profit,
                          multiplier, metadata, block_hash, created_at
                   FROM economy_history
                   WHERE user_id = $1
                   ORDER BY created_at DESC
                   LIMIT $2""",
                uid,
                limit,
            )

        results: list[dict[str, Any]] = []
        for r in rows:
            record = {
                "id": int(r["id"]),
                "event_type": str(r["event_type"]),
                "bet_amount": int(r["bet_amount"]),
                "payout_amount": int(r["payout_amount"]),
                "profit": int(r["profit"]),
                "multiplier": float(r["multiplier"]),
                "metadata": _metadata(r["metadata"]),
                "block_hash": str(r["block_hash"]),
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            }
            results.append(self._attach_tx_identity(record))

        if self.redis and self.redis.enabled and results:
            try:
                await self.redis.set(cache_key, results, ttl=30)
            except Exception:
                log.exception("get_user_history failed")

        return results

    async def get_public_wins(
        self,
        limit: int = 50,
        event_filter: str | None = None,
        min_profit: int = 1,
        max_profit: int | None = None,
        user_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch the latest public economy ledger rows across users. Heavily cached."""
        limit = max(1, min(int(limit), 200))

        normalized_event = event_filter.lower().strip() if event_filter else None
        uid = int(user_id) if user_id is not None else None

        if max_profit is None and uid is None:
            # Preserve legacy key shape for existing cache/test behavior.
            cache_key = f"economy:history:public:wins:{normalized_event or 'all'}:{min_profit}:{limit}"
        else:
            cache_key = (
                "economy:history:public:wins:"
                f"{normalized_event or 'all'}:{min_profit}:{max_profit if max_profit is not None else 'none'}:"
                f"{uid if uid is not None else 'all'}:{limit}"
            )

        if self.redis and self.redis.enabled:
            try:
                cached = await self.redis.get(cache_key)
                if isinstance(cached, list):
                    hydrated: list[dict[str, Any]] = []
                    for item in cached:
                        row = dict(item) if isinstance(item, dict) else {}
                        if "block_hash" in row:
                            row = self._attach_tx_identity(row)
                        hydrated.append(row)
                    return hydrated
            except Exception:
                log.exception("get_public_wins failed")

        clauses = ["profit >= $1"]
        params: list[Any] = [min_profit]
        p_idx = 2

        if max_profit is not None:
            clauses.append(f"profit <= ${p_idx}")
            params.append(int(max_profit))
            p_idx += 1

        if uid is not None:
            clauses.append(f"user_id = ${p_idx}")
            params.append(uid)
            p_idx += 1

        if normalized_event:
            if normalized_event == "transfer":
                clauses.append(f"event_type = ANY(${p_idx}::text[])")
                params.append(["transfer_in", "transfer_out"])
                p_idx += 1
            else:
                clauses.append(f"event_type = ${p_idx}")
                params.append(normalized_event)
                p_idx += 1

        where_sql = " AND ".join(clauses)
        sql = (
            "SELECT user_id, event_type, bet_amount, payout_amount, profit, "
            "       multiplier, metadata, block_hash, created_at "
            "FROM economy_history "
            f"WHERE {where_sql} "
            "ORDER BY created_at DESC "
            f"LIMIT ${p_idx}"
        )
        params.append(limit)

        rows = await self.pg.fetch(sql, *params)

        results: list[dict[str, Any]] = []
        for r in rows:
            record = {
                "user_id": int(r["user_id"]),
                "event_type": str(r["event_type"]),
                "bet_amount": int(r["bet_amount"]),
                "payout_amount": int(r["payout_amount"]),
                "profit": int(r["profit"]),
                "multiplier": float(r["multiplier"]),
                "metadata": _metadata(r["metadata"]),
                "block_hash": str(r["block_hash"]),
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            }
            results.append(self._attach_tx_identity(record))

        if self.redis and self.redis.enabled:
            try:
                await self.redis.set(cache_key, results, ttl=15)
            except Exception:
                log.exception("get_public_wins failed")

        return results

    # -------------------------------------------------------- Public website explorer reads
    # These feeds deliberately never select user_id: they back public pages.
    @staticmethod
    def _public_block_record(row: Any) -> dict[str, Any]:
        """Shape a ledger row into the public-safe fields served to the website."""
        return {
            "id": int(row["id"]),
            "event_type": str(row["event_type"]),
            "bet_amount": int(row["bet_amount"]),
            "payout_amount": int(row["payout_amount"]),
            "profit": int(row["profit"]),
            "multiplier": float(row["multiplier"]),
            "previous_hash": str(row["previous_hash"]) if row["previous_hash"] else None,
            "block_hash": str(row["block_hash"] or ""),
            "created_at": row["created_at"].isoformat() if row["created_at"] else None,
        }

    async def get_transaction_by_code(self, tx_code: str) -> dict[str, Any] | None:
        """Resolve a single BloobChain block from its transaction code."""
        raw = str(tx_code or "").strip()
        if len(raw) != TX_CODE_LENGTH or not raw.isdigit():
            return None

        cache_key = f"economy:history:tx:{raw}"
        if self.redis and self.redis.enabled:
            try:
                cached = await self.redis.get(cache_key)
                if isinstance(cached, dict):
                    return cached
            except Exception:
                log.exception("get_transaction_by_code failed")

        row = await self.pg.fetchrow(
            """SELECT id, event_type, bet_amount, payout_amount, profit,
                      multiplier, previous_hash, block_hash, created_at
               FROM economy_history
               WHERE tx_code = $1
               LIMIT 1""",
            raw,
        )
        if not row:
            return None

        record = self._attach_tx_identity(self._public_block_record(row))
        if self.redis and self.redis.enabled:
            try:
                await self.redis.set(cache_key, record, ttl=60)
            except Exception:
                log.exception("get_transaction_by_code failed")
        return record

    async def get_explorer_feed(
        self,
        limit: int = 25,
        offset: int = 0,
        event_filter: str | None = None,
        outcome: str = "all",
    ) -> dict[str, Any]:
        """Paginated feed of every BloobChain block, newest first."""
        limit = max(1, min(int(limit), 50))
        offset = max(0, min(int(offset), 10_000))
        raw_event = (event_filter or "").lower().strip().replace(" ", "_")
        if raw_event in {"transfer", "transfer_in", "transfer_out"}:
            normalized_event: str | None = "transfer"
        else:
            normalized_event = raw_event or None
        normalized_outcome = (outcome or "all").lower().strip()

        cache_key = f"economy:explorer:feed:{normalized_outcome}:{normalized_event or 'all'}:{offset}:{limit}"
        if self.redis and self.redis.enabled:
            try:
                cached = await self.redis.get(cache_key)
                if isinstance(cached, dict):
                    return cached
            except Exception:
                log.exception("get_explorer_feed failed")

        clauses: list[str] = []
        params: list[Any] = []

        if normalized_outcome == "wins":
            clauses.append("profit > 0")
        elif normalized_outcome == "losses":
            clauses.append("profit < 0")

        if normalized_event:
            if normalized_event == "transfer":
                clauses.append(f"event_type = ANY(${len(params) + 1}::text[])")
                params.append(["transfer_in", "transfer_out"])
            else:
                clauses.append(f"event_type = ${len(params) + 1}")
                params.append(normalized_event)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        # One extra row tells the caller whether another page exists without a COUNT(*) scan.
        rows = await self.pg.fetch(
            "SELECT id, event_type, bet_amount, payout_amount, profit, "
            "       multiplier, previous_hash, block_hash, created_at "
            "FROM economy_history "
            f"{where_sql} "
            "ORDER BY created_at DESC "
            f"LIMIT ${len(params) + 1} OFFSET ${len(params) + 2}",
            *params,
            limit + 1,
            offset,
        )

        items = [self._attach_tx_identity(self._public_block_record(row)) for row in rows[:limit]]
        payload = {
            "items": items,
            "has_more": len(rows) > limit,
            "offset": offset,
            "limit": limit,
        }

        if self.redis and self.redis.enabled:
            try:
                await self.redis.set(cache_key, payload, ttl=15)
            except Exception:
                log.exception("get_explorer_feed failed")

        return payload

    async def get_explorer_event_types(self) -> list[str]:
        """Distinct event types present in the ledger, for the explorer filters."""
        cache_key = "economy:explorer:events"
        if self.redis and self.redis.enabled:
            try:
                cached = await self.redis.get(cache_key)
                if isinstance(cached, list):
                    return [str(event) for event in cached]
            except Exception:
                log.exception("get_explorer_event_types failed")

        rows = await self.pg.fetch("SELECT DISTINCT event_type FROM economy_history ORDER BY event_type")
        events = {str(row["event_type"]) for row in rows}
        if "transfer_in" in events or "transfer_out" in events:
            events.discard("transfer_in")
            events.discard("transfer_out")
            events.add("transfer")
        events.discard("")
        result = sorted(events)

        if self.redis and self.redis.enabled and result:
            try:
                await self.redis.set(cache_key, result, ttl=300)
            except Exception:
                log.exception("get_explorer_event_types failed")

        return result

    async def verify_chain(self, user_id: int, limit: int = 100) -> dict[str, Any]:
        """Verify the BloobChain integrity for a user. Returns validity report."""
        uid = int(user_id)
        rows = await self.pg.fetch(
            """SELECT id, user_id, event_type, payout_amount, profit,
                      previous_hash, block_hash, created_at
               FROM economy_history
               WHERE user_id = $1
               ORDER BY id ASC
               LIMIT $2""",
            uid,
            max(1, min(int(limit), 500)),
        )

        broken_at: int | None = None
        prev_block_hash: str | None = None

        for row in rows:
            stored_prev_hash = str(row["previous_hash"]) if row["previous_hash"] else None
            stored_block_hash = str(row["block_hash"]) if row["block_hash"] else ""

            # Verify linkage first: each row must point to the prior row's block hash.
            if stored_prev_hash != prev_block_hash:
                broken_at = int(row["id"])
                break

            timestamp = self._chain_timestamp(row["created_at"])
            expected = self._compute_block_hash(
                int(row["user_id"]),
                str(row["event_type"]),
                int(row["payout_amount"]),
                int(row["profit"]),
                timestamp,
                stored_prev_hash,
            )
            if expected != stored_block_hash:
                broken_at = int(row["id"])
                break

            prev_block_hash = stored_block_hash

        return {
            "valid": broken_at is None,
            "blocks_checked": len(rows),
            "broken_at_block": broken_at,
        }

    async def repair_user_chain(self, user_id: int, limit: int = 5_000) -> dict[str, Any]:
        """Repair a user's chain by rebuilding previous_hash/block_hash deterministically."""
        uid = int(user_id)
        max_rows = max(1, min(int(limit), 25_000))

        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                rows = await conn.fetch(
                    """SELECT id, user_id, event_type, payout_amount, profit,
                              previous_hash, block_hash, created_at
                       FROM economy_history
                       WHERE user_id = $1
                       ORDER BY id ASC
                       LIMIT $2
                       FOR UPDATE""",
                    uid,
                    max_rows,
                )

                if not rows:
                    return {
                        "checked": 0,
                        "updated": 0,
                        "first_repaired_block": None,
                    }

                updates: list[tuple[int, str | None, str]] = []
                expected_prev_hash: str | None = None

                for row in rows:
                    row_id = int(row["id"])
                    timestamp = self._chain_timestamp(row["created_at"])
                    expected_block_hash = self._compute_block_hash(
                        int(row["user_id"]),
                        str(row["event_type"]),
                        int(row["payout_amount"]),
                        int(row["profit"]),
                        timestamp,
                        expected_prev_hash,
                    )

                    current_prev_hash = str(row["previous_hash"]) if row["previous_hash"] else None
                    current_block_hash = str(row["block_hash"]) if row["block_hash"] else ""

                    if current_prev_hash != expected_prev_hash or current_block_hash != expected_block_hash:
                        updates.append((row_id, expected_prev_hash, expected_block_hash))

                    expected_prev_hash = expected_block_hash

                for row_id, prev_hash, block_hash in updates:
                    await conn.execute(
                        """UPDATE economy_history
                           SET previous_hash = $2,
                               block_hash = $3
                           WHERE id = $1""",
                        row_id,
                        prev_hash,
                        block_hash,
                    )

        # Invalidate relevant history caches for fresh reads.
        if self.redis and self.redis.enabled:
            try:
                await self.redis.delete(f"economy:history:user:{uid}")
                await self.redis.delete("economy:history:public:wins")
            except Exception:
                log.exception("repair_user_chain failed")

        return {
            "checked": len(rows),
            "updated": len(updates),
            "first_repaired_block": updates[0][0] if updates else None,
        }
