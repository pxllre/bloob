"""Giveaway panels stay under Discord's 40-component limit, and the card, variables and requirements work."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

BOT_DIR = Path(__file__).resolve().parent.parent / "adore"
if str(BOT_DIR) not in sys.path:
    sys.path.insert(0, str(BOT_DIR))

NOW = datetime.now(UTC)
USER = 42


def _giveaway(i: int, *, ended: bool = False) -> dict:
    return {
        "message_id": 1000 + i,
        "guild_id": 1,
        "channel_id": 2,
        "host_id": USER,
        "host_ids": [USER, 43],
        "prize": f"Prize {i}",
        "winners_count": 2,
        "ends_at": NOW + timedelta(hours=1),
        "ended": ended,
        "cancelled": False,
        "color": "ff0000",
        "image_url": "https://x/y.png",
        "thumbnail_url": None,
        "description": "Desc",
        "required_role_ids": [5, 6],
        "allowed_role_ids": [7],
        "min_level": 3,
        "max_level": 20,
        "winner_ids": [],
        "emoji": None,
        "entry": "reaction",
        "message": "{embed}{description: hi}",
        "end_message": None,
        "win_message": "gg",
        "hide_winners": True,
        "award_role_ids": [8],
        "account_age_days": 30,
        "server_stay_days": 7,
    }


def _preset(i: int) -> dict:
    return {
        "id": i,
        "guild_id": 1,
        "name": f"Preset {i}",
        "enabled": i % 2 == 0,
        "prize": "Nitro",
        "description": "d",
        "winners": 3,
        "win_message": "gg",
        "duration": "24h",
        "hide_winners": False,
        "emoji": None,
        "entry": "default",
        "message": None,
        "end_message": "x",
        "color": "00ff00",
        "image_url": None,
        "thumbnail_url": None,
        "min_level": 2,
        "max_level": 0,
        "account_age_days": 10,
        "server_stay_days": 5,
        "required_role_ids": [1, 2, 3],
        "award_role_ids": [4],
    }


class FakeDb:
    def __init__(self, running=8, ended=8, presets=10):
        self.rows = [_giveaway(i) for i in range(running)]
        self.old = [_giveaway(100 + i, ended=True) for i in range(ended)]
        self.presets = [_preset(i) for i in range(1, presets + 1)]

    async def get_active_giveaways(self, guild_id):
        return self.rows

    async def get_ended_giveaways(self, guild_id):
        return self.old

    async def get_entry_default(self, guild_id):
        return "reaction"

    async def get_giveaway(self, message_id):
        return next(r for r in [*self.rows, *self.old] if r["message_id"] == message_id)

    async def get_presets(self, guild_id):
        return self.presets

    async def get_preset(self, guild_id, preset_id):
        return next((p for p in self.presets if p["id"] == preset_id), None)


def _build(panel_cls, **attrs):
    from commands.security.overview import OverviewView

    bot = SimpleNamespace(giveawaysdb=FakeDb())
    panel = panel_cls(bot=bot, guild=SimpleNamespace(id=1), viewer=None)
    for name, value in attrs.items():
        setattr(panel, name, value)
    return panel, OverviewView


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name,attrs",
    [
        ("GiveawaysPanel", {}),
        ("GiveawayPresetsPanel", {}),
        ("GiveawayPresetPanel", {"preset_id": 2}),
        ("GiveawayPanel", {"message_id": 1000}),
    ],
)
async def test_panels_fit_the_component_limit(name, attrs):
    from commands.server import giveaways

    panel, overview_view = _build(getattr(giveaways, name), **attrs)
    await panel.load()
    view = overview_view(panel, USER, None)
    print(name, view.total_children_count)
    assert view.total_children_count < 40
    json.dumps(view.to_components())


def test_default_cards():
    from commands.server.giveaways import build_giveaway_embed

    row = _giveaway(1)
    row["description"] = None
    assert "React with \N{PARTY POPPER} to enter" in build_giveaway_embed(row).description
    row["entry"] = "button"
    text = build_giveaway_embed(row).description
    assert "Click the button to enter the giveaway" in text
    assert "<@42>, <@43>" in text
    assert "**Account Age**: 30 days" in text and "**Required Level**: 3 to 20" in text

    winner = SimpleNamespace(mention="<@9>")
    row["ended"] = True
    assert build_giveaway_embed(row, winners=[winner], entries=4).fields == []
    row["hide_winners"] = False
    assert build_giveaway_embed(row, winners=[winner], entries=4).fields[0].value == "> <@9>"


def test_variables_and_emoji():
    import discord
    from commands.server.giveaways import apply_variables, emoji_matches

    row = _giveaway(1)
    row["hide_winners"] = False
    winner = SimpleNamespace(mention="<@9>")
    text = apply_variables(
        "{giveaway.prize}|{giveaway.winners}|{giveaway.winners.mention}|{giveaway.entries}|{giveaway.url}",
        row,
        entries=5,
        winners=[winner],
    )
    assert text == "Prize 1|2|<@9>|5|https://discord.com/channels/1/2/1001"
    assert emoji_matches(row, discord.PartialEmoji(name="\N{PARTY POPPER}"))
    assert not emoji_matches(row, discord.PartialEmoji(name="x", id=5))


@pytest.mark.asyncio
async def test_entry_problem_requirements():
    from commands.server import giveaways

    async def level(bot, member):
        return 10

    giveaways._level = level
    row = {"min_level": 5, "max_level": 8, "account_age_days": 30, "server_stay_days": 7}
    member = SimpleNamespace(
        roles=[SimpleNamespace(id=1)], created_at=NOW - timedelta(days=100), joined_at=NOW - timedelta(days=100)
    )
    assert "level 8" in await giveaways.entry_problem(None, member, row)
    row["max_level"] = None
    assert await giveaways.entry_problem(None, member, row) is None
    member.created_at = NOW - timedelta(days=2)
    assert "30 days" in await giveaways.entry_problem(None, member, row)
    member.created_at = NOW - timedelta(days=100)
    member.joined_at = NOW - timedelta(days=1)
    assert "7 days" in await giveaways.entry_problem(None, member, row)
    row["allowed_role_ids"] = [1]
    assert await giveaways.entry_problem(None, member, row) is None


class _Response:
    def __init__(self):
        self.modal = None
        self.sent = None

    async def send_modal(self, modal):
        self.modal = modal

    async def send_message(self, **kwargs):
        self.sent = kwargs


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name,attrs,editors",
    [
        (
            "GiveawayPanel",
            {"message_id": 1000},
            ["edit_winners", "edit_messages", "edit_look", "edit_requirements", "edit_prize", "edit_ends"],
        ),
        (
            "GiveawayPresetPanel",
            {"preset_id": 2},
            [
                "edit_winners",
                "edit_messages",
                "edit_look",
                "edit_requirements",
                "edit_name",
                "edit_prize",
                "edit_duration",
            ],
        ),
    ],
)
async def test_forms_fit_a_modal(name, attrs, editors):
    from commands.server import giveaways

    panel, overview_view = _build(getattr(giveaways, name), **attrs)
    panel.bot.find = SimpleNamespace(parse_hex=lambda text: text.lstrip("#"))
    panel.bot.get_emoji = lambda emoji_id: None
    await panel.load()
    view = overview_view(panel, USER, None)
    for editor in editors:
        response = _Response()
        await getattr(panel, editor)(SimpleNamespace(response=response), view)
        assert len(response.modal.children) <= 5, editor
        assert len(response.modal.title) <= 45, editor
        json.dumps(response.modal.to_components())
