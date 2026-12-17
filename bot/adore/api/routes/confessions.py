"""The dashboard's Confessions page (tools/dashboard/server/confessions.ts): actions that need the running bot.

Setting the confession channel (posts the Confess button), resending that button, checking Reports channel permissions,
sending a message preview in DM, blocking a member or confession author (with moderator checks and server logs), and
removing a posted confession message. The website checks Manage Server first.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import discord
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from services.music_web import _plain

from ..deps import get_bot, verify_token

router = APIRouter(prefix="/internal/confessions", dependencies=[Depends(verify_token)])


def _clean(text: str, guild: discord.Guild) -> str:
    """Turn a bot markdown/mention message into plain text for dashboard toasts."""
    return re.sub(r"\s+", " ", _plain(text, guild)).strip()


async def run(bot, coro) -> dict:
    return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, bot.loop))


def _cog(bot):
    return bot.get_cog("Confession")


async def set_channel(bot, guild_id: int, channel_id: int | None) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}
    cog = _cog(bot)
    if cog is None:
        return {"error": "Confessions aren't loaded right now."}
    if channel_id is None:
        await cog.set_config(guild.id, channel_id=None)
        return {"ok": True, "channelId": None}
    channel = guild.get_channel_or_thread(channel_id)
    if not isinstance(channel, (discord.TextChannel, discord.Thread)):
        return {"error": "The confession channel must be a text channel or thread."}
    problem = await cog.set_channel(guild, channel)
    if problem:
        return {"error": _clean(problem, guild)}
    return {"ok": True, "channelId": str(channel.id), "channel": channel.name}


async def set_reports(bot, guild_id: int, channel_id: int | None) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}
    cog = _cog(bot)
    if cog is None:
        return {"error": "Confessions aren't loaded right now."}
    if channel_id is None:
        await cog.set_config(guild.id, logs_channel_id=None)
        return {"ok": True, "logsChannelId": None}
    channel = guild.get_channel(channel_id)
    if not isinstance(channel, discord.TextChannel):
        return {"error": "The reports channel must be a text or announcement channel."}
    if not channel.permissions_for(guild.me).send_messages:
        return {"error": f"bloob needs Send Messages in #{channel.name}."}
    await cog.set_config(guild.id, logs_channel_id=channel.id)
    return {"ok": True, "logsChannelId": str(channel.id), "channel": channel.name}


async def resend_panel(bot, guild_id: int) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}
    cog = _cog(bot)
    if cog is None:
        return {"error": "Confessions aren't loaded right now."}
    config = await cog.get_config(guild.id)
    channel_id = config["channel_id"]
    if not channel_id:
        return {"error": "Set a confession channel first."}
    channel = guild.get_channel_or_thread(int(channel_id))
    if not isinstance(channel, (discord.TextChannel, discord.Thread)):
        return {"error": "bloob can't find the confession channel anymore."}
    perms = channel.permissions_for(guild.me)
    if not perms.send_messages or not perms.embed_links:
        return {"error": f"bloob needs Send Messages and Embed Links in #{channel.name}."}
    try:
        panel_msg = await cog.send_panel(channel)
        await cog.move_submit_button(guild, channel, panel_msg)
    except discord.HTTPException as e:
        return {"error": f"Discord refused the message: {e.text or e}"}
    return {"ok": True, "channel": channel.name}


async def preview_message(bot, guild_id: int, user_id: int, message: str | None) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}
    cog = _cog(bot)
    if cog is None:
        return {"error": "Confessions aren't loaded right now."}
    text = (message or "").strip() or None
    if text and len(text) > 2000:
        return {"error": "Messages can be up to 2,000 characters."}
    user = guild.get_member(user_id) or bot.get_user(user_id)
    if user is None:
        try:
            user = await bot.fetch_user(user_id)
        except discord.HTTPException:
            return {"error": "bloob couldn't find your Discord account."}
    config = await cog.get_config(guild.id)
    preview_config = {**config, "message": text}
    number = await bot.pg.fetchval(
        "SELECT COALESCE(MAX(number), 0) + 1 FROM guild_confessions WHERE guild_id = $1", guild.id
    )
    try:
        kwargs = cog.build_message(
            guild,
            preview_config,
            int(number or 1),
            "This is what a confession looks like.",
            discord.utils.utcnow(),
        )
    except Exception as e:
        return {"error": f"Couldn't parse that message script: {e}"}
    try:
        await user.send(**kwargs, allowed_mentions=discord.AllowedMentions.none())
    except discord.Forbidden:
        return {"error": "bloob couldn't DM you. Check your server privacy settings and try again."}
    except discord.HTTPException as e:
        return {"error": f"Discord refused the preview: {e.text or e}"}
    return {"ok": True}


async def block_target(bot, guild_id: int, actor_id: int, user_id: int | None, number: int | None) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}
    cog = _cog(bot)
    if cog is None:
        return {"error": "Confessions aren't loaded right now."}

    target_id: int | None = None
    by_number = False
    if number is not None:
        row = await cog.get_confession(guild.id, number)
        if row is None:
            return {"error": f"There's no confession #{number} in this server."}
        target_id = int(row["author_id"])
        by_number = True
    elif user_id is not None:
        target_id = user_id
    else:
        return {"error": "Pick a member or enter a confession number."}

    if target_id == actor_id:
        return {"error": "You can't block yourself."}
    problem = cog.block_problem(guild, target_id)
    if problem:
        return {"error": _clean(problem, guild)}
    if await cog.is_blocked(guild.id, target_id):
        label = f"The author of confession #{number}" if by_number else "That member"
        return {"error": f"{label} is already blocked."}

    await cog.block_user(guild.id, target_id, actor_id)
    if by_number:
        # Never reveal the author's identity when blocking by confession number.
        return {"ok": True, "byNumber": True, "number": number}
    return {"ok": True, "byNumber": False, "userId": str(target_id)}


async def remove_confession(bot, guild_id: int, actor_id: int, number: int) -> dict:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return {"error": "bloob isn't in this server anymore."}
    cog = _cog(bot)
    if cog is None:
        return {"error": "Confessions aren't loaded right now."}
    row = await cog.get_confession(guild.id, number)
    if row is None:
        return {"error": f"There's no confession #{number} in this server."}
    deleted = False
    if row["message_id"]:
        channel = guild.get_channel_or_thread(int(row["channel_id"]))
        if channel is not None:
            try:
                await channel.get_partial_message(int(row["message_id"])).delete()
                deleted = True
            except discord.NotFound:
                pass
            except discord.HTTPException:
                return {
                    "error": "bloob couldn't delete that confession message. Check Manage Messages in that channel."
                }
        await bot.pg.execute(
            "UPDATE guild_confessions SET message_id = NULL WHERE id = $1 AND guild_id = $2",
            row["id"],
            guild.id,
            guild_id=guild.id,
        )
    await cog.log(
        guild,
        "confession_remove",
        "Confession Removed",
        f"Confession **#{number}** was removed by <@{actor_id}>",
        user_id=actor_id,
    )
    return {"ok": True, "deleted": deleted}


@router.post("/{guild_id}/channel")
async def handle_channel(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        raw = data.get("channel")
        channel_id = int(raw) if raw is not None and raw != "" else None
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, set_channel(bot, guild_id, channel_id))
    return out if out.get("ok") else JSONResponse(out, status_code=409)


@router.post("/{guild_id}/reports")
async def handle_reports(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        raw = data.get("channel")
        channel_id = int(raw) if raw is not None and raw != "" else None
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, set_reports(bot, guild_id, channel_id))
    return out if out.get("ok") else JSONResponse(out, status_code=409)


@router.post("/{guild_id}/resend")
async def handle_resend(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    out = await run(bot, resend_panel(bot, guild_id))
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


@router.post("/{guild_id}/block")
async def handle_block(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        actor = int(data["user"])
        raw_user = data.get("userId")
        raw_number = data.get("number")
        user_id = int(raw_user) if raw_user is not None and raw_user != "" else None
        number = int(raw_number) if raw_number is not None and raw_number != "" else None
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, block_target(bot, guild_id, actor, user_id, number))
    return out if out.get("ok") else JSONResponse(out, status_code=409)


@router.post("/{guild_id}/remove")
async def handle_remove(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
        actor = int(data["user"])
        number = int(data["number"])
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    out = await run(bot, remove_confession(bot, guild_id, actor, number))
    return out if out.get("ok") else JSONResponse(out, status_code=409)
