"""The dashboard's Music page: the player's state and its controls, through bloob's internal API.

`api/routes/music.py` runs these on the bot's event loop. Controls follow the same rules as the slash commands:
you play from a voice channel and control the music from the bot's voice channel (with the DJ role when one is set);
the settings and 24/7 need Manage Server.
"""

from __future__ import annotations

import asyncio
import logging
import re
import urllib.parse

import discord
from services import music_sources as sources
from services.music_player import MAX_VOLUME, REPEAT_MODES, add_spotify_info
from services.music_sources import Track

log = logging.getLogger("bloob.music")

PLAYABLE_HOSTS = ("jiosaavn.com", "soundcloud.com")  # pages a search result or history row may play from
QUEUE_SHOWN = 100


def _plain(text: str, guild: discord.Guild) -> str:
    """A slash reply's markdown as plain text: <#id> -> #name, <@&id> -> @role, no ** or `."""

    def channel(m):
        c = guild.get_channel(int(m.group(1)))
        return f"#{c.name}" if c else "the voice channel"

    def role(m):
        r = guild.get_role(int(m.group(1)))
        return f"@{r.name}" if r else "the DJ role"

    text = re.sub(r"<#(\d+)>", channel, text)
    text = re.sub(r"<@&(\d+)>", role, text)
    return text.replace("**", "").replace("`", "")


def _user(guild: discord.Guild, user_id: int, bot_id: int) -> dict | None:
    if not user_id or user_id == bot_id:
        return None
    m = guild.get_member(user_id)
    if m is None:
        return {"id": str(user_id), "name": "Unknown", "avatar": None}
    return {"id": str(m.id), "name": m.display_name, "avatar": m.display_avatar.url}


def _track(t: Track, guild: discord.Guild, bot_id: int) -> dict:
    return {
        "title": t.title,
        "artist": t.artist,
        "duration": t.duration or 0,
        "artwork": t.artwork or None,
        "link": t.link or None,
        "page": t.page_url if t.page_url.startswith("http") else None,
        "source": t.source or None,
        "autoplay": t.autoplay,
        "requester": _user(guild, t.requester, bot_id),
    }


def _voice(channel) -> dict | None:
    return {"id": str(channel.id), "name": channel.name} if channel else None


async def state(cog, guild_id: int, user_id: int, channel_id: int | None = None) -> dict | None:
    """The player the member sees: the one in ``channel_id`` (the Activity's voice channel), else the one in their
    voice channel, else bloob's own."""
    guild = cog.bot.get_guild(guild_id)
    if guild is None:
        return None
    member = guild.get_member(user_id)
    settings = await cog.get_settings(guild_id)
    player = cog.player_in(guild_id, channel_id) or (cog.player_for(member) if member else None)
    vc = player.vc if player else None
    bot_id = cog.bot.user.id
    blocked = (await cog.control_error(member, player)) if member else "You aren't in this server"
    out = {
        "channel": _voice(vc.channel if vc else None),
        "dj": bool(member) and not blocked and not await cog.dj_error(member, player),
        "yourChannel": _voice(member.voice.channel if member and member.voice else None),
        "control": None if player is None else (_plain(blocked, guild) if blocked else True),
        "volume": player.volume if player else settings["volume"],
        "maxVolume": MAX_VOLUME,
        "autoplay": player.autoplay if player else settings["autoplay"],
        "repeat": player.repeat if player else "off",
        "current": None,
        "queue": [],
        "queued": 0,
    }
    if player:
        if player.current:
            out["current"] = {
                **_track(player.current, guild, bot_id),
                "position": round(player.position, 2),
                "paused": player.paused,
            }
        out["queue"] = [_track(t, guild, bot_id) for t in list(player.queue)[:QUEUE_SHOWN]]
        out["queued"] = len(player.queue)
        if player.autoplay and not player.queue and player.current and player.suggested_for is player.current:
            out["suggestions"] = [_track(t, guild, bot_id) for t in player.suggestions]
        out["loading"] = player.preparing
    return out


ACCESS = ("everyone", "member", "moderator", "owner")


async def settings(cog, guild_id: int) -> dict | None:
    """The Music settings page (Manage Server): what /music menu stores, plus 24/7 and who may use the Player."""
    guild = cog.bot.get_guild(guild_id)
    if guild is None:
        return None
    s = await cog.get_settings(guild_id)
    stay = guild.get_channel(s["stay_channel_id"]) if s["stay_channel_id"] else None
    me = guild.me
    return {
        "djRole": str(s["dj_role_id"]) if s["dj_role_id"] else None,
        "volume": s["volume"],
        "maxVolume": MAX_VOLUME,
        "autoplay": s["autoplay"],
        "maxBitrate": s["max_bitrate"],
        "everyoneControls": s["everyone_controls"],
        "stay": _voice(stay),
        "playerAccess": s["player_access"] if s["player_access"] in ACCESS else "everyone",
        "roles": [
            {"id": str(r.id), "name": r.name, "color": r.color.value}
            for r in reversed(guild.roles)
            if not r.is_default() and not r.managed
        ],
        "voiceChannels": [
            _voice(c)
            for c in guild.voice_channels + guild.stage_channels
            if c.permissions_for(me).connect and c.permissions_for(me).speak
        ],
    }


