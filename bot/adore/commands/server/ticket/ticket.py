"""
/ticket: bleed's /tickets commands.

Setup lives in panels (``/ticket menu``, ``/ticket panels``, ``/ticket options``, ``/ticket forms``);
everything else acts on one ticket: the channel it's run in, or the ``channel`` picked.
"""

import logging
from datetime import UTC, datetime
from typing import Literal

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from handlers.permission import bot_missing
from utils.duration import parse_duration
from utils.setup import hybrid

from ._actions import (
    drag_move,
    perform_claim,
    perform_close,
    perform_close_request,
    perform_delete,
    perform_move,
    perform_rename,
    perform_reopen,
    perform_unclaim,
    permission_flags,
    thread_move_target,
)
from ._common import normalize_ticket_for_template, send_panel, ticket_channel, view_card
from ._constants import CLOSE_REQUEST_MIN_SECONDS, TIMER_MAX_SECONDS
from ._form_views import FormManagerView, FormSettingsView
from ._logging import build_transcript, make_transcript_file, server_log, transcript_dest
from ._option_views import OptionManagerView, OptionPanelPickerView
from ._panel_views import PanelManagerView, PanelSettingsView

# /ticket reason: action -> the ticket column it updates
REASON_FIELDS = {
    "claim": "claim_reason",
    "close": "close_reason",
    "reopen": "reopen_reason",
    "delete": "delete_reason",
    "move": "migrate_reason",
}
TRAINEE_PERMS = ("speak", "claim", "close")
# A ticket is a channel, or a private thread for options in Thread Mode
TicketChannel = discord.TextChannel | discord.Thread

log = logging.getLogger(__name__)


def _staffish(flags: dict) -> bool:
    return flags["admin"] or flags["support"] or flags["staff"]


def _who(entry: dict) -> str:
    return f"<@{entry['target_id']}>" if entry["target_type"] == "user" else f"<@&{entry['target_id']}>"


def _target_type(target) -> str:
    return "role" if isinstance(target, discord.Role) else "user"


async def _defer_private(ctx: commands.Context) -> None:
    """Acknowledge now (ticket actions make several API calls) and keep the replies private."""
    if ctx.interaction is not None and not ctx.interaction.response.is_done():
        await ctx.defer(ephemeral=True)


