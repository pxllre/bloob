"""
Option message management views and modals for the ticket system.
Greeting, Claim, Move, Close, Close Request and Reopen share TicketMessageModal (bleed's message
editors); the timers (Auto-Close, Auto-Delete, Inactivity) share TimerMessageModal; Required Roles has its own.
"""

from typing import TYPE_CHECKING, Any

import discord

if TYPE_CHECKING:
    from discord.ext.commands import Bot

    from ._option_views import OptionSettingsView

from datetime import timedelta

from utils.duration import format_duration, parse_duration
from utils.setup import emote

from ._common import not_for_you, view_card
from ._constants import (
    DEFAULT_AUTOCLOSE_MESSAGE,
    DEFAULT_AUTODELETE_MESSAGE,
    DEFAULT_CLAIM_MESSAGE,
    DEFAULT_CLOSE_MESSAGE,
    DEFAULT_CLOSE_REQUEST_MESSAGE,
    DEFAULT_GREETING_MESSAGE,
    DEFAULT_INACTIVITY_MESSAGE,
    DEFAULT_MOVE_MESSAGE,
    DEFAULT_REOPEN_MESSAGE,
    DEFAULT_REQUIRE_ROLES_MESSAGE,
    MESSAGE_TYPES,
    TIMER_MAX_SECONDS,
)

# =============================================================================
# Message Edit Modals
# =============================================================================


# kind: (title, message column, default template, DM column)
EDITABLE = {
    "greeting": ("Greeting", "greeting_message", DEFAULT_GREETING_MESSAGE, "greeting_dm"),
    "claim": ("Claim", "claim_message", DEFAULT_CLAIM_MESSAGE, None),
    "move": ("Move", "move_message", DEFAULT_MOVE_MESSAGE, None),
    "close": ("Close", "close_message", DEFAULT_CLOSE_MESSAGE, "close_dm"),
    "closerequest": ("Close Request", "close_request_message", DEFAULT_CLOSE_REQUEST_MESSAGE, None),
    "reopen": ("Reopen", "reopen_message", DEFAULT_REOPEN_MESSAGE, "reopen_dm"),
}


class TicketMessageModal(discord.ui.Modal):
    """bleed's "Edit Greeting • Report": the message, Allowed Mentions, and for greeting, close and reopen
    the DM and Send DM."""

    def __init__(self, bot: "Bot", option: dict[str, Any], callback_view: "OptionMessagesView", kind: str):
        name, self.column, self.default, self.dm_column = EDITABLE[kind]
        super().__init__(title=f"Edit {name} • {option.get('label') or 'option'}"[:45])
        self.bot = bot
        self.option = option
        self.callback_view = callback_view
        self.kind = kind

        self.message = discord.ui.Label(
            text=f"{name} Message",
            component=discord.ui.TextInput(
                style=discord.TextStyle.paragraph,
                max_length=4000,
                required=False,
                default=(option.get(self.column) or self.default)[:4000],
            ),
        )
        self.add_item(self.message)
        self.mentions = discord.ui.Label(
            text="Allowed Mentions",
            component=discord.ui.CheckboxGroup(
                options=[
                    discord.CheckboxGroupOption(
                        label="Roles", value="roles", default=kind in (option.get("ping_roles") or [])
                    )
                ],
                min_values=0,
                max_values=1,
                required=False,
            ),
        )
        self.add_item(self.mentions)
        if self.dm_column:
            # bleed: a blank DM reuses the channel message; Send DM decides whether it goes out
            dm = option.get(self.dm_column)
            send = option.get(f"{self.dm_column}_send")
            self.dm = discord.ui.Label(
                text=f"{name} DM",
                component=discord.ui.TextInput(
                    style=discord.TextStyle.paragraph,
                    placeholder=f"Leave blank to reuse the {name.lower()} message in DMs.",
                    max_length=4000,
                    required=False,
                    default=(dm or "")[:4000] or None,
                ),
            )
            self.send_dm = discord.ui.Label(
                text="Send DM",
                description="Send this message to the ticket creator in DMs",
                component=discord.ui.Checkbox(default=bool(dm) if send is None else bool(send)),
            )
            self.add_item(self.dm)
            self.add_item(self.send_dm)

    async def on_submit(self, interaction: discord.Interaction):
        text = self.message.component.value.strip()
        ping_roles = [k for k in (self.option.get("ping_roles") or []) if k != self.kind]
        if self.mentions.component.values:
            ping_roles.append(self.kind)
        updates = {
            # The default text is stored as empty, so it keeps following the default
            self.column: None if not text or text == self.default.strip() else text,
            "ping_roles": ping_roles,
        }
        if self.dm_column:
            updates[self.dm_column] = self.dm.component.value.strip() or None
            updates[f"{self.dm_column}_send"] = self.send_dm.component.value

        await self.bot.guildsdb.update_ticket_option(self.option["id"], **updates)
        await self.callback_view.refresh(interaction)
        await interaction.followup.send(
            view=view_card(interaction, f"{EDITABLE[self.kind][0]} message updated"), ephemeral=True
        )


