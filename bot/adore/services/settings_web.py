"""The dashboard's Server Logs and VoiceMaster pages, through bloob's internal API (`api/routes/settings.py`).

The website checks who may open each page (Manage Server for logs, Administrator for VoiceMaster, like the panels);
this side applies the same rules and does the work the commands and panels do (`/logs ...`, `/voicemaster ...`).
Errors come back as plain sentences for the page's toasts.
"""

from __future__ import annotations

import discord
from services import logs
from services.music_web import _plain
from utils.voicemaster import DEFAULT_BITRATE, DEFAULT_NAME, REGIONS

MAX_IGNORED = 25  # the panel's pickers take 25 of each


def _channel_type(channel) -> str:
    if isinstance(channel, discord.Thread):
        return "thread"
    if isinstance(channel, discord.ForumChannel):
        return "forum"
    if isinstance(channel, discord.CategoryChannel):
        return "category"
    if isinstance(channel, discord.StageChannel):
        return "stage"
    if isinstance(channel, discord.VoiceChannel):
        return "voice"
    if getattr(channel, "is_news", lambda: False)():
        return "news"
    return "text"


def _channels(guild: discord.Guild) -> list[dict]:
    found = [
        {"id": str(c.id), "name": c.name, "type": _channel_type(c), "parent": c.category.name if c.category else None}
        for c in sorted(guild.channels, key=lambda c: (c.category.position if c.category else -1, c.position))
    ]
    found += [
        {"id": str(t.id), "name": t.name, "type": "thread", "parent": t.parent.name if t.parent else None}
        for t in sorted((t for t in guild.threads if not t.archived), key=lambda t: t.id, reverse=True)[:25]
    ]
    return found


def _roles(guild: discord.Guild) -> list[dict]:
    return [
        {"id": str(r.id), "name": r.name, "color": r.colour.value, "managed": r.managed}
        for r in sorted(guild.roles, key=lambda r: r.position, reverse=True)
        if not r.is_default()
    ]


async def _person(bot, guild: discord.Guild, user_id: int) -> dict:
    user = guild.get_member(user_id) or bot.get_user(user_id)
    if user is None:
        try:
            user = await bot.fetch_user(user_id)
        except discord.HTTPException:
            return {"id": str(user_id), "name": "Unknown member", "avatar": None}
    return {"id": str(user_id), "name": user.name, "avatar": user.avatar.key if user.avatar else None}


# ----------------------------------------------------------------------
# Server Logs (/logs menu, /logs add, /logs forum)
# ----------------------------------------------------------------------


async def _live_groups(bot, guild: discord.Guild, config: dict) -> list[dict]:
    """Drop groups whose channel or thread was deleted, like LogsPanel.load. Returns each kept group's channel."""
    kept, where = [], {}
    for group in config["groups"]:
        channel = guild.get_channel_or_thread(group["channel_id"])
        if channel is None:
            try:
                channel = await bot.fetch_channel(group["channel_id"])
            except discord.NotFound:
                continue
            except discord.HTTPException:
                channel = None
        kept.append(group)
        where[group["id"]] = channel
    if len(kept) < len(config["groups"]):
        config["groups"] = kept
        await logs.save(bot, guild.id, config)
    return where


async def logs_state(bot, guild_id: int) -> dict | None:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return None
    config = await logs.get(bot, guild.id)
    where = await _live_groups(bot, guild, config)
    members = [await _person(bot, guild, user_id) for user_id in config["ignored_members"]]
    return {
        "groups": [
            {
                "id": g["id"],
                "name": g["name"],
                "channel": str(g["channel_id"]),
                "channelName": where[g["id"]].name if where.get(g["id"]) else None,
                "enabled": g["enabled"],
                "events": g["events"],
            }
            for g in config["groups"]
        ],
        "ignoreBots": config["ignore_bots"],
        "ignored": {
            "channels": [str(c) for c in config["ignored_channels"]],
            "roles": [str(r) for r in config["ignored_roles"]],
            "members": members,
        },
        "categories": [
            {"key": c.key, "title": c.title, "events": [{"key": k, "label": label} for k, label in c.events]}
            for c in logs.CATEGORIES
        ],
        "channels": _channels(guild),
        "roles": _roles(guild),
    }


def _events(raw) -> list[str] | None:
    if not isinstance(raw, list):
        return None
    events = [e for e in dict.fromkeys(raw) if isinstance(e, str)]
    return events if all(e in logs.EVENT_LABELS for e in events) else None


