"""The dashboard's Tickets page (tools/dashboard/server/tickets.ts): actions that need the running bot.

Validates channel permissions for transcripts/logs, sends/resends ticket panels, previews ticket message
scripts in DM, runs live ticket lifecycle actions (claim/unclaim/close/reopen/delete/closerequest/rename/
move/transcript), manages explicit allow/deny access and trainee overrides, and adds/removes staff notes
with event logging. The dashboard checks Manage Server first; every ticket action also runs the bot's
own permission_flags checks as the logged-in member.
"""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import discord
from commands.server.ticket._actions import (
    close_request_controls,
    closed_controls,
    perform_claim,
    perform_close,
    perform_close_request,
    perform_delete,
    perform_move,
    perform_rename,
    perform_reopen,
    perform_unclaim,
    permission_flags,
    ticket_controls,
)
from commands.server.ticket._common import (
    normalize_ticket_for_template,
    panel_items,
    render_message,
    send_panel,
)
from commands.server.ticket._constants import (
    CLOSE_REQUEST_MIN_SECONDS,
    DEFAULT_AUTOCLOSE_MESSAGE,
    DEFAULT_AUTODELETE_MESSAGE,
    DEFAULT_CLAIM_MESSAGE,
    DEFAULT_CLOSE_MESSAGE,
    DEFAULT_CLOSE_REQUEST_MESSAGE,
    DEFAULT_GREETING_MESSAGE,
    DEFAULT_INACTIVITY_MESSAGE,
    DEFAULT_MOVE_MESSAGE,
    DEFAULT_PANEL_MESSAGE,
    DEFAULT_REOPEN_MESSAGE,
    DEFAULT_REQUIRE_ROLES_MESSAGE,
    TIMER_MAX_SECONDS,
)
from commands.server.ticket._logging import (
    build_transcript,
    log_ticket_event,
    make_transcript_file,
    server_log,
    transcript_dest,
)
from commands.server.ticket._staff import NOTE_LENGTH, NOTE_LIMIT, can_view_notes
from commands.server.ticket._variables import process_template
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from embeds.embed import getcolor_for_guild
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from services.music_web import _plain

from ..deps import get_bot, verify_token

router = APIRouter(prefix="/internal/tickets", dependencies=[Depends(verify_token)])

TRAINEE_PERMS = ("speak", "claim", "close")

DEFAULT_MESSAGES: dict[str, str] = {
    "panel": DEFAULT_PANEL_MESSAGE,
    "log": "{embed}$v{title: Ticket #{ticket.case} Closed}$v{description: Closed by {ticket.closer.mention}\nReason: {ticket.reason.closed}\nTranscript: {ticket.transcript.url}}",
    "panel_autodelete": DEFAULT_AUTODELETE_MESSAGE,
    "greeting": DEFAULT_GREETING_MESSAGE,
    "greeting_dm": DEFAULT_GREETING_MESSAGE,
    "claim": DEFAULT_CLAIM_MESSAGE,
    "move": DEFAULT_MOVE_MESSAGE,
    "close": DEFAULT_CLOSE_MESSAGE,
    "close_dm": DEFAULT_CLOSE_MESSAGE,
    "closerequest": DEFAULT_CLOSE_REQUEST_MESSAGE,
    "reopen": DEFAULT_REOPEN_MESSAGE,
    "reopen_dm": DEFAULT_REOPEN_MESSAGE,
    "autoclose": DEFAULT_AUTOCLOSE_MESSAGE,
    "autodelete": DEFAULT_AUTODELETE_MESSAGE,
    "inactivity": DEFAULT_INACTIVITY_MESSAGE,
    "reqroles": DEFAULT_REQUIRE_ROLES_MESSAGE,
    "profile_claim": DEFAULT_CLAIM_MESSAGE,
}


def _clean(text: str, guild: discord.Guild) -> str:
    """Turn a bot markdown/mention message into plain text for dashboard toasts."""
    return re.sub(r"\s+", " ", _plain(text, guild)).strip()


