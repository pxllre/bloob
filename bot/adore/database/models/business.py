"""Business model for commercial enterprise management, passive revenue, upgrades, partners, and tasks."""

from __future__ import annotations

import logging
import math
from datetime import UTC, datetime, timedelta
from typing import Any

log = logging.getLogger("bloob.database.business")


LICENSE_COST = 1_000_000
RENAME_COST = 50_000
MAX_PARTNERS = 3
MAX_PARTNER_CUT_TOTAL = 40
DEFAULT_NEW_PARTNER_CUT = 10
MAX_UNCOLLECTED_HOURS = 1

MIN_COLLECT_HOURS = 1
WORK_COOLDOWN_SECONDS = 2400  # 40 minutes

# Business level: one global level per user, earned by gambling and playing business.
# Going from level L to L+1 takes 50 + 5 * (L-1)^2 XP (see business_level_xp_needed).
# At 10 XP a bet: level 2 after 5 bets, 3 after ~11, 4 after ~18, 5 after ~27, 10 after ~147.
XP_SHIFT_PASS = 30
XP_SHIFT_PARTIAL = 15
XP_CLAIM = 10
XP_GAMBLE = 10  # every coinflip, slots, dice, blackjack or mines bet


MAX_LEVEL_WAGE_BONUS = 25  # percent


def business_level_wage_bonus(level: int) -> int:
    """Shift wage bonus in percent: +1% per level above 1, capped."""
    return max(0, min(MAX_LEVEL_WAGE_BONUS, int(level) - 1))


def business_level_xp_needed(level: int) -> int:
    """XP needed to go from ``level`` to the next one."""
    return 50 + 5 * (max(1, int(level)) - 1) ** 2


def business_level_from_xp(xp: int) -> tuple[int, int, int]:
    """Return (level, xp into this level, xp needed for the next level)."""
    xp = max(0, int(xp))
    level = 1
    need = business_level_xp_needed(level)
    while xp >= need:
        xp -= need
        level += 1
        need = business_level_xp_needed(level)
    return level, xp, need


BUSINESS_TIERS: dict[str, dict[str, Any]] = {
    "lemonade": {
        "key": "lemonade",
        "name": "Lemonade Stand",
        "aliases": ("lemonade", "lemonade stand", "stand", "tier1", "1"),
        "cost": 250_000,
        "base_rate": 12_000,
        "rates": {1: 12_000, 2: 15_000, 3: 19_000, 4: 23_000, 5: 28_000},
        "upgrades": {1: 10_000, 2: 25_000, 3: 50_000, 4: 100_000},
        "emote": "<:lemonade:1578342472235491380>",
    },
    "food_truck": {
        "key": "food_truck",
        "name": "Food Truck",
        "aliases": ("food_truck", "food truck", "truck", "tier2", "2"),
        "cost": 1_250_000,
        "base_rate": 24_000,
        "rates": {1: 24_000, 2: 30_000, 3: 38_000, 4: 46_000, 5: 55_000},
        "upgrades": {1: 50_000, 2: 125_000, 3: 250_000, 4: 500_000},
        "emote": "<:food_truck:1578342474995208242>",
    },
    "retail": {
        "key": "retail",
        "name": "Retail Store",
        "aliases": ("retail", "retail store", "store", "shop", "tier3", "3"),
        "cost": 5_000_000,
        "base_rate": 64_000,
        "rates": {1: 64_000, 2: 80_000, 3: 100_000, 4: 120_000, 5: 145_000},
        "upgrades": {1: 250_000, 2: 625_000, 3: 1_250_000, 4: 2_500_000},
        "emote": "<:retail_store:1578342478585659483>",
    },
    "startup": {
        "key": "startup",
        "name": "Tech Startup",
        "aliases": ("startup", "tech startup", "tech", "tier4", "4"),
        "cost": 25_000_000,
        "base_rate": 250_000,
        "rates": {1: 250_000, 2: 315_000, 3: 395_000, 4: 475_000, 5: 570_000},
        "upgrades": {1: 1_250_000, 2: 3_125_000, 3: 6_250_000, 4: 12_500_000},
        "emote": "<:tech_startup:1578342484457693354>",
    },
    "corporation": {
        "key": "corporation",
        "name": "Corporation",
        "aliases": ("corporation", "corp", "company", "tier5", "5"),
        "cost": 125_000_000,
        "base_rate": 1_200_000,
        "rates": {1: 1_200_000, 2: 1_500_000, 3: 1_800_000, 4: 2_100_000, 5: 2_400_000},
        "upgrades": {1: 6_000_000, 2: 15_000_000, 3: 30_000_000, 4: 60_000_000},
        "emote": "<:office:1578342487347560511>",
    },
}

TIER_TO_STORE_ITEM: dict[str, str] = {
    "lemonade": "lemonade_stand",
    "food_truck": "food_truck",
    "retail": "retail_store",
    "startup": "tech_startup",
    "corporation": "corporation",
}

