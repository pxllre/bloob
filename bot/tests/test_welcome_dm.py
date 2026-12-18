"""bloob presence's welcome DM (events/welcome_dm.py)."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from events.welcome_dm import BANNER, ActivityButton, WelcomeCard, WelcomeDM
from services.status_site import SiteError
from utils.constants import WEBSITE_URL


def _cog(next_welcome, send=None):
    channel = SimpleNamespace(send=send or AsyncMock())
    bot = SimpleNamespace(create_dm=AsyncMock(return_value=channel))
    cog = WelcomeDM(bot)
    cog.site = SimpleNamespace(enabled=True, next_welcome=next_welcome)
    return cog, bot, channel


def test_card_has_the_banner_and_both_buttons():
    view = WelcomeCard()
    sent = json.dumps(view.to_components())
    assert view.is_persistent()
    assert BANNER.is_file() and f"attachment://{BANNER.name}" in sent
    assert "welcome:activity" in sent and WEBSITE_URL in sent


@pytest.mark.asyncio
async def test_activity_button_opens_the_activity():
    interaction = SimpleNamespace(response=SimpleNamespace(launch_activity=AsyncMock()))
    await ActivityButton().callback(interaction)
    interaction.response.launch_activity.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_welcomes_the_next_account():
    cog, bot, channel = _cog(AsyncMock(return_value=42))
    await WelcomeDM.welcome_next.coro(cog)
    assert bot.create_dm.await_args.args[0].id == 42
    assert isinstance(channel.send.await_args.kwargs["view"], WelcomeCard)
    assert channel.send.await_args.kwargs["file"].filename == BANNER.name


@pytest.mark.asyncio
async def test_nobody_new_closed_dms_or_site_down_is_quiet():
    cog, bot, _ = _cog(AsyncMock(return_value=None))
    await WelcomeDM.welcome_next.coro(cog)
    bot.create_dm.assert_not_awaited()
    cog, bot, _ = _cog(AsyncMock(side_effect=SiteError("down")))
    await WelcomeDM.welcome_next.coro(cog)
    bot.create_dm.assert_not_awaited()
    closed = discord.Forbidden(Mock(status=403, reason="Forbidden"), "Cannot send messages to this user")
    cog, _, channel = _cog(AsyncMock(return_value=42), AsyncMock(side_effect=closed))
    await WelcomeDM.welcome_next.coro(cog)
    channel.send.assert_awaited_once()