async def run(bot, coro) -> dict:
    return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, bot.loop))


def _staffish(flags: dict[str, bool]) -> bool:
    return flags["admin"] or flags["support"] or flags["staff"]


async def _resolve_member(guild: discord.Guild, user_id: int) -> discord.Member | None:
    member = guild.get_member(user_id)
    if member is not None:
        return member
    try:
        return await guild.fetch_member(user_id)
    except discord.HTTPException:
        return None


# =============================================================================
# Config channels (transcript / logs)
# =============================================================================


async def set_config_channel(bot, guild_id: int, kind: str, channel_id: int | None) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}
    if kind not in ("transcript", "logs"):
        return {"error": "Unknown channel setting."}

    col = "transcript_channel_id" if kind == "transcript" else "event_log_channel_id"
    if channel_id is None:
        await bot.guildsdb.update_ticket_config(str(guild.id), **{col: None})
        return {"ok": True, "channelId": None}

    if kind == "transcript":
        channel = guild.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            return {"error": "The transcript channel must be a text or announcement channel."}
        perms = channel.permissions_for(guild.me)
        if not (perms.send_messages and perms.attach_files):
            return {"error": f"bloob needs Send Messages and Attach Files in #{channel.name}."}
    else:
        channel = guild.get_channel_or_thread(channel_id)
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            return {"error": "The logs channel must be a text channel or thread."}
        perms = channel.permissions_for(guild.me)
        if not (perms.send_messages and perms.embed_links):
            return {"error": f"bloob needs Send Messages and Embed Links in #{channel.name}."}

    await bot.guildsdb.update_ticket_config(str(guild.id), **{col: channel.id})
    return {"ok": True, "channelId": str(channel.id), "channel": channel.name}


# =============================================================================
# Send / resend panel
# =============================================================================


async def send_panel_action(bot, guild_id: int, panel_id: int, actor_id: int, channel_id: int) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}
    panel = await bot.guildsdb.get_ticket_panel(panel_id)
    if not panel or int(panel["guild_id"]) != guild.id:
        return {"error": "That panel wasn't found."}
    channel = guild.get_channel(channel_id)
    if not isinstance(channel, discord.TextChannel):
        return {"error": "Panels can only be posted in a text or announcement channel."}
    actor = await _resolve_member(guild, actor_id) or guild.me
    message, error = await send_panel(bot, guild, actor, panel, channel)
    if error:
        return {"error": _clean(error, guild)}
    return {
        "ok": True,
        "channelId": str(channel.id),
        "messageId": str(message.id),
        "channel": channel.name,
        "jumpUrl": message.jump_url,
    }


# =============================================================================
# Script preview in DM
# =============================================================================


