"""Hybrid groups whose own callback does real work need a slash ``fallback=``.

Discord can't invoke a slash group itself, so without one the group's callback
(an interactive manager, a solid role colour ...) is unreachable as a slash command.
"""

from __future__ import annotations

import asyncio
import sys
from unittest.mock import MagicMock

import discord
import pytest
from discord import app_commands
from discord.ext import commands
from test_slash_budget import BOT_DIR, _extensions

FALLBACKS = [
    "role color set",
    "role has list",
    "server invites count",
]


@pytest.mark.asyncio
async def test_group_callbacks_reachable_as_slash(monkeypatch):
    monkeypatch.chdir(BOT_DIR)
    if str(BOT_DIR) not in sys.path:
        sys.path.insert(0, str(BOT_DIR))

    bot = commands.Bot(command_prefix=",", intents=discord.Intents.none())
    bot.config = MagicMock()
    # main.Bot always has these; None means not connected, as before setup_hook fills them in.
    for name in (
        "pg",
        "redis",
        "usersdb",
        "guildsdb",
        "economydb",
        "inventorydb",
        "businessesdb",
        "giveawaysdb",
        "familydb",
        "phonedb",
        "moderation",
        "telemetry",
    ):
        setattr(bot, name, None)
    bot.wait_until_ready = asyncio.Event().wait
    for ext in _extensions():
        try:
            await bot.load_extension(ext)
        except commands.NoEntryPointError:
            pass

    missing = []
    for path in FALLBACKS:
        root, *rest = path.split()
        node = bot.tree.get_command(root)
        for part in rest:
            node = node.get_command(part) if isinstance(node, app_commands.Group) else None
        if not isinstance(node, app_commands.Command):
            missing.append(path)
    assert not missing, f"Missing slash fallbacks: {missing}"

    # The whole tree must still serialise (25-subcommand limit, option names ...).
    for cmd in bot.tree.get_commands():
        cmd.to_dict(bot.tree)


def test_pin_accepts_ids_and_links():
    if str(BOT_DIR) not in sys.path:
        sys.path.insert(0, str(BOT_DIR))
    from commands.moderation.actions.pin import _message_id

    assert _message_id("1234567890123456789") == 1234567890123456789
    assert _message_id("https://discord.com/channels/1/2/1234567890123456789") == 1234567890123456789
    with pytest.raises(ValueError):
        _message_id("hello")
