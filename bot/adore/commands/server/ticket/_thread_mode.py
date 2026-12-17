"""
bleed's Thread Mode: an option's tickets open as private threads in a text channel of its own.

The option's Behavior › Thread Mode form turns it on and picks the Thread Channel. Saving it, or the
option's Member or Support settings, lists what's missing in that channel; Fix Permissions, then Approve,
adds it (only adds, never removes). The lifecycle of a thread ticket is in ``_actions.py``.
"""

from typing import Any

import discord
from embeds.components import ALLOWED_MENTIONS
from embeds.views import ConfirmView
from utils.constants import emote

from ._actions import ticket_role_ids
from ._common import view_card

PERMISSION_NAMES = {
    "view_channel": "View Channel",
    "create_private_threads": "Create Private Threads",
    "send_messages_in_threads": "Send Messages in Threads",
    "manage_threads": "Manage Threads",
}
# Who needs what in the thread channel (bleed's table)
BOT_NEEDS = ("view_channel", "create_private_threads", "send_messages_in_threads", "manage_threads")
MEMBER_NEEDS = ("view_channel", "send_messages_in_threads")
SUPPORT_NEEDS = ("view_channel", "manage_threads")


def thread_channel_gaps(guild: discord.Guild, option: dict[str, Any], config: dict | None) -> list[tuple[Any, list]]:
    """``[(bot member or role, [missing permission names])]`` in the option's thread channel."""
    channel = guild.get_channel(option.get("thread_channel_id") or 0)
    if not isinstance(channel, discord.TextChannel):
        return []
    gaps = []

    def need(target, names):
        have = channel.permissions_for(target)
        missing = [name for name in names if not getattr(have, name)]
        if missing:
            gaps.append((target, missing))

    need(guild.me, BOT_NEEDS)
    members = [guild.get_role(rid) for rid in option.get("required_roles") or []]
    for role in [r for r in members if r] or [guild.default_role]:
        need(role, MEMBER_NEEDS)
    support, _ = ticket_role_ids(option, config)
    for role in filter(None, map(guild.get_role, support)):
        need(role, SUPPORT_NEEDS)
    return gaps


def _gap_lines(gaps) -> str:
    def who(target):
        if isinstance(target, discord.Member):
            return target.mention
        return "@everyone" if target.is_default() else target.mention

    return "\n".join(f"{who(t)}: {', '.join(PERMISSION_NAMES[p] for p in missing)}" for t, missing in gaps)


class ThreadGapsView(discord.ui.LayoutView):
    """What's missing in the thread channel, with Fix Permissions."""

    def __init__(self, bot, guild: discord.Guild, option: dict, config: dict | None, author_id: int, gaps):
        super().__init__(timeout=300)
        self.bot, self.guild, self.option, self.config, self.author_id = bot, guild, option, config, author_id
        self.channel = guild.get_channel(option["thread_channel_id"])
        fix = discord.ui.Button(label="Fix Permissions", style=discord.ButtonStyle.secondary)
        fix.callback = self.confirm
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"{emote.warn} Some permissions are missing in {self.channel.mention}\n{_gap_lines(gaps)}"
                ),
                discord.ui.ActionRow(fix),
            )
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.author_id

    async def confirm(self, interaction: discord.Interaction):
        if not self.channel.permissions_for(interaction.user).manage_roles:
            return await interaction.response.send_message(
                view=view_card(interaction, f"You need **Manage Roles** in {self.channel.mention}", False),
                ephemeral=True,
            )
        gaps = thread_channel_gaps(self.guild, self.option, self.config)
        if not gaps:
            return await interaction.response.edit_message(
                view=view_card(interaction, f"Nothing is missing in {self.channel.mention}")
            )
        view = ConfirmView(
            self.author_id,
            timeout=120,
            text=f"Add these permissions in {self.channel.mention}?\n{_gap_lines(gaps)}",
        )
        view.approve.callback = lambda i: self.apply(i, gaps)
        view.decline.callback = lambda i: i.response.edit_message(view=self)
        await interaction.response.edit_message(view=view, allowed_mentions=ALLOWED_MENTIONS)

    async def apply(self, interaction: discord.Interaction, gaps):
        """Allow what's missing for each target; the bot can only give permissions it has itself."""
        mine = self.channel.permissions_for(self.guild.me)
        if not mine.manage_roles:
            return await interaction.response.edit_message(
                view=view_card(interaction, f"I need **Manage Roles** in {self.channel.mention}", False)
            )
        for target, missing in gaps:
            overwrite = self.channel.overwrites_for(target)
            overwrite.update(**{name: True for name in missing if getattr(mine, name)})
            try:
                await self.channel.set_permissions(
                    target, overwrite=overwrite, reason=f"Ticket Thread Mode, fixed by {interaction.user}"
                )
            except discord.HTTPException:
                pass
        left = thread_channel_gaps(self.guild, self.option, self.config)
        if left:
            view = ThreadGapsView(self.bot, self.guild, self.option, self.config, self.author_id, left)
            return await interaction.response.edit_message(view=view, allowed_mentions=ALLOWED_MENTIONS)
        await interaction.response.edit_message(
            view=view_card(interaction, f"Fixed the permissions in {self.channel.mention}")
        )


