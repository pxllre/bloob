"""The dashboard's Music page (tools/dashboard/server/music.ts): player state and controls.

This API runs on its own event loop in a thread, so every call hops onto the bot's loop.
"""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from services import music_web

from ..deps import get_bot, verify_token

router = APIRouter(prefix="/internal/music", dependencies=[Depends(verify_token)])


async def on_bot(bot, coro):
    return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, bot.loop))


def music(bot):
    return bot.get_cog("Music")


@router.get("/search")
async def handle_search(q: str = "", bot: Any = Depends(get_bot)):
    if not q.strip():
        return {"results": [], "suggestions": []}
    return await on_bot(bot, music_web.search(q))


@router.get("/{guild_id}/settings")
async def handle_settings(guild_id: int, bot: Any = Depends(get_bot)):
    cog = music(bot)
    if cog is None:
        return JSONResponse({"error": "music_unavailable"}, status_code=503)
    out = await on_bot(bot, music_web.settings(cog, guild_id))
    return out if out is not None else JSONResponse({"error": "not_found"}, status_code=404)


@router.get("/{guild_id}/people")
async def handle_people(guild_id: int, user: int, channel: int | None = None, bot: Any = Depends(get_bot)):
    cog = music(bot)
    if cog is None:
        return JSONResponse({"error": "music_unavailable"}, status_code=503)
    out = await on_bot(bot, music_web.people(cog, guild_id, user, channel))
    return {"people": out} if out is not None else JSONResponse({"error": "not_found"}, status_code=404)


@router.get("/{guild_id}")
async def handle_state(guild_id: int, user: int, channel: int | None = None, bot: Any = Depends(get_bot)):
    cog = music(bot)
    if cog is None:
        return JSONResponse({"error": "music_unavailable"}, status_code=503)
    out = await on_bot(bot, music_web.state(cog, guild_id, user, channel))
    return out if out is not None else JSONResponse({"error": "not_found"}, status_code=404)


@router.post("/{guild_id}")
async def handle_action(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    cog = music(bot)
    if cog is None:
        return JSONResponse({"error": "music_unavailable"}, status_code=503)
    try:
        data = await request.json()
        user = int(data.get("user"))
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    error = await on_bot(bot, music_web.action(cog, guild_id, user, data))
    return JSONResponse({"error": error}, status_code=409) if error else {"ok": True}