async def preview_message(
    bot,
    guild_id: int,
    user_id: int,
    kind: str,
    message: str | None,
    panel_id: int | None = None,
    option_id: int | None = None,
) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}
    if kind not in DEFAULT_MESSAGES:
        return {"error": "Unknown message type."}

    text = (message or "").strip() or DEFAULT_MESSAGES[kind]
    if len(text) > 4000:
        return {"error": "Messages can be up to 4,000 characters."}

    user = guild.get_member(user_id) or bot.get_user(user_id)
    if user is None:
        try:
            user = await bot.fetch_user(user_id)
        except discord.HTTPException:
            return {"error": "bloob couldn't find your Discord account."}

    panel = await bot.guildsdb.get_ticket_panel(panel_id) if panel_id else None
    if panel and int(panel["guild_id"]) != guild.id:
        panel = None
    option = await bot.guildsdb.get_ticket_option(option_id) if option_id else None
    if option and int(option["guild_id"]) != guild.id:
        option = None
    if option and not panel and option.get("panel_id"):
        panel = await bot.guildsdb.get_ticket_panel(option["panel_id"])

    now = datetime.now(UTC)
    sample_panel = panel or {
        "id": 0,
        "name": "Support",
        "mode": "button",
        "case_padding": 4,
        "maximum_open": 5,
        "claims_enabled": True,
    }
    sample_option = option or {
        "id": 0,
        "label": "General Support",
        "emoji": "🎫",
        "style": "secondary",
        "auto_close_after": 86400,
        "auto_delete_after_close": 86400,
        "inactivity_time": 43200,
    }

    # Build sample form data if option has a form attached
    sample_form_data: dict[str, Any] = {}
    sample_form_meta: dict[str, Any] = {}
    if sample_option.get("form_id"):
        form = await bot.guildsdb.get_ticket_form(sample_option["form_id"])
        fields = await bot.guildsdb.get_form_fields(sample_option["form_id"]) if form else []
        if form:
            meta_fields: dict[str, Any] = {}
            for field in fields:
                key = field["field_key"]
                sample_val = "Sample answer"
                if field.get("field_type") == "checkbox":
                    sample_val = "Yes"
                sample_form_data[key] = sample_val
                meta_fields[key] = {
                    "label": field["label"],
                    "type": field.get("field_type") or "short",
                    "required": bool(field.get("required", True)),
                    "raw": sample_val,
                }
            sample_form_meta = {
                "id": form["id"],
                "name": form["name"],
                "title": form.get("title") or form["name"],
                "submitted_at": now.isoformat(),
                "fields": meta_fields,
            }

    sample_ticket = {
        "id": 0,
        "case_id": 42,
        "status": "closed" if kind in ("close", "close_dm", "autodelete", "panel_autodelete", "log") else "open",
        "creator_id": user.id,
        "claimer_id": user.id,
        "closer_id": user.id,
        "reopener_id": user.id,
        "deleter_id": user.id,
        "reminder_staff_id": user.id,
        "opened_at": now - timedelta(hours=2),
        "claimed_at": now - timedelta(hours=1, minutes=30),
        "closed_at": now,
        "reopened_at": now,
        "deleted_at": now,
        "last_author_message_at": now - timedelta(minutes=15),
        "last_inactivity_notice_at": now - timedelta(minutes=5),
        "auto_delete_at": now + timedelta(days=1),
        "remind_close_at": now + timedelta(hours=12),
        "claim_reason": "Taking this ticket",
        "migrate_reason": "Escalated to billing",
        "close_reason": "Issue resolved",
        "reopen_reason": "Follow-up needed",
        "delete_reason": "Completed",
        "close_request_reason": "All questions answered",
        "closed_automatically": kind == "autoclose",
        "form_data": sample_form_data or None,
        "form_meta": sample_form_meta or None,
    }
    sample_transcript = {
        "url": "https://discord.com/channels/0/0/0",
        "created_at": now,
    }
    sample_notes = (
        [{"author_id": user.id, "content": "Sample staff note for preview", "created_at": now}]
        if kind == "log"
        else None
    )

    # Determine preview items (buttons/dropdown) so {controls} renders accurately
    preview_items: list[discord.ui.Item] = []
    if kind == "panel" and panel:
        opts = await bot.guildsdb.get_ticket_options(panel["id"], active_only=True)
        if opts:
            preview_items = panel_items(panel, opts)
    elif kind in ("greeting", "reopen"):
        preview_items = ticket_controls(sample_option, sample_panel, 0)
    elif kind in ("close", "autoclose"):
        preview_items = closed_controls(sample_option, 0)
    elif kind == "closerequest":
        preview_items = close_request_controls(sample_option, 0)

    # Disable buttons in preview so clicking them in DM doesn't trigger ticket actions
    for item in preview_items:
        item.disabled = True

    rendered_text = process_template(
        text,
        guild=guild,
        user=user,
        staff=user,
        claimer=user,
        closer=user,
        reopener=user,
        deleter=user,
        channel=guild.system_channel,
        ticket=normalize_ticket_for_template(sample_ticket),
        option=sample_option,
        panel=sample_panel,
        form_data=sample_form_data or None,
        form_meta=sample_form_meta or None,
        transcript=sample_transcript,
        notes=sample_notes,
        reason="Sample reason",
    )

    kwargs, error = render_message(bot, guild, user, guild.system_channel, rendered_text, preview_items)
    if error:
        return {"error": _clean(error, guild)}

    send_kwargs = {k: v for k, v in kwargs.items() if v is not None}
    try:
        await user.send(**send_kwargs, allowed_mentions=discord.AllowedMentions.none())
    except discord.Forbidden:
        return {"error": "bloob couldn't DM you. Check your server privacy settings and try again."}
    except discord.HTTPException as exc:
        return {"error": f"Discord refused the preview: {exc.text or exc}"}
    return {"ok": True}


