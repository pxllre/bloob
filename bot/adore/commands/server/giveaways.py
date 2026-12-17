"""Giveaways, laid out like bleed's: ``/giveaways start|end|cancel|reroll|menu``.

``menu`` is bleed's Giveaways list (the entry default, running giveaways with a pencil each and ended ones
with Reroll, plus Start, Presets and End); the pencil opens one giveaway's screen. Presets are saved
starting points (up to 10). Members enter by reacting or with a button (the server's choice, or per giveaway);
a loop ends giveaways when their time is up, picks winners, DMs them and gives the award roles.
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Literal

import discord
import embeds.embed as embeds
from commands.security.overview import (
    TIMEOUT,
    Editor,
    Form,
    OverviewView,
    Panel,
    PeopleCard,
    Setting,
    TextForm,
    open_panel,
    warn,
)
from discord import app_commands
from discord.ext import commands, tasks
from embeds.components import embed_items, layout_view
from utils.constants import color, emote
from utils.duration import parse_duration
from utils.leveling import level_from_xp
from utils.setup import hybrid

log = logging.getLogger("bloob.giveaways")

MESSAGE_LINK = re.compile(r"https?://(?:ptb\.|canary\.)?discord(?:app)?\.com/channels/(\d+)/(\d+)/(\d+)")
MAX_RUNNING = 50
MAX_PRESETS = 10
PAGE_SIZE = 5
PARTICIPANTS_PAGE = 10
GIVEAWAY_CHANNELS = (discord.TextChannel, discord.Thread)
DEFAULT_EMOJI = "\N{PARTY POPPER}"
ENTER_ID = "bloob:giveaway:enter"
LEGACY_ENTER_ID = "cupi:giveaway:enter"
PARTICIPANTS_ID = "bloob:giveaway:participants"
ENTRY_LABELS = {"reaction": "Reaction", "button": "Button", "default": "Server Default"}
# What a preset hands to a giveaway it starts (its prize, winners and duration are handled on their own).
PRESET_COPY = (
    "description",
    "win_message",
    "hide_winners",
    "emoji",
    "message",
    "end_message",
    "color",
    "image_url",
    "thumbnail_url",
    "min_level",
    "max_level",
    "account_age_days",
    "server_stay_days",
    "required_role_ids",
    "award_role_ids",
)
GIVEAWAY_VARIABLES = (
    "`{giveaway.prize}` `{giveaway.winners}` `{giveaway.winners.mention}` `{giveaway.end}` `{giveaway.entries}` "
    "`{giveaway.host.mention}` `{giveaway.requirements}` `{giveaway.emoji}` `{giveaway.url}` `{guild.name}` "
    "`{guild.icon}`"
)
WIN_VARIABLES = (
    "`{user.mention}` `{user.name}` `{giveaway.prize}` `{giveaway.url}` `{giveaway.host.mention}` "
    "`{guild.name}` `{guild.icon}`"
)


def parse_end(text: str) -> tuple[datetime | None, str | None]:
    """A duration like ``24h`` or ``3d`` (at least 15 seconds) to the moment it ends."""
    delta = parse_duration((text or "").strip())
    if delta is None:
        return None, "Provide a valid **duration**, like `24h` or `3d`"
    if delta.total_seconds() < 15:
        return None, "A giveaway has to run for at least **15 seconds**"
    return datetime.now(UTC) + delta, None


def _stamp(when: datetime) -> str:
    return f"<t:{int(when.timestamp())}:R> (<t:{int(when.timestamp())}:f>)"


def hosts_of(data: dict) -> list[int]:
    """Everyone hosting a giveaway (older ones only have ``host_id``)."""
    return list(data.get("host_ids") or [data["host_id"]])


def entry_mode(data: dict) -> str:
    """``reaction`` or ``button``. Giveaways from before reaction entry have no value and used the button."""
    return data.get("entry") or "button"


def emoji_of(data: dict) -> str:
    return data.get("emoji") or DEFAULT_EMOJI


def parse_emoji(bot, text: str) -> tuple[str | None, str | None]:
    """An emoji members enter with, from what was typed: (emoji or None, error or None)."""
    text = (text or "").strip()
    if not text:
        return None, None
    partial = discord.PartialEmoji.from_str(text)
    if partial.id:
        if bot.get_emoji(partial.id) is None:
            return None, "I can't use that **emoji**. Use a standard emoji or one from a server I'm in"
        return str(partial), None
    if len(text) > 16 or any(char.isascii() and char.isalnum() for char in text):
        return None, "**Emoji** has to be an emoji"
    return text, None


def emoji_matches(data: dict, emoji: discord.PartialEmoji) -> bool:
    wanted = discord.PartialEmoji.from_str(emoji_of(data))
    if wanted.id:
        return wanted.id == emoji.id
    return emoji.id is None and wanted.name.replace("️", "") == (emoji.name or "").replace("️", "")


def requirements_lines(data: dict) -> list[str]:
    lines = []
    if data.get("required_role_ids"):
        lines.append(f"**Required Roles**: {', '.join(f'<@&{r}>' for r in data['required_role_ids'])}")
    low, high = data.get("min_level"), data.get("max_level")
    if low and high is not None:
        lines.append(f"**Required Level**: {low} to {high}")
    elif low:
        lines.append(f"**Required Level**: {low}")
    elif high is not None:
        lines.append(f"**Required Level**: up to {high}")
    if data.get("account_age_days"):
        lines.append(f"**Account Age**: {data['account_age_days']} days")
    if data.get("server_stay_days"):
        lines.append(f"**Server Stay**: {data['server_stay_days']} days")
    return lines


def build_giveaway_embed(
    data: dict, *, winners: list[discord.abc.User] | None = None, entries: int = 0
) -> discord.Embed:
    """The default giveaway card: running (how to enter, end time, winners, hosts) or ended (entries and winners)."""
    try:
        accent = int(data["color"], 16) if data.get("color") else color.default
    except ValueError:
        accent = color.default
    embed = discord.Embed(title=data["prize"], colour=accent)
    host = f"**Hosted by**: {', '.join(f'<@{h}>' for h in hosts_of(data))}"

    if data.get("ended"):
        embed.description = "\n".join(
            [
                data.get("description") or "This giveaway has ended",
                "",
                f"**Ended**: {_stamp(data['ends_at'])}",
                f"**Entries**: {entries}",
                host,
            ]
        )
        if not data.get("hide_winners"):
            names = ", ".join(winner.mention for winner in winners or [])
            embed.add_field(name="Winners", value=f"> {names or 'No winners were chosen!'}", inline=False)
    else:
        how = (
            f"React with {emoji_of(data)} to enter the giveaway"
            if entry_mode(data) == "reaction"
            else "Click the button to enter the giveaway"
        )
        lines = [
            data.get("description") or how,
            "",
            f"**Ends**: {_stamp(data['ends_at'])}",
            f"**Winners**: {data['winners_count']}",
            host,
            *requirements_lines(data),
        ]
        embed.description = "\n".join(lines)

    if data.get("thumbnail_url"):
        embed.set_thumbnail(url=data["thumbnail_url"])
    if data.get("image_url"):
        embed.set_image(url=data["image_url"])
    return embed


def apply_variables(text: str, data: dict, *, entries: int, winners: list[discord.abc.User] | None) -> str:
    """Fill a giveaway script's ``{giveaway.*}`` variables (the ``{guild.*}`` and ``{user.*}`` ones are the parser's)."""
    mentions = "" if data.get("hide_winners") else ", ".join(w.mention for w in winners or [])
    url = (
        f"https://discord.com/channels/{data['guild_id']}/{data['channel_id']}/{data['message_id']}"
        if data.get("message_id")
        else ""
    )
    variables = {
        "{giveaway.winners.mention}": mentions,
        "{giveaway.winners}": str(data["winners_count"]),
        "{giveaway.prize}": data["prize"],
        "{giveaway.end}": _stamp(data["ends_at"]),
        "{giveaway.entries}": str(entries),
        "{giveaway.host.mention}": ", ".join(f"<@{h}>" for h in hosts_of(data)),
        "{giveaway.requirements}": "\n".join(requirements_lines(data)) or "None",
        "{giveaway.emoji}": emoji_of(data),
        "{giveaway.url}": url,
    }
    for key, value in variables.items():
        text = text.replace(key, value)
    return text


def render_script(
    bot,
    text: str,
    data: dict,
    guild: discord.Guild,
    *,
    entries: int = 0,
    winners: list[discord.abc.User] | None = None,
    user: discord.abc.User | None = None,
) -> dict | None:
    """A giveaway script as message arguments (``embed``, ``content``, ``view``), or None when it can't be read."""
    parser = bot.embedparser
    author = user or guild.get_member(hosts_of(data)[0]) or guild.me
    ctx = SimpleNamespace(guild=guild, author=author, channel=guild.get_channel_or_thread(data["channel_id"]))
    text = apply_variables(text, data, entries=entries, winners=winners).strip()
    try:
        if text.startswith("{container}"):
            view, _, _, _ = parser.parse(text, ctx)
            return {"view": view}
        if text.startswith("{embed}"):
            embed, view, content, _ = parser.parse(text, ctx)
            embed = embed if parser.hasembed(embed) else None
            if embed is None and not content:
                return None
            return {"embed": embed, "content": content or None, "view": view}
        content = parser.replacevariables(text, ctx)
        return {"embed": None, "content": content, "view": None} if content else None
    except Exception:
        return None


async def _level(bot, member: discord.Member) -> int:
    row = await bot.pg.fetchrow(
        "SELECT xp FROM user_level_data WHERE user_id = $1 AND guild_id = $2", member.id, member.guild.id
    )
    return level_from_xp(row["xp"] if row else 0)


