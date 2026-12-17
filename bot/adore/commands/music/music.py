"""Music: /play, /skip, /volume, /disconnect, /queue …, /music menu.

Playback is ``services.music_player`` (ported from the standalone bloop music
bot); this file is the slash commands, the now-playing card and the queue view.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import re
import time
from typing import Literal

import discord
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, ordinal
from handlers.permission import bot_missing
from services import music_sources as sources
from services.music_player import MAX_VOLUME, REPEAT_MODES, MusicPlayer, add_spotify_info
from services.music_sources import Track
from utils.setup import emote, hybrid

log = logging.getLogger("bloob.music")

LEAVE_DELAY = 10  # seconds alone in voice before leaving
SEEK_STEP = 10  # seconds the card's rewind/forward buttons jump
PER_PAGE = 5  # tracks per queue page (5 keeps the view at 28 of Discord's 40 components)
NO_TRACKS = "No **tracks** are in the queue."
DEFAULTS = {
    "dj_role_id": None,
    "volume": 100,
    "autoplay": True,
    "max_bitrate": False,
    "artists": {},
    "stay_channel_id": None,
    "player_access": "everyone",
    "everyone_controls": False,
}
HISTORY_KEEP = 200  # songs per server in guild_music_history
RESUME_KEY = "music:resume"  # every player's song, position and queue, so a restart picks the music back up
RESUME_EVERY = 5  # seconds between saves
RESUME_TTL = 1800  # a snapshot older than this isn't resumed
TRACK_FIELDS = ("title", "artist", "duration", "page_url", "source", "saavn_id", "language", "requester", "artwork")
TRACK_FIELDS += ("link", "autoplay", "via")
REPEAT_TEXT = {"off": "Stopped **repeating**", "queue": "Now repeating the **queue**"}


# --------------------------------------------------------------------------
# Formatting
# --------------------------------------------------------------------------


def fmt_time(seconds: float) -> str:
    seconds = int(seconds or 0)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"


def fmt_length(seconds: float) -> str:
    """4 mins, 32 secs"""
    seconds = int(seconds or 0)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    parts = [(h, "hour"), (m, "min"), (s, "sec")]
    shown = [f"{n} {word}{'' if n == 1 else 's'}" for n, word in parts if n]
    return ", ".join(shown) or "0 secs"


def parse_time(text: str) -> float | None:
    """'4:17', '1:02:03', '90' or '90s' -> seconds."""
    text = (text or "").strip().lower().removesuffix("s")
    if not re.fullmatch(r"\d+(:\d{1,2}){0,2}", text):
        return None
    seconds = 0
    for part in text.split(":"):
        seconds = seconds * 60 + int(part)
    return float(seconds)


def safe(text: str, limit: int = 80) -> str:
    """Title text that can't break the inline code or link markdown around it."""
    text = (text or "").replace("`", "'").replace("[", "(").replace("]", ")").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def track_url(track: Track) -> str:
    """The song's Spotify link; never where the audio comes from (JioSaavn, SoundCloud)."""
    return track.link


def title_link(track: Track) -> str:
    """[`misery.`](https://open.spotify.com/track/…)"""
    url = track_url(track)
    return f"[`{safe(track.title)}`]({url})" if url else f"`{safe(track.title)}`"


def card(text: str) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView()
    view.add_item(discord.ui.Container(discord.ui.TextDisplay(text)))
    return view