async def logs_action(bot, guild_id: int, user_id: int, data: dict) -> tuple[dict | None, str | None]:
    """One change from the page. Returns ``(extra, None)`` or ``(None, reason)``."""
    from commands.security.overview import create_log_group, log_channel_problem

    guild = bot.get_guild(guild_id)
    if guild is None:
        return None, "not_found"
    action = data.get("action")
    user = guild.get_member(user_id)
    by = user.name if user else str(user_id)

    def channel_of(key: str = "channel"):
        raw = str(data.get(key) or "")
        return guild.get_channel_or_thread(int(raw)) if raw.isdigit() else None

    if action == "add":
        events = _events(data.get("events"))
        channel = channel_of()
        if events is None:
            return None, "Pick events from the list."
        if channel is None:
            return None, "Pick a channel."
        if isinstance(channel, discord.ForumChannel):
            # /logs forum: one post per kind of event, each logging the events picked in it
            picks = [(c, [e for e, _ in c.events if e in events]) for c in logs.CATEGORIES]
            picks = [(c, picked) for c, picked in picks if picked]
            if not picks:
                return None, "Pick at least one event for the forum posts."
            posts, error = await logs.create_forum_posts(bot, channel, picks, f"Log posts set up by {by} (dashboard)")
            return ({"posts": len(posts)}, None) if not error else (None, _plain(error, guild))
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            return None, "Logs go in a text channel, an announcement channel, a thread or a forum."
        name = str(data.get("name") or "").strip()[:32] or None
        group, error = await create_log_group(bot, guild, channel, name=name, events=events)
        return ({"id": group["id"]}, None) if not error else (None, _plain(error, guild))

    config = await logs.get(bot, guild.id)

    if action in ("edit", "remove"):
        group = next((g for g in config["groups"] if g["id"] == data.get("group")), None)
        if group is None:
            return None, "That log channel was already removed."
        if action == "remove":
            config["groups"].remove(group)
        else:
            if "name" in data:
                name = str(data.get("name") or "").strip()
                if not name:
                    return None, "The name can't be empty."
                group["name"] = name[:32]
            if "enabled" in data:
                group["enabled"] = bool(data["enabled"])
            if "events" in data:
                events = _events(data.get("events"))
                if events is None:
                    return None, "Pick events from the list."
                group["events"] = events
            if "channel" in data:
                channel = channel_of()
                if not isinstance(channel, (discord.TextChannel, discord.Thread)):
                    return None, "Logs go in a text channel, an announcement channel or a thread."
                problem = log_channel_problem(guild, channel)
                if problem:
                    return None, _plain(problem, guild)
                group["channel_id"] = channel.id
        await logs.save(bot, guild.id, config)
        return {}, None

    if action == "ignoreBots":
        config["ignore_bots"] = bool(data.get("on"))
        await logs.save(bot, guild.id, config)
        return {}, None

    if action == "ignore":
        kind = data.get("kind")
        raw = str(data.get("id") or "")
        if kind not in ("channels", "roles", "members") or not raw.isdigit():
            return None, "bad_request"
        key, target = f"ignored_{kind}", int(raw)
        listed = config[key]
        if not data.get("on"):
            config[key] = [i for i in listed if i != target]
            await logs.save(bot, guild.id, config)
            return {}, None
        if target in listed:
            return {}, None
        if len(listed) >= MAX_IGNORED:
            return None, f"You can ignore up to {MAX_IGNORED} {kind}."
        extra = {}
        if kind == "channels" and guild.get_channel_or_thread(target) is None:
            return None, "That channel is gone."
        if kind == "roles" and guild.get_role(target) is None:
            return None, "That role is gone."
        if kind == "members":
            if guild.get_member(target) is None:
                try:
                    await guild.fetch_member(target)
                except discord.HTTPException:
                    return None, "They have to be in the server."
            extra = {"user": await _person(bot, guild, target)}
        listed.append(target)
        await logs.save(bot, guild.id, config)
        return extra, None

    return None, "bad_request"


# ----------------------------------------------------------------------
# VoiceMaster (/voicemaster menu, setup, reset, panel, moderator, leaderboard)
# ----------------------------------------------------------------------


def _named(guild: discord.Guild, channel_id) -> dict | None:
    channel = guild.get_channel(int(channel_id)) if channel_id else None
    return {"id": str(channel.id), "name": channel.name} if channel else None


