"""The dashboard's Levels page (tools/dashboard/server/levels.ts): every /levels setting and action.

Runs on the bot's loop so `guildsdb.set_leveling` invalidates both Redis and the in-memory event cache,
`usersdb.set_xp` keeps Postgres and Redis leaderboards in step, level role checks enforce role hierarchy and
dangerous permissions, and `sync`/`cleanup`/`reset`/`preview` match the slash commands exactly.
The website checks Administrator first.
"""

from __future__ import annotations

import asyncio
from typing import Any

import discord
from commands.server.levels import DEFAULT_MESSAGE, MAX_ROLES, get_level_from_xp, get_xp_for_level
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from ..deps import get_bot, verify_token

router = APIRouter(prefix="/internal/levels", dependencies=[Depends(verify_token)])

VALID_MODES = ("context", "channel", "pm", "none")
MAX_XP = 1_000_000_000


async def run(bot, coro) -> dict | None:
    return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, bot.loop))


def _channels(guild: discord.Guild) -> list[dict]:
    text = [
        {"id": str(c.id), "name": c.name, "thread": False}
        for c in sorted(guild.text_channels, key=lambda c: (c.category.position if c.category else -1, c.position))
    ]
    threads = [
        {"id": str(t.id), "name": t.name, "thread": True}
        for t in sorted(
            (t for t in guild.threads if not t.archived and t.type == discord.ChannelType.public_thread),
            key=lambda t: t.id,
            reverse=True,
        )[:25]
    ]
    return text + threads


def _roles(bot, guild: discord.Guild) -> list[dict]:
    me_top = guild.me.top_role if guild.me else None
    out = []
    for r in sorted(guild.roles, key=lambda x: x.position, reverse=True):
        if r.is_default():
            continue
        reason = None
        if r.managed:
            reason = "managed"
        elif me_top is not None and r >= me_top:
            reason = "too_high"
        elif bot.perms.has_dangerous_perms(r):
            reason = "dangerous"
        out.append(
            {
                "id": str(r.id),
                "name": r.name,
                "color": r.colour.value,
                "assignable": reason is None,
                "reason": reason,
            }
        )
    return out


async def _ensure_chunked(guild: discord.Guild) -> None:
    if not guild.chunked:
        try:
            await asyncio.wait_for(guild.chunk(), timeout=2.0)
        except Exception:
            pass


async def _invalidate_leaderboard_cache(bot, guild_id: str, user_ids: list[str] | None = None) -> None:
    redis = getattr(bot, "redis", None)
    if not redis or not getattr(redis, "enabled", False):
        return
    try:
        await redis.delete(f"leaderboard:xp:{guild_id}")
        if user_ids:
            for uid in user_ids:
                await redis.delete(f"xp:{guild_id}:{uid}")
    except Exception:
        pass


async def _person(bot, guild: discord.Guild, user_id: int) -> tuple[dict, bool]:
    member = guild.get_member(user_id)
    if member is not None:
        return {
            "id": str(user_id),
            "name": member.name,
            "avatar": member.avatar.key if member.avatar else None,
        }, True
    user = bot.get_user(user_id)
    if user is None:
        try:
            user = await bot.fetch_user(user_id)
        except discord.HTTPException:
            return {"id": str(user_id), "name": "Unknown member", "avatar": None}, False
    return {"id": str(user_id), "name": user.name, "avatar": user.avatar.key if user.avatar else None}, False


