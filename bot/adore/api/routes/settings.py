"""The dashboard's Server Logs and VoiceMaster pages (tools/dashboard/server/logs.ts, voicemaster.ts).

The website checks who may open each page; this runs the change on the bot's loop (services/settings_web.py).
"""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from services import appeals, settings_web

from ..deps import get_bot, verify_token

router = APIRouter(prefix="/internal/settings", dependencies=[Depends(verify_token)])


async def on_bot(bot, coro):
    return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, bot.loop))


def answer(out):
    return out if out is not None else JSONResponse({"error": "not_found"}, status_code=404)


async def act(bot, request: Request, guild_id: int, run):
    try:
        data = await request.json()
        user = int(data.get("user"))
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    extra, error = await on_bot(bot, run(bot, guild_id, user, data))
    if error:
        return JSONResponse({"error": error}, status_code=404 if error == "not_found" else 409)
    return {"ok": True, **extra}


@router.get("/{guild_id}/logs")
async def handle_logs(guild_id: int, bot: Any = Depends(get_bot)):
    return answer(await on_bot(bot, settings_web.logs_state(bot, guild_id)))


@router.post("/{guild_id}/logs")
async def handle_logs_action(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    return await act(bot, request, guild_id, settings_web.logs_action)


@router.get("/{guild_id}/voicemaster")
async def handle_voicemaster(guild_id: int, bot: Any = Depends(get_bot)):
    return answer(await on_bot(bot, settings_web.voicemaster_state(bot, guild_id)))


@router.get("/{guild_id}/voicemaster/leaderboard")
async def handle_voicemaster_leaderboard(guild_id: int, bot: Any = Depends(get_bot)):
    rows = await on_bot(bot, settings_web.voicemaster_leaderboard(bot, guild_id))
    return answer({"rows": rows} if rows is not None else None)


@router.post("/{guild_id}/voicemaster")
async def handle_voicemaster_action(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    return await act(bot, request, guild_id, settings_web.voicemaster_action)


@router.post("/{guild_id}/appeals")
async def handle_appeals_action(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
    """A new appeal (``posted``) or the dashboard's Approve / Reject (``decide``); services/appeals.py."""
    try:
        action = (await request.json()).get("action")
    except Exception:
        action = None
    run = {"posted": appeals.posted, "decide": appeals.decide}.get(action)
    if run is None:
        return JSONResponse({"error": "bad_request"}, status_code=400)
    return await act(bot, request, guild_id, run)