async def voicemaster_state(bot, guild_id: int) -> dict | None:
    guild = bot.get_guild(guild_id)
    if guild is None:
        return None
    config = await bot.guildsdb.get_voicemaster(str(guild.id)) or {}
    moderators = await bot.guildsdb.get_voicemaster_moderators(str(guild.id))
    return {
        "enabled": bool(config.get("enabled")),
        "joinToCreate": _named(guild, config.get("jtc_channel_id")),
        "interface": _named(guild, config.get("panel_channel_id")),
        "joinRole": str(config["join_role_id"]) if config.get("join_role_id") else None,
        "lockRole": str(config["lock_role_id"]) if config.get("lock_role_id") else None,
        "name": config.get("default_name") or "",
        "defaultName": DEFAULT_NAME,
        "region": config.get("default_region") or "auto",
        "regions": [{"key": k, "label": label} for k, label in REGIONS.items()],
        "bitrate": config.get("default_bitrate") or DEFAULT_BITRATE,
        "maxBitrate": int(guild.bitrate_limit // 1000),
        "sendInterface": config.get("send_interface") is not False,
        "moderators": [str(r) for r in moderators if guild.get_role(r)],
        "roles": _roles(guild),
        "textChannels": [
            {"id": str(c.id), "name": c.name} for c in guild.text_channels if c.permissions_for(guild.me).send_messages
        ],
    }


async def voicemaster_leaderboard(bot, guild_id: int) -> list[dict] | None:
    """`/voicemaster leaderboard`: the top 100 still in the server, by time spent in voice."""
    guild = bot.get_guild(guild_id)
    if guild is None:
        return None
    rows = []
    for entry in await bot.usersdb.get_voice_leaderboard(str(guild.id), limit=250):
        member = guild.get_member(int(entry["user_id"]))
        if member is None:
            continue  # left: hidden, but their time is kept for when they rejoin
        rows.append(
            {
                "user": {
                    "id": str(member.id),
                    "name": member.name,
                    "avatar": member.avatar.key if member.avatar else None,
                },
                "seconds": int(entry["total_time"]),
            }
        )
        if len(rows) >= 100:
            break
    return rows


async def voicemaster_action(bot, guild_id: int, user_id: int, data: dict) -> tuple[dict | None, str | None]:
    from commands.server.voicemaster import resend_interface, reset_voicemaster, setup_voicemaster, toggle_moderator

    guild = bot.get_guild(guild_id)
    if guild is None:
        return None, "not_found"
    action = data.get("action")
    user = guild.get_member(user_id)
    by = f"{user.name if user else user_id} (dashboard)"
    config = await bot.guildsdb.get_voicemaster(str(guild.id)) or {}

    if action == "setup":
        error = await setup_voicemaster(bot, guild, by)
        return ({}, None) if not error else (None, _plain(error, guild))

    if action == "reset":
        if not config.get("enabled"):
            return None, "VoiceMaster isn't set up here."
        await reset_voicemaster(bot, guild, by)
        return {}, None

    if action == "resend":
        raw = str(data.get("channel") or "")
        target = guild.get_channel(int(raw)) if raw.isdigit() else None
        if raw and not isinstance(target, discord.TextChannel):
            return None, "Pick a text channel."
        channel, error = await resend_interface(bot, guild, target)
        return ({"channel": channel.name}, None) if not error else (None, _plain(error, guild))

    if action == "moderator":
        raw = str(data.get("role") or "")
        role = guild.get_role(int(raw)) if raw.isdigit() else None
        if role is None:
            return None, "That role is gone."
        on = str(role.id) in [str(r) for r in await bot.guildsdb.get_voicemaster_moderators(str(guild.id))]
        if bool(data.get("on")) == on:
            return {}, None
        _, error = await toggle_moderator(bot, guild, role)
        return ({}, None) if not error else (None, _plain(error, guild))

    if action != "settings":
        return None, "bad_request"

    # the /voicemaster menu rows, with the panel's checks
    values = {}
    if "joinRole" in data:
        raw = str(data.get("joinRole") or "")
        role = guild.get_role(int(raw)) if raw.isdigit() else None
        if raw and role is None:
            return None, "That role is gone."
        if role is not None:
            if role.is_default() or role.managed:
                return None, f"@{role.name} can't be given out."
            if not guild.me.guild_permissions.manage_roles:
                return None, "bloob needs Manage Roles to give a join role."
            if role >= guild.me.top_role:
                return None, f"bloob can't give @{role.name}, it's above bloob's highest role."
        values["join_role_id"] = role.id if role else None
    if "lockRole" in data:
        raw = str(data.get("lockRole") or "")
        role = guild.get_role(int(raw)) if raw.isdigit() else None
        if raw and role is None:
            return None, "That role is gone."
        if role is not None and role.managed:
            return None, f"@{role.name} is managed by an integration, pick another role."
        values["lock_role_id"] = role.id if role and not role.is_default() else None
    if "name" in data:
        name = str(data.get("name") or "").strip()
        if len(name) > 100:
            return None, "The name can be up to 100 characters."
        values["default_name"] = name or None
    if "region" in data:
        region = str(data.get("region") or "auto")
        if region not in REGIONS:
            return None, "Pick a region from the list."
        values["default_region"] = None if region == "auto" else region
    if "bitrate" in data:
        highest = int(guild.bitrate_limit // 1000)
        bitrate = data.get("bitrate")
        if not isinstance(bitrate, int) or not 8 <= bitrate <= highest:
            return None, f"Bitrate has to be a number from 8 to {highest}."
        values["default_bitrate"] = bitrate
    if "sendInterface" in data:
        values["send_interface"] = bool(data.get("sendInterface"))
    if not values:
        return None, "bad_request"
    await bot.guildsdb.set_voicemaster(str(guild.id), **values)
    return {}, None
