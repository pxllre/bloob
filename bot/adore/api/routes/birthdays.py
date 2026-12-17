"""The dashboard's Birthdays page (tools/dashboard/server/birthdays.ts): actions that need the running bot.

Provides guild channel/role permission metadata, sets/clears the birthday announcement channel (checks Send Messages
and disables celebrations when cleared), sets/clears the 24-hour birthday role (checks Manage Roles, hierarchy,
managed roles, and dangerous permissions), revokes active birthday role grants early, sends DM previews and channel
tests, and emits `settings_birthday` log cards matching `/birthday menu`. The website checks Manage Server first.
"""

from __future__ import annotations

import asyncio
from calendar import monthrange
from datetime import date, datetime
from types import SimpleNamespace
from typing import Any

import discord
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from handlers.parser import parse_message_flags
from services.birthday import DEFAULT_GUILD_MESSAGE
from utils.birthday_vars import apply_birthday_variables

from ..deps import get_bot, verify_token

router = APIRouter(prefix="/internal/birthdays", dependencies=[Depends(verify_token)])


async def run(bot, coro) -> dict:
    return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, bot.loop))


async def _member_of(guild: discord.Guild, user_id: int) -> discord.Member | None:
    member = guild.get_member(user_id)
    if member is None:
        try:
            member = await guild.fetch_member(user_id)
        except discord.HTTPException:
            return None
    return member


def _coerce_birthday(raw: Any) -> date | None:
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    if isinstance(raw, str):
        try:
            return date.fromisoformat(raw[:10])
        except (ValueError, TypeError):
            return None
    return None


async def _preview_birthday(bot, user_id: int) -> date:
    data = await bot.usersdb.get(str(user_id)) if getattr(bot, "usersdb", None) else None
    bday = _coerce_birthday(data.get("birthday") if data else None)
    if bday is not None:
        return bday
    today = discord.utils.utcnow().date()
    actual_day = min(today.day, monthrange(2000, today.month)[1])
    return date(2000, today.month, actual_day)


async def _emit_settings_log(bot, guild: discord.Guild, actor_id: int | None, lines: list[str]) -> None:
    """Post a `settings_birthday` log card matching `BirthdayPanel._log_change`."""
    if not lines or actor_id is None or getattr(bot, "webhooks", None) is None:
        return
    try:
        from services import logs

        view = logs.card(
            "settings_birthday",
            "Birthdays Settings Changed",
            f"<@{actor_id}> changed the **Birthdays** settings (via dashboard)",
            "\n".join(lines),
            user_id=actor_id,
        )
        await logs.emit(bot, guild, "settings_birthday", view)
    except Exception:
        pass


async def guild_meta(bot, guild_id: int) -> dict:
    """Return channels (with bot Send/Embed perms), roles (with assignability), and Manage Roles status."""
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}

    me = guild.me
    can_manage_roles = bool(me and me.guild_permissions.manage_roles)
    me_top = me.top_role if me else None
    perms_handler = getattr(bot, "perms", None)

    text_channels = sorted(
        getattr(guild, "text_channels", ()),
        key=lambda c: (c.category.position if getattr(c, "category", None) else -1, c.position),
    )
    threads = sorted(
        (
            t
            for t in getattr(guild, "threads", ())
            if not getattr(t, "archived", False) and getattr(t, "type", None) == discord.ChannelType.public_thread
        ),
        key=lambda t: t.id,
        reverse=True,
    )[:50]

    channels = []
    for ch in (*text_channels, *threads):
        can_send, can_embed = bot.find.message_channel_perms(ch, me) if me else (False, False)
        channels.append(
            {
                "id": str(ch.id),
                "name": ch.name,
                "thread": isinstance(ch, discord.Thread) or getattr(ch, "is_thread", False),
                "canSend": bool(can_send),
                "canEmbed": bool(can_embed),
            }
        )

    roles = []
    for r in sorted(getattr(guild, "roles", ()), key=lambda x: x.position, reverse=True):
        if r.is_default() or r.managed:
            continue
        reason = None
        dangerous_perms: list[str] = []
        if me_top is not None and r >= me_top:
            reason = "too_high"
        elif perms_handler is not None:
            dangerous_perms = list(perms_handler.has_dangerous_perms(r) or [])
            if dangerous_perms:
                reason = "dangerous"
        colour = getattr(r, "colour", None)
        color_val = colour.value if colour is not None else getattr(r, "color", 0)
        if hasattr(color_val, "value"):
            color_val = color_val.value
        roles.append(
            {
                "id": str(r.id),
                "name": r.name,
                "color": int(color_val or 0),
                "assignable": reason is None,
                "reason": reason,
                "dangerousPerms": [p.replace("_", " ") for p in dangerous_perms],
            }
        )

    return {
        "ok": True,
        "canManageRoles": can_manage_roles,
        "channels": channels,
        "roles": roles,
    }


