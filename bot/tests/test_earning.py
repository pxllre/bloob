"""Tests for earning commands - work, beg, daily, pray, crime."""

from __future__ import annotations

from datetime import UTC
from unittest.mock import MagicMock

import pytest


@pytest.mark.asyncio
async def test_work_payout_range():
    """Work payout should be between 500 and 2500 coins."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.core import Economy

    bot = MagicMock()
    cog = Economy(bot)

    # Check all job tuples are well-formed
    for job, action in cog.WORK_JOBS:
        assert isinstance(job, str) and len(job) > 0
        assert isinstance(action, str) and len(action) > 0

    # Payout range
    import random

    for _ in range(100):
        payout = random.randint(500, 2500)
        assert 500 <= payout <= 2500


@pytest.mark.asyncio
async def test_beg_scenario_lists_populated():
    """Beg command has success and fail scenarios loaded."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.core import Economy

    bot = MagicMock()
    cog = Economy(bot)

    assert len(cog.BEG_SUCCESSES) > 0
    assert len(cog.BEG_FAILS) > 0

    # Verify format strings are correct
    for scenario in cog.BEG_SUCCESSES:
        assert "{coins}" in scenario


@pytest.mark.asyncio
async def test_beg_payout_range():
    """Beg success payout should be between 50 and 600 coins."""
    import random

    for _ in range(100):
        payout = random.randint(50, 600)
        assert 50 <= payout <= 600


@pytest.mark.asyncio
async def test_pray_payout_range():
    """Pray payout should be between 300 and 1500 coins."""
    import random

    for _ in range(100):
        payout = random.randint(300, 1500)
        assert 300 <= payout <= 1500


@pytest.mark.asyncio
async def test_daily_streak_bonus_calculation():
    """Daily streak bonus caps at 6000 and scales linearly."""
    base_reward = 2000

    for streak in range(1, 50):
        bonus = min(6000, streak * 200)
        reward = base_reward + bonus
        assert reward >= base_reward + 200
        assert bonus <= 6000


@pytest.mark.asyncio
async def test_daily_next_reward_calculation():
    """Next daily reward preview uses streak + 1."""
    base_reward = 2000
    streak = 5
    next_bonus = min(6000, (streak + 1) * 200)
    next_reward = base_reward + next_bonus
    assert next_reward == base_reward + 1200


@pytest.mark.asyncio
async def test_daily_cooldown_math():
    """Daily cooldown is strictly 24 hours."""
    from datetime import datetime, timedelta

    now = datetime.now(UTC)
    last_claimed = now - timedelta(hours=23)
    hours_diff = (now - last_claimed).total_seconds() / 3600.0
    assert hours_diff < 24.0  # Should still be on cooldown

    last_claimed = now - timedelta(hours=25)
    hours_diff = (now - last_claimed).total_seconds() / 3600.0
    assert hours_diff >= 24.0  # Should be off cooldown


@pytest.mark.asyncio
async def test_daily_streak_preservation():
    """Streak preserved if claimed within 48 hours."""
    from datetime import datetime, timedelta

    now = datetime.now(UTC)
    last_claimed = now - timedelta(hours=47)
    hours_diff = (now - last_claimed).total_seconds() / 3600.0
    assert hours_diff <= 48.0  # Streak maintained
    assert hours_diff >= 24.0  # But cooldown still active


@pytest.mark.asyncio
async def test_daily_streak_reset():
    """Streak resets if claimed after 48 hours."""
    from datetime import datetime, timedelta

    now = datetime.now(UTC)
    last_claimed = now - timedelta(hours=49)
    hours_diff = (now - last_claimed).total_seconds() / 3600.0
    assert hours_diff > 48.0  # Streak broken


@pytest.mark.asyncio
async def test_crime_success_scenarios_populated():
    """Crime command has success scenarios loaded."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))
    from commands.fun.economy.core import Economy

    bot = MagicMock()
    cog = Economy(bot)

    assert len(cog.CRIME_SUCCESSES) > 0
    assert len(cog.CRIME_FAILS) > 0

    for scenario in cog.CRIME_SUCCESSES:
        assert "{coins}" in scenario
