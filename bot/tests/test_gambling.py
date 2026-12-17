"""Tests for gambling commands - coinflip, slots, dice, blackjack, mines."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _make_mock_ctx(user_id: int = 123456789, wallet: int = 50000):
    ctx = MagicMock()
    ctx.author.id = user_id
    ctx.author.display_name = "TestUser"
    ctx.author.display_avatar.url = "https://cdn.discordapp.com/avatars/123/abc.png"
    ctx.author.mention = "<@123456789>"
    ctx.guild = None
    ctx.prefix = ","
    ctx.send = AsyncMock()
    ctx.reply = AsyncMock()
    ctx.typing = MagicMock()
    ctx.typing.return_value.__aenter__ = AsyncMock()
    ctx.typing.return_value.__aexit__ = AsyncMock()
    ctx.bot = MagicMock()
    ctx.bot.economydb = MagicMock()
    ctx.bot.economydb.get_economy = AsyncMock(return_value={"wallet": wallet, "bank": 0})
    ctx.bot.economydb.atomic_deduct_wallet = AsyncMock(return_value={"success": True, "wallet": wallet})
    ctx.bot.economydb.add_wallet = AsyncMock(return_value=wallet + 1000)
    ctx.bot.economydb.log_event = AsyncMock(return_value=1)
    ctx.bot.find = MagicMock()
    ctx.bot.find.user = AsyncMock()
    return ctx


# ---------------------------------------------------------------------------
# Coinflip
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_coinflip_parse_amount_all():
    """Coinflip should accept 'all' as bet amount."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.core import parse_amount

    result = parse_amount("all", current_wallet=5000)
    assert result == 5000


@pytest.mark.asyncio
async def test_coinflip_parse_amount_half():
    """Coinflip should accept 'half' as bet amount."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.core import parse_amount

    result = parse_amount("half", current_wallet=5000)
    assert result == 2500


@pytest.mark.asyncio
async def test_coinflip_parse_amount_percentage():
    """Coinflip should accept percentage bets."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.core import parse_amount

    result = parse_amount("50%", current_wallet=10000)
    assert result == 5000


@pytest.mark.asyncio
async def test_coinflip_parse_amount_k_shorthand():
    """Coinflip should accept 'k' shorthand."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.core import parse_amount

    result = parse_amount("5k", current_wallet=100000)
    assert result == 5000


@pytest.mark.asyncio
async def test_coinflip_parse_amount_m_shorthand():
    """Coinflip should accept 'm' shorthand."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.core import parse_amount

    result = parse_amount("2m", current_wallet=5000000)
    assert result == 2_000_000


@pytest.mark.asyncio
async def test_coinflip_parse_amount_invalid():
    """Coinflip should reject invalid amounts."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.core import parse_amount

    assert parse_amount("abc", current_wallet=10000) is None
    assert parse_amount("-100", current_wallet=10000) is None
    assert parse_amount("0", current_wallet=10000) is None


# ---------------------------------------------------------------------------
# Slots
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_slots_multiplier_tiers():
    """Slot multipliers should match documented tiers."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.core import mine_multiplier

    # These are slot multipliers from the code comments
    assert mine_multiplier(9, 3, 1) == 1.17  # ~1.17 rounded
    assert mine_multiplier(9, 3, 6) == 2.0  # max capped at 2.0


# ---------------------------------------------------------------------------
# Mines
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_mine_multiplier_scales_correctly():
    """Mine multiplier increases with revealed tiles."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.core import mine_multiplier

    assert mine_multiplier(9, 3, 0) == 0.0
    assert mine_multiplier(9, 3, 3) == 1.5
    assert mine_multiplier(9, 3, 6) == 2.0  # capped


@pytest.mark.asyncio
async def test_mine_payout_formula():
    """Mine payout respects the 2x bet cap."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.core import mine_payout

    assert mine_payout(1000, 0.0) == 0
    assert mine_payout(1000, 1.5) == 1500
    assert mine_payout(1000, 2.0) == 2000
    assert mine_payout(1000, 3.0) == 2000  # capped at 2x


# ---------------------------------------------------------------------------
# Blackjack
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_blackjack_hand_calculation():
    """BJ hand calculator handles aces correctly."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.core import _calculate_bj_hand

    # Ace + 8 = 19 (soft)
    total, soft = _calculate_bj_hand([("A", "♠"), ("8", "♥")])
    assert total == 19
    assert soft is True

    # Ace + King = 21 (blackjack)
    total, soft = _calculate_bj_hand([("A", "♠"), ("K", "♥")])
    assert total == 21

    # 10 + 5 + Ace = 16 (ace reduces from 11 to 1)
    total, soft = _calculate_bj_hand([("10", "♠"), ("5", "♥"), ("A", "♦")])
    assert total == 16

    # Bust hand
    total, soft = _calculate_bj_hand([("10", "♠"), ("10", "♥"), ("5", "♦")])
    assert total == 25


@pytest.mark.asyncio
async def test_blackjack_card_values():
    """Face cards are worth 10, Aces are 1 (or 11 in hand calc)."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.core import _bj_card_value

    assert _bj_card_value("J") == 10
    assert _bj_card_value("Q") == 10
    assert _bj_card_value("K") == 10
    assert _bj_card_value("A") == 1
    assert _bj_card_value("7") == 7


# ---------------------------------------------------------------------------
# Dice
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_opposed_dice_respects_winner():
    """Opposed dice always makes the predetermined winner roll higher."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.core import opposed_dice

    for _ in range(50):
        p1, p2, p_total, c1, c2, c_total = opposed_dice(player_wins=True)
        assert p_total > c_total
        assert 2 <= p_total <= 12
        assert 2 <= c_total <= 12

    for _ in range(50):
        p1, p2, p_total, c1, c2, c_total = opposed_dice(player_wins=False)
        assert c_total > p_total
        assert 2 <= p_total <= 12
        assert 2 <= c_total <= 12


# ---------------------------------------------------------------------------
# Macro / Rhythm
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_cadence_locked_detects_macro():
    """Cadence lock detects fixed-delay betting patterns."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.core import cadence_locked

    # Normal human gaps (variable)
    human_gaps = [3.1, 4.5, 2.8, 5.2, 3.9, 4.1, 3.3, 4.8, 3.5, 4.0]
    assert cadence_locked(human_gaps) is False

    # Macro gaps (all ~5.0s within tolerance)
    macro_gaps = [5.0, 5.1, 4.9, 5.0, 5.1, 4.9, 5.0, 5.0, 4.9, 5.1]
    assert cadence_locked(macro_gaps) is True


@pytest.mark.asyncio
async def test_roll_player_win_is_fifty_fifty():
    """Player win chance should be 50% over large sample."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.core import roll_player_win

    wins = sum(1 for _ in range(10000) if roll_player_win())
    ratio = wins / 10000
    assert 0.47 <= ratio <= 0.53, f"Win ratio {ratio} is outside expected 50% range"
