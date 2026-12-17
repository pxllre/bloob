"""Tests for store commands - buying, formatting, inventory."""

from __future__ import annotations

import pytest


@pytest.mark.asyncio
async def test_format_compact_num():
    """Compact number formatter should produce readable strings."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.store import _format_compact_num

    assert _format_compact_num(500) == "500"
    assert _format_compact_num(2500) == "2.5k"
    assert _format_compact_num(10000) == "10k"
    assert _format_compact_num(1500000) == "1.5M"
    assert _format_compact_num(1000000) == "1M"


@pytest.mark.asyncio
async def test_store_categories_defined():
    """Store items should be spread over categories, including banknotes."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.store import STORE_ITEMS

    categories = {item["category"] for item in STORE_ITEMS.values()}
    assert len(categories) > 1
    assert "banknote" in categories


@pytest.mark.asyncio
async def test_business_description_generation():
    """Business store descriptions should mention rate ranges."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.store import _get_business_description

    desc = _get_business_description("lemonade_stand")
    assert "coins/hr" in desc or "Passive business revenue" in desc


@pytest.mark.asyncio
async def test_store_item_prices_positive():
    """All store items should have positive prices."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.store import STORE_ITEMS

    for item in STORE_ITEMS.values():
        price = item.get("price", 0)
        assert price > 0, f"Item {item.get('name')} has non-positive price"


@pytest.mark.asyncio
async def test_store_items_have_required_fields():
    """Every store item must have name, price, and category."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.store import STORE_ITEMS

    required = {"name", "price", "category"}
    for item in STORE_ITEMS.values():
        missing = required - set(item.keys())
        assert not missing, f"Item missing fields: {missing}"


def test_power_slot_limit_progression():
    """Level 1 -> 1 slot, level 2 -> 2 slots, ..., capped at 10 for level 10+."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy._level import MAX_POWER_SLOTS, level_up_text, power_slot_limit

    assert power_slot_limit(0) == 1
    assert power_slot_limit(1) == 1
    assert power_slot_limit(2) == 2
    assert power_slot_limit(5) == 5
    assert power_slot_limit(10) == MAX_POWER_SLOTS == 10
    assert power_slot_limit(25) == 10

    assert "2/10" in level_up_text(2, 1)
    assert "10/10" in level_up_text(10, 9)
    assert "Power item capacity" not in level_up_text(12, 11)


