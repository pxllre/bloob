from __future__ import annotations

import asyncio
import hashlib
import logging
import random
import re
import time
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import discord
from commands.fun.economy._level import (
    LICENSE_LEVEL,
    MAX_POWER_SLOTS,
    POWER_ITEM_IDS,
    count_power_items,
    get_level,
    needs_level_text,
    plan_power_trim,
    power_slot_limit,
)
from database.models.business import BUSINESS_TIERS, business_level_from_xp, resolve_tier
from discord import app_commands
from discord.ext import commands
from embeds import components as cv2
from embeds import embed as embeds
from utils.constants import emote
from utils.emojis import (
    CRING,
    ERING,
    FRING,
    LRING,
    MRING,
    RRING,
    URING,
)
from utils.shop_image import resolve_item_thumbnail_file

log = logging.getLogger("bloob.commands.store")


async def show_command_help(ctx: commands.Context) -> None:
    """Invoke Bloob's native help command for the current command."""
    help_cmd = ctx.bot.get_command("help")
    if help_cmd is None:
        return
    name = ctx.command.qualified_name if ctx.command else None
    await ctx.invoke(help_cmd, command=name)


def _format_compact_num(n: int) -> str:
    """Format large numbers into compact human-readable strings like 500, 2.5k, 10k, 1.5M."""
    if n >= 1_000_000:
        val = n / 1_000_000
        return f"{val:.1f}".rstrip("0").rstrip(".") + "M"
    if n >= 1_000:
        val = n / 1_000
        return f"{val:.1f}".rstrip("0").rstrip(".") + "k"
    return str(n)


def _get_business_description(tier_key: str) -> str:
    """Dynamically generate store description from BUSINESS_TIERS rates dict."""
    tier = BUSINESS_TIERS.get(tier_key)
    if not tier or "rates" not in tier:
        return "Passive business revenue"
    rates = tier["rates"]
    min_rate = rates.get(1, tier.get("base_rate", 0))
    max_rate = rates.get(max(rates.keys()), min_rate)
    return f"Generates {_format_compact_num(min_rate)} to {_format_compact_num(max_rate)} coins/hr"


BLOOBCOINS_EMOTE = "<:bloobcoins:1565049106479718432>"
BANKNOTE_EMOTE = "<:banknote:1578342469064589393>"
STORE_CONTAINER_COLOR = None

STORE_ITEMS: dict[str, dict] = {
    # ---------------------------------------------------------------- Banknote
    "bronze_banknote": {
        "num_id": 101,
        "id": "bronze_banknote",
        "name": "Bronze Banknote",
        "aliases": (
            "bronze banknote",
            "bronzenote",
            "bronze",
            "brownze banknote",
            "brownzenote",
            "brownze",
            "101",
            "banknote",
            "banknote_bronze",
        ),
        "price": 100_000,
        "category": "banknote",
        "type": "banknote",
        "capacity_bonus": 100_000,
        "emote": BANKNOTE_EMOTE,
        "text": "A standard bronze banknote issued by Bloob Federal Reserve.",
        "description": "+100,000 bank storage capacity when used.",
    },
    "silver_banknote": {
        "num_id": 102,
        "id": "silver_banknote",
        "name": "Silver Banknote",
        "aliases": (
            "silver banknote",
            "silvernote",
            "silver",
            "102",
            "banknote_silver",
        ),
        "price": 1_000_000,
        "category": "banknote",
        "type": "banknote",
        "capacity_bonus": 1_000_000,
        "emote": BANKNOTE_EMOTE,
        "text": "A refined silver banknote providing substantial financial reserves.",
        "description": "+1,000,000 bank storage capacity when used.",
    },
    "gold_banknote": {
        "num_id": 103,
        "id": "gold_banknote",
        "name": "Gold Banknote",
        "aliases": (
            "gold banknote",
            "goldnote",
            "gold",
            "103",
            "banknote_gold",
        ),
        "price": 10_000_000,
        "category": "banknote",
        "type": "banknote",
        "capacity_bonus": 10_000_000,
        "emote": BANKNOTE_EMOTE,
        "text": "The highest denomination banknote in circulation, pure luxury.",
        "description": "+10,000,000 bank storage capacity when used.",
    },
    # ---------------------------------------------------------------- Buff
    "padlock": {
        "num_id": 301,
        "id": "padlock",
        "name": "Padlock",
        "aliases": ("padlock", "lock", "301"),
        "price": 100_000,
        "category": "Buff",
        "type": "buff",
        "emote": "<:padlock:1578342948079140884>",
        "text": "The lock picking lawyer would make quick work of this I'm ngl to you.",
        "description": "Use this padlock to lock your wallet from robbers. It is a one time use item. It can be broken when someone tries to steal from you as well.",
    },
    "landmine": {
        "num_id": 302,
        "id": "landmine",
        "name": "Landmine",
        "aliases": ("landmine", "mine", "linemine", "302"),
        "price": 250_000,
        "category": "Buff",
        "type": "buff",
        "emote": "<:landmine:1578342950742663238>",
        "text": "Who would have thought a game with pets would also involve landmines.",
        "description": "Once active, if someone tries to steal from you, there's a 50% chance they will die from blowing up. Lasts 24 hours. Consumed when used.",
    },
    "fake_id": {
        "num_id": 303,
        "id": "fake_id",
        "name": "Fake ID",
        "aliases": ("fake id", "fake_id", "fakeid", "id", "303"),
        "price": 50_000,
        "category": "Buff",
        "type": "buff",
        "emote": "<:fake_id:1578342953259106324>",
        "text": "McLovin would be proud of the quality of this expensive and very real ID.",
        "description": "Using this item hides you from the robbers wishlist. Consumed when used.",
    },
    "robber_mask": {
        "num_id": 304,
        "id": "robber_mask",
        "name": "Robber Mask",
        "aliases": ("robber mask", "robber_mask", "robbermask", "mask", "robber mark", "304"),
        "price": 500_000,
        "category": "Buff",
        "type": "buff",
        "emote": "<:robber_mask:1578342956082008154>",
        "text": "Everyone knows when you put on a mask no one can tell who was under it, no matter what. It's the law.",
        "description": "Your name will not show up on steal or bankrob notifs sent to the victim for 12 hours after using. Consumed when used. Found from the robber job.",
    },
    # ---------------------------------------------------------------- Equipment
    "coin_bomb": {
        "num_id": 501,
        "id": "coin_bomb",
        "name": "Coin Bomb",
        "aliases": ("coin bomb", "coin_bomb", "coinbomb", "bomb", "501"),
        "price": 500_000,
        "category": "Equipment",
        "type": "equipment",
        "emote": "<:coin_bomb:1578342958724284460>",
        "text": "This is not safe to take on planes. Not because it's a weapon, but because the pilots would leave the cockpit to partake.",
        "description": "Using this item starts a coinbomb giveaway where users can join and earn a few thousand coins. Consumed when used.",
    },
    # ---------------------------------------------------------------- LootBox
    "developer_box": {
        "num_id": 601,
        "id": "developer_box",
        "name": "Developer Box",
        "aliases": ("developer box", "developer_box", "dev box", "devbox", "box", "601"),
        "price": 5_000_000,
        "category": "LootBox",
        "type": "lootbox",
        "emote": "<:developer_box:1578342961760960574>",
        "text": "A mysterious developer box packed with rare items and experimental goodies.",
        "description": "Open this developer box to receive rare loot, secret items, and massive coin rewards. Consumed when used.",
    },
    # ---------------------------------------------------------------- Businesses & Licenses
    "business_license": {
        "num_id": 19,
        "id": "business_license",
        "name": "Business License",
        "aliases": ("license", "biz license", "business license", "licence"),
        "price": 1_000_000,
        "category": "businesses",
        "type": "license",
        "emote": "<:business_license:1578342490967384124>",
        "text": "Permanent legal permit to establish and manage commercial enterprises.",
        "description": "Permanent license to own and partner in businesses.",
    },
    "lemonade_stand": {
        "num_id": 20,
        "id": "lemonade_stand",
        "name": "Lemonade Stand",
        "aliases": ("lemonade", "lemonade stand", "stand", "tier1", "t1"),
        "price": 250_000,
        "category": "businesses",
        "type": "business",
        "tier": "lemonade",
        "emote": "<:lemonade:1578342472235491380>",
        "text": "A roadside lemonade stand serving cold refreshments.",
        "description": _get_business_description("lemonade"),
    },
    "food_truck": {
        "num_id": 21,
        "id": "food_truck",
        "name": "Food Truck",
        "aliases": ("food truck", "foodtruck", "truck", "tier2", "t2"),
        "price": 1_250_000,
        "category": "businesses",
        "type": "business",
        "tier": "food_truck",
        "emote": "<:food_truck:1578342474995208242>",
        "text": "A mobile kitchen on wheels serving street food favorites.",
        "description": _get_business_description("food_truck"),
    },
    "retail_store": {
        "num_id": 22,
        "id": "retail_store",
        "name": "Retail Store",
        "aliases": ("retail store", "retail", "storefront", "tier3", "t3"),
        "price": 5_000_000,
        "category": "businesses",
        "type": "business",
        "tier": "retail",
        "emote": "<:retail_store:1578342478585659483>",
        "text": "A brick-and-mortar storefront offering consumer merchandise.",
        "description": _get_business_description("retail"),
    },
    "tech_startup": {
        "num_id": 23,
        "id": "tech_startup",
        "name": "Tech Startup",
        "aliases": ("tech startup", "startup", "tech", "tier4", "t4"),
        "price": 25_000_000,
        "category": "businesses",
        "type": "business",
        "tier": "startup",
        "emote": "<:tech_startup:1578342484457693354>",
        "text": "A fast-growing technology venture disrupting digital markets.",
        "description": _get_business_description("startup"),
    },
    "corporation": {
        "num_id": 24,
        "id": "corporation",
        "name": "Corporation",
        "aliases": ("corporation", "corp", "company", "tier5", "t5"),
        "price": 125_000_000,
        "category": "businesses",
        "type": "business",
        "tier": "corporation",
        "emote": "<:office:1578342487347560511>",
        "text": "A high-rise multinational enterprise dominating commercial industry.",
        "description": _get_business_description("corporation"),
    },
    # ---------------------------------------------------------------- Server Commands
    "forcenick": {
        "num_id": 701,
        "id": "forcenick",
        "name": "Force Nickname",
        "aliases": ("forcenick", "force nick", "fn", "nick"),
        "price": 250_000,
        "category": "server",
        "type": "server_command",
        "duration": 300,
        "emote": "<:tag:1577978493818642513>",
        "text": "Single-use token to force and lock a member's nickname for 5 minutes.",
        "description": "Force and lock someone's nickname for 5 minutes, then auto-reset it to default. Usage: /store use forcenick @user <nickname>",
    },
    "uwuify": {
        "num_id": 703,
        "id": "uwuify",
        "name": "Uwuify Potion",
        "aliases": ("uwuify", "uwu", "uwufy"),
        "price": 150_000,
        "category": "server",
        "type": "server_command",
        "duration": 60,
        "emote": "<:potion:1578342964739051681>",
        "text": "Single-use authorization token to uwuify someone's chat via webhook for 60 seconds.",
        "description": "Force uwu speech on someone via webhook for 60 seconds only. Usage: ,use uwuify @user",
    },
}