async def set_channel(bot, guild_id: int, channel_id: int | None, actor_id: int | None = None) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}

    config = await bot.guildsdb.get_birthday_config(str(guild.id)) or {}
    old_ch = config.get("channel_id")

    if channel_id is None:
        was_enabled = bool(config.get("enabled"))
        await bot.guildsdb.set_birthday_channel(str(guild.id), None)
        if was_enabled:
            await bot.guildsdb.set_birthday_enabled(str(guild.id), False)
        lines: list[str] = []
        if old_ch:
            lines.append(f"**Channel:** <#{old_ch}> → Not set")
        if was_enabled:
            lines.append("**Enabled:** On → Off")
        await _emit_settings_log(bot, guild, actor_id, lines)
        return {"ok": True, "channelId": None, "disabled": was_enabled}

    channel = await bot.find.resolve_message_channel(guild, channel_id)
    if channel is None:
        return {"error": "bloob can't find that channel anymore."}
    can_send, can_embed = bot.find.message_channel_perms(channel, guild.me)
    if not can_send:
        perm = "Send Messages in Threads" if isinstance(channel, discord.Thread) else "Send Messages"
        return {"error": f"bloob needs {perm} in #{channel.name}."}

    await bot.guildsdb.set_birthday_channel(str(guild.id), channel.id)
    if old_ch != channel.id:
        before = f"<#{old_ch}>" if old_ch else "Not set"
        await _emit_settings_log(bot, guild, actor_id, [f"**Channel:** {before} → <#{channel.id}>"])
    return {"ok": True, "channelId": str(channel.id), "channel": channel.name, "canEmbed": bool(can_embed)}


async def set_role(bot, guild_id: int, role_id: int | None, actor_id: int | None = None) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}

    config = await bot.guildsdb.get_birthday_config(str(guild.id)) or {}
    old_role = config.get("role_id")

    if role_id is None:
        await bot.guildsdb.set_birthday_role(str(guild.id), None)
        if old_role:
            await _emit_settings_log(bot, guild, actor_id, [f"**Role:** <@&{old_role}> → Not set"])
        return {"ok": True, "roleId": None}

    if not guild.me.guild_permissions.manage_roles:
        return {"error": "bloob needs Manage Roles to give out a birthday role."}

    role = guild.get_role(role_id)
    if role is None:
        return {"error": "That role doesn't exist anymore."}
    if role.is_default() or role.managed:
        return {"error": f"@{role.name} can't be given out."}
    if role >= guild.me.top_role:
        return {"error": f"bloob can't assign @{role.name} because it's above bloob's highest role."}

    perms_handler = getattr(bot, "perms", None)
    if perms_handler is not None:
        dangerous = perms_handler.has_dangerous_perms(role)
        if dangerous:
            names = ", ".join(p.replace("_", " ") for p in dangerous)
            return {
                "error": f"@{role.name} can't be used as a birthday role because it has dangerous permissions ({names})."
            }

    await bot.guildsdb.set_birthday_role(str(guild.id), role.id)
    if old_role != role.id:
        before = f"<@&{old_role}>" if old_role else "Not set"
        await _emit_settings_log(bot, guild, actor_id, [f"**Role:** {before} → <@&{role.id}>"])
    return {"ok": True, "roleId": str(role.id), "role": role.name}