async def entry_problem(bot, member: discord.Member, data: dict) -> str | None:
    """Why ``member`` can't enter, or None. Bypass roles skip the other requirements."""
    roles = {role.id for role in member.roles}
    bypass = set(data.get("allowed_role_ids") or [])
    if bypass & roles:
        return None
    required = set(data.get("required_role_ids") or [])
    if required and not required & roles:
        return f"You need one of these roles to enter: {', '.join(f'<@&{r}>' for r in required)}"
    low, high = data.get("min_level"), data.get("max_level")
    if low or high is not None:
        level = await _level(bot, member)
        if low and level < low:
            return f"You need to be **level {low}** to enter (you're level {level})"
        if high is not None and level > high:
            return f"You need to be **level {high}** or lower to enter (you're level {level})"
    now = datetime.now(UTC)
    age = data.get("account_age_days")
    if age and (now - member.created_at).days < age:
        return f"Your account has to be at least **{age} days** old to enter"
    stay = data.get("server_stay_days")
    if stay and member.joined_at and (now - member.joined_at).days < stay:
        return f"You have to be in this server for at least **{stay} days** to enter"
    return None


# ----------------------------------------------------------------------
# Entering: the message's buttons and the Participants list
# ----------------------------------------------------------------------


async def enter_clicked(interaction: discord.Interaction) -> None:
    """The enter button. Pressing it again leaves."""
    await interaction.response.defer(ephemeral=True)
    bot = interaction.client
    member = interaction.user
    row = await bot.giveawaysdb.get_giveaway(interaction.message.id)
    if not row or row["ended"] or row["cancelled"]:
        return await warn(interaction, "This giveaway has **ended**")
    problem = await entry_problem(bot, member, row)
    if problem:
        return await warn(interaction, problem)
    if await bot.giveawaysdb.is_entrant(row["message_id"], member.id):
        await bot.giveawaysdb.remove_entrant(row["message_id"], member.id)
        text = f"You left the giveaway for **{row['prize']}**"
    else:
        await bot.giveawaysdb.add_entrant(row["message_id"], member.id, interaction.guild.id)
        text = f"You entered the giveaway for **{row['prize']}**"
    await interaction.followup.send(view=embeds.interaction_card(interaction, text, level="success"), ephemeral=True)
    cog = bot.get_cog("Giveaways")
    if cog:
        cog.queue_redraw(row["message_id"])


class ParticipantsCard(discord.ui.LayoutView):
    """Private list of who entered, a page at a time."""

    def __init__(self, ids: list[int], prize: str) -> None:
        super().__init__(timeout=TIMEOUT)
        self.ids = ids
        self.prize = prize
        self.page = 0
        self.build()

    def build(self) -> None:
        self.clear_items()
        pages = math.ceil(len(self.ids) / PARTICIPANTS_PAGE)
        start = self.page * PARTICIPANTS_PAGE
        lines = [
            f"`{start + number}` <@{user_id}>"
            for number, user_id in enumerate(self.ids[start : start + PARTICIPANTS_PAGE], start=1)
        ]
        page = f" • Page {self.page + 1}/{pages}" if pages > 1 else ""
        children: list[discord.ui.Item] = [
            discord.ui.TextDisplay(f"### Participants\n-# {self.prize} • {len(self.ids)} entered{page}"),
            discord.ui.TextDisplay("\n".join(lines)),
        ]
        if pages > 1:
            prev = discord.ui.Button(emoji=emote.nav_left, style=discord.ButtonStyle.secondary)
            next_ = discord.ui.Button(emoji=emote.nav_right, style=discord.ButtonStyle.secondary)
            prev.callback = self._turn(-1)
            next_.callback = self._turn(1)
            children.append(discord.ui.ActionRow(prev, next_))
        self.add_item(discord.ui.Container(*children))

    def _turn(self, step: int):
        async def clicked(interaction: discord.Interaction) -> None:
            self.page = (self.page + step) % math.ceil(len(self.ids) / PARTICIPANTS_PAGE)
            self.build()
            await interaction.response.edit_message(view=self)

        return clicked


async def participants_clicked(interaction: discord.Interaction) -> None:
    db = interaction.client.giveawaysdb
    row = await db.get_giveaway(interaction.message.id)
    if not row:
        return await warn(interaction, "This giveaway doesn't exist any more")
    ids = await db.get_entrants(row["message_id"])
    if not ids:
        return await warn(interaction, "Nobody has entered this giveaway yet")
    await interaction.response.send_message(view=ParticipantsCard(ids, row["prize"]), ephemeral=True)


def enter_buttons(
    data: dict, entries: int, *, enter_id: str = ENTER_ID, participants: bool = True
) -> list[discord.ui.Button]:
    """``<emoji> <count>`` to enter and leave (running giveaways only) and Participants."""
    buttons = []
    if not data.get("ended"):
        enter = discord.ui.Button(
            style=discord.ButtonStyle.secondary, emoji=emoji_of(data), label=str(entries), custom_id=enter_id
        )
        enter.callback = enter_clicked
        buttons.append(enter)
    if participants:
        people = discord.ui.Button(style=discord.ButtonStyle.secondary, label="Participants", custom_id=PARTICIPANTS_ID)
        people.callback = participants_clicked
        buttons.append(people)
    return buttons


class GiveawayEnterView(discord.ui.View):
    """Persistent buttons on every button-entry giveaway message."""

    def __init__(
        self, data: dict | None = None, entries: int = 0, *, enter_id: str = ENTER_ID, participants: bool = True
    ) -> None:
        super().__init__(timeout=None)
        for button in enter_buttons(data or {"ended": False}, entries, enter_id=enter_id, participants=participants):
            self.add_item(button)


# ----------------------------------------------------------------------
# Menu (bleed's /giveaways menu)
# ----------------------------------------------------------------------


class StartForm(discord.ui.Modal):
    """bleed's "New Giveaway" form."""

    def __init__(
        self,
        cog: Giveaways,
        panel_view: OverviewView | None = None,
        *,
        preset: dict | None = None,
        options: dict | None = None,
        prize: str | None = None,
        duration: str | None = None,
    ) -> None:
        super().__init__(title="New Giveaway", timeout=300)
        self.cog = cog
        self.panel_view = panel_view
        self.preset = preset
        self.options = options or {}
        self.prize = discord.ui.TextInput(max_length=256, default=prize)
        self.duration = discord.ui.TextInput(max_length=20, default=duration)
        self.winners = discord.ui.TextInput(required=False, max_length=2)
        self.channel = discord.ui.ChannelSelect(
            placeholder="Select a Channel...",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            min_values=0,
            max_values=1,
            required=False,
        )
        self.add_item(discord.ui.Label(text="Prize", description="What is being given away", component=self.prize))
        self.add_item(
            discord.ui.Label(
                text="Duration",
                description="How long it runs for, like 24h or 3d. At least 15 seconds",
                component=self.duration,
            )
        )
        self.add_item(
            discord.ui.Label(text="Winners", description="Number of winners (1 if empty)", component=self.winners)
        )
        self.add_item(
            discord.ui.Label(
                text="Channel",
                description="Channel to post the giveaway in (this channel if empty)",
                component=self.channel,
            )
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = (self.winners.value or "").strip()
        winners = self.options.get("winners")
        if raw:
            if not raw.isdigit() or not 1 <= int(raw) <= 50:
                return await warn(interaction, "**Winners** has to be a number from 1 to 50")
            winners = int(raw)
        channel = interaction.channel
        if self.channel.values:
            channel = interaction.guild.get_channel(self.channel.values[0].id)
        options = {k: v for k, v in self.options.items() if k != "winners"}
        message, error = await self.cog.start_giveaway(
            interaction.guild,
            channel,
            interaction.user,
            self.prize.value,
            self.duration.value,
            winners,
            preset=self.preset,
            **options,
        )
        if error:
            return await warn(interaction, error)
        row = await self.cog.bot.giveawaysdb.get_giveaway(message.id)
        await interaction.response.send_message(
            view=embeds.interaction_card(interaction, _started(message, row), level="success"), ephemeral=True
        )
        if self.panel_view:
            await self.panel_view.refresh()


def _started(message: discord.Message, row: dict) -> str:
    return (
        f"Started a [giveaway]({message.jump_url}) in {message.channel.mention}, "
        f"ending <t:{int(row['ends_at'].timestamp())}:R>"
    )


class EndCard(discord.ui.LayoutView):
    """bleed's private "End Giveaways" card: pick running giveaways to end now."""

    def __init__(self, cog: Giveaways, rows: list[dict], panel_view: OverviewView) -> None:
        super().__init__(timeout=300)
        self.cog = cog
        self.panel_view = panel_view
        guild = panel_view.panel.guild
        self.picker = discord.ui.Select(
            placeholder="Select Giveaways...",
            min_values=1,
            max_values=min(len(rows), 25),
            options=[
                discord.SelectOption(label=_choice_name(guild, row), value=str(row["message_id"])) for row in rows[:25]
            ],
        )
        self.picker.callback = self._picked
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay("**End Giveaways**\n-# Provide the giveaways to end now"),
                discord.ui.ActionRow(self.picker),
            )
        )

    async def _picked(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        ended = 0
        for value in self.picker.values:
            row = await self.cog.bot.giveawaysdb.get_giveaway(int(value))
            if row and await self.cog.end_giveaway(row) is not None:
                ended += 1
        await interaction.edit_original_response(
            view=discord.ui.LayoutView().add_item(
                discord.ui.Container(discord.ui.TextDisplay(f"{emote.approve} Ended {ended} giveaway(s)"))
            )
        )
        self.stop()
        await self.panel_view.refresh()


class RerollForm(discord.ui.Modal):
    """bleed's "Reroll <prize>" form."""

    def __init__(self, cog: Giveaways, row: dict, panel_view: OverviewView) -> None:
        super().__init__(title=f"Reroll {row['prize']}"[:45], timeout=TIMEOUT)
        self.cog = cog
        self.row = row
        self.panel_view = panel_view
        self.winners = discord.ui.TextInput(required=False, max_length=2)
        self.add_item(
            discord.ui.Label(
                text="Winners",
                description="How many to draw. Defaults to the giveaway's own winner count",
                component=self.winners,
            )
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        count, error = _number(self.winners.value, "Winners", high=50, zero_is_none=False)
        if not error and count == 0:
            error = "**Winners** has to be a number from 1 to 50"
        if error:
            return await warn(interaction, error)
        # Picking, announcing and DMing the winners can take longer than Discord waits for an answer.
        await interaction.response.defer()
        _, error = await self.cog.reroll_giveaway(interaction.guild, self.row, count, interaction.user)
        if error:
            return await warn(interaction, error)
        await self.panel_view.refresh()


class RolesCard(discord.ui.LayoutView):
    """Private card with a role picker that starts on the current roles; changing the selection is the edit."""

    def __init__(self, panel_view: OverviewView, title: str, hint: str, current: list[int], apply, *, placeholder: str):
        super().__init__(timeout=TIMEOUT)
        self.panel_view = panel_view
        self.apply = apply
        self.picker = discord.ui.RoleSelect(
            placeholder=placeholder,
            min_values=0,
            max_values=25,
            default_values=[
                discord.SelectDefaultValue(id=role_id, type=discord.SelectDefaultValueType.role)
                for role_id in current[:25]
            ],
        )
        self.picker.callback = self._picked
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {title}\n-# {hint}"),
                discord.ui.ActionRow(self.picker),
            )
        )

    async def _picked(self, interaction: discord.Interaction) -> None:
        roles = [role for role in self.picker.values]
        error = await self.apply([role.id for role in roles])
        if error:
            return await warn(interaction, error)
        done = ", ".join(role.mention for role in roles) if roles else "Cleared"
        await interaction.response.edit_message(
            view=discord.ui.LayoutView().add_item(
                discord.ui.Container(discord.ui.TextDisplay(f"{emote.approve} {done}"))
            )
        )
        self.stop()
        await self.panel_view.refresh()