class Ticket(commands.Cog):
    """Support tickets: panels members open tickets from, and the staff commands inside a ticket"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_guild_channel_update(self, before, after):
        """bleed's drag-and-drop moves (``drag_move``)."""
        if isinstance(after, discord.TextChannel) and before.category_id != after.category_id:
            try:
                await drag_move(self.bot, after.guild, after)
            except Exception:
                log.exception("drag move of %s failed", after.id)

    @commands.Cog.listener()
    async def on_thread_update(self, before: discord.Thread, after: discord.Thread):
        """bleed: Discord archives a thread after 7 quiet days; an open thread ticket is unarchived right away."""
        if not after.archived or before.archived:
            return
        ticket = await self.bot.guildsdb.get_ticket_by_channel(after.id)
        if ticket and ticket.get("status") == "open":
            try:
                await after.edit(archived=False, reason="Ticket is still open")
            except discord.HTTPException:
                log.warning("Couldn't unarchive ticket thread %s", after.id)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    async def _ticket_at(self, ctx: commands.Context, channel: TicketChannel | None):
        """The ticket in ``channel`` (or this channel): ``(channel, ticket, option, panel, config)``, or None after a warning."""
        target = channel or ctx.channel
        ticket = await self.bot.guildsdb.get_ticket_by_channel(target.id)
        if not ticket:
            await embeds.warn(ctx, f"{target.mention} is not a ticket")
            return None
        option = await self.bot.guildsdb.get_ticket_option(ticket["option_id"]) if ticket.get("option_id") else None
        panel = await self.bot.guildsdb.get_ticket_panel(ticket["panel_id"]) if ticket.get("panel_id") else None
        config = await self.bot.guildsdb.get_ticket_config(str(ctx.guild.id))
        return target, ticket, option, panel, config

    async def _send_transcript(
        self,
        guild: discord.Guild,
        channel: discord.TextChannel,
        ticket: dict,
        dest_channel_id: int,
        deleted: bool = False,
        in_channel: bool = False,
        cleanup: bool = None,
    ):
        """Build the ticket's transcript file and post it in ``dest_channel_id``."""
        try:
            dest_channel = guild.get_channel(dest_channel_id)
            if not dest_channel:
                return

            transcript, message_count = await build_transcript(self.bot, guild, channel, ticket)
            file = make_transcript_file(transcript, ticket["case_id"])

            creator = guild.get_member(ticket["creator_id"]) if ticket.get("creator_id") else None
            embed_color = await embeds.getcolor_for_guild(self.bot, guild.id)
            status = "Deleted" if deleted else "Closed"
            embed = discord.Embed(
                title=f"Ticket #{ticket['case_id']} {status}", color=embed_color, timestamp=datetime.utcnow()
            )
            embed.add_field(
                name="Creator",
                value=f"{creator.mention if creator else 'Unknown'} (`{ticket['creator_id']}`)",
                inline=True,
            )
            embed.add_field(name="Channel", value=f"#{channel.name}" if channel else "deleted channel", inline=True)
            embed.add_field(name="Messages", value=str(message_count), inline=True)

            sent = await dest_channel.send(
                view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
                allowed_mentions=ALLOWED_MENTIONS,
                file=file,
            )
            await self.bot.guildsdb.create_transcript(ticket["id"], str(guild.id), ticket["case_id"], url=sent.jump_url)

            if cleanup is None:
                cleanup = not in_channel
            if cleanup:
                await self.bot.guildsdb.delete_ticket_messages(ticket["id"])
        except Exception as e:
            print(f"Error sending transcript: {e}")

    async def _open_view(self, ctx: commands.Context, view: discord.ui.View) -> None:
        view.message = await ctx.send(view=view)

    # ------------------------------------------------------------------
    # /ticket
    # ------------------------------------------------------------------

    @hybrid.group(
        name="ticket",
        aliases=["tickets"],
        description="Support tickets: panels, options, forms and staff commands",
        syntax="/ticket (subcommand)",
        example="/ticket menu",
        permission="none",
        bot="none",
        invoke_without_command=True,
    )
    @commands.guild_only()
    async def ticket(self, ctx: commands.Context):
        return await ctx.invoke(self.ticket_overview)

    # ------------------------------------------------------------------
    # Setup
    # ------------------------------------------------------------------

    @ticket.command(
        name="menu",
        description="View the Tickets configuration",
        syntax="/ticket menu",
        example="/ticket menu",
        permission="manage_guild",
        bot="none",
        extras={"legacy_name": "ticket overview"},
    )
    async def ticket_overview(self, ctx: commands.Context):
        from commands.security.overview import TicketsPanel, open_panel

        await open_panel(ctx, TicketsPanel)

    @ticket.command(
        name="panels",
        description="Manage ticket panels",
        syntax="/ticket panels [name]",
        example="/ticket panels Support",
        permission="manage_guild",
        bot="none",
        extras={"legacy_name": "ticket panel"},
    )
    @app_commands.describe(name="The panel to open, leave empty for the list")
    async def ticket_panels(self, ctx: commands.Context, name: str = None):
        guild_id = str(ctx.guild.id)
        panels = await self.bot.guildsdb.get_ticket_panels(guild_id)
        manager = PanelManagerView(self.bot, guild_id, ctx.author.id, panels)
        panel = None
        if name:
            panel = next((p for p in panels if p["name"].lower() == name.lower()), None)
            if panel is None:
                return await embeds.warn(ctx, f"There's no panel named **{name}**")
        elif len(panels) == 1:
            # bleed: with one panel, /tickets panels opens it; Back goes to the list
            panel = panels[0]
        if panel is None:
            return await self._open_view(ctx, manager)
        view = PanelSettingsView(self.bot, panel, ctx.guild, ctx.author.id, manager)
        view.message = await ctx.send(view=view)
        manager.message = view.message

    @ticket.command(
        name="options",
        description="Manage the options for ticket panels",
        syntax="/ticket options",
        example="/ticket options",
        permission="manage_guild",
        bot="none",
        extras={"legacy_name": "ticket option"},
    )
    async def ticket_options(self, ctx: commands.Context):
        guild_id = str(ctx.guild.id)
        panels = await self.bot.guildsdb.get_ticket_panels(guild_id)
        picker = OptionPanelPickerView(self.bot, guild_id, ctx.author.id, panels)
        if len(panels) != 1:
            return await self._open_view(ctx, picker)
        view = OptionManagerView(self.bot, panels[0], ctx.guild, ctx.author.id, parent_view=picker)
        await view._load()
        view.message = await ctx.send(view=view)
        picker.message = view.message

    @ticket.command(
        name="forms",
        description="Manage reusable ticket forms",
        syntax="/ticket forms [name]",
        example="/ticket forms Appeal",
        permission="manage_guild",
        bot="none",
        extras={"legacy_name": "ticket form"},
    )
    @app_commands.describe(name="The form to open, leave empty for the list")
    async def ticket_forms(self, ctx: commands.Context, name: str = None):
        guild_id = str(ctx.guild.id)
        forms = await self.bot.guildsdb.get_ticket_forms(guild_id)
        manager = FormManagerView(self.bot, guild_id, ctx.author.id, forms)
        if not name:
            return await self._open_view(ctx, manager)
        form = next((f for f in forms if f["name"].lower() == name.lower()), None)
        if form is None:
            return await embeds.warn(ctx, f"There's no form named **{name}**")
        view = FormSettingsView(self.bot, form, ctx.guild, ctx.author.id, manager)
        view.message = await ctx.send(view=view)
        manager.message = view.message

    @ticket_panels.autocomplete("name")
    async def panel_autocomplete(self, interaction: discord.Interaction, current: str):
        panels = await self.bot.guildsdb.get_ticket_panels(str(interaction.guild_id))
        return [
            app_commands.Choice(name=p["name"][:100], value=p["name"][:100])
            for p in panels
            if current.lower() in p["name"].lower()
        ][:25]

    @ticket_forms.autocomplete("name")
    async def form_autocomplete(self, interaction: discord.Interaction, current: str):
        forms = await self.bot.guildsdb.get_ticket_forms(str(interaction.guild_id))
        return [
            app_commands.Choice(name=f["name"][:100], value=f["name"][:100])
            for f in forms
            if current.lower() in f["name"].lower()
        ][:25]

    @ticket.command(
        name="resend",
        description="Resend a ticket panel message",
        syntax="/ticket resend (channel)",
        example="/ticket resend #support",
        permission="manage_guild",
        bot="send_messages,embed_links",
        extras={"legacy_name": "ticket panel send"},
    )
    @app_commands.describe(channel="Where to post it: the panel that lives there is posted again")
    async def ticket_resend(self, ctx: commands.Context, channel: discord.TextChannel):
        panels = await self.bot.guildsdb.get_ticket_panels(str(ctx.guild.id))
        if not panels:
            return await embeds.warn(ctx, "There are no **ticket panels** yet, make one with `/ticket panels`")
        here = [p for p in panels if p.get("channel_id") == channel.id]
        choices = here or panels
        if len(choices) == 1:
            message, error = await send_panel(self.bot, ctx.guild, ctx.author, choices[0], channel)
            if error:
                return await embeds.warn(ctx, error)
            return await embeds.success(ctx, f"Posted **{choices[0]['name']}** in {message.jump_url}")

        menu = discord.ui.Select(
            placeholder="Select a ticket panel...",
            options=[discord.SelectOption(label=p["name"][:100], value=str(p["id"])) for p in choices[:25]],
        )

        async def picked(interaction: discord.Interaction) -> None:
            panel = next(p for p in choices if str(p["id"]) == menu.values[0])
            message, error = await send_panel(self.bot, ctx.guild, interaction.user, panel, channel)
            text = error or f"Posted **{panel['name']}** in {message.jump_url}"
            await interaction.response.edit_message(embed=None, view=view_card(interaction, text, error is None))

        menu.callback = picked
        view = discord.ui.View(timeout=120)
        view.add_item(menu)
        await ctx.send(view=view, ephemeral=True)

    @ticket.command(
        name="blacklist",
        description="Add or remove a member or role from the ticket blacklist",
        syntax="/ticket blacklist [target]",
        example="/ticket blacklist @user",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(target="The member or role to add or remove, leave empty to see the list")
    async def ticket_blacklist(self, ctx: commands.Context, target: discord.Member | discord.Role = None):
        if target is None:
            from commands.security.overview import TicketBlacklistCard

            card = await TicketBlacklistCard.build(self.bot, ctx.guild)
            return await ctx.send(view=card, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        added = await self.bot.guildsdb.toggle_ticket_blacklist(
            str(ctx.guild.id), target.id, _target_type(target), ctx.author.id
        )
        if added:
            return await embeds.success(ctx, f"{target.mention} can no longer open tickets")
        return await embeds.success(ctx, f"{target.mention} can open tickets again")

    @ticket.command(
        name="list",
        description="List all currently open tickets",
        syntax="/ticket list",
        example="/ticket list",
        permission="manage_guild",
        bot="none",
    )
    async def ticket_list(self, ctx: commands.Context):
        tickets = await self.bot.guildsdb.get_guild_tickets(str(ctx.guild.id), status="open", limit=25)
        if not tickets:
            return await embeds.default(ctx, "There are no open tickets")
        lines = []
        for t in tickets:
            ch = ctx.guild.get_channel_or_thread(t["channel_id"]) if t.get("channel_id") else None
            claim = f" · claimed by <@{t['claimer_id']}>" if t.get("claimer_id") else ""
            lines.append(
                f"**#{t['case_id']}** {ch.mention if ch else '`deleted channel`'} · <@{t['creator_id']}>{claim}"
            )
        total_open = (await self.bot.guildsdb.get_ticket_stats(str(ctx.guild.id))).get("open", 0)
        more = f"\n-# Showing {len(tickets)} of {total_open}" if total_open > len(tickets) else ""
        return await embeds.default(ctx, "**Open tickets**\n" + "\n".join(lines) + more)

    @ticket.command(
        name="stats",
        description="Show ticket stats for the server or a staff member",
        syntax="/ticket stats [window] [member]",
        example="/ticket stats window:2w member:@mod",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(
        window="How far back: 30m, 2h, 4h20m, 3d, 2w, today or all (the default)",
        member="A staff member, leave empty for the whole server",
    )
    async def ticket_stats(self, ctx: commands.Context, window: str = None, member: discord.Member = None):
        from ._variables import format_words_duration

        since, label = None, "all time"
        window = (window or "all").strip().lower()
        if window == "today":
            since, label = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0), "today (UTC)"
        elif window != "all":
            span = parse_duration(window)
            if span is None:
                return await embeds.warn(ctx, "Use a window like `30m`, `2h`, `4h20m`, `3d`, `2w`, `today` or `all`")
            since, label = datetime.now(UTC) - span, f"the last {format_words_duration(int(span.total_seconds()))}"

        if member:
            stats = await self.bot.guildsdb.get_staff_ticket_stats(str(ctx.guild.id), member.id, since)
            return await embeds.default(
                ctx,
                f"**{member.name}** · {label}\n"
                f"Claimed: **{stats.get('claimed', 0)}**\n"
                f"Closed: **{stats.get('closed', 0)}**\n"
                f"Claimed and open now: **{stats.get('handling', 0)}**",
            )
        stats = await self.bot.guildsdb.get_ticket_stats(str(ctx.guild.id), since)
        return await embeds.default(
            ctx,
            f"**Ticket stats** · {label}\n"
            f"Opened: **{stats.get('total', 0)}**\n"
            f"Closed: **{stats.get('closed', 0)}**\n"
            f"Deleted: **{stats.get('deleted', 0)}**\n"
            f"Open now: **{stats.get('open', 0)}**",
        )

    @ticket.command(
        name="profile",
        description="Manage your personal ticket claim profile",
        syntax="/ticket profile",
        example="/ticket profile",
        permission="none",
        bot="none",
    )
    async def ticket_profile(self, ctx: commands.Context):
        from ._staff import TicketProfilePanel, is_ticket_staff

        if not await is_ticket_staff(self.bot, ctx.guild, ctx.author):
            return await embeds.warn(
                ctx, "Only ticket staff (admins, the staff role, support and trainee roles) have a profile"
            )
        await self._send_private_panel(ctx, TicketProfilePanel)

    @ticket.command(
        name="profiles",
        description="Manage ticket claim profiles",
        syntax="/ticket profiles",
        example="/ticket profiles",
        permission="administrator",
        bot="none",
    )
    async def ticket_profiles(self, ctx: commands.Context):
        from ._staff import TicketProfilesPanel

        await self._send_private_panel(ctx, TicketProfilesPanel)

    async def _send_private_panel(self, ctx: commands.Context, panel_cls) -> None:
        from commands.security.overview import OverviewView

        panel = panel_cls(bot=self.bot, guild=ctx.guild, viewer=ctx.author)
        await panel.load()
        view = OverviewView(panel, ctx.author.id, await embeds.getcolor(ctx))
        view.message = await ctx.send(view=view, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    # ------------------------------------------------------------------
    # One ticket
    # ------------------------------------------------------------------

    @ticket.command(
        name="claim",
        description="Claim a ticket",
        syntax="/ticket claim [channel] [reason]",
        example="/ticket claim reason:taking this",
        permission="none",
        bot="none",
    )
    @app_commands.describe(channel="The ticket, leave empty for this one", reason="Why you're claiming it")
    async def ticket_claim(self, ctx: commands.Context, channel: TicketChannel = None, *, reason: str = None):
        await _defer_private(ctx)
        resolved = await self._ticket_at(ctx, channel)
        if not resolved:
            return
        target, ticket, option, panel, config = resolved
        ok, error = await perform_claim(
            self.bot, ctx.guild, target, ctx.author, ticket, option, config, reason=reason, panel=panel
        )
        if not ok:
            return await embeds.warn(ctx, error)
        return await embeds.success(ctx, f"Claimed {target.mention}")

    @ticket.command(
        name="unclaim",
        description="Remove the current claimer from a ticket",
        syntax="/ticket unclaim [channel]",
        example="/ticket unclaim",
        permission="none",
        bot="none",
    )
    @app_commands.describe(channel="The ticket, leave empty for this one")
    async def ticket_unclaim(self, ctx: commands.Context, channel: TicketChannel = None):
        await _defer_private(ctx)
        resolved = await self._ticket_at(ctx, channel)
        if not resolved:
            return
        target, ticket, option, panel, config = resolved
        ok, error = await perform_unclaim(self.bot, ctx.guild, target, ctx.author, ticket, option, config)
        if not ok:
            return await embeds.warn(ctx, error)
        return await embeds.success(ctx, f"Unclaimed {target.mention}")

    @ticket.command(
        name="close",
        description="Close a ticket",
        syntax="/ticket close [channel] [reason]",
        example="/ticket close reason:resolved",
        permission="none",
        bot="manage_channels,manage_roles",
    )
    @app_commands.describe(channel="The ticket, leave empty for this one", reason="Why it's being closed")
    async def ticket_close(self, ctx: commands.Context, channel: TicketChannel = None, *, reason: str = None):
        await _defer_private(ctx)
        resolved = await self._ticket_at(ctx, channel)
        if not resolved:
            return
        target, ticket, option, panel, config = resolved
        ok, error = await perform_close(self.bot, ctx.guild, target, ctx.author, ticket, option, panel, config, reason)
        if not ok:
            return await embeds.warn(ctx, error)
        return await embeds.success(ctx, f"Closed {target.mention}")

    @ticket.command(
        name="reopen",
        description="Reopen a ticket",
        syntax="/ticket reopen [channel] [reason]",
        example="/ticket reopen reason:still needs help",
        permission="none",
        bot="manage_channels,manage_roles",
    )
    @app_commands.describe(channel="The ticket, leave empty for this one", reason="Why it's being reopened")
    async def ticket_reopen(self, ctx: commands.Context, channel: TicketChannel = None, *, reason: str = None):
        await _defer_private(ctx)
        resolved = await self._ticket_at(ctx, channel)
        if not resolved:
            return
        target, ticket, option, panel, config = resolved
        ok, error = await perform_reopen(
            self.bot, ctx.guild, target, ctx.author, ticket, option, panel, config, reason=reason
        )
        if not ok:
            return await embeds.warn(ctx, error)
        return await embeds.success(ctx, f"Reopened {target.mention}")

    @ticket.command(
        name="delete",
        description="Permanently delete a ticket and its channel",
        syntax="/ticket delete [channel] [reason]",
        example="/ticket delete reason:spam",
        permission="none",
        bot="manage_channels",
    )
    @app_commands.describe(channel="The ticket, leave empty for this one", reason="Why it's being deleted")
    async def ticket_delete(self, ctx: commands.Context, channel: TicketChannel = None, *, reason: str = None):
        # bleed: /tickets delete doesn't ask to confirm (the Delete button does) and replies with the countdown
        await _defer_private(ctx)
        resolved = await self._ticket_at(ctx, channel)
        if not resolved:
            return
        target, ticket, option, panel, config = resolved
        ok, error, delete_at = await perform_delete(
            self.bot, ctx.guild, target, ctx.author, ticket, option, panel, config, reason
        )
        if not ok:
            return await embeds.warn(ctx, error)
        return await embeds.success(
            ctx, f"Deleted ticket **#{ticket['case_id']}**, the channel goes <t:{int(delete_at.timestamp())}:R>"
        )

    @ticket.command(
        name="closerequest",
        description="Ask the ticket's creator if their ticket can be closed",
        syntax="/ticket closerequest [channel] [time] [reason]",
        example="/ticket closerequest time:24h reason:Resolved!",
        permission="none",
        bot="send_messages,embed_links",
        extras={"legacy_name": "ticket remind"},
    )
    @app_commands.describe(
        channel="The ticket, leave empty for this one",
        time="Close it after this long without an answer (10m to 30d), leave empty to wait for one",
        reason="Shown on the request and saved as the close reason",
    )
    async def ticket_closerequest(
        self, ctx: commands.Context, channel: TicketChannel = None, time: str = None, *, reason: str = None
    ):
        await _defer_private(ctx)
        seconds = None
        if time:
            delta = parse_duration(time)
            seconds = int(delta.total_seconds()) if delta else 0
            if not CLOSE_REQUEST_MIN_SECONDS <= seconds <= TIMER_MAX_SECONDS:
                return await embeds.warn(ctx, "The time must be between **10m** and **30d**, like `24h`")
        resolved = await self._ticket_at(ctx, channel)
        if not resolved:
            return
        target, ticket, option, panel, config = resolved
        ok, error, closes_at = await perform_close_request(
            self.bot, ctx.guild, target, ctx.author, ticket, option, panel, config, seconds, reason
        )
        if not ok:
            return await embeds.warn(ctx, error)
        when = f", it closes <t:{int(closes_at.timestamp())}:R> without an answer" if closes_at else ""
        return await embeds.success(ctx, f"Asked <@{ticket['creator_id']}> to close {target.mention}{when}")

    @ticket.command(
        name="reason",
        description="Update a stored ticket action reason",
        syntax="/ticket reason (action) (reason) [channel] [id]",
        example="/ticket reason action:close reason:user was spamming",
        permission="none",
        bot="none",
    )
    @app_commands.describe(
        action="Which reason to change",
        reason="The new reason",
        channel="The ticket, leave empty for this one",
        id="The ticket's case number, for a ticket whose channel is gone",
    )
    async def ticket_reason(
        self,
        ctx: commands.Context,
        action: Literal["claim", "close", "reopen", "delete", "move"],
        reason: str,
        channel: TicketChannel = None,
        id: int = None,
    ):
        if id is not None:
            ticket = await self.bot.guildsdb.get_ticket_by_case(str(ctx.guild.id), id)
            if not ticket:
                return await embeds.warn(ctx, f"There's no ticket **#{id}**")
            option = await self.bot.guildsdb.get_ticket_option(ticket["option_id"]) if ticket.get("option_id") else None
            config = await self.bot.guildsdb.get_ticket_config(str(ctx.guild.id))
        else:
            resolved = await self._ticket_at(ctx, channel)
            if not resolved:
                return
            _, ticket, option, _, config = resolved
        flags = await permission_flags(self.bot, ctx.guild, ctx.author, ticket, option, config)
        if not (_staffish(flags) or flags["claimer"]):
            return await embeds.warn(ctx, "You don't have permission to change this ticket's reasons")
        await self.bot.guildsdb.update_ticket(ticket["id"], **{REASON_FIELDS[action]: reason[:500]})
        return await embeds.success(ctx, f"Changed the **{action}** reason of ticket **#{ticket['case_id']}**")

    @ticket.command(
        name="transcript",
        description="Generate or update a ticket transcript",
        syntax="/ticket transcript [channel] [id]",
        example="/ticket transcript id:12",
        permission="none",
        bot="attach_files",
    )
    @app_commands.describe(
        channel="The ticket, leave empty for this one",
        id="The ticket's case number, for a ticket whose channel is gone",
    )
    async def ticket_transcript(self, ctx: commands.Context, channel: TicketChannel = None, id: int = None):
        await _defer_private(ctx)
        if id is not None:
            ticket = await self.bot.guildsdb.get_ticket_by_case(str(ctx.guild.id), id)
            if not ticket:
                return await embeds.warn(ctx, f"There's no ticket **#{id}**")
            channel = await ticket_channel(ctx.guild, ticket.get("channel_id"))
            if channel is None:
                # bleed: the saved transcript of a ticket whose channel is gone
                option = (
                    await self.bot.guildsdb.get_ticket_option(ticket["option_id"]) if ticket.get("option_id") else None
                )
                config = await self.bot.guildsdb.get_ticket_config(str(ctx.guild.id))
                flags = await permission_flags(self.bot, ctx.guild, ctx.author, ticket, option, config)
                if not (_staffish(flags) or flags["claimer"]):
                    return await embeds.warn(ctx, "You don't have permission to see this ticket's transcript")
                saved = await self.bot.guildsdb.get_transcript(ticket["id"])
                if not saved or not saved.get("url"):
                    return await embeds.warn(ctx, f"There's no saved transcript for ticket **#{id}**")
                return await embeds.default(ctx, f"[Transcript of ticket **#{id}**]({saved['url']})")
        resolved = await self._ticket_at(ctx, channel)
        if not resolved:
            return
        target, ticket, option, panel, config = resolved
        flags = await permission_flags(self.bot, ctx.guild, ctx.author, ticket, option, config)
        if not (_staffish(flags) or flags["claimer"] or flags["creator"]):
            return await embeds.warn(ctx, "You don't have permission to make a transcript of this ticket")
        if not _staffish(flags) and not target.permissions_for(ctx.author).read_messages:
            return await embeds.warn(ctx, "You can't see that ticket")

        dest_id = transcript_dest(config, panel)
        await self._send_transcript(
            ctx.guild,
            target,
            ticket,
            dest_id or target.id,
            in_channel=(dest_id is None or dest_id == target.id),
        )
        where = f"<#{dest_id}>" if dest_id else target.mention
        return await embeds.success(ctx, f"Posted the transcript of ticket **#{ticket['case_id']}** in {where}")

    @ticket.command(
        name="rename",
        description="Rename a ticket or channel",
        syntax="/ticket rename (name) [channel]",
        example="/ticket rename refund-{ticket.author.name}",
        permission="none",
        bot="manage_channels",
    )
    @app_commands.describe(
        name="The new name; ticket variables like {ticket.author.name} work",
        channel="The ticket or channel, leave empty for this one",
    )
    async def ticket_rename(self, ctx: commands.Context, name: str, channel: TicketChannel = None):
        from ._variables import process_template

        target = channel or ctx.channel
        ticket = await self.bot.guildsdb.get_ticket_by_channel(target.id)
        if not ticket:
            allowed, reason = await self.bot.perms.resolve(ctx.guild, ctx.author, "manage_channels")
            if not allowed:
                return await embeds.warn(ctx, reason)
            try:
                await target.edit(name=name[:100], reason=f"Renamed by {ctx.author}")
            except discord.Forbidden:
                return await embeds.warn(ctx, bot_missing(ctx, channel=target))
            except discord.HTTPException:
                return await embeds.warn(ctx, "Discord refused that name, or you're renaming too fast")
            return await embeds.success(ctx, f"Renamed {target.mention}")

        await _defer_private(ctx)
        option = await self.bot.guildsdb.get_ticket_option(ticket["option_id"]) if ticket.get("option_id") else None
        panel = await self.bot.guildsdb.get_ticket_panel(ticket["panel_id"]) if ticket.get("panel_id") else None
        config = await self.bot.guildsdb.get_ticket_config(str(ctx.guild.id))
        creator = ctx.guild.get_member(ticket["creator_id"])
        new_name = process_template(
            name,
            guild=ctx.guild,
            user=creator or ctx.author,
            channel=target,
            ticket=normalize_ticket_for_template(ticket),
            option=option or {},
            panel=panel or {},
        )
        ok, error = await perform_rename(self.bot, ctx.guild, target, ctx.author, ticket, option, config, new_name)
        if not ok:
            return await embeds.warn(ctx, error)
        return await embeds.success(ctx, f"Renamed the ticket to **{new_name.strip()[:100]}**")

    @ticket.command(
        name="move",
        description="Move a ticket to another option, or move a channel to a category",
        syntax="/ticket move [channel] [reason]",
        example="/ticket move reason:escalated to billing",
        permission="none",
        bot="manage_channels",
    )
    @app_commands.describe(channel="The ticket or channel, leave empty for this one", reason="Why it's being moved")
    async def ticket_move(self, ctx: commands.Context, channel: TicketChannel = None, *, reason: str = None):
        target = channel or ctx.channel
        ticket = await self.bot.guildsdb.get_ticket_by_channel(target.id)
        view = discord.ui.View(timeout=120)

        if not ticket:
            allowed, why = await self.bot.perms.resolve(ctx.guild, ctx.author, "manage_channels")
            if not allowed:
                return await embeds.warn(ctx, why)
            categories = discord.ui.ChannelSelect(
                placeholder="Select a category...", channel_types=[discord.ChannelType.category]
            )

            async def category_picked(interaction: discord.Interaction) -> None:
                category = ctx.guild.get_channel(categories.values[0].id)
                try:
                    await target.edit(category=category, reason=reason or f"Moved by {interaction.user}")
                except discord.HTTPException:
                    text, ok = bot_missing("manage_channels", guild=ctx.guild, channel=target, action="move it"), False
                else:
                    text, ok = f"Moved {target.mention} to **{category.name}**", True
                await interaction.response.edit_message(embed=None, view=view_card(interaction, text, ok))

            categories.callback = category_picked
            view.add_item(categories)
            return await ctx.send(view=view, ephemeral=True)

        option = await self.bot.guildsdb.get_ticket_option(ticket["option_id"]) if ticket.get("option_id") else None
        panel = await self.bot.guildsdb.get_ticket_panel(ticket["panel_id"]) if ticket.get("panel_id") else None
        config = await self.bot.guildsdb.get_ticket_config(str(ctx.guild.id))
        flags = await permission_flags(self.bot, ctx.guild, ctx.author, ticket, option, config)
        if not (_staffish(flags) or flags["claimer"]):
            return await embeds.warn(ctx, "You don't have permission to move this ticket")

        choices = []
        for p in await self.bot.guildsdb.get_ticket_panels(str(ctx.guild.id)):
            for opt in await self.bot.guildsdb.get_ticket_options(p["id"], active_only=True):
                if (not option or opt["id"] != option["id"]) and thread_move_target(opt, target):
                    choices.append((p, opt))
        if not choices:
            return await embeds.warn(ctx, "There's no other ticket option to move it to")

        menu = discord.ui.Select(
            placeholder="Select an option...",
            options=[
                discord.SelectOption(label=opt["label"][:100], value=str(opt["id"]), description=p["name"][:100])
                for p, opt in choices[:25]
            ],
        )

        async def option_picked(interaction: discord.Interaction) -> None:
            new_option = next(opt for _, opt in choices if str(opt["id"]) == menu.values[0])
            fresh = await self.bot.guildsdb.get_ticket(ticket["id"]) or ticket
            ok, error = await perform_move(
                self.bot, ctx.guild, target, interaction.user, fresh, option, new_option, panel, config, reason
            )
            text = error or f"Moved ticket **#{ticket['case_id']}** to **{new_option['label']}**"
            await interaction.response.edit_message(embed=None, view=view_card(interaction, text, ok))

        menu.callback = option_picked
        view.add_item(menu)
        await ctx.send(view=view, ephemeral=True)

    # ------------------------------------------------------------------
    # Access: allow, deny, trainee
    # ------------------------------------------------------------------

    async def _manage_access(self, ctx: commands.Context, channel, *, trainee: bool = False):
        """The ticket, if the author may change who can see it (trainee overrides need support/staff)."""
        resolved = await self._ticket_at(ctx, channel)
        if not resolved:
            return None
        target, ticket, option, panel, config = resolved
        flags = await permission_flags(self.bot, ctx.guild, ctx.author, ticket, option, config)
        if not (_staffish(flags) or (flags["claimer"] and not trainee)):
            await embeds.warn(ctx, "You don't have permission to change who can see this ticket")
            return None
        return target, ticket

    @ticket.group(
        name="allow",
        description="Let extra members or roles into a ticket",
        syntax="/ticket allow (subcommand)",
        example="/ticket allow add @helper",
        permission="none",
        bot="none",
        invoke_without_command=True,
    )
    async def ticket_allow(self, ctx: commands.Context):
        return await ctx.invoke(self.ticket_allow_list)

    @ticket_allow.command(
        name="add",
        description="Allow a user or role to see a ticket",
        syntax="/ticket allow add (target) [channel]",
        example="/ticket allow add @helper",
        permission="none",
        bot="manage_channels,manage_roles",
        extras={"legacy_name": "ticket add"},
    )
    @app_commands.describe(target="The member or role to let in", channel="The ticket, leave empty for this one")
    async def ticket_allow_add(
        self, ctx: commands.Context, target: discord.Member | discord.Role, channel: TicketChannel = None
    ):
        found = await self._manage_access(ctx, channel)
        if not found:
            return
        ticket_channel, ticket = found
        note = ""
        if isinstance(ticket_channel, discord.Thread):
            # bleed: a thread ticket takes members only, who are added to the thread
            if isinstance(target, discord.Role):
                return await embeds.warn(ctx, "A thread ticket takes members only, not roles")
            try:
                await ticket_channel.add_user(target)
            except discord.HTTPException:
                return await embeds.warn(ctx, f"Couldn't add {target.mention} to {ticket_channel.mention}")
            can = ticket_channel.parent.permissions_for(target) if ticket_channel.parent else None
            if can is not None and not (can.view_channel and can.send_messages_in_threads):
                note = (
                    f"\n-# They need View Channel and Send Messages in Threads in {ticket_channel.parent.mention}"
                    " to see and reply in it"
                )
        else:
            overwrite = ticket_channel.overwrites_for(target)
            overwrite.update(view_channel=True, send_messages=True, read_message_history=True)
            try:
                await ticket_channel.set_permissions(
                    target, overwrite=overwrite, reason=f"Ticket allow by {ctx.author}"
                )
            except discord.Forbidden:
                return await embeds.warn(ctx, bot_missing(ctx, channel=ticket_channel))
        await self.bot.guildsdb.add_ticket_access(ticket["id"], target.id, _target_type(target), ctx.author.id)
        await server_log(
            self.bot,
            ctx.guild,
            ticket_channel,
            ticket,
            "ticket_member_add",
            "Member Added",
            actor=ctx.author,
            text=f"**Added**: {target.mention}",
        )
        return await embeds.success(ctx, f"{target.mention} can see {ticket_channel.mention} now{note}")

    @ticket_allow.command(
        name="list",
        description="List users and roles explicitly allowed to see a ticket",
        syntax="/ticket allow list [channel]",
        example="/ticket allow list",
        permission="none",
        bot="none",
    )
    @app_commands.describe(channel="The ticket, leave empty for this one")
    async def ticket_allow_list(self, ctx: commands.Context, channel: TicketChannel = None):
        found = await self._manage_access(ctx, channel)
        if not found:
            return
        ticket_channel, ticket = found
        entries = await self.bot.guildsdb.get_ticket_access(ticket["id"])
        if not entries:
            return await embeds.default(ctx, f"Nobody was let into {ticket_channel.mention} with `/ticket allow add`")
        lines = [f"`{n}` {_who(e)}" for n, e in enumerate(entries, 1)]
        return await embeds.default(ctx, f"**Allowed in {ticket_channel.mention}**\n" + "\n".join(lines))

    @ticket.command(
        name="deny",
        description="Deny a user or role from seeing a ticket",
        syntax="/ticket deny (target) [channel]",
        example="/ticket deny @user",
        permission="none",
        bot="manage_channels,manage_roles",
        extras={"legacy_name": "ticket remove"},
    )
    @app_commands.describe(target="The member or role to take out", channel="The ticket, leave empty for this one")
    async def ticket_deny(
        self, ctx: commands.Context, target: discord.Member | discord.Role, channel: TicketChannel = None
    ):
        found = await self._manage_access(ctx, channel)
        if not found:
            return
        ticket_channel, ticket = found
        if target.id in (ticket.get("creator_id"), ctx.guild.me.id):
            return await embeds.warn(ctx, f"{target.mention} can't be taken out of their own ticket")
        if isinstance(ticket_channel, discord.Thread):
            if isinstance(target, discord.Role):
                return await embeds.warn(ctx, "A thread ticket takes members only, not roles")
            try:
                await ticket_channel.remove_user(target)
            except discord.HTTPException:
                return await embeds.warn(ctx, f"Couldn't take {target.mention} out of {ticket_channel.mention}")
        else:
            try:
                await ticket_channel.set_permissions(target, overwrite=None, reason=f"Ticket deny by {ctx.author}")
                overwrite = ticket_channel.overwrites_for(target)
                overwrite.view_channel = False
                await ticket_channel.set_permissions(target, overwrite=overwrite, reason=f"Ticket deny by {ctx.author}")
            except discord.Forbidden:
                return await embeds.warn(ctx, bot_missing(ctx, channel=ticket_channel))
        await self.bot.guildsdb.remove_ticket_access(ticket["id"], target.id, _target_type(target))
        await server_log(
            self.bot,
            ctx.guild,
            ticket_channel,
            ticket,
            "ticket_member_remove",
            "Member Removed",
            actor=ctx.author,
            text=f"**Removed**: {target.mention}",
        )
        return await embeds.success(ctx, f"{target.mention} can't see {ticket_channel.mention} anymore")

    @ticket.group(
        name="trainee",
        description="Give trainees speak, claim or close on one ticket",
        syntax="/ticket trainee (subcommand)",
        example="/ticket trainee grant @helper",
        permission="none",
        bot="none",
        invoke_without_command=True,
    )
    async def ticket_trainee(self, ctx: commands.Context):
        return await ctx.invoke(self.ticket_trainee_list)

    async def _override(self, ticket_id: int, target) -> dict | None:
        entries = await self.bot.guildsdb.get_ticket_trainee_overrides(ticket_id)
        kind = _target_type(target)
        return next((e for e in entries if e["target_id"] == target.id and e["target_type"] == kind), None)

    @ticket_trainee.command(
        name="grant",
        description="Grant trainee speak, claim or close permissions for a ticket",
        syntax="/ticket trainee grant (target) [permissions] [channel]",
        example="/ticket trainee grant @helper permissions:claim",
        permission="none",
        bot="manage_channels,manage_roles",
    )
    @app_commands.describe(
        target="The member or role",
        permissions="What to give, leave empty for all three",
        channel="The ticket, leave empty for this one",
    )
    async def ticket_trainee_grant(
        self,
        ctx: commands.Context,
        target: discord.Member | discord.Role,
        permissions: Literal["all", "speak", "claim", "close"] = "all",
        channel: TicketChannel = None,
    ):
        found = await self._manage_access(ctx, channel, trainee=True)
        if not found:
            return
        ticket_channel, ticket = found
        existing = await self._override(ticket["id"], target)
        perms = {p: bool(existing and existing.get(f"can_{p}")) for p in TRAINEE_PERMS}
        for p in TRAINEE_PERMS if permissions == "all" else (permissions,):
            perms[p] = True
        await self.bot.guildsdb.upsert_ticket_trainee_override(
            ticket["id"],
            target.id,
            _target_type(target),
            ctx.author.id,
            can_speak=perms["speak"],
            can_claim=perms["claim"],
            can_close=perms["close"],
        )
        if isinstance(ticket_channel, discord.Thread):
            if isinstance(target, discord.Member):
                try:
                    await ticket_channel.add_user(target)
                except discord.HTTPException:
                    pass
        else:
            overwrite = ticket_channel.overwrites_for(target)
            overwrite.update(view_channel=True, read_message_history=True)
            if perms["speak"]:
                overwrite.send_messages = True
            try:
                await ticket_channel.set_permissions(
                    target, overwrite=overwrite, reason=f"Trainee grant by {ctx.author}"
                )
            except discord.Forbidden:
                return await embeds.warn(ctx, bot_missing(ctx, channel=ticket_channel))
        given = ", ".join(p for p in TRAINEE_PERMS if perms[p])
        return await embeds.success(ctx, f"{target.mention} can **{given}** in {ticket_channel.mention}")

    @ticket_trainee.command(
        name="revoke",
        description="Revoke trainee speak, claim or close permissions for a ticket",
        syntax="/ticket trainee revoke (target) [permissions] [channel]",
        example="/ticket trainee revoke @helper permissions:close",
        permission="none",
        bot="manage_channels,manage_roles",
    )
    @app_commands.describe(
        target="The member or role",
        permissions="What to take back, leave empty for all three",
        channel="The ticket, leave empty for this one",
    )
    async def ticket_trainee_revoke(
        self,
        ctx: commands.Context,
        target: discord.Member | discord.Role,
        permissions: Literal["all", "speak", "claim", "close"] = "all",
        channel: TicketChannel = None,
    ):
        found = await self._manage_access(ctx, channel, trainee=True)
        if not found:
            return
        ticket_channel, ticket = found
        existing = await self._override(ticket["id"], target)
        if not existing:
            return await embeds.warn(ctx, f"{target.mention} has nothing granted on {ticket_channel.mention}")
        perms = {p: bool(existing.get(f"can_{p}")) for p in TRAINEE_PERMS}
        for p in TRAINEE_PERMS if permissions == "all" else (permissions,):
            perms[p] = False

        kind = _target_type(target)
        # A thread ticket has no overwrites to take back
        allowed = isinstance(ticket_channel, discord.Thread) or any(
            e["target_id"] == target.id and e["target_type"] == kind
            for e in await self.bot.guildsdb.get_ticket_access(ticket["id"])
        )
        try:
            if any(perms.values()):
                await self.bot.guildsdb.upsert_ticket_trainee_override(
                    ticket["id"],
                    target.id,
                    kind,
                    ctx.author.id,
                    can_speak=perms["speak"],
                    can_claim=perms["claim"],
                    can_close=perms["close"],
                )
                if not perms["speak"] and not allowed:
                    overwrite = ticket_channel.overwrites_for(target)
                    overwrite.send_messages = None
                    await ticket_channel.set_permissions(target, overwrite=overwrite)
            else:
                await self.bot.guildsdb.remove_ticket_trainee_override(ticket["id"], target.id, kind)
                if not allowed:
                    await ticket_channel.set_permissions(
                        target, overwrite=None, reason=f"Trainee revoke by {ctx.author}"
                    )
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx, channel=ticket_channel))
        left = ", ".join(p for p in TRAINEE_PERMS if perms[p])
        tail = f", they can still **{left}**" if left else ""
        return await embeds.success(ctx, f"Took that back from {target.mention}{tail}")

    @ticket_trainee.command(
        name="list",
        description="List trainee permission overrides for a ticket",
        syntax="/ticket trainee list [channel]",
        example="/ticket trainee list",
        permission="none",
        bot="none",
    )
    @app_commands.describe(channel="The ticket, leave empty for this one")
    async def ticket_trainee_list(self, ctx: commands.Context, channel: TicketChannel = None):
        found = await self._manage_access(ctx, channel, trainee=True)
        if not found:
            return
        ticket_channel, ticket = found
        entries = await self.bot.guildsdb.get_ticket_trainee_overrides(ticket["id"])
        if not entries:
            return await embeds.default(ctx, f"Nothing was granted on {ticket_channel.mention}")
        lines = [
            f"`{n}` {_who(e)} · {', '.join(p for p in TRAINEE_PERMS if e.get(f'can_{p}'))}"
            for n, e in enumerate(entries, 1)
        ]
        return await embeds.default(ctx, f"**Granted on {ticket_channel.mention}**\n" + "\n".join(lines))

    @ticket.command(
        name="notes",
        description="Private staff notes on a ticket, or on every ticket a member opened",
        syntax="/ticket notes [channel] [member] [id]",
        example="/ticket notes member:@user",
        permission="none",
        bot="none",
    )
    @app_commands.describe(
        channel="The ticket, leave empty for this one",
        member="See the notes on every ticket this member opened",
        id="The ticket's case number, also works after it's closed or deleted",
    )
    async def ticket_notes(
        self, ctx: commands.Context, channel: TicketChannel = None, member: discord.User = None, id: int = None
    ):
        from ._staff import MemberNotesCard, NotesCard

        await _defer_private(ctx)
        if member is not None:
            card = await MemberNotesCard.build(self.bot, ctx.guild, ctx.author, member)
            if card is None:
                return await embeds.warn(ctx, f"There are no notes you can see on tickets {member.mention} opened")
        else:
            if id is not None:
                ticket = await self.bot.guildsdb.get_ticket_by_case(str(ctx.guild.id), id)
                if not ticket:
                    return await embeds.warn(ctx, f"There's no ticket **#{id}**")
            else:
                resolved = await self._ticket_at(ctx, channel)
                if not resolved:
                    return
                ticket = resolved[1]
            card = await NotesCard.build(self.bot, ctx.guild, ctx.author, ticket)
            if card is None:
                return await embeds.warn(ctx, "You can't see the notes on this ticket")
        await ctx.send(view=card, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot: commands.Bot):
    await bot.add_cog(Ticket(bot))