def test_plan_power_trim_keeps_highest_value_and_refunds_50_percent():
    """Over-cap users keep items up to their level cap and get 50% back for sold excess."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy._level import count_power_items, plan_power_trim
    from commands.fun.economy.store import DYNAMIC_PRICES, STORE_ITEMS, get_sell_price, is_item_sellable

    # Level 1 user holding 3 forcenick + 4 uwuify + 2 padlock + 5 bronze_banknote
    inv = {
        "forcenick": 3,
        "uwuify": 4,
        "padlock": 2,
        "bronze_banknote": 5,  # non-power item must be ignored
    }
    assert count_power_items(inv) == 9

    kept, sold, refund = plan_power_trim(inv, level=1, price_lookup=lambda k: DYNAMIC_PRICES[k])
    # Highest price among held powers is forcenick (337,500) -> keeps 1 forcenick
    assert kept == {"forcenick": 1}
    assert sold == {"forcenick": 2, "uwuify": 4, "padlock": 2}
    expected_refund = (
        2 * int(DYNAMIC_PRICES["forcenick"] * 0.5)
        + 4 * int(DYNAMIC_PRICES["uwuify"] * 0.5)
        + 2 * int(DYNAMIC_PRICES["padlock"] * 0.5)
    )
    assert refund == expected_refund

    # Level 2 user holding 1 forcenick + 1 uwuify is within cap -> nothing sold
    kept2, sold2, refund2 = plan_power_trim(
        {"forcenick": 1, "uwuify": 1}, level=2, price_lookup=lambda k: DYNAMIC_PRICES[k]
    )
    assert kept2 == {"forcenick": 1, "uwuify": 1}
    assert sold2 == {}
    assert refund2 == 0

    # Level 15 user still hard-capped at 10
    kept3, sold3, refund3 = plan_power_trim({"forcenick": 15}, level=15, price_lookup=lambda k: DYNAMIC_PRICES[k])
    assert kept3 == {"forcenick": 10}
    assert sold3 == {"forcenick": 5}
    assert refund3 == 5 * int(DYNAMIC_PRICES["forcenick"] * 0.5)

    # Power items are sellable at 50% dynamic price; banknotes are not
    assert is_item_sellable(STORE_ITEMS["forcenick"]) is True
    assert is_item_sellable(STORE_ITEMS["uwuify"]) is True
    assert is_item_sellable(STORE_ITEMS["padlock"]) is True
    assert is_item_sellable(STORE_ITEMS["bronze_banknote"]) is False
    assert get_sell_price(STORE_ITEMS["forcenick"]) == int(DYNAMIC_PRICES["forcenick"] * 0.5)


@pytest.mark.asyncio
async def test_reconcile_power_inventories_trims_and_is_idempotent():
    """reconcile_power_inventories trims over-cap users, refunds 50% to wallet, and is idempotent."""
    import sys
    from pathlib import Path
    from types import SimpleNamespace

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.store import DYNAMIC_PRICES, reconcile_power_inventories

    # Fake in-memory DB state
    # User 1: level 1 (xp=0), owns 5 forcenick + 3 uwuify -> keep 1 forcenick, sell 4 fn + 3 uwu
    # User 2: level 2 (xp=50), owns 1 forcenick + 1 padlock -> already compliant (2 <= 2)
    items_db: dict[tuple[int, str], int] = {
        (1, "forcenick"): 5,
        (1, "uwuify"): 3,
        (2, "forcenick"): 1,
        (2, "padlock"): 1,
    }
    xp_db: dict[int, int] = {1: 0, 2: 50}
    wallets: dict[int, int] = {1: 1000, 2: 5000}

    class FakeTx:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class FakeConn:
        def transaction(self):
            return FakeTx()

        async def fetch(self, sql, uid, power_list):
            return [
                {"item_id": iid, "quantity": qty}
                for (u, iid), qty in items_db.items()
                if u == uid and iid in power_list and qty > 0
            ]

        async def execute(self, sql, *args):
            if "UPDATE user_economy_items" in sql:
                qty, uid, iid = args
                items_db[(uid, iid)] = qty
            elif "DELETE FROM user_economy_items" in sql:
                uid, iid = args
                items_db.pop((uid, iid), None)
            elif "INSERT INTO user_gambling_economy" in sql:
                uid, refund = args
                wallets[uid] = wallets.get(uid, 0) + refund

    class FakeAcquire:
        async def __aenter__(self):
            return FakeConn()

        async def __aexit__(self, *args):
            return False

    class FakePool:
        async def execute(self, sql, *args):
            return "OK"

        async def fetch(self, sql, power_list):
            return [
                {"user_id": u, "item_id": iid, "quantity": qty, "xp": xp_db.get(u, 0)}
                for (u, iid), qty in items_db.items()
                if iid in power_list and qty > 0
            ]

        def acquire(self):
            return FakeAcquire()

    bot = SimpleNamespace(pg=SimpleNamespace(pool=FakePool()))

    stats = await reconcile_power_inventories(bot)
    assert stats["users_trimmed"] == 1
    assert stats["items_sold"] == 7
    expected_refund = 4 * int(DYNAMIC_PRICES["forcenick"] * 0.5) + 3 * int(DYNAMIC_PRICES["uwuify"] * 0.5)
    assert stats["coins_refunded"] == expected_refund
    assert items_db == {(1, "forcenick"): 1, (2, "forcenick"): 1, (2, "padlock"): 1}
    assert wallets[1] == 1000 + expected_refund
    assert wallets[2] == 5000

    # Second run must be a no-op (idempotent)
    stats2 = await reconcile_power_inventories(bot)
    assert stats2 == {"users_trimmed": 0, "items_sold": 0, "coins_refunded": 0}
    assert wallets[1] == 1000 + expected_refund
