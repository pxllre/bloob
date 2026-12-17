"""
Ticket event logging.

Every ticket lifecycle action (create, claim, unclaim, close request, rename, move,
close, reopen, delete) is mirrored into a log channel so staff have a paper
trail next to the transcripts.

Destination resolution is deliberately forgiving: if a server only configured a
transcript channel, event logs land there too.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

import discord
from embeds.components import ALLOWED_MENTIONS

from ._variables import _as_datetime

log = logging.getLogger(__name__)

# Action key → (log title, verb used in the summary line)
LOG_ACTIONS: dict[str, str] = {
    "created": "Ticket Created",
    "claimed": "Ticket Claimed",
    "unclaimed": "Ticket Unclaimed",
    "close_requested": "Close Request Sent",
    "close_request_stopped": "Close Request Timer Stopped",
    "kept_open": "Ticket Kept Open",
    "renamed": "Ticket Renamed",
    "moved": "Ticket Moved",
    "closed": "Ticket Closed",
    "auto_closed": "Ticket Closed Automatically",
    "reopened": "Ticket Reopened",
    "deleted": "Ticket Deleted",
    "auto_deleted": "Ticket Deleted Automatically",
    # bleed: the note's text isn't logged
    "note_added": "Note Added",
    "note_removed": "Note Removed",
}


# Action key → its Server Logs event (services/logs.py "tickets")
SERVER_EVENTS = {
    "created": "ticket_open",
    "closed": "ticket_close",
    "reopened": "ticket_reopen",
    "claimed": "ticket_claim",
    "unclaimed": "ticket_unclaim",
    "renamed": "ticket_rename",
    "auto_closed": "ticket_auto_close",
    "note_added": "ticket_note_add",
    "note_removed": "ticket_note_remove",
}


async def server_log(bot, guild, channel, ticket, event: str, title: str, *, actor=None, text: str = "") -> None:
    """Post a ticket event to Server Logs."""
    from services import logs

    where = channel.mention if channel is not None else "deleted channel"
    line = f"**Ticket #{ticket.get('case_id')}** ({where})" + (f" by {actor.mention}" if actor else "")
    members = [actor] if isinstance(actor, discord.Member) else []
    body = f"{line}\n{text}" if text else line
    await logs.post(bot, guild, event, title, body, user_id=actor.id if actor else None, members=members)


def transcript_dest(config: dict[str, Any] | None, panel: dict[str, Any] | None) -> int | None:
    """Where transcripts should be posted."""
    config = config or {}
    panel = panel or {}
    return (
        config.get("transcript_channel_id")
        or panel.get("log_channel_id")
        or config.get("event_log_channel_id")
        or config.get("log_channel_id")
    )


def log_dest(config: dict[str, Any] | None, panel: dict[str, Any] | None) -> int | None:
    """Where ticket event logs should be posted."""
    config = config or {}
    panel = panel or {}
    return (
        panel.get("log_channel_id")  # bleed: each panel's Log Message editor can set its own channel
        or config.get("event_log_channel_id")
        or config.get("transcript_channel_id")
        or config.get("log_channel_id")
    )


def _who(user_id: int | None) -> str:
    return f"<@{user_id}>" if user_id else "N/A"


async def send_ticket_log(
    bot,
    guild: discord.Guild,
    ticket: dict[str, Any],
    action: str,
    *,
    actor: discord.abc.User | None = None,
    channel: discord.abc.GuildChannel | None = None,
    reason: str | None = None,
    config: dict[str, Any] | None = None,
    panel: dict[str, Any] | None = None,
    extra: dict[str, str] | None = None,
    file: discord.File | None = None,
) -> discord.Message | None:
    """Best-effort ticket event log. Never raises."""
    try:
        if config is None:
            config = await bot.guildsdb.get_ticket_config(str(guild.id))
        if panel is None and ticket.get("panel_id"):
            panel = await bot.guildsdb.get_ticket_panel(ticket["panel_id"])

        dest_id = log_dest(config, panel)
        if not dest_id:
            return None

        dest = guild.get_channel_or_thread(dest_id)
        if not dest or not isinstance(dest, (discord.TextChannel, discord.Thread)):
            return None

        me = guild.me
        if me:
            perms = dest.permissions_for(me)
            if not perms.send_messages or not perms.embed_links:
                return None
            if file is not None and not perms.attach_files:
                file = None

        from services import logs

        channel_text = channel.mention if channel else "`deleted-channel`"
        lines = [
            f"**Ticket**: #{ticket.get('case_id')} ({channel_text})",
            f"**Creator**: {_who(ticket.get('creator_id'))}",
        ]
        if actor is not None:
            lines.append(f"**By**: {actor.mention}")
        lines += [f"**{name}**: {value}" for name, value in (extra or {}).items() if value]
        if reason:
            lines.append(f"**Reason**: {logs.clip(reason)}")
        # The Server Logs card: ### icon Title, a line, the details, then User ID and time
        view = logs.card(
            SERVER_EVENTS.get(action, "ticket_open"),
            LOG_ACTIONS.get(action, "Ticket Update"),
            "\n".join(lines),
            discord.ui.File(f"attachment://{file.filename}") if file is not None else None,
            user_id=actor.id if actor else None,
        )
        if file is not None:
            return await dest.send(view=view, allowed_mentions=ALLOWED_MENTIONS, file=file)
        return await dest.send(view=view, allowed_mentions=ALLOWED_MENTIONS)
    except (discord.Forbidden, discord.HTTPException):
        return None
    except Exception as exc:
        print(f"Error sending ticket log ({action}): {exc}")
        return None


# =============================================================================
# Transcripts
# =============================================================================


async def build_transcript(bot, guild: discord.Guild, channel: discord.abc.GuildChannel | None, ticket: dict[str, Any]):
    """Build the plain-text transcript for a ticket. Returns (text, message_count)."""
    import json

    messages = await bot.guildsdb.get_ticket_messages(ticket["id"])

    channel_line = f"#{channel.name} ({channel.id})" if channel else "deleted channel"
    opened_at = _as_datetime(ticket.get("opened_at"))
    opened_text = opened_at.strftime("%Y-%m-%d %H:%M:%S UTC") if opened_at else "Unknown"

    creator = guild.get_member(ticket["creator_id"]) if ticket.get("creator_id") else None

    lines = [
        "Ticket Transcript",
        "=" * 50,
        f"Server: {guild.name} ({guild.id})",
        f"Case ID: #{ticket.get('case_id')}",
        f"Channel: {channel_line}",
        f"Created: {opened_text}",
        f"Creator: {creator.name if creator else 'Unknown'} ({ticket.get('creator_id')})",
    ]

    if ticket.get("claimer_id"):
        claimer = guild.get_member(ticket["claimer_id"])
        lines.append(f"Claimed by: {claimer.name if claimer else 'Unknown'} ({ticket['claimer_id']})")

    if ticket.get("remind_count"):
        lines.append(f"Close requests: {ticket['remind_count']}")

    lines.append("=" * 50)
    transcript = "\n".join(lines) + "\n\n"

    if messages:
        for msg in messages:
            msg_dt = _as_datetime(msg.get("created_at"))
            timestamp = msg_dt.strftime("%Y-%m-%d %H:%M:%S") if msg_dt else "Unknown"
            transcript += f"[{timestamp}] {msg['author_name']} ({msg['author_id']})\n"
            if msg.get("content"):
                transcript += f"{msg['content']}\n"
            if msg.get("attachments"):
                attachments = msg["attachments"]
                if isinstance(attachments, str):
                    try:
                        attachments = json.loads(attachments)
                    except Exception:
                        attachments = []
                if attachments:
                    transcript += f"Attachments: {', '.join(attachments)}\n"
            transcript += "\n"
    else:
        transcript += "(No messages logged)\n"

    return transcript, len(messages)


# The panel's Log Message (bleed) replaces bloob's log embed for these
LOG_MESSAGE_ACTIONS = ("closed", "auto_closed", "deleted", "auto_deleted")


async def _send_log_message(bot, guild, dest, channel, ticket, panel, actor, reason, transcript) -> bool:
    """Post the panel's Log Message in ``dest``. True when it went out."""
    from ._actions import _send_kwargs, _template_context
    from ._common import render_message
    from ._variables import process_template

    if not isinstance(dest, (discord.TextChannel, discord.Thread)) or not dest.permissions_for(guild.me).send_messages:
        return False
    ticket = await bot.guildsdb.get_ticket(ticket["id"]) or ticket
    option = await bot.guildsdb.get_ticket_option(ticket["option_id"]) if ticket.get("option_id") else None
    notes = await bot.guildsdb.get_ticket_notes(ticket["id"])
    context = _template_context(
        guild, actor, channel, ticket, option, panel, reason=reason, transcript=transcript, notes=notes
    )
    kwargs, error = render_message(bot, guild, actor, dest, process_template(panel["log_message"], **context))
    if error:
        log.warning("Ticket log message in %s: %s", guild.id, error)
        return False
    try:
        allowed = discord.AllowedMentions(everyone=False, users=False, roles=bool(panel.get("log_ping_roles")))
        await dest.send(**_send_kwargs(kwargs), allowed_mentions=allowed)
        return True
    except discord.HTTPException:
        return False