async def revoke_grant(bot, guild_id: int, grant_id: int, actor_id: int | None = None) -> dict:
    """Revoke an active 24h birthday role grant early."""
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}

    grant = await bot.guildsdb.get_birthday_role_grant(str(guild.id), grant_id)
    if grant is None:
        return {"error": "That birthday role grant has already expired or been removed."}

    target_user_id = int(grant["user_id"])
    target_role_id = int(grant["role_id"])
    member = await _member_of(guild, target_user_id)
    role = guild.get_role(target_role_id)
    removed_from_member = False

    if member is not None and role is not None and role in getattr(member, "roles", ()):
        if not guild.me.guild_permissions.manage_roles:
            return {"error": "bloob needs Manage Roles to remove that birthday role."}
        if role >= guild.me.top_role:
            return {"error": f"bloob can't remove @{role.name} because it's above bloob's highest role."}
        try:
            await member.remove_roles(role, reason="Birthday role revoked via dashboard")
            removed_from_member = True
        except discord.Forbidden:
            return {"error": f"Discord didn't let bloob remove @{role.name}."}
        except discord.HTTPException as e:
            return {"error": f"Discord refused removing the role: {e.text or e}"}

    await bot.guildsdb.remove_birthday_role_grant(grant_id)
    role_text = f"<@&{target_role_id}>"
    await _emit_settings_log(
        bot,
        guild,
        actor_id,
        [f"**Birthday role revoked:** removed {role_text} from <@{target_user_id}>"],
    )
    return {"ok": True, "grantId": grant_id, "removedFromMember": removed_from_member}


async def log_changes(bot, guild_id: int, actor_id: int, lines: list[str]) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}
    clean_lines = [str(line).strip() for line in lines if str(line).strip()][:10]
    if clean_lines:
        await _emit_settings_log(bot, guild, actor_id, clean_lines)
    return {"ok": True}


async def preview_message(bot, guild_id: int, user_id: int, message: str | None) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}

    raw_text = (message or "").strip()
    flags = parse_message_flags(raw_text) if raw_text else {"message": "", "mention": False}
    text = flags["message"].strip()
    if len(text) > 2000:
        return {"error": "Messages can be up to 2,000 characters."}

    member = await _member_of(guild, user_id)
    if member is None:
        return {"error": "You aren't in this server."}

    config = await bot.guildsdb.get_birthday_config(str(guild.id)) or {}
    bday = await _preview_birthday(bot, user_id)
    raw_message = text or DEFAULT_GUILD_MESSAGE
    rendered = apply_birthday_variables(raw_message, member, bday, config)

    preview_channel = None
    if config.get("channel_id"):
        preview_channel = guild.get_channel_or_thread(int(config["channel_id"]))
    fake_ctx = SimpleNamespace(guild=guild, author=member, channel=preview_channel)
    parser = bot.embedparser
    quiet = discord.AllowedMentions.none()

    try:
        if rendered.startswith("{container}"):
            container_view, _, _, _ = parser.parse(rendered, fake_ctx, allow_mention_flag=False)
            await member.send(view=container_view, allowed_mentions=quiet)
        elif rendered.startswith("{embed}"):
            embed, embed_view, content, _ = parser.parse(rendered, fake_ctx, allow_mention_flag=False)
            await member.send(content=content, embed=embed, view=embed_view, allowed_mentions=quiet)
        else:
            await member.send(parser.replacevariables(rendered, fake_ctx), allowed_mentions=quiet)
    except discord.Forbidden:
        return {"error": "bloob couldn't DM you. Check your server privacy settings and try again."}
    except discord.HTTPException as e:
        return {"error": f"Discord refused the preview: {e.text or e}"}
    except Exception as e:
        return {"error": f"Couldn't parse that message script: {e}"}

    return {"ok": True}