# kind: (name, message column, timer column, on/off column, shortest timer, what an empty message uses)
TIMERS = {
    "autoclose": (
        "Auto-Close",
        "auto_close_message",
        "auto_close_after",
        "autoclose_enabled",
        60,
        DEFAULT_AUTOCLOSE_MESSAGE,
    ),
    "autodelete": (
        "Auto-Delete",
        "auto_delete_message",
        "auto_delete_after_close",
        "autodelete_enabled",
        0,
        DEFAULT_AUTODELETE_MESSAGE,
    ),
    "inactivity": (
        "Inactivity",
        "inactivity_message",
        "inactivity_time",
        "inactivity_enabled",
        60,
        DEFAULT_INACTIVITY_MESSAGE,
    ),
}
# bleed's forms: Auto-Close and Auto-Delete have an Enable checkbox (the timer is kept while off);
# Inactivity has none, an empty time turns it off. Auto-Close and Inactivity have Do Once.
WITH_ENABLE = ("autoclose", "autodelete")
WITH_ONCE = {"autoclose": "autoclose_once", "inactivity": "inactivity_once"}
TIMER_LABELS = {
    "autoclose": "Time Until Auto-Close",
    "autodelete": "Time Until Auto-Delete",
    "inactivity": "Inactivity Time",
}
TIMER_PLACEHOLDERS = {
    "autoclose": "How long the author can stay silent before the ticket closes (1m to 30d)",
    "autodelete": "How long a closed ticket stays before it's deleted (0s to 30d)",
    "inactivity": "How long to wait after the author goes silent before sending (1m to 30d)",
}


def _parse_timer(text: str, shortest: int) -> int | None:
    """Seconds from ``30m`` / ``1d12h`` (``0s`` where allowed), or None when it isn't a valid time."""
    text = text.strip().lower()
    if shortest == 0 and text in ("0", "0s", "0m", "0h", "0d"):
        return 0
    delta = parse_duration(text)
    seconds = int(delta.total_seconds()) if delta else None
    return seconds if seconds is not None and shortest <= seconds <= TIMER_MAX_SECONDS else None