async def levels_state(bot, guild_id: int) -> dict | None:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return None
    gid = str(guild.id)
    config = await bot.guildsdb.get_leveling(gid) or {}
    rewards = await bot.guildsdb.get_level_rewards(gid)

    await _ensure_chunked(guild)
    rows = await bot.pg.fetch(
        "SELECT user_id FROM user_level_data WHERE guild_id = $1 AND xp > 0",
        guild.id,
    )
    member_ids = {m.id for m in guild.members}
    ranked = len(rows)
    absent = sum(1 for r in rows if int(r["user_id"]) not in member_ids)

    raw_msg = config.get("level_up_message") or DEFAULT_MESSAGE
    channel_id = config.get("channel_id")

    reward_items = []
    for r in rewards:
        role = guild.get_role(int(r["role_id"]))
        reward_items.append(
            {
                "level": int(r["level"]),
                "roleId": str(r["role_id"]),
                "roleName": role.name if role else None,
                "roleColor": role.colour.value if role else 0,
                "missing": role is None,
            }
        )

    return {
        "config": {
            "enabled": bool(config.get("enabled", False)),
            "multiplier": int(config.get("multiplier") or 1),
            "messageMode": config.get("message_mode") or "context",
            "message": None if raw_msg == DEFAULT_MESSAGE else raw_msg,
            "defaultMessage": DEFAULT_MESSAGE,
            "channelId": str(channel_id) if channel_id else None,
            "stackRoles": bool(config.get("stack_roles", True)),
            "leaderboardTitle": config.get("leaderboard_title") or None,
        },
        "rewards": reward_items,
        "maxRoles": MAX_ROLES,
        "stats": {"ranked": ranked, "absent": absent},
        "channels": _channels(guild),
        "roles": _roles(bot, guild),
        "canManageRoles": bool(guild.me and guild.me.guild_permissions.manage_roles),
    }


async def levels_leaderboard(bot, guild_id: int, query: str = "", limit: int = 100) -> dict | None:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return None
    await _ensure_chunked(guild)
    rows = await bot.pg.fetch(
        """SELECT user_id, xp
           FROM user_level_data
           WHERE guild_id = $1 AND xp > 0
           ORDER BY xp DESC
           LIMIT 1000""",
        guild.id,
    )
    member_ids = {m.id for m in guild.members}
    total = len(rows)
    absent = sum(1 for r in rows if int(r["user_id"]) not in member_ids)

    q = query.strip().lower()
    entries = []
    for rank, r in enumerate(rows, 1):
        uid = int(r["user_id"])
        xp = int(r["xp"])
        member = guild.get_member(uid)
        if q:
            name_match = member is not None and q in member.name.lower()
            id_match = q in str(uid)
            if not name_match and not id_match:
                if member is None:
                    cached_user = bot.get_user(uid)
                    if not (cached_user and q in cached_user.name.lower()):
                        continue
                else:
                    continue
        if len(entries) >= limit:
            break
        user_obj, in_server = await _person(bot, guild, uid)
        level = get_level_from_xp(xp)
        floor_xp = get_xp_for_level(level)
        ceil_xp = get_xp_for_level(level + 1)
        entries.append(
            {
                "rank": rank,
                "user": user_obj,
                "xp": xp,
                "level": level,
                "xpInLevel": xp - floor_xp,
                "xpNeeded": ceil_xp - floor_xp,
                "inServer": in_server,
            }
        )

    return {"entries": entries, "total": total, "absent": absent}


