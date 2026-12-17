"""Settings panels, one per feature, opened with ``/<feature> menu`` or
``/overview <feature>``. A bare ``/overview`` shows a server summary with a
menu to every panel.

Works like bleed's ``config`` panels: a header with the feature's icon and an
on/off toggle, one row per setting with a pencil (edit) or View (look at a
list) button, and an optional menu at the bottom (e.g. "Preview a message").
Simple values are edited in a pop-up form; channels, roles and lists of people
in a private card with a picker that starts filled in.

Add a feature by writing a ``Panel`` subclass and calling ``open_panel(ctx,
YourPanel)`` from the feature's ``menu`` subcommand. Each setting row only
asks for what it changes, and the panel redraws itself after every change.
"""

from __future__ import annotations

import math
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from types import SimpleNamespace

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from services import filter as filters
from services import logs
from services.birthday import DEFAULT_GUILD_MESSAGE as BIRTHDAY_DEFAULT_MESSAGE
from utils.birthday_vars import apply_birthday_variables
from utils.constants import color, emote
from utils.duration import format_duration, parse_duration
from utils.setup import hybrid
from utils.voicemaster import DEFAULT_BITRATE, DEFAULT_NAME, region_name, region_options

EDIT_EMOJI = emote.pencil
TIMEOUT = 300

# An editor gets the click and the open panel, and returns nothing: it answers
# the interaction itself and calls ``view.refresh()`` once something changed.
Editor = Callable[[discord.Interaction, "OverviewView"], Awaitable[None]]


@dataclass
class Setting:
    label: str
    value: str
    note: str | None = None
    edit: Editor | None = None
    # Text button instead of the pencil, e.g. "View" for a list you look at.
    button: str | None = None
    # Shown before the label, e.g. a sub-module's on/off icon.
    icon: str | None = None
    # Emoji on the button instead of the pencil, e.g. a toggle for an on/off row.
    emoji: str | None = None


@dataclass
class Panel:
    """One feature's settings. Subclasses fill in ``load``."""

    key = ""
    title = ""
    emoji = ""
    description = ""
    # Who may open the panel, in the same format as a command's ``permission=``
    # (comma = or). Checked with ``bot.perms.resolve`` so fake owners and fake
    # permissions count the same way they do for commands.
    permission = "manage_guild"
    # A personal panel (your own settings) opens anywhere, DMs included, with no
    # permission check; it decides itself which server rows the viewer gets.
    personal = False

    bot: commands.Bot = None
    guild: discord.Guild = None
    viewer: discord.Member = None
    enabled: bool | None = None  # None hides the toggle
    groups: list[list[Setting]] = field(default_factory=list)
    footer: str | None = None
    accent = True  # the panel box takes the server's colour (bleed's Server Logs has none)

    def subheading(self) -> str | None:
        """A small line inside the heading's text block (saves a component on full panels)."""
        return None

    async def load(self) -> None:
        raise NotImplementedError

    def top_items(self, view: OverviewView) -> list[discord.ui.Item]:
        """Items shown right under the heading, before the setting rows."""
        return []

    def bottom_items(self, view: OverviewView) -> list[discord.ui.Item]:
        """Items shown under the last setting row, e.g. a preview menu."""
        return []

    def outside_items(self, view: OverviewView) -> list[discord.ui.Item]:
        """Items under the panel, outside its box, e.g. an action button row."""
        return []

    async def set_enabled(self, value: bool) -> str | None:
        """Turn the feature on or off. Return a reason when it can't be."""
        return None

    # The "bloob Settings" log event this panel's changes are logged under (``settings_<key>``);
    # sub-screens of a feature set it to the feature's key.
    log_key = None

    def snapshot(self) -> dict:
        """What the panel shows, label -> value, compared before and after a save to log the change."""
        shown = {}
        if self.enabled is not None:
            shown["Status"] = "On" if self.enabled else "Off"
        for group in self.groups:
            for setting in group:
                value = setting.value
                if setting.emoji in (emote.toggle_on, emote.toggle_off):
                    value = "On" if setting.emoji == emote.toggle_on else "Off"
                shown[setting.label] = value
        return shown


def _changes(before: dict, after: dict) -> list[str]:
    """``**Label**: old → new`` for every value that changed; sets show what was added and removed."""
    lines = []
    for label in dict.fromkeys([*before, *after]):
        old, new = before.get(label), after.get(label)
        if old == new:
            continue
        if isinstance(old, frozenset) or isinstance(new, frozenset):
            added, removed = (
                sorted((new or frozenset()) - (old or frozenset())),
                sorted((old or frozenset()) - (new or frozenset())),
            )
            if added:
                lines.append(f"**{label} Added**: {_preview(added, 10)}")
            if removed:
                lines.append(f"**{label} Removed**: {_preview(removed, 10)}")
            continue
        lines.append(
            f"**{label}**: {old if old not in (None, '') else 'None'} → {new if new not in (None, '') else 'None'}"
        )
    return lines


def _mention(channel_id) -> str:
    return f"<#{channel_id}>" if channel_id else "Not set"


async def warn(interaction: discord.Interaction, text: str) -> None:
    """Private warning card, styled like the command ``embeds.warn`` replies."""
    card = embeds.interaction_card(interaction, text, level="warn")
    if interaction.response.is_done():
        await interaction.followup.send(view=card, ephemeral=True)
    else:
        await interaction.response.send_message(view=card, ephemeral=True)


def _preview(items: list[str], limit: int = 5) -> str:
    shown = ", ".join(items[:limit])
    extra = len(items) - limit
    return f"{shown} and {extra} more" if extra > 0 else shown


# ----------------------------------------------------------------------
# Small pickers and forms used by the edit buttons
# ----------------------------------------------------------------------


class TextForm(discord.ui.Modal):
    """One-field form; ``apply`` returns a reason when the value is rejected."""

    def __init__(
        self,
        panel_view: OverviewView,
        title: str,
        label: str,
        apply: Callable[[str], Awaitable[str | None]],
        *,
        default: str = "",
        placeholder: str = "",
        long: bool = False,
        required: bool = False,
        max_length: int = 1000,
    ) -> None:
        super().__init__(title=title, timeout=TIMEOUT)
        self.panel_view = panel_view
        self.apply = apply
        self.field = discord.ui.TextInput(
            label=label,
            default=default[:max_length] or None,
            placeholder=placeholder or None,
            style=discord.TextStyle.paragraph if long else discord.TextStyle.short,
            required=required,
            max_length=max_length,
        )
        self.add_item(self.field)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        error = await self.apply(self.field.value or "")
        if error:
            await warn(interaction, error)
            return
        await interaction.response.defer()
        await self.panel_view.refresh()


def _people(guild: discord.Guild, ids: list) -> list[str]:
    names = []
    for raw in ids:
        member = guild.get_member(int(raw))
        names.append(member.mention if member else f"<@{raw}>")
    return names


class ModuleForm(discord.ui.Modal):
    """Pop-up form for one protection module: status, punishment and threshold.

    Mirrors bleed's module forms: every field has a label and a one-line hint,
    choices are dropdowns, and nothing is saved until Submit.
    """

    def __init__(
        self,
        panel_view: OverviewView,
        name: str,
        config: dict,
        save: Callable[[dict], Awaitable[None]],
        *,
        punishments: tuple[str, ...],
        has_limit: bool = False,
        numbers: tuple[NumberField, ...] = (),
    ) -> None:
        super().__init__(title=name[:45], timeout=TIMEOUT)
        self.panel_view = panel_view
        self.config = dict(config)
        self.save = save
        if has_limit:
            numbers = (THRESHOLD, *numbers)
        self.numbers = numbers

        on = bool(config.get("enabled"))
        self.status = discord.ui.Select(
            options=[
                discord.SelectOption(label="On", value="on", default=on),
                discord.SelectOption(label="Off", value="off", default=not on),
            ]
        )
        self.add_item(discord.ui.Label(text="Status", component=self.status))

        current = config.get("punishment", punishments[0])
        self.punishment = discord.ui.Select(
            options=[
                discord.SelectOption(label=PUNISHMENT_NAMES.get(p, p.title()), value=p, default=p == current)
                for p in punishments
            ]
        )
        self.add_item(
            discord.ui.Label(
                text="Punishment",
                description="What happens to whoever sets it off",
                component=self.punishment,
            )
        )

        self.inputs: dict[str, discord.ui.TextInput] = {}
        for number in numbers:
            box = discord.ui.TextInput(
                default=str(config.get(number.key, number.default)),
                max_length=len(str(number.high)),
            )
            self.inputs[number.key] = box
            self.add_item(
                discord.ui.Label(
                    text=number.label,
                    description=f"{number.hint}, from {number.low} to {number.high}",
                    component=box,
                )
            )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        config = dict(self.config)
        config["enabled"] = self.status.values[0] == "on"
        config["punishment"] = self.punishment.values[0]
        for number in self.numbers:
            raw = (self.inputs[number.key].value or "").strip()
            if not raw.isdigit() or not number.low <= int(raw) <= number.high:
                await warn(interaction, f"**{number.label}** has to be a number from {number.low} to {number.high}")
                return
            config[number.key] = int(raw)
        await self.save(config)
        await interaction.response.defer()
        await self.panel_view.refresh()


@dataclass(frozen=True)
class NumberField:
    """A number box in a ModuleForm, saved under ``config[key]``."""

    key: str
    label: str
    hint: str
    low: int
    high: int
    default: int


THRESHOLD = NumberField("limit", "Threshold", "How many it takes to set it off", 1, 10, 3)

PUNISHMENT_NAMES = {"strip": "Strip Staff", "kick": "Kick", "ban": "Ban"}


class PeopleCard(discord.ui.LayoutView):
    """Private card listing a set of people, with a picker to change who's in it.

    The picker starts filled with the current list, so the selection is the
    edit: add someone by picking them, remove them with their x.
    """

    def __init__(
        self,
        panel_view: OverviewView,
        title: str,
        hint: str,
        current: list[int],
        apply: Callable[[set[int], list[discord.abc.User]], Awaitable[str | None]],
        *,
        placeholder: str,
        limit: int = 25,
    ) -> None:
        super().__init__(timeout=TIMEOUT)
        self.panel_view = panel_view
        self.apply = apply
        self.current = set(current)
        # A picker holds at most 25 people; anyone past that isn't shown in
        # it and must not count as removed when the selection changes.
        self.shown = set(current[:25])

        lines = []
        for number, user_id in enumerate(current, start=1):
            user = panel_view.panel.bot.get_user(user_id)
            kind = "bot" if user and user.bot else "member"
            lines.append(f"`{number}` <@{user_id}> (`{user_id}`) · {kind}")

        picker = discord.ui.UserSelect(
            placeholder=placeholder,
            min_values=0,
            max_values=limit,
            default_values=[
                discord.SelectDefaultValue(id=user_id, type=discord.SelectDefaultValueType.user)
                for user_id in current[:25]
            ],
        )
        picker.callback = self._picked
        self.picker = picker

        children = [discord.ui.TextDisplay(f"### {title}\n-# {hint}")]
        if lines:
            children.append(discord.ui.TextDisplay("\n".join(lines)))
        children.append(discord.ui.ActionRow(picker))
        self.add_item(discord.ui.Container(*children))

    async def _picked(self, interaction: discord.Interaction) -> None:
        picked = {user.id for user in self.picker.values}
        added = [user for user in self.picker.values if user.id not in self.current]
        wanted = (self.current - (self.shown - picked)) | picked
        error = await self.apply(wanted, added)
        if error:
            await warn(interaction, error)
            return
        await interaction.response.edit_message(
            view=discord.ui.LayoutView().add_item(
                discord.ui.Container(
                    discord.ui.TextDisplay(f"{emote.approve} Saved, {len(wanted)} in the list now"),
                )
            )
        )
        self.stop()
        await self.panel_view.refresh()


# ----------------------------------------------------------------------
# Panels
# ----------------------------------------------------------------------


class ChannelCard(discord.ui.LayoutView):
    """Private card with a channel picker that starts on the current channel.

    Picking a channel saves it; clearing the picker with its x clears the setting.
    """

    def __init__(
        self,
        panel_view: OverviewView,
        title: str,
        hint: str,
        current: int | None,
        apply: Callable[[discord.abc.GuildChannel | None], Awaitable[str | None]],
        *,
        channel_types: tuple = (discord.ChannelType.text, discord.ChannelType.news),
    ) -> None:
        super().__init__(timeout=TIMEOUT)
        self.panel_view = panel_view
        self.apply = apply
        defaults = (
            [discord.SelectDefaultValue(id=current, type=discord.SelectDefaultValueType.channel)] if current else []
        )
        self.picker = discord.ui.ChannelSelect(
            placeholder="Pick a channel",
            channel_types=list(channel_types),
            min_values=0,
            max_values=1,
            default_values=defaults,
        )
        self.picker.callback = self._picked
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {title}\n-# {hint}"),
                discord.ui.ActionRow(self.picker),
            )
        )

    async def _picked(self, interaction: discord.Interaction) -> None:
        channel = None
        if self.picker.values:
            picked = self.picker.values[0]
            channel = interaction.guild.get_channel_or_thread(picked.id) or picked
        error = await self.apply(channel)
        if error:
            await warn(interaction, error)
            return
        done = f"Set to {channel.mention}" if channel else "Cleared"
        await interaction.response.edit_message(
            view=discord.ui.LayoutView().add_item(
                discord.ui.Container(discord.ui.TextDisplay(f"{emote.approve} {done}"))
            )
        )
        self.stop()
        await self.panel_view.refresh()


class Form(discord.ui.Modal):
    """Pop-up form of labelled fields. ``apply`` reads them and returns a reason when rejected."""

    def __init__(
        self,
        panel_view: OverviewView,
        title: str,
        items: list[discord.ui.Item],
        apply: Callable[[], Awaitable[str | None]],
    ) -> None:
        super().__init__(title=title, timeout=TIMEOUT)
        self.panel_view = panel_view
        self.apply = apply
        for item in items:
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        error = await self.apply()
        if error:
            await warn(interaction, error)
            return
        await interaction.response.defer()
        await self.panel_view.refresh()


