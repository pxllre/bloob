"""
bleed's ticket timers: close requests running out, inactivity reminders, auto-close and auto-delete.

``services/expiry.py`` runs ``run_ticket_timers`` every 30 seconds.
"""

import logging

from ._actions import perform_auto_close, perform_auto_delete, send_inactivity_notice
from ._common import ticket_channel

log = logging.getLogger(__name__)

# Tickets a timer couldn't handle (channel gone, missing permission, an error): skipped until the bot restarts
_skipped: set[int] = set()


async def _context(bot, ticket):
    guild = bot.get_guild(int(ticket["guild_id"]))
    channel = await ticket_channel(guild, ticket.get("channel_id"))
    if channel is None:
        return None
    db = bot.guildsdb
    option = await db.get_ticket_option(ticket["option_id"]) if ticket.get("option_id") else None
    panel = await db.get_ticket_panel(ticket["panel_id"]) if ticket.get("panel_id") else None
    config = await db.get_ticket_config(str(guild.id))
    return guild, channel, option, panel, config


async def run_ticket_timers(bot) -> None:
    db = bot.guildsdb
    if not db or not db.pg:
        return

    async def each(tickets, run):
        for ticket in tickets:
            try:
                context = await _context(bot, ticket)
                if context is None or await run(ticket, *context) is False:
                    _skipped.add(ticket["id"])
            except Exception:
                log.exception("ticket %s timer failed", ticket["id"])
                _skipped.add(ticket["id"])

    async def close_request(ticket, guild, channel, option, panel, config):
        reason = ticket.get("close_request_reason") or "No answer to the close request."
        ok, _ = await perform_auto_close(bot, guild, channel, ticket, option, panel, config, reason)
        return ok

    async def auto_close(ticket, guild, channel, option, panel, config):
        reason = "Closed automatically after inactivity."
        ok, _ = await perform_auto_close(bot, guild, channel, ticket, option, panel, config, reason, kind="autoclose")
        return ok

    async def inactivity(ticket, guild, channel, option, panel, config):
        await send_inactivity_notice(bot, guild, channel, ticket, option, panel)

    async def auto_delete(ticket, guild, channel, option, panel, config):
        return await perform_auto_delete(bot, guild, channel, ticket, panel, config)

    await each(await db.get_tickets_pending_remind_close(_skipped), close_request)
    await each(await db.get_quiet_tickets("autoclose", _skipped), auto_close)
    await each(await db.get_quiet_tickets("inactivity", _skipped), inactivity)
    await each(await db.get_tickets_due_auto_delete(_skipped), auto_delete)