async def _settings(cog, guild: discord.Guild, member: discord.Member, data: dict) -> str | None:
    if not member.guild_permissions.manage_guild:
        return "You need Manage Server to change music settings"
    values = {}
    if "djRole" in data:
        role = guild.get_role(int(data["djRole"])) if data["djRole"] else None
        if data["djRole"] and role is None:
            return "That role doesn't exist anymore"
        values["dj_role_id"] = role.id if role else None
    if "volume" in data:
        values["volume"] = min(max(int(data["volume"] or 0), 0), MAX_VOLUME)
    if "autoplay" in data:
        values["autoplay"] = bool(data["autoplay"])
    if "maxBitrate" in data:
        values["max_bitrate"] = bool(data["maxBitrate"])
    if "everyoneControls" in data:
        values["everyone_controls"] = bool(data["everyoneControls"])
    if "playerAccess" in data:
        if data["playerAccess"] not in ACCESS:
            return "Unknown choice"
        values["player_access"] = data["playerAccess"]
    if values:
        await cog.update_settings(guild, **values)
    return None


def _suggest(query: str) -> list[str]:
    """YouTube Music's search suggestions ("golden h" -> "golden hour", "golden harry styles")."""
    try:
        data = sources._ytm("music/get_search_suggestions", {"input": query}, timeout=4)
    except Exception:
        return []
    out = []
    for section in data.get("contents") or []:
        for item in (section.get("searchSuggestionsSectionRenderer") or {}).get("contents") or []:
            q = (
                ((item.get("searchSuggestionRenderer") or {}).get("navigationEndpoint") or {}).get("searchEndpoint")
                or {}
            ).get("query")
            if q and q not in out:
                out.append(q)
    return out[:6]


async def search(query: str) -> dict:
    want = sources.Wanted(sources.clean_title(query)[:200])

    async def songs():
        found = await asyncio.to_thread(sources.search_saavn, want, 30)  # 30, so English ones make the top 10
        return sources.english_first(found)[:10] or await asyncio.to_thread(sources.search_soundcloud, want, 8)

    found, suggestions = await asyncio.gather(songs(), asyncio.to_thread(_suggest, query[:100]))
    results = [
        {
            "title": t.title,
            "artist": t.artist,
            "duration": t.duration or 0,
            "artwork": t.artwork or None,
            "page": t.page_url,
            "source": t.source,
        }
        for t in found
        if t.page_url
    ]
    return {"results": results, "suggestions": [q for q in suggestions if q.lower() != query.strip().lower()]}


def _playable(page: str) -> bool:
    host = urllib.parse.urlparse(page).netloc.lower()
    return page.startswith("https://") and any(host == h or host.endswith("." + h) for h in PLAYABLE_HOSTS)


async def _play(cog, guild: discord.Guild, member: discord.Member, data: dict) -> str | None:
    channel = member.voice.channel if member.voice else None
    if channel is None:
        return "Join a voice channel first"
    if error := cog.pick_client(channel)[1]:
        return _plain(error, guild)
    player = cog.player_in(guild.id, channel.id)
    now = bool(data.get("now"))  # play it right away: first in the queue, then skip what's playing
    first = now or bool(data.get("next"))
    if first and player and not player.idle and await cog.dj_error(member, player):
        now = first = False  # playing over the current song is for DJs; everyone else's song joins the queue

    pick = data.get("track") or {}
    if pick.get("page"):
        if not _playable(str(pick["page"])):
            return "That song can't be played"
        item = Track(
            title=str(pick.get("title") or "")[:200],
            artist=str(pick.get("artist") or "")[:200],
            duration=float(pick.get("duration") or 0),
            page_url=str(pick["page"]),
            artwork=str(pick.get("artwork") or ""),
            source="JioSaavn" if "jiosaavn" in pick["page"] else "SoundCloud",
            wanted=sources.Wanted(str(pick.get("title") or ""), str(pick.get("artist") or "")),
        )
        items = [item]
    else:
        query = str(data.get("query") or "").strip()[:300]
        if not query:
            return "Type a song name or a link"
        prefer = player.favorite_artists() if player else []
        try:
            items, _ = await asyncio.to_thread(sources.resolve, query, prefer)
        except Exception:
            log.exception("Lookup failed for %r", query)
            items = []
        if not items:
            return f"Couldn't find anything for {query[:100]}"

    ready = await asyncio.to_thread(sources.make_ready, items[0])
    rest = [sources.as_placeholder(i, member.id) for i in items[1:]]
    if ready is None and not rest:
        return "Couldn't find a playable version of that song"
    if ready is not None:
        ready.requester = member.id
    tracks = ([ready] if ready else []) + rest

    player, error = await cog.join(member)
    if player is None:
        return _plain(error, guild)
    await add_spotify_info(tracks[0])
    player.enqueue(tracks, first=first)
    if now and player.current:
        player.skip()
    return None