RING_ITEMS: dict[str, dict] = {
    # ---------------------------------------------------------------- Wedding Rings
    "cring": {
        "num_id": 12,
        "id": "cring",
        "name": "Common Ring",
        "aliases": ("common ring", "common", "ring1", "tier1", "t1"),
        "price": 50_000,
        "category": "rings",
        "type": "ring",
        "emote": CRING,
        "description": "Starter wedding ring for marriage",
    },
    "uring": {
        "num_id": 13,
        "id": "uring",
        "name": "Uncommon Ring",
        "aliases": ("uncommon ring", "uncommon", "ring2", "tier2", "t2"),
        "price": 250_000,
        "category": "rings",
        "type": "ring",
        "emote": URING,
        "description": "Uncommon wedding ring for marriage",
    },
    "rring": {
        "num_id": 14,
        "id": "rring",
        "name": "Rare Ring",
        "aliases": ("rare ring", "rare", "ring3", "tier3", "t3"),
        "price": 1_000_000,
        "category": "rings",
        "type": "ring",
        "emote": RRING,
        "description": "Rare shiny wedding ring",
    },
    "ering": {
        "num_id": 15,
        "id": "ering",
        "name": "Epic Ring",
        "aliases": ("epic ring", "epic", "ring4", "tier4", "t4"),
        "price": 5_000_000,
        "category": "rings",
        "type": "ring",
        "emote": ERING,
        "description": "Epic glowing wedding ring",
    },
    "mring": {
        "num_id": 16,
        "id": "mring",
        "name": "Mythical Ring",
        "aliases": ("mythical ring", "mythical", "ring5", "tier5", "t5"),
        "price": 20_000_000,
        "category": "rings",
        "type": "ring",
        "emote": MRING,
        "description": "Mythical radiant wedding ring",
    },
    "lring": {
        "num_id": 17,
        "id": "lring",
        "name": "Legendary Ring",
        "aliases": ("legendary ring", "legendary", "ring6", "tier6", "t6"),
        "price": 50_000_000,
        "category": "rings",
        "type": "ring",
        "emote": LRING,
        "description": "Animated legendary wedding ring",
    },
    "fring": {
        "num_id": 18,
        "id": "fring",
        "name": "Fabled Ring",
        "aliases": ("fabled ring", "fabled", "ring7", "tier7", "t7"),
        "price": 100_000_000,
        "category": "rings",
        "type": "ring",
        "emote": FRING,
        "description": "The ultimate animated fabled wedding ring",
    },
}


# ---------------------------------------------------------------- Dynamic store
# Tanmay update, 29 Oct 2026: prices are FIXED at the day-1 dynamic prices
# below. Do NOT recalculate prices daily. Only the 6 random items rotate,
# every 24 hours at midnight IST, per user. Prices change only when Tanmay
# explicitly says to reprice.
# Day-1 tiers (by distinct holders in user_economy_items on 29 Oct 2026):
#   20+ holders +50%, 10-19 +35%, 5-9 +20%, 1-4 +10%, 0 +5%
# Holdings verified live 29 Oct 2026: forcenick 13, stfu 12, uwuify 7,
# padlock 6, fake_id 4, bronze_banknote 3, landmine 3, robber_mask 2,
# silver_banknote 1, every other catalog item 0.
DAY1_HOLDERS: dict[str, int] = {
    "forcenick": 13,
    "uwuify": 7,
    "padlock": 6,
    "fake_id": 4,
    "bronze_banknote": 3,
    "landmine": 3,
    "robber_mask": 2,
    "silver_banknote": 1,
}

# Fixed day-1 dynamic prices (spec table, 29 Oct 2026). Base price x tier,
# rounded to the nearest 500. These are the prices charged for new purchases.
DYNAMIC_PRICES: dict[str, int] = {
    "uwuify": 180_000,
    "forcenick": 337_500,
    "padlock": 120_000,
    "fake_id": 55_000,
    "landmine": 275_000,
    "robber_mask": 550_000,
    "bronze_banknote": 110_000,
    "silver_banknote": 1_100_000,
    "gold_banknote": 10_500_000,
    "coin_bomb": 525_000,
    "developer_box": 5_250_000,
    "business_license": 1_050_000,
    "lemonade_stand": 262_500,
    "food_truck": 1_312_500,
    "retail_store": 5_250_000,
    "tech_startup": 26_250_000,
    "corporation": 131_250_000,
    "cring": 52_500,
    "uring": 262_500,
    "rring": 1_050_000,
    "ering": 5_250_000,
    "mring": 21_000_000,
    "lring": 52_500_000,
    "fring": 105_000_000,
}

DAILY_STORE_SIZE = 6


IST = timezone(timedelta(hours=5, minutes=30))


def get_dynamic_price(item: dict) -> int:
    """Fixed day-1 dynamic price for a catalog item, else its base price."""
    if not item:
        return 0
    return int(DYNAMIC_PRICES.get(item.get("id", ""), item.get("price", 0)))


def priced_item_copy(item: dict) -> dict:
    """A copy of a catalog item with price replaced by its dynamic price,
    plus base_price and holders fields for display. Never mutates catalogs."""
    if not item:
        return item
    copy = dict(item)
    copy["base_price"] = item.get("price", 0)
    copy["price"] = get_dynamic_price(item)
    copy["holders"] = int(DAY1_HOLDERS.get(item.get("id", ""), 0))
    return copy


def ist_today() -> datetime.date:
    return datetime.now(IST).date()