# =============================================================================
# Ticket lifecycle actions (claim, unclaim, close, reopen, delete, closerequest, rename, move, transcript)
# =============================================================================


async def _load_ticket_ctx(bot, guild_id: int, ticket_id: int, actor_id: int):
    guild = bot.get_guild(guild_id)
    if guild is None:
        return None, "bloob isn't in this server anymore."
    ticket = await bot.guildsdb.get_ticket(ticket_id)
    if not ticket or int(ticket["guild_id"]) != guild.id:
        return None, "Ticket not found."
    actor = await _resolve_member(guild, actor_id)
    if actor is None:
        return None, "bloob couldn't find you in this server."
    option = await bot.guildsdb.get_ticket_option(ticket["option_id"]) if ticket.get("option_id") else None
    panel = await bot.guildsdb.get_ticket_panel(ticket["panel_id"]) if ticket.get("panel_id") else None
    config = await bot.guildsdb.get_ticket_config(str(guild.id))
    channel = guild.get_channel(int(ticket["channel_id"])) if ticket.get("channel_id") else None
    return (guild, actor, channel, ticket, option, panel, config), None


async def ticket_action(
    bot,
    guild_id: int,
    ticket_id: int,
    actor_id: int,
    action: str,
    payload: dict[str, Any],
) -> dict:
    loaded, err = await _load_ticket_ctx(bot, guild_id, ticket_id, actor_id)
    if err or loaded is None:
        return {"error": err or "Ticket not found."}
    guild, actor, channel, ticket, option, panel, config = loaded

    if action == "transcript":
        flags = await permission_flags(bot, guild, actor, ticket, option, config)
        if not (_staffish(flags) or flags["claimer"] or flags["creator"]):
            return {"error": "You don't have permission to make a transcript of this ticket."}
        if channel is None:
            saved = await bot.guildsdb.get_transcript(ticket["id"])
            if not saved or not saved.get("url"):
                return {"error": f"There's no saved transcript for ticket #{ticket['case_id']}."}
            return {"ok": True, "url": saved["url"], "saved": True}

        dest_id = transcript_dest(config, panel)
        dest_channel = guild.get_channel(dest_id) if dest_id else channel
        if dest_channel is None:
            dest_channel = channel
        try:
            transcript, message_count = await build_transcript(bot, guild, channel, ticket)
            file = make_transcript_file(transcript, ticket["case_id"])
            creator = guild.get_member(ticket["creator_id"]) if ticket.get("creator_id") else None
            embed_color = await getcolor_for_guild(bot, guild.id)
            status = "Deleted" if ticket.get("status") == "deleted" else "Closed"
            embed = discord.Embed(
                title=f"Ticket #{ticket['case_id']} {status}",
                color=embed_color,
                timestamp=datetime.now(UTC),
            )
            embed.add_field(
                name="Creator",
                value=f"{creator.mention if creator else 'Unknown'} (`{ticket['creator_id']}`)",
                inline=True,
            )
            embed.add_field(name="Channel", value=f"#{channel.name}", inline=True)
            embed.add_field(name="Messages", value=str(message_count), inline=True)
            sent = await dest_channel.send(
                view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
                allowed_mentions=ALLOWED_MENTIONS,
                file=file,
            )
            await bot.guildsdb.create_transcript(ticket["id"], str(guild.id), ticket["case_id"], url=sent.jump_url)
            return {"ok": True, "url": sent.jump_url, "channel": dest_channel.name}
        except discord.Forbidden:
            return {"error": f"bloob needs Send Messages and Attach Files in #{dest_channel.name}."}
        except discord.HTTPException as exc:
            return {"error": f"Discord refused the transcript: {exc.text or exc}"}

    if channel is None:
        return {"error": "This ticket's Discord channel no longer exists."}

    reason = (payload.get("reason") or "").strip() or None

    if action == "claim":
        ok, error = await perform_claim(bot, guild, channel, actor, ticket, option, config, reason=reason, panel=panel)
        return {"ok": True} if ok else {"error": _clean(error or "Couldn't claim ticket.", guild)}

    if action == "unclaim":
        ok, error = await perform_unclaim(bot, guild, channel, actor, ticket, option, config)
        return {"ok": True} if ok else {"error": _clean(error or "Couldn't unclaim ticket.", guild)}

    if action == "close":
        ok, error = await perform_close(bot, guild, channel, actor, ticket, option, panel, config, reason)
        return {"ok": True} if ok else {"error": _clean(error or "Couldn't close ticket.", guild)}

    if action == "reopen":
        ok, error = await perform_reopen(bot, guild, channel, actor, ticket, option, panel, config, reason=reason)
        return {"ok": True} if ok else {"error": _clean(error or "Couldn't reopen ticket.", guild)}

    if action == "delete":
        ok, error, delete_at = await perform_delete(bot, guild, channel, actor, ticket, option, panel, config, reason)
        if not ok:
            return {"error": _clean(error or "Couldn't delete ticket.", guild)}
        return {"ok": True, "deleteAt": delete_at.isoformat() if delete_at else None}

    if action == "closerequest":
        raw_seconds = payload.get("seconds")
        seconds: int | None = None
        if raw_seconds is not None and raw_seconds != "":
            try:
                seconds = int(raw_seconds)
            except (TypeError, ValueError):
                return {"error": "Time must be between 10m and 30d."}
            if not CLOSE_REQUEST_MIN_SECONDS <= seconds <= TIMER_MAX_SECONDS:
                return {"error": "Time must be between 10m and 30d."}
        ok, error, closes_at = await perform_close_request(
            bot, guild, channel, actor, ticket, option, panel, config, seconds, reason
        )
        if not ok:
            return {"error": _clean(error or "Couldn't send close request.", guild)}
        return {"ok": True, "closesAt": closes_at.isoformat() if closes_at else None}

    if action == "rename":
        raw_name = (payload.get("name") or "").strip()
        if not raw_name:
            return {"error": "Enter a new channel name."}
        creator = guild.get_member(ticket["creator_id"])
        new_name = process_template(
            raw_name,
            guild=guild,
            user=creator or actor,
            channel=channel,
            ticket=normalize_ticket_for_template(ticket),
            option=option or {},
            panel=panel or {},
        )
        ok, error = await perform_rename(bot, guild, channel, actor, ticket, option, config, new_name)
        if not ok:
            return {"error": _clean(error or "Couldn't rename ticket.", guild)}
        return {"ok": True, "name": new_name.strip()[:100]}

    if action == "move":
        raw_opt = payload.get("optionId")
        try:
            opt_id = int(raw_opt)
        except (TypeError, ValueError):
            return {"error": "Pick a target option."}
        new_option = await bot.guildsdb.get_ticket_option(opt_id)
        if not new_option or int(new_option["guild_id"]) != guild.id or not new_option.get("active", True):
            return {"error": "That target option wasn't found or isn't active."}
        if option and int(new_option["id"]) == int(option["id"]):
            return {"error": "This ticket is already on that option."}
        ok, error = await perform_move(bot, guild, channel, actor, ticket, option, new_option, panel, config, reason)
        if not ok:
            return {"error": _clean(error or "Couldn't move ticket.", guild)}
        return {"ok": True, "optionLabel": new_option["label"]}

    return {"error": "Unknown ticket action."}


