"""The dashboard's Welcome and Boosts pages (tools/dashboard/server/greetings.ts): the boost award role, which the bot
gives and takes like /boosts award (commands/server/greet.py), and Test, which posts a message the way a join, leave or
boost would, with the person testing as the member. The website checks Manage Server first."""

import asyncio
from typing import Any

import discord
from commands.server.greet import boost_award_problem, set_boost_award
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from ..deps import get_bot, verify_token

router = APIRouter(prefix="/internal/greet", dependencies=[Depends(verify_token)])


async def award(bot, guild_id: int, user_id: int, role_id: int | None) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}
    if not guild.me.guild_permissions.manage_roles:
        return {"error": "bloob needs Manage Roles to give boosters the role."}
    role = None
    if role_id is not None:
        role = guild.get_role(role_id)
        if role is None:
            return {"error": "That role doesn't exist anymore."}
        member = await member_of(guild, user_id)
        if member is None:
            return {"error": "You aren't in this server."}
        problem = boost_award_problem(guild, role, member)
        if problem:
            return {"error": problem.replace(role.mention, role.name).replace("**", "") + "."}
    done = await set_boost_award(bot, guild, role)
    return {
        "ok": True,
        "awarded": done["awarded"],
        "removed": done["removed"],
        "oldRemoved": done["old_removed"],
        "old": done["old"].name if done["old"] else None,
    }


async def member_of(guild: discord.Guild, user_id: int) -> discord.Member | None:
    member = guild.get_member(user_id)
    if member is None:
        try:
            member = await guild.fetch_member(user_id)
        except discord.HTTPException:
            return None
    return member


async def test(bot, guild_id: int, user_id: int, data: dict) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}
    channel = await bot.find.resolve_message_channel(guild, int(data["channel"]))
    if channel is None:
        return {"error": "bloob can't find that channel anymore."}
    perms = channel.permissions_for(guild.me)
    if not (perms.send_messages_in_threads if isinstance(channel, discord.Thread) else perms.send_messages):
        return {"error": f"bloob can't post in #{channel.name}."}
    member = await member_of(guild, user_id)
    if member is None:
        return {"error": "You aren't in this server."}
    message = str(data.get("message") or "").strip()
    if not message or len(message) > 2000:
        return {"error": "Write a message of up to 2,000 characters first."}
    try:
        sent = await bot.embedparser.send(channel, message, member, allow_mention_flag=bool(data.get("pings")))
    except discord.HTTPException as e:
        return {"error": f"Discord refused the message: {e.text or e}"}
    if sent is None:
        return {"error": f"bloob can't post that in #{channel.name}."}
    delete_after = data.get("deleteAfter")
    if delete_after:
        await sent.delete(delay=max(3, min(int(delete_after), 60)))
    return {"ok": True, "channel": channel.name}


async def run(bot, coro) -> dict:
    return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, bot.loop))


@router.post("/{guild_id}/test")
async def handle_test(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        user = int(data["user"])
        int(data["channel"])
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, test(bot, guild_id, user, data))
    return out if out.get("ok") else JSONResponse(out, status_code=409)


@router.post("/{guild_id}/award")
async def handle_award(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        user = int(data["user"])
        role = int(data["role"]) if data.get("role") else None
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, award(bot, guild_id, user, role))
    return out if out.get("ok") else JSONResponse(out, status_code=409)