def make_transcript_file(transcript: str, case_id: Any) -> discord.File:
    """Wrap transcript text in a discord.File."""
    import io

    stamp = int(datetime.utcnow().timestamp())
    return discord.File(
        io.BytesIO(transcript.encode("utf-8")),
        filename=f"transcript-{case_id}-{stamp}.txt",
    )


async def log_ticket_event(
    bot,
    guild: discord.Guild,
    channel: discord.abc.GuildChannel | None,
    ticket: dict[str, Any],
    action: str,
    *,
    actor: discord.abc.User | None = None,
    reason: str | None = None,
    config: dict[str, Any] | None = None,
    panel: dict[str, Any] | None = None,
    extra: dict[str, str] | None = None,
    with_transcript: bool = False,
    cleanup_messages: bool = False,
) -> None:
    """
    Log a ticket lifecycle event, optionally attaching a transcript.

    When the transcript channel and the log channel are the same, the transcript
    file rides along with the log embed so staff get one message instead of two.
    """
    if action in SERVER_EVENTS:
        why = f"**Reason**: {reason}" if reason else ""
        await server_log(bot, guild, channel, ticket, SERVER_EVENTS[action], LOG_ACTIONS[action], actor=actor, text=why)
    try:
        if config is None:
            config = await bot.guildsdb.get_ticket_config(str(guild.id))
        if panel is None and ticket.get("panel_id"):
            panel = await bot.guildsdb.get_ticket_panel(ticket["panel_id"])

        l_dest = log_dest(config, panel)
        t_dest = transcript_dest(config, panel) if with_transcript else None

        file = None
        message_count = 0
        if with_transcript and (l_dest or t_dest):
            transcript, message_count = await build_transcript(bot, guild, channel, ticket)
            file = make_transcript_file(transcript, ticket.get("case_id"))

        merged_extra = dict(extra or {})
        if with_transcript and file is not None:
            merged_extra["Messages"] = str(message_count)

        sent_transcript = False
        transcript_url = None  # saved, so /ticket transcript id: finds it later
        custom = l_dest and (panel or {}).get("log_message") and action in LOG_MESSAGE_ACTIONS
        if custom:
            # The transcript goes first, so the log message can link it ({ticket.transcript.url})
            transcript_vars = None
            if file is not None:
                t_channel = guild.get_channel_or_thread(t_dest or l_dest)
                try:
                    posted = await t_channel.send(file=file)
                    sent_transcript, transcript_url = True, posted.jump_url
                    url = posted.attachments[0].url if posted.attachments else posted.jump_url
                    transcript_vars = {"url": url, "created_at": posted.created_at}
                except (AttributeError, discord.HTTPException):
                    pass
            dest = guild.get_channel_or_thread(l_dest)
            custom = await _send_log_message(bot, guild, dest, channel, ticket, panel, actor, reason, transcript_vars)
            if sent_transcript:
                file = None
        if l_dest and not custom:
            attach = file if (file is not None and t_dest == l_dest) else None
            sent = await send_ticket_log(
                bot,
                guild,
                ticket,
                action,
                actor=actor,
                channel=channel,
                reason=reason,
                config=config,
                panel=panel,
                extra=merged_extra,
                file=attach,
            )
            if attach is not None and sent is not None and sent.attachments:
                sent_transcript, transcript_url = True, sent.jump_url

        # Transcript channel is separate from the log channel - send it there too.
        if file is not None and t_dest and not sent_transcript:
            dest = guild.get_channel_or_thread(t_dest)
            if dest is not None:
                try:
                    transcript_url = (await dest.send(file=file)).jump_url
                    sent_transcript = True
                except (discord.Forbidden, discord.HTTPException):
                    pass

        if with_transcript and sent_transcript:
            link = f"[Jump to Transcript]({transcript_url})" if transcript_url else ""
            await server_log(bot, guild, channel, ticket, "ticket_transcript", "Transcript Saved", text=link)
            try:
                await bot.guildsdb.create_transcript(ticket["id"], str(guild.id), ticket["case_id"], url=transcript_url)
            except Exception:
                log.exception("log_ticket_event failed")
            if cleanup_messages:
                try:
                    await bot.guildsdb.delete_ticket_messages(ticket["id"])
                except Exception:
                    log.exception("log_ticket_event failed")
    except Exception as exc:
        print(f"Error logging ticket event ({action}): {exc}")