def next_midnight_ist_timestamp() -> int:
    """Epoch seconds for the next midnight IST (the daily store reset)."""
    now_ist = datetime.now(IST)
    nxt = (now_ist + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(nxt.timestamp())


def get_daily_store_items(user_id: int, on_date=None) -> list[dict]:
    """Per-user daily store: exactly 6 unique catalog items, deterministic.

    Seed = user_id + IST date, so the same user sees the same 6 all day,
    different users see different 6, a restart does not reroll mid-day, and
    the set changes at midnight IST. STORE_ITEMS + RING_ITEMS are eligible,
    except the Business License, which the store pins on top for anyone who
    doesn't own one yet (see StoreLayoutView). Drop-only items (used_diaper,
    baby, etc.) never appear because they are not in either catalog.
    """
    if on_date is None:
        on_date = ist_today()
    catalog = [it for it in list(STORE_ITEMS.values()) + list(RING_ITEMS.values()) if it["id"] != "business_license"]
    seed_src = f"daily-store:{int(user_id)}:{on_date.isoformat()}".encode()
    seed = int.from_bytes(hashlib.sha256(seed_src).digest()[:8], "big")
    chosen = random.Random(seed).sample(catalog, min(DAILY_STORE_SIZE, len(catalog)))
    return [priced_item_copy(it) for it in chosen]


def resolve_priced_item(query: str) -> dict | None:
    """resolve_store_item, but with the fixed dynamic price applied."""
    item = resolve_store_item(query)
    return priced_item_copy(item) if item else None


def is_item_sellable(item: dict | None) -> bool:
    """Whether an item can be sold back to the store for 50% of its price."""
    if not item:
        return False
    return (
        item.get("category", "").lower() == "sellable"
        or bool(item.get("sellable", False))
        or item.get("id", "") in POWER_ITEM_IDS
    )


def get_sell_price(item: dict | None) -> int:
    """50% sell payout based on current store price."""
    if not item:
        return 0
    if "sell_price" in item:
        return int(item["sell_price"])
    return int(get_dynamic_price(item) * 0.5)


async def reconcile_power_inventories(bot: commands.Bot) -> dict[str, int]:
    """Sell any user's excess power items above their level cap at 50% and refund to wallet.

    Idempotent: users already at or below their level's slot limit are untouched.
    """
    stats = {"users_trimmed": 0, "items_sold": 0, "coins_refunded": 0}
    pg = getattr(bot, "pg", None)
    if not pg:
        return stats

    pool = getattr(pg, "pool", None) or pg
    power_list = sorted(POWER_ITEM_IDS)

    # Ensure user_business_level exists so the LEFT JOIN never fails on fresh DBs
    try:
        await pool.execute(
            """CREATE TABLE IF NOT EXISTS user_business_level (
                   user_id BIGINT PRIMARY KEY,
                   xp BIGINT NOT NULL DEFAULT 0,
                   updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
               )"""
        )
    except Exception:
        log.exception("reconcile_power_inventories failed")

    rows = await pool.fetch(
        """SELECT i.user_id, i.item_id, i.quantity, COALESCE(bl.xp, 0) AS xp
           FROM user_economy_items i
           LEFT JOIN user_business_level bl ON bl.user_id = i.user_id
           WHERE i.item_id = ANY($1::text[]) AND i.quantity > 0""",
        power_list,
    )
    if not rows:
        return stats

    by_user: dict[int, tuple[int, dict[str, int]]] = {}
    for row in rows:
        uid = int(row["user_id"])
        item_id = str(row["item_id"]).lower().strip()
        qty = int(row["quantity"])
        xp = int(row["xp"] or 0)
        if uid not in by_user:
            by_user[uid] = (xp, {})
        by_user[uid][1][item_id] = by_user[uid][1].get(item_id, 0) + qty

    def _price_of(item_id: str) -> int:
        return get_dynamic_price(STORE_ITEMS.get(item_id, {}))

    over_cap_users: list[tuple[int, int]] = []
    for uid, (xp, inv) in by_user.items():
        level = business_level_from_xp(xp)[0]
        if count_power_items(inv) > power_slot_limit(level):
            over_cap_users.append((uid, level))

    if not over_cap_users:
        return stats

    for uid, level in over_cap_users:
        try:
            async with pool.acquire() as conn:
                async with conn.transaction():
                    locked_rows = await conn.fetch(
                        """SELECT item_id, quantity
                           FROM user_economy_items
                           WHERE user_id = $1 AND item_id = ANY($2::text[]) AND quantity > 0
                           FOR UPDATE""",
                        uid,
                        power_list,
                    )
                    locked_inv: dict[str, int] = {}
                    for r in locked_rows:
                        iid = str(r["item_id"]).lower().strip()
                        locked_inv[iid] = locked_inv.get(iid, 0) + int(r["quantity"])

                    kept, sold, refund = plan_power_trim(locked_inv, level, _price_of)
                    if not sold:
                        continue

                    for item_id in sold:
                        keep_qty = kept.get(item_id, 0)
                        if keep_qty > 0:
                            await conn.execute(
                                """UPDATE user_economy_items
                                   SET quantity = $1, updated_at = NOW()
                                   WHERE user_id = $2 AND item_id = $3""",
                                keep_qty,
                                uid,
                                item_id,
                            )
                        else:
                            await conn.execute(
                                """DELETE FROM user_economy_items
                                   WHERE user_id = $1 AND item_id = $2""",
                                uid,
                                item_id,
                            )

                    if refund > 0:
                        await conn.execute(
                            """INSERT INTO user_gambling_economy (user_id, wallet)
                               VALUES ($1, $2)
                               ON CONFLICT (user_id) DO UPDATE SET
                                   wallet = user_gambling_economy.wallet + $2,
                                   updated_at = NOW()""",
                            uid,
                            refund,
                        )

                    stats["users_trimmed"] += 1
                    stats["items_sold"] += sum(sold.values())
                    stats["coins_refunded"] += refund
        except Exception as e:
            log.warning("Failed to reconcile power inventory for user %s: %s", uid, e)

    if stats["users_trimmed"] > 0:
        log.info(
            "Reconciled power inventories: trimmed %d user(s), sold %d excess item(s) at 50%%, refunded %s coins",
            stats["users_trimmed"],
            stats["items_sold"],
            f"{stats['coins_refunded']:,}",
        )
    return stats


def resolve_store_item(query: str) -> dict | None:
    """Find a store item by its numeric ID, key, name, or aliases."""
    if not query:
        return None
    q = query.lower().strip()
    all_catalogs = [STORE_ITEMS, RING_ITEMS]
    if q.isdigit():
        num = int(q)
        for cat in all_catalogs:
            for item in cat.values():
                if item.get("num_id") == num:
                    return item
        return None
    for cat in all_catalogs:
        if q in cat:
            return cat[q]
        for item in cat.values():
            if q == item["name"].lower() or q in item.get("aliases", ()):
                return item
    return None


def resolve_business_tier(item: Any) -> str | None:
    """Resolve a business tier key from a store item dictionary or string."""
    if isinstance(item, dict):
        if item.get("tier"):
            return item["tier"]
        item_id = item.get("id", "")
        item_name = item.get("name", "")
    else:
        item_id = str(item)
        item_name = str(item)

    t_info = resolve_tier(item_id) or resolve_tier(item_id.replace("_", " ")) or resolve_tier(item_name)
    if t_info:
        return t_info["key"]
    return None


async def get_owned_rings(bot: commands.Bot, user_id: int) -> list[tuple[dict, int]]:
    """Return all wedding rings owned by the user as (item_dict, quantity), highest tier first."""
    inventorydb = getattr(bot, "inventorydb", None)
    if not inventorydb:
        return []
    try:
        inv = await inventorydb.get_inventory(int(user_id))
    except Exception:
        return []
    owned: list[tuple[dict, int]] = []
    for item_key, qty in (inv or {}).items():
        if not qty or qty <= 0:
            continue
        item = resolve_store_item(item_key)
        if item and item.get("type") == "ring":
            owned.append((item, int(qty)))
    owned.sort(key=lambda pair: int(pair[0].get("price", 0)), reverse=True)
    return owned


def get_emoji_thumbnail_url(emote_str: str) -> str | None:
    """Resolve an emoji string (Discord custom emoji or Unicode) to an image URL."""
    if not emote_str:
        return None
    m = re.search(r"<(a?):(\w+):(\d+)>", emote_str)
    if m:
        is_animated, _, emoji_id = m.groups()
        ext = "gif" if is_animated else "png"
        return f"https://cdn.discordapp.com/emojis/{emoji_id}.{ext}?size=128"
    cps = [f"{ord(c):x}" for c in emote_str if ord(c) != 0xFE0F and not c.isspace()]
    if cps:
        return f"https://cdnjs.cloudflare.com/ajax/libs/twemoji/14.0.2/72x72/{'-'.join(cps)}.png"
    return None


def build_item_action_card(
    user: discord.User | discord.Member,
    item: dict | None = None,
    title: str = "",
    description: str = "",
    *,
    fields: list[tuple[str, str, bool]] | None = None,
    footer: str | None = "Bloob Economy",
) -> discord.ui.LayoutView:
    """A colourless card for item purchase and use actions: title, the item's emoji, fields and a footer."""
    thumb_url = get_emoji_thumbnail_url(item.get("emote", "")) if item else None
    head = [discord.ui.TextDisplay(f"## {title}"), discord.ui.TextDisplay(f"-# {user.name}")]
    if description:
        head.append(discord.ui.TextDisplay(description))
    children: list[discord.ui.Item] = [
        discord.ui.Section(*head, accessory=discord.ui.Thumbnail(thumb_url)) if thumb_url else head[0]
    ]
    if not thumb_url:
        children.extend(head[1:])
    for fname, fval, _inline in fields or []:
        children.append(discord.ui.Separator())
        children.append(discord.ui.TextDisplay(f"**{fname}**\n{fval}"))
    if footer:
        children.append(discord.ui.TextDisplay(f"-# {footer}"))
    view = discord.ui.LayoutView()
    view.add_item(discord.ui.Container(*children))
    return view


def item_thumbnail(item: dict, *, make_file: bool = False) -> tuple[str | None, discord.File | None]:
    """The item card's picture: its custom emoji, else its local image (attached when `make_file`)."""
    m = re.search(r"<(a?):(\w+):(\d+)>", item.get("emote", ""))
    if m:
        is_animated, _, emoji_id = m.groups()
        return f"https://cdn.discordapp.com/emojis/{emoji_id}.{'gif' if is_animated else 'png'}?size=128", None
    thumb_path = resolve_item_thumbnail_file(item["id"])
    if thumb_path and thumb_path.exists():
        file = discord.File(fp=str(thumb_path), filename=thumb_path.name) if make_file else None
        return f"attachment://{thumb_path.name}", file
    return None, None


async def send_item_action_interaction(
    interaction: discord.Interaction,
    view: discord.ui.LayoutView,
    *,
    ephemeral: bool = True,
) -> None:
    """Deliver an item card in response to an interaction."""
    if interaction.response.is_done():
        await interaction.followup.send(view=view, ephemeral=ephemeral, allowed_mentions=embeds.ALLOWED_MENTIONS)
    else:
        await interaction.response.send_message(
            view=view, ephemeral=ephemeral, allowed_mentions=embeds.ALLOWED_MENTIONS
        )


async def user_has_license(bot: commands.Bot, user_id: int) -> bool:
    """True when the user owns a Business License (or it can't be checked)."""
    businesses = getattr(bot, "businessesdb", None)
    if businesses is None:
        return True
    try:
        return await businesses.has_license(user_id)
    except Exception as e:
        log.warning("Failed to check business license: %s", e)
        return True


class StoreLayoutView(discord.ui.LayoutView):
    """Today's store: compact container with price buttons that open an ephemeral item view.

    Items are per-user and fixed for the IST day (see get_daily_store_items),
    so a refresh or restart does not reroll them mid-day.
    """

    def __init__(
        self,
        cog: Store,
        ctx: commands.Context,
        wallet: int,
        prefix: str = "/",
        has_license: bool = True,
    ):
        super().__init__(timeout=180.0)
        self.cog = cog
        self.ctx = ctx
        self.author = ctx.author
        self.wallet = wallet
        self.prefix = prefix
        # Without a license the Business License is pinned above today's items,
        # since the store is the only place to buy it.
        self.has_license = has_license
        self.message: discord.Message | None = None
        self.daily_items: list[dict] = []
        self.rebuild()

    def rebuild(self) -> None:
        self.clear_items()
        self.daily_items = get_daily_store_items(self.author.id)
        container = discord.ui.Container(accent_colour=STORE_CONTAINER_COLOR)
        container.add_item(discord.ui.TextDisplay(f"### {emote.bloob} Today's store"))
        container.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))

        rows = sorted(self.daily_items, key=lambda it: it.get("num_id", 0))
        if not self.has_license:
            rows.insert(0, priced_item_copy(STORE_ITEMS["business_license"]))

        for idx, item in enumerate(rows, start=1):
            text = f"{idx}. {item['name']}"
            raw_emote = item.get("emote")
            btn_emoji = discord.PartialEmoji.from_str(raw_emote) if raw_emote else None
            button = discord.ui.Button(
                label=f"{item['price']:,}",
                emoji=btn_emoji,
                style=discord.ButtonStyle.secondary,
                custom_id=f"store:view:{item['id']}",
            )
            button.callback = self._item_callback(item)
            container.add_item(discord.ui.Section(discord.ui.TextDisplay(text), accessory=button))

        container.add_item(discord.ui.TextDisplay(f"-# Resets <t:{next_midnight_ist_timestamp()}:R>"))
        self.add_item(container)

    def _item_callback(self, item: dict):
        async def callback(interaction: discord.Interaction) -> None:
            owned = 0
            if hasattr(self.cog.bot, "inventorydb"):
                try:
                    owned = await self.cog.bot.inventorydb.get_item_count(interaction.user.id, item["id"])
                except Exception:
                    log.exception("callback failed")

            detail_view = ItemDetailView(
                self.cog,
                self.ctx,
                item,
                initial_owned=owned,
                store_view=self,
                ephemeral_interaction=interaction,
            )
            _, file = item_thumbnail(item, make_file=True)
            if file:
                await interaction.response.send_message(file=file, view=detail_view, ephemeral=True)
            else:
                await interaction.response.send_message(view=detail_view, ephemeral=True)

        return callback

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author.id:
            await embeds.interaction_respond(
                interaction,
                level="warn",
                description="This store isn't yours. Open your own with `/store`.",
            )
            return False
        return True

    async def refresh(self, interaction: discord.Interaction | None = None) -> None:
        try:
            economy = await self.cog.bot.usersdb.get_gambling_economy(str(self.author.id))
            self.wallet = economy.get("wallet", 0)
            self.has_license = await user_has_license(self.cog.bot, self.author.id)
            self.rebuild()
            if self.message:
                await self.message.edit(view=self)
        except Exception as e:
            log.warning("Failed to refresh store view: %s", e)

    async def on_timeout(self) -> None:
        for child in self.walk_children():
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        try:
            if self.message:
                await self.message.edit(view=self)
        except Exception:
            log.exception("on_timeout failed")