# =============================================================================
# Explicit Access (allow / deny)
# =============================================================================


async def ticket_access_action(
    bot,
    guild_id: int,
    ticket_id: int,
    actor_id: int,
    action: str,
    target_id: int,
    target_type: str,
) -> dict:
    loaded, err = await _load_ticket_ctx(bot, guild_id, ticket_id, actor_id)
    if err or loaded is None:
        return {"error": err or "Ticket not found."}
    guild, actor, channel, ticket, option, _, config = loaded
    if channel is None:
        return {"error": "This ticket's Discord channel no longer exists."}

    flags = await permission_flags(bot, guild, actor, ticket, option, config)
    if not (_staffish(flags) or flags["claimer"]):
        return {"error": "You don't have permission to change who can see this ticket."}

    if target_type == "role":
        target = guild.get_role(target_id)
    elif target_type == "user":
        target = await _resolve_member(guild, target_id)
    else:
        return {"error": "Invalid target type."}

    if target is None:
        return {"error": "bloob couldn't find that member or role in this server."}

    if action == "allow":
        overwrite = channel.overwrites_for(target)
        overwrite.update(view_channel=True, send_messages=True, read_message_history=True)
        try:
            await channel.set_permissions(target, overwrite=overwrite, reason=f"Ticket allow by {actor}")
        except discord.Forbidden:
            return {"error": f"bloob needs Manage Channels and Manage Roles in #{channel.name}."}
        await bot.guildsdb.add_ticket_access(ticket["id"], target.id, target_type, actor.id)
        await server_log(
            bot,
            guild,
            channel,
            ticket,
            "ticket_member_add",
            "Member Added",
            actor=actor,
            text=f"**Added**: {target.mention}",
        )
        return {"ok": True}

    if action == "deny":
        if target.id in (ticket.get("creator_id"), guild.me.id):
            return {"error": "The ticket creator and bloob can't be removed from the ticket."}
        try:
            await channel.set_permissions(target, overwrite=None, reason=f"Ticket deny by {actor}")
            overwrite = channel.overwrites_for(target)
            overwrite.view_channel = False
            await channel.set_permissions(target, overwrite=overwrite, reason=f"Ticket deny by {actor}")
        except discord.Forbidden:
            return {"error": f"bloob needs Manage Channels and Manage Roles in #{channel.name}."}
        await bot.guildsdb.remove_ticket_access(ticket["id"], target.id, target_type)
        await server_log(
            bot,
            guild,
            channel,
            ticket,
            "ticket_member_remove",
            "Member Removed",
            actor=actor,
            text=f"**Removed**: {target.mention}",
        )
        return {"ok": True}

    return {"error": "Unknown access action."}


