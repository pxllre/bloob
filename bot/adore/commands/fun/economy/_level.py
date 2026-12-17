"""Business level helpers shared by the economy commands.

The business level (``/economy level``) is one global level per user. It grows
from business shifts, revenue claims and gambling, and some commands need a
minimum level.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping

from database.models.business import XP_GAMBLE, business_level_from_xp

log = logging.getLogger(__name__)

ROB_LEVEL = 5
RAID_LEVEL = 10
LICENSE_LEVEL = 10

# Shared power/utility inventory slot cap: 1 slot at level 1, +1 per level, hard cap 10 at level 10+.
MAX_POWER_SLOTS = 10
POWER_ITEM_IDS: frozenset[str] = frozenset(
    {
        "forcenick",
        "uwuify",
        "padlock",
        "landmine",
        "fake_id",
        "robber_mask",
    }
)


def power_slot_limit(level: int) -> int:
    """Maximum total power/utility items a user can hold at ``level`` (1..10)."""
    return max(1, min(MAX_POWER_SLOTS, int(level)))


def count_power_items(inventory: Mapping[str, int] | None) -> int:
    """Count total quantity of power/utility items currently held in ``inventory``."""
    if not inventory:
        return 0
    total = 0
    for item_id, qty in inventory.items():
        if qty and int(qty) > 0 and str(item_id).lower().strip() in POWER_ITEM_IDS:
            total += int(qty)
    return total


def plan_power_trim(
    inventory: Mapping[str, int],
    level: int,
    price_lookup: Callable[[str], int],
) -> tuple[dict[str, int], dict[str, int], int]:
    """Plan how to trim an over-cap user's power items down to their level limit.

    Keeps the highest-value power items up to ``power_slot_limit(level)`` and sells
    the remaining excess at 50% of each item's price.

    Returns ``(kept_counts, sold_counts, total_refund_coins)``.
    """
    limit = power_slot_limit(level)
    power_entries: list[tuple[str, int, int]] = []
    for raw_id, raw_qty in (inventory or {}).items():
        item_id = str(raw_id).lower().strip()
        qty = int(raw_qty or 0)
        if qty > 0 and item_id in POWER_ITEM_IDS:
            power_entries.append((item_id, qty, int(price_lookup(item_id))))

    total = sum(qty for _, qty, _ in power_entries)
    if total <= limit:
        return ({item_id: qty for item_id, qty, _ in power_entries}, {}, 0)

    # Keep highest-value items first; tie-break deterministically by item_id
    power_entries.sort(key=lambda entry: (-entry[2], entry[0]))

    kept: dict[str, int] = {}
    sold: dict[str, int] = {}
    remaining = limit
    total_refund = 0

    for item_id, qty, price in power_entries:
        keep_qty = min(qty, remaining)
        sell_qty = qty - keep_qty
        remaining -= keep_qty
        if keep_qty > 0:
            kept[item_id] = keep_qty
        if sell_qty > 0:
            sold[item_id] = sell_qty
            total_refund += int(price * 0.5) * sell_qty

    return kept, sold, total_refund


# What opens up at each level, shown in the level-up message.
UNLOCKS = {
    ROB_LEVEL: "`/economy rob`",
    RAID_LEVEL: "`/economy raid` and the **Business License**",
}


async def get_level(bot, user_id: int) -> int:
    """The user's business level (1 if it can't be read)."""
    try:
        xp = await bot.businessesdb.get_business_xp(user_id)
    except Exception:
        return 1
    return business_level_from_xp(xp)[0]


async def grant_xp(bot, user_id: int, amount: int) -> tuple[int, int]:
    """Add business XP. Returns (old_level, new_level); (0, 0) if it failed."""
    try:
        old_xp, new_xp = await bot.businessesdb.add_business_xp(user_id, amount)
    except Exception:
        return 0, 0
    if new_xp <= 0:
        return 0, 0
    return business_level_from_xp(old_xp)[0], business_level_from_xp(new_xp)[0]


def level_up_text(new_level: int, old_level: int = 0) -> str:
    text = f"You're now business level **{new_level}**!"
    unlocked = [UNLOCKS[lv] for lv in sorted(UNLOCKS) if old_level < lv <= new_level]
    if unlocked:
        text += f" You can now use {', '.join(unlocked)}."
    prev_slots = power_slot_limit(max(1, old_level))
    new_slots = power_slot_limit(new_level)
    if new_slots > prev_slots:
        text += f" Power item capacity is now **{new_slots}/{MAX_POWER_SLOTS}**."
    return text


def needs_level_text(what: str, need: int, have: int) -> str:
    return (
        f"You need business level **{need}** to {what} (you're level **{have}**).\n"
        f"-# Gain levels by gambling and working business shifts. Check with `/economy level`."
    )


async def gamble_xp(bot, ctx) -> None:
    """Give XP for placing a bet. A level-up is announced a moment later,
    after the game message, so it doesn't jump in front of it."""
    old_level, new_level = await grant_xp(bot, ctx.author.id, XP_GAMBLE)
    if new_level > old_level > 0:
        asyncio.create_task(_announce(ctx, old_level, new_level))


async def _announce(ctx, old_level: int, new_level: int) -> None:
    await asyncio.sleep(3)
    try:
        import embeds.embed as embeds

        await embeds.success(ctx, f"{ctx.author.mention} {level_up_text(new_level, old_level)}")
    except Exception:
        log.exception("_announce failed")