class ItemBuyModal(discord.ui.Modal):
    quantity = discord.ui.TextInput(
        label="Quantity",
        placeholder="How many do you want to buy?",
        default="1",
        min_length=1,
        max_length=10,
        required=True,
    )

    def __init__(self, cog: Store, item: dict, view: ItemDetailView):
        super().__init__(title=f"Buy {item['name']}"[:45])
        self.cog = cog
        self.item = item
        self.view = view

    async def on_submit(self, interaction: discord.Interaction):
        raw_qty = self.quantity.value.strip().replace(",", "")
        try:
            if raw_qty.lower().endswith("k"):
                qty = int(float(raw_qty[:-1]) * 1000)
            elif raw_qty.lower().endswith("m"):
                qty = int(float(raw_qty[:-1]) * 1_000_000)
            else:
                qty = int(raw_qty)

            if qty <= 0:
                return await embeds.interaction_respond(
                    interaction, level="warn", description="Please specify a **valid positive quantity**."
                )
            if qty > 1000:
                return await embeds.interaction_respond(
                    interaction, level="warn", description="You cannot purchase more than **1,000** items at once."
                )
        except (ValueError, OverflowError):
            return await embeds.interaction_respond(
                interaction, level="warn", description="Please enter a **valid numeric quantity**."
            )

        total_cost = self.item.get("price", 0) * qty

        if self.item.get("type") == "license":
            if qty > 1:
                return await embeds.interaction_respond(
                    interaction, level="warn", description="You can only purchase **1** Business License."
                )
            if not hasattr(self.cog.bot, "businessesdb"):
                return await embeds.interaction_respond(
                    interaction, level="warn", description="Business database service is unavailable."
                )
            level = await get_level(self.cog.bot, interaction.user.id)
            if level < LICENSE_LEVEL:
                return await embeds.interaction_respond(
                    interaction,
                    level="warn",
                    description=needs_level_text("buy a Business License", LICENSE_LEVEL, level),
                )
            res = await self.cog.bot.businessesdb.buy_license(interaction.user.id, cost=self.item["price"])
            if not res.get("success"):
                err = res.get("error")
                if err == "already_licensed":
                    return await embeds.interaction_respond(
                        interaction, level="warn", description="You already own a permanent Business License!"
                    )
                if err == "insufficient_wallet":
                    needed = res.get("needed", self.item.get("price", 1_000_000))
                    wallet = res.get("wallet", 0)
                    return await embeds.interaction_respond(
                        interaction,
                        level="warn",
                        description=f"You need **{needed:,}** coins for a **Business License**, but only have **{wallet:,}** in your wallet!",
                    )
                return await embeds.interaction_respond(
                    interaction, level="warn", description=f"Failed to purchase license: {err}"
                )
            prefix = (
                self.view.ctx.prefix
                if hasattr(self.view, "ctx") and getattr(self.view, "ctx", None)
                else (self.cog.bot.command_prefix or ",")
            )
            desc = (
                f"Purchased a **Business License** for **{res['cost']:,}** coins.\n\n"
                f"You now hold a permanent permit to establish, manage, and partner in businesses.\n"
                f"-# Browse available businesses in `/store`."
            )
            card = build_item_action_card(
                interaction.user,
                item=self.item,
                title="Business License Acquired",
                description=desc,
                footer="Bloob Economy",
            )
            await send_item_action_interaction(interaction, card)
            await self.view.refresh(interaction)
            return

        if self.item.get("type") == "business":
            if qty > 1:
                return await embeds.interaction_respond(
                    interaction, level="warn", description="You can only purchase **1** business enterprise at a time."
                )
            if not hasattr(self.cog.bot, "businessesdb"):
                return await embeds.interaction_respond(
                    interaction, level="warn", description="Business database service is unavailable."
                )
            tier_key = self.item.get("tier") or resolve_business_tier(self.item)
            if not tier_key:
                return await embeds.interaction_respond(
                    interaction, level="warn", description="Could not determine business tier."
                )

            res = await self.cog.bot.businessesdb.create_business(
                interaction.user.id, tier_key, cost=self.item["price"]
            )
            if not res.get("success"):
                err = res.get("error")
                prefix = (
                    self.view.ctx.prefix
                    if hasattr(self.view, "ctx") and getattr(self.view, "ctx", None)
                    else (self.cog.bot.command_prefix or ",")
                )
                if err in ("no_license", "needs_license"):
                    return await embeds.interaction_respond(
                        interaction,
                        level="warn",
                        description=f"You need a <:business_license:1578342490967384124> **Business License** before purchasing a commercial enterprise!\n"
                        f"-# Purchase one from `/store` (Cost: {DYNAMIC_PRICES['business_license']:,} coins).",
                    )
                if err in ("already_has_business", "already_own"):
                    curr_name = res.get("business", {}).get("name", "active business")
                    return await embeds.interaction_respond(
                        interaction,
                        level="warn",
                        description=f"You already own or work at **{curr_name}**!\n"
                        f"-# Manage your company with `{prefix}business` or sell it with `{prefix}business sell`.",
                    )
                if err == "insufficient_wallet":
                    needed = res.get("needed", self.item.get("price", 0))
                    wallet = res.get("wallet", 0)
                    return await embeds.interaction_respond(
                        interaction,
                        level="warn",
                        description=f"You need **{needed:,}** coins for **{self.item['name']}**, but only have **{wallet:,}** in your wallet!",
                    )
                return await embeds.interaction_respond(
                    interaction, level="warn", description=f"Failed to establish enterprise: {err}"
                )

            prefix = (
                self.view.ctx.prefix
                if hasattr(self.view, "ctx") and getattr(self.view, "ctx", None)
                else (self.cog.bot.command_prefix or ",")
            )
            biz_data = res.get("business", {})
            biz_name = biz_data.get("name", self.item["name"])
            cost = res.get("cost", self.item["price"])
            desc = (
                f"Founded **{biz_name}** for **{cost:,}** coins.\n\n"
                f"-# Run `/business` to manage your company or `/business work` to clock in."
            )
            card = build_item_action_card(
                interaction.user,
                item=self.item,
                title="Business Established",
                description=desc,
                fields=[
                    ("Business", biz_name, True),
                    ("Revenue", _get_business_description(tier_key), True),
                ],
                footer="Bloob Economy",
            )
            await send_item_action_interaction(interaction, card)
            await self.view.refresh(interaction)
            return

        if self.item.get("category") == "server":
            if not interaction.guild:
                return await embeds.interaction_respond(
                    interaction, level="warn", description="Server store items can only be purchased inside a server."
                )
            if hasattr(self.cog.bot, "guildsdb") and self.cog.bot.guildsdb:
                enabled = await self.cog.bot.guildsdb.is_server_store_enabled(interaction.guild.id)
                if not enabled:
                    return await embeds.interaction_respond(
                        interaction,
                        level="warn",
                        description="Server items are turned off in this server.\n"
                        "-# Someone with Manage Server can turn them on with `/store server enable`.",
                    )

        if not hasattr(self.cog.bot, "economydb"):
            return await embeds.interaction_respond(
                interaction, level="warn", description="Economy service is currently unavailable."
            )

        # Enforce level-based shared power item slot limit (1 at lvl 1 .. 10 at lvl 10+)
        if self.item.get("id") in POWER_ITEM_IDS and hasattr(self.cog.bot, "inventorydb") and self.cog.bot.inventorydb:
            level = await get_level(self.cog.bot, interaction.user.id)
            limit = power_slot_limit(level)
            inv = await self.cog.bot.inventorydb.get_inventory(interaction.user.id)
            used = count_power_items(inv)
            if used + qty > limit:
                remaining = max(0, limit - used)
                if limit < MAX_POWER_SLOTS:
                    hint = (
                        f"-# Power items (`forcenick`, `uwuify`, `padlock`, `landmine`, `fake_id`, `robber_mask`) "
                        f"share slots. Level up (`/economy level`) for +1 slot per level (up to **{MAX_POWER_SLOTS}**), "
                        f"or use/sell existing items."
                    )
                else:
                    hint = (
                        f"-# Power items (`forcenick`, `uwuify`, `padlock`, `landmine`, `fake_id`, `robber_mask`) "
                        f"are capped at **{MAX_POWER_SLOTS}** total. Use or sell existing items to make room."
                    )
                return await embeds.interaction_respond(
                    interaction,
                    level="warn",
                    description=f"Not enough power item space! You're using **{used}/{limit}** slots "
                    f"(Level **{level}** — room for **{remaining}** more).\n{hint}",
                )

        # Check ONLY wallet balance (not bank balance)
        economy = await self.cog.bot.usersdb.get_gambling_economy(str(interaction.user.id))
        wallet = economy.get("wallet", 0)

        if wallet < total_cost:
            return await embeds.interaction_respond(
                interaction,
                level="warn",
                description=f"You need **{total_cost:,}** coins for **{qty:,}x {self.item['name']}**, but only have **{wallet:,}** in your wallet!",
            )

        deduct_res = await self.cog.bot.economydb.atomic_deduct_wallet(interaction.user.id, total_cost)
        if not deduct_res.get("success"):
            curr_wallet = int(deduct_res.get("wallet", 0))
            return await embeds.interaction_respond(
                interaction,
                level="warn",
                description=f"You need **{total_cost:,}** coins for **{qty:,}x {self.item['name']}**, but only have **{curr_wallet:,}** in your wallet!",
            )

        try:
            await self.cog.bot.inventorydb.add_item(interaction.user.id, self.item["id"], qty)
        except Exception:
            await self.cog.bot.economydb.add_wallet(interaction.user.id, total_cost)
            raise

        qty_str = f"**{qty:,}x** " if qty > 1 else ""
        hint = (
            "-# Propose with `/family marry` to attach this ring."
            if self.item.get("type") == "ring"
            else f"-# View your bag with `/store inventory` or use items with `/store use {self.item['num_id']}`."
        )
        desc = f"Purchased {qty_str}**{self.item['name']}** for **{total_cost:,}** coins.\n\n{hint}"
        card = build_item_action_card(
            interaction.user,
            item=self.item,
            title="Item Purchased",
            description=desc,
            fields=[
                ("Quantity", f"{qty:,}x", True),
                ("Total Paid", f"{BLOOBCOINS_EMOTE} {total_cost:,}", True),
            ],
            footer="Bloob Economy",
        )
        await send_item_action_interaction(interaction, card)
        await self.view.refresh(interaction)