def _choice_name(guild: discord.Guild, row: dict) -> str:
    channel = guild.get_channel_or_thread(row["channel_id"])
    return f"{row['prize']} - #{channel.name if channel else 'deleted-channel'}"[:100]


def _number(raw: str | None, label: str, *, high: int = 9999, zero_is_none: bool = True):
    """A whole number from a form box: (value or None, error or None). Empty is None."""
    raw = (raw or "").strip()
    if not raw:
        return None, None
    if not raw.isdigit() or int(raw) > high:
        return None, f"**{label}** has to be a number from 0 to {high}"
    value = int(raw)
    return (None if zero_is_none and value == 0 else value), None


def _or_none(box: discord.ui.TextInput) -> str | None:
    return (box.value or "").strip() or None


def _roles(ids: list[int] | None) -> str:
    return ", ".join(f"<@&{r}>" for r in ids or []) or "None"


def _switch(view: OverviewView, panel: Panel, **attrs) -> None:
    for name, value in attrs.items():
        setattr(panel, name, value)
    view.panel = panel


class GiveawaysPanel(Panel):
    key = "giveaways"
    title = "Giveaways"
    emoji = emote.giveaways
    permission = "manage_channels"

    cog: Giveaways = None
    page: int = 0
    running: list = None
    listed: list = None
    entry: str = "reaction"

    async def load(self) -> None:
        db = self.bot.giveawaysdb
        self.running = await db.get_active_giveaways(self.guild.id)
        self.listed = [*self.running, *await db.get_ended_giveaways(self.guild.id)]
        self.entry = await db.get_entry_default(self.guild.id)
        pages = max(1, math.ceil(len(self.listed) / PAGE_SIZE))
        self.page = min(self.page, pages - 1)
        start = self.page * PAGE_SIZE
        rows = []
        for row in self.listed[start : start + PAGE_SIZE]:
            if row["ended"]:
                rows.append(
                    Setting(
                        row["prize"],
                        "",
                        note=f"in <#{row['channel_id']}> · Ended <t:{int(row['ends_at'].timestamp())}:R>",
                        button="Reroll",
                        edit=self._reroll(row),
                    )
                )
            else:
                rows.append(
                    Setting(
                        row["prize"],
                        "",
                        note=f"in <#{row['channel_id']}> · Ends <t:{int(row['ends_at'].timestamp())}:R>",
                        edit=self._open(row["message_id"]),
                    )
                )
        self.groups = [[Setting("Entry", ENTRY_LABELS[self.entry], edit=self.edit_entry)]]
        if rows:
            self.groups.append(rows)

    def top_items(self, view: OverviewView) -> list[discord.ui.Item]:
        pages = math.ceil(len(self.listed) / PAGE_SIZE)
        page = f" • Page {self.page + 1}/{pages}" if pages > 1 else ""
        return [discord.ui.TextDisplay(f"-# {len(self.running)}/{MAX_RUNNING} running{page}")]

    async def edit_entry(self, interaction: discord.Interaction, view: OverviewView) -> None:
        select = discord.ui.Select(
            options=[
                discord.SelectOption(label="Reaction", value="reaction", default=self.entry == "reaction"),
                discord.SelectOption(label="Button", value="button", default=self.entry == "button"),
            ]
        )

        async def apply():
            await self.bot.giveawaysdb.set_entry_default(self.guild.id, select.values[0])

        items = [
            discord.ui.Label(
                text="Entry", description="How members enter a giveaway when nothing else says", component=select
            )
        ]
        await interaction.response.send_modal(Form(view, "Giveaway Entry", items, apply))

    def _open(self, message_id: int) -> Editor:
        async def editor(interaction: discord.Interaction, view: OverviewView) -> None:
            _switch(
                view,
                GiveawayPanel(bot=self.bot, guild=self.guild, viewer=self.viewer),
                cog=self.cog,
                message_id=message_id,
            )
            await view.refresh(interaction)

        return editor

    def _reroll(self, row: dict) -> Editor:
        async def editor(interaction: discord.Interaction, view: OverviewView) -> None:
            await interaction.response.send_modal(RerollForm(self.cog, row, view))

        return editor

    def bottom_items(self, view: OverviewView) -> list[discord.ui.Item]:
        single = len(self.listed) <= PAGE_SIZE
        prev = discord.ui.Button(emoji=emote.nav_left, style=discord.ButtonStyle.secondary, disabled=single)
        next_ = discord.ui.Button(emoji=emote.nav_right, style=discord.ButtonStyle.secondary, disabled=single)
        start = discord.ui.Button(label="Start", style=discord.ButtonStyle.secondary)
        presets = discord.ui.Button(label="Presets", style=discord.ButtonStyle.secondary)
        end = discord.ui.Button(label="End", style=discord.ButtonStyle.secondary, disabled=not self.running)

        async def start_clicked(interaction: discord.Interaction) -> None:
            await interaction.response.send_modal(StartForm(self.cog, view))

        async def presets_clicked(interaction: discord.Interaction) -> None:
            _switch(view, GiveawayPresetsPanel(bot=self.bot, guild=self.guild, viewer=self.viewer), cog=self.cog)
            await view.refresh(interaction)

        async def end_clicked(interaction: discord.Interaction) -> None:
            await interaction.response.send_message(view=EndCard(self.cog, self.running, view), ephemeral=True)

        async def turn(interaction: discord.Interaction, step: int) -> None:
            self.page = (self.page + step) % math.ceil(len(self.listed) / PAGE_SIZE)
            await view.refresh(interaction)

        async def prev_clicked(interaction: discord.Interaction) -> None:
            await turn(interaction, -1)

        async def next_clicked(interaction: discord.Interaction) -> None:
            await turn(interaction, 1)

        start.callback, presets.callback, end.callback = start_clicked, presets_clicked, end_clicked
        prev.callback, next_.callback = prev_clicked, next_clicked
        return [discord.ui.ActionRow(prev, start, presets, end, next_)]