class TimerMessageModal(discord.ui.Modal):
    """bleed's automations: Enable (Auto-Close, Auto-Delete), Allowed Mentions, Do Once, the time and the message."""

    def __init__(self, bot: "Bot", option: dict[str, Any], callback_view: "OptionMessagesView", kind: str):
        name, self.column, self.timer_column, self.enabled_column, self.shortest, self.default = TIMERS[kind]
        title = f"{name} • " if kind in WITH_ENABLE else f"Edit {name} • "
        super().__init__(title=(title + (option.get("label") or "option"))[:45])
        self.bot = bot
        self.option = option
        self.callback_view = callback_view
        self.kind = kind

        seconds = option.get(self.timer_column)
        enabled = bool(option.get(self.enabled_column))
        self.enabled = discord.ui.Label(
            text="Enable",
            description=f"Enable or disable {name.lower()} for this option",
            component=discord.ui.Checkbox(default=enabled),
        )
        self.timer = discord.ui.Label(
            text=TIMER_LABELS[kind],
            component=discord.ui.TextInput(
                placeholder=TIMER_PLACEHOLDERS[kind],
                max_length=20,
                required=False,
                default=format_duration(timedelta(seconds=int(seconds)))
                if seconds is not None and (enabled or kind in WITH_ENABLE)
                else None,
            ),
        )
        self.message = discord.ui.Label(
            text=f"{name} Message",
            component=discord.ui.TextInput(
                style=discord.TextStyle.paragraph,
                max_length=4000,
                required=False,
                default=(option.get(self.column) or self.default)[:4000],
            ),
        )
        self.mentions = discord.ui.Label(
            text="Allowed Mentions",
            component=discord.ui.CheckboxGroup(
                options=[
                    discord.CheckboxGroupOption(
                        label="Roles", value="roles", default=kind in (option.get("ping_roles") or [])
                    )
                ],
                min_values=0,
                max_values=1,
                required=False,
            ),
        )
        self.once = discord.ui.Label(
            text="Do Once",
            description="Keep the original open timer after replies or reopen.",
            component=discord.ui.Checkbox(default=bool(option.get(WITH_ONCE.get(kind, "")))),
        )
        if kind in WITH_ENABLE:
            # bleed's order: Enable, Allowed Mentions, (Do Once), time, message
            self.add_item(self.enabled)
            self.add_item(self.mentions)
            if kind in WITH_ONCE:
                self.add_item(self.once)
            self.add_item(self.timer)
            self.add_item(self.message)
        else:
            self.add_item(self.timer)
            self.add_item(self.message)
            self.add_item(self.mentions)
            self.add_item(self.once)

    async def on_submit(self, interaction: discord.Interaction):
        name = TIMERS[self.kind][0]
        raw = self.timer.component.value.strip()
        seconds = None
        if raw:
            seconds = _parse_timer(raw, self.shortest)
            if seconds is None:
                lowest = "0s" if self.shortest == 0 else "1m"
                return await interaction.response.send_message(
                    view=view_card(
                        interaction, f"The {name} time must be between **{lowest}** and **30d**, like `1d`", False
                    ),
                    ephemeral=True,
                )
        enabled = self.enabled.component.value if self.kind in WITH_ENABLE else seconds is not None
        if enabled and seconds is None:
            return await interaction.response.send_message(
                view=view_card(interaction, f"Set a time to enable {name}, like `1d`", False), ephemeral=True
            )
        text = self.message.component.value.strip()
        ping_roles = [k for k in (self.option.get("ping_roles") or []) if k != self.kind]
        if self.mentions.component.values:
            ping_roles.append(self.kind)
        updates = {
            self.enabled_column: enabled,
            self.column: None if not text or text == self.default.strip() else text,
            "ping_roles": ping_roles,
        }
        if seconds is not None:
            updates[self.timer_column] = seconds
        if self.kind in WITH_ONCE:
            updates[WITH_ONCE[self.kind]] = self.once.component.value

        await self.bot.guildsdb.update_ticket_option(self.option["id"], **updates)
        await self.callback_view.refresh(interaction)
        state = f"set to **{format_duration(timedelta(seconds=seconds))}**" if enabled else "turned off"
        await interaction.followup.send(view=view_card(interaction, f"{name} {state}"), ephemeral=True)