# =============================================================================
# Trainee overrides (grant / revoke)
# =============================================================================


async def ticket_trainee_action(
    bot,
    guild_id: int,
    ticket_id: int,
    actor_id: int,
    action: str,
    target_id: int,
    target_type: str,
    permissions: str,
) -> dict:
    loaded, err = await _load_ticket_ctx(bot, guild_id, ticket_id, actor_id)
    if err or loaded is None:
        return {"error": err or "Ticket not found."}
    guild, actor, channel, ticket, option, _, config = loaded
    if channel is None:
        return {"error": "This ticket's Discord channel no longer exists."}

    flags = await permission_flags(bot, guild, actor, ticket, option, config)
    if not _staffish(flags):
        return {"error": "Only support staff or administrators can manage trainee overrides."}

    if permissions not in ("all", "speak", "claim", "close"):
        return {"error": "Invalid permission choice."}

    if target_type == "role":
        target = guild.get_role(target_id)
    elif target_type == "user":
        target = await _resolve_member(guild, target_id)
    else:
        return {"error": "Invalid target type."}

    if target is None:
        return {"error": "bloob couldn't find that member or role in this server."}

    entries = await bot.guildsdb.get_ticket_trainee_overrides(ticket["id"])
    existing = next((e for e in entries if e["target_id"] == target.id and e["target_type"] == target_type), None)

    if action == "grant":
        perms = {p: bool(existing and existing.get(f"can_{p}")) for p in TRAINEE_PERMS}
        for p in TRAINEE_PERMS if permissions == "all" else (permissions,):
            perms[p] = True
        await bot.guildsdb.upsert_ticket_trainee_override(
            ticket["id"],
            target.id,
            target_type,
            actor.id,
            can_speak=perms["speak"],
            can_claim=perms["claim"],
            can_close=perms["close"],
        )
        overwrite = channel.overwrites_for(target)
        overwrite.update(view_channel=True, read_message_history=True)
        if perms["speak"]:
            overwrite.send_messages = True
        try:
            await channel.set_permissions(target, overwrite=overwrite, reason=f"Trainee grant by {actor}")
        except discord.Forbidden:
            return {"error": f"bloob needs Manage Channels and Manage Roles in #{channel.name}."}
        return {"ok": True, "perms": perms}

    if action == "revoke":
        if not existing:
            return {"error": "That member or role doesn't have any trainee overrides on this ticket."}
        perms = {p: bool(existing.get(f"can_{p}")) for p in TRAINEE_PERMS}
        for p in TRAINEE_PERMS if permissions == "all" else (permissions,):
            perms[p] = False
        allowed = any(
            e["target_id"] == target.id and e["target_type"] == target_type
            for e in await bot.guildsdb.get_ticket_access(ticket["id"])
        )
        try:
            if any(perms.values()):
                await bot.guildsdb.upsert_ticket_trainee_override(
                    ticket["id"],
                    target.id,
                    target_type,
                    actor.id,
                    can_speak=perms["speak"],
                    can_claim=perms["claim"],
                    can_close=perms["close"],
                )
                if not perms["speak"] and not allowed:
                    overwrite = channel.overwrites_for(target)
                    overwrite.send_messages = None
                    await channel.set_permissions(target, overwrite=overwrite)
            else:
                await bot.guildsdb.remove_ticket_trainee_override(ticket["id"], target.id, target_type)
                if not allowed:
                    await channel.set_permissions(target, overwrite=None, reason=f"Trainee revoke by {actor}")
        except discord.Forbidden:
            return {"error": f"bloob needs Manage Channels and Manage Roles in #{channel.name}."}
        return {"ok": True, "perms": perms}

    return {"error": "Unknown trainee action."}