class MenuForm(discord.ui.Modal):
    """Pop-up form for a list menu's Add and Remove (filtered words, level roles).

    ``apply`` returns a reason when it can't be done; otherwise the menu reloads and redraws.
    """

    def __init__(self, menu: discord.ui.LayoutView, title: str, items: list[discord.ui.Item], apply) -> None:
        super().__init__(title=title, timeout=TIMEOUT)
        self.menu = menu
        self.apply = apply
        for item in items:
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        error = await self.apply()
        if error:
            await warn(interaction, error)
            return
        await self.menu.load()
        await interaction.response.edit_message(view=self.menu)
        if self.menu.on_change:
            await self.menu.on_change()


def _channel_picker(current: int | None, types: tuple) -> discord.ui.ChannelSelect:
    return discord.ui.ChannelSelect(
        channel_types=list(types),
        min_values=0,
        max_values=1,
        required=False,
        default_values=(
            [discord.SelectDefaultValue(id=current, type=discord.SelectDefaultValueType.channel)] if current else []
        ),
    )


async def _send_preview(interaction: discord.Interaction, panel: Panel, text: str) -> None:
    """Show a message script (plain text, ``{embed}`` or ``{container}``) only to the viewer, as it will be sent."""
    fake_ctx = SimpleNamespace(guild=panel.guild, author=interaction.user, channel=interaction.channel)
    parser = panel.bot.embedparser
    quiet = discord.AllowedMentions.none()
    if text.startswith("{container}"):
        container_view, _, _, _ = parser.parse(text, fake_ctx)
        await interaction.response.send_message(view=container_view, ephemeral=True, allowed_mentions=quiet)
    elif text.startswith("{embed}"):
        embed, embed_view, content, _ = parser.parse(text, fake_ctx)
        await interaction.response.send_message(
            content=content,
            embed=embed,
            view=embed_view,
            ephemeral=True,
            allowed_mentions=quiet,
        )
    else:
        await interaction.response.send_message(
            parser.replacevariables(text, fake_ctx),
            ephemeral=True,
            allowed_mentions=quiet,
        )


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'s' if count != 1 else ''}"


CONFESSION_ALLOWED = {
    "allow_attachments": "Attachments",
    "allow_links": "Links and Invites",
    "allow_mentions": "Mentions",
}


class ConfessionsPanel(Panel):
    key = "confessions"
    title = "Confessions"
    emoji = emote.overview
    description = "Anonymous confessions channel, reports and blocks"

    config: dict = None

    @property
    def cog(self):
        return self.bot.get_cog("Confession")

    async def load(self) -> None:
        cog = self.cog
        gid = self.guild.id
        config = self.config = await cog.get_config(gid)
        words = await cog.get_blacklisted_words(gid)
        blocked = await cog.get_blocked_ids(gid)

        anonymous = config["anonymous"]
        minutes = config["cooldown_minutes"]
        role_id = config["required_role_id"]
        days = config["min_member_days"]
        limits = ([f"Needs <@&{role_id}>"] if role_id else []) + (
            [f"{_plural(days, 'day')} in the server"] if days else []
        )
        allowed = [name for key, name in CONFESSION_ALLOWED.items() if config[key]]
        missing = [name for key, name in CONFESSION_ALLOWED.items() if not config[key]]

        self.enabled = bool(config["is_enabled"])
        self.groups = [
            [
                Setting("Channel", _mention(config["channel_id"]), edit=self.edit_channel),
                Setting("Reports", _mention(config["logs_channel_id"]), edit=self.edit_reports),
                Setting("Message", "Custom" if config["message"] else "Default", edit=self.edit_message),
                Setting(
                    "Anonymous",
                    "Yes" if anonymous else "No",
                    "Nobody can see who posted" if anonymous else "The server owner can see who posted",
                    edit=self.toggle_anonymous,
                    emoji=emote.toggle_on if anonymous else emote.toggle_off,
                ),
            ],
            [
                Setting("Cooldown", _plural(minutes, "minute") if minutes else "Off", edit=self.edit_cooldown),
                Setting(
                    "Who Can Post",
                    "Limited" if limits else "Everyone",
                    " · ".join(limits) or None,
                    edit=self.edit_who,
                ),
                Setting(
                    "Allowed",
                    ", ".join(allowed).capitalize() if allowed else "Text only",
                    f"No {', '.join(missing).lower()}" if allowed and missing else None,
                    edit=self.edit_allowed,
                ),
                Setting("Blocked Words", str(len(words)), edit=self.edit_words),
                Setting("Blocked", _plural(len(blocked), "member") if blocked else "Not set", edit=self.edit_blocked),
            ],
        ]

    async def set_enabled(self, value: bool) -> str | None:
        if value and not (await self.cog.get_config(self.guild.id))["channel_id"]:
            return "Set a channel first"
        await self.cog.set_config(self.guild.id, is_enabled=value)
        return None

    async def edit_channel(self, interaction: discord.Interaction, view: OverviewView) -> None:
        picker = _channel_picker(
            self.config["channel_id"],
            (discord.ChannelType.text, discord.ChannelType.news, discord.ChannelType.public_thread),
        )

        async def apply():
            if not picker.values:
                await self.cog.set_config(self.guild.id, channel_id=None)
                return None
            channel = self.guild.get_channel_or_thread(picker.values[0].id)
            return await self.cog.set_channel(self.guild, channel)

        label = discord.ui.Label(
            text="Channel", description="Where confessions are posted. Clear it to stop posting", component=picker
        )
        await interaction.response.send_modal(Form(view, "Confession Channel", [label], apply))

    async def edit_reports(self, interaction: discord.Interaction, view: OverviewView) -> None:
        picker = _channel_picker(self.config["logs_channel_id"], (discord.ChannelType.text, discord.ChannelType.news))

        async def apply():
            channel = self.guild.get_channel(picker.values[0].id) if picker.values else None
            if channel is not None and not channel.permissions_for(self.guild.me).send_messages:
                return f"I need **Send Messages** in {channel.mention}"
            await self.cog.set_config(self.guild.id, logs_channel_id=channel.id if channel else None)
            return None

        label = discord.ui.Label(
            text="Reports", description="Where reported confessions go. Clear it to turn reports off", component=picker
        )
        await interaction.response.send_modal(Form(view, "Reports Channel", [label], apply))

    async def edit_message(self, interaction: discord.Interaction, view: OverviewView) -> None:
        from commands.fun.confession import DEFAULT_MESSAGE

        box = discord.ui.TextInput(
            style=discord.TextStyle.paragraph,
            default=self.config["message"],
            placeholder=DEFAULT_MESSAGE[:100],
            required=False,
            max_length=2000,
        )

        async def apply():
            await self.cog.set_config(self.guild.id, message=(box.value or "").strip() or None)
            return None

        items = [
            discord.ui.TextDisplay(
                "**Variables**\n-# `{confession.number}` `{confession.text}` `{confession.date}` `{guild.name}` "
                "`{guild.id}` `{guild.count}` `{guild.icon}`. A button labelled Report reports the confession"
            ),
            discord.ui.Label(text="Message", description="Leave it empty for the default", component=box),
        ]
        await interaction.response.send_modal(Form(view, "Confession Message", items, apply))

    async def toggle_anonymous(self, interaction: discord.Interaction, view: OverviewView) -> None:
        await self.cog.set_config(self.guild.id, anonymous=not self.config["anonymous"])
        await view.refresh(interaction)

    async def edit_cooldown(self, interaction: discord.Interaction, view: OverviewView) -> None:
        box = discord.ui.TextInput(default=str(self.config["cooldown_minutes"]), max_length=4)

        async def apply():
            raw = (box.value or "").strip()
            if not raw.isdigit() or int(raw) > 1440:
                return "**Cooldown** has to be a number from 0 to 1440"
            await self.cog.set_config(self.guild.id, cooldown_minutes=int(raw))
            return None

        label = discord.ui.Label(
            text="Cooldown", description="Minutes between a member's confessions, 0 to 1440", component=box
        )
        await interaction.response.send_modal(Form(view, "Cooldown", [label], apply))

    async def edit_who(self, interaction: discord.Interaction, view: OverviewView) -> None:
        role_id = self.config["required_role_id"]
        role = discord.ui.RoleSelect(
            min_values=0,
            max_values=1,
            required=False,
            default_values=(
                [discord.SelectDefaultValue(id=role_id, type=discord.SelectDefaultValueType.role)] if role_id else []
            ),
        )
        days = discord.ui.TextInput(default=str(self.config["min_member_days"]), max_length=4)

        async def apply():
            raw = (days.value or "").strip()
            if not raw.isdigit():
                return "**Time in the server** has to be a number of days, 0 or more"
            picked = role.values[0] if role.values else None
            if picked is not None and picked.is_default():
                picked = None
            await self.cog.set_config(
                self.guild.id, required_role_id=picked.id if picked else None, min_member_days=int(raw)
            )
            return None

        items = [
            discord.ui.Label(
                text="Required Role",
                description="Members need this role to post. Clear it for everyone",
                component=role,
            ),
            discord.ui.Label(
                text="Time in the server", description="Days a member must have been here, 0 for any", component=days
            ),
        ]
        await interaction.response.send_modal(Form(view, "Who Can Post", items, apply))

    async def edit_allowed(self, interaction: discord.Interaction, view: OverviewView) -> None:
        boxes = discord.ui.CheckboxGroup(
            required=False,
            min_values=0,
            max_values=len(CONFESSION_ALLOWED),
            options=[
                discord.CheckboxGroupOption(label=name, value=key, default=bool(self.config[key]))
                for key, name in CONFESSION_ALLOWED.items()
            ],
        )

        async def apply():
            await self.cog.set_config(self.guild.id, **{key: key in boxes.values for key in CONFESSION_ALLOWED})
            return None

        label = discord.ui.Label(text="Allowed", description="What confessions can contain", component=boxes)
        await interaction.response.send_modal(Form(view, "Allowed", [label], apply))

    async def edit_words(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(raw: str):
            wanted = {w.strip().lower() for w in raw.replace("\n", ",").split(",") if w.strip()}
            current = set(await self.cog.get_blacklisted_words(self.guild.id))
            for word in current - wanted:
                await self.cog.remove_blacklisted_word(self.guild.id, word)
            for word in wanted - current:
                await self.cog.add_blacklisted_word(self.guild.id, word[:100], interaction.user.id)
            return None

        words = await self.cog.get_blacklisted_words(self.guild.id)
        await interaction.response.send_modal(
            TextForm(
                view,
                "Blocked Words",
                "Words, separated by commas",
                apply,
                default=", ".join(words),
                placeholder="word, another word",
                long=True,
                max_length=4000,
            )
        )

    async def edit_blocked(self, interaction: discord.Interaction, view: OverviewView) -> None:
        current = await self.cog.get_blocked_ids(self.guild.id)
        # A picker holds at most 25 people; anyone past that isn't shown in it
        # and must not count as removed.
        shown = set(current[:25])
        picker = discord.ui.UserSelect(
            min_values=0,
            max_values=25,
            required=False,
            default_values=[
                discord.SelectDefaultValue(id=user_id, type=discord.SelectDefaultValueType.user)
                for user_id in current[:25]
            ],
        )

        async def apply():
            picked = {user.id for user in picker.values}
            for user_id in picked - set(current):
                problem = self.cog.block_problem(self.guild, user_id)
                if problem:
                    return problem
            wanted = (set(current) - (shown - picked)) | picked
            for user_id in set(current) - wanted:
                await self.cog.unblock_user(self.guild.id, user_id)
            for user_id in wanted - set(current):
                await self.cog.block_user(self.guild.id, user_id, interaction.user.id)
            return None

        label = discord.ui.Label(text="Blocked", description="Blocked members can't post confessions", component=picker)
        await interaction.response.send_modal(Form(view, "Blocked", [label], apply))

    def bottom_items(self, view: OverviewView) -> list[discord.ui.Item]:
        menu = discord.ui.Select(
            placeholder="Preview a message",
            options=[discord.SelectOption(label="Confession", value="confession")],
        )

        async def callback(interaction: discord.Interaction) -> None:
            await self.cog.preview(interaction, self.config)

        menu.callback = callback
        return [discord.ui.ActionRow(menu)]


class SecurityPanel(Panel):
    """Shared pieces of the antinuke and antiraid panels."""

    permission = "server_owner,security_admin"
    whitelist_allows_bots = True

    async def _whitelist_row(self) -> Setting:
        whitelist = [int(x) for x in await self.bot.guildsdb.get_security_whitelist(str(self.guild.id))]
        bots = sum(1 for uid in whitelist if (u := self.bot.get_user(uid)) is not None and u.bot)
        people = len(whitelist) - bots
        parts = [f"{bots} bot{'s' if bots != 1 else ''}"] if bots else []
        if people or not bots:
            parts.append(f"{people} member{'s' if people != 1 else ''}")
        return Setting(
            "Whitelist", ", ".join(parts) if whitelist else "Not set", edit=self.view_whitelist, button="View"
        )

    async def _admins_row(self) -> Setting:
        admins = await self.bot.guildsdb.get_security_admins(str(self.guild.id))
        return Setting("Admins", str(len(admins)) if admins else "Not set", edit=self.view_admins, button="View")

    async def _whitelist_rows(self) -> list[Setting]:
        return [await self._whitelist_row(), await self._admins_row()]

    async def view_whitelist(self, interaction: discord.Interaction, view: OverviewView) -> None:
        gid = str(self.guild.id)
        current = [int(x) for x in await self.bot.guildsdb.get_security_whitelist(gid)]

        async def apply(wanted: set[int], added: list) -> str | None:
            for user in added:
                if user.id == self.guild.owner_id:
                    return "The server owner is already immune"
                if user.bot and not self.whitelist_allows_bots:
                    return f"{user.mention} is a bot. Whitelist bots from `/antinuke menu`"
                if await self.bot.perms.issecurityadmin(self.guild.id, user.id):
                    return f"{user.mention} is an admin, so they're already immune"
            for user_id in set(current) - wanted:
                await self.bot.guildsdb.remove_security_whitelist(gid, str(user_id))
            for user_id in wanted - set(current):
                await self.bot.guildsdb.add_security_whitelist(gid, str(user_id))
            return None

        card = PeopleCard(
            view,
            f"{self.title} whitelist",
            "Whitelisted members and bots never set off antinuke or antiraid",
            current,
            apply,
            placeholder="Pick who's whitelisted",
        )
        await interaction.response.send_message(view=card, ephemeral=True)

    async def view_admins(self, interaction: discord.Interaction, view: OverviewView) -> None:
        gid = str(self.guild.id)
        current = [int(x) for x in await self.bot.guildsdb.get_security_admins(gid)]
        is_owner = await self.bot.perms.isowner_id(self.guild, interaction.user.id)

        if not is_owner:
            # Same list, without the picker: only the owner changes admins.
            lines = [f"`{n}` <@{uid}> (`{uid}`)" for n, uid in enumerate(current, start=1)]
            text = f"### {emote.overview} Admins\n-# Only the server owner can change this list"
            if lines:
                text += "\n" + "\n".join(lines)
            card = discord.ui.LayoutView().add_item(discord.ui.Container(discord.ui.TextDisplay(text)))
            await interaction.response.send_message(view=card, ephemeral=True)
            return

        async def apply(wanted: set[int], added: list) -> str | None:
            for user in added:
                if user.bot:
                    return f"{user.mention} is a bot and can't be an admin"
                if user.id == self.guild.owner_id:
                    return "The server owner already has full access"
            for user_id in set(current) - wanted:
                await self.bot.guildsdb.remove_security_admin(gid, str(user_id))
            for user_id in wanted - set(current):
                await self.bot.guildsdb.add_security_admin(gid, str(user_id))
            return None

        card = PeopleCard(
            view,
            "Admins",
            "Admins can change antinuke and antiraid, and neither ever punishes them",
            current,
            apply,
            placeholder="Pick the admins",
        )
        await interaction.response.send_message(view=card, ephemeral=True)


NUKE_PUNISHMENTS = ("strip", "kick", "ban")
NUKE_DEFAULT = {"enabled": False, "limit": 3, "punishment": "strip"}


@dataclass
class Module:
    """One antinuke protection as it's shown and stored."""

    key: str
    name: str
    columns: tuple[str, ...]  # columns that share this setting
    table: str = "security"  # "security" or "guild"
    has_limit: bool = True


class AntinukePanel(SecurityPanel):
    key = "antinuke"
    title = "Antinuke"
    emoji = emote.security
    description = "Stop staff from mass deleting, banning or handing out admin"

    MODULES = (
        Module("kicks", "Mass Kicks", ("anti_kick",)),
        Module("bans", "Mass Bans", ("anti_ban",)),
        Module("webhooks", "Webhooks", ("anti_webhook_create",)),
        Module("channels", "Channels", ("anti_channel_create", "anti_channel_delete")),
        Module("roles", "Roles", ("anti_role_create", "anti_role_delete")),
        Module("everyone", "Everyone Pings", ("anti_emoji_delete",)),
        Module("permissions", "Permissions", ("antinuke_permissions",), table="guild"),
        Module("vanity", "Vanity", ("antinuke_vanity",), table="guild", has_limit=False),
    )

    configs: dict = None

    async def load(self) -> None:
        gid = str(self.guild.id)
        security = await self.bot.guildsdb.get_security(gid) or {}
        data = await self.bot.guildsdb.get(gid) or {}
        self.enabled = bool(security.get("antinuke_enabled"))

        self.configs = {}
        for module in self.MODULES:
            source = security if module.table == "security" else data
            config = {**NUKE_DEFAULT, **(source.get(module.columns[0]) or {})}
            if not module.has_limit:
                config.pop("limit", None)
            self.configs[module.key] = config

        self.groups = [await self._whitelist_rows()]

    @staticmethod
    def _state(config: dict, module: Module) -> str:
        if not config.get("enabled"):
            return "Off"
        punishment = PUNISHMENT_NAMES.get(config.get("punishment", "strip"), "Strip Staff")
        if module.has_limit:
            return f"On · {punishment} at {config.get('limit', 3)}"
        return f"On · {punishment}"

    def top_items(self, view: OverviewView) -> list[discord.ui.Item]:
        icons = []
        for module in self.MODULES:
            icon = emote.enabled if self.configs[module.key].get("enabled") else emote.disabled
            icons.append(f"{icon} {module.name}")

        menu = discord.ui.Select(
            placeholder="Edit a module",
            options=[
                discord.SelectOption(
                    label=module.name, value=module.key, description=self._state(self.configs[module.key], module)
                )
                for module in self.MODULES
            ],
        )

        async def picked(interaction: discord.Interaction) -> None:
            module = next(m for m in self.MODULES if m.key == menu.values[0])
            await interaction.response.send_modal(
                ModuleForm(
                    view,
                    module.name,
                    self.configs[module.key],
                    self._saver(module),
                    punishments=NUKE_PUNISHMENTS,
                    has_limit=module.has_limit,
                )
            )

        menu.callback = picked
        return [
            discord.ui.TextDisplay("**Modules**\n" + "  ".join(icons)),
            discord.ui.ActionRow(menu),
        ]

    def _saver(self, module: Module):
        async def save(config: dict) -> None:
            gid = str(self.guild.id)
            if not module.has_limit:
                config.pop("limit", None)
            kwargs = {column: config for column in module.columns}
            if module.table == "security":
                if config.get("enabled"):
                    kwargs["antinuke_enabled"] = True
                await self.bot.guildsdb.set_security(gid, **kwargs)
            else:
                await self.bot.guildsdb.update(gid, **kwargs)
                if config.get("enabled"):
                    await self.bot.guildsdb.set_security(gid, antinuke_enabled=True)

        return save

    async def set_enabled(self, value: bool) -> str | None:
        await self.bot.guildsdb.set_security(str(self.guild.id), antinuke_enabled=value)
        return None

    def snapshot(self) -> dict:
        shown = super().snapshot()
        for module in self.MODULES:
            shown[module.name] = self._state(self.configs[module.key], module)
        return shown


RAID_PUNISHMENTS = ("kick", "ban")
ACCOUNT_AGE = NumberField("days", "Account Age In Days", "Accounts younger than this are punished", 1, 9999, 7)


class AntiraidPanel(SecurityPanel):
    key = "antiraid"
    title = "Antiraid"
    emoji = emote.security
    description = "Keep out new accounts, default avatars and unapproved bots"
    whitelist_allows_bots = False

    async def load(self) -> None:
        gid = str(self.guild.id)
        security = await self.bot.guildsdb.get_security(gid) or {}
        data = await self.bot.guildsdb.get(gid) or {}

        def config(raw):
            return {"enabled": False, "punishment": "kick", **(raw or {})}

        days = int(security.get("antiraid_join_threshold") or ACCOUNT_AGE.default)
        new_accounts = {**config(security.get("antiraid_newaccount_config")), "days": days}

        self.enabled = None
        self.groups = [
            [
                self._row(
                    "New Accounts",
                    new_accounts,
                    f"Under {days} day{'s' if days != 1 else ''} old",
                    self._saver("antiraid_newaccount_config", security_table=True),
                    numbers=(ACCOUNT_AGE,),
                ),
                self._row(
                    "Default Avatars",
                    config(security.get("antiraid_avatar_config")),
                    "No profile picture",
                    self._saver("antiraid_avatar_config", security_table=True),
                ),
                self._row(
                    "Bots",
                    config(data.get("antiraid_bot_config")),
                    "Added by someone not on the whitelist",
                    self._saver("antiraid_bot_config", security_table=False),
                ),
            ],
            [await self._honeypot_row(), await self._whitelist_row()],
        ]

    def _row(self, name: str, config: dict, rule: str, save, *, numbers=()) -> Setting:
        on = bool(config.get("enabled"))
        punishment = PUNISHMENT_NAMES.get(config.get("punishment", "kick"), "Kick")

        async def edit(interaction: discord.Interaction, view: OverviewView) -> None:
            await interaction.response.send_modal(
                ModuleForm(
                    view,
                    name,
                    config,
                    save,
                    punishments=RAID_PUNISHMENTS,
                    numbers=numbers,
                )
            )

        return Setting(
            name, "On" if on else "Off", f"{rule} · {punishment}", edit, icon=emote.enabled if on else emote.disabled
        )

    def _saver(self, column: str, *, security_table: bool):
        async def save(config: dict) -> None:
            gid = str(self.guild.id)
            config.pop("limit", None)
            days = config.pop("days", None)
            if security_table:
                kwargs = {column: config}
                if days is not None:
                    kwargs["antiraid_join_threshold"] = days
                await self.bot.guildsdb.set_security(gid, **kwargs)
            else:
                await self.bot.guildsdb.update(gid, **{column: config})

        return save

    async def _honeypot_channels(self) -> list[dict]:
        rows = await self.bot.guildsdb.get_honeypot_channels(str(self.guild.id))
        return [row for row in rows if self.guild.get_channel(int(row["channel_id"]))]

    async def _honeypot_row(self) -> Setting:
        rows = await self._honeypot_channels()
        value = f"{len(rows)} channel{'s' if len(rows) != 1 else ''}" if rows else "Off"
        return Setting("Honeypot", value, edit=self.view_honeypot, button="View")

    async def view_honeypot(self, interaction: discord.Interaction, view: OverviewView) -> None:
        rows = await self._honeypot_channels()
        lines = [
            f"`{n}` <#{row['channel_id']}> · {row.get('punishment', 'softban')} · caught {row.get('kicks', 0)}"
            for n, row in enumerate(rows, start=1)
        ]
        text = (
            f"### {emote.overview} Honeypot\n-# Anyone who talks in these channels is punished. "
            "Change them with `honeypot add` and `honeypot remove`"
        )
        if lines:
            text += "\n" + "\n".join(lines)
        card = discord.ui.LayoutView().add_item(discord.ui.Container(discord.ui.TextDisplay(text)))
        await interaction.response.send_message(view=card, ephemeral=True)


class RoleCard(discord.ui.LayoutView):
    """Private card with a role picker that starts on the current role.

    Picking a role saves it; clearing the picker with its x clears the setting.
    """

    def __init__(
        self,
        panel_view: OverviewView,
        title: str,
        hint: str,
        current: int | None,
        apply: Callable[[discord.Role | None], Awaitable[str | None]],
    ) -> None:
        super().__init__(timeout=TIMEOUT)
        self.panel_view = panel_view
        self.apply = apply
        defaults = [discord.SelectDefaultValue(id=current, type=discord.SelectDefaultValueType.role)] if current else []
        self.picker = discord.ui.RoleSelect(
            placeholder="Pick a role",
            min_values=0,
            max_values=1,
            default_values=defaults,
        )
        self.picker.callback = self._picked
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {title}\n-# {hint}"),
                discord.ui.ActionRow(self.picker),
            )
        )

    async def _picked(self, interaction: discord.Interaction) -> None:
        role = self.picker.values[0] if self.picker.values else None
        error = await self.apply(role)
        if error:
            await warn(interaction, error)
            return
        done = f"Set to {role.mention}" if role else "Cleared"
        await interaction.response.edit_message(
            view=discord.ui.LayoutView().add_item(
                discord.ui.Container(discord.ui.TextDisplay(f"{emote.approve} {done}"))
            )
        )
        self.stop()
        await self.panel_view.refresh()