async def saved_reply(interaction: discord.Interaction, bot, option: dict, text: str) -> None:
    """The follow-up after saving Thread Mode, Member or Support: ``text``, or what's missing in the thread
    channel while Thread Mode is on."""
    gaps, config = [], None
    if option.get("thread_mode"):
        config = await bot.guildsdb.get_ticket_config(str(interaction.guild.id))
        gaps = thread_channel_gaps(interaction.guild, option, config)
    if gaps:
        view = ThreadGapsView(bot, interaction.guild, option, config, interaction.user.id, gaps)
    else:
        view = view_card(interaction, text)
    await interaction.followup.send(view=view, ephemeral=True, allowed_mentions=ALLOWED_MENTIONS)


class ThreadModeModal(discord.ui.Modal):
    """Thread Mode • {option}: Thread Mode and Thread Channel. Turning it off keeps the channel."""

    def __init__(self, bot, option: dict[str, Any], callback_view):
        from ._option_behaviour import _checkbox, _title

        super().__init__(title=_title("Thread Mode", option))
        self.bot = bot
        self.option = option
        self.callback_view = callback_view
        self.enabled = _checkbox(
            "Thread Mode",
            "Open this option's tickets as private threads instead of channels.",
            bool(option.get("thread_mode")),
        )
        select = discord.ui.ChannelSelect(
            channel_types=[discord.ChannelType.text],
            placeholder="Select a Thread Channel...",
            min_values=0,
            max_values=1,
            required=False,
        )
        if option.get("thread_channel_id"):
            select.default_values = [
                discord.SelectDefaultValue(id=option["thread_channel_id"], type=discord.SelectDefaultValueType.channel)
            ]
        self.channel = discord.ui.Label(
            text="Thread Channel", description="The text channel the ticket threads open in.", component=select
        )
        self.add_item(self.enabled)
        self.add_item(self.channel)

    async def on_submit(self, interaction: discord.Interaction):
        on = self.enabled.component.value
        picked = self.channel.component.values[0].id if self.channel.component.values else None
        if on and not picked:
            return await interaction.response.send_message(
                view=view_card(interaction, "Select a **Thread Channel** to turn Thread Mode on", False),
                ephemeral=True,
            )
        await self.bot.guildsdb.update_ticket_option(
            self.option["id"], thread_mode=on, thread_channel_id=picked or self.option.get("thread_channel_id")
        )
        await self.callback_view.refresh(interaction)
        option = self.callback_view.option
        await saved_reply(interaction, self.bot, option, "Thread Mode " + ("on" if on else "off"))
