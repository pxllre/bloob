"""Tests for global command sync preserving Discord's Activity Entry Point command (type 4)."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ext import commands

BOT_DIR = Path(__file__).resolve().parent.parent / "adore"
if str(BOT_DIR) not in sys.path:
    sys.path.insert(0, str(BOT_DIR))

from events.ready import build_global_sync_payload, sync_global  # noqa: E402


def test_build_global_sync_payload_preserves_entry_point():
    tree_payload = [{"name": "play", "type": 1, "description": "Play a song"}]
    existing = [
        {"id": "1", "application_id": "99", "name": "play", "type": 1, "description": "Old"},
        {
            "id": "2",
            "application_id": "99",
            "version": "3",
            "name": "launch",
            "type": 4,
            "handler": 2,
            "description": "Launch an activity",
            "integration_types": [0, 1],
            "contexts": [0, 1, 2],
            "dm_permission": True,
        },
    ]

    result = build_global_sync_payload(tree_payload, existing)

    assert len(result) == 2
    assert result[0] == tree_payload[0]
    assert result[1] == {
        "name": "launch",
        "type": 4,
        "handler": 2,
        "integration_types": [0, 1],
        "contexts": [0, 1, 2],
        "description": "Launch an activity",
    }


def test_build_global_sync_payload_adds_nothing_without_entry_point():
    tree_payload = [{"name": "play", "type": 1, "description": "Play a song"}]
    existing = [{"id": "1", "name": "play", "type": 1, "description": "Play a song"}]

    result = build_global_sync_payload(tree_payload, existing)

    assert result == tree_payload


@pytest.mark.asyncio
async def test_sync_global_upserts_tree_and_entry_point():
    bot = commands.Bot(command_prefix=",", intents=discord.Intents.none())
    bot._connection.application_id = 123456789

    @bot.tree.command(name="ping", description="Check latency")
    async def ping(interaction: discord.Interaction):
        pass

    bot.http = MagicMock()
    bot.http.get_global_commands = AsyncMock(
        return_value=[
            {
                "id": "777",
                "application_id": "123456789",
                "name": "launch",
                "type": 4,
                "handler": 2,
                "description": "Launch bloob",
                "integration_types": [0, 1],
                "contexts": [0, 1, 2],
            }
        ]
    )
    bot.http.bulk_upsert_global_commands = AsyncMock(side_effect=lambda app_id, payload: payload)

    synced = await sync_global(bot)

    bot.http.get_global_commands.assert_awaited_once_with(123456789)
    bot.http.bulk_upsert_global_commands.assert_awaited_once()
    sent_payload = bot.http.bulk_upsert_global_commands.call_args.kwargs["payload"]
    assert any(cmd["name"] == "ping" and cmd["type"] == 1 for cmd in sent_payload)
    assert any(cmd["name"] == "launch" and cmd["type"] == 4 and cmd["handler"] == 2 for cmd in sent_payload)
    assert len(synced) == 2