class OpenPlayer(discord.ui.DynamicItem[discord.ui.Button], template=r"bloob:music:open"):
    """Opens bloob's music Activity (the Player) in the clicker's voice channel."""

    def __init__(self):
        super().__init__(discord.ui.Button(label="Open player", custom_id="bloob:music:open"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        await launch_player(interaction)


async def launch_player(interaction: discord.Interaction) -> None:
    try:
        await interaction.response.launch_activity()
    except discord.HTTPException:
        await answer(interaction, "Discord couldn't open the **player** here", warn=True)


def _line(user: discord.abc.User, text: str, warn: bool) -> str:
    return f"{emote.warn} {user.mention}: {text}" if warn else f"{user.mention}: {text}"


async def reply(
    ctx: commands.Context, text: str, *, warn: bool = False, view: discord.ui.LayoutView | None = None
) -> None:
    """<@user>: text, in a container."""
    view = view or card(_line(ctx.author, text, warn))
    try:
        await ctx.send(view=view, allowed_mentions=ALLOWED_MENTIONS)
    except discord.HTTPException:
        if (
            ctx.interaction is None
            or ctx.interaction.response.type is not discord.InteractionResponseType.launch_activity
        ):
            raise
        await ctx.channel.send(view=view, allowed_mentions=ALLOWED_MENTIONS)  # /play opened the player instead


async def answer(interaction: discord.Interaction, text: str, *, warn: bool = False, ephemeral: bool = True) -> None:
    """``reply`` for buttons and forms."""
    kwargs = {"view": card(_line(interaction.user, text, warn)), "ephemeral": ephemeral}
    kwargs["allowed_mentions"] = ALLOWED_MENTIONS
    if interaction.response.is_done():
        await interaction.followup.send(**kwargs)
    else:
        await interaction.response.send_message(**kwargs)


def _meta(track: Track) -> str:
    """'Artist • <@requester>' (either part may be missing)."""
    parts = [safe(track.artist, 100) if track.artist else "", f"<@{track.requester}>" if track.requester else ""]
    return " • ".join(p for p in parts if p)


def now_playing_block(player: MusicPlayer) -> discord.ui.Item:
    """### Now Playing, the title, artist • requester, `1:49/2:46`, cover on the right."""
    track = player.current
    url = track_url(track)
    title = f"**[{safe(track.title, 100)}]({url})**" if url else f"**{safe(track.title, 100)}**"
    clock = f"`{fmt_time(player.position)}/{fmt_time(track.duration)}`" if track.duration else ""
    if player.paused:
        clock = f"{clock} • Paused" if clock else "Paused"
    lines = ["### Now Playing", title]
    if meta := _meta(track):
        lines.append(f"-# {meta}")
    if clock:
        lines.append(f"-# {clock}")
    text = discord.ui.TextDisplay("\n".join(lines))
    if track.artwork:
        return discord.ui.Section(text, accessory=discord.ui.Thumbnail(track.artwork))
    return text


# --------------------------------------------------------------------------
# Now-playing card
# --------------------------------------------------------------------------


class NowPlayingView(discord.ui.LayoutView):
    """Posted when a track starts: the track, who queued it, and the controls."""

    def __init__(self, cog: Music, player: MusicPlayer, track: Track):
        super().__init__(timeout=None)
        self.cog = cog
        self.player = player
        self.track = track
        self.message: discord.Message | None = None
        self.build()

    def build(self, *, controls: bool = True) -> None:
        self.clear_items()
        track = self.track
        text = f"Now playing {title_link(track)}"
        if track.artist:
            text += f" by **{safe(track.artist, 100)}**"
        meta = [f"Queued by <@{track.requester}>"] if track.requester else []
        if controls and track.duration:
            left = track.duration - (self.player.position if self.player.current is track else 0)
            meta.append(f"{fmt_time(max(left, 0))} remaining")
        if meta:
            text += "\n> -# " + " • ".join(meta)
        children: list[discord.ui.Item] = [discord.ui.TextDisplay(text)]
        if controls:
            paused = self.player.paused
            children.append(
                discord.ui.ActionRow(
                    self._button(emote.music_rewind, self.rewind),
                    self._button(emote.music_resume if paused else emote.music_pause, self.toggle),
                    self._button(emote.music_forward, self.forward),
                    self._button(emote.music_skip, self.skip),
                    self._button(emote.music_loop, self.loop),
                )
            )
        self.add_item(discord.ui.Container(*children))

    @staticmethod
    def _button(emoji: str, callback) -> discord.ui.Button:
        button = discord.ui.Button(emoji=emoji, style=discord.ButtonStyle.secondary)
        button.callback = callback
        return button

    async def _player(self, interaction: discord.Interaction) -> MusicPlayer | None:
        """The player, if this track is still on and the clicker may control it."""
        if self.cog.players.get(self.player.key) is not self.player or self.player.current is not self.track:
            await answer(interaction, f"{title_link(self.track)} isn't playing anymore", warn=True)
            return None
        error = await self.cog.control_error(interaction.user, self.player)
        if error:
            await answer(interaction, error, warn=True)
            return None
        return self.player

    async def _seek(self, interaction: discord.Interaction, target: float) -> None:
        await interaction.response.defer()
        await self.player.seek(target)
        self.build()
        await interaction.edit_original_response(view=self)

    async def rewind(self, interaction: discord.Interaction) -> None:
        if player := await self._player(interaction):
            await self._seek(interaction, max(player.position - SEEK_STEP, 0))

    async def forward(self, interaction: discord.Interaction) -> None:
        if player := await self._player(interaction):
            target = player.position + SEEK_STEP
            if self.track.duration and target >= self.track.duration - 1:
                player.skip()
                await interaction.response.defer()
                return
            await self._seek(interaction, target)

    async def toggle(self, interaction: discord.Interaction) -> None:
        if player := await self._player(interaction):
            if not player.pause():
                player.resume()
            self.build()
            await interaction.response.edit_message(view=self)

    async def skip(self, interaction: discord.Interaction) -> None:
        if player := await self._player(interaction):
            player.skip()
            await interaction.response.defer()

    async def loop(self, interaction: discord.Interaction) -> None:
        if player := await self._player(interaction):
            player.repeat = REPEAT_MODES[(REPEAT_MODES.index(player.repeat) + 1) % len(REPEAT_MODES)]
            await answer(interaction, repeat_text(player))


def repeat_text(player: MusicPlayer) -> str:
    if player.repeat == "track":
        return f"Now repeating {title_link(player.current)}" if player.current else "Now repeating the **track**"
    return REPEAT_TEXT[player.repeat]


# --------------------------------------------------------------------------
# Queue view
# --------------------------------------------------------------------------


class SkipToForm(discord.ui.Modal):
    def __init__(self, queue_view: QueueView):
        super().__init__(title="Skip to a track", timeout=180)
        self.queue_view = queue_view
        self.box = discord.ui.TextInput(placeholder="1", max_length=4)
        count = len(queue_view.player.queue)
        self.add_item(
            discord.ui.Label(text="Position", description=f"The track's number, from 1 to {count}", component=self.box)
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        view = self.queue_view
        error = await view.cog.control_error(interaction.user, view.player)
        if error:
            return await answer(interaction, error, warn=True)
        raw = (self.box.value or "").strip()
        count = len(view.player.queue)
        if not raw.isdigit() or not 1 <= int(raw) <= count:
            return await answer(interaction, f"Pick a number from **1** to **{count}**", warn=True)
        view.player.skip_to(int(raw))
        view.page = 0
        view.build()
        await interaction.response.edit_message(view=view)


class QueueView(discord.ui.LayoutView):
    """/queue view: now playing, the queued tracks with a remove button each, and paging."""

    def __init__(self, cog: Music, player: MusicPlayer, author_id: int):
        super().__init__(timeout=180)
        self.cog = cog
        self.player = player
        self.author_id = author_id
        self.page = 0
        self.history = False  # showing recently played tracks instead of the queue
        self.message: discord.Message | None = None
        self.build()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await answer(
            interaction, "Only whoever opened this queue can use it, open your own with `/queue view`", warn=True
        )
        return False

    async def on_timeout(self) -> None:
        if self.message is None:
            return
        for item in self.walk_children():
            if hasattr(item, "disabled"):
                item.disabled = True
        try:
            await self.message.edit(view=self)
        except discord.HTTPException:
            pass

    def _entries(self) -> list[Track]:
        return list(reversed(self.player.history)) if self.history else list(self.player.queue)

    def build(self) -> None:
        self.clear_items()
        player = self.player
        entries = self._entries()
        pages = max(1, math.ceil(len(entries) / PER_PAGE))
        self.page %= pages
        start = self.page * PER_PAGE

        children: list[discord.ui.Item] = []
        if player.current:
            children += [now_playing_block(player), discord.ui.Separator()]
        for number, track in enumerate(entries[start : start + PER_PAGE], start + 1):
            text = f"`{number}` **{safe(track.title)}**"
            if track.duration:
                text += f" `{fmt_time(track.duration)}`"
            if meta := _meta(track):
                text += f"\n-# {meta}"
            if self.history:
                children.append(discord.ui.TextDisplay(text))
            else:
                trash = discord.ui.Button(emoji=emote.music_trash, style=discord.ButtonStyle.secondary)
                trash.callback = self._remover(track)
                children.append(discord.ui.Section(discord.ui.TextDisplay(text), accessory=trash))

        page = f" • Page {self.page + 1}/{pages}" if pages > 1 else ""
        if self.history:
            footer = f"Tracks played: **{len(entries)}**{page}" if entries else "No tracks have been played yet."
        else:
            footer = (
                f"Tracks in queue: **{len(entries)}** • Length: **{fmt_length(player.remaining())}**{page}"
                if entries
                else "No tracks are in the queue."
            )
        children.append(discord.ui.TextDisplay(f"-# {footer}"))

        if player.queue or player.history:
            single = pages == 1
            children += [
                discord.ui.Separator(),
                discord.ui.ActionRow(
                    self._button(emote.nav_left, self.previous_page, disabled=single),
                    self._button(emote.nav_right, self.next_page, disabled=single),
                    self._button(emote.music_skipto, self.skip_to, disabled=self.history or not player.queue),
                    self._button(emote.music_history, self.toggle_history),
                    self._button(emote.nav_cancel, self.close, style=discord.ButtonStyle.danger),
                ),
            ]
        self.add_item(discord.ui.Container(*children))

    @staticmethod
    def _button(emoji, callback, *, disabled=False, style=discord.ButtonStyle.secondary) -> discord.ui.Button:
        button = discord.ui.Button(emoji=emoji, style=style, disabled=disabled)
        button.callback = callback
        return button

    async def _redraw(self, interaction: discord.Interaction) -> None:
        self.build()
        await interaction.response.edit_message(view=self)

    def _remover(self, track: Track):
        async def callback(interaction: discord.Interaction) -> None:
            error = await self.cog.control_error(interaction.user, self.player)
            if error:
                return await answer(interaction, error, warn=True)
            index = next((i for i, t in enumerate(self.player.queue) if t is track), None)
            if index is None:
                return await answer(interaction, f"{title_link(track)} already left the **queue**", warn=True)
            self.player.remove(index + 1)
            await self._redraw(interaction)

        return callback

    async def previous_page(self, interaction: discord.Interaction) -> None:
        self.page -= 1
        await self._redraw(interaction)

    async def next_page(self, interaction: discord.Interaction) -> None:
        self.page += 1
        await self._redraw(interaction)

    async def skip_to(self, interaction: discord.Interaction) -> None:
        error = await self.cog.control_error(interaction.user, self.player)
        if error:
            return await answer(interaction, error, warn=True)
        if not self.player.queue:
            return await answer(interaction, NO_TRACKS, warn=True)
        await interaction.response.send_modal(SkipToForm(self))

    async def toggle_history(self, interaction: discord.Interaction) -> None:
        self.history = not self.history
        self.page = 0
        await self._redraw(interaction)

    async def close(self, interaction: discord.Interaction) -> None:
        self.stop()
        await interaction.response.defer()
        await interaction.delete_original_response()


# --------------------------------------------------------------------------
# Cog
# --------------------------------------------------------------------------


class Music(commands.Cog):
    """Play music in voice channels."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.players: dict[tuple[int, int], MusicPlayer] = {}  # (guild id, id of the bot in voice) -> player
        self.settings: dict[int, dict] = {}
        self.cards: dict[tuple[int, int], NowPlayingView] = {}
        self._leave_tasks: dict[tuple[int, int], asyncio.Task] = {}
        self.workers: list[discord.Client] = []  # voice-only music bots, used when bloob is busy

    async def cog_load(self) -> None:
        self.bot.add_dynamic_items(OpenPlayer)
        for token in filter(None, (t.strip() for t in os.getenv("MUSIC_WORKER_TOKENS", "").split(","))):
            worker = discord.Client(
                intents=discord.Intents(guilds=True, voice_states=True),
                member_cache_flags=discord.MemberCacheFlags.from_intents(discord.Intents(voice_states=True)),
                activity=discord.CustomActivity(name="bloob.lol"),  # the same status as bloob (events/presence.py)
            )
            self.workers.append(worker)
            asyncio.create_task(self._run_worker(worker, token))
        self._saver = asyncio.create_task(self._startup())

    async def _run_worker(self, worker: discord.Client, token: str) -> None:
        try:
            await worker.start(token)
        except Exception:
            log.exception("A music worker couldn't log in")

    async def cog_unload(self) -> None:
        self._saver.cancel()  # keep the last snapshot: a reload resumes from it
        for key in list(self.players):
            await self.shutdown(key)
        for worker in self.workers:
            await worker.close()

    # -- players: bloob first, then its music workers ----------------------------

    def guild_players(self, guild_id: int) -> list[MusicPlayer]:
        return [p for p in self.players.values() if p.guild_id == guild_id]

    def player_in(self, guild_id: int, channel_id: int | None) -> MusicPlayer | None:
        """The player in that voice channel, if one is."""
        return next((p for p in self.guild_players(guild_id) if channel_id and p.channel_id == channel_id), None)

    def player_for(self, member: discord.Member) -> MusicPlayer | None:
        """The player in the member's voice channel, else bloob's own (or any) player in the server."""
        channel = member.voice.channel if member.voice else None
        return (
            self.player_in(member.guild.id, channel.id if channel else None)
            or self.players.get((member.guild.id, self.bot.user.id))
            or next(iter(self.guild_players(member.guild.id)), None)
        )

    def pick_client(self, channel) -> tuple[discord.Client | None, str | None]:
        """Which bot plays in ``channel``: the one already there, bloob when free, else a free worker."""
        guild_id = channel.guild.id
        if player := self.player_in(guild_id, channel.id):
            return player.client, None
        stay = self.settings.get(guild_id, {}).get("stay_channel_id")
        no_perms = False
        for client in [self.bot, *(w for w in self.workers if w.is_ready())]:
            guild = client.get_guild(guild_id)
            if guild is None:
                continue
            player = self.players.get((guild_id, client.user.id))
            if player and (not player.idle or (stay and player.channel_id == stay)):
                continue  # busy elsewhere (an idle 24/7 player stays put)
            here = guild.get_channel(channel.id)
            perms = here.permissions_for(guild.me) if here else None
            if perms and perms.connect and perms.speak:
                return client, None
            no_perms = no_perms or client is self.bot
        if no_perms:
            return None, bot_missing("connect", "speak", channel=channel, action="play music")
        return None, "Every **music bot** is busy in another voice channel right now"

    # -- settings ----------------------------------------------------------------

    async def get_settings(self, guild_id: int) -> dict:
        settings = self.settings.get(guild_id)
        if settings is None:
            row = None
            if self.bot.guildsdb:
                try:
                    row = await self.bot.guildsdb.get_music(str(guild_id))
                except Exception:
                    log.exception("Could not load music settings for %s", guild_id)
            settings = dict(DEFAULTS)
            settings.update({k: v for k, v in (row or {}).items() if k in DEFAULTS and v is not None})
            self.settings[guild_id] = settings
        return settings

    async def update_settings(self, guild: discord.Guild, **values) -> None:
        """Save settings and apply them to the player that's running, if any."""
        if self.bot.guildsdb:
            await self.bot.guildsdb.set_music(str(guild.id), **values)
        (await self.get_settings(guild.id)).update(values)
        for player in self.guild_players(guild.id):
            if "volume" in values:
                await player.set_volume(values["volume"])
            if "autoplay" in values:
                player.autoplay = values["autoplay"]
                player.auto_next = None
                player.wake.set()
            channel = guild.get_channel(player.channel_id) if player.channel_id else None
            if values.get("max_bitrate") and channel:
                await self._max_bitrate(channel)

    async def save_artists(self, player: MusicPlayer) -> None:
        top = dict(sorted(player.artists.items(), key=lambda kv: -kv[1])[:100])
        (await self.get_settings(player.guild_id))["artists"] = top
        if not self.bot.guildsdb:
            return
        try:
            await self.bot.guildsdb.set_music(str(player.guild_id), artists=top)
        except Exception:
            log.exception("Could not save music artists for %s", player.guild_id)

    async def save_history(self, guild_id: int, track: Track) -> None:
        """File a finished song for the dashboard's history, keeping the newest HISTORY_KEEP."""
        if not self.bot.pg:
            return
        try:
            await self.bot.pg.execute(
                """INSERT INTO guild_music_history (guild_id, title, artist, duration, artwork, page_url, link, requester)
                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8)""",
                guild_id,
                track.title,
                track.artist,
                float(track.duration or 0),
                track.artwork,
                track.page_url,
                track.link,
                None if track.autoplay else track.requester or None,  # autoplay picks have no requester
            )
            await self.bot.pg.execute(
                """DELETE FROM guild_music_history WHERE guild_id = $1 AND id < (
                     SELECT id FROM guild_music_history WHERE guild_id = $1 ORDER BY id DESC OFFSET $2 LIMIT 1)""",
                guild_id,
                HISTORY_KEEP - 1,
            )
        except Exception:
            log.exception("Could not save music history for %s", guild_id)

    # -- resuming after a restart ---------------------------------------------------

    async def _startup(self) -> None:
        """Resume what was playing before the restart, rejoin 24/7 channels, then keep saving every player."""
        await self.bot.wait_until_ready()
        try:
            await self._resume()
        except Exception:
            log.exception("Could not resume the music")
        await self._rejoin_stays()
        while True:
            await asyncio.sleep(RESUME_EVERY)
            if getattr(self.bot, "is_shutting_down", False):  # closing disconnects voice: keep the last snapshot
                return
            try:
                await self._save_players()
            except Exception:
                log.exception("Could not save the music players")

    @staticmethod
    def _dump(track: Track, start: float = 0.0) -> dict:
        return {**{f: getattr(track, f) for f in TRACK_FIELDS}, "start": round(start, 1)}

    @staticmethod
    def _load(data: dict) -> Track:
        track = Track(**{f: data[f] for f in TRACK_FIELDS if f in data}, start=float(data.get("start") or 0))
        track.wanted = sources.Wanted(track.title, track.artist, track.duration)  # dead link: search for it
        return track

    async def _save_players(self) -> None:
        redis = getattr(self.bot, "redis", None)
        if not redis:
            return
        snapshot = []
        for player in self.players.values():
            vc = player.vc
            if not vc or not vc.channel or player.idle:
                continue
            card = self.cards.get(player.key)
            current = player.current
            snapshot.append(
                {
                    "guild": player.guild_id,
                    "bot": player.client.user.id,
                    "channel": vc.channel.id,
                    "text": getattr(player.text_channel, "id", None),
                    "card": [card.message.channel.id, card.message.id] if card and card.message else None,
                    "repeat": player.repeat,
                    "current": self._dump(current, player.position) if current else None,
                    "queue": [self._dump(t, t.start) for t in list(player.queue)[: sources.PLAYLIST_LIMIT]],
                    "history": [self._dump(t) for t in list(player.history)[-10:]],
                }
            )
        await redis.set(RESUME_KEY, {"at": time.time(), "players": snapshot}, ttl=RESUME_TTL)

    async def _resume(self) -> None:
        """Rejoin every voice channel music was playing in and carry on from the same spot."""
        redis = getattr(self.bot, "redis", None)
        saved = await redis.get(RESUME_KEY) if redis else None
        if not isinstance(saved, dict) or time.time() - float(saved.get("at") or 0) > RESUME_TTL:
            return
        for entry in saved.get("players") or []:
            client = next((c for c in [self.bot, *self.workers] if c.user and c.user.id == entry["bot"]), None)
            if client is None:  # a worker still logging in
                for worker in self.workers:
                    try:
                        await asyncio.wait_for(worker.wait_until_ready(), 60)
                    except (TimeoutError, RuntimeError):  # never logged in
                        continue
                    if worker.user.id == entry["bot"]:
                        client = worker
                        break
            guild = client.get_guild(entry["guild"]) if client else None
            listening = self.bot.get_channel(entry["channel"])
            if guild is None or listening is None or not any(not m.bot for m in listening.members):
                continue  # gone, or nobody left to listen
            if entry.get("card"):
                try:  # the old card's buttons died with the restart; a new one is posted
                    await self.bot.http.delete_message(*entry["card"])
                except discord.HTTPException:
                    pass
            player = await self.get_player(guild, client)
            player.text_channel = self.bot.get_channel(entry.get("text") or 0) or listening
            player.repeat = entry.get("repeat") if entry.get("repeat") in REPEAT_MODES else "off"
            player.history.extend(self._load(t) for t in entry.get("history") or [])
            player.last = player.history[-1] if player.history else None
            if await self.connect(player, listening.id) is None:
                await self.shutdown(player.key)
                continue
            tracks = [self._load(t) for t in ([entry["current"]] if entry.get("current") else []) + entry["queue"]]
            if tracks:
                player.enqueue(tracks)
            else:
                player.wake.set()  # nothing queued: autoplay carries on from the last song
            self._sync_occupancy(self.bot.get_guild(guild.id))
            log.info("Resumed the music in #%s (%s songs)", listening.name, len(tracks))

    # -- 24/7 ------------------------------------------------------------------------

    async def _rejoin_stays(self) -> None:
        """After a restart, go back to every voice channel set to 24/7."""
        if not self.bot.pg:
            return
        try:
            rows = await self.bot.pg.fetch(
                "SELECT guild_id, stay_channel_id FROM guild_music WHERE stay_channel_id IS NOT NULL"
            )
        except Exception:
            log.exception("Could not load 24/7 channels")
            return
        for row in rows:
            guild = self.bot.get_guild(row["guild_id"])
            channel = guild.get_channel(row["stay_channel_id"]) if guild else None
            if channel is None or guild.voice_client:
                continue
            player = await self.get_player(guild)
            player.text_channel = player.text_channel or channel
            if await self.connect(player, channel.id) is None:
                await self.shutdown(player.key)

    # -- voice -------------------------------------------------------------------

    async def get_player(self, guild: discord.Guild, client: discord.Client | None = None) -> MusicPlayer:
        client = client or self.bot
        key = (guild.id, client.user.id)
        player = self.players.get(key)
        if player is None:
            settings = await self.get_settings(guild.id)
            player = self.players.get(key)  # another /play may have made one while settings loaded
            if player is None:
                player = self.players[key] = MusicPlayer(self, guild, settings, client)
        return player

    async def connect(self, player: MusicPlayer, channel_id: int) -> discord.VoiceClient | None:
        """Join (or move to) ``channel_id`` for ``player``."""
        guild = player.guild
        channel = guild.get_channel(channel_id) if guild else None
        if not isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
            return None
        vc = guild.voice_client
        try:
            if vc is None:
                vc = await channel.connect(self_deaf=True, timeout=30)
                log.info("Joined #%s in %s", channel.name, guild.name)
            elif vc.channel is None or vc.channel.id != channel.id:
                await vc.move_to(channel)
        except Exception:
            log.exception("Could not join #%s (%s)", channel.name, channel_id)
            return None
        player.channel_id = channel.id
        if (await self.get_settings(guild.id))["max_bitrate"] and (mine := self.bot.get_channel(channel.id)):
            await self._max_bitrate(mine)
        return vc

    async def _max_bitrate(self, channel: discord.VoiceChannel | discord.StageChannel) -> None:
        limit = int(channel.guild.bitrate_limit)
        if channel.bitrate >= limit or not channel.permissions_for(channel.guild.me).manage_channels:
            return
        try:
            await channel.edit(bitrate=limit, reason="Music: max bitrate")
        except discord.HTTPException as e:
            log.warning("Could not raise the bitrate of #%s: %s", channel.name, e)

    async def shutdown(self, key: tuple[int, int]) -> None:
        """Stop the player, retire its card and leave voice. ``key`` is (guild id, id of the bot in voice)."""
        self._cancel_leave(key)
        player = self.players.pop(key, None)
        if player:
            player.close()
        await self._retire_card(key)
        client = (
            player.client
            if player
            else next((c for c in [self.bot, *self.workers] if c.user and c.user.id == key[1]), None)
        )
        guild = client.get_guild(key[0]) if client else None
        vc = guild.voice_client if guild else None
        if vc:
            await self.set_status(client, vc.channel, None)
            try:
                await vc.disconnect(force=True)
            except Exception:
                log.exception("Disconnect failed in %s", key[0])

    def _voice_error(self, ctx: commands.Context) -> str | None:
        """Why the author can't start music right now (checked before joining)."""
        channel = ctx.author.voice.channel if ctx.author.voice else None
        if channel is None:
            return "Join a **voice channel** first"
        return self.pick_client(channel)[1]

    async def join(self, member: discord.Member, text_channel=None) -> tuple[MusicPlayer | None, str | None]:
        """The player for the member's voice channel, joining with bloob or a free worker."""
        channel = member.voice.channel if member.voice else None
        if channel is None:
            return None, "Join a **voice channel** first"
        client, error = self.pick_client(channel)
        if client is None:
            return None, error
        player = await self.get_player(member.guild, client)
        if text_channel is not None:
            player.text_channel = text_channel
        player.text_channel = player.text_channel or channel  # now-playing cards go to the voice channel's chat
        vc = player.vc
        if vc and vc.channel and vc.channel.id == channel.id:
            player.channel_id = channel.id
        elif await self.connect(player, channel.id) is None:
            if player.idle:
                await self.shutdown(player.key)
            return None, "I couldn't join your **voice channel**"
        self._sync_occupancy(member.guild)
        return player, None

    def _listening(self, member, player: MusicPlayer | None):
        """(bloob's copy of the member, the player's voice channel), or (member, None) when nothing plays."""
        guild = self.bot.get_guild(player.guild_id) if player else None
        vc = player.vc if player else None
        if guild is None or not vc or not vc.channel or self.players.get(player.key) is not player:
            return member, None
        return guild.get_member(member.id) or member, guild.get_channel(vc.channel.id)

    async def control_error(self, member: discord.Member, player: MusicPlayer | None) -> str | None:
        """Why ``member`` can't skip, pause or edit the queue (None when they can)."""
        member, channel = self._listening(member, player)
        if channel is None:
            return NO_TRACKS
        if not member.voice or not member.voice.channel or member.voice.channel.id != channel.id:
            return f"Join {channel.mention} to control the music"
        settings = await self.get_settings(channel.guild.id)
        role_id = None if settings["everyone_controls"] else settings["dj_role_id"]
        if role_id and member.get_role(role_id) is None and not member.guild_permissions.manage_guild:
            listeners = [m for m in channel.members if not m.bot]
            if listeners != [member]:  # alone with the bot, anyone may
                return f"You need the <@&{role_id}> role to control the music"
        return None

    async def dj_error(self, member: discord.Member, player: MusicPlayer | None) -> str | None:
        """Why ``member`` can't play a song right away or clear the queue: that's for admins, the voice
        channel's VoiceMaster owner, VoiceMaster moderators and the DJ role (or whoever is alone with the bot)."""
        member, channel = self._listening(member, player)
        if channel is None:
            return NO_TRACKS
        if not member.voice or not member.voice.channel or member.voice.channel.id != channel.id:
            return f"Join {channel.mention} to control the music"
        settings = await self.get_settings(channel.guild.id)
        if settings["everyone_controls"]:
            return None
        perms = member.guild_permissions
        role_id = settings["dj_role_id"]
        if perms.administrator or perms.manage_guild or (role_id and member.get_role(role_id)):
            return None
        if [m for m in channel.members if not m.bot] == [member]:
            return None
        db = self.bot.guildsdb
        if db:
            try:
                owned = await db.get_voicemaster_channel(str(channel.guild.id), channel.id)
                if (owned and int(owned.get("owner_id") or 0) == member.id) or await db.is_voicemaster_moderator(
                    member
                ):
                    return None
            except Exception:
                log.exception("Could not check VoiceMaster for %s", channel.id)
        return "Only the **channel owner**, **DJs** and **admins** can do that"

    async def _controls(self, ctx: commands.Context, dj: bool = False) -> MusicPlayer | None:
        """The author's player when they may control it; otherwise replies why."""
        player = self.player_for(ctx.author)
        error = await (self.dj_error if dj else self.control_error)(ctx.author, player)
        if error:
            await reply(ctx, error, warn=True)
            return None
        return player

    # -- leaving an empty channel ---------------------------------------------------

    def _cancel_leave(self, key: tuple[int, int]) -> None:
        task = self._leave_tasks.pop(key, None)
        if task and not task.done():
            task.cancel()

    def _sync_occupancy(self, guild: discord.Guild) -> None:
        """Leave a voice channel a little after the last person does (24/7 stays alone too)."""
        stay = self.settings.get(guild.id, {}).get("stay_channel_id")
        for player in self.guild_players(guild.id):
            vc = player.vc
            if not vc or not vc.channel:
                self._cancel_leave(player.key)
            elif (stay == vc.channel.id and player.client is self.bot) or any(not m.bot for m in vc.channel.members):
                self._cancel_leave(player.key)
            elif player.key not in self._leave_tasks:
                self._leave_tasks[player.key] = asyncio.create_task(self._leave_later(player))

    async def _leave_later(self, player: MusicPlayer) -> None:
        try:
            await asyncio.sleep(LEAVE_DELAY)
        except asyncio.CancelledError:
            return
        if self._leave_tasks.get(player.key) is asyncio.current_task():
            self._leave_tasks.pop(player.key, None)
        vc = player.vc
        if (
            self.players.get(player.key) is player
            and vc
            and vc.channel
            and not any(not m.bot for m in vc.channel.members)
        ):
            log.info("Leaving empty voice channel in %s", player.guild_id)
            await self.shutdown(player.key)

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after):
        guild = member.guild
        player = self.players.get((guild.id, member.id))  # bloob or a worker moved
        if player is not None:
            if after.channel is None:
                if not player.recovering:  # kicked or disconnected by someone
                    await self.shutdown(player.key)
                return
            player.channel_id = after.channel.id
        if self.guild_players(guild.id):
            self._sync_occupancy(guild)

    # -- cards ---------------------------------------------------------------------

    async def now_playing(self, player: MusicPlayer, track: Track) -> None:
        """Post the now-playing card, replacing the previous one."""
        channel = player.text_channel
        if channel is None or self.players.get(player.key) is not player:
            return
        await self._retire_card(player.key, delete=True)
        vc = player.vc
        if vc:
            await self.set_status(player.client, vc.channel, f"{emote.music} {track.title}")
        view = NowPlayingView(self, player, track)
        try:
            view.message = await channel.send(view=view, allowed_mentions=ALLOWED_MENTIONS)
        except discord.HTTPException as e:
            log.warning("Could not post now playing in %s: %s", player.guild_id, e)
            return
        self.cards[player.key] = view

    async def refresh_card(self, key: tuple[int, int]) -> None:
        view = self.cards.get(key)
        if view and view.message:
            view.build()
            try:
                await view.message.edit(view=view)
            except discord.HTTPException:
                pass

    async def _retire_card(self, key: tuple[int, int], *, delete: bool = False) -> None:
        view = self.cards.pop(key, None)
        if view is None or view.message is None:
            return
        view.stop()
        try:
            if delete:
                await view.message.delete()
            else:
                view.build(controls=False)
                await view.message.edit(view=view)
        except discord.HTTPException:
            pass

    async def queue_finished(self, player: MusicPlayer) -> None:
        await self._retire_card(player.key)
        vc = player.vc
        if vc:
            await self.set_status(player.client, vc.channel, None)

    async def set_status(self, client: discord.Client, channel, status: str | None) -> None:
        """Set (or clear) the voice channel status, as the bot in that channel, when it may."""
        if not isinstance(channel, discord.VoiceChannel):
            return
        if not channel.permissions_for(channel.guild.me).set_voice_channel_status:
            return
        try:
            await client.http.edit_voice_channel_status(status[:500] if status else None, channel_id=channel.id)
        except discord.HTTPException as e:
            log.warning("Could not set the status of #%s: %s", channel.name, e)

    async def notice(self, player: MusicPlayer, text: str) -> None:
        if player.text_channel:
            try:
                await player.text_channel.send(view=card(f"{emote.warn} {text}"), allowed_mentions=ALLOWED_MENTIONS)
            except discord.HTTPException:
                pass

    # -- commands ------------------------------------------------------------------

    @hybrid.command(
        name="play",
        aliases=["p"],
        description="Queue a track",
        syntax="/play (query) [next] [attachment] [user]",
        example="/play misery pupsies",
        permission="none",
        bot="connect,speak,send_messages",
    )
    @app_commands.rename(play_next="next")
    @app_commands.describe(
        query="A song name, or a Spotify, YouTube, SoundCloud, Apple Music or Deezer link",
        play_next="Put it at the front of the queue",
        attachment="An audio or video file to play",
        user="Play the song this member is listening to on Spotify",
    )
    @commands.guild_only()
    async def play(
        self,
        ctx: commands.Context,
        query: str | None = None,
        play_next: bool = False,
        attachment: discord.Attachment | None = None,
        user: discord.Member | None = None,
    ):
        if user is None and query and (mention := re.fullmatch(r"\s*<@!?(\d+)>\s*", query)):
            user = ctx.guild.get_member(int(mention.group(1)))  # /play @someone
        spotify = None
        if user is not None:
            spotify = next((a for a in user.activities if isinstance(a, discord.Spotify)), None)
            if spotify is None:
                return await reply(ctx, f"{user.mention} isn't listening to anything on **Spotify**", warn=True)
            query = spotify.track_url
        label = query
        if attachment is not None:
            query, label = attachment.url, attachment.filename
        if not query or not query.strip():
            return await reply(ctx, "Give me a **song name** or a **link** to play", warn=True)
        error = self._voice_error(ctx)
        if error:
            return await reply(ctx, error, warn=True)
        busy = self.player_for(ctx.author)
        if play_next and busy and not busy.idle and await self.dj_error(ctx.author, busy):
            play_next = False  # jumping the queue is for DJs; everyone else's song goes to the end
        if ctx.interaction and not self.player_in(ctx.guild.id, ctx.author.voice.channel.id):
            try:  # a bot is about to join: open the player (the Activity) for whoever started the music
                await ctx.interaction.response.launch_activity()
            except discord.HTTPException:
                pass
        if ctx.interaction is None or not ctx.interaction.response.is_done():
            await ctx.defer()

        player = self.player_for(ctx.author)
        if player:
            prefer = player.favorite_artists()
        else:
            artists = (await self.get_settings(ctx.guild.id))["artists"]
            prefer = [a for a, _ in sorted(artists.items(), key=lambda kv: -kv[1])[:30]]
        try:
            items, name = await asyncio.to_thread(sources.resolve, query.strip(), prefer)
        except Exception:
            log.exception("Lookup failed for %r", query)
            items, name = [], None
        if not items:
            return await reply(ctx, f"Couldn't find anything for **{safe(label, 100)}**", warn=True)
        first = await asyncio.to_thread(sources.make_ready, items[0])
        rest = [sources.as_placeholder(item, ctx.author.id) for item in items[1:]]
        if first is None and not rest:
            shown = items[0].display if isinstance(items[0], Track) else items[0].query
            return await reply(ctx, f"Couldn't find a playable version of **{safe(shown, 100)}**", warn=True)
        if first is not None:
            first.requester = ctx.author.id
        tracks = ([first] if first else []) + rest  # first song unavailable: the rest of the playlist still plays

        player, error = await self.join(ctx.author, ctx.channel)
        if player is None:
            return await reply(ctx, error, warn=True)
        await add_spotify_info(tracks[0])
        position = player.enqueue(tracks, first=play_next)
        if len(tracks) == 1:
            text = f"Added {title_link(tracks[0])} to `{ordinal(position)}` in the **queue**"
            if spotify is not None:
                text += f" from {user.mention}'s **Spotify**"
        else:
            source = f"`{safe(name or 'the link')}`"
            if sources.URL_RE.match(query.strip()) and attachment is None:
                source = f"[{source}]({query.strip().strip('<>')})"
            text = f"Added `{len(tracks)}` tracks from {source} to the **queue**"
        view = discord.ui.LayoutView()
        view.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(_line(ctx.author, text, False)), discord.ui.ActionRow(OpenPlayer())
            )
        )
        await reply(ctx, text, view=view)

    @hybrid.command(
        name="skip",
        aliases=["next"],
        description="Skip to the next track",
        syntax="/skip",
        example="/skip",
        permission="none",
        bot="none",
    )
    @commands.guild_only()
    async def skip(self, ctx: commands.Context):
        player = await self._controls(ctx)
        if player is None:
            return
        if not player.skip():
            return await reply(ctx, NO_TRACKS, warn=True)
        await reply(ctx, "Skipped.")

    @hybrid.command(
        name="volume",
        aliases=["vol"],
        description="View or change the volume",
        syntax="/volume [volume]",
        example="/volume 50",
        permission="none",
        bot="none",
    )
    @app_commands.describe(volume=f"In percent, from 0 to {MAX_VOLUME} (100 is normal)")
    @commands.guild_only()
    async def volume(self, ctx: commands.Context, volume: app_commands.Range[int, 0, MAX_VOLUME] | None = None):
        if volume is None:
            player = self.player_for(ctx.author)
            current = player.volume if player else (await self.get_settings(ctx.guild.id))["volume"]
            return await reply(ctx, f"The **volume** is `{current}%`")
        if await self._controls(ctx) is None:
            return
        await ctx.defer()
        await self.update_settings(ctx.guild, volume=volume)
        await reply(ctx, f"Adjusted **volume** to `{volume}%`")

    @hybrid.command(
        name="disconnect",
        aliases=["dc", "stop"],
        description="Disconnect and stop playing music",
        syntax="/disconnect",
        example="/disconnect",
        permission="none",
        bot="none",
    )
    @commands.guild_only()
    async def disconnect(self, ctx: commands.Context):
        player = self.player_for(ctx.author)
        vc = player.vc if player else ctx.guild.voice_client
        if vc is None or vc.channel is None:
            return await reply(ctx, "I'm not in a **voice channel**", warn=True)
        channel = vc.channel
        if player and await self._controls(ctx) is None:
            return
        await self.shutdown(player.key if player else (ctx.guild.id, self.bot.user.id))
        await reply(ctx, f"Disconnected from {channel.mention}")

    # -- /queue ----------------------------------------------------------------------

    @hybrid.group(
        name="queue",
        aliases=["q"],
        description="View and manage the music queue",
        syntax="/queue (subcommand)",
        example="/queue view",
        permission="none",
        bot="none",
        invoke_without_command=True,
    )
    @commands.guild_only()
    async def queue(self, ctx: commands.Context):
        await ctx.invoke(self.queue_view)

    @queue.command(
        name="view",
        description="View all tracks queued",
        syntax="/queue view",
        example="/queue view",
        permission="none",
        bot="none",
    )
    async def queue_view(self, ctx: commands.Context):
        player = self.player_for(ctx.author)
        if player is None or (player.current is None and not player.queue):
            return await reply(ctx, NO_TRACKS, warn=True)
        view = QueueView(self, player, ctx.author.id)
        view.message = await ctx.send(view=view, allowed_mentions=ALLOWED_MENTIONS)

    @queue.command(
        name="empty",
        aliases=["clear"],
        description="Empty the queue",
        syntax="/queue empty",
        example="/queue empty",
        permission="none",
        bot="none",
    )
    async def queue_empty(self, ctx: commands.Context):
        player = await self._controls(ctx, dj=True)
        if player is None:
            return
        if not player.clear():
            return await reply(ctx, NO_TRACKS, warn=True)
        await reply(ctx, "Emptied the **queue**")

    @queue.command(
        name="shuffle",
        description="Shuffle the queue",
        syntax="/queue shuffle",
        example="/queue shuffle",
        permission="none",
        bot="none",
    )
    async def queue_shuffle(self, ctx: commands.Context):
        player = await self._controls(ctx)
        if player is None:
            return
        if len(player.queue) < 2:
            return await reply(ctx, "There have to be at least **2 tracks** in the queue to shuffle", warn=True)
        player.shuffle()
        await reply(ctx, "Shuffled the **queue**")

    async def _position(self, ctx: commands.Context, player: MusicPlayer, value: int) -> bool:
        if not player.queue:
            await reply(ctx, NO_TRACKS, warn=True)
            return False
        if not 1 <= value <= len(player.queue):
            await reply(ctx, f"Pick a position from **1** to **{len(player.queue)}**", warn=True)
            return False
        return True

    @queue.command(
        name="remove",
        aliases=["rm"],
        description="Remove a track from the queue",
        syntax="/queue remove (position)",
        example="/queue remove 2",
        permission="none",
        bot="none",
    )
    @app_commands.describe(position="The track's number in /queue view")
    async def queue_remove(self, ctx: commands.Context, position: int):
        player = await self._controls(ctx)
        if player is None or not await self._position(ctx, player, position):
            return
        track = player.remove(position)
        await reply(ctx, f"Removed {title_link(track)} from the **queue**")

    @queue.command(
        name="move",
        description="Move a track to a different position in the queue",
        syntax="/queue move (position) (new_position)",
        example="/queue move 5 1",
        permission="none",
        bot="none",
    )
    @app_commands.describe(position="The track's number in /queue view", new_position="Where to put it")
    async def queue_move(self, ctx: commands.Context, position: int, new_position: int):
        player = await self._controls(ctx)
        if player is None or not await self._position(ctx, player, position):
            return
        if not await self._position(ctx, player, new_position):
            return
        track = player.move(position, new_position)
        await reply(ctx, f"Moved {title_link(track)} to `{ordinal(new_position)}` in the **queue**")

    @queue.command(
        name="repeat",
        aliases=["loop"],
        description="Change the current loop mode",
        syntax="/queue repeat (option)",
        example="/queue repeat track",
        permission="none",
        bot="none",
    )
    @app_commands.describe(option="track repeats the current track, queue starts over when it ends")
    async def queue_repeat(self, ctx: commands.Context, option: Literal["off", "track", "queue"]):
        player = await self._controls(ctx)
        if player is None:
            return
        player.repeat = option
        await reply(ctx, repeat_text(player))

    @queue.command(
        name="pause",
        description="Pause the current track",
        syntax="/queue pause",
        example="/queue pause",
        permission="none",
        bot="none",
    )
    async def queue_pause(self, ctx: commands.Context):
        player = await self._controls(ctx)
        if player is None:
            return
        if player.current is None:
            return await reply(ctx, NO_TRACKS, warn=True)
        if not player.pause():
            return await reply(ctx, f"{title_link(player.current)} is already **paused**", warn=True)
        await reply(ctx, f"Paused {title_link(player.current)}.")
        await self.refresh_card(player.key)

    @queue.command(
        name="resume",
        description="Resume the current track",
        syntax="/queue resume",
        example="/queue resume",
        permission="none",
        bot="none",
    )
    async def queue_resume(self, ctx: commands.Context):
        player = await self._controls(ctx)
        if player is None:
            return
        if player.current is None:
            return await reply(ctx, NO_TRACKS, warn=True)
        if not player.resume():
            return await reply(ctx, f"{title_link(player.current)} isn't **paused**", warn=True)
        await reply(ctx, f"Resumed {title_link(player.current)}.")
        await self.refresh_card(player.key)

    async def _seek(self, ctx: commands.Context, position: str, done: str) -> None:
        player = await self._controls(ctx)
        if player is None:
            return
        track = player.current
        if track is None:
            return await reply(ctx, NO_TRACKS, warn=True)
        seconds = parse_time(position)
        if seconds is None:
            return await reply(ctx, "Give a time like `1:30` or `90`", warn=True)
        if track.duration and seconds >= track.duration:
            return await reply(ctx, f"{title_link(track)} is only `{fmt_time(track.duration)}` long", warn=True)
        await ctx.defer()
        if not await player.seek(seconds):
            return await reply(ctx, f"Couldn't move {title_link(track)} to `{fmt_time(seconds)}`", warn=True)
        await reply(ctx, f"{done} `{fmt_time(seconds)}`")
        await self.refresh_card(player.key)

    @queue.command(
        name="fastforward",
        aliases=["ff", "seek"],
        description="Fast forward to a position in the current track",
        syntax="/queue fastforward (position)",
        example="/queue fastforward 4:17",
        permission="none",
        bot="none",
    )
    @app_commands.describe(position="Where to jump to, like 4:17")
    async def queue_fastforward(self, ctx: commands.Context, position: str):
        await self._seek(ctx, position, "Skipped to")

    @queue.command(
        name="rewind",
        description="Rewind to a position in the current track",
        syntax="/queue rewind (position)",
        example="/queue rewind 1:00",
        permission="none",
        bot="none",
    )
    @app_commands.describe(position="Where to jump back to, like 1:00")
    async def queue_rewind(self, ctx: commands.Context, position: str):
        await self._seek(ctx, position, "Rewound to")

    # -- /music ----------------------------------------------------------------------

    @hybrid.group(
        name="music",
        description="Music player settings",
        syntax="/music (subcommand)",
        example="/music menu",
        permission="none",
        bot="none",
        invoke_without_command=True,
    )
    @commands.guild_only()
    async def music(self, ctx: commands.Context):
        await ctx.invoke(self.bot.get_command("help"), command="music")

    @music.command(
        name="menu",
        aliases=["overview", "config", "settings"],
        description="View the Music settings",
        syntax="/music menu",
        example="/music menu",
        permission="manage_guild",
        bot="none",
        extras={"legacy_name": "music overview"},
    )
    async def music_overview(self, ctx: commands.Context):
        from commands.security.overview import MusicPanel, open_panel

        await open_panel(ctx, MusicPanel)

    @music.command(
        name="player",
        description="Open the music player in your voice channel",
        syntax="/music player",
        example="/music player",
        permission="none",
        bot="none",
    )
    async def music_player(self, ctx: commands.Context):
        if ctx.interaction is None:
            view = discord.ui.LayoutView()
            view.add_item(
                discord.ui.Container(
                    discord.ui.TextDisplay(_line(ctx.author, "Open the **player**", False)),
                    discord.ui.ActionRow(OpenPlayer()),
                )
            )
            return await ctx.send(view=view, allowed_mentions=ALLOWED_MENTIONS)
        await launch_player(ctx.interaction)


async def setup(bot: commands.Bot):
    await bot.add_cog(Music(bot))