async def save_settings(bot, guild_id: int, data: dict) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}
    gid = str(guild.id)
    current = await bot.guildsdb.get_leveling(gid) or {}
    updates: dict[str, Any] = {}

    if "enabled" in data:
        if not isinstance(data["enabled"], bool):
            return {"error": "Invalid enabled value."}
        updates["enabled"] = data["enabled"]

    if "multiplier" in data:
        try:
            mult = int(data["multiplier"])
        except (TypeError, ValueError):
            return {"error": "XP rate must be between 1x and 10x."}
        if not 1 <= mult <= 10:
            return {"error": "XP rate must be between 1x and 10x."}
        updates["multiplier"] = mult

    if "stackRoles" in data:
        if not isinstance(data["stackRoles"], bool):
            return {"error": "Invalid stack roles value."}
        updates["stack_roles"] = data["stackRoles"]

    if "leaderboardTitle" in data:
        raw = data["leaderboardTitle"]
        if raw is None:
            updates["leaderboard_title"] = None
        elif isinstance(raw, str):
            title = raw.strip()
            if len(title) > 100:
                return {"error": "Leaderboard name can be up to 100 characters."}
            updates["leaderboard_title"] = title or None
        else:
            return {"error": "Invalid leaderboard name."}

    if "messageMode" in data or "channelId" in data:
        mode = data.get("messageMode", current.get("message_mode") or "context")
        if mode not in VALID_MODES:
            return {"error": "Pick a valid message delivery mode."}
        raw_ch = data.get("channelId", current.get("channel_id"))
        channel = None
        if raw_ch is not None and raw_ch != "":
            try:
                cid = int(raw_ch)
            except (TypeError, ValueError):
                return {"error": "bloob can't find that channel anymore."}
            channel = guild.get_channel_or_thread(cid)
        if mode == "channel":
            if not isinstance(channel, (discord.TextChannel, discord.Thread)):
                return {"error": "Pick a channel for level up messages."}
            perms = channel.permissions_for(guild.me)
            can_send = perms.send_messages_in_threads if isinstance(channel, discord.Thread) else perms.send_messages
            if not can_send:
                return {"error": f"bloob needs Send Messages in #{channel.name}."}
        updates["message_mode"] = mode
        if "channelId" in data:
            updates["channel_id"] = str(channel.id) if channel else None

    if "message" in data:
        raw_msg = data["message"]
        if raw_msg is None:
            updates["level_up_message"] = DEFAULT_MESSAGE
        elif isinstance(raw_msg, str):
            trimmed = raw_msg.strip()
            if len(trimmed) > 2000:
                return {"error": "Messages can be up to 2,000 characters."}
            updates["level_up_message"] = trimmed or DEFAULT_MESSAGE
        else:
            return {"error": "Invalid message."}

    if not updates:
        return {"error": "Nothing to save."}

    await bot.guildsdb.set_leveling(gid, **updates)
    return {"ok": True}


async def preview_message(bot, guild_id: int, user_id: int, message: str | None) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}
    gid = str(guild.id)
    member = guild.get_member(user_id)
    if member is None:
        try:
            member = await guild.fetch_member(user_id)
        except discord.HTTPException:
            return {"error": "You aren't in this server."}

    if message is not None:
        text = message.strip() or DEFAULT_MESSAGE
        if len(text) > 2000:
            return {"error": "Messages can be up to 2,000 characters."}
    else:
        config = await bot.guildsdb.get_leveling(gid) or {}
        text = config.get("level_up_message") or DEFAULT_MESSAGE

    xp_now = await bot.usersdb.get_xp(str(user_id), gid)
    next_level = get_level_from_xp(xp_now) + 1
    next_xp = get_xp_for_level(next_level)
    board = await bot.usersdb.get_leaderboard(gid, limit=1000)
    rank = next((i for i, e in enumerate(board, 1) if str(e["user_id"]) == str(user_id)), len(board) + 1)

    rendered = (
        text.replace("{level}", str(next_level))
        .replace("{xp}", str(next_xp))
        .replace("{level.new_rank}", str(rank))
        .replace("{level.user_xp}", str(next_xp))
    )

    try:
        sent = await bot.embedparser.send(member, rendered, member)
    except discord.Forbidden:
        return {"error": "bloob couldn't DM you. Check your server privacy settings and try again."}
    except discord.HTTPException as e:
        return {"error": f"Discord refused the preview: {e.text or e}"}
    except Exception as e:
        return {"error": f"Couldn't parse that message script: {e}"}
    if sent is None:
        return {"error": "bloob couldn't DM you. Check your server privacy settings and try again."}
    return {"ok": True}


