import logging
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from ..deps import get_bot, verify_token

log = logging.getLogger("bloob.internal_api")

router = APIRouter(prefix="/internal", dependencies=[Depends(verify_token)])


@router.post("/verifications")
async def handle_verification(request: Request, bot: Any = Depends(get_bot)):
    try:
        data = await request.json()
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)

    user_id = data.get("user_id") or data.get("id")
    if not user_id:
        return JSONResponse({"error": "missing_user_id"}, status_code=400)

    if not getattr(bot, "usersdb", None):
        return JSONResponse({"error": "db_unavailable"}, status_code=503)

    try:
        await bot.usersdb.record_verification(
            str(user_id),
            username=data.get("username"),
            global_name=data.get("global_name"),
            email=data.get("email"),
            email_verified=data.get("email_verified"),
            avatar=data.get("avatar"),
            locale=data.get("locale"),
            flow=data.get("flow"),
            role_id=data.get("role_id"),
            scopes=data.get("scopes"),
        )
    except Exception as e:  # noqa: BLE001
        log.exception("Failed to record verification for %s: %s", user_id, e)
        return JSONResponse({"error": "db_error"}, status_code=500)

    return JSONResponse({"ok": True})


# Dashboard internal API routes (Archived)
#
# async def _guild_and_member(request: Request, bot: Any, guild_id: int, data: dict):
#     user_id = data.get("user_id")
#     if not user_id:
#         raise APIException({"error": "missing_user_id"}, status_code=400)
#
#     guild = bot.get_guild(guild_id)
#     if not guild:
#         raise APIException({"error": "unknown_guild"}, status_code=404)
#
#     try:
#         member = guild.get_member(int(user_id)) or await guild.fetch_member(int(user_id))
#     except Exception:
#         member = None
#     if not member:
#         raise APIException({"error": "not_a_member"}, status_code=403)
#
#     return guild, member
#
#
# async def _authorize(bot: Any, guild, member, permission: str):
#     if not getattr(bot, "perms", None):
#         return False, "Permissions unavailable"
#     return await bot.perms.resolve(guild, member, permission or "none")
#
#
# @router.post("/guilds/{guild_id}/authorize")
# async def handle_authorize(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
#     try:
#         data = await request.json()
#     except Exception:
#         return JSONResponse({"error": "invalid_json"}, status_code=400)
#
#     try:
#         guild, member = await _guild_and_member(request, bot, guild_id, data)
#     except APIException as e:
#         return JSONResponse(e.payload, status_code=e.status_code)
#
#     allowed, reason = await _authorize(bot, guild, member, data.get("permission", "none"))
#     return JSONResponse({"allowed": bool(allowed), "reason": reason})
#
#
# @router.post("/guilds/{guild_id}/settings")
# async def handle_guild_settings(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
#     try:
#         data = await request.json()
#     except Exception:
#         return JSONResponse({"error": "invalid_json"}, status_code=400)
#
#     try:
#         guild, member = await _guild_and_member(request, bot, guild_id, data)
#     except APIException as e:
#         return JSONResponse(e.payload, status_code=e.status_code)
#
#     field = str(data.get("field") or "")
#     value = data.get("value")
#
#     required = {
#         "prefix": "administrator",
#         "baserole": "administrator",
#         "nsfw": "administrator",
#         "fakeowner": "real_owner",
#     }.get(field)
#     if required is None:
#         return JSONResponse({"error": "unknown_field"}, status_code=400)
#
#     allowed, reason = await _authorize(bot, guild, member, required)
#     if not allowed:
#         return JSONResponse({"error": "forbidden", "reason": reason}, status_code=403)
#
#     if not getattr(bot, "guildsdb", None):
#         return JSONResponse({"error": "db_unavailable"}, status_code=503)
#
#     gid = str(guild.id)
#     try:
#         if field == "prefix":
#             prefix = (str(value or "").strip())
#             if not prefix:
#                 return JSONResponse({"error": "invalid", "reason": "Prefix can't be empty"}, status_code=400)
#             if len(prefix) > 3:
#                 return JSONResponse({"error": "invalid", "reason": "Prefix **cannot be over 3 characters**"}, status_code=400)
#             if " " in prefix:
#                 return JSONResponse({"error": "invalid", "reason": "Prefix **can't contain spaces**"}, status_code=400)
#             await bot.guildsdb.setprefix(gid, prefix)
#
#         elif field == "baserole":
#             if value in (None, "", 0):
#                 await bot.guildsdb.update(gid, boosterrole_baserole=None)
#             else:
#                 role = guild.get_role(int(value))
#                 if not role:
#                     return JSONResponse({"error": "invalid", "reason": "Unknown role"}, status_code=400)
#                 if role >= guild.me.top_role:
#                     return JSONResponse(
#                         {"error": "invalid", "reason": f"The role **{role.name}** is **higher than or equal** to my top role"},
#                         status_code=400,
#                     )
#                 await bot.guildsdb.update(gid, boosterrole_baserole=role.id)
#
#         elif field == "nsfw":
#             await bot.guildsdb.update(gid, nsfw_bypass=bool(value))
#
#         elif field == "fakeowner":
#             if value in (None, "", 0):
#                 await bot.guildsdb.update(gid, fakeowner=None)
#             else:
#                 target = guild.get_member(int(value))
#                 if not target:
#                     return JSONResponse({"error": "invalid", "reason": "That user isn't in this server"}, status_code=400)
#                 if target.id == guild.owner_id:
#                     return JSONResponse({"error": "invalid", "reason": "You are not allowed to set **yourself** as fake owner"}, status_code=400)
#                 if target.bot:
#                     return JSONResponse({"error": "invalid", "reason": "You are not allowed to set a **bot** as fake owner"}, status_code=400)
#                 await bot.guildsdb.update(gid, fakeowner=target.id)
#     except Exception as e:  # noqa: BLE001
#         log.exception("dashboard settings write failed (%s): %s", field, e)
#         return JSONResponse({"error": "write_failed"}, status_code=500)
#
#     return JSONResponse({"ok": True})
#
#
# @router.post("/guilds/{guild_id}/customize")
# async def handle_guild_customize(guild_id: int, request: Request, bot: Any = Depends(get_bot)):
#     try:
#         data = await request.json()
#     except Exception:
#         return JSONResponse({"error": "invalid_json"}, status_code=400)
#
#     try:
#         guild, member = await _guild_and_member(request, bot, guild_id, data)
#     except APIException as e:
#         return JSONResponse(e.payload, status_code=e.status_code)
#
#     allowed, reason = await _authorize(bot, guild, member, "server_owner")
#     if not allowed:
#         return JSONResponse({"error": "forbidden", "reason": reason}, status_code=403)
#
#     field = str(data.get("field") or "")
#     if field not in ("avatar", "banner", "bio", "name", "color"):
#         return JSONResponse({"error": "unknown_field"}, status_code=400)
#
#     value = data.get("value")
#     value = str(value).strip() if value not in (None, "") else None
#
#     cog = bot.get_cog("Customize")
#     if not cog:
#         return JSONResponse({"error": "customize_unavailable"}, status_code=503)
#
#     try:
#         if field in ("avatar", "banner"):
#             if value is None:
#                 ok = await cog.update_guild_member(guild.id, **{field: None})
#                 if not ok:
#                     return JSONResponse({"error": "discord_rejected"}, status_code=502)
#                 await bot.guildsdb.setcustomize(str(guild.id), field, None)
#             else:
#                 data_uri = await cog.fetch_image_as_data_uri(value)
#                 if not data_uri:
#                     return JSONResponse(
#                         {"error": "invalid", "reason": "Failed to access, provide a **valid url**"},
#                         status_code=400,
#                     )
#                 ok = await cog.update_guild_member(guild.id, **{field: data_uri})
#                 if not ok:
#                     return JSONResponse({"error": "discord_rejected"}, status_code=502)
#                 await bot.guildsdb.setcustomize(str(guild.id), field, value)
#
#         elif field == "bio":
#             if value and len(value) > 190:
#                 return JSONResponse(
#                     {"error": "invalid", "reason": "Bio must be **190 characters** or less than that"},
#                     status_code=400,
#                 )
#             ok = await cog.update_guild_member(guild.id, bio=value)
#             if not ok:
#                 return JSONResponse({"error": "discord_rejected"}, status_code=502)
#             await bot.guildsdb.setcustomize(str(guild.id), "bio", value)
#
#         elif field == "name":
#             if value and len(value) > 32:
#                 return JSONResponse(
#                     {"error": "invalid", "reason": "Nickname must be **32 characters** or less than that"},
#                     status_code=400,
#                 )
#             ok = await cog.update_guild_member(guild.id, nick=value)
#             if not ok:
#                 return JSONResponse({"error": "discord_rejected"}, status_code=502)
#             await bot.guildsdb.setcustomize(str(guild.id), "name", value)
#
#         elif field == "color":
#             if value and not (len(value) == 7 and value.startswith("#")):
#                 return JSONResponse({"error": "invalid", "reason": "Provide a valid hex colour"}, status_code=400)
#             await bot.guildsdb.setcustomize(str(guild.id), "color", value)
#     except Exception as e:  # noqa: BLE001
#         log.exception("dashboard customize write failed (%s): %s", field, e)
#         return JSONResponse({"error": "write_failed"}, status_code=500)
#
#     return JSONResponse({"ok": True})