class GiveawayConfig:
    """The rows and forms a giveaway and a preset have in common (win message, hide winners, messages, look,
    requirements and award roles). The screen sets ``data`` (its row), ``prefix`` and ``winners_key``, and
    ``_save`` writes a change."""

    data: dict
    prefix = "Giveaway"
    winners_key = "winners_count"
    is_preset = False

    async def _save(self, **changes) -> None:
        raise NotImplementedError

    # ------------------------------------------------------------- rows
    def winners_row(self) -> Setting:
        return Setting(
            "Winners",
            str(self.data[self.winners_key]),
            note=f"Win Message: {'Set' if self.data['win_message'] else 'None'}",
            edit=self.edit_winners,
        )

    def hide_row(self) -> Setting:
        return Setting(
            "Hide Winners",
            "",
            emoji=emote.toggle_on if self.data["hide_winners"] else emote.toggle_off,
            edit=self.toggle_hide,
        )

    def message_row(self) -> Setting:
        data = self.data
        entry = ENTRY_LABELS[data["entry"]] if self.is_preset else ENTRY_LABELS[entry_mode(data)]
        return Setting(
            "Message",
            "",
            note=f"Emoji: {emoji_of(data)}\n-# Entry: {entry}\n"
            f"-# Message: {'Set' if data['message'] else 'Default'}\n"
            f"-# End Message: {'Set' if data['end_message'] else 'Default'}",
            edit=self.edit_messages,
        )

    def look_row(self) -> Setting:
        data = self.data
        note = (
            f"Color: {'#' + data['color'] if data['color'] else 'None'}\n"
            f"-# Image: {'Set' if data['image_url'] else 'None'}\n"
            f"-# Thumbnail: {'Set' if data['thumbnail_url'] else 'None'}"
        )
        if not self.is_preset:
            note += f"\n-# Description: {'Set' if data['description'] else 'Default'}"
        return Setting("Look", "", note=note, edit=self.edit_look)

    def requirements_row(self) -> Setting:
        data = self.data
        return Setting(
            "Requirements",
            "",
            note=f"Min Level: {data['min_level'] or 'None'}\n"
            f"-# Max Level: {data['max_level'] if data['max_level'] is not None else 'None'}\n"
            f"-# Account Age: {str(data['account_age_days']) + ' days' if data['account_age_days'] else 'None'}\n"
            f"-# Server Stay: {str(data['server_stay_days']) + ' days' if data['server_stay_days'] else 'None'}\n"
            f"-# Required Roles: {_roles(data['required_role_ids'])}",
            edit=self.edit_requirements,
        )

    def award_row(self) -> Setting:
        return Setting("Award Roles", _roles(self.data["award_role_ids"]), edit=self.edit_award_roles)

    # ------------------------------------------------------------ forms
    async def edit_winners(self, interaction: discord.Interaction, view: OverviewView) -> None:
        data = self.data
        winners = discord.ui.TextInput(default=str(data[self.winners_key]), required=False, max_length=2)
        win_message = discord.ui.TextInput(
            default=data["win_message"], required=False, style=discord.TextStyle.paragraph, max_length=4000
        )

        async def apply():
            raw = (winners.value or "").strip() or "1"
            if not raw.isdigit() or not 1 <= int(raw) <= 50:
                return "**Winners** has to be a number from 1 to 50"
            await self._save(**{self.winners_key: int(raw), "win_message": _or_none(win_message)})

        items = [
            discord.ui.Label(text="Winners", description="Number of winners (1 if empty)", component=winners),
            discord.ui.TextDisplay(f"**Variables**\n-# {WIN_VARIABLES}"),
            discord.ui.Label(
                text="Win Message",
                description="DMed to each winner. Leave it empty to send none",
                component=win_message,
            ),
        ]
        await interaction.response.send_modal(Form(view, f"{self.prefix} Winners", items, apply))

    async def toggle_hide(self, interaction: discord.Interaction, view: OverviewView) -> None:
        await self._save(hide_winners=not self.data["hide_winners"])
        await view.refresh(interaction)

    async def edit_messages(self, interaction: discord.Interaction, view: OverviewView) -> None:
        data = self.data
        message = discord.ui.TextInput(
            default=data["message"], required=False, style=discord.TextStyle.paragraph, max_length=4000
        )
        end_message = discord.ui.TextInput(
            default=data["end_message"], required=False, style=discord.TextStyle.paragraph, max_length=4000
        )
        emoji = discord.ui.TextInput(default=data["emoji"], required=False, max_length=64)
        # A running reaction giveaway's reactions are already on its message, so its emoji can't change.
        can_change_emoji = self.is_preset or entry_mode(data) == "button"
        entry = discord.ui.Select(
            options=[
                discord.SelectOption(label=label, value=value, default=value == data.get("entry"))
                for value, label in ENTRY_LABELS.items()
            ]
        )

        async def apply():
            changes = {"message": _or_none(message), "end_message": _or_none(end_message)}
            if can_change_emoji:
                value, error = parse_emoji(self.bot, emoji.value)
                if error:
                    return error
                changes["emoji"] = value
            if self.is_preset:
                changes["entry"] = entry.values[0]
            await self._save(**changes)

        items = [
            discord.ui.TextDisplay(f"**Variables**\n-# {GIVEAWAY_VARIABLES}"),
            discord.ui.Label(text="Message", description="Leave it empty for the default card", component=message),
            discord.ui.Label(
                text="End Message",
                description="Shown once it ends. Leave it empty for the default card",
                component=end_message,
            ),
        ]
        if can_change_emoji:
            items.append(
                discord.ui.Label(text="Emoji", description="Emoji members enter with (🎉 if empty)", component=emoji)
            )
        if self.is_preset:
            items.append(
                discord.ui.Label(
                    text="Entry",
                    description="How members enter. Server Default follows the setting on /giveaways menu",
                    component=entry,
                )
            )
        await interaction.response.send_modal(Form(view, f"{self.prefix} Messages", items, apply))

    async def edit_look(self, interaction: discord.Interaction, view: OverviewView) -> None:
        data = self.data
        colour = discord.ui.TextInput(default=f"#{data['color']}" if data["color"] else None, required=False)
        image = discord.ui.TextInput(default=data["image_url"], required=False, max_length=1000)
        thumbnail = discord.ui.TextInput(default=data["thumbnail_url"], required=False, max_length=1000)
        description = discord.ui.TextInput(
            default=data["description"], required=False, style=discord.TextStyle.paragraph, max_length=1000
        )

        async def apply():
            hex_value = None
            if (colour.value or "").strip():
                hex_value = self.bot.find.parse_hex(colour.value.strip())
                if not hex_value:
                    return "**Color** has to be a hex code like `#ff0000`"
            links = {}
            for name, box in (("image_url", image), ("thumbnail_url", thumbnail)):
                link = (box.value or "").strip()
                if link and not link.startswith(("http://", "https://")):
                    return "Image and thumbnail have to be links starting with `https://`"
                links[name] = link or None
            changes = {"color": hex_value, **links}
            if not self.is_preset:
                changes["description"] = _or_none(description)
            await self._save(**changes)

        items = [
            discord.ui.Label(text="Color", description="A hex code. Leave it empty to remove it", component=colour),
            discord.ui.Label(text="Image Link", description="Leave it empty to remove it", component=image),
            discord.ui.Label(text="Thumbnail Link", description="Leave it empty to remove it", component=thumbnail),
        ]
        if not self.is_preset:
            items.append(
                discord.ui.Label(
                    text="Description",
                    description="Replaces the default text. Empty for default",
                    component=description,
                )
            )
        await interaction.response.send_modal(Form(view, f"{self.prefix} Look", items, apply))

    async def edit_requirements(self, interaction: discord.Interaction, view: OverviewView) -> None:
        data = self.data
        low = discord.ui.TextInput(default=str(data["min_level"] or 0), max_length=4)
        high = discord.ui.TextInput(
            default=str(data["max_level"]) if data["max_level"] is not None else None, required=False, max_length=4
        )
        age = discord.ui.TextInput(
            default=str(data["account_age_days"]) if data["account_age_days"] else None, required=False, max_length=5
        )
        stay = discord.ui.TextInput(
            default=str(data["server_stay_days"]) if data["server_stay_days"] else None, required=False, max_length=5
        )
        required = discord.ui.RoleSelect(
            placeholder="Select Required Roles...",
            min_values=0,
            max_values=25,
            required=False,
            default_values=[
                discord.SelectDefaultValue(id=r, type=discord.SelectDefaultValueType.role)
                for r in (data["required_role_ids"] or [])[:25]
            ],
        )

        async def apply():
            changes = {}
            for key, box, label, zero_is_none in (
                ("min_level", low, "Min Level", True),
                ("max_level", high, "Max Level", False),
                ("account_age_days", age, "Account Age", True),
                ("server_stay_days", stay, "Server Stay", True),
            ):
                changes[key], error = _number(box.value, label, zero_is_none=zero_is_none)
                if error:
                    return error
            changes["required_role_ids"] = [role.id for role in required.values]
            await self._save(**changes)

        items = [
            discord.ui.Label(text="Min Level", description="The lowest level allowed in. 0 for none", component=low),
            discord.ui.Label(
                text="Max Level", description="The highest level allowed in. Empty for none", component=high
            ),
            discord.ui.Label(
                text="Account Age", description="How old the Discord account must be, in days", component=age
            ),
            discord.ui.Label(
                text="Server Stay",
                description="How long they must have been in the server, in days",
                component=stay,
            ),
            discord.ui.Label(
                text="Required Roles", description="Members need one of these to enter", component=required
            ),
        ]
        await interaction.response.send_modal(Form(view, f"{self.prefix} Requirements", items, apply))

    async def edit_award_roles(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(ids: list[int]):
            await self._save(award_role_ids=ids)

        card = RolesCard(
            view,
            "Award Roles",
            "Provide the roles winners get",
            list(self.data["award_role_ids"] or []),
            apply,
            placeholder="Select Award Roles...",
        )
        await interaction.response.send_message(view=card, ephemeral=True)


class GiveawayPanel(GiveawayConfig, Panel):
    """One running giveaway, like bleed's: every change redraws the giveaway message too."""

    key = "giveaway"
    log_key = "giveaways"
    title = "Giveaway"
    emoji = emote.giveaways
    permission = "manage_channels"

    cog: Giveaways = None
    message_id: int = None
    row: dict = None

    @property
    def data(self) -> dict:
        return self.row

    async def load(self) -> None:
        self.row = await self.bot.giveawaysdb.get_giveaway(self.message_id)
        if not self.row or self.row["ended"] or self.row["cancelled"]:
            self.row = None
            self.title, self.groups = "This giveaway has ended", []
            return
        row = self.row
        self.title = row["prize"]
        self.groups = [
            [
                Setting("Prize", row["prize"], edit=self.edit_prize),
                self.winners_row(),
                Setting("Ends", f"<t:{int(row['ends_at'].timestamp())}:R>", edit=self.edit_ends),
                self.hide_row(),
                self.message_row(),
                self.look_row(),
                Setting("Hosts", ", ".join(f"<@{h}>" for h in hosts_of(row)), edit=self.edit_hosts),
                self.requirements_row(),
                Setting("Bypass Roles", _roles(row["allowed_role_ids"]), edit=self.edit_bypass),
                self.award_row(),
            ]
        ]

    def top_items(self, view: OverviewView) -> list[discord.ui.Item]:
        if self.row is None:
            return []
        return [
            discord.ui.TextDisplay(
                f"-# <#{self.row['channel_id']}> · Ends <t:{int(self.row['ends_at'].timestamp())}:R>"
            )
        ]

    def bottom_items(self, view: OverviewView) -> list[discord.ui.Item]:
        back = discord.ui.Button(label="Back", style=discord.ButtonStyle.secondary)
        preview = discord.ui.Button(label="Preview", style=discord.ButtonStyle.secondary, disabled=self.row is None)
        cancel = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.danger, disabled=self.row is None)

        async def back_clicked(interaction: discord.Interaction) -> None:
            _switch(view, GiveawaysPanel(bot=self.bot, guild=self.guild, viewer=self.viewer), cog=self.cog)
            await view.refresh(interaction)

        async def preview_clicked(interaction: discord.Interaction) -> None:
            await self.cog.send_preview(interaction, self.row)

        async def cancel_clicked(interaction: discord.Interaction) -> None:
            await self.cog.cancel_giveaway(self.row, interaction.user)
            await back_clicked(interaction)

        back.callback, preview.callback, cancel.callback = back_clicked, preview_clicked, cancel_clicked
        return [discord.ui.ActionRow(back, preview, cancel)]

    async def _save(self, **changes) -> None:
        row = await self.bot.giveawaysdb.update_giveaway(self.message_id, **changes)
        await self.cog.redraw(row)

    async def edit_prize(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(value: str):
            if not value.strip():
                return "The prize can't be empty"
            await self._save(prize=value.strip())

        await interaction.response.send_modal(
            TextForm(view, "Prize", "Prize", apply, default=self.row["prize"], required=True, max_length=256)
        )

    async def edit_ends(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(value: str):
            ends_at, error = parse_end(value)
            if error:
                return error
            await self._save(ends_at=ends_at)

        await interaction.response.send_modal(
            TextForm(view, "Ends", "Time from now, like 24h or 3d", apply, required=True, max_length=20)
        )

    async def edit_hosts(self, interaction: discord.Interaction, view: OverviewView) -> None:
        current = hosts_of(self.row)

        async def apply(wanted: set[int], added):
            if not wanted:
                return "A giveaway needs a host"
            hosts = [h for h in current if h in wanted] + [h for h in wanted if h not in current]
            for host in hosts:
                await self.bot.usersdb.ensure(str(host))
            await self._save(host_id=hosts[0], host_ids=hosts)

        card = PeopleCard(view, "Hosts", "Provide the giveaway's hosts", current, apply, placeholder="Pick the hosts")
        await interaction.response.send_message(view=card, ephemeral=True)

    async def edit_bypass(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(ids: list[int]):
            await self._save(allowed_role_ids=ids)

        card = RolesCard(
            view,
            "Bypass Roles",
            "Members with one of these skip the requirements",
            list(self.row["allowed_role_ids"] or []),
            apply,
            placeholder="Select Bypass Roles...",
        )
        await interaction.response.send_message(view=card, ephemeral=True)


# ----------------------------------------------------------------------
# Presets
# ----------------------------------------------------------------------


class RemovePresetCard(discord.ui.LayoutView):
    """bleed's private "Remove Presets" card: pick presets to delete."""

    def __init__(self, cog: Giveaways, presets: list[dict], panel_view: OverviewView) -> None:
        super().__init__(timeout=TIMEOUT)
        self.cog = cog
        self.panel_view = panel_view
        self.picker = discord.ui.Select(
            placeholder="Select Presets...",
            min_values=1,
            max_values=len(presets),
            options=[discord.SelectOption(label=preset["name"][:100], value=str(preset["id"])) for preset in presets],
        )
        self.picker.callback = self._picked
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay("**Remove Presets**\n-# Provide the presets to delete"),
                discord.ui.ActionRow(self.picker),
            )
        )

    async def _picked(self, interaction: discord.Interaction) -> None:
        ids = [int(value) for value in self.picker.values]
        await self.cog.bot.giveawaysdb.delete_presets(interaction.guild.id, ids)
        await interaction.response.edit_message(
            view=discord.ui.LayoutView().add_item(
                discord.ui.Container(discord.ui.TextDisplay(f"{emote.approve} Removed {len(ids)} preset(s)"))
            )
        )
        self.stop()
        await self.panel_view.refresh()


class GiveawayPresetsPanel(Panel):
    key = "giveaway_presets"
    log_key = "giveaways"
    title = "Giveaway Presets"
    emoji = emote.giveaways
    permission = "manage_channels"

    cog: Giveaways = None
    page: int = 0
    presets: list = None

    async def load(self) -> None:
        self.presets = await self.bot.giveawaysdb.get_presets(self.guild.id)
        pages = max(1, math.ceil(len(self.presets) / PAGE_SIZE))
        self.page = min(self.page, pages - 1)
        start = self.page * PAGE_SIZE
        rows = [
            Setting(
                preset["name"],
                "",
                note=None if preset["enabled"] else "Disabled",
                edit=self._open(preset["id"]),
            )
            for preset in self.presets[start : start + PAGE_SIZE]
        ]
        self.groups = [rows] if rows else []

    def top_items(self, view: OverviewView) -> list[discord.ui.Item]:
        pages = math.ceil(len(self.presets) / PAGE_SIZE)
        page = f" • Page {self.page + 1}/{pages}" if pages > 1 else ""
        return [discord.ui.TextDisplay(f"-# {len(self.presets)}/{MAX_PRESETS} presets{page}")]

    def _open(self, preset_id: int) -> Editor:
        async def editor(interaction: discord.Interaction, view: OverviewView) -> None:
            _switch(
                view,
                GiveawayPresetPanel(bot=self.bot, guild=self.guild, viewer=self.viewer),
                cog=self.cog,
                preset_id=preset_id,
            )
            await view.refresh(interaction)

        return editor

    def bottom_items(self, view: OverviewView) -> list[discord.ui.Item]:
        single = len(self.presets) <= PAGE_SIZE
        prev = discord.ui.Button(emoji=emote.nav_left, style=discord.ButtonStyle.secondary, disabled=single)
        next_ = discord.ui.Button(emoji=emote.nav_right, style=discord.ButtonStyle.secondary, disabled=single)
        add = discord.ui.Button(label="Add", style=discord.ButtonStyle.secondary)
        back = discord.ui.Button(label="Back", style=discord.ButtonStyle.secondary)
        remove = discord.ui.Button(label="Remove", style=discord.ButtonStyle.secondary, disabled=not self.presets)

        async def add_clicked(interaction: discord.Interaction) -> None:
            if len(self.presets) >= MAX_PRESETS:
                return await warn(interaction, f"A server can have at most **{MAX_PRESETS}** presets")
            preset = await self.bot.giveawaysdb.create_preset(self.guild.id, "New Preset")
            await self._open(preset["id"])(interaction, view)

        async def back_clicked(interaction: discord.Interaction) -> None:
            _switch(view, GiveawaysPanel(bot=self.bot, guild=self.guild, viewer=self.viewer), cog=self.cog)
            await view.refresh(interaction)

        async def remove_clicked(interaction: discord.Interaction) -> None:
            await interaction.response.send_message(view=RemovePresetCard(self.cog, self.presets, view), ephemeral=True)

        async def turn(interaction: discord.Interaction, step: int) -> None:
            self.page = (self.page + step) % math.ceil(len(self.presets) / PAGE_SIZE)
            await view.refresh(interaction)

        async def prev_clicked(interaction: discord.Interaction) -> None:
            await turn(interaction, -1)

        async def next_clicked(interaction: discord.Interaction) -> None:
            await turn(interaction, 1)

        add.callback, back.callback, remove.callback = add_clicked, back_clicked, remove_clicked
        prev.callback, next_.callback = prev_clicked, next_clicked
        return [discord.ui.ActionRow(prev, add, back, remove, next_)]


class GiveawayPresetPanel(GiveawayConfig, Panel):
    """One preset: a giveaway's settings saved to start from."""

    key = "giveaway_preset"
    log_key = "giveaways"
    title = "Giveaway Preset"
    emoji = emote.giveaways
    permission = "manage_channels"
    prefix = "Preset"
    winners_key = "winners"
    is_preset = True

    cog: Giveaways = None
    preset_id: int = None
    preset: dict = None

    @property
    def data(self) -> dict:
        return self.preset

    async def load(self) -> None:
        self.preset = await self.bot.giveawaysdb.get_preset(self.guild.id, self.preset_id)
        if not self.preset:
            self.title, self.groups, self.enabled = "This preset was deleted", [], None
            return
        preset = self.preset
        self.title = preset["name"]
        self.enabled = preset["enabled"]
        self.groups = [
            [
                Setting("Name", preset["name"], edit=self.edit_name),
                Setting(
                    "Prize",
                    preset["prize"] or "None",
                    note=f"Description: {'Set' if preset['description'] else 'None'}",
                    edit=self.edit_prize,
                ),
                self.winners_row(),
                Setting("Duration", preset["duration"] or "None", edit=self.edit_duration),
                self.hide_row(),
                self.message_row(),
                self.look_row(),
                self.requirements_row(),
                self.award_row(),
            ]
        ]

    async def set_enabled(self, value: bool) -> str | None:
        await self._save(enabled=value)
        return None

    async def _save(self, **changes) -> None:
        self.preset = await self.bot.giveawaysdb.update_preset(self.guild.id, self.preset_id, **changes)

    def bottom_items(self, view: OverviewView) -> list[discord.ui.Item]:
        back = discord.ui.Button(label="Back", style=discord.ButtonStyle.secondary)
        preview = discord.ui.Button(label="Preview", style=discord.ButtonStyle.secondary, disabled=not self.preset)
        delete = discord.ui.Button(label="Delete", style=discord.ButtonStyle.danger, disabled=not self.preset)

        async def back_clicked(interaction: discord.Interaction) -> None:
            _switch(view, GiveawayPresetsPanel(bot=self.bot, guild=self.guild, viewer=self.viewer), cog=self.cog)
            await view.refresh(interaction)

        async def preview_clicked(interaction: discord.Interaction) -> None:
            await self.cog.send_preview(interaction, await self.cog.preset_preview_row(interaction, self.preset))

        async def delete_clicked(interaction: discord.Interaction) -> None:
            await self.bot.giveawaysdb.delete_presets(self.guild.id, [self.preset_id])
            await back_clicked(interaction)

        back.callback, preview.callback, delete.callback = back_clicked, preview_clicked, delete_clicked
        return [discord.ui.ActionRow(back, preview, delete)]

    async def edit_name(self, interaction: discord.Interaction, view: OverviewView) -> None:
        box = discord.ui.TextInput(default=self.preset["name"], max_length=32)

        async def apply():
            name = (box.value or "").strip()
            if not name:
                return "A preset needs a **name**"
            await self._save(name=name)

        items = [discord.ui.Label(text="Name", description="What it's called in the preset list", component=box)]
        await interaction.response.send_modal(Form(view, "Preset Name", items, apply))

    async def edit_prize(self, interaction: discord.Interaction, view: OverviewView) -> None:
        prize = discord.ui.TextInput(default=self.preset["prize"], required=False, max_length=256)
        description = discord.ui.TextInput(
            default=self.preset["description"], required=False, style=discord.TextStyle.paragraph, max_length=1000
        )

        async def apply():
            await self._save(prize=_or_none(prize), description=_or_none(description))

        items = [
            discord.ui.Label(
                text="Prize", description="What is being given away. Empty asks for one at start", component=prize
            ),
            discord.ui.Label(text="Description", description="The new description", component=description),
        ]
        await interaction.response.send_modal(Form(view, "Preset Prize", items, apply))

    async def edit_duration(self, interaction: discord.Interaction, view: OverviewView) -> None:
        box = discord.ui.TextInput(default=self.preset["duration"], required=False, max_length=20)

        async def apply():
            value = _or_none(box)
            if value:
                _, error = parse_end(value)
                if error:
                    return error
            await self._save(duration=value)

        items = [
            discord.ui.Label(
                text="Duration",
                description="How long it runs for, like 24h or 3d. Empty asks for one at start",
                component=box,
            )
        ]
        await interaction.response.send_modal(Form(view, "Preset Duration", items, apply))


# ----------------------------------------------------------------------
# Commands
# ----------------------------------------------------------------------


class Giveaways(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._ending: set[int] = set()
        # Running giveaways members enter by reacting, so a reaction elsewhere costs no database query.
        self._reaction_ids: set[int] = set()
        self._redraws: set[int] = set()
        self._tasks: set[asyncio.Task] = set()

    async def cog_load(self) -> None:
        if self.bot.giveawaysdb:
            await self.bot.giveawaysdb.ensure_entrants_table()
            try:
                self._reaction_ids = await self.bot.giveawaysdb.reaction_message_ids()
            except Exception:
                log.warning("Couldn't load the reaction giveaways", exc_info=True)
        self.check_expired_giveaways.start()

    def cog_unload(self) -> None:
        self.check_expired_giveaways.cancel()

    # ------------------------------------------------------------ helpers
    async def _log(self, guild: discord.Guild, event: str, title: str, text: str, user_id: int | None = None) -> None:
        from services import logs

        await logs.emit(self.bot, guild, event, logs.card(event, title, text, user_id=user_id))

    async def _message(self, row: dict) -> discord.Message | None:
        channel = self.bot.get_channel(row["channel_id"])
        if channel is None:
            return None
        try:
            return await channel.fetch_message(row["message_id"])
        except discord.HTTPException:
            return None

    async def card(
        self,
        data: dict,
        *,
        entries: int | None = None,
        winners: list[discord.abc.User] | None = None,
        buttons: bool = True,
    ) -> dict:
        """The giveaway message as arguments for ``send`` / ``edit``: its script when it has one, else the default card."""
        if entries is None:
            entries = await self.bot.giveawaysdb.count_entrants(data["message_id"])
        guild = self.bot.get_guild(data["guild_id"])
        script = ((data.get("end_message") if data.get("ended") else data.get("message")) or "").strip()
        kwargs = (
            render_script(self.bot, script, data, guild, entries=entries, winners=winners) if script and guild else None
        )
        if kwargs is None:
            embed = build_giveaway_embed(data, winners=winners, entries=entries)
            items = embed_items(embed)
            if buttons and entry_mode(data) == "button":
                items += [discord.ui.Separator(), discord.ui.ActionRow(*enter_buttons(data, entries))]
            accent = embed.colour.value if embed.colour else None
            return {"embed": None, "content": None, "view": layout_view(*items, accent=accent)}
        if buttons and entry_mode(data) == "button":
            view = kwargs.get("view")
            if isinstance(view, discord.ui.LayoutView):
                view.timeout = None
                view.add_item(discord.ui.ActionRow(*enter_buttons(data, entries)))
            else:
                kwargs["view"] = GiveawayEnterView(data, entries)
        elif isinstance(kwargs.get("view"), discord.ui.View) and not kwargs["view"].children:
            kwargs["view"] = None
        return kwargs

    async def redraw(self, row: dict) -> None:
        """Put a running giveaway's new details on its message."""
        message = await self._message(row)
        if message:
            try:
                await message.edit(**await self.card(row), allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass

    def queue_redraw(self, message_id: int) -> None:
        """Redraw a giveaway's entry count soon, once for however many people entered meanwhile."""
        if message_id in self._redraws:
            return
        self._redraws.add(message_id)

        async def later() -> None:
            await asyncio.sleep(2)
            self._redraws.discard(message_id)
            try:
                row = await self.bot.giveawaysdb.get_giveaway(message_id)
                if row and not row["ended"] and not row["cancelled"]:
                    await self.redraw(row)
            except Exception:
                log.warning("Couldn't redraw giveaway %s", message_id, exc_info=True)

        task = asyncio.create_task(later())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def send_preview(self, interaction: discord.Interaction, data: dict) -> None:
        kwargs = await self.card(data, entries=0, buttons=False)
        await interaction.response.send_message(
            **{key: value for key, value in kwargs.items() if value is not None},
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def preset_preview_row(self, interaction: discord.Interaction, preset: dict) -> dict:
        """A made-up running giveaway from a preset, to show how its card looks."""
        ends_at, _ = parse_end(preset["duration"] or "")
        entry = preset["entry"]
        if entry not in ("reaction", "button"):
            entry = await self.bot.giveawaysdb.get_entry_default(interaction.guild.id)
        return {
            **{key: preset[key] for key in PRESET_COPY},
            "message_id": 0,
            "guild_id": interaction.guild.id,
            "channel_id": interaction.channel.id,
            "host_id": interaction.user.id,
            "host_ids": [interaction.user.id],
            "prize": preset["prize"] or "Prize",
            "winners_count": preset["winners"],
            "ends_at": ends_at or datetime.now(UTC) + timedelta(days=1),
            "ended": False,
            "cancelled": False,
            "entry": entry,
            "allowed_role_ids": [],
        }

    async def _draw(self, guild: discord.Guild, row: dict, count: int, exclude: set[int] = frozenset()):
        """Pick up to ``count`` winners from the entrants still in the server who meet the requirements."""
        eligible = []
        for user_id in await self.bot.giveawaysdb.get_entrants(row["message_id"]):
            if user_id in exclude:
                continue
            member = guild.get_member(user_id)
            if member and not await entry_problem(self.bot, member, row):
                eligible.append(member)
        return random.sample(eligible, min(count, len(eligible)))

    async def _find_preset(self, guild_id: int, value: str) -> dict | None:
        """A preset from an autocomplete pick (its id) or its name."""
        value = value.strip()
        presets = await self.bot.giveawaysdb.get_presets(guild_id)
        if value.isdigit():
            return next((p for p in presets if p["id"] == int(value)), None)
        return next((p for p in presets if p["name"].lower() == value.lower()), None)

    async def start_giveaway(
        self,
        guild: discord.Guild,
        channel,
        host: discord.abc.User,
        prize: str | None,
        duration: str | None,
        winners: int | None,
        *,
        preset: dict | None = None,
        message: str | None = None,
        end_message: str | None = None,
        emoji: str | None = None,
        entry: str | None = None,
        win_message: str | None = None,
    ) -> tuple[discord.Message | None, str | None]:
        """Start a giveaway. A preset fills whatever isn't given; the arguments win over it."""
        preset = preset or {}
        prize = (prize or preset.get("prize") or "").strip()
        if not prize:
            return None, "Provide a **prize**"
        ends_at, error = parse_end(duration or preset.get("duration") or "")
        if error:
            return None, error
        if not isinstance(channel, GIVEAWAY_CHANNELS):
            return None, "Giveaways can only be posted in a **text channel** or thread"

        db = self.bot.giveawaysdb
        fields = {key: preset.get(key) or None for key in PRESET_COPY}
        fields["max_level"] = preset.get("max_level")
        fields["hide_winners"] = bool(preset.get("hide_winners"))
        fields["required_role_ids"] = list(preset.get("required_role_ids") or [])
        fields["award_role_ids"] = list(preset.get("award_role_ids") or [])
        for key, value in (
            ("message", message),
            ("end_message", end_message),
            ("emoji", emoji),
            ("win_message", win_message),
        ):
            if value:
                fields[key] = value.strip()
        fields["emoji"], error = parse_emoji(self.bot, fields["emoji"] or "")
        if error:
            return None, error
        if entry not in ("reaction", "button"):
            entry = preset.get("entry")
        if entry not in ("reaction", "button"):
            entry = await db.get_entry_default(guild.id)

        perms = channel.permissions_for(guild.me)
        if not perms.send_messages or not perms.embed_links:
            return None, f"I need **Send Messages** and **Embed Links** in {channel.mention}"
        if entry == "reaction" and not (perms.add_reactions and perms.read_message_history):
            return None, f"I need **Add Reactions** and **Read Message History** in {channel.mention}"
        if len(await db.get_active_giveaways(guild.id)) >= MAX_RUNNING:
            return None, f"A server can run at most **{MAX_RUNNING}** giveaways at once"

        winners = winners or preset.get("winners") or 1
        data = {
            **fields,
            "guild_id": guild.id,
            "channel_id": channel.id,
            "message_id": None,
            "prize": prize,
            "host_id": host.id,
            "host_ids": [host.id],
            "ends_at": ends_at,
            "winners_count": winners,
            "entry": entry,
            "ended": False,
            "cancelled": False,
            "allowed_role_ids": [],
        }
        try:
            message = await channel.send(
                **await self.card(data, entries=0), allowed_mentions=discord.AllowedMentions.none()
            )
        except discord.HTTPException as exc:
            return None, f"I couldn't post the giveaway: {exc.text or exc}"
        await db.create_giveaway(
            message_id=message.id,
            guild_id=guild.id,
            channel_id=channel.id,
            host_id=host.id,
            host_ids=[host.id],
            prize=prize,
            winners_count=winners,
            ends_at=ends_at,
            entry=entry,
            **fields,
        )
        if entry == "reaction":
            try:
                await message.add_reaction(emoji_of(fields))
            except discord.HTTPException:
                await db.delete_giveaway(message.id)
                try:
                    await message.delete()
                except discord.HTTPException:
                    pass
                return None, "I couldn't add the **reaction** to the giveaway"
            self._reaction_ids.add(message.id)
        if any("{giveaway.url}" in (fields[key] or "") for key in ("message", "end_message")):
            await self.redraw(await db.get_giveaway(message.id))
        await self._log(
            guild,
            "giveaway_start",
            "Giveaway Started",
            f"Giveaway for **{prize}** started by {host.mention} in {channel.mention}\n"
            f"**Winners**: {winners}\n**Ends**: {_stamp(ends_at)}\n[Jump to Giveaway]({message.jump_url})",
            user_id=host.id,
        )
        return message, None

    async def _finish(self, guild: discord.Guild, row: dict, message: discord.Message, winners: list[discord.Member]):
        """After winners are picked: announce them, give the award roles and DM the win message."""
        mentions = ", ".join(w.mention for w in winners)
        text = f"{mentions} won **{row['prize']}**" if winners else "No winners have been chosen due to no entries."
        try:
            await message.reply(text, allowed_mentions=discord.AllowedMentions(users=True, replied_user=False))
        except discord.HTTPException:
            pass
        roles = [r for r in (guild.get_role(rid) for rid in row.get("award_role_ids") or []) if r and r.is_assignable()]
        for member in winners:
            if roles:
                try:
                    await member.add_roles(*roles, reason="Giveaway winner")
                except discord.HTTPException:
                    pass
            if (row.get("win_message") or "").strip():
                kwargs = render_script(self.bot, row["win_message"], row, guild, user=member)
                if kwargs:
                    try:
                        await member.send(**{k: v for k, v in kwargs.items() if v is not None})
                    except discord.HTTPException:
                        pass

    async def end_giveaway(self, row: dict) -> list[discord.Member] | None:
        """End a running giveaway now: draw winners, mark the message ended and announce them. None if already ended."""
        message_id = row["message_id"]
        if message_id in self._ending:
            return None
        self._ending.add(message_id)
        try:
            row = await self.bot.giveawaysdb.claim_giveaway_for_ending(message_id)
            if not row:
                return None
            self._reaction_ids.discard(message_id)
            guild = self.bot.get_guild(row["guild_id"])
            message = await self._message(row)
            if guild is None or message is None:
                await self.bot.giveawaysdb.update_winners(message_id, [])
                return []

            winners = await self._draw(guild, row, row["winners_count"])
            await self.bot.giveawaysdb.update_winners(message_id, [w.id for w in winners])
            entries = await self.bot.giveawaysdb.count_entrants(message_id)
            try:
                await message.edit(
                    **await self.card(row, entries=entries, winners=winners),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except discord.HTTPException:
                pass

            await self._finish(guild, row, message, winners)
            mentions = ", ".join(w.mention for w in winners)
            await self._log(
                guild,
                "giveaway_end",
                "Giveaway Ended",
                f"Giveaway for **{row['prize']}** ended in {message.channel.mention}\n"
                f"**Winners**: {mentions or 'None'}\n[Jump to Giveaway]({message.jump_url})",
            )
            return winners
        finally:
            self._ending.discard(message_id)

    async def reroll_giveaway(
        self, guild: discord.Guild, row: dict, count: int | None, by: discord.abc.User
    ) -> tuple[list[discord.Member] | None, str | None]:
        """Draw new winners for an ended giveaway: (winners, None) or (None, why not)."""
        message = await self._message(row)
        if message is None:
            return None, "That giveaway's **message was deleted**"
        picked = await self._draw(guild, row, count or row["winners_count"], set(row["winner_ids"] or []))
        if not picked:
            return None, "Everyone eligible has already won, so there's nobody left to reroll."
        await self.bot.giveawaysdb.update_winners(row["message_id"], [w.id for w in picked])
        entries = await self.bot.giveawaysdb.count_entrants(row["message_id"])
        try:
            await message.edit(
                **await self.card(row, entries=entries, winners=picked), allowed_mentions=discord.AllowedMentions.none()
            )
        except discord.HTTPException:
            pass
        await self._finish(guild, row, message, picked)
        await self._log(
            guild,
            "giveaway_reroll",
            "Giveaway Rerolled",
            f"Giveaway for **{row['prize']}** rerolled by {by.mention}\n"
            f"**Winners**: {', '.join(w.mention for w in picked)}\n[Jump to Giveaway]({message.jump_url})",
            user_id=by.id,
        )
        return picked, None

    async def cancel_giveaway(self, row: dict, by: discord.abc.User) -> None:
        """Delete the giveaway and its message without picking winners."""
        message = await self._message(row)
        await self.bot.giveawaysdb.delete_giveaway(row["message_id"])
        self._reaction_ids.discard(row["message_id"])
        if message:
            try:
                await message.delete()
            except discord.HTTPException:
                pass
        guild = self.bot.get_guild(row["guild_id"])
        await self._log(
            guild,
            "giveaway_cancel",
            "Giveaway Cancelled",
            f"Giveaway for **{row['prize']}** in <#{row['channel_id']}> cancelled by {by.mention}",
            user_id=by.id,
        )

    async def _lookup(self, guild: discord.Guild, value: str, rows: list[dict]) -> dict | None:
        """A giveaway from an autocomplete pick (message id), a message link or its prize."""
        match = MESSAGE_LINK.search(value)
        key = match.group(3) if match else value.strip()
        if key.isdigit():
            row = await self.bot.giveawaysdb.get_giveaway(int(key))
            return row if row and row["guild_id"] == guild.id else None
        return next((row for row in rows if row["prize"].lower() == key.lower()), None)

    # --------------------------------------------------------------- loop
    @tasks.loop(seconds=15)
    async def check_expired_giveaways(self) -> None:
        if not getattr(self.bot, "pg", None) or not getattr(self.bot.pg, "pool", None):
            return
        try:
            expired = await self.bot.giveawaysdb.get_expired_giveaways()
        except Exception as exc:
            log.warning("Error fetching expired giveaways: %s", exc)
            return
        for row in expired:
            try:
                await self.end_giveaway(row)
            except Exception as exc:
                log.warning("Error ending giveaway %s: %s", row.get("message_id"), exc)

    @check_expired_giveaways.before_loop
    async def before_check_expired_giveaways(self) -> None:
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        """A deleted giveaway message takes its giveaway with it."""
        self._reaction_ids.discard(payload.message_id)
        if self.bot.giveawaysdb and getattr(self.bot.pg, "pool", None):
            await self.bot.giveawaysdb.delete_giveaway(payload.message_id)

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent) -> None:
        self._reaction_ids.difference_update(payload.message_ids)
        if self.bot.giveawaysdb and getattr(self.bot.pg, "pool", None):
            for message_id in payload.message_ids:
                await self.bot.giveawaysdb.delete_giveaway(message_id)

    # ---------------------------------------------------- reaction entry
    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent) -> None:
        if payload.message_id not in self._reaction_ids or payload.user_id == self.bot.user.id:
            return
        member = payload.member
        if member is None or member.bot:
            return
        db = self.bot.giveawaysdb
        row = await db.get_giveaway(payload.message_id)
        if not row or row["ended"] or row["cancelled"]:
            self._reaction_ids.discard(payload.message_id)
            return
        if not emoji_matches(row, payload.emoji):
            return
        if await entry_problem(self.bot, member, row):
            # Not allowed in: take the reaction back (needs Manage Messages; they stay out of the draw either way).
            channel = member.guild.get_channel_or_thread(payload.channel_id)
            if channel:
                try:
                    await channel.get_partial_message(payload.message_id).remove_reaction(payload.emoji, member)
                except discord.HTTPException:
                    pass
            return
        await db.add_entrant(payload.message_id, member.id, payload.guild_id)

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload: discord.RawReactionActionEvent) -> None:
        if payload.message_id not in self._reaction_ids or payload.user_id == self.bot.user.id:
            return
        row = await self.bot.giveawaysdb.get_giveaway(payload.message_id)
        if row and not row["ended"] and emoji_matches(row, payload.emoji):
            await self.bot.giveawaysdb.remove_entrant(payload.message_id, payload.user_id)

    # ----------------------------------------------------------- commands
    @hybrid.group(
        name="giveaways",
        aliases=["giveaway", "gw"],
        description="Start and manage giveaways",
        syntax="/giveaways (subcommand)",
        example="/giveaways start 24h Nitro",
        permission="manage_channels",
        bot="none",
        invoke_without_command=True,
    )
    @commands.guild_only()
    async def giveaways(self, ctx: commands.Context) -> None:
        await open_panel(ctx, GiveawaysPanel, cog=self)

    @giveaways.command(
        name="start",
        description="Start a giveaway with your duration, winners and prize description",
        syntax="/giveaways start [duration] [prize] [winners] [channel] [preset] [message] [end_message] [emoji] [entry] [win_message]",
        example="/giveaways start duration:24h prize:Concert Tickets winners:2 channel:#giveaways",
        permission="manage_channels",
        bot="send_messages,embed_links,add_reactions",
    )
    @app_commands.describe(
        duration="How long it runs for, like 24h or 3d",
        prize="What is being given away",
        winners="Number of winners (1 if empty)",
        channel="Channel to post the giveaway in (this channel if empty)",
        preset="Preset to start from. Anything else you provide wins over it",
        message="Embed or components script for the giveaway message",
        end_message="Embed or components script for when it ends",
        emoji="Emoji members enter with (🎉 if empty)",
        entry="How members enter (the server's setting if empty, which is reaction until changed)",
        win_message="Embed or components script DMed to each winner",
    )
    @commands.guild_only()
    async def giveaways_start(
        self,
        ctx: commands.Context,
        duration: str | None = None,
        prize: str | None = None,
        winners: app_commands.Range[int, 1, 50] | None = None,
        channel: discord.TextChannel | discord.Thread | None = None,
        preset: str | None = None,
        message: str | None = None,
        end_message: str | None = None,
        emoji: str | None = None,
        entry: Literal["reaction", "button"] | None = None,
        win_message: str | None = None,
    ) -> None:
        preset_row = None
        if preset:
            preset_row = await self._find_preset(ctx.guild.id, preset)
            if not preset_row:
                return await embeds.warn(ctx, "I couldn't find a **preset** by that name")
            if not preset_row["enabled"]:
                return await embeds.warn(ctx, f"The **{preset_row['name']}** preset is turned off")
        options = {
            "message": message,
            "end_message": end_message,
            "emoji": emoji,
            "entry": entry,
            "win_message": win_message,
        }
        prize = prize or (preset_row or {}).get("prize")
        duration = duration or (preset_row or {}).get("duration")
        if not duration or not prize:
            if ctx.interaction is None:
                return await embeds.warn(ctx, "Provide a **duration** and a **prize**")
            form = StartForm(
                self,
                preset=preset_row,
                options={**options, "winners": winners},
                prize=prize,
                duration=duration,
            )
            return await ctx.interaction.response.send_modal(form)
        started, error = await self.start_giveaway(
            ctx.guild, channel or ctx.channel, ctx.author, prize, duration, winners, preset=preset_row, **options
        )
        if error:
            return await embeds.warn(ctx, error)
        await embeds.success(ctx, _started(started, await self.bot.giveawaysdb.get_giveaway(started.id)))

    @giveaways.command(
        name="end",
        description="End an active giveaway early",
        syntax="/giveaways end (giveaway)",
        example="/giveaways end giveaway:Concert Tickets",
        permission="manage_channels",
        bot="send_messages",
    )
    @app_commands.describe(giveaway="The giveaway to end")
    @commands.guild_only()
    async def giveaways_end(self, ctx: commands.Context, *, giveaway: str) -> None:
        rows = await self.bot.giveawaysdb.get_active_giveaways(ctx.guild.id)
        row = await self._lookup(ctx.guild, giveaway, rows)
        if not row or row["ended"] or row["cancelled"]:
            return await embeds.warn(ctx, "I couldn't find a **running giveaway** by that name")
        winners = await self.end_giveaway(row)
        if winners is None:
            return await embeds.warn(ctx, "That giveaway has **already ended**")
        await embeds.success(ctx, f"Ended the giveaway for **{row['prize']}**")

    @giveaways.command(
        name="cancel",
        description="Delete a giveaway without picking any winners",
        syntax="/giveaways cancel (giveaway)",
        example="/giveaways cancel giveaway:Concert Tickets",
        permission="manage_channels",
        bot="none",
    )
    @app_commands.describe(giveaway="The giveaway to delete")
    @commands.guild_only()
    async def giveaways_cancel(self, ctx: commands.Context, *, giveaway: str) -> None:
        rows = await self.bot.giveawaysdb.get_active_giveaways(ctx.guild.id)
        row = await self._lookup(ctx.guild, giveaway, rows)
        if not row or row["ended"] or row["cancelled"] or row["message_id"] in self._ending:
            return await embeds.warn(ctx, "I couldn't find a **running giveaway** by that name")
        await self.cancel_giveaway(row, ctx.author)
        await embeds.success(ctx, f"Cancelled the giveaway for **{row['prize']}**")

    @giveaways.command(
        name="reroll",
        description="Reroll a winner for a giveaway",
        syntax="/giveaways reroll [giveaway] [winners]",
        example="/giveaways reroll giveaway:Concert Tickets winners:1",
        permission="manage_channels",
        bot="send_messages",
    )
    @app_commands.describe(
        giveaway="Giveaway to reroll (the last one ended in this channel if empty)",
        winners="Number of winners to draw (the giveaway's winner count if empty)",
    )
    @commands.guild_only()
    async def giveaways_reroll(
        self,
        ctx: commands.Context,
        giveaway: str | None = None,
        winners: app_commands.Range[int, 1, 50] | None = None,
    ) -> None:
        ended = await self.bot.giveawaysdb.get_ended_giveaways(ctx.guild.id)
        if giveaway:
            row = await self._lookup(ctx.guild, giveaway, ended)
        else:
            row = next((r for r in ended if r["channel_id"] == ctx.channel.id), None)
        if not row or not row["ended"] or row["cancelled"]:
            return await embeds.warn(ctx, "I couldn't find an **ended giveaway** to reroll")
        picked, error = await self.reroll_giveaway(ctx.guild, row, winners, ctx.author)
        if error:
            return await embeds.warn(ctx, error)
        await embeds.success(
            ctx, f"Rerolled the giveaway for **{row['prize']}**: {', '.join(w.mention for w in picked)}"
        )

    @giveaways.command(
        name="menu",
        description="Manage giveaways",
        syntax="/giveaways menu",
        example="/giveaways menu",
        permission="manage_channels",
        bot="send_messages,embed_links",
    )
    @commands.guild_only()
    async def giveaways_menu(self, ctx: commands.Context) -> None:
        await open_panel(ctx, GiveawaysPanel, cog=self)

    # ------------------------------------------------------- autocomplete
    async def _choices(self, interaction: discord.Interaction, current: str, *, ended: bool):
        db = self.bot.giveawaysdb
        rows = await (db.get_ended_giveaways if ended else db.get_active_giveaways)(interaction.guild.id)
        current = current.lower()
        return [
            app_commands.Choice(
                name=f"{row['prize']} (ended)"[:100] if ended else _choice_name(interaction.guild, row),
                value=str(row["message_id"]),
            )
            for row in rows
            if current in row["prize"].lower()
        ][:25]

    @giveaways_end.autocomplete("giveaway")
    @giveaways_cancel.autocomplete("giveaway")
    async def running_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._choices(interaction, current, ended=False)

    @giveaways_reroll.autocomplete("giveaway")
    async def ended_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._choices(interaction, current, ended=True)

    @giveaways_start.autocomplete("preset")
    async def preset_autocomplete(self, interaction: discord.Interaction, current: str):
        presets = await self.bot.giveawaysdb.get_presets(interaction.guild.id)
        current = current.lower()
        return [
            app_commands.Choice(name=preset["name"][:100], value=str(preset["id"]))
            for preset in presets
            if preset["enabled"] and current in preset["name"].lower()
        ][:25]


async def setup(bot: commands.Bot) -> None:
    bot.add_view(GiveawayEnterView())
    bot.add_view(GiveawayEnterView(enter_id=LEGACY_ENTER_ID, participants=False))
    await bot.add_cog(Giveaways(bot))