async def manage_roles(bot, guild_id: int, action: str, role_id: int | None, level: int | None) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}
    gid = str(guild.id)

    if action == "remove":
        if level is None or not 1 <= level <= 100:
            return {"error": "Level must be a number from 1 to 100."}
        removed = await bot.guildsdb.remove_level_reward(gid, level)
        if not removed:
            return {"error": f"Level {level} doesn't have a role anymore."}
        return {"ok": True}

    if action == "add":
        if level is None or not 1 <= level <= 100:
            return {"error": "Level must be a number from 1 to 100."}
        if role_id is None:
            return {"error": "Pick a role first."}
        role = guild.get_role(role_id)
        if role is None:
            return {"error": "That role doesn't exist anymore."}
        if role.is_default() or role.managed:
            return {"error": f"@{role.name} can't be given out."}
        if guild.me and role >= guild.me.top_role:
            return {"error": f"bloob can't give @{role.name}, it's above bloob's highest role."}
        dangerous = bot.perms.has_dangerous_perms(role)
        if dangerous:
            names = ", ".join(p.replace("_", " ") for p in dangerous)
            return {"error": f"@{role.name} has dangerous permissions: {names}."}
        rewards = await bot.guildsdb.get_level_rewards(gid)
        if any(int(r["level"]) == level for r in rewards):
            return {"error": f"Level {level} already has a role. Remove it first."}
        same = next((r for r in rewards if str(r["role_id"]) == str(role.id)), None)
        if same:
            return {"error": f"@{role.name} is already the role for level {same['level']}."}
        if len(rewards) >= MAX_ROLES:
            return {"error": f"You can have up to {MAX_ROLES} level roles."}
        await bot.guildsdb.add_level_reward(gid, str(role.id), level)
        return {"ok": True, "role": role.name, "level": level}

    return {"error": "Invalid role action."}


async def sync_roles(bot, guild_id: int) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}
    gid = str(guild.id)
    leveling = await bot.guildsdb.get_leveling(gid)
    if not leveling or not leveling.get("enabled", False):
        return {"error": "Leveling is not enabled in this server."}
    rewards = await bot.guildsdb.get_level_rewards(gid)
    if not rewards:
        return {"error": "No level roles have been set up."}
    if not guild.me or not guild.me.guild_permissions.manage_roles:
        return {"error": "bloob needs Manage Roles to sync level roles."}

    await _ensure_chunked(guild)
    synced = 0
    for member in guild.members:
        if member.bot:
            continue
        xp = await bot.usersdb.get_xp(str(member.id), gid)
        level = get_level_from_xp(xp)
        roles_to_add = []
        for r in rewards:
            if int(r["level"]) <= level:
                role = guild.get_role(int(r["role_id"]))
                if role and role not in member.roles:
                    if role.managed or role >= guild.me.top_role or bot.perms.has_dangerous_perms(role):
                        continue
                    roles_to_add.append(role)
        if roles_to_add:
            try:
                await member.add_roles(*roles_to_add, reason="Level sync")
                synced += 1
            except discord.HTTPException:
                pass
    return {"ok": True, "synced": synced}


async def set_member_progress(bot, guild_id: int, user_id: int, level: int | None, xp: int | None) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}
    gid = str(guild.id)
    leveling = await bot.guildsdb.get_leveling(gid)
    if not leveling or not leveling.get("enabled", False):
        return {"error": "Leveling is not enabled in this server."}

    member = guild.get_member(user_id)
    if member is None:
        try:
            member = await guild.fetch_member(user_id)
        except discord.HTTPException:
            return {"error": "That member isn't in this server."}
    if member.bot:
        return {"error": "You cannot set levels for bots."}

    if level is not None:
        if not 0 <= level <= 100:
            return {"error": "Level must be between 0 and 100."}
        new_xp = get_xp_for_level(level)
        new_level = level
    elif xp is not None:
        if not 0 <= xp <= MAX_XP:
            return {"error": f"XP must be between 0 and {MAX_XP:,}."}
        new_xp = xp
        new_level = get_level_from_xp(xp)
    else:
        return {"error": "Enter a level or XP value."}

    await bot.usersdb.set_xp(str(member.id), gid, new_xp)
    if new_xp == 0:
        await _invalidate_leaderboard_cache(bot, gid, [str(member.id)])

    cog = bot.get_cog("Levels")
    if cog is not None:
        await cog._award_level_roles(guild, member, new_level)

    return {"ok": True, "userId": str(member.id), "name": member.name, "xp": new_xp, "level": new_level}