# =============================================================================
# Staff notes (add / remove, with event logging)
# =============================================================================


async def ticket_notes_action(
    bot,
    guild_id: int,
    ticket_id: int,
    actor_id: int,
    action: str,
    content: str | None = None,
    note_id: int | None = None,
) -> dict:
    loaded, err = await _load_ticket_ctx(bot, guild_id, ticket_id, actor_id)
    if err or loaded is None:
        return {"error": err or "Ticket not found."}
    guild, actor, channel, ticket, option, panel, config = loaded

    flags = await permission_flags(bot, guild, actor, ticket, option, config)
    if not can_view_notes(flags):
        return {"error": "You don't have permission to manage notes on this ticket."}

    if action == "add":
        clean = (content or "").strip()
        if not clean:
            return {"error": "Write a note first."}
        if len(clean) > NOTE_LENGTH:
            return {"error": f"Notes can be up to {NOTE_LENGTH:,} characters."}
        added = await bot.guildsdb.add_ticket_note(ticket["id"], actor.id, clean)
        if added is None:
            return {"error": f"A ticket can have up to {NOTE_LIMIT} notes."}
        await log_ticket_event(bot, guild, channel, ticket, "note_added", actor=actor, config=config, panel=panel)
        return {"ok": True, "id": added}

    if action == "remove":
        if note_id is None:
            return {"error": "Missing note ID."}
        notes = await bot.guildsdb.get_ticket_notes(ticket["id"])
        target_note = next((n for n in notes if int(n["id"]) == note_id), None)
        if not target_note:
            return {"error": "Note not found."}
        if not flags["admin"] and int(target_note["author_id"]) != actor.id:
            return {"error": "You can only remove notes you wrote."}
        removed = await bot.guildsdb.remove_ticket_note(ticket["id"], note_id)
        if removed:
            await log_ticket_event(bot, guild, channel, ticket, "note_removed", actor=actor, config=config, panel=panel)
        return {"ok": True}

    return {"error": "Unknown note action."}