async def _stay(cog, guild: discord.Guild, member: discord.Member, on: bool, picked=None) -> str | None:
    if not member.guild_permissions.manage_guild:
        return "You need Manage Server to change 24/7"
    if not on:
        await cog.update_settings(guild, stay_channel_id=None)
        cog._sync_occupancy(guild)
        return None
    vc = guild.voice_client
    if picked:
        channel = guild.get_channel(int(picked))
        if not isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
            return "That voice channel doesn't exist anymore"
        player = cog.players.get((guild.id, cog.bot.user.id))
        if vc and vc.channel and vc.channel.id != channel.id and player and not player.idle:
            return f"bloob is playing in #{vc.channel.name} right now"
    else:
        channel = (vc.channel if vc else None) or (member.voice.channel if member.voice else None)
    if channel is None:
        return "Pick a voice channel for bloob to stay in"
    perms = channel.permissions_for(guild.me)
    if not (perms.connect and perms.speak):
        return f"bloob needs Connect and Speak in #{channel.name}"
    player = await cog.get_player(guild)
    player.text_channel = player.text_channel or channel
    if not (vc and vc.channel and vc.channel.id == channel.id) and await cog.connect(player, channel.id) is None:
        await cog.shutdown(player.key)
        return f"bloob couldn't join #{channel.name}"
    await cog.update_settings(guild, stay_channel_id=channel.id)
    cog._sync_occupancy(guild)
    return None


async def action(cog, guild_id: int, user_id: int, data: dict) -> str | None:
    """Run one control; returns why it didn't happen, or None."""
    guild = cog.bot.get_guild(guild_id)
    member = guild.get_member(user_id) if guild else None
    if member is None:
        return "You aren't in this server"
    kind = data.get("action")
    if kind == "play":
        return await _play(cog, guild, member, data)
    if kind == "stay":
        return await _stay(cog, guild, member, bool(data.get("on")), data.get("channel"))
    if kind == "settings":
        return await _settings(cog, guild, member, data)

    player = cog.player_for(member)
    check = cog.dj_error if kind in ("skipto", "clear") else cog.control_error
    if error := await check(member, player):
        return _plain(error, guild)
    size = len(player.queue)

    def index() -> int | None:
        try:
            i = int(data.get("index"))
        except (TypeError, ValueError):
            return None
        return i if 1 <= i <= size else None

    if kind == "pause":
        player.pause()
    elif kind == "resume":
        player.resume()
    elif kind == "skip":
        if not player.skip():
            return "Nothing is playing"
    elif kind == "back":  # like a music app: restart the song, or the previous one when it just started
        if player.current and player.position > 5:
            await player.seek(0)
        elif player.history:
            previous = player.history.pop()
            player.enqueue([previous], first=True)
            if not player.skip():
                player.wake.set()
        elif player.current:
            await player.seek(0)
    elif kind == "seek":
        if not player.current:
            return "Nothing is playing"
        target = min(max(float(data.get("position") or 0), 0), max((player.current.duration or 0) - 1, 0))
        if not await player.seek(target):
            return "Couldn't seek this song"
    elif kind == "repeat":
        mode = data.get("mode")
        if mode not in REPEAT_MODES:
            return "Unknown repeat mode"
        player.repeat = mode
    elif kind == "shuffle":
        player.shuffle()
    elif kind == "volume":
        volume = int(data.get("volume") or 0)
        await cog.update_settings(guild, volume=min(max(volume, 0), MAX_VOLUME))
    elif kind == "remove":
        if (i := index()) is None:
            return "That song isn't in the queue anymore"
        player.remove(i)
    elif kind == "move":
        i, to = index(), int(data.get("to") or 0)
        if i is None or not 1 <= to <= size:
            return "That song isn't in the queue anymore"
        player.move(i, to)
    elif kind == "skipto":
        if (i := index()) is None:
            return "That song isn't in the queue anymore"
        player.skip_to(i)
    elif kind == "clear":
        player.clear()
    elif kind == "leave":
        if player.client is cog.bot and (await cog.get_settings(guild.id))["stay_channel_id"]:
            await cog.update_settings(guild, stay_channel_id=None)
        await cog.shutdown(player.key)
        return None
    else:
        return "Unknown action"
    await cog.refresh_card(player.key)
    return None


async def people(cog, guild_id: int, user_id: int, channel_id: int | None = None) -> list[str] | None:
    """Who is in the member's voice channel (or the one their player is in): the history shows their songs."""
    guild = cog.bot.get_guild(guild_id)
    member = guild.get_member(user_id) if guild else None
    if member is None:
        return None
    channel = guild.get_channel(channel_id) if channel_id else None
    if not isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
        channel = member.voice.channel if member.voice else None
    if channel is None and (player := cog.player_for(member)) and player.channel_id:
        channel = guild.get_channel(player.channel_id)
    return [str(m.id) for m in channel.members if not m.bot] if channel else []