async def cleanup_absent(bot, guild_id: int) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}
    gid = str(guild.id)
    leveling = await bot.guildsdb.get_leveling(gid)
    if not leveling or not leveling.get("enabled", False):
        return {"error": "Leveling is not enabled in this server."}

    await _ensure_chunked(guild)
    rows = await bot.pg.fetch(
        "SELECT user_id FROM user_level_data WHERE guild_id = $1 AND xp > 0",
        guild.id,
    )
    current_members = {m.id for m in guild.members}
    absent_ids = [int(r["user_id"]) for r in rows if int(r["user_id"]) not in current_members]

    for uid in absent_ids:
        await bot.usersdb.set_xp(str(uid), gid, 0)
    if absent_ids:
        await _invalidate_leaderboard_cache(bot, gid, [str(uid) for uid in absent_ids])

    return {"ok": True, "removed": len(absent_ids)}


async def reset_all(bot, guild_id: int) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}
    gid = str(guild.id)
    leveling = await bot.guildsdb.get_leveling(gid)
    if not leveling or not leveling.get("enabled", False):
        return {"error": "Leveling is not enabled in this server."}

    rows = await bot.pg.fetch("SELECT user_id FROM user_level_data WHERE guild_id = $1", guild.id)
    user_ids = [str(r["user_id"]) for r in rows]
    count = await bot.usersdb.reset_guild_xp(gid)
    await _invalidate_leaderboard_cache(bot, gid, user_ids)
    return {"ok": True, "count": count}


@router.get("/{guild_id}")
async def handle_state(guild_id: int, bot: Any = Depends(get_bot)):
    out = await run(bot, levels_state(bot, guild_id))
    return out if out is not None else JSONResponse({"error": "not_found"}, status_code=404)


@router.get("/{guild_id}/leaderboard")
async def handle_leaderboard(guild_id: int, q: str = "", limit: int = 100, bot: Any = Depends(get_bot)):
    capped = max(1, min(limit, 250))
    out = await run(bot, levels_leaderboard(bot, guild_id, query=q, limit=capped))
    return out if out is not None else JSONResponse({"error": "not_found"}, status_code=404)


@router.post("/{guild_id}/settings")
async def handle_settings(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        if not isinstance(data, dict):
            raise ValueError("bad json")
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, save_settings(bot, guild_id, data))
    return out if out and out.get("ok") else JSONResponse(out or {"error": "failed"}, status_code=409)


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
    return out if out and out.get("ok") else JSONResponse(out or {"error": "failed"}, status_code=409)


@router.post("/{guild_id}/roles")
async def handle_roles(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        action = str(data.get("action") or "")
        raw_role = data.get("roleId")
        raw_level = data.get("level")
        role_id = int(raw_role) if raw_role is not None and raw_role != "" else None
        level = int(raw_level) if raw_level is not None and raw_level != "" else None
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, manage_roles(bot, guild_id, action, role_id, level))
    return out if out and out.get("ok") else JSONResponse(out or {"error": "failed"}, status_code=409)


@router.post("/{guild_id}/sync")
async def handle_sync(guild_id: int, bot: Any = Depends(get_bot)):
    out = await run(bot, sync_roles(bot, guild_id))
    return out if out and out.get("ok") else JSONResponse(out or {"error": "failed"}, status_code=409)


@router.post("/{guild_id}/member")
async def handle_member(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        user_id = int(data["userId"])
        raw_level = data.get("level")
        raw_xp = data.get("xp")
        level = int(raw_level) if raw_level is not None and raw_level != "" else None
        xp = int(raw_xp) if raw_xp is not None and raw_xp != "" else None
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, set_member_progress(bot, guild_id, user_id, level, xp))
    return out if out and out.get("ok") else JSONResponse(out or {"error": "failed"}, status_code=409)


@router.post("/{guild_id}/cleanup")
async def handle_cleanup(guild_id: int, bot: Any = Depends(get_bot)):
    out = await run(bot, cleanup_absent(bot, guild_id))
    return out if out and out.get("ok") else JSONResponse(out or {"error": "failed"}, status_code=409)


@router.post("/{guild_id}/reset")
async def handle_reset(guild_id: int, bot: Any = Depends(get_bot)):
    out = await run(bot, reset_all(bot, guild_id))
    return out if out and out.get("ok") else JSONResponse(out or {"error": "failed"}, status_code=409)