class BirthdayMessageForm(discord.ui.Modal):
    """Pop-up form for the birthday announcement: the text and whether it pings."""

    def __init__(self, panel_view: OverviewView, panel: BirthdayPanel) -> None:
        super().__init__(title="Birthday Message", timeout=TIMEOUT)
        self.panel_view = panel_view
        self.panel = panel
        config = panel.config

        self.text = discord.ui.TextInput(
            style=discord.TextStyle.paragraph,
            default=(config.get("message") or "")[:2000] or None,
            placeholder=BIRTHDAY_DEFAULT_MESSAGE[:100],
            required=False,
            max_length=2000,
        )
        self.add_item(
            discord.ui.Label(
                text="Message",
                description="Leave it empty for the default. Variables like {user.mention} work",
                component=self.text,
            )
        )

        pings = bool(config.get("allow_mentions"))
        self.pings = discord.ui.Select(
            options=[
                discord.SelectOption(label="Yes", value="yes", default=pings),
                discord.SelectOption(label="No", value="no", default=not pings),
            ]
        )
        self.add_item(
            discord.ui.Label(
                text="Ping",
                description="Let a custom message ping roles and @everyone (the default always pings)",
                component=self.pings,
            )
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        text = (self.text.value or "").strip()
        await self.panel.bot.guildsdb.set_birthday_message(
            str(self.panel.guild.id),
            text or None,
            allow_mentions=self.pings.values[0] == "yes",
        )
        await interaction.response.defer()
        await self.panel_view.refresh()


class BirthdayPanel(Panel):
    key = "birthday"
    title = "Birthdays"
    emoji = emote.overview
    description = "Birthday announcements and the birthday role"

    config: dict = None

    async def load(self) -> None:
        config = self.config = await self.bot.guildsdb.get_birthday_config(str(self.guild.id)) or {}
        role_id = config.get("role_id")

        self.enabled = bool(config.get("enabled"))
        self.groups = [
            [
                Setting("Channel", _mention(config.get("channel_id")), edit=self.edit_channel),
                Setting("Role", f"<@&{role_id}>" if role_id else "Not set", edit=self.edit_role),
                Setting("Message", "Custom" if config.get("message") else "Default", edit=self.edit_message),
            ]
        ]

    async def set_enabled(self, value: bool) -> str | None:
        if value and not self.config.get("channel_id"):
            return "Set a channel first"
        await self.bot.guildsdb.set_birthday_enabled(str(self.guild.id), value)
        return None

    async def edit_channel(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(channel):
            if channel is not None and not channel.permissions_for(self.guild.me).send_messages:
                return f"I need **Send Messages** in {channel.mention}"
            await self.bot.guildsdb.set_birthday_channel(str(self.guild.id), channel.id if channel else None)
            return None

        card = ChannelCard(
            view,
            "Birthday channel",
            "Birthdays are announced here. Clear it to stop announcing",
            self.config.get("channel_id"),
            apply,
        )
        await interaction.response.send_message(view=card, ephemeral=True)

    async def edit_role(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(role):
            if role is not None:
                if role.is_default() or role.managed:
                    return f"{role.mention} can't be given out"
                if role >= self.guild.me.top_role:
                    return f"I can't give {role.mention}, it's above my highest role"
            await self.bot.guildsdb.set_birthday_role(str(self.guild.id), role.id if role else None)
            return None

        card = RoleCard(
            view,
            "Birthday role",
            "Members get this role for 24 hours on their birthday. Clear it to give none",
            self.config.get("role_id"),
            apply,
        )
        await interaction.response.send_message(view=card, ephemeral=True)

    async def edit_message(self, interaction: discord.Interaction, view: OverviewView) -> None:
        await interaction.response.send_modal(BirthdayMessageForm(view, self))

    def bottom_items(self, view: OverviewView) -> list[discord.ui.Item]:
        menu = discord.ui.Select(
            placeholder="Preview a message",
            options=[discord.SelectOption(label="Birthday Message", value="birthday")],
        )

        async def callback(interaction: discord.Interaction) -> None:
            await self.preview(interaction)

        menu.callback = callback
        return [discord.ui.ActionRow(menu)]

    async def preview(self, interaction: discord.Interaction) -> None:
        """Show the birthday message the way it will be posted, only to the viewer."""
        config = self.config or {}
        member = interaction.user
        today = discord.utils.utcnow().date()
        text = apply_birthday_variables(
            config.get("message") or BIRTHDAY_DEFAULT_MESSAGE,
            member,
            date(2000, today.month, min(today.day, 28)),
            config,
        )
        await _send_preview(interaction, self, text)


class FieldForm(discord.ui.Modal):
    """One-field pop-up form with a label and a one-line description.

    ``component`` is a TextInput or a Select; ``apply`` gets its value and
    returns a reason when the value is rejected.
    """

    def __init__(
        self,
        panel_view: OverviewView,
        title: str,
        label: str,
        description: str,
        component: discord.ui.TextInput | discord.ui.Select,
        apply: Callable[[str], Awaitable[str | None]],
    ) -> None:
        super().__init__(title=title, timeout=TIMEOUT)
        self.panel_view = panel_view
        self.apply = apply
        self.component = component
        self.add_item(discord.ui.Label(text=label, description=description, component=component))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if isinstance(self.component, discord.ui.Select):
            value = self.component.values[0] if self.component.values else ""
        else:
            value = (self.component.value or "").strip()
        error = await self.apply(value)
        if error:
            await warn(interaction, error)
            return
        await interaction.response.defer()
        await self.panel_view.refresh()


class VoiceMasterSettings(Panel):
    key = "voicemaster"
    title = "VoiceMaster"
    emoji = emote.overview
    description = "Join to Create voice channels and their defaults"
    permission = "administrator"

    config: dict = None

    async def save(self, **values) -> None:
        await self.bot.guildsdb.set_voicemaster(str(self.guild.id), **values)

    async def load(self) -> None:
        config = self.config = await self.bot.guildsdb.get_voicemaster(str(self.guild.id)) or {}
        join_role = config.get("join_role_id")
        lock_role = config.get("lock_role_id")
        interface_on = config.get("send_interface") is not False

        self.groups = [
            [
                Setting("Join Role", f"<@&{join_role}>" if join_role else "Not set", edit=self.edit_join_role),
                Setting("Lock Role", f"<@&{lock_role}>" if lock_role else "@everyone", edit=self.edit_lock_role),
            ],
            [
                Setting("Name", f"`{config.get('default_name') or DEFAULT_NAME}`", edit=self.edit_name),
                Setting("Region", region_name(config.get("default_region")), edit=self.edit_region),
                Setting("Bitrate", f"{config.get('default_bitrate') or DEFAULT_BITRATE}kbps", edit=self.edit_bitrate),
            ],
            [
                Setting(
                    "Interface Panel",
                    "",
                    edit=self.toggle_interface,
                    emoji=emote.toggle_on if interface_on else emote.toggle_off,
                ),
            ],
        ]

    def top_items(self, view: OverviewView) -> list[discord.ui.Item]:
        config = self.config or {}
        if not config.get("enabled"):
            return [discord.ui.TextDisplay("-# Not set up yet, run `/voicemaster setup` first")]
        return [
            discord.ui.TextDisplay(
                f"-# Join to Create: {_mention(config.get('jtc_channel_id'))}"
                f" • Interface: {_mention(config.get('panel_channel_id'))}"
            )
        ]

    def outside_items(self, view: OverviewView) -> list[discord.ui.Item]:
        if not (self.config or {}).get("enabled"):
            return []
        button = discord.ui.Button(label="Resend Interface", style=discord.ButtonStyle.secondary)

        async def callback(interaction: discord.Interaction) -> None:
            from commands.server.voicemaster import resend_interface

            channel, error = await resend_interface(self.bot, self.guild)
            if error:
                await warn(interaction, error)
                return
            card = embeds.interaction_card(interaction, f"Interface **resent** to {channel.mention}", level="success")
            await interaction.response.send_message(view=card, ephemeral=True)

        button.callback = callback
        return [discord.ui.ActionRow(button)]

    async def edit_join_role(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(role):
            if role is not None:
                if role.is_default() or role.managed:
                    return f"{role.mention} can't be given out"
                if not self.guild.me.guild_permissions.manage_roles:
                    return "I need **Manage Roles** to give a join role"
                if role >= self.guild.me.top_role:
                    return f"I can't give {role.mention}, it's above my highest role"
            await self.save(join_role_id=role.id if role else None)
            return None

        card = RoleCard(
            view,
            "Join role",
            "Members get this role while they're in a VoiceMaster channel. Clear it to give none",
            self.config.get("join_role_id"),
            apply,
        )
        await interaction.response.send_message(view=card, ephemeral=True)

    async def edit_lock_role(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(role):
            if role is not None and role.managed:
                return f"{role.mention} is managed by an integration, pick another role"
            await self.save(lock_role_id=role.id if role and not role.is_default() else None)
            return None

        card = RoleCard(
            view,
            "Lock role",
            "Locking or hiding a channel shuts this role out. Clear it to use @everyone",
            self.config.get("lock_role_id"),
            apply,
        )
        await interaction.response.send_message(view=card, ephemeral=True)

    async def edit_name(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(value: str):
            await self.save(default_name=value or None)
            return None

        box = discord.ui.TextInput(
            default=self.config.get("default_name") or None,
            placeholder=DEFAULT_NAME,
            required=False,
            max_length=100,
        )
        form = FieldForm(
            view,
            "Channel name",
            "Name",
            "New channels get this name. {user} and {user.name} work. Empty = default",
            box,
            apply,
        )
        await interaction.response.send_modal(form)

    async def edit_region(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(value: str):
            await self.save(default_region=None if value in ("", "auto") else value)
            return None

        menu = discord.ui.Select(options=region_options(self.config.get("default_region")))
        form = FieldForm(view, "Region", "Region", "Where new channels' voice is hosted", menu, apply)
        await interaction.response.send_modal(form)

    async def edit_bitrate(self, interaction: discord.Interaction, view: OverviewView) -> None:
        highest = int(self.guild.bitrate_limit // 1000)

        async def apply(value: str):
            if not value.isdigit() or not 8 <= int(value) <= highest:
                return f"**Bitrate** has to be a number from 8 to {highest}"
            await self.save(default_bitrate=int(value))
            return None

        box = discord.ui.TextInput(
            default=str(self.config.get("default_bitrate") or DEFAULT_BITRATE),
            max_length=3,
        )
        form = FieldForm(view, "Bitrate", "Bitrate", f"In kbps for new channels, from 8 to {highest}", box, apply)
        await interaction.response.send_modal(form)

    async def toggle_interface(self, interaction: discord.Interaction, view: OverviewView) -> None:
        await self.save(send_interface=self.config.get("send_interface") is False)
        await view.refresh(interaction)


class MusicPanel(Panel):
    key = "music"
    title = "Music"
    emoji = emote.music
    description = "DJ role, volume, autoplay and bitrate for the music player"

    config: dict = None

    @property
    def cog(self):
        return self.bot.get_cog("Music")

    async def load(self) -> None:
        config = self.config = dict(await self.cog.get_settings(self.guild.id))
        role_id = config.get("dj_role_id")
        self.groups = [
            [
                Setting("DJ Role", f"<@&{role_id}>" if role_id else "None", edit=self.edit_role),
                Setting("Volume", f"{config['volume']}%", edit=self.edit_volume),
            ],
            [
                Setting(
                    "Autoplay",
                    "",
                    edit=self.toggle_autoplay,
                    emoji=emote.toggle_on if config["autoplay"] else emote.toggle_off,
                ),
                Setting(
                    "Max Bitrate",
                    "",
                    note="Set the voice channel to the max bitrate",
                    edit=self.toggle_bitrate,
                    emoji=emote.toggle_on if config["max_bitrate"] else emote.toggle_off,
                ),
                Setting(
                    "Everyone Controls",
                    "",
                    edit=self.toggle_everyone,
                    emoji=emote.toggle_on if config["everyone_controls"] else emote.toggle_off,
                ),
            ],
        ]

    async def edit_role(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(role):
            await self.cog.update_settings(self.guild, dj_role_id=role.id if role and not role.is_default() else None)
            return None

        card = RoleCard(
            view,
            "DJ role",
            "Only members with this role can skip, change the volume or edit the queue. Clear it to let anyone",
            self.config.get("dj_role_id"),
            apply,
        )
        await interaction.response.send_message(view=card, ephemeral=True)

    async def edit_volume(self, interaction: discord.Interaction, view: OverviewView) -> None:
        from services.music_player import MAX_VOLUME

        async def apply(value: str):
            if not value.isdigit() or not 0 <= int(value) <= MAX_VOLUME:
                return f"**Volume** has to be a number from 0 to {MAX_VOLUME}"
            await self.cog.update_settings(self.guild, volume=int(value))
            return None

        box = discord.ui.TextInput(default=str(self.config["volume"]), max_length=3)
        form = FieldForm(view, "Volume", "Volume", f"In percent, from 0 to {MAX_VOLUME} (100 is normal)", box, apply)
        await interaction.response.send_modal(form)

    async def toggle_autoplay(self, interaction: discord.Interaction, view: OverviewView) -> None:
        await self.cog.update_settings(self.guild, autoplay=not self.config["autoplay"])
        await view.refresh(interaction)

    async def toggle_everyone(self, interaction: discord.Interaction, view: OverviewView) -> None:
        await self.cog.update_settings(self.guild, everyone_controls=not self.config["everyone_controls"])
        await view.refresh(interaction)

    async def toggle_bitrate(self, interaction: discord.Interaction, view: OverviewView) -> None:
        turning_on = not self.config["max_bitrate"]
        if turning_on and not self.guild.me.guild_permissions.manage_channels:
            await warn(interaction, "I need **Manage Channels** to change the voice channel's bitrate")
            return
        await self.cog.update_settings(self.guild, max_bitrate=turning_on)
        await view.refresh(interaction)


class BlockForm(discord.ui.Modal):
    """The caller ids you've blocked, one per line: delete a line to unblock, add one to block."""

    def __init__(self, panel_view: OverviewView, panel: CallSettings) -> None:
        super().__init__(title="Blocked callers", timeout=TIMEOUT)
        self.panel_view = panel_view
        self.panel = panel
        current = [str(r["phone_id"]) for r in panel.blocks if r.get("phone_id")]
        self.ids = discord.ui.TextInput(
            style=discord.TextStyle.paragraph,
            default="\n".join(current) or None,
            placeholder="12345\n67890",
            required=False,
            max_length=4000,
        )
        self.add_item(
            discord.ui.Label(
                text="Caller IDs",
                description="One per line. Remove an id to unblock it, add one to block it",
                component=self.ids,
            )
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        tokens = re.split(r"[\s,]+", (self.ids.value or "").replace("#", " ").strip())
        wanted, invalid = set(), []
        for token in filter(None, tokens):
            if token.isdigit() and 10000 <= int(token) <= 99999:
                wanted.add(int(token))
            else:
                invalid.append(token)
        if invalid:
            await warn(interaction, f"Caller ids are 5 digits: {', '.join(f'`{t}`' for t in invalid[:10])}")
            return

        _, _, unknown = await self.panel.bot.phonedb.set_blocks(self.panel.viewer.id, wanted)
        await interaction.response.defer()
        await self.panel_view.refresh()
        if unknown:
            await warn(interaction, f"No caller with id {', '.join(f'`{u}`' for u in unknown[:10])}, so not blocked")


class CallSettings(Panel):
    """Your phone settings (/call menu), plus the server's phone line for Manage Channels."""

    key = "call"
    title = "Calls"
    emoji = emote.overview
    description = "Your caller id, username, call settings and blocked callers"
    permission = "none"
    personal = True

    profile: dict = None
    blocks: list = None
    server: dict | None = None
    manages_server: bool = False

    @property
    def db(self):
        return self.bot.phonedb

    async def load(self) -> None:
        profile = self.profile = await self.db.ensure_user(self.viewer.id)
        self.blocks = await self.db.list_blocks(self.viewer.id)
        self.manages_server = False
        if self.guild is not None:
            allowed, _ = await self.bot.perms.resolve(self.guild, self.viewer, "manage_channels")
            self.manages_server = allowed
        self.server = await self.db.get_guild_phone(self.guild.id) if self.manages_server else None

        user_calls = self.db.is_receiving(profile)
        blocked = len([r for r in self.blocks if r.get("phone_id")])
        self.groups = [
            [
                Setting("Caller ID", f"`#{profile['phone_id']}`"),
                Setting("Username", profile.get("username") or "Not set", edit=self.edit_username),
            ],
            [
                Setting(
                    "User Calls",
                    "",
                    edit=self.toggle_user_calls,
                    emoji=emote.toggle_on if user_calls else emote.toggle_off,
                ),
            ],
        ]
        if self.manages_server:
            server = self.server or {}
            server_on = bool(server.get("enabled") and server.get("channel_id"))
            self.groups.append(
                [
                    Setting(
                        "Server Calls",
                        "",
                        edit=self.toggle_server_calls,
                        emoji=emote.toggle_on if server_on else emote.toggle_off,
                    ),
                    Setting("Phone Channel", _mention(server.get("channel_id")), edit=self.edit_channel),
                ]
            )
        self.groups.append(
            [
                Setting(
                    "Blocked",
                    f"{blocked} caller{'s' if blocked != 1 else ''}" if blocked else "Not set",
                    edit=self.edit_blocks,
                ),
            ]
        )

    async def _banned(self, interaction: discord.Interaction) -> bool:
        if await self.db.is_banned(self.viewer.id):
            await warn(interaction, "You are **phone banned** and can't change call settings")
            return True
        return False

    async def edit_username(self, interaction: discord.Interaction, view: OverviewView) -> None:
        if await self._banned(interaction):
            return

        async def apply(value: str):
            try:
                await self.db.set_username(self.viewer.id, value)
            except ValueError as exc:
                return str(exc)
            return None

        box = discord.ui.TextInput(
            default=self.profile.get("username") or None,
            placeholder="adore92",
            min_length=4,
            max_length=12,
        )
        form = FieldForm(
            view,
            "Username",
            "Username",
            "What people see on calls, 4-12 letters or numbers",
            box,
            apply,
        )
        await interaction.response.send_modal(form)

    async def toggle_user_calls(self, interaction: discord.Interaction, view: OverviewView) -> None:
        if await self._banned(interaction):
            return
        await self.db.set_enabled(self.viewer.id, not self.db.is_receiving(self.profile))
        await view.refresh(interaction)

    async def toggle_server_calls(self, interaction: discord.Interaction, view: OverviewView) -> None:
        server = self.server or {}
        turning_on = not (server.get("enabled") and server.get("channel_id"))
        if turning_on and not server.get("channel_id"):
            await warn(interaction, "Pick a **phone channel** first")
            return
        await self.db.set_guild_phone(self.guild.id, enabled=turning_on)
        if not turning_on and (call := self.bot.phone.get_call_for_guild(self.guild.id)):
            await self.bot.phone.end_call(call, "hangup")
        await view.refresh(interaction)

    async def edit_channel(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(channel):
            if channel is None:
                await self.db.set_guild_phone(self.guild.id, clear_channel=True, enabled=False)
                if call := self.bot.phone.get_call_for_guild(self.guild.id):
                    await self.bot.phone.end_call(call, "hangup")
                return None
            perms = channel.permissions_for(self.guild.me)
            if not (perms.view_channel and perms.send_messages):
                return f"I need **Send Messages** in {channel.mention}"
            await self.db.set_guild_phone(self.guild.id, channel_id=channel.id)
            return None

        card = ChannelCard(
            view,
            "Phone channel",
            "Server calls ring and talk in this channel. Clear it to turn server calls off",
            (self.server or {}).get("channel_id"),
            apply,
            channel_types=(discord.ChannelType.text,),
        )
        await interaction.response.send_message(view=card, ephemeral=True)

    async def edit_blocks(self, interaction: discord.Interaction, view: OverviewView) -> None:
        await interaction.response.send_modal(BlockForm(view, self))


# ----------------------------------------------------------------------
# Server logs (bleed's /logs menu): the group list, one group's setup and the ignore settings
# ----------------------------------------------------------------------

LOG_PAGE_SIZE = 7
LOG_CHANNEL_TYPES = (discord.ChannelType.text, discord.ChannelType.news)
LOG_THREAD_TYPES = (
    discord.ChannelType.public_thread,
    discord.ChannelType.private_thread,
    discord.ChannelType.news_thread,
)


def log_channel_problem(guild: discord.Guild, channel) -> str | None:
    """Why logs can't be posted in ``channel`` (they go through a webhook on it, or on a thread's parent)."""
    parent = channel.parent if isinstance(channel, discord.Thread) else channel
    if parent is None or not hasattr(parent, "permissions_for"):
        return "That channel is unavailable"
    if not parent.permissions_for(guild.me).manage_webhooks:
        return f"I need **Manage Webhooks** in {parent.mention} to log there"
    return None


async def create_log_group(bot, guild: discord.Guild, channel, *, name: str | None = None, events=()):
    """Add a log group for ``channel``. Returns ``(group, None)`` or ``(None, reason)``."""
    config = await logs.get(bot, guild.id)
    problem = log_channel_problem(guild, channel)
    if problem:
        return None, problem
    group = logs.new_group(channel.id, name or logs.group_name(channel), list(events))
    config["groups"].append(group)
    await logs.save(bot, guild.id, config)
    return group, None


def _done(text: str) -> discord.ui.LayoutView:
    return discord.ui.LayoutView().add_item(discord.ui.Container(discord.ui.TextDisplay(text)))


class NewLogGroupCard(discord.ui.LayoutView):
    """Private "New Log Group" card: pick a channel or a thread and the group is made."""

    def __init__(self, bot, guild: discord.Guild, panel_view: OverviewView | None = None) -> None:
        super().__init__(timeout=TIMEOUT)
        self.bot = bot
        self.guild = guild
        self.panel_view = panel_view
        self.choice = "none"

        self.channel = discord.ui.ChannelSelect(
            placeholder="Select a Log Channel...", channel_types=list(LOG_CHANNEL_TYPES), min_values=1, max_values=1
        )
        self.channel.callback = self._channel_picked
        self.events = discord.ui.Select(options=self._event_options())
        self.events.callback = self._events_picked
        children = [
            discord.ui.TextDisplay("**New Log Group**\n-# Provide the events and the channel to log to"),
            discord.ui.ActionRow(self.events),
            discord.ui.ActionRow(self.channel),
        ]
        threads = sorted((t for t in guild.threads if not t.archived), key=lambda t: t.id, reverse=True)[:25]
        if threads:
            self.thread = discord.ui.Select(
                placeholder="Select a Thread...",
                options=[
                    discord.SelectOption(
                        label=thread.name[:100],
                        value=str(thread.id),
                        description=f"#{thread.parent.name}"[:100] if thread.parent else None,
                    )
                    for thread in threads
                ],
            )
            self.thread.callback = self._thread_picked
            children.append(discord.ui.ActionRow(self.thread))
        self.add_item(discord.ui.Container(*children))

    def _event_options(self) -> list[discord.SelectOption]:
        choices = [("none", "No Events"), ("all", "All Events")]
        choices += [(cat.key, cat.title) for cat in logs.CATEGORIES]
        return [discord.SelectOption(label=label, value=key, default=key == self.choice) for key, label in choices]

    def _chosen_events(self) -> list[str]:
        if self.choice == "none":
            return []
        if self.choice == "all":
            return list(logs.EVENT_LABELS)
        return [event for event, _ in logs.CATEGORY_BY_KEY[self.choice].events]

    async def _events_picked(self, interaction: discord.Interaction) -> None:
        self.choice = self.events.values[0]
        self.events.options = self._event_options()
        await interaction.response.edit_message(view=self)

    async def _channel_picked(self, interaction: discord.Interaction) -> None:
        await self._create(interaction, self.guild.get_channel(self.channel.values[0].id))

    async def _thread_picked(self, interaction: discord.Interaction) -> None:
        await self._create(interaction, self.guild.get_thread(int(self.thread.values[0])))

    async def _create(self, interaction: discord.Interaction, channel) -> None:
        if channel is None:
            await warn(interaction, "That channel is unavailable")
            return
        _, error = await create_log_group(self.bot, self.guild, channel, events=self._chosen_events())
        if error:
            await warn(interaction, error)
            return
        await interaction.response.edit_message(view=_done(f"Created a **log group** for {channel.mention}"))
        self.stop()
        if self.panel_view is not None:
            await self.panel_view.refresh()


class RemoveLogGroupCard(discord.ui.LayoutView):
    """Private card with a menu of the log groups on the panel's page; picking one removes it."""

    def __init__(self, panel: LogsPanel, panel_view: OverviewView) -> None:
        super().__init__(timeout=TIMEOUT)
        self.panel = panel
        self.panel_view = panel_view
        guild = panel.guild
        options = []
        start = panel.page * LOG_PAGE_SIZE
        for group in panel.config["groups"][start : start + LOG_PAGE_SIZE]:
            channel = guild.get_channel_or_thread(group["channel_id"])
            options.append(
                discord.SelectOption(
                    label=group["name"],
                    value=group["id"],
                    description=f"#{channel.name}"[:100] if channel else "Deleted channel",
                )
            )
        self.menu = discord.ui.Select(placeholder="Select a Log Group...", options=options)
        self.menu.callback = self._picked
        self.add_item(discord.ui.Container(discord.ui.ActionRow(self.menu)))

    async def _picked(self, interaction: discord.Interaction) -> None:
        bot, guild = self.panel.bot, self.panel.guild
        config = await logs.get(bot, guild.id)
        group = next((g for g in config["groups"] if g["id"] == self.menu.values[0]), None)
        if group is None:
            await warn(interaction, "That log group is already gone")
            return
        config["groups"].remove(group)
        await logs.save(bot, guild.id, config)
        await interaction.response.edit_message(view=_done(f"Removed the **{group['name']}** log group"))
        self.stop()
        await self.panel_view.refresh()


class LogsPanel(Panel):
    key = "logs"
    title = "Server Logs"
    emoji = emote.overview
    description = "Log groups, the events each one logs and where"
    accent = False

    config: dict = None
    page: int = 0

    async def load(self) -> None:
        self.config = await logs.get(self.bot, self.guild.id)
        # Drop groups whose channel or thread was deleted (archived threads aren't cached, so ask Discord).
        kept = []
        for group in self.config["groups"]:
            if self.guild.get_channel_or_thread(group["channel_id"]) is None:
                try:
                    await self.bot.fetch_channel(group["channel_id"])
                except discord.NotFound:
                    continue
                except discord.HTTPException:
                    pass
            kept.append(group)
        if len(kept) < len(self.config["groups"]):
            self.config["groups"] = kept
            await logs.save(self.bot, self.guild.id, self.config)
        pages = max(1, math.ceil(len(kept) / LOG_PAGE_SIZE))
        self.page = min(self.page, pages - 1)
        start = self.page * LOG_PAGE_SIZE
        rows = [
            Setting(
                group["name"],
                "",
                note=f"{_plural(len(group['events']), 'event')}\n-# Logging to <#{group['channel_id']}>",
                edit=self._open(group["id"]),
                icon=emote.enabled if group["enabled"] else emote.disabled,
            )
            for group in kept[start : start + LOG_PAGE_SIZE]
        ]
        self.groups = [rows] if rows else []

    def snapshot(self) -> dict:
        return {
            group["name"]: f"{'On' if group['enabled'] else 'Off'} · "
            f"{_plural(len(group['events']), 'event')} · <#{group['channel_id']}>"
            for group in self.config["groups"]
        }

    def subheading(self) -> str | None:
        # In the heading's own text block: 10 groups a page fills Discord's 40 components exactly
        groups = self.config["groups"]
        if not groups:
            return None
        total = sum(len(group["events"]) for group in groups)
        events = "event" if total == 1 else "events"
        word = "group" if len(groups) == 1 else "groups"
        pages = math.ceil(len(groups) / LOG_PAGE_SIZE)
        page = f" • Page {self.page + 1}/{pages}" if pages > 1 else ""
        return f"Logging **{total}** {events} across **{len(groups)}** {word}{page}"

    def _open(self, group_id: str) -> Editor:
        async def editor(interaction: discord.Interaction, view: OverviewView) -> None:
            panel = LogGroupPanel(bot=self.bot, guild=self.guild, viewer=self.viewer)
            panel.group_id = group_id
            view.panel = panel
            await view.refresh(interaction)

        return editor

    def bottom_items(self, view: OverviewView) -> list[discord.ui.Item]:
        groups = self.config["groups"]
        single = len(groups) <= LOG_PAGE_SIZE
        prev = discord.ui.Button(emoji=emote.nav_left, style=discord.ButtonStyle.secondary)
        next_ = discord.ui.Button(emoji=emote.nav_right, style=discord.ButtonStyle.secondary)
        add = discord.ui.Button(label="Add", style=discord.ButtonStyle.secondary)
        remove = discord.ui.Button(label="Remove", style=discord.ButtonStyle.secondary, disabled=not groups)
        settings = discord.ui.Button(label="Settings", style=discord.ButtonStyle.secondary)

        async def add_clicked(interaction: discord.Interaction) -> None:
            await interaction.response.send_message(view=NewLogGroupCard(self.bot, self.guild, view), ephemeral=True)

        async def remove_clicked(interaction: discord.Interaction) -> None:
            await interaction.response.send_message(view=RemoveLogGroupCard(self, view), ephemeral=True)

        async def settings_clicked(interaction: discord.Interaction) -> None:
            view.panel = LogSettingsPanel(bot=self.bot, guild=self.guild, viewer=self.viewer)
            await view.refresh(interaction)

        async def turn(interaction: discord.Interaction, step: int) -> None:
            self.page = (self.page + step) % math.ceil(len(groups) / LOG_PAGE_SIZE)
            await view.refresh(interaction)

        async def prev_clicked(interaction: discord.Interaction) -> None:
            await turn(interaction, -1)

        async def next_clicked(interaction: discord.Interaction) -> None:
            await turn(interaction, 1)

        add.callback, remove.callback, settings.callback = add_clicked, remove_clicked, settings_clicked
        prev.callback, next_.callback = prev_clicked, next_clicked
        # bleed shows the page arrows only when there's more than one page
        buttons = (add, remove, settings) if single else (prev, add, remove, settings, next_)
        return [discord.ui.ActionRow(*buttons)]


def _logs_back(panel: Panel, view: OverviewView) -> discord.ui.ActionRow:
    back = discord.ui.Button(label="Back", style=discord.ButtonStyle.danger)

    async def clicked(interaction: discord.Interaction) -> None:
        view.panel = LogsPanel(bot=panel.bot, guild=panel.guild, viewer=panel.viewer)
        await view.refresh(interaction)

    back.callback = clicked
    return discord.ui.ActionRow(back)


class LogGroupPanel(Panel):
    """One log group: on/off, channel, name, and its events picked one category at a time."""

    key = "logs_group"
    log_key = "logs"
    title = "Log Group"
    emoji = ""

    group_id: str = None
    category: str = logs.CATEGORIES[0].key
    config: dict = None
    group: dict = None

    async def load(self) -> None:
        self.config = await logs.get(self.bot, self.guild.id)
        self.group = next((g for g in self.config["groups"] if g["id"] == self.group_id), None)
        if self.group is None:
            self.title, self.groups = "Log group removed", []
            return
        group = self.group
        self.title = group["name"]
        self.groups = [
            [
                Setting(
                    "Status",
                    "",
                    edit=self.toggle,
                    emoji=emote.toggle_on if group["enabled"] else emote.toggle_off,
                ),
                Setting("Channel", f"<#{group['channel_id']}>", edit=self.edit_channel),
                Setting("Name", group["name"], edit=self.edit_name),
            ]
        ]

    def snapshot(self) -> dict:
        shown = super().snapshot()
        if self.group is not None:
            shown["Events"] = frozenset(logs.EVENT_LABELS[event] for event in self.group["events"])
        return shown

    async def _save(self, **changes) -> None:
        config = await logs.get(self.bot, self.guild.id)
        for group in config["groups"]:
            if group["id"] == self.group_id:
                group.update(changes)
        await logs.save(self.bot, self.guild.id, config)

    def top_items(self, view: OverviewView) -> list[discord.ui.Item]:
        if self.group is None:
            return []
        return [discord.ui.TextDisplay(f"-# **{len(self.group['events'])}** of {logs.TOTAL_EVENTS} events on")]

    def _also_in(self, event: str) -> str | None:
        names = []
        for group in self.config["groups"]:
            if group["id"] != self.group_id and event in group["events"]:
                channel = self.guild.get_channel_or_thread(group["channel_id"])
                if channel is not None:
                    names.append(f"#{channel.name}")
        return f"Also in {', '.join(names)}"[:100] if names else None

    def bottom_items(self, view: OverviewView) -> list[discord.ui.Item]:
        if self.group is None:
            return [_logs_back(self, view)]
        on = set(self.group["events"])
        category = logs.CATEGORY_BY_KEY[self.category]
        count = sum(event in on for event, _ in category.events)

        categories = discord.ui.Select(
            options=[
                discord.SelectOption(
                    label=cat.title,
                    value=cat.key,
                    description=f"{sum(e in on for e, _ in cat.events)} of {len(cat.events)} on",
                    default=cat.key == self.category,
                )
                for cat in logs.CATEGORIES
            ],
        )
        events = discord.ui.Select(
            placeholder="Select Events...",
            min_values=0,
            max_values=len(category.events),
            options=[
                discord.SelectOption(label=label, value=event, description=self._also_in(event), default=event in on)
                for event, label in category.events
            ],
        )

        async def category_picked(interaction: discord.Interaction) -> None:
            self.category = categories.values[0]
            await view.refresh(interaction)

        async def events_picked(interaction: discord.Interaction) -> None:
            keys = {event for event, _ in category.events}
            kept = [event for event in self.group["events"] if event not in keys]
            await self._save(events=kept + [event for event, _ in category.events if event in events.values])
            await view.refresh(interaction)

        categories.callback, events.callback = category_picked, events_picked
        return [
            discord.ui.TextDisplay(f"**{category.title}**\n-# {count} of {len(category.events)} on"),
            discord.ui.ActionRow(categories),
            discord.ui.ActionRow(events),
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            _logs_back(self, view),
        ]

    async def toggle(self, interaction: discord.Interaction, view: OverviewView) -> None:
        await self._save(enabled=not self.group["enabled"])
        await view.refresh(interaction)

    async def edit_channel(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(channel):
            if channel is None:
                return "A log group needs a channel"
            if channel.id == self.group["channel_id"]:
                return None
            problem = log_channel_problem(self.guild, channel)
            if problem:
                return problem
            await self._save(channel_id=channel.id)
            return None

        card = ChannelCard(
            view,
            "Channel",
            "Where this group's logs are posted",
            self.group["channel_id"],
            apply,
            channel_types=LOG_CHANNEL_TYPES + LOG_THREAD_TYPES,
        )
        await interaction.response.send_message(view=card, ephemeral=True)

    async def edit_name(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(value: str):
            value = value.strip()
            if not value:
                return "The name can't be empty"
            await self._save(name=value[:32])
            return None

        await interaction.response.send_modal(
            TextForm(view, "Name", "Name", apply, default=self.group["name"], required=True, max_length=32)
        )


class LogSettingsPanel(Panel):
    """What every log group skips: bots, members with some roles, chosen members and channels."""

    key = "logs_settings"
    log_key = "logs"
    title = "Logging Settings"
    emoji = ""

    config: dict = None

    async def load(self) -> None:
        config = self.config = await logs.get(self.bot, self.guild.id)
        roles = [f"<@&{role_id}>" for role_id in config["ignored_roles"]]
        count = len(config["ignored_members"]) + len(config["ignored_channels"])
        self.groups = [
            [
                Setting(
                    "Ignore Bots",
                    "",
                    edit=self.toggle_bots,
                    emoji=emote.toggle_on if config["ignore_bots"] else emote.toggle_off,
                ),
                Setting("Ignored Roles", _preview(roles) if roles else "None", edit=self.edit_roles),
                Setting("Ignored Members and Channels", str(count), edit=self.edit_ignored),
            ]
        ]

    async def _save(self, **changes) -> None:
        config = await logs.get(self.bot, self.guild.id)
        config.update(changes)
        await logs.save(self.bot, self.guild.id, config)

    def bottom_items(self, view: OverviewView) -> list[discord.ui.Item]:
        return [_logs_back(self, view)]

    async def toggle_bots(self, interaction: discord.Interaction, view: OverviewView) -> None:
        await self._save(ignore_bots=not self.config["ignore_bots"])
        await view.refresh(interaction)

    async def edit_roles(self, interaction: discord.Interaction, view: OverviewView) -> None:
        picker = discord.ui.RoleSelect(
            min_values=0,
            max_values=25,
            required=False,
            default_values=[
                discord.SelectDefaultValue(id=role_id, type=discord.SelectDefaultValueType.role)
                for role_id in self.config["ignored_roles"][:25]
            ],
        )

        async def apply():
            await self._save(ignored_roles=[role.id for role in picker.values])
            return None

        label = discord.ui.Label(text="Roles", description="Members with these roles aren't logged", component=picker)
        await interaction.response.send_modal(Form(view, "Ignored Roles", [label], apply))

    async def edit_ignored(self, interaction: discord.Interaction, view: OverviewView) -> None:
        members = discord.ui.UserSelect(
            min_values=0,
            max_values=25,
            required=False,
            default_values=[
                discord.SelectDefaultValue(id=user_id, type=discord.SelectDefaultValueType.user)
                for user_id in self.config["ignored_members"][:25]
            ],
        )
        channels = discord.ui.ChannelSelect(
            min_values=0,
            max_values=25,
            required=False,
            default_values=[
                discord.SelectDefaultValue(id=channel_id, type=discord.SelectDefaultValueType.channel)
                for channel_id in self.config["ignored_channels"][:25]
            ],
        )

        async def apply():
            await self._save(
                ignored_members=[user.id for user in members.values],
                ignored_channels=[channel.id for channel in channels.values],
            )
            return None

        items = [
            discord.ui.Label(text="Members", description="What these members do isn't logged", component=members),
            discord.ui.Label(text="Channels", description="Nothing in these channels is logged", component=channels),
        ]
        await interaction.response.send_modal(Form(view, "Ignored Members and Channels", items, apply))


async def _filter_rules(guild: discord.Guild) -> dict | None:
    """bloob's AutoMod filter rules, or None when bloob can't read AutoMod (no Manage Server)."""
    try:
        return await filters.bloob_rules(guild)
    except discord.Forbidden:
        return None


def _filter_back(panel: Panel, view: OverviewView) -> discord.ui.ActionRow:
    back = discord.ui.Button(label="Back", style=discord.ButtonStyle.danger)

    async def clicked(interaction: discord.Interaction) -> None:
        view.panel = FilterPanel(bot=panel.bot, guild=panel.guild, viewer=panel.viewer)
        await view.refresh(interaction)

    back.callback = clicked
    return discord.ui.ActionRow(back)


class FilterPanel(Panel):
    key = "filter"
    title = "Filter"
    emoji = emote.overview
    description = "Block words, invites, links, spam and more with Discord AutoMod"

    rules: dict = None
    configs: dict = None

    async def load(self) -> None:
        data = await self.bot.guildsdb.get(str(self.guild.id)) or {}
        rules = await _filter_rules(self.guild)
        self.footer = None if rules is not None else "I need **Manage Server** to read AutoMod"
        self.rules = rules or {}
        self.configs = {key: filters.type_config(data, key) for key in filters.TYPES}
        self.enabled = None

        words = self.rules.get("words")
        rows = [
            Setting(
                "Filtered Words",
                _plural(len(words.trigger.keyword_filter) if words else 0, "word"),
                edit=self.view_words,
                button="View",
            )
        ]
        exempt = sorted({role_id for rule in self.rules.values() for role_id in rule.exempt_role_ids})
        if exempt:
            rows.append(Setting("Exempt", _preview([f"<@&{role_id}>" for role_id in exempt])))
        names = filters.name_config(data)
        self.groups = [rows, [Setting("Name Filter", "On" if names["enabled"] else "Off", edit=self.open_names)]]

    def top_items(self, view: OverviewView) -> list[discord.ui.Item]:
        icons = []
        options = []
        for key, ftype in filters.TYPES.items():
            rule = self.rules.get(key)
            icons.append(f"{emote.enabled if rule and rule.enabled else emote.disabled} {ftype.name}")
            options.append(
                discord.SelectOption(
                    label=ftype.name, value=key, description=filters.describe_type(key, rule, self.configs[key])
                )
            )
        menu = discord.ui.Select(placeholder="Edit a filter", options=options)

        async def picked(interaction: discord.Interaction) -> None:
            panel = FilterTypePanel(bot=self.bot, guild=self.guild, viewer=self.viewer)
            panel.ftype, panel.back = menu.values[0], True
            view.panel = panel
            await view.refresh(interaction)

        menu.callback = picked
        return [discord.ui.TextDisplay("**Filters**\n" + "  ".join(icons)), discord.ui.ActionRow(menu)]

    async def view_words(self, interaction: discord.Interaction, view: OverviewView) -> None:
        from commands.server.filter import FilterWordMenu

        cog = self.bot.get_cog("Filter")
        menu = FilterWordMenu(cog, self.guild, interaction.user.id)
        menu.on_change = view.refresh
        await interaction.response.send_message(view=await menu.load(), ephemeral=True)

    async def open_names(self, interaction: discord.Interaction, view: OverviewView) -> None:
        panel = NameFilterPanel(bot=self.bot, guild=self.guild, viewer=self.viewer)
        panel.back = True
        view.panel = panel
        await view.refresh(interaction)


class FilterChannelsCard(discord.ui.LayoutView):
    """Private card picking the channels a filter is off in; the picker starts filled, so the selection is the edit."""

    def __init__(self, panel_view: OverviewView, panel: FilterTypePanel) -> None:
        super().__init__(timeout=TIMEOUT)
        self.panel_view = panel_view
        self.panel = panel
        current = sorted(panel.rule.exempt_channel_ids)
        self.current = set(current)
        # A picker holds 25; channels past that aren't shown and mustn't count as removed.
        self.shown = set(current[:25])
        self.picker = discord.ui.ChannelSelect(
            placeholder="Pick channels",
            min_values=0,
            max_values=25,
            default_values=[
                discord.SelectDefaultValue(id=channel_id, type=discord.SelectDefaultValueType.channel)
                for channel_id in current[:25]
            ],
        )
        self.picker.callback = self._picked
        name = filters.TYPES[panel.ftype].name
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {emote.bloob} Off In\n-# Channels the {name} filter doesn't run in"),
                discord.ui.ActionRow(self.picker),
            )
        )

    async def _picked(self, interaction: discord.Interaction) -> None:
        picked = {channel.id for channel in self.picker.values}
        wanted = (self.current - (self.shown - picked)) | picked
        if len(wanted) > filters.MAX_OFF_CHANNELS:
            await warn(interaction, f"A filter can be off in up to **{filters.MAX_OFF_CHANNELS}** channels")
            return
        try:
            await self.panel.rule.edit(
                exempt_channels=[discord.Object(c) for c in wanted], reason="bloob filter channel setting"
            )
        except discord.HTTPException as error:
            await warn(interaction, filters.refused(error))
            return
        await interaction.response.edit_message(
            view=discord.ui.LayoutView().add_item(
                discord.ui.Container(discord.ui.TextDisplay(f"{emote.approve} Saved, off in {len(wanted)}"))
            )
        )
        self.stop()
        await self.panel_view.refresh()


class FilterTypePanel(Panel):
    """One filter: on/off, threshold, punishment and the channels it's off in."""

    key = "filter_type"
    title = "Filter"
    emoji = emote.overview

    ftype: str = "words"
    back: bool = False
    rule: discord.AutoModRule | None = None
    config: dict = None

    async def load(self) -> None:
        ftype = filters.TYPES[self.ftype]
        self.title = f"{ftype.name} Filter"
        data = await self.bot.guildsdb.get(str(self.guild.id)) or {}
        rules = await _filter_rules(self.guild)
        self.footer = None if rules is not None else "I need **Manage Server** to read AutoMod"
        self.rule = (rules or {}).get(self.ftype)
        self.config = filters.type_config(data, self.ftype)
        self.enabled = bool(self.rule and self.rule.enabled)

        rows = []
        if ftype.limit:
            rows.append(Setting("Threshold", str(self.config["limit"]), edit=self.edit_threshold))
        rows.append(Setting("Punishment", filters.punishment_text(self.config), edit=self.edit_punishment))
        off = [f"<#{channel_id}>" for channel_id in sorted(self.rule.exempt_channel_ids)] if self.rule else []
        rows.append(Setting("Off In", _preview(off) if off else "None", edit=self.edit_channels))
        self.groups = [rows]

    def bottom_items(self, view: OverviewView) -> list[discord.ui.Item]:
        return [_filter_back(self, view)] if self.back else []

    async def set_enabled(self, value: bool) -> str | None:
        rules = await _filter_rules(self.guild)
        if rules is None:
            return "I need **Manage Server** to change AutoMod"
        if value:
            return await filters.turn_on(self.guild, self.ftype, self.config.get("limit"), rules)
        rule = rules.get(self.ftype)
        if rule is not None:
            try:
                await rule.edit(enabled=False, reason="bloob filter turned off")
            except discord.HTTPException as error:
                return filters.refused(error)
        return None

    async def edit_threshold(self, interaction: discord.Interaction, view: OverviewView) -> None:
        ftype = filters.TYPES[self.ftype]
        low, high, _ = ftype.limit

        async def apply(value: str) -> str | None:
            value = value.strip()
            if not value.isdigit() or not low <= int(value) <= high:
                return f"**Threshold** has to be a number from {low} to {high}"
            error = await filters.set_limit(self.rule if self.enabled else None, self.ftype, int(value))
            if error:
                return error
            await filters.save_config(self.bot, self.guild.id, self.ftype, limit=int(value))
            return None

        await interaction.response.send_modal(
            TextForm(
                view,
                f"{ftype.name} Filter",
                "Threshold",
                apply,
                default=str(self.config["limit"]),
                placeholder=f"{ftype.limit_hint}, from {low} to {high}",
                required=True,
                max_length=len(str(high)),
            )
        )

    async def edit_punishment(self, interaction: discord.Interaction, view: OverviewView) -> None:
        current = self.config["punishment"]
        menu = discord.ui.Select(
            options=[
                discord.SelectOption(label=name, value=key, default=key == current)
                for key, name in filters.PUNISHMENTS.items()
            ]
        )
        seconds = int(self.config.get("duration") or filters.DEFAULT_TIMEOUT)
        box = discord.ui.TextInput(default=format_duration(timedelta(seconds=seconds)), max_length=10, required=False)

        async def apply() -> str | None:
            punishment = menu.values[0] if menu.values else current
            perm = filters.PUNISHMENT_PERMS.get(punishment)
            if perm and not getattr(self.guild.me.guild_permissions, perm):
                return f"I need the **{perm.replace('_', ' ').title()}** permission for that"
            changes = {"punishment": punishment}
            if punishment == "timeout":
                delta = parse_duration(box.value or "")
                if delta is None or delta.total_seconds() > filters.MAX_TIMEOUT:
                    return "**Timeout** has to be like `10m`, `1h` or `7d`, up to 28 days"
                changes["duration"] = int(delta.total_seconds())
            await filters.save_config(self.bot, self.guild.id, self.ftype, **changes)
            return None

        items = [
            discord.ui.Label(text="Punishment", description="What happens after a message is blocked", component=menu),
            discord.ui.Label(text="Timeout", description="How long a timeout lasts, like 10m or 1h", component=box),
        ]
        await interaction.response.send_modal(Form(view, f"{filters.TYPES[self.ftype].name} Filter", items, apply))

    async def edit_channels(self, interaction: discord.Interaction, view: OverviewView) -> None:
        if not self.enabled:
            await warn(interaction, f"Turn the **{filters.TYPES[self.ftype].name}** filter on first")
            return
        await interaction.response.send_message(view=FilterChannelsCard(view, self), ephemeral=True)


class NameFilterPanel(Panel):
    """Renames members whose name has a filtered word or starts with a hoisting character."""

    key = "filter_names"
    title = "Name Filter"
    emoji = emote.overview
    permission = "manage_nicknames"

    back: bool = False
    config: dict = None

    async def load(self) -> None:
        data = await self.bot.guildsdb.get(str(self.guild.id)) or {}
        self.config = filters.name_config(data)
        self.enabled = self.config["enabled"]
        self.footer = None if self.guild.me.guild_permissions.manage_nicknames else "I need **Manage Nicknames**"

        def toggle(on: bool) -> str:
            return emote.toggle_on if on else emote.toggle_off

        self.groups = [
            [
                Setting("Filtered Words", "", edit=self.toggler("words"), emoji=toggle(self.config["words"])),
                Setting("Dehoist", "", edit=self.toggler("dehoist"), emoji=toggle(self.config["dehoist"])),
                Setting("Replacement Name", self.config["name"], edit=self.edit_name),
            ]
        ]

    def bottom_items(self, view: OverviewView) -> list[discord.ui.Item]:
        return [_filter_back(self, view)] if self.back else []

    async def set_enabled(self, value: bool) -> str | None:
        await filters.save_config(self.bot, self.guild.id, "names", enabled=value)
        return None

    def toggler(self, name: str) -> Editor:
        async def toggle(interaction: discord.Interaction, view: OverviewView) -> None:
            await filters.save_config(self.bot, self.guild.id, "names", **{name: not self.config[name]})
            await view.refresh(interaction)

        return toggle

    async def edit_name(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(value: str) -> str | None:
            value = value.strip()
            if not value:
                return "Give a **replacement name**"
            await filters.save_config(self.bot, self.guild.id, "names", name=value)
            return None

        await interaction.response.send_modal(
            TextForm(
                view,
                "Name Filter",
                "Replacement Name",
                apply,
                default=self.config["name"],
                placeholder="Given to members whose name has a filtered word",
                required=True,
                max_length=32,
            )
        )


LEVEL_MESSAGE_MODES = {"context": "Same Channel", "channel": "Channel", "pm": "By DM", "none": "Off"}


class LevelsPanel(Panel):
    key = "levels"
    title = "Levels"
    emoji = emote.overview
    description = "Level up messages, XP rate and level roles"
    permission = "administrator"

    config: dict = None

    async def load(self) -> None:
        from commands.server.levels import DEFAULT_MESSAGE

        config = self.config = await self.bot.guildsdb.get_leveling(str(self.guild.id)) or {}
        rewards = await self.bot.guildsdb.get_level_rewards(str(self.guild.id))
        mode = config.get("message_mode", "context")
        message = config.get("level_up_message") or DEFAULT_MESSAGE
        note = "Default message" if message == DEFAULT_MESSAGE else "Custom message"

        self.enabled = bool(config.get("enabled"))
        self.groups = [
            [
                Setting(
                    "Level Up Messages",
                    _mention(config.get("channel_id")) if mode == "channel" else LEVEL_MESSAGE_MODES[mode],
                    note=None if mode == "none" else note,
                    edit=self.edit_messages,
                ),
                Setting("XP Rate", f"{config.get('multiplier', 1)}x", edit=self.edit_rate),
            ],
            [
                Setting("Level Roles", str(len(rewards)), edit=self.view_roles, button="View"),
                Setting(
                    "Stack Roles",
                    "",
                    edit=self.toggle_stack,
                    emoji=emote.toggle_on if config.get("stack_roles", True) else emote.toggle_off,
                ),
                Setting("Leaderboard Name", config.get("leaderboard_title") or "Default", edit=self.edit_title),
            ],
        ]

    async def set_enabled(self, value: bool) -> str | None:
        await self.bot.guildsdb.set_leveling(str(self.guild.id), enabled=value)
        return None

    async def edit_messages(self, interaction: discord.Interaction, view: OverviewView) -> None:
        from commands.server.levels import DEFAULT_MESSAGE

        mode = self.config.get("message_mode", "context")
        where = discord.ui.Select(
            options=[
                discord.SelectOption(label=label, value=key, default=key == mode)
                for key, label in LEVEL_MESSAGE_MODES.items()
            ]
        )
        picker = _channel_picker(
            self.config.get("channel_id"),
            (discord.ChannelType.text, discord.ChannelType.news, discord.ChannelType.public_thread),
        )
        message = self.config.get("level_up_message") or DEFAULT_MESSAGE
        box = discord.ui.TextInput(
            style=discord.TextStyle.paragraph,
            default=None if message == DEFAULT_MESSAGE else message,
            placeholder=DEFAULT_MESSAGE,
            required=False,
            max_length=2000,
        )

        async def apply():
            mode = where.values[0]
            channel = self.guild.get_channel_or_thread(picker.values[0].id) if picker.values else None
            if mode == "channel":
                if channel is None:
                    return "Pick a **Channel** for level up messages"
                if not channel.permissions_for(self.guild.me).send_messages:
                    return f"I need **Send Messages** in {channel.mention}"
            await self.bot.guildsdb.set_leveling(
                str(self.guild.id),
                message_mode=mode,
                channel_id=str(channel.id) if channel else None,
                level_up_message=(box.value or "").strip() or DEFAULT_MESSAGE,
            )
            return None

        items = [
            discord.ui.Label(
                text="Send To", description="Where the message goes when someone levels up", component=where
            ),
            discord.ui.Label(text="Channel", description="Used when Send To is Channel", component=picker),
            discord.ui.Label(
                text="Message",
                description="Leave empty for the default. Embed code and {level}, {xp}, {level.new_rank} work",
                component=box,
            ),
        ]
        await interaction.response.send_modal(Form(view, "Level Up Messages", items, apply))

    async def edit_rate(self, interaction: discord.Interaction, view: OverviewView) -> None:
        current = self.config.get("multiplier", 1)
        menu = discord.ui.Select(
            options=[discord.SelectOption(label=f"{n}x", value=str(n), default=n == current) for n in range(1, 11)]
        )

        async def apply(value: str):
            await self.bot.guildsdb.set_leveling(str(self.guild.id), multiplier=int(value))
            return None

        form = FieldForm(view, "XP Rate", "XP Rate", "How many times faster members earn XP", menu, apply)
        await interaction.response.send_modal(form)

    async def view_roles(self, interaction: discord.Interaction, view: OverviewView) -> None:
        from commands.server.levels import LevelRolesMenu

        menu = LevelRolesMenu(self.bot, self.guild, interaction.user.id, editable=True)
        menu.on_change = view.refresh
        await interaction.response.send_message(view=await menu.load(), ephemeral=True)

    async def toggle_stack(self, interaction: discord.Interaction, view: OverviewView) -> None:
        await self.bot.guildsdb.set_leveling(str(self.guild.id), stack_roles=not self.config.get("stack_roles", True))
        await view.refresh(interaction)

    async def edit_title(self, interaction: discord.Interaction, view: OverviewView) -> None:
        box = discord.ui.TextInput(
            default=self.config.get("leaderboard_title") or None,
            placeholder="Level leaderboard",
            required=False,
            max_length=100,
        )

        async def apply(value: str):
            await self.bot.guildsdb.set_leveling(str(self.guild.id), leaderboard_title=value or None)
            return None

        form = FieldForm(
            view,
            "Leaderboard Name",
            "Leaderboard Name",
            "Title of the level leaderboard. Leave empty for the default",
            box,
            apply,
        )
        await interaction.response.send_modal(form)

    def bottom_items(self, view: OverviewView) -> list[discord.ui.Item]:
        menu = discord.ui.Select(
            placeholder="Preview a message",
            options=[discord.SelectOption(label="Level Up Message", value="level")],
        )

        async def callback(interaction: discord.Interaction) -> None:
            await self.preview(interaction)

        menu.callback = callback
        return [discord.ui.ActionRow(menu)]

    async def preview(self, interaction: discord.Interaction) -> None:
        """Show the level up message the viewer would get at their next level, only to them."""
        from commands.server.levels import DEFAULT_MESSAGE, get_level_from_xp, get_xp_for_level

        guild_id = str(self.guild.id)
        user_id = str(interaction.user.id)
        level = get_level_from_xp(await self.bot.usersdb.get_xp(user_id, guild_id)) + 1
        xp = get_xp_for_level(level)
        board = await self.bot.usersdb.get_leaderboard(guild_id, limit=1000)
        rank = next((i for i, entry in enumerate(board, 1) if str(entry["user_id"]) == user_id), len(board) + 1)

        text = self.config.get("level_up_message") or DEFAULT_MESSAGE
        text = text.replace("{level}", str(level)).replace("{xp}", str(xp))
        text = text.replace("{level.new_rank}", str(rank)).replace("{level.user_xp}", str(xp))
        await _send_preview(interaction, self, text)


class TicketBlacklistCard(discord.ui.LayoutView):
    """Private card listing who can't open tickets, with a member-and-role picker.

    The picker starts filled with the list, so the selection is the edit: pick someone to add
    them, remove them with their x.
    """

    def __init__(self, bot, guild: discord.Guild, entries: list[dict], on_change=None) -> None:
        super().__init__(timeout=TIMEOUT)
        self.bot = bot
        self.guild = guild
        self.on_change = on_change
        self.current = {(e["target_id"], e["target_type"]) for e in entries}
        # A picker holds 25; anyone past that isn't in it and must not count as removed.
        self.shown = {(e["target_id"], e["target_type"]) for e in entries[:25]}

        lines = []
        for number, entry in enumerate(entries, start=1):
            if entry["target_type"] == "role":
                lines.append(f"`{number}` <@&{entry['target_id']}> · role")
            else:
                lines.append(f"`{number}` <@{entry['target_id']}> (`{entry['target_id']}`) · member")

        self.picker = discord.ui.MentionableSelect(
            placeholder="Pick members or roles",
            min_values=0,
            max_values=25,
            default_values=[
                discord.SelectDefaultValue(
                    id=e["target_id"],
                    type=discord.SelectDefaultValueType.role
                    if e["target_type"] == "role"
                    else discord.SelectDefaultValueType.user,
                )
                for e in entries[:25]
            ],
        )
        self.picker.callback = self._picked
        children = [discord.ui.TextDisplay("### Blacklist\n-# These members and roles can't open tickets")]
        if lines:
            children.append(discord.ui.TextDisplay("\n".join(lines)))
        children.append(discord.ui.ActionRow(self.picker))
        self.add_item(discord.ui.Container(*children))

    @classmethod
    async def build(cls, bot, guild: discord.Guild, on_change=None) -> TicketBlacklistCard:
        return cls(bot, guild, await bot.guildsdb.get_ticket_blacklist(str(guild.id)), on_change)

    async def _picked(self, interaction: discord.Interaction) -> None:
        picked = {(v.id, "role" if isinstance(v, discord.Role) else "user") for v in self.picker.values}
        guild_id = str(self.guild.id)
        for target_id, kind in self.shown - picked:
            await self.bot.guildsdb.remove_ticket_blacklist(guild_id, target_id, kind)
        for target_id, kind in picked - self.current:
            await self.bot.guildsdb.add_ticket_blacklist(guild_id, target_id, kind, interaction.user.id)
        count = len((self.current - (self.shown - picked)) | picked)
        await interaction.response.edit_message(view=_done(f"{emote.approve} Saved, {count} in the blacklist now"))
        self.stop()
        if self.on_change:
            await self.on_change()


class TicketsPanel(Panel):
    key = "ticket"
    title = "Tickets"
    emoji = emote.overview
    description = "Ticket panels, the staff role, transcripts, logs and the blacklist"

    config: dict = None
    panels: list = None
    stats: dict = None

    async def load(self) -> None:
        guild_id = str(self.guild.id)
        config = self.config = await self.bot.guildsdb.get_ticket_config(guild_id) or {}
        self.panels = await self.bot.guildsdb.get_ticket_panels(guild_id)
        self.stats = await self.bot.guildsdb.get_ticket_stats(guild_id) or {}
        blacklist = await self.bot.guildsdb.get_ticket_blacklist(guild_id)
        staff = config.get("staff_role_id")

        self.groups = [
            [
                Setting("Staff Role", f"<@&{staff}>" if staff else "Not set", edit=self.edit_staff),
                Setting("Transcripts", _mention(config.get("transcript_channel_id")), edit=self.edit_transcripts),
                Setting("Logs", _mention(config.get("event_log_channel_id")), edit=self.edit_logs),
                Setting("Blacklist", str(len(blacklist)), edit=self.view_blacklist, button="View"),
            ]
        ]
        rows = []
        for panel in self.panels:
            options = await self.bot.guildsdb.get_ticket_options(panel["id"], active_only=True)
            posted = panel.get("message_id") and panel.get("channel_id")
            where = f"Posted in <#{panel['channel_id']}>" if posted else "Not posted yet"
            rows.append(
                Setting(
                    panel["name"],
                    "Dropdown" if panel.get("mode") == "dropdown" else "Buttons",
                    note=f"{_plural(len(options), 'option')} · {where}",
                    edit=self._open_panel(panel["id"]),
                )
            )
        if rows:
            self.groups.append(rows)

    def top_items(self, view: OverviewView) -> list[discord.ui.Item]:
        stats = self.stats
        return [
            discord.ui.TextDisplay(
                f"-# **{stats.get('open', 0)}** open · **{stats.get('closed', 0)}** closed · "
                f"**{stats.get('total', 0)}** total"
            )
        ]

    async def _save(self, **values) -> None:
        await self.bot.guildsdb.update_ticket_config(str(self.guild.id), **values)

    async def edit_staff(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(role):
            if role is not None and role.is_default():
                return "Pick a role other than @everyone"
            await self._save(staff_role_id=role.id if role else None)
            return None

        card = RoleCard(
            view,
            "Staff Role",
            "Sees and handles tickets from options without their own support roles",
            self.config.get("staff_role_id"),
            apply,
        )
        await interaction.response.send_message(view=card, ephemeral=True)

    async def edit_transcripts(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(channel):
            if channel is not None:
                perms = channel.permissions_for(self.guild.me)
                if not (perms.send_messages and perms.attach_files):
                    return f"I need **Send Messages** and **Attach Files** in {channel.mention}"
            await self._save(transcript_channel_id=channel.id if channel else None)
            return None

        card = ChannelCard(
            view,
            "Transcripts",
            "Where a ticket's transcript is posted when it closes or is deleted",
            self.config.get("transcript_channel_id"),
            apply,
        )
        await interaction.response.send_message(view=card, ephemeral=True)

    async def edit_logs(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(channel):
            if channel is not None:
                perms = channel.permissions_for(self.guild.me)
                if not (perms.send_messages and perms.embed_links):
                    return f"I need **Send Messages** and **Embed Links** in {channel.mention}"
            await self._save(event_log_channel_id=channel.id if channel else None)
            return None

        card = ChannelCard(
            view,
            "Logs",
            "Where tickets being opened, claimed, moved, closed and deleted are logged",
            self.config.get("event_log_channel_id"),
            apply,
            # bleed: ticket logs can also go to a thread post
            channel_types=(
                discord.ChannelType.text,
                discord.ChannelType.news,
                discord.ChannelType.public_thread,
                discord.ChannelType.private_thread,
                discord.ChannelType.news_thread,
            ),
        )
        await interaction.response.send_message(view=card, ephemeral=True)

    async def view_blacklist(self, interaction: discord.Interaction, view: OverviewView) -> None:
        card = await TicketBlacklistCard.build(self.bot, self.guild, on_change=view.refresh)
        await interaction.response.send_message(
            view=card, ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
        )

    def _open_panel(self, panel_id: int) -> Editor:
        async def editor(interaction: discord.Interaction, view: OverviewView) -> None:
            from commands.server.ticket._panel_views import PanelManagerView, PanelSettingsView

            panel = await self.bot.guildsdb.get_ticket_panel(panel_id)
            if panel is None:
                await warn(interaction, "That panel was removed")
                await view.refresh()
                return
            manager = PanelManagerView(self.bot, str(self.guild.id), interaction.user.id, self.panels)
            screen = PanelSettingsView(self.bot, panel, self.guild, interaction.user.id, manager)
            await interaction.response.send_message(view=screen, ephemeral=True)
            screen.message = manager.message = await interaction.original_response()

        return editor

    def bottom_items(self, view: OverviewView) -> list[discord.ui.Item]:
        from commands.server.ticket._form_views import FormManagerView
        from commands.server.ticket._option_views import OptionPanelPickerView
        from commands.server.ticket._panel_views import PanelManagerView

        guild_id = str(self.guild.id)

        async def panels_clicked(interaction: discord.Interaction) -> None:
            panels = await self.bot.guildsdb.get_ticket_panels(guild_id)
            await self._send_manager(interaction, PanelManagerView(self.bot, guild_id, interaction.user.id, panels))

        async def options_clicked(interaction: discord.Interaction) -> None:
            panels = await self.bot.guildsdb.get_ticket_panels(guild_id)
            picker = OptionPanelPickerView(self.bot, guild_id, interaction.user.id, panels)
            await self._send_manager(interaction, picker)

        async def forms_clicked(interaction: discord.Interaction) -> None:
            forms = await self.bot.guildsdb.get_ticket_forms(guild_id)
            await self._send_manager(interaction, FormManagerView(self.bot, guild_id, interaction.user.id, forms))

        buttons = []
        for label, callback in (("Panels", panels_clicked), ("Options", options_clicked), ("Forms", forms_clicked)):
            button = discord.ui.Button(label=label, style=discord.ButtonStyle.secondary)
            button.callback = callback
            buttons.append(button)
        return [discord.ui.ActionRow(*buttons)]

    @staticmethod
    async def _send_manager(interaction: discord.Interaction, manager: discord.ui.View) -> None:
        """bleed's /tickets panels, options and forms screens, privately."""
        await interaction.response.send_message(view=manager, ephemeral=True)
        manager.message = await interaction.original_response()


class ServerPanel(Panel):
    """Read-only server summary shown by a bare ``/overview``, with a menu to every feature panel."""

    key = "server"
    title = "Server"
    emoji = emote.overview
    description = "Owners, moderation roles and booster roles"

    async def load(self) -> None:
        guild = self.guild
        data = await self.bot.guildsdb.get(str(guild.id)) or {}

        jail = await self.bot.moderation.role(guild, "jailed")
        muted = await self.bot.moderation.role(guild, "muted")
        fake_owner = data.get("fakeowner")
        base_id = data.get("boosterrole_baserole")
        base = guild.get_role(int(base_id)) if base_id else None

        self.groups = [
            [
                Setting("Owner", f"<@{guild.owner_id}>"),
                Setting("Fake Owner", f"<@{fake_owner}>" if fake_owner else "Not set"),
            ],
            [
                Setting("Jail Role", jail.mention if jail else "Not set"),
                Setting("Mute Role", muted.mention if muted else "Not set"),
                Setting("Booster Base Role", base.mention if base else "Not set"),
            ],
        ]

    def bottom_items(self, view: OverviewView) -> list[discord.ui.Item]:
        menu = discord.ui.Select(
            placeholder="Open a feature",
            options=[
                discord.SelectOption(label=cls.title, value=key, description=cls.description[:100])
                for key, cls in PANELS.items()
                if key != self.key
            ],
        )

        async def callback(interaction: discord.Interaction) -> None:
            cls = PANELS[menu.values[0]]
            allowed, reason = await self.bot.perms.resolve(interaction.guild, interaction.user, cls.permission)
            if not allowed:
                await warn(interaction, reason)
                return
            view.panel = cls(bot=self.bot, guild=self.guild, viewer=interaction.user)
            await view.refresh(interaction)

        menu.callback = callback
        return [discord.ui.ActionRow(menu)]


# Every panel /overview can open, in the order of its menu and autocomplete.
PANELS: dict[str, type[Panel]] = {
    ServerPanel.key: ServerPanel,
    AntinukePanel.key: AntinukePanel,
    AntiraidPanel.key: AntiraidPanel,
    ConfessionsPanel.key: ConfessionsPanel,
    BirthdayPanel.key: BirthdayPanel,
    VoiceMasterSettings.key: VoiceMasterSettings,
    MusicPanel.key: MusicPanel,
    LogsPanel.key: LogsPanel,
    FilterPanel.key: FilterPanel,
    LevelsPanel.key: LevelsPanel,
    TicketsPanel.key: TicketsPanel,
}


# ----------------------------------------------------------------------
# The panel message
# ----------------------------------------------------------------------


class OverviewView(discord.ui.LayoutView):
    def __init__(self, panel: Panel, author_id: int, accent: int | None) -> None:
        super().__init__(timeout=TIMEOUT)
        self.panel = panel
        self.author_id = author_id
        self.accent = accent
        self.message: discord.Message | None = None
        self.build()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await warn(interaction, f"Only <@{self.author_id}> can use this panel. Open your own with the same command")
        return False

    async def on_timeout(self) -> None:
        if self.message is None:
            return
        for item in self.walk_children():
            if hasattr(item, "disabled"):
                item.disabled = True
        try:
            await self.message.edit(view=self)
        except discord.HTTPException:
            pass

    def _row(self, setting: Setting) -> discord.ui.Item:
        text = f"**{setting.label}**: {setting.value}" if setting.value else f"**{setting.label}**"
        if setting.icon:
            text = f"{setting.icon} {text}"
        if setting.note:
            text += f"\n-# {setting.note}"
        if setting.edit is None:
            return discord.ui.TextDisplay(text)

        if setting.button:
            button = discord.ui.Button(label=setting.button, style=discord.ButtonStyle.secondary)
        else:
            button = discord.ui.Button(emoji=setting.emoji or EDIT_EMOJI, style=discord.ButtonStyle.secondary)

        async def callback(interaction: discord.Interaction, editor=setting.edit):
            await editor(interaction, self)

        button.callback = callback
        return discord.ui.Section(discord.ui.TextDisplay(text), accessory=button)

    def build(self) -> None:
        self.clear_items()
        panel = self.panel
        text = f"### {panel.emoji} {panel.title}" if panel.emoji else f"### {panel.title}"
        if note := panel.subheading():
            text += f"\n-# {note}"
        heading = discord.ui.TextDisplay(text)
        self.shown = panel
        children: list[discord.ui.Item] = []

        if panel.enabled is None:
            children.append(heading)
        else:
            toggle = discord.ui.Button(
                emoji=emote.toggle_on if panel.enabled else emote.toggle_off,
                style=discord.ButtonStyle.secondary,
            )
            toggle.callback = self._toggle
            children.append(discord.ui.Section(heading, accessory=toggle))

        children.extend(panel.top_items(self))

        for group in panel.groups:
            children.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
            children.extend(self._row(setting) for setting in group)

        if panel.footer:
            children.append(discord.ui.TextDisplay(f"-# {panel.footer}"))

        bottom = panel.bottom_items(self)
        if bottom:
            children.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
            children.extend(bottom)

        kwargs = {"accent_colour": self.accent} if self.accent is not None and panel.accent else {}
        self.add_item(discord.ui.Container(*children, **kwargs))
        for item in panel.outside_items(self):
            self.add_item(item)

    async def refresh(self, interaction: discord.Interaction | None = None) -> None:
        """Reload the settings and redraw the panel message."""
        # Same screen as before means a save (switching screens isn't a change to log).
        before = self.panel.snapshot() if self.panel is getattr(self, "shown", None) else None
        await self.panel.load()
        self.build()
        if interaction is not None and not interaction.response.is_done():
            await interaction.response.edit_message(view=self)
        elif self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass
        if before is not None:
            await self._log_change(before, self.panel.snapshot())

    async def _log_change(self, before: dict, after: dict) -> None:
        """Post a "bloob Settings" log card for what this save changed."""
        panel = self.panel
        key = panel.log_key or panel.key
        event = f"settings_{key}"
        lines = _changes(before, after)
        if panel.personal or panel.guild is None or event not in logs.EVENT_LABELS or not lines:
            return
        name = dict(logs.SETTINGS_PANELS)[key]
        where = f" ({panel.title})" if panel.log_key else ""
        view = logs.card(
            event,
            f"{name} Settings Changed",
            f"<@{self.author_id}> changed the **{name}** settings{where}",
            "\n".join(lines),
            user_id=self.author_id,
        )
        try:
            await logs.emit(panel.bot, panel.guild, event, view)
        except Exception:
            pass

    async def _toggle(self, interaction: discord.Interaction) -> None:
        error = await self.panel.set_enabled(not self.panel.enabled)
        if error:
            await warn(interaction, error)
            return
        await self.refresh(interaction)


async def open_panel(ctx: commands.Context, panel_cls: type[Panel], **attrs) -> None:
    """Send ``panel_cls`` for this server, if the author may open it. ``attrs`` are set on the panel first."""
    if not panel_cls.personal:
        if ctx.guild is None:
            await embeds.warn(ctx, "This only works in a server")
            return
        allowed, reason = await ctx.bot.perms.resolve(ctx.guild, ctx.author, panel_cls.permission)
        if not allowed:
            await embeds.warn(ctx, reason)
            return

    panel = panel_cls(bot=ctx.bot, guild=ctx.guild, viewer=ctx.author)
    for name, value in attrs.items():
        setattr(panel, name, value)
    await panel.load()
    try:
        accent = await embeds.getcolor(ctx)
    except Exception:
        accent = color.default
    view = OverviewView(panel, ctx.author.id, accent)
    view.message = await ctx.send(view=view, allowed_mentions=discord.AllowedMentions.none())


class Overview(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="overview",
        aliases=["ov"],
        description="View the server's settings",
        syntax="{prefix}overview [feature]",
        example="{prefix}overview birthday",
        # Each panel checks its own permission (see Panel.permission).
        permission="none",
        bot="none",
    )
    @app_commands.describe(feature="The feature to open, leave empty for the server summary")
    @commands.guild_only()
    async def overview_cmd(self, ctx: commands.Context, feature: str | None = None):
        key = (feature or "server").lower().strip()
        panel_cls = PANELS.get(key)
        if panel_cls is None:
            names = ", ".join(f"`{name}`" for name in PANELS)
            return await embeds.warn(ctx, f"There's no **{feature}** panel. Pick one of {names}")
        await open_panel(ctx, panel_cls)

    @overview_cmd.autocomplete("feature")
    async def feature_autocomplete(self, interaction: discord.Interaction, current: str):
        current = current.lower()
        return [
            app_commands.Choice(name=cls.title, value=key)
            for key, cls in PANELS.items()
            if current in key or current in cls.title.lower()
        ][:25]


async def setup(bot: commands.Bot):
    from utils import slash

    cog = Overview(bot)
    slash.mount(bot, cog, "overview", {"overview": "view"})
    await bot.add_cog(cog)