async def test_message(
    bot,
    guild_id: int,
    user_id: int,
    message: str | None,
    allow_mentions: bool | None = None,
) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}

    config = await bot.guildsdb.get_birthday_config(str(guild.id)) or {}
    channel_id = config.get("channel_id")
    if not channel_id:
        return {"error": "Set a birthday channel first."}

    channel = await bot.find.resolve_message_channel(guild, int(channel_id))
    if channel is None:
        return {"error": "bloob can't find the birthday channel anymore."}

    can_send, can_embed = bot.find.message_channel_perms(channel, guild.me)
    if not can_send:
        perm = "Send Messages in Threads" if isinstance(channel, discord.Thread) else "Send Messages"
        return {"error": f"bloob needs {perm} in #{channel.name}."}

    raw_text = (message or "").strip()
    flags = parse_message_flags(raw_text) if raw_text else {"message": "", "mention": False}
    text = flags["message"].strip()
    if len(text) > 2000:
        return {"error": "Messages can be up to 2,000 characters."}

    raw_message = text or DEFAULT_GUILD_MESSAGE
    if raw_message.startswith("{embed}") and not can_embed:
        return {"error": f"bloob needs Embed Links in #{channel.name} to send embeds."}

    member = await _member_of(guild, user_id)
    if member is None:
        return {"error": "You aren't in this server."}

    bday = await _preview_birthday(bot, user_id)
    rendered = apply_birthday_variables(raw_message, member, bday, config)

    # Default message always pings, matching BirthdayService._celebrate_in_guild
    if not text:
        pings = True
    elif flags["mention"]:
        pings = True
    elif allow_mentions is not None:
        pings = bool(allow_mentions)
    else:
        pings = bool(config.get("allow_mentions"))

    try:
        sent = await bot.embedparser.send(channel, rendered, member, allow_mention_flag=pings)
    except discord.HTTPException as e:
        return {"error": f"Discord refused the message: {e.text or e}"}

    if sent is None:
        return {"error": f"bloob couldn't post that in #{channel.name}."}

    return {"ok": True, "channel": channel.name}


@router.get("/{guild_id}/meta")
async def handle_meta(guild_id: int, bot: Any = Depends(get_bot)):
    out = await run(bot, guild_meta(bot, guild_id))
    return out if out.get("ok") else JSONResponse(out, status_code=404)


@router.post("/{guild_id}/channel")
async def handle_channel(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        raw = data.get("channel")
        channel_id = int(raw) if raw is not None and raw != "" else None
        actor = int(data["user"]) if data.get("user") is not None else None
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, set_channel(bot, guild_id, channel_id, actor_id=actor))
    return out if out.get("ok") else JSONResponse(out, status_code=409)


@router.post("/{guild_id}/role")
async def handle_role(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        raw = data.get("role")
        role_id = int(raw) if raw is not None and raw != "" else None
        actor = int(data["user"]) if data.get("user") is not None else None
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, set_role(bot, guild_id, role_id, actor_id=actor))
    return out if out.get("ok") else JSONResponse(out, status_code=409)


@router.post("/{guild_id}/grants/{grant_id}/revoke")
async def handle_revoke_grant(guild_id: int, grant_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        actor = int(data["user"]) if data.get("user") is not None else None
    except Exception:
        actor = None
    out = await run(bot, revoke_grant(bot, guild_id, grant_id, actor_id=actor))
    return out if out.get("ok") else JSONResponse(out, status_code=409)


@router.post("/{guild_id}/log")
async def handle_log(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        actor = int(data["user"])
        lines = data.get("lines")
        if not isinstance(lines, list):
            raise ValueError("bad lines")
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, log_changes(bot, guild_id, actor, lines))
    return out if out.get("ok") else JSONResponse(out, status_code=409)


@router.post("/{guild_id}/preview")
async def handle_preview(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        user = int(data["user"])
        message = data.get("message")
        if message is not None and not isinstance(message, str):
            raise ValueError("bad message")
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, preview_message(bot, guild_id, user, message))
    return out if out.get("ok") else JSONResponse(out, status_code=409)


@router.post("/{guild_id}/test")
async def handle_test(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        user = int(data["user"])
        message = data.get("message")
        if message is not None and not isinstance(message, str):
            raise ValueError("bad message")
        allow_mentions = data.get("allowMentions")
        if allow_mentions is not None and not isinstance(allow_mentions, bool):
            raise ValueError("bad allowMentions")
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, test_message(bot, guild_id, user, message, allow_mentions))
    return out if out.get("ok") else JSONResponse(out, status_code=409)