# =============================================================================
# FastAPI HTTP Handlers
# =============================================================================


@router.post("/{guild_id}/config/channel")
async def handle_config_channel(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        kind = str(data.get("kind") or "")
        raw = data.get("channel")
        channel_id = int(raw) if raw is not None and raw != "" else None
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, set_config_channel(bot, guild_id, kind, channel_id))
    return out if out.get("ok") else JSONResponse(out, status_code=409)


@router.post("/{guild_id}/panels/{panel_id}/send")
async def handle_send_panel(guild_id: int, panel_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        actor = int(data["user"])
        channel_id = int(data["channel"])
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, send_panel_action(bot, guild_id, panel_id, actor, channel_id))
    return out if out.get("ok") else JSONResponse(out, status_code=409)


@router.post("/{guild_id}/preview")
async def handle_preview(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        user = int(data["user"])
        kind = str(data.get("kind") or "")
        message = data.get("message")
        if message is not None and not isinstance(message, str):
            raise ValueError("bad message")
        panel_id = int(data["panelId"]) if data.get("panelId") not in (None, "") else None
        option_id = int(data["optionId"]) if data.get("optionId") not in (None, "") else None
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, preview_message(bot, guild_id, user, kind, message, panel_id, option_id))
    return out if out.get("ok") else JSONResponse(out, status_code=409)


@router.post("/{guild_id}/tickets/{ticket_id}/action")
async def handle_ticket_action(guild_id: int, ticket_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        actor = int(data["user"])
        action = str(data.get("action") or "")
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, ticket_action(bot, guild_id, ticket_id, actor, action, data))
    return out if out.get("ok") else JSONResponse(out, status_code=409)


@router.post("/{guild_id}/tickets/{ticket_id}/access")
async def handle_ticket_access(guild_id: int, ticket_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        actor = int(data["user"])
        action = str(data.get("action") or "")
        target_id = int(data["targetId"])
        target_type = str(data.get("targetType") or "")
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, ticket_access_action(bot, guild_id, ticket_id, actor, action, target_id, target_type))
    return out if out.get("ok") else JSONResponse(out, status_code=409)


@router.post("/{guild_id}/tickets/{ticket_id}/trainee")
async def handle_ticket_trainee(guild_id: int, ticket_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        actor = int(data["user"])
        action = str(data.get("action") or "")
        target_id = int(data["targetId"])
        target_type = str(data.get("targetType") or "")
        permissions = str(data.get("permissions") or "all")
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(
        bot, ticket_trainee_action(bot, guild_id, ticket_id, actor, action, target_id, target_type, permissions)
    )
    return out if out.get("ok") else JSONResponse(out, status_code=409)


@router.post("/{guild_id}/tickets/{ticket_id}/notes")
async def handle_ticket_notes(guild_id: int, ticket_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        actor = int(data["user"])
        action = str(data.get("action") or "")
        content = data.get("content")
        note_id = int(data["noteId"]) if data.get("noteId") not in (None, "") else None
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, ticket_notes_action(bot, guild_id, ticket_id, actor, action, content, note_id))
    return out if out.get("ok") else JSONResponse(out, status_code=409)