class ItemSellModal(discord.ui.Modal):
    quantity = discord.ui.TextInput(
        label="Quantity",
        placeholder="How many do you want to sell? (or 'all')",
        default="1",
        min_length=1,
        max_length=10,
        required=True,
    )

    def __init__(self, cog: Store, item: dict, view: ItemDetailView):
        super().__init__(title=f"Sell {item['name']}"[:45])
        self.cog = cog
        self.item = item
        self.view = view

    async def on_submit(self, interaction: discord.Interaction):
        if not is_item_sellable(self.item):
            return await embeds.interaction_respond(
                interaction, level="warn", description=f"**{self.item['name']}** cannot be sold."
            )

        owned = await self.cog.bot.inventorydb.get_item_count(interaction.user.id, self.item["id"])
        if owned <= 0:
            return await embeds.interaction_respond(
                interaction, level="warn", description=f"You do not own any **{self.item['name']}** in your inventory!"
            )

        raw_qty = self.quantity.value.strip().lower().replace(",", "")
        if raw_qty in ("all", "max"):
            qty = owned
        else:
            try:
                qty = int(raw_qty)
                if qty <= 0:
                    return await embeds.interaction_respond(
                        interaction, level="warn", description="Please specify a **valid positive quantity**."
                    )
            except ValueError:
                return await embeds.interaction_respond(
                    interaction, level="warn", description="Please enter a **valid numeric quantity**."
                )

        if owned < qty:
            return await embeds.interaction_respond(
                interaction,
                level="warn",
                description=f"You only have **{owned:,}x {self.item['name']}** in your inventory! (Requested: {qty:,})",
            )

        sell_price = get_sell_price(self.item)
        total_payout = sell_price * qty

        removed = await self.cog.bot.inventorydb.remove_item(interaction.user.id, self.item["id"], qty)
        if not removed:
            return await embeds.interaction_respond(
                interaction, level="warn", description="Failed to remove items from inventory. Please try again."
            )

        try:
            await self.cog.bot.economydb.add_wallet(interaction.user.id, total_payout)
        except Exception:
            await self.cog.bot.inventorydb.add_item(interaction.user.id, self.item["id"], qty)
            raise

        success_card = build_item_action_card(
            user=interaction.user,
            item=self.item,
            title="Item Sold",
            description=f"Sold **{qty:,}x {self.item['name']}** for **{total_payout:,}** coins.",
            fields=[
                ("Quantity", f"{qty:,}x", True),
                ("Payout", f"{BLOOBCOINS_EMOTE} {total_payout:,}", True),
            ],
            footer="Bloob Economy",
        )
        await send_item_action_interaction(interaction, success_card, ephemeral=True)
        await self.view.refresh(interaction)


class ItemUseModal(discord.ui.Modal):
    quantity = discord.ui.TextInput(
        label="Quantity",
        placeholder="How many do you want to use? (or 'all')",
        default="1",
        min_length=1,
        max_length=10,
        required=True,
    )

    def __init__(self, cog: Store, item: dict, view: ItemDetailView):
        super().__init__(title=f"Use {item['name']}"[:45])
        self.cog = cog
        self.item = item
        self.view = view

    async def on_submit(self, interaction: discord.Interaction):
        owned = await self.cog.bot.inventorydb.get_item_count(interaction.user.id, self.item["id"])
        if owned <= 0:
            return await embeds.interaction_respond(
                interaction,
                level="warn",
                description=f"You don't own any **{self.item['name']}** in your inventory to use.",
            )

        raw_qty = self.quantity.value.strip().lower().replace(",", "")
        if raw_qty in ("all", "max"):
            qty = str(owned)
        else:
            try:
                parsed_qty = int(raw_qty)
                if parsed_qty <= 0:
                    return await embeds.interaction_respond(
                        interaction, level="warn", description="Please specify a **valid positive quantity**."
                    )
                qty = str(parsed_qty)
            except ValueError:
                return await embeds.interaction_respond(
                    interaction, level="warn", description="Please enter a **valid numeric quantity**."
                )

        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)

        used = await self.cog._execute_use(self.view.ctx, item_query=self.item["id"], rest=qty)
        await self.view.refresh()
        if used:
            await embeds.interaction_respond(
                interaction, level="success", description=f"Used **{qty}x {self.item['name']}**."
            )
        else:
            try:
                await interaction.delete_original_response()
            except Exception:
                log.exception("on_submit failed")


class ItemDetailView(discord.ui.LayoutView):
    def __init__(
        self,
        cog: Store,
        ctx: commands.Context,
        item: dict,
        initial_owned: int = 0,
        timeout: float = 180.0,
        store_view: StoreLayoutView | None = None,
        ephemeral_interaction: discord.Interaction | None = None,
    ):
        super().__init__(timeout=timeout)
        self.cog = cog
        self.ctx = ctx
        self.author = ctx.author
        self.item = item
        self.owned = initial_owned
        self.store_view = store_view
        self.ephemeral_interaction = ephemeral_interaction
        self.message: discord.Message | None = None

        self.buy_btn = discord.ui.Button(
            label="buy",
            style=discord.ButtonStyle.secondary,
        )
        self.sell_btn = discord.ui.Button(
            label="sell",
            style=discord.ButtonStyle.secondary,
        )
        self.use_btn = discord.ui.Button(
            label="use",
            style=discord.ButtonStyle.secondary,
        )

        self.buy_btn.callback = self.on_buy
        self.sell_btn.callback = self.on_sell
        self.use_btn.callback = self.on_use

        self.row = discord.ui.ActionRow(self.buy_btn, self.sell_btn, self.use_btn)
        self.rebuild(initial_owned)

    def rebuild(self, owned: int) -> None:
        """Redraw the card for `owned` copies: the item's details, then the buy / sell / use buttons."""
        self.clear_items()
        title = f"## ID {self.item['num_id']} | {self.item['name']}"
        head: list[discord.ui.Item] = [
            discord.ui.TextDisplay(title),
            discord.ui.TextDisplay(f"-# {self.author.name}"),
        ]
        quote = self.item.get("text")
        if quote:
            clean_quote = quote.strip().strip('"')
            head.append(discord.ui.TextDisplay(f'> "{clean_quote}"'))

        thumb_url, _ = item_thumbnail(self.item)
        children: list[discord.ui.Item] = (
            [discord.ui.Section(*head, accessory=discord.ui.Thumbnail(thumb_url))] if thumb_url else head
        )

        fields = [("Information", self.item.get("description", "No description provided."))]
        fields.append(("Price", f"{self.item.get('price', 0):,}"))
        if is_item_sellable(self.item):
            fields.append(("Sell Value (50%)", f"{get_sell_price(self.item):,}"))
        if "holders" in self.item:
            fields.append(("Owners", f"{self.item.get('holders', 0)}"))
        item_name_lower = self.item["name"].lower()
        plural = f"{item_name_lower}s" if not item_name_lower.endswith("s") else item_name_lower
        fields.append(("Inventory", f"{owned:,} {plural}" if owned != 1 else f"{owned:,} {item_name_lower}"))
        for name, value in fields:
            children.append(discord.ui.Separator())
            children.append(discord.ui.TextDisplay(f"**{name}**\n{value}"))

        children.append(discord.ui.Separator())
        children.append(self.row)
        self.add_item(discord.ui.Container(*children))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author.id:
            await embeds.interaction_respond(
                interaction,
                level="deny",
                description="This isn't your item menu to manage!",
            )
            return False
        return True

    async def on_buy(self, interaction: discord.Interaction):
        if self.item.get("price", 0) <= 0:
            return await embeds.interaction_respond(
                interaction, level="warn", description=f"**{self.item['name']}** is not available for purchase."
            )
        if self.item.get("category") == "server":
            if not interaction.guild:
                return await embeds.interaction_respond(
                    interaction, level="warn", description="Server items can only be bought inside a server."
                )
            enabled = False
            if getattr(self.cog.bot, "guildsdb", None):
                enabled = await self.cog.bot.guildsdb.is_server_store_enabled(interaction.guild.id)
            if not enabled:
                return await embeds.interaction_respond(
                    interaction,
                    level="warn",
                    description="Server items are turned off in this server.\n"
                    "-# Someone with Manage Server can turn them on with `/store server enable`.",
                )
        await interaction.response.send_modal(ItemBuyModal(self.cog, self.item, self))

    async def on_sell(self, interaction: discord.Interaction):
        if not is_item_sellable(self.item):
            return await embeds.interaction_respond(
                interaction, level="warn", description=f"**{self.item['name']}** cannot be sold."
            )
        owned = 0
        if hasattr(self.cog.bot, "inventorydb"):
            owned = await self.cog.bot.inventorydb.get_item_count(interaction.user.id, self.item["id"])
        if owned <= 0:
            return await embeds.interaction_respond(
                interaction,
                level="warn",
                description=f"You do not own any **{self.item['name']}** in your inventory to sell!",
            )
        await interaction.response.send_modal(ItemSellModal(self.cog, self.item, self))

    async def on_use(self, interaction: discord.Interaction):
        item_type = self.item.get("type", "item")
        if item_type == "ring":
            return await embeds.interaction_respond(
                interaction,
                level="warn",
                description=f"**{self.item['name']}** cannot be used directly. Propose with `/family marry` and choose it in the proposal form.",
            )
        if item_type in ("license", "business"):
            return await embeds.interaction_respond(
                interaction,
                level="warn",
                description=f"**{self.item['name']}** activates automatically when purchased.",
            )
        if item_type == "server_command":
            usage = (
                f"/store use {self.item['id']} @user <nickname>"
                if self.item["id"] == "forcenick"
                else f"/store use {self.item['id']} @user"
            )
            return await embeds.interaction_respond(
                interaction,
                level="warn",
                description=f"This item requires a target member. Run `{usage}`.",
            )
        owned = 0
        if hasattr(self.cog.bot, "inventorydb"):
            owned = await self.cog.bot.inventorydb.get_item_count(interaction.user.id, self.item["id"])
        if owned <= 0:
            return await embeds.interaction_respond(
                interaction,
                level="warn",
                description=f"You don't own any **{self.item['name']}** in your inventory to use.",
            )
        await interaction.response.send_modal(ItemUseModal(self.cog, self.item, self))

    async def refresh(self, interaction: discord.Interaction | None = None):
        try:
            owned = 0
            if hasattr(self.cog.bot, "inventorydb"):
                owned = await self.cog.bot.inventorydb.get_item_count(self.author.id, self.item["id"])
            self.owned = owned
            self.rebuild(owned)
            if self.ephemeral_interaction is not None:
                await self.ephemeral_interaction.edit_original_response(view=self)
            else:
                msg = (interaction.message if (interaction and interaction.message) else None) or self.message
                if msg:
                    await msg.edit(view=self)
            if self.store_view is not None:
                await self.store_view.refresh(interaction)
        except Exception as e:
            log.error(f"[ItemDetailView] refresh error: {e}", exc_info=True)

    async def on_timeout(self):
        try:
            self.buy_btn.disabled = self.sell_btn.disabled = self.use_btn.disabled = True
            if self.ephemeral_interaction is not None:
                await self.ephemeral_interaction.edit_original_response(view=self)
            elif self.message:
                await self.message.edit(view=self)
        except Exception:
            log.exception("on_timeout failed")