TASKS: list[dict[str, Any]] = [
    {
        "id": "open_for_business",
        "name": "Open for business",
        "description": "Purchase any business tier",
        "reward": 25_000,
    },
    {
        "id": "first_paycheck",
        "name": "First paycheck",
        "description": "Collect business revenue for the first time",
        "reward": 25_000,
    },
    {
        "id": "growing",
        "name": "Growing (L2)",
        "description": "Upgrade your business to Level 2 or higher",
        "reward": 50_000,
    },
    {
        "id": "maxed_out",
        "name": "Maxed out (L5)",
        "description": "Upgrade your business to Level 5",
        "reward": 250_000,
    },
    {
        "id": "team_player",
        "name": "Team player",
        "description": "Recruit your first partner (or join as partner)",
        "reward": 50_000,
    },
    {
        "id": "tycoon",
        "name": "Tycoon",
        "description": "Own a Corporation tier business",
        "reward": 1_250_000,
    },
    {
        "id": "merchant",
        "name": "Merchant",
        "description": "Accumulate 5,000,000 coins in lifetime revenue",
        "reward": 500_000,
    },
    {
        "id": "empire",
        "name": "Empire",
        "description": "Accumulate 50,000,000 coins in lifetime revenue",
        "reward": 2_500_000,
    },
]


def resolve_tier(query: str) -> dict[str, Any] | None:
    """Resolve a tier query into its business tier dictionary."""
    if not query:
        return None
    q = query.lower().strip()
    for key, data in BUSINESS_TIERS.items():
        if q == key or q == data["name"].lower() or q in data.get("aliases", ()):
            return data
    return None


