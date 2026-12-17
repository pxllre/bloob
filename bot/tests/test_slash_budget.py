"""Slash command budget.

Discord allows 100 top-level slash commands per bot; bloob's own cap is 99 (see CLAUDE.md).
Context menus have separate limits: 15 message commands and 15 user commands.
This loads every cog into a bare bot, the same way main.py's loader does, and counts the tree.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import MagicMock

import discord
import pytest
from discord import app_commands
from discord.ext import commands

BOT_DIR = Path(__file__).resolve().parent.parent / "adore"

SLASH_CAP = 99
CONTEXT_MENU_CAP = 15
# Discord's Activity Entry Point ("Launch", type 4) counts against the 100 top-level command limit.
ENTRY_POINT_COMMANDS = 1


def _extensions() -> list[str]:
    exts = []
    for folder in ("events", "handlers", "commands"):
        for path in sorted((BOT_DIR / folder).rglob("*.py")):
            if path.name.startswith("_") or path.name == "decorators.py":
                continue
            ext = ".".join(path.relative_to(BOT_DIR).with_suffix("").parts)
            if ext in (
                "commands.utility.presence",
                "events.template_feed",
            ):  # only on the bloob presence bot, like main.py
                continue
            exts.append(ext)
    return exts


@pytest.mark.asyncio
async def test_slash_command_budget(monkeypatch):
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
    # Background loops wait for the bot to be ready; never let them start.
    bot.wait_until_ready = asyncio.Event().wait

    failures = []
    for ext in _extensions():
        try:
            await bot.load_extension(ext)
        except commands.NoEntryPointError:
            pass
        except Exception as e:
            failures.append(f"{ext}: {e!r}")
    assert not failures, "Cogs failed to load:\n" + "\n".join(failures)

    tree = bot.tree.get_commands()
    slash = [c for c in tree if isinstance(c, app_commands.Command | app_commands.Group)]
    message_menus = [
        c for c in tree if isinstance(c, app_commands.ContextMenu) and c.type is discord.AppCommandType.message
    ]
    user_menus = [c for c in tree if isinstance(c, app_commands.ContextMenu) and c.type is discord.AppCommandType.user]

    total_slash = len(slash) + ENTRY_POINT_COMMANDS
    print(
        f"slash: {total_slash}/{SLASH_CAP} ({len(slash)} + {ENTRY_POINT_COMMANDS} entry point), "
        f"message menus: {len(message_menus)}, user menus: {len(user_menus)}"
    )
    assert total_slash <= SLASH_CAP, f"{total_slash} top-level slash commands, cap is {SLASH_CAP}"
    assert len(message_menus) <= CONTEXT_MENU_CAP
    assert len(user_menus) <= CONTEXT_MENU_CAP
