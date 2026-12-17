"""Inventory model for managing user items across Bloob and Adored."""

from __future__ import annotations

import logging
import time
from datetime import datetime

log = logging.getLogger("bloob.database.inventory")


class InventoryModel:
    """Manages persistent user item inventory."""

    def __init__(self, bot):
        self.bot = bot

    @property
    def pg(self):
        return self.bot.pg

    @property
    def redis(self):
        return getattr(self.bot, "redis", None)

    async def ensure(self, user_id: int) -> None:
        """Ensure system_users + users parent rows via the shared user model."""
        if not self.pg:
            return
        await self.bot.usersdb.ensure(str(int(user_id)))

    async def get_inventory(self, user_id: int) -> dict[str, int]:
        """Fetch all owned items and their quantities for a user."""
        if not self.pg:
            return {}
        uid = int(user_id)
        rows = await self.pg.fetch(
            "SELECT item_id, quantity FROM user_economy_items WHERE user_id = $1 AND quantity > 0",
            uid,
        )
        if not rows:
            return {}
        inv: dict[str, int] = {}
        for r in rows:
            raw_id = r["item_id"].lower().strip()
            inv[raw_id] = inv.get(raw_id, 0) + int(r["quantity"])
        return inv

    async def get_item_count(self, user_id: int, item_id: str) -> int:
        """Get the quantity of a specific item owned by a user."""
        if not self.pg:
            return 0
        uid = int(user_id)
        clean = item_id.lower().strip()
        val = await self.pg.fetchval(
            "SELECT quantity FROM user_economy_items WHERE user_id = $1 AND item_id = $2",
            uid,
            clean,
        )
        return int(val) if val is not None and val > 0 else 0

    async def add_item(self, user_id: int, item_id: str, quantity: int = 1) -> int:
        """Add quantity of an item to user's inventory. Returns new total quantity."""
        if not self.pg or quantity <= 0:
            return 0
        uid = int(user_id)
        clean = item_id.lower().strip()
        await self.ensure(uid)

        new_qty = await self.pg.fetchval(
            """INSERT INTO user_economy_items (user_id, item_id, quantity, updated_at)
               VALUES ($1, $2, $3, NOW())
               ON CONFLICT (user_id, item_id) DO UPDATE SET
                   quantity = user_economy_items.quantity + EXCLUDED.quantity,
                   updated_at = NOW()
               RETURNING quantity""",
            uid,
            clean,
            int(quantity),
        )
        return int(new_qty or 0)

    async def remove_item(self, user_id: int, item_id: str, quantity: int = 1) -> bool:
        """Safely deduct an item from user's inventory. Returns True if successfully deducted."""
        if not self.pg or quantity <= 0:
            return False
        uid = int(user_id)
        clean = item_id.lower().strip()

        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """SELECT item_id, quantity
                       FROM user_economy_items
                       WHERE user_id = $1 AND item_id = $2 AND quantity > 0
                       FOR UPDATE""",
                    uid,
                    clean,
                )
                if not row:
                    return False

                cur_qty = int(row["quantity"])
                if cur_qty < quantity:
                    return False

                rem = cur_qty - quantity
                if rem > 0:
                    await conn.execute(
                        "UPDATE user_economy_items SET quantity = $1, updated_at = NOW() WHERE user_id = $2 AND item_id = $3",
                        rem,
                        uid,
                        clean,
                    )
                else:
                    await conn.execute(
                        "DELETE FROM user_economy_items WHERE user_id = $1 AND item_id = $2",
                        uid,
                        clean,
                    )
                return True

    # =========================================================================
    # Active Buffs & Effects (padlock, landmine, fake_id, robber_mask)
    # =========================================================================

    async def activate_buff(
        self,
        user_id: int | str,
        buff_type: str,
        duration_seconds: int,
        target_id: int | str | None = None,
    ) -> datetime | None:
        """Activate or extend a timed buff for a user. Returns new expiration datetime."""
        if not self.pg or duration_seconds <= 0:
            return None
        uid = int(user_id)
        b_type = buff_type.lower().strip()
        t_id = int(target_id) if target_id else None
        await self.ensure(uid)

        row = await self.pg.fetchrow(
            """INSERT INTO user_active_buffs (user_id, buff_type, expires_at, target_id, created_at)
               VALUES ($1, $2, NOW() + ($3 || ' seconds')::interval, $4, NOW())
               ON CONFLICT (user_id, buff_type) DO UPDATE SET
                   expires_at = GREATEST(user_active_buffs.expires_at, NOW()) + ($3 || ' seconds')::interval,
                   target_id = COALESCE($4, user_active_buffs.target_id)
               RETURNING expires_at""",
            uid,
            b_type,
            str(duration_seconds),
            t_id,
        )
        if not row:
            return None

        exp = row["expires_at"]
        if self.redis and self.redis.enabled:
            try:
                ttl = max(1, int(exp.timestamp() - time.time()))
                await self.redis.set(f"buff:{b_type}:{uid}", "1", ttl=ttl)
            except Exception:
                log.exception("activate_buff failed")
        return exp

    async def has_active_buff(self, user_id: int | str, buff_type: str) -> bool:
        """Fast check whether a user currently has an active, non-expired buff."""
        uid = int(user_id)
        b_type = buff_type.lower().strip()

        if self.redis and self.redis.enabled:
            try:
                cached = await self.redis.get(f"buff:{b_type}:{uid}")
                if cached is not None:
                    return str(cached) in ("1", "true")
            except Exception:
                log.exception("has_active_buff failed")

        if not self.pg:
            return False

        row = await self.pg.fetchrow(
            """SELECT expires_at FROM user_active_buffs
               WHERE user_id = $1 AND buff_type = $2""",
            uid,
            b_type,
        )
        if not row:
            if self.redis and self.redis.enabled:
                try:
                    await self.redis.set(f"buff:{b_type}:{uid}", "0", ttl=60)
                except Exception:
                    log.exception("has_active_buff failed")
            return False

        exp = row["expires_at"]
        if exp and exp.timestamp() <= time.time():
            await self.remove_buff(uid, b_type)
            if self.redis and self.redis.enabled:
                try:
                    await self.redis.set(f"buff:{b_type}:{uid}", "0", ttl=60)
                except Exception:
                    log.exception("has_active_buff failed")
            return False

        if self.redis and self.redis.enabled:
            try:
                ttl = max(1, int(exp.timestamp() - time.time()))
                await self.redis.set(f"buff:{b_type}:{uid}", "1", ttl=ttl)
            except Exception:
                log.exception("has_active_buff failed")
        return True

    async def remove_buff(self, user_id: int | str, buff_type: str) -> bool:
        """Remove an active buff from a user."""
        if not self.pg:
            return False
        uid = int(user_id)
        b_type = buff_type.lower().strip()

        res = await self.pg.execute(
            "DELETE FROM user_active_buffs WHERE user_id = $1 AND buff_type = $2",
            uid,
            b_type,
        )
        if self.redis and self.redis.enabled:
            try:
                await self.redis.delete(f"buff:{b_type}:{uid}")
            except Exception:
                log.exception("remove_buff failed")
        return res != "DELETE 0"