class Store(commands.Cog):
    """Store commands for purchasing and managing items using coins."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self) -> None:
        if self.bot.pg:
            # Enforce level-based power item caps for existing inventories, refunding excess at 50%
            try:
                await reconcile_power_inventories(self.bot)
            except Exception as e:
                log.warning("Failed to reconcile over-cap power inventories: %s", e)

        # Invalidate cached economy keys in Redis
        if self.bot.redis and getattr(self.bot.redis, "enabled", False):
            try:
                await self.bot.redis.delete_pattern("economy:*")
            except Exception as e:
                log.warning("Failed to flush cached economy keys in Redis: %s", e)

    # ---------------------------------------------------------------- Store / Shop
    @commands.hybrid_group(
        name="store",
        fallback="browse",
        aliases=["shop"],
        description="View items available for purchase with coins",
        extras={
            "bot": "none",
            "syntax": "{prefix}store",
            "example": "{prefix}store",
        },
        invoke_without_command=True,
    )
    async def store(self, ctx: commands.Context) -> None:
        """Display the daily store: 6 random items, resets at midnight IST."""
        wallet = 0
        economy = await self.bot.usersdb.get_gambling_economy(str(ctx.author.id))
        wallet = economy.get("wallet", 0)

        has_license = await user_has_license(self.bot, ctx.author.id)
        view = StoreLayoutView(self, ctx, wallet, prefix=ctx.prefix, has_license=has_license)
        view.message = await ctx.send(view=view)

    @store.command(
        name="server",
        aliases=["guild", "enabl"],
        description="Enable or disable server items in the daily store for this server",
        extras={
            "bot": "none",
            "syntax": "{prefix}store server <enable|disable>",
            "example": "{prefix}store server enable",
        },
    )
    @app_commands.describe(action="Turn server items on or off (leave empty to see the current setting)")
    @app_commands.choices(
        action=[
            app_commands.Choice(name="Enable", value="enable"),
            app_commands.Choice(name="Disable", value="disable"),
        ]
    )
    async def store_server(self, ctx: commands.Context, action: str | None = None) -> None:
        """Toggle whether server items in the daily store can be bought in this server."""
        if not ctx.guild:
            return await embeds.warn(ctx, "This command can only be used in a server.")

        if not (ctx.author.guild_permissions.manage_guild or ctx.author.guild_permissions.administrator):
            return await embeds.warn(ctx, "You need the **Manage Server** permission to configure the Server Store.")

        if not self.bot.guildsdb:
            return await embeds.warn(ctx, "Guild database service is currently unavailable.")

        # Check if the subcommand was invoked via alias 'enabl' directly (e.g. ,store server enabl)
        if ctx.invoked_with == "enabl" and not action:
            action = "enable"

        if not action:
            current = await self.bot.guildsdb.is_server_store_enabled(ctx.guild.id)
            status_text = "enabled" if current else "disabled"
            return await embeds.default(
                ctx,
                f"Server items in the daily store are currently **{status_text}** in **{ctx.guild.name}**.\n"
                f"-# Use `{ctx.prefix}store server enable` or `{ctx.prefix}store server disable` to toggle.",
            )

        act = action.lower().strip()
        if act in ("enable", "enabl", "on", "true", "1"):
            await self.bot.guildsdb.set_server_store_enabled(ctx.guild.id, True)
            return await embeds.success(
                ctx,
                f"Successfully **enabled** server items for **{ctx.guild.name}**!\n"
                f"-# Members can now buy server items that appear in their daily store in `{ctx.prefix}store`.",
            )
        elif act in ("disable", "disabl", "off", "false", "0"):
            await self.bot.guildsdb.set_server_store_enabled(ctx.guild.id, False)
            return await embeds.success(
                ctx,
                f"Successfully **disabled** server items for **{ctx.guild.name}**.\n"
                f"-# Server items in the daily store can no longer be bought in `{ctx.prefix}store`.",
            )
        else:
            return await embeds.warn(
                ctx,
                f"Invalid option `{action}`. Please use `{ctx.prefix}store server enable` or `{ctx.prefix}store server disable`.",
            )

    # ---------------------------------------------------------------- Inventory
    @store.command(
        name="inventory",
        aliases=["bag"],
        description="View your owned items and charges",
        extras={
            "bot": "none",
            "syntax": "{prefix}store inventory [user]",
            "example": "{prefix}store inventory",
        },
    )
    @app_commands.describe(user="Whose inventory to view (defaults to yours)")
    async def inventory(self, ctx: commands.Context, *, user: discord.Member | None = None) -> None:
        """Display owned inventory items with their IDs."""
        if user:
            found = await self.bot.find.member(ctx.guild, user) if ctx.guild else None
            if not found or not found.found:
                return await embeds.warn(ctx, "User not found.")
            target = found.result
        else:
            target = ctx.author

        inv = await self.bot.inventorydb.get_inventory(target.id)
        owned_list = []
        for item_key, qty in inv.items():
            if qty <= 0:
                continue
            item_info = resolve_store_item(item_key)
            if item_info:
                num_id = item_info.get("num_id", 999)
                emote = item_info.get("emote") or ""
                name = item_info.get("name", item_key)
            else:
                num_id = 999
                emote = ""
                name = item_key.replace("_", " ").title()
            owned_list.append((num_id, emote, name, qty))

        if not owned_list:
            owner_text = "You do not" if target.id == ctx.author.id else f"**{target.name}** does not"
            return await embeds.warn(ctx, f"{owner_text} own any items yet!\nVisit the store with `{ctx.prefix}store`.")

        owned_list.sort(key=lambda x: (x[0], x[2]))

        level = await get_level(self.bot, target.id)
        power_used = count_power_items(inv)
        power_limit = power_slot_limit(level)

        lines = [
            f"**ID {num_id}.** {f'{emote} ' if emote else ''}**{name}** - x{qty:,}"
            for num_id, emote, name, qty in owned_list
        ]

        title = "Your Inventory" if target.id == ctx.author.id else f"{target.name}'s Inventory"
        body = (
            f"**{title}**\n"
            f"-# Power Slots: **{power_used}/{power_limit}** (Level {level} · max {MAX_POWER_SLOTS})\n\n"
            + "\n".join(lines)
        )
        body += f"\n-# Use {ctx.prefix}store use <ID or name> [amount] to use an item"
        await cv2.reply(ctx, cv2.text_card(body))

    @store.command(
        name="item",
        aliases=["iteminfo", "itemview"],
        description="Show full details, quote, and stats of an item",
        extras={
            "bot": "attach_files",
            "syntax": "{prefix}store item (item ID or name)",
            "example": "{prefix}store item 301",
        },
    )
    @app_commands.rename(item_query="item")
    @app_commands.describe(item_query="Item ID or name")
    async def item_info(self, ctx: commands.Context, *, item_query: str | None = None) -> None:
        """Display comprehensive details, quote, and stats of an item with interactive action buttons."""
        if not item_query:
            return await show_command_help(ctx)

        item = resolve_priced_item(item_query)
        if not item:
            return await embeds.warn(
                ctx,
                f"Item **{item_query}** not found in the store! Check `{ctx.prefix}store` or `{ctx.prefix}store inventory`.",
            )

        owned = 0
        try:
            owned = await self.bot.inventorydb.get_item_count(ctx.author.id, item["id"])
        except Exception:
            log.exception("item_info failed")

        view = ItemDetailView(self, ctx, item, initial_owned=owned)
        _, file = item_thumbnail(item, make_file=True)
        if file:
            msg = await ctx.send(file=file, view=view)
        else:
            msg = await ctx.send(view=view)
        view.message = msg

    @store.command(
        name="sell",
        description="Sell an item from your inventory",
        extras={
            "bot": "none",
            "syntax": "{prefix}store sell (item ID or name) [amount]",
            "example": "{prefix}store sell 301",
        },
    )
    @app_commands.rename(item_query="item", amount_str="amount")
    @app_commands.describe(item_query="Item ID or name from your inventory", amount_str="How many to sell, or 'all'")
    async def item_sell(
        self, ctx: commands.Context, item_query: str | None = None, amount_str: str | None = None
    ) -> None:
        """Sell an item from your inventory for coins."""
        if not item_query:
            return await show_command_help(ctx)

        item = resolve_priced_item(item_query)
        if not item:
            return await embeds.warn(ctx, f"Item **{item_query}** not found in the store! Check `{ctx.prefix}store`.")

        if not is_item_sellable(item):
            return await embeds.warn(ctx, "You cannot sell this item.")

        amount = 1
        if amount_str:
            clean_amt = amount_str.lower().strip().replace(",", "")
            if clean_amt in ("all", "max"):
                owned = await self.bot.inventorydb.get_item_count(ctx.author.id, item["id"])
                amount = max(1, owned)
            else:
                try:
                    amount = int(clean_amt)
                    if amount <= 0:
                        return await embeds.warn(ctx, "Quantity must be at least **1**!")
                except ValueError:
                    return await embeds.warn(ctx, "Please specify a valid numeric quantity.")

        owned = await self.bot.inventorydb.get_item_count(ctx.author.id, item["id"])
        if owned < amount:
            return await embeds.warn(
                ctx,
                f"You only have **{owned:,}x** of **{item['name']}** in your inventory! (Requested: {amount:,})",
            )

        sell_price = get_sell_price(item)
        total_payout = sell_price * amount

        removed = await self.bot.inventorydb.remove_item(ctx.author.id, item["id"], amount)
        if not removed:
            return await embeds.warn(
                ctx,
                "Failed to remove item(s) from inventory. Please try again.",
            )

        try:
            await self.bot.economydb.add_wallet(ctx.author.id, total_payout)
        except Exception:
            await self.bot.inventorydb.add_item(ctx.author.id, item["id"], amount)
            raise
        card = build_item_action_card(
            user=ctx.author,
            item=item,
            title="Item Sold",
            description=f"Sold **{amount:,}x {item['name']}** for {BLOOBCOINS_EMOTE} **{total_payout:,}** coins.",
            footer="Bloob Economy",
        )
        return await ctx.send(view=card, allowed_mentions=embeds.ALLOWED_MENTIONS)

    # ---------------------------------------------------------------- Use Item
    @store.command(
        name="use",
        description="Use or consume an item from your inventory",
        extras={
            "bot": "manage_nicknames",
            "syntax": "{prefix}store use (item ID or name) [amount/target] [extra]",
            "example": "{prefix}store use forcenick @user meowman",
        },
    )
    @app_commands.rename(item_query="item", rest="details")
    @app_commands.describe(
        item_query="Item ID or name from your inventory", rest="Amount, target member or extra text the item needs"
    )
    async def use(self, ctx: commands.Context, item_query: str | None = None, *, rest: str | None = None) -> None:
        """Use an item from your inventory."""
        await self._execute_use(ctx, item_query=item_query, rest=rest)

    async def _execute_use(
        self, ctx: commands.Context, item_query: str | None = None, *, rest: str | None = None
    ) -> bool:
        """Execute item consumption/activation. Returns True if an item was used."""
        if not item_query:
            await show_command_help(ctx)
            return False

        # Handle attempts to activate counterfeit items
        clean_q = item_query.lower().strip()
        if clean_q.startswith("counterfeit"):
            sub_q = clean_q
            if sub_q.startswith("counterfeit_"):
                sub_q = sub_q[12:].strip()
            elif sub_q.startswith("counterfeit "):
                sub_q = sub_q[12:].strip()
            else:
                sub_q = sub_q.replace("counterfeit", "").strip()

            base_item = resolve_store_item(sub_q) if sub_q else None
            if base_item:
                counterfeit_id = f"counterfeit_{base_item['id']}"
                counterfeit_name = f"Counterfeit {base_item['name']}"
            else:
                counterfeit_id = clean_q
                counterfeit_name = clean_q.replace("_", " ").title()

            owned = await self.bot.inventorydb.get_item_count(ctx.author.id, counterfeit_id)
            if owned <= 0:
                await embeds.warn(ctx, f"You do not own **{counterfeit_name}** in your inventory.")
                return False

            await self.bot.inventorydb.remove_item(ctx.author.id, counterfeit_id, 1)
            await embeds.warn(
                ctx,
                f"You tried to use **{counterfeit_name}**, but it fell apart in your hands.\n"
                f"Nothing happened, and the fake item was consumed.",
            )
            return True

        item = resolve_store_item(item_query)
        if not item:
            await embeds.warn(
                ctx, f"Item **{item_query}** not found in the store. Check `/store inventory` for owned IDs."
            )
            return False

        item_id = item["id"]
        item_type = item.get("type", "item")

        # 1. Non-consumable / auto-consumed items via `use`
        if item_type == "ring":
            await embeds.warn(
                ctx,
                f"**{item['name']}** cannot be used directly.\n"
                f"Propose with `/family marry` and choose this ring in the proposal form.",
            )
            return False

        if item_id == "forcenick":
            if not ctx.guild:
                await embeds.warn(ctx, "This item can only be used inside a server.")
                return False
            owned = await self.bot.inventorydb.get_item_count(ctx.author.id, "forcenick")
            if owned <= 0:
                await embeds.warn(
                    ctx,
                    "You do not have any **Force Nickname** tokens in your inventory.\n"
                    "-# Buy one from `/store` for **337,500** coins.",
                )
                return False
            if not rest:
                await embeds.warn(
                    ctx,
                    "Specify a member and a nickname to lock.\nUsage: `/store use forcenick @user <new nickname>`",
                )
                return False
            parts = rest.split(None, 1)
            target_arg = parts[0]
            nickname = parts[1].strip() if len(parts) > 1 else None
            if not nickname:
                await embeds.warn(
                    ctx,
                    "Specify the new nickname to apply.\nUsage: `/store use forcenick @user <new nickname>`",
                )
                return False
            if len(nickname) > 32:
                await embeds.warn(ctx, "Nicknames cannot exceed **32** characters.")
                return False

            result = await self.bot.find.member(ctx.guild, target_arg)
            if not result.found:
                await embeds.warn(ctx, result.error)
                return False
            target_member = result.result

            if target_member.bot:
                await embeds.warn(ctx, "You cannot force a bot's nickname.")
                return False

            if target_member.id == ctx.guild.owner_id or target_member == ctx.guild.owner:
                await embeds.warn(ctx, "You cannot force the server owner's nickname.")
                return False
            if await self.bot.perms.isfakeowner(ctx.guild.id, target_member.id):
                await embeds.warn(ctx, "You cannot force the fake owner's nickname.")
                return False

            target_perms = getattr(target_member, "guild_permissions", None)
            target_has_admin = getattr(target_perms, "administrator", False) if target_perms else False
            target_roles = [r.id for r in target_member.roles] if hasattr(target_member, "roles") else []
            target_fake_admin = (
                await self.bot.guildsdb.has_fake_permission(str(ctx.guild.id), target_roles, "administrator")
                if (target_roles and self.bot.guildsdb)
                else False
            )
            if target_has_admin or target_fake_admin:
                await embeds.warn(ctx, "You cannot force the nickname of an administrator.")
                return False

            if ctx.guild.me.top_role <= target_member.top_role:
                await embeds.warn(ctx, "I do not have sufficient permissions to change that member's nickname.")
                return False

            try:
                await target_member.edit(nick=nickname, reason=f"Forcenick by {ctx.author} (via store token)")
            except (discord.Forbidden, discord.HTTPException) as e:
                await embeds.warn(ctx, f"Failed to update nickname: {e}")
                return False

            duration = 300
            expires_at = datetime.now(UTC) + timedelta(seconds=duration)
            guild_id = str(ctx.guild.id)
            user_id = str(target_member.id)
            if self.bot.guildsdb:
                await self.bot.guildsdb.add_forcenick(guild_id, user_id, nickname, expires_at=expires_at)

            await self.bot.inventorydb.remove_item(ctx.author.id, "forcenick", 1)

            guild_obj = ctx.guild
            target_id_int = target_member.id

            async def _auto_unforcenick():
                await asyncio.sleep(duration)
                try:
                    if not (self.bot.guildsdb):
                        return
                    removed = await self.bot.guildsdb.remove_forcenick_if_match(guild_id, user_id, nickname, expires_at)
                    if not removed:
                        return
                    member = guild_obj.get_member(target_id_int)
                    if member is None:
                        try:
                            member = await guild_obj.fetch_member(target_id_int)
                        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                            return
                    if member and member.nick == nickname:
                        try:
                            await member.edit(nick=None, reason="Forcenick token expired")
                        except (discord.Forbidden, discord.HTTPException, discord.NotFound):
                            pass
                except Exception:
                    log.exception("_auto_unforcenick failed")

            asyncio.create_task(_auto_unforcenick())

            card = build_item_action_card(
                user=ctx.author,
                item=item,
                title="Nickname Locked",
                description=(
                    f"{target_member.mention}'s nickname is locked to `{nickname}` for **5 minutes**, "
                    f"then resets to default."
                ),
                fields=[
                    ("Target", target_member.mention, True),
                    ("Nickname", f"`{nickname}`", True),
                    ("Duration", "5 minutes", True),
                    ("Expires", f"<t:{int(expires_at.timestamp())}:R>", True),
                    ("Consumed", "1x Force Nickname", False),
                ],
                footer="Bloob Store",
            )
            await ctx.send(view=card, allowed_mentions=embeds.ALLOWED_MENTIONS)
            return True

        if item_id == "uwuify":
            if not ctx.guild:
                await embeds.warn(ctx, "This item can only be used inside a server.")
                return False
            owned = await self.bot.inventorydb.get_item_count(ctx.author.id, "uwuify")
            if owned <= 0:
                await embeds.warn(
                    ctx,
                    "You do not have any **Uwuify** tokens in your inventory.\n"
                    "-# Buy one from `/store` for **180,000** coins.",
                )
                return False
            if not rest:
                await embeds.warn(
                    ctx,
                    "Specify a member to uwuify.\nUsage: `/store use uwuify @user`",
                )
                return False
            target_arg = rest.split()[0]
            result = await self.bot.find.member(ctx.guild, target_arg)
            if not result.found:
                await embeds.warn(ctx, result.error)
                return False
            target_member = result.result

            if target_member.id == ctx.author.id:
                await embeds.warn(ctx, "You cannot uwuify yourself.")
                return False
            if target_member.bot:
                await embeds.warn(ctx, "You cannot uwuify bots.")
                return False

            if target_member.id == ctx.guild.owner_id or target_member == ctx.guild.owner:
                await embeds.warn(ctx, "You cannot uwuify the server owner.")
                return False
            if await self.bot.perms.isfakeowner(ctx.guild.id, target_member.id):
                await embeds.warn(ctx, "You cannot uwuify the fake owner.")
                return False

            target_perms = getattr(target_member, "guild_permissions", None)
            target_has_admin = getattr(target_perms, "administrator", False) if target_perms else False
            target_roles = [r.id for r in target_member.roles] if hasattr(target_member, "roles") else []
            target_fake_admin = (
                await self.bot.guildsdb.has_fake_permission(str(ctx.guild.id), target_roles, "administrator")
                if (target_roles and self.bot.guildsdb)
                else False
            )
            if target_has_admin or target_fake_admin:
                await embeds.warn(ctx, "You cannot uwuify an administrator.")
                return False

            guild_id = str(ctx.guild.id)
            user_id = str(target_member.id)

            is_uwu = await self.bot.guildsdb.has_text_transform(guild_id, user_id, "uwu")
            if is_uwu:
                await embeds.warn(ctx, f"**{target_member.name}** is already uwuified.")
                return False

            expires_at = datetime.now(UTC) + timedelta(seconds=60)
            await self.bot.guildsdb.add_text_transform(guild_id, user_id, "uwu", expires_at=expires_at)

            await self.bot.inventorydb.remove_item(ctx.author.id, "uwuify", 1)

            async def _auto_unuwu():
                await asyncio.sleep(60)
                try:
                    await self.bot.guildsdb.remove_text_transform(guild_id, user_id, "uwu")
                except Exception:
                    log.exception("_auto_unuwu failed")

            asyncio.create_task(_auto_unuwu())

            card = build_item_action_card(
                user=ctx.author,
                item=item,
                title="Uwuify Active",
                description=f"{target_member.mention}'s messages will be converted to uwu speech for **60 seconds**.",
                fields=[
                    ("Target", target_member.mention, True),
                    ("Duration", "60 seconds", True),
                    ("Expires", f"<t:{int(expires_at.timestamp())}:R>", True),
                    ("Consumed", "1x Uwuify Potion", False),
                ],
                footer="Bloob Store",
            )
            await ctx.send(view=card, allowed_mentions=embeds.ALLOWED_MENTIONS)
            return True

        amount_str = rest
        if item_type not in ("banknote", "buff", "equipment", "lootbox"):
            await embeds.warn(ctx, f"**{item['name']}** cannot be used this way.")
            return False

        amount = 1
        if amount_str:
            clean_amt = amount_str.lower().strip().replace(",", "")
            if clean_amt in ("all", "max"):
                owned = await self.bot.inventorydb.get_item_count(ctx.author.id, item_id)
                amount = max(1, owned)
            else:
                try:
                    amount = int(clean_amt)
                    if amount <= 0:
                        await show_command_help(ctx)
                        return False
                except ValueError:
                    await show_command_help(ctx)
                    return False

        # 2. Pre-validate item-specific usage limits
        if item_id in ("padlock", "landmine", "fake_id", "robber_mask", "coin_bomb", "developer_box"):
            if amount > 1:
                await embeds.warn(ctx, f"You can only use **1x** {item['name']} at a time.")
                return False

        # 3. Atomic deduction: verify ownership and deduct in a single locked transaction
        removed = await self.bot.inventorydb.remove_item(ctx.author.id, item_id, amount)
        if not removed:
            owned = await self.bot.inventorydb.get_item_count(ctx.author.id, item_id)
            await embeds.warn(
                ctx,
                f"You only own **{owned:,}x {item['name']}** (requested {amount:,}).\n"
                f"-# Visit `/store` to pick up more.",
            )
            return False

        # 4. Apply consumable effect (with refund if effect execution fails)
        try:
            # Banknotes
            if item_type == "banknote":
                cap_bonus = item.get("capacity_bonus", 100_000)
                total_bonus = cap_bonus * amount
                new_cap = await self.bot.economydb.add_bank_capacity(ctx.author.id, total_bonus)
                card = build_item_action_card(
                    user=ctx.author,
                    item=item,
                    title="Banknote Redeemed",
                    description=f"Redeemed **{amount:,}x {item['name']}** and expanded your bank storage.",
                    fields=[
                        ("Capacity Added", f"+{total_bonus:,} coins", True),
                        ("New Bank Limit", f"{new_cap:,} coins", True),
                        ("Used", f"{amount:,}x", True),
                    ],
                    footer="Bloob Economy",
                )
                await ctx.send(view=card, allowed_mentions=embeds.ALLOWED_MENTIONS)
                return True

            # Equipment
            if item_type == "equipment" and item_id == "coin_bomb":
                import random

                from commands.fun.economy._coinbomb import COIN_BOMB_EMOTE, CoinBombDropView

                drop_amount = random.randint(10_000, 600_000)
                view = CoinBombDropView(
                    bot=self.bot,
                    amount=drop_amount,
                    dropped_by=ctx.author.id,
                    author_name=ctx.author.name,
                )
                content = (
                    f"{COIN_BOMB_EMOTE} **{ctx.author.name}** set off a **Coin Bomb** worth **{drop_amount:,}** coins.\n"
                    f"Claim the coins below before it detonates."
                )
                msg = await ctx.send(content=content, view=view)
                view.message = msg
                return True

            # LootBox
            if item_type == "lootbox" and item_id == "developer_box":
                import random

                coins_reward = random.randint(500_000, 3_000_000)
                await self.bot.economydb.add_wallet(ctx.author.id, coins_reward)
                level = await get_level(self.bot, ctx.author.id)
                inv = await self.bot.inventorydb.get_inventory(ctx.author.id)
                if count_power_items(inv) < power_slot_limit(level):
                    bonus_candidates = ["bronze_banknote", "padlock", "landmine", "fake_id"]
                else:
                    bonus_candidates = ["bronze_banknote"]
                bonus_key = random.choice(bonus_candidates)
                bonus_item = STORE_ITEMS.get(bonus_key)
                await self.bot.inventorydb.add_item(ctx.author.id, bonus_key, 1)
                bonus_emote = f"{bonus_item['emote']} " if bonus_item and bonus_item.get("emote") else ""
                bonus_name = bonus_item["name"] if bonus_item else bonus_key
                card = build_item_action_card(
                    user=ctx.author,
                    item=item,
                    title="Developer Box Opened",
                    description="You cracked open a **Developer Box** and claimed the loot inside.",
                    fields=[
                        ("Coins Found", f"{BLOOBCOINS_EMOTE} +{coins_reward:,}", True),
                        ("Bonus Item", f"{bonus_emote}1x {bonus_name}", True),
                    ],
                    footer="Bloob Economy",
                )
                await ctx.send(view=card, allowed_mentions=embeds.ALLOWED_MENTIONS)
                return True

            # Buffs
            if item_type == "buff":
                if item_id == "padlock":
                    duration = 86400 * amount
                    exp = await self.bot.inventorydb.activate_buff(ctx.author.id, "padlock", duration)
                    exp_ts = int(exp.timestamp()) if exp else int(time.time() + duration)
                    card = build_item_action_card(
                        user=ctx.author,
                        item=item,
                        title="Padlock Active",
                        description="Your wallet is locked and protected against robbery attempts.",
                        fields=[
                            ("Duration", f"{amount * 24} hours", True),
                            ("Expires", f"<t:{exp_ts}:R>", True),
                            ("Consumed", f"{amount:,}x Padlock", True),
                        ],
                        footer="Bloob Economy",
                    )
                    await ctx.send(view=card, allowed_mentions=embeds.ALLOWED_MENTIONS)
                    return True
                elif item_id == "landmine":
                    duration = 86400 * amount
                    exp = await self.bot.inventorydb.activate_buff(ctx.author.id, "landmine", duration)
                    exp_ts = int(exp.timestamp()) if exp else int(time.time() + duration)
                    card = build_item_action_card(
                        user=ctx.author,
                        item=item,
                        title="Landmine Armed",
                        description="A **Landmine** is hidden around your wallet. Robbers now have a **50% chance** to blow up.",
                        fields=[
                            ("Duration", f"{amount * 24} hours", True),
                            ("Expires", f"<t:{exp_ts}:R>", True),
                            ("Consumed", f"{amount:,}x Landmine", True),
                        ],
                        footer="Bloob Economy",
                    )
                    await ctx.send(view=card, allowed_mentions=embeds.ALLOWED_MENTIONS)
                    return True
                elif item_id == "fake_id":
                    duration = 86400 * amount
                    exp = await self.bot.inventorydb.activate_buff(ctx.author.id, "fake_id", duration)
                    exp_ts = int(exp.timestamp()) if exp else int(time.time() + duration)
                    card = build_item_action_card(
                        user=ctx.author,
                        item=item,
                        title="Fake ID Active",
                        description="Your identity is masked. You are now hidden from the robbery target list.",
                        fields=[
                            ("Duration", f"{amount * 24} hours", True),
                            ("Expires", f"<t:{exp_ts}:R>", True),
                            ("Consumed", f"{amount:,}x Fake ID", True),
                        ],
                        footer="Bloob Economy",
                    )
                    await ctx.send(view=card, allowed_mentions=embeds.ALLOWED_MENTIONS)
                    return True
                elif item_id == "robber_mask":
                    duration = 43200 * amount
                    exp = await self.bot.inventorydb.activate_buff(ctx.author.id, "robber_mask", duration)
                    exp_ts = int(exp.timestamp()) if exp else int(time.time() + duration)
                    card = build_item_action_card(
                        user=ctx.author,
                        item=item,
                        title="Robber Mask Active",
                        description="Your name is hidden on robbery and bank raid alerts sent to targets.",
                        fields=[
                            ("Duration", f"{amount * 12} hours", True),
                            ("Expires", f"<t:{exp_ts}:R>", True),
                            ("Consumed", f"{amount:,}x Robber Mask", True),
                        ],
                        footer="Bloob Economy",
                    )
                    await ctx.send(view=card, allowed_mentions=embeds.ALLOWED_MENTIONS)
                    return True

        except Exception:
            await self.bot.inventorydb.add_item(ctx.author.id, item_id, amount)
            await embeds.warn(ctx, "An error occurred while applying the item effect. Your item has been refunded.")
            return False

        return False


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Store(bot))