class BusinessModel:
    """PostgreSQL data access layer for Bloob's Business System."""

    def __init__(self, bot: Any):
        self.bot = bot

    @property
    def pg(self):
        return self.bot.pg

    async def ensure(self, user_id: int | str) -> None:
        await self.bot.usersdb.ensure(user_id)
        await self.bot.economydb.ensure(int(user_id))

    async def _invalidate_economy_cache(self, *user_ids: int | str) -> None:
        """Invalidate Redis economy cache for recipient users."""
        if self.bot.economydb:
            try:
                if hasattr(self.bot.economydb, "invalidate_cache"):
                    await self.bot.economydb.invalidate_cache(*user_ids)
                elif hasattr(self.bot.economydb, "_invalidate_cache"):
                    for uid in user_ids:
                        if uid is not None:
                            await self.bot.economydb._invalidate_cache(int(uid))
            except Exception:
                log.exception("_invalidate_economy_cache failed")

    # =========================================================================
    # Licenses
    # =========================================================================
    async def has_license(self, user_id: int | str) -> bool:
        """Check if a user owns a business license."""
        uid = int(user_id)
        val = await self.pg.fetchval(
            "SELECT 1 FROM user_business_licenses WHERE user_id = $1",
            uid,
        )
        return bool(val)

    async def buy_license(self, user_id: int | str, cost: int | None = None) -> dict[str, Any]:
        """Buy a permanent business license in a single atomic transaction.

        cost defaults to LICENSE_COST. The dynamic store passes its fixed
        day-1 dynamic price here; all other callers keep the old price.
        """
        uid = int(user_id)
        cost = int(cost) if cost is not None else LICENSE_COST
        await self.ensure(uid)

        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                # Lock user economy row to serialize concurrent purchase attempts
                econ = await conn.fetchrow(
                    """SELECT wallet
                       FROM user_gambling_economy
                       WHERE user_id = $1
                       FOR UPDATE""",
                    uid,
                )
                if not econ:
                    return {"success": False, "error": "not_found"}

                # Check if user already owns a license under exclusive lock
                val = await conn.fetchval(
                    "SELECT 1 FROM user_business_licenses WHERE user_id = $1",
                    uid,
                )
                if val:
                    return {"success": False, "error": "already_licensed"}

                wallet = int(econ["wallet"])
                if wallet < cost:
                    return {
                        "success": False,
                        "error": "insufficient_wallet",
                        "wallet": wallet,
                        "needed": cost,
                    }

                new_wallet = wallet - cost
                await conn.execute(
                    """UPDATE user_gambling_economy
                       SET wallet = $1, updated_at = NOW()
                       WHERE user_id = $2""",
                    new_wallet,
                    uid,
                )

                await conn.execute(
                    """INSERT INTO user_business_licenses (user_id, created_at)
                       VALUES ($1, NOW())
                       ON CONFLICT (user_id) DO NOTHING""",
                    uid,
                )

        await self._invalidate_economy_cache(uid)
        log.info(
            "[BUSINESS] User %d purchased business license for %d coins (wallet: %d -> %d)",
            uid,
            cost,
            wallet,
            new_wallet,
        )
        return {"success": True, "cost": cost, "wallet": new_wallet}

    # =========================================================================
    # Business Lookups
    # =========================================================================
    async def get_user_business(self, user_id: int | str) -> dict[str, Any] | None:
        """Fetch the business where the user is either the owner or a partner.

        Returns a rich dictionary containing business fields, role ('owner' or 'partner'),
        partner cut (if partner), all partners list, revenue calculation, and streak details.
        """
        uid = int(user_id)

        # 1. Check if user is owner
        row = await self.pg.fetchrow(
            """SELECT * FROM businesses WHERE owner_id = $1""",
            uid,
        )
        role = "owner"
        partner_cut = 0

        # 2. If not owner, check if user is partner
        if not row:
            p_row = await self.pg.fetchrow(
                """SELECT b.*, p.cut_percent AS my_cut
                   FROM business_partners p
                   JOIN businesses b ON b.id = p.business_id
                   WHERE p.user_id = $1""",
                uid,
            )
            if not p_row:
                return None
            row = p_row
            role = "partner"
            partner_cut = int(p_row["my_cut"])

        biz_data = dict(row)
        biz_id = int(biz_data["id"])

        # 3. Fetch all partners for this business
        partners_rows = await self.pg.fetch(
            """SELECT user_id, cut_percent, joined_at
               FROM business_partners
               WHERE business_id = $1
               ORDER BY joined_at ASC""",
            biz_id,
        )
        partners = [dict(r) for r in partners_rows]

        tier_key = biz_data["tier"]
        tier_info = BUSINESS_TIERS.get(tier_key, BUSINESS_TIERS["lemonade"])
        level = int(biz_data["level"])
        base_rate = tier_info["rates"].get(level, tier_info["base_rate"])

        # 4. Streak calculation
        now = datetime.now(UTC)
        today = now.date()
        streak_days = int(biz_data.get("streak_days") or 0)
        last_streak = biz_data.get("last_streak_date")

        if last_streak is not None:
            diff_days = (today - last_streak).days
            if diff_days > 1:
                # Missed a day -> reset streak to 0 until next collection
                streak_days = 0

        streak_bonus_pct = min(14, streak_days * 2)
        effective_hourly_rate = math.ceil(base_rate * (1.0 + (streak_bonus_pct / 100.0)))

        # 5. Income calculation (hard-capped at MAX_UNCOLLECTED_HOURS)
        last_col = biz_data["last_collected_at"]
        if last_col.tzinfo is None:
            last_col = last_col.replace(tzinfo=UTC)

        elapsed_seconds = max(0.0, (now - last_col).total_seconds())
        hours_elapsed = elapsed_seconds / 3600.0
        accrued_hours = min(MAX_UNCOLLECTED_HOURS, int(elapsed_seconds // 3600))
        accumulated_coins = accrued_hours * effective_hourly_rate

        is_capped = hours_elapsed >= float(MAX_UNCOLLECTED_HOURS)
        remaining_to_cap_seconds = max(0.0, (MAX_UNCOLLECTED_HOURS * 3600) - elapsed_seconds)
        seconds_to_next_tick = max(0.0, 3600 - (elapsed_seconds % 3600)) if not is_capped else 0.0

        partner_cut_sum = sum(int(p["cut_percent"]) for p in partners)
        owner_cut = max(60, 100 - partner_cut_sum)

        return {
            **biz_data,
            "role": role,
            "my_cut": partner_cut if role == "partner" else owner_cut,
            "tier_info": tier_info,
            "base_rate": base_rate,
            "effective_hourly_rate": effective_hourly_rate,
            "streak_days": streak_days,
            "streak_bonus_pct": streak_bonus_pct,
            "accrued_hours": accrued_hours,
            "accumulated_coins": accumulated_coins,
            "is_capped": is_capped,
            "remaining_to_cap_seconds": remaining_to_cap_seconds,
            "seconds_to_next_tick": seconds_to_next_tick,
            "partners": partners,
            "partner_cut_sum": partner_cut_sum,
            "owner_cut": owner_cut,
            "can_collect": accrued_hours >= MIN_COLLECT_HOURS,
            "collect_hours_needed": MIN_COLLECT_HOURS,
            "seconds_to_collect": max(0.0, (MIN_COLLECT_HOURS * 3600) - elapsed_seconds)
            if accrued_hours < MIN_COLLECT_HOURS
            else 0.0,
        }

    # =========================================================================
    # Buy Business
    # =========================================================================
    async def create_business(
        self,
        user_id: int | str,
        tier_key: str,
        name: str | None = None,
        cost: int | None = None,
    ) -> dict[str, Any]:
        """Purchase a business tier in a single atomic transaction. Requires license and no active business."""
        uid = int(user_id)
        await self.ensure(uid)

        tier_info = BUSINESS_TIERS.get(tier_key)
        if not tier_info:
            return {"success": False, "error": "invalid_tier"}

        clean_name = None
        has_custom = False
        if name:
            candidate = " ".join(name.strip().strip("\"'").split())
            if candidate:
                if len(candidate) > 32:
                    return {"success": False, "error": "name_too_long"}
                clean_name = candidate
                has_custom = True

        business_name = clean_name or tier_info["name"]
        # cost defaults to the tier cost. The dynamic store passes its fixed
        # day-1 dynamic price here; all other callers keep the old price.
        cost = int(cost) if cost is not None else tier_info["cost"]

        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                # Lock user economy row to serialize concurrent business purchases for this user
                econ = await conn.fetchrow(
                    """SELECT wallet
                       FROM user_gambling_economy
                       WHERE user_id = $1
                       FOR UPDATE""",
                    uid,
                )
                if not econ:
                    return {"success": False, "error": "not_found"}

                # Verify license under lock
                has_lic = await conn.fetchval(
                    "SELECT 1 FROM user_business_licenses WHERE user_id = $1",
                    uid,
                )
                if not has_lic:
                    return {"success": False, "error": "no_license"}

                # Check if already owner
                owned = await conn.fetchrow(
                    "SELECT * FROM businesses WHERE owner_id = $1",
                    uid,
                )
                if owned:
                    return {
                        "success": False,
                        "error": "already_has_business",
                        "role": "owner",
                        "business": dict(owned),
                    }

                # Check if already partner
                partnered = await conn.fetchrow(
                    """SELECT b.* FROM business_partners p
                       JOIN businesses b ON b.id = p.business_id
                       WHERE p.user_id = $1""",
                    uid,
                )
                if partnered:
                    return {
                        "success": False,
                        "error": "already_has_business",
                        "role": "partner",
                        "business": dict(partnered),
                    }

                wallet = int(econ["wallet"])
                if wallet < cost:
                    return {
                        "success": False,
                        "error": "insufficient_wallet",
                        "wallet": wallet,
                        "needed": cost,
                    }

                new_wallet = wallet - cost
                await conn.execute(
                    """UPDATE user_gambling_economy
                       SET wallet = $1, updated_at = NOW()
                       WHERE user_id = $2""",
                    new_wallet,
                    uid,
                )

                row = await conn.fetchrow(
                    """INSERT INTO businesses (
                           owner_id, name, has_custom_name, tier, level, total_invested,
                           last_collected_at, lifetime_earnings, streak_days, last_streak_date, created_at
                       )
                       VALUES ($1, $2, $3, $4, 1, $5, NOW(), 0, 0, NULL, NOW())
                       RETURNING *""",
                    uid,
                    business_name,
                    has_custom,
                    tier_info["key"],
                    cost,
                )

        await self._invalidate_economy_cache(uid)
        log.info(
            "[BUSINESS] User %d established business '%s' (%s) for %d coins (wallet: %d -> %d)",
            uid,
            business_name,
            tier_info["key"],
            cost,
            wallet,
            new_wallet,
        )
        return {
            "success": True,
            "business": dict(row),
            "tier_info": tier_info,
            "cost": cost,
            "wallet": new_wallet,
        }

    # =========================================================================
    # Upgrade Business
    # =========================================================================
    async def upgrade_business(self, business_id: int, user_id: int | str) -> dict[str, Any]:
        """Upgrade a business to the next level (up to L5) in a single atomic transaction. Only owner can upgrade."""
        uid = int(user_id)
        await self.ensure(uid)

        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                # Lock order: businesses row first, then the wallet row, the same order as
                # rename/collect/sell so two of them can't deadlock on each other.
                biz = await conn.fetchrow(
                    """SELECT * FROM businesses WHERE id = $1 FOR UPDATE""",
                    business_id,
                )
                if not biz:
                    return {"success": False, "error": "no_business"}
                if int(biz["owner_id"]) != uid:
                    return {"success": False, "error": "not_owner"}

                econ = await conn.fetchrow(
                    """SELECT wallet
                       FROM user_gambling_economy
                       WHERE user_id = $1
                       FOR UPDATE""",
                    uid,
                )
                if not econ:
                    return {"success": False, "error": "not_found"}

                cur_level = int(biz["level"])
                if cur_level >= 5:
                    return {"success": False, "error": "already_max_level"}

                tier_key = biz["tier"]
                tier_info = BUSINESS_TIERS.get(tier_key, BUSINESS_TIERS["lemonade"])
                upgrade_cost = tier_info["upgrades"].get(cur_level)
                if upgrade_cost is None:
                    return {"success": False, "error": "already_max_level"}

                wallet = int(econ["wallet"])
                if wallet < upgrade_cost:
                    return {
                        "success": False,
                        "error": "insufficient_wallet",
                        "wallet": wallet,
                        "needed": upgrade_cost,
                        "level": cur_level,
                        "next_level": cur_level + 1,
                    }

                new_level = cur_level + 1
                new_wallet = wallet - upgrade_cost
                await conn.execute(
                    """UPDATE user_gambling_economy
                       SET wallet = $1, updated_at = NOW()
                       WHERE user_id = $2""",
                    new_wallet,
                    uid,
                )
                await conn.execute(
                    """UPDATE businesses
                       SET level = $1, total_invested = total_invested + $2
                       WHERE id = $3""",
                    new_level,
                    upgrade_cost,
                    business_id,
                )

        await self._invalidate_economy_cache(uid)
        new_rate = tier_info["rates"].get(new_level, tier_info["base_rate"])
        log.info(
            "[BUSINESS] User %d upgraded business %d to Level %d for %d coins (wallet: %d -> %d)",
            uid,
            business_id,
            new_level,
            upgrade_cost,
            wallet,
            new_wallet,
        )
        return {
            "success": True,
            "old_level": cur_level,
            "new_level": new_level,
            "cost": upgrade_cost,
            "new_rate": new_rate,
            "wallet": new_wallet,
        }

    # =========================================================================
    # Rename Business
    # =========================================================================
    async def rename_business(self, business_id: int, user_id: int | str, new_name: str) -> dict[str, Any]:
        """Rename business in a single atomic transaction. Owner only, max 32 chars. First rename is free, then 50k."""
        uid = int(user_id)
        await self.ensure(uid)

        clean_name = " ".join(new_name.strip().strip("\"'").split())
        if not clean_name:
            return {"success": False, "error": "empty_name"}
        if len(clean_name) < 2:
            return {"success": False, "error": "name_too_short"}
        if len(clean_name) > 32:
            return {"success": False, "error": "name_too_long"}

        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                biz = await conn.fetchrow(
                    """SELECT * FROM businesses WHERE id = $1 FOR UPDATE""",
                    business_id,
                )
                if not biz:
                    return {"success": False, "error": "no_business"}
                if int(biz["owner_id"]) != uid:
                    return {"success": False, "error": "not_owner"}
                if clean_name == biz["name"]:
                    return {"success": False, "error": "same_name", "name": clean_name}

                has_custom = bool(biz["has_custom_name"])
                cost = RENAME_COST if has_custom else 0

                if cost > 0:
                    econ = await conn.fetchrow(
                        """SELECT wallet
                           FROM user_gambling_economy
                           WHERE user_id = $1
                           FOR UPDATE""",
                        uid,
                    )
                    wallet = int(econ["wallet"]) if econ else 0
                    if wallet < cost:
                        return {
                            "success": False,
                            "error": "insufficient_wallet",
                            "wallet": wallet,
                            "needed": cost,
                        }
                    new_wallet = wallet - cost
                    await conn.execute(
                        """UPDATE user_gambling_economy
                           SET wallet = $1, updated_at = NOW()
                           WHERE user_id = $2""",
                        new_wallet,
                        uid,
                    )

                await conn.execute(
                    """UPDATE businesses
                       SET name = $1, has_custom_name = TRUE
                       WHERE id = $2""",
                    clean_name,
                    business_id,
                )

        if cost > 0:
            await self._invalidate_economy_cache(uid)
            log.info(
                "[BUSINESS] User %d renamed business %d to '%s' for %d coins",
                uid,
                business_id,
                clean_name,
                cost,
            )
        else:
            log.info(
                "[BUSINESS] User %d renamed business %d to '%s' (free)",
                uid,
                business_id,
                clean_name,
            )

        return {"success": True, "name": clean_name, "cost": cost, "first_free": not has_custom}

    # =========================================================================
    # Collect Revenue
    # =========================================================================
    async def collect_revenue(self, business_id: int, user_id: int | str) -> dict[str, Any]:
        """Collect uncollected revenue and split to owner and all partners' wallets."""
        uid = int(user_id)
        await self.ensure(uid)

        now = datetime.now(UTC)
        today = now.date()

        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                biz = await conn.fetchrow(
                    """SELECT * FROM businesses WHERE id = $1 FOR UPDATE""",
                    business_id,
                )
                if not biz:
                    return {"success": False, "error": "no_business"}

                owner_id = int(biz["owner_id"])
                partners = await conn.fetch(
                    """SELECT user_id, cut_percent FROM business_partners WHERE business_id = $1""",
                    business_id,
                )
                partner_map = {int(p["user_id"]): int(p["cut_percent"]) for p in partners}

                if uid != owner_id and uid not in partner_map:
                    return {"success": False, "error": "not_authorized"}

                last_col = biz["last_collected_at"]
                if last_col.tzinfo is None:
                    last_col = last_col.replace(tzinfo=UTC)

                elapsed_seconds = max(0.0, (now - last_col).total_seconds())
                hours_accrued = min(MAX_UNCOLLECTED_HOURS, int(elapsed_seconds // 3600))

                if hours_accrued < MIN_COLLECT_HOURS:
                    needed_seconds = (MIN_COLLECT_HOURS * 3600) - elapsed_seconds
                    hours_left = max(0, int(needed_seconds // 3600))
                    mins_left = max(1, int(math.ceil((needed_seconds % 3600) / 60)))
                    return {
                        "success": False,
                        "error": "too_early",
                        "hours_accrued": hours_accrued,
                        "hours_needed": MIN_COLLECT_HOURS,
                        "hours_left": hours_left,
                        "mins_left": mins_left,
                        "seconds_left": int(needed_seconds),
                    }

                # Calculate streak
                streak_days = int(biz["streak_days"] or 0)
                last_streak = biz["last_streak_date"]

                if last_streak is None:
                    streak_days = 1
                else:
                    diff_days = (today - last_streak).days
                    if diff_days == 1:
                        streak_days = min(7, streak_days + 1)
                    elif diff_days > 1:
                        streak_days = 1
                    # If diff_days == 0, keep same streak

                streak_bonus_pct = min(14, streak_days * 2)
                tier_info = BUSINESS_TIERS.get(biz["tier"], BUSINESS_TIERS["lemonade"])
                level = int(biz["level"])
                base_rate = tier_info["rates"].get(level, tier_info["base_rate"])
                effective_rate = math.ceil(base_rate * (1.0 + (streak_bonus_pct / 100.0)))

                total_earnings = hours_accrued * effective_rate

                # Split payouts
                partner_cuts_sum = sum(partner_map.values())
                owner_cut_pct = max(60, 100 - partner_cuts_sum)

                distribution: list[dict[str, Any]] = []

                # Partner disbursements
                partner_total_payout = 0
                for p_uid, p_cut in partner_map.items():
                    p_payout = (total_earnings * p_cut) // 100
                    partner_total_payout += p_payout
                    await conn.execute(
                        """UPDATE user_gambling_economy SET wallet = wallet + $2, updated_at = NOW() WHERE user_id = $1""",
                        p_uid,
                        p_payout,
                    )
                    distribution.append(
                        {
                            "user_id": p_uid,
                            "role": "partner",
                            "cut_percent": p_cut,
                            "amount": p_payout,
                        }
                    )

                # Owner gets the remainder
                owner_payout = total_earnings - partner_total_payout
                await conn.execute(
                    """UPDATE user_gambling_economy SET wallet = wallet + $2, updated_at = NOW() WHERE user_id = $1""",
                    owner_id,
                    owner_payout,
                )
                distribution.insert(
                    0,
                    {
                        "user_id": owner_id,
                        "role": "owner",
                        "cut_percent": owner_cut_pct,
                        "amount": owner_payout,
                    },
                )

                # Advance last_collected_at by collected hours (capped at MAX_UNCOLLECTED_HOURS)
                if elapsed_seconds >= (MAX_UNCOLLECTED_HOURS * 3600):
                    new_last_collected = now
                else:
                    new_last_collected = last_col + timedelta(hours=hours_accrued)

                new_lifetime = int(biz["lifetime_earnings"]) + total_earnings

                await conn.execute(
                    """UPDATE businesses
                       SET last_collected_at = $1,
                           lifetime_earnings = $2,
                           streak_days = $3,
                           last_streak_date = $4
                       WHERE id = $5""",
                    new_last_collected,
                    new_lifetime,
                    streak_days,
                    today,
                    business_id,
                )

        # Invalidate economy cache for owner and all partners who received payouts
        await self._invalidate_economy_cache(*(d["user_id"] for d in distribution))

        return {
            "success": True,
            "total_earnings": total_earnings,
            "hours_collected": hours_accrued,
            "effective_rate": effective_rate,
            "streak_days": streak_days,
            "streak_bonus_pct": streak_bonus_pct,
            "distribution": distribution,
            "lifetime_earnings": new_lifetime,
        }

    # =========================================================================
    # Partners Management
    # =========================================================================
    async def can_invite_partner(self, business_id: int, owner_id: int | str, target_id: int | str) -> dict[str, Any]:
        """Check if an owner can invite a specific target as partner."""
        oid = int(owner_id)
        tid = int(target_id)

        if oid == tid:
            return {"allowed": False, "error": "cannot_invite_self"}

        biz = await self.get_user_business(oid)
        if not biz or biz["role"] != "owner" or biz["id"] != business_id:
            return {"allowed": False, "error": "not_owner"}

        if len(biz["partners"]) >= MAX_PARTNERS:
            return {"allowed": False, "error": "max_partners_reached"}

        if not await self.has_license(tid):
            return {"allowed": False, "error": "target_no_license"}

        target_biz = await self.get_user_business(tid)
        if target_biz:
            return {"allowed": False, "error": "target_already_has_business"}

        current_cut_sum = sum(p["cut_percent"] for p in biz["partners"])
        if current_cut_sum + DEFAULT_NEW_PARTNER_CUT > MAX_PARTNER_CUT_TOTAL:
            return {
                "allowed": False,
                "error": "insufficient_cut_headroom",
                "current_cut_sum": current_cut_sum,
            }

        return {"allowed": True, "cut": DEFAULT_NEW_PARTNER_CUT}

    async def add_partner(self, business_id: int, target_id: int | str, cut_percent: int = 10) -> bool:
        """Add partner with starting cut percent."""
        tid = int(target_id)
        await self.ensure(tid)
        res = await self.pg.execute(
            """INSERT INTO business_partners (business_id, user_id, cut_percent, joined_at)
               VALUES ($1, $2, $3, NOW())
               ON CONFLICT (user_id) DO NOTHING""",
            business_id,
            tid,
            cut_percent,
        )
        return "INSERT 0 1" in str(res)

    async def set_partner_cut(
        self,
        business_id: int,
        arg2: int | str,
        arg3: int | str,
        arg4: int | str | None = None,
    ) -> dict[str, Any]:
        """Owner sets a partner's cut percentage (all partner cuts combined <= 40%).
        Supports both signatures:
          set_partner_cut(business_id, target_id, new_cut)
          set_partner_cut(business_id, owner_id, target_id, new_cut)
        """
        if arg4 is not None:
            owner_id: int | None = int(arg2)
            tid = int(arg3)
            new_cut = int(arg4)
        else:
            owner_id = None
            tid = int(arg2)
            new_cut = int(arg3)

        if owner_id is not None:
            biz = await self.get_user_business(owner_id)
            if not biz or biz["role"] != "owner" or biz["id"] != business_id:
                return {"success": False, "error": "not_owner"}
        else:
            row = await self.pg.fetchrow("SELECT owner_id FROM businesses WHERE id = $1", business_id)
            if not row:
                return {"success": False, "error": "not_found"}
            biz = await self.get_user_business(row["owner_id"])
            if not biz:
                return {"success": False, "error": "not_found"}

        if new_cut < 1 or new_cut > MAX_PARTNER_CUT_TOTAL:
            return {"success": False, "error": "invalid_cut", "max": MAX_PARTNER_CUT_TOTAL}

        partner = next((p for p in biz["partners"] if p["user_id"] == tid), None)
        if not partner:
            return {"success": False, "error": "not_a_partner"}

        other_cuts = sum(p["cut_percent"] for p in biz["partners"] if p["user_id"] != tid)
        if other_cuts + new_cut > MAX_PARTNER_CUT_TOTAL:
            return {
                "success": False,
                "error": "exceeds_max_split",
                "other_cuts": other_cuts,
                "current_total": other_cuts + new_cut,
                "max_possible": MAX_PARTNER_CUT_TOTAL - other_cuts,
            }

        await self.pg.execute(
            """UPDATE business_partners SET cut_percent = $1 WHERE business_id = $2 AND user_id = $3""",
            new_cut,
            business_id,
            tid,
        )

        owner_remainder = 100 - (other_cuts + new_cut)
        return {
            "success": True,
            "target_id": tid,
            "new_cut": new_cut,
            "current_total": other_cuts + new_cut,
            "owner_cut": owner_remainder,
        }

    async def remove_partner(self, business_id: int, target_id: int | str) -> bool:
        """Kick or remove partner from business."""
        tid = int(target_id)
        res = await self.pg.execute(
            """DELETE FROM business_partners WHERE business_id = $1 AND user_id = $2""",
            business_id,
            tid,
        )
        return "DELETE 1" in str(res)

    # =========================================================================
    # Sell Business
    # =========================================================================
    async def sell_business(self, business_id: int, owner_id: int | str) -> dict[str, Any]:
        """Sell business: 45% refund of (buy price + upgrade spend), split by percentages."""
        oid = int(owner_id)
        await self.ensure(oid)

        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                biz = await conn.fetchrow(
                    """SELECT * FROM businesses WHERE id = $1 AND owner_id = $2 FOR UPDATE""",
                    business_id,
                    oid,
                )
                if not biz:
                    return {"success": False, "error": "not_owner_or_not_found"}

                partners = await conn.fetch(
                    """SELECT user_id, cut_percent FROM business_partners WHERE business_id = $1""",
                    business_id,
                )

                total_invested = int(biz["total_invested"])
                refund_total = math.floor(total_invested * 0.50)

                partner_cuts_sum = sum(int(p["cut_percent"]) for p in partners)
                owner_cut_pct = max(60, 100 - partner_cuts_sum)

                refunds: list[dict[str, Any]] = []

                partner_refund_sum = 0
                for p in partners:
                    p_uid = int(p["user_id"])
                    p_cut = int(p["cut_percent"])
                    p_amt = (refund_total * p_cut) // 100
                    partner_refund_sum += p_amt
                    await conn.execute(
                        "UPDATE user_gambling_economy SET wallet = wallet + $2, updated_at = NOW() WHERE user_id = $1",
                        p_uid,
                        p_amt,
                    )
                    refunds.append(
                        {
                            "user_id": p_uid,
                            "role": "partner",
                            "cut_percent": p_cut,
                            "amount": p_amt,
                        }
                    )

                owner_amt = refund_total - partner_refund_sum
                await conn.execute(
                    "UPDATE user_gambling_economy SET wallet = wallet + $2, updated_at = NOW() WHERE user_id = $1",
                    oid,
                    owner_amt,
                )
                refunds.insert(
                    0,
                    {
                        "user_id": oid,
                        "role": "owner",
                        "cut_percent": owner_cut_pct,
                        "amount": owner_amt,
                    },
                )

                # Delete business (cascades partners)
                await conn.execute("DELETE FROM businesses WHERE id = $1", business_id)

                # Move liquidated enterprise to market pool
                tier_key = biz["tier"]
                store_item_id = TIER_TO_STORE_ITEM.get(tier_key, tier_key)
                try:
                    await conn.execute(
                        """INSERT INTO market_pool (item_id, quantity, updated_at)
                           VALUES ($1, 1, NOW())
                           ON CONFLICT (item_id) DO UPDATE SET
                               quantity = market_pool.quantity + 1,
                               updated_at = NOW()""",
                        store_item_id,
                    )
                except Exception as exc:
                    log.warning("Could not add sold business %s to market_pool: %s", store_item_id, exc)

        # Invalidate economy cache for owner and all partners who received liquidation refunds
        await self._invalidate_economy_cache(*(r["user_id"] for r in refunds))

        return {
            "success": True,
            "payout": owner_amt,
            "refund_total": refund_total,
            "total_invested": total_invested,
            "refunds": refunds,
            "business_name": biz["name"],
            "tier": biz["tier"],
            "market_item_id": store_item_id,
        }

    # =========================================================================
    # Tasks & Milestones
    # =========================================================================
    async def get_user_tasks(self, user_id: int | str) -> list[dict[str, Any]]:
        """Get the status of all business milestone tasks for a user."""
        uid = int(user_id)
        biz = await self.get_user_business(uid)

        claimed_rows = await self.pg.fetch(
            "SELECT task_id, claimed_at FROM user_business_tasks WHERE user_id = $1",
            uid,
        )
        claimed_ids = {r["task_id"]: r["claimed_at"] for r in claimed_rows}

        results = []
        for t in TASKS:
            tid = t["id"]
            is_claimed = tid in claimed_ids
            completed = False

            if biz:
                level = int(biz.get("level", 1))
                tier_key = biz.get("tier", "lemonade_stand")
                partner_count = len(biz.get("partners", []))
                lifetime = int(biz.get("lifetime_earnings", 0))

                if tid == "open_for_business":
                    completed = True
                elif tid == "first_paycheck":
                    completed = lifetime > 0
                elif tid == "growing":
                    completed = level >= 2
                elif tid == "maxed_out":
                    completed = level >= 5
                elif tid == "team_player":
                    completed = partner_count >= 1 or biz["role"] == "partner"
                elif tid == "tycoon":
                    completed = tier_key == "corporation" and biz["role"] == "owner"
                elif tid == "merchant":
                    completed = lifetime >= 5_000_000
                elif tid == "empire":
                    completed = lifetime >= 50_000_000

            results.append(
                {
                    **t,
                    "is_claimed": is_claimed,
                    "claimed": is_claimed,
                    "is_completed": completed,
                    "completed": completed,
                    "can_claim": completed and not is_claimed,
                }
            )

        return results

    async def claim_task(self, user_id: int | str, task_id: str) -> dict[str, Any]:
        """Claim the reward for a completed task."""
        uid = int(user_id)
        await self.ensure(uid)

        tasks = await self.get_user_tasks(uid)
        task = next((t for t in tasks if t["id"] == task_id), None)
        if not task:
            return {"success": False, "error": "task_not_found"}
        if task["is_claimed"]:
            return {"success": False, "error": "already_claimed"}
        if not task["is_completed"]:
            return {"success": False, "error": "not_completed"}

        reward = task["reward"]
        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    """INSERT INTO user_business_tasks (user_id, task_id, reward, claimed_at)
                       VALUES ($1, $2, $3, NOW())""",
                    uid,
                    task_id,
                    reward,
                )
                await conn.execute(
                    "UPDATE user_gambling_economy SET wallet = wallet + $2, updated_at = NOW() WHERE user_id = $1",
                    uid,
                    reward,
                )

        # Invalidate economy cache for claiming user
        await self._invalidate_economy_cache(uid)

        return {"success": True, "reward": reward, "task_name": task["name"]}

    async def list_all_businesses(self) -> list[dict[str, Any]]:
        """Return all registered businesses with their tier info."""
        if not self.pg or not self.pg.pool:
            return []
        rows = await self.pg.fetch(
            """
            SELECT * FROM businesses
            ORDER BY id ASC
            """
        )
        results = []
        for r in rows:
            d = dict(r)
            d["tier_info"] = BUSINESS_TIERS.get(d["tier"], {})
            results.append(d)
        return results

    # =========================================================================
    # Work / Shift Cooldowns (40 minutes)
    # =========================================================================
    async def get_work_cooldown(self, user_id: int | str) -> int:
        """Return remaining cooldown seconds for business work (0 if ready)."""
        uid = int(user_id)
        # 1. Check Redis cache
        if self.bot.redis and getattr(self.bot.redis, "client", None):
            try:
                ttl = await self.bot.redis.client.ttl(f"bloob:business:work:{uid}")
                if ttl and ttl > 0:
                    return ttl
            except Exception:
                log.exception("get_work_cooldown failed")

        # 2. Check database
        try:
            row = await self.pg.fetchrow(
                "SELECT last_worked_at FROM user_business_work WHERE user_id = $1",
                uid,
            )
            if row and row["last_worked_at"]:
                last_w = row["last_worked_at"]
                if last_w.tzinfo is None:
                    last_w = last_w.replace(tzinfo=UTC)
                now = datetime.now(UTC)
                diff = (now - last_w).total_seconds()
                if diff < WORK_COOLDOWN_SECONDS:
                    return int(WORK_COOLDOWN_SECONDS - diff)
        except Exception:
            await self._ensure_work_table()
        return 0

    async def record_work(self, user_id: int | str) -> None:
        """Record completed shift and set 40-minute cooldown."""
        uid = int(user_id)
        now = datetime.now(UTC)
        # 1. Update Redis cache
        if self.bot.redis and getattr(self.bot.redis, "client", None):
            try:
                await self.bot.redis.client.set(f"bloob:business:work:{uid}", "1", ex=WORK_COOLDOWN_SECONDS)
            except Exception:
                log.exception("record_work failed")

        # 2. Update PostgreSQL table
        try:
            await self.pg.execute(
                """INSERT INTO user_business_work (user_id, last_worked_at)
                   VALUES ($1, $2)
                   ON CONFLICT (user_id) DO UPDATE SET last_worked_at = EXCLUDED.last_worked_at""",
                uid,
                now,
            )
        except Exception:
            await self._ensure_work_table()
            try:
                await self.pg.execute(
                    """INSERT INTO user_business_work (user_id, last_worked_at)
                       VALUES ($1, $2)
                       ON CONFLICT (user_id) DO UPDATE SET last_worked_at = EXCLUDED.last_worked_at""",
                    uid,
                    now,
                )
            except Exception:
                log.exception("record_work failed")

    async def clear_work(self, user_id: int | str) -> None:
        """Give a shift back (the shift menu closed before a minigame was picked)."""
        uid = int(user_id)
        if self.bot.redis and getattr(self.bot.redis, "client", None):
            try:
                await self.bot.redis.client.delete(f"bloob:business:work:{uid}")
            except Exception:
                log.exception("clear_work failed")
        try:
            await self.pg.execute("DELETE FROM user_business_work WHERE user_id = $1", uid)
        except Exception:
            log.exception("clear_work failed")

    # =========================================================================
    # Business level (global, per user)
    # =========================================================================
    async def get_business_xp(self, user_id: int | str) -> int:
        """Total business XP for a user (0 if they have never earned any)."""
        try:
            val = await self.pg.fetchval("SELECT xp FROM user_business_level WHERE user_id = $1", int(user_id))
            return int(val or 0)
        except Exception:
            await self._ensure_level_table()
            return 0

    async def add_business_xp(self, user_id: int | str, amount: int) -> tuple[int, int]:
        """Add business XP. Returns (old_xp, new_xp)."""
        uid = int(user_id)
        amount = max(0, int(amount))
        sql = """INSERT INTO user_business_level (user_id, xp, updated_at)
                 VALUES ($1, $2, NOW())
                 ON CONFLICT (user_id) DO UPDATE
                 SET xp = user_business_level.xp + EXCLUDED.xp, updated_at = NOW()
                 RETURNING xp"""
        for attempt in range(2):
            try:
                await self.pg.execute("INSERT INTO users (user_id) VALUES ($1) ON CONFLICT (user_id) DO NOTHING", uid)
                new_xp = int(await self.pg.fetchval(sql, uid, amount))
                return new_xp - amount, new_xp
            except Exception:
                if attempt == 0:
                    await self._ensure_level_table()
        return 0, 0

    async def _ensure_level_table(self) -> None:
        try:
            await self.pg.execute(
                """CREATE TABLE IF NOT EXISTS user_business_level (
                       user_id BIGINT PRIMARY KEY,
                       xp BIGINT NOT NULL DEFAULT 0,
                       updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                   )"""
            )
        except Exception:
            log.exception("_ensure_level_table failed")

    async def _ensure_work_table(self) -> None:
        """Ensure user_business_work table exists."""
        try:
            await self.pg.execute(
                """CREATE TABLE IF NOT EXISTS user_business_work (
                       user_id BIGINT PRIMARY KEY,
                       last_worked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                   )"""
            )
        except Exception:
            log.exception("_ensure_work_table failed")