class ReqRolesMessageModal(discord.ui.Modal):
    """Edit Required Roles • {option}: the denial message."""

    def __init__(self, bot: "Bot", option: dict[str, Any], callback_view: "OptionMessagesView"):
        super().__init__(title=f"Edit Required Roles • {option.get('label') or 'option'}"[:45])
        self.bot = bot
        self.option = option
        self.callback_view = callback_view

        current = option.get("required_roles_message", "")
        self.message.default = current if current else DEFAULT_REQUIRE_ROLES_MESSAGE

    enabled = discord.ui.Label(
        text="Enable Custom Message",
        description="Use custom message when user lacks required roles",
        component=discord.ui.Select(
            placeholder="Use custom message?",
            options=[
                discord.SelectOption(label="Custom", value="true", emoji=emote.approve),
                discord.SelectOption(label="Default", value="false", emoji=emote.deny),
            ],
            required=True,
        ),
    )

    message = discord.ui.TextInput(
        label="Message",
        placeholder="Use {roles} for list of required roles",
        style=discord.TextStyle.paragraph,
        max_length=4000,
        required=False,
    )

    async def on_submit(self, interaction: discord.Interaction):
        updates = {
            "reqroles_enabled": self.enabled.component.values[0] == "true" if self.enabled.component.values else False,
            "required_roles_message": self.message.value.strip() or None,
        }

        await self.bot.guildsdb.update_ticket_option(self.option["id"], **updates)
        await self.callback_view.refresh(interaction)
        await interaction.followup.send(view=view_card(interaction, "Required roles message updated"), ephemeral=True)


# =============================================================================
# Message Type Selection Menu
# =============================================================================


class MessageTypeSelect(discord.ui.Select):
    """bleed's "Select a Message Editor..." menu."""

    def __init__(self, option: dict[str, Any], parent_view: "OptionMessagesView"):
        self.parent_view = parent_view
        self.option = option
        super().__init__(
            placeholder="Select a Message Editor...",
            options=[
                discord.SelectOption(label=label, value=msg_type, description=desc)
                for msg_type, label, desc in MESSAGE_TYPES
            ],
            row=1,
        )

    async def callback(self, interaction: discord.Interaction):
        msg_type = self.values[0]

        if msg_type in EDITABLE:
            modal = TicketMessageModal(self.parent_view.bot, self.parent_view.option, self.parent_view, msg_type)
            return await interaction.response.send_modal(modal)

        if msg_type in TIMERS:
            modal = TimerMessageModal(self.parent_view.bot, self.parent_view.option, self.parent_view, msg_type)
            return await interaction.response.send_modal(modal)
        if msg_type == "reqroles":
            modal = ReqRolesMessageModal(self.parent_view.bot, self.parent_view.option, self.parent_view)
            return await interaction.response.send_modal(modal)
        await interaction.response.defer()


# =============================================================================
# Option Messages View
# =============================================================================


class OptionMessagesView(discord.ui.View):
    """bleed's option Messages: the option menu, the message editor menu and Back. No embed."""

    def __init__(
        self,
        bot: "Bot",
        option: dict[str, Any],
        panel: dict[str, Any],
        guild: discord.Guild,
        author_id: int,
        parent_view: "OptionSettingsView",
    ):
        super().__init__(timeout=300)
        self.bot = bot
        self.option = option
        self.panel = panel
        self.guild = guild
        self.author_id = author_id
        self.parent_view = parent_view
        self.message: discord.Message | None = None
        self._fill()

    def _fill(self):
        from ._option_views import OptionNameSelect

        self.clear_items()
        self.add_item(OptionNameSelect(self.option, self.panel, self))
        self.add_item(MessageTypeSelect(self.option, self))
        self.add_item(self.back_button)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await not_for_you(interaction)
            return False
        return True

    async def refresh(self, interaction: discord.Interaction):
        self.option = await self.bot.guildsdb.get_ticket_option(self.option["id"])
        self._fill()
        await interaction.response.edit_message(content=None, embed=None, view=self)

    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary, row=2)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.parent_view.option = self.option
        self.parent_view.rebuild()
        self.parent_view.message = self.message
        await interaction.response.edit_message(content=None, embed=None, view=self.parent_view)
