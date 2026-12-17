"""Music playback: one MusicPlayer per server.

Ported from the standalone bloop music bot (bot.py). The queue loop, autoplay
(trending/related picks seeded from the last song), gapless prefetch, loudness
matching, live volume changes and the "playing but silent" watchdogs are its
logic. What changed for bloob: the player joins the caller's voice channel
instead of a fixed home channel, settings live in Postgres (``guild_music``),
and it has what the slash commands need: repeat, pause, seek, history and
queue edits. Song lookup is ``services.music_sources``.
"""

from __future__ import annotations

import array
import asyncio
import logging
import math
import random
import threading
import time
from collections import deque
from typing import TYPE_CHECKING

import discord
from services import music_sources as sources
from services.music_sources import Track
from services.spotify import get_spotify_service
from services.status_site import StatusSite

if TYPE_CHECKING:
    from commands.music.music import Music

log = logging.getLogger("bloob.music")

OPUS_BITRATE = 256  # kbps sent to Discord (discord.py's default is 128)
STREAM_TTL = 300  # re-resolve stream URLs older than this many seconds
MAX_VOLUME = 200
E2EE_GRACE = 4  # seconds without E2EE keys while playing before we reconnect
SILENCE_CHECK_AT = 20  # seconds into a track to check it isn't pure silence
HISTORY_SIZE = 50
# Last.fm, for listeners who connected it on bloob.lol: "now playing" at the start, a scrobble once a song
# over 30 seconds has played half its length or 4 minutes (Last.fm's rule)
LASTFM = StatusSite()
REPEAT_MODES = ("off", "track", "queue")


def _load_opus() -> None:
    # discord.py's auto-load can miss libopus in slim images, and without it
    # the voice player silently sends nothing.
    if not discord.opus.is_loaded():
        try:
            discord.opus.load_opus("libopus.so.0")
        except OSError:
            log.warning("libopus not found, music playback won't work")


_load_opus()


# --------------------------------------------------------------------------
# Audio
# --------------------------------------------------------------------------


def make_ffmpeg(track: Track, volume: int, start: float = 0.0) -> discord.FFmpegOpusAudio:
    """ffmpeg source that does the filtering and the Opus encoding itself.

    - soxr resampling to Discord's 48 kHz (cleaner than the default resampler)
    - static loudness match (track.gain_db), then volume
    - a limiter so boosted songs never clip
    - OPUS_BITRATE instead of discord.py's 128k default

    ``start`` seeks before the input (instant) except on HLS streams such as
    SoundCloud's, which can't be input-seeked past the first segment (ffmpeg
    returns no audio at all), so those seek on the output side.
    """
    filters = ["aresample=48000:resampler=soxr:precision=28"]
    total_db = track.gain_db + (20 * math.log10(volume / 100) if volume > 0 else -120)
    if abs(total_db) > 0.01:
        filters.append(f"volume={total_db:.2f}dB")
    filters.append("alimiter=limit=0.97:level=0")
    before = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5"
    options = f"-vn -af {','.join(filters)}"
    if start > 0:
        if track.source == "SoundCloud" or ".m3u8" in track.stream:
            options += f" -ss {start:.2f}"
        else:
            before += f" -ss {start:.2f}"
    return discord.FFmpegOpusAudio(track.stream, bitrate=OPUS_BITRATE, before_options=before, options=options)


class TrackSource(discord.AudioSource):
    """The source discord.py plays for one track.

    It wraps an ffmpeg source that can be swapped mid-song (to apply a new
    volume or seek) without discord.py noticing, tracks the playback position,
    and samples the loudness of what is actually sent so silent playback can
    be detected.
    """

    FRAME = 0.02  # discord.py sends 20 ms Opus frames

    def __init__(self, inner: discord.AudioSource, offset: float = 0.0):
        self._lock = threading.Lock()
        self._inner = inner
        self._offset = offset
        self._frames = 0
        self._pending = None  # first frame of a swapped-in source
        self._decoder = discord.opus.Decoder()
        self.rms = 0.0
        self.max_rms = 0.0

    @property
    def position(self) -> float:
        return self._offset + self._frames * self.FRAME

    def read(self) -> bytes:
        with self._lock:
            if self._pending is not None:
                data, self._pending = self._pending, None
            else:
                data = self._inner.read()
            if data:
                self._frames += 1
                if self._frames % 25 == 0:  # sample every 0.5 s
                    pcm = array.array("h", self._decoder.decode(data))
                    self.rms = math.sqrt(sum(s * s for s in pcm) / max(len(pcm), 1))
                    self.max_rms = max(self.max_rms, self.rms)
            return data

    def swap(self, inner: discord.AudioSource, offset: float, first_frame: bytes) -> discord.AudioSource:
        """Replace the ffmpeg source; returns the old one for cleanup."""
        with self._lock:
            old = self._inner
            self._inner = inner
            self._offset = offset
            self._frames = 0
            self._pending = first_frame
        return old

    def is_opus(self) -> bool:
        return True

    def cleanup(self) -> None:
        with self._lock:
            self._inner.cleanup()


# --------------------------------------------------------------------------
# Spotify links and covers
# --------------------------------------------------------------------------


async def spotify_match(title: str, artist: str = "", duration: float = 0.0) -> dict | None:
    """The Spotify track for a song, or None when there's no confident match."""
    if not title:
        return None
    try:
        results = await asyncio.wait_for(
            get_spotify_service().search_tracks(f"{sources.clean_title(title)} {artist}".strip(), limit=5),
            timeout=5,
        )
    except Exception:
        log.debug("Spotify search failed for %r", title, exc_info=True)
        return None
    want = sources.Wanted(title, artist, duration)
    best = None
    for rank, item in enumerate(results or []):
        artists = ", ".join(a.get("name", "") for a in item.get("artists") or [])
        value = sources.score(want, item.get("name", ""), artists, (item.get("duration_ms") or 0) / 1000, rank)
        if best is None or value > best[0]:
            best = (value, item)
    return best[1] if best and best[0] >= 0.7 else None


async def add_spotify_info(track: Track) -> None:
    """Give a track its Spotify link and cover (best effort, done once)."""
    if track.link or getattr(track, "_spotify_checked", False):
        return
    track._spotify_checked = True
    item = await spotify_match(track.title, track.artist, track.duration)
    if not item:
        return
    track.link = (item.get("external_urls") or {}).get("spotify", "")
    images = (item.get("album") or {}).get("images") or []
    if images:
        track.artwork = images[0].get("url") or track.artwork


# --------------------------------------------------------------------------
# Player
# --------------------------------------------------------------------------


class MusicPlayer:
    """Queue, autoplay and playback for one server."""

    def __init__(self, cog: Music, guild: discord.Guild, settings: dict, client: discord.Client | None = None):
        self.cog = cog
        self.bot = cog.bot
        self.client = client or cog.bot  # the bot in voice: bloob, or one of its music workers
        self.guild_id = guild.id
        self.channel_id: int | None = None  # voice channel we play in
        self.text_channel: discord.abc.Messageable | None = None  # where now-playing cards go
        self.queue: deque[Track] = deque()
        self.current: Track | None = None
        self.source: TrackSource | None = None
        self.last: Track | None = None  # last played track: the autoplay seed
        self.history: deque[Track] = deque(maxlen=HISTORY_SIZE)  # finished tracks, newest last
        self.auto_next: Track | None = None  # prefetched autoplay pick
        self.auto_next_seed = None
        self.suggestions: list[Track] = []  # the Player's next 3 autoplay songs, for suggested_for
        self.suggested_for: Track | None = None
        self.recent: deque[str] = deque(maxlen=150)  # keys of played songs, autoplay avoids them
        self.preparing = False
        self.drop_prepared = False  # skip pressed while the next song was still loading
        self.skipped = False  # the current track was skipped (don't repeat it)
        self.recovering = False  # reconnecting voice on purpose
        self.repeat = "off"
        self.wake = asyncio.Event()
        self.swap_lock = asyncio.Lock()
        self.volume = int(settings.get("volume", 100))
        self.autoplay = bool(settings.get("autoplay", True))
        self.autoplay_mode = "related"  # related | trending | mix
        self.auto_count = 0
        self.session_artists: deque[str] = deque(maxlen=20)  # artists played recently (autoplay "vibe")
        self.artists: dict[str, int] = dict(settings.get("artists") or {})  # artist -> times requested here
        self.task = asyncio.create_task(self._loop())

    # -- state -------------------------------------------------------------------

    @property
    def guild(self) -> discord.Guild | None:
        return self.client.get_guild(self.guild_id)

    @property
    def key(self) -> tuple[int, int]:
        return (self.guild_id, self.client.user.id)

    @property
    def vc(self) -> discord.VoiceClient | None:
        guild = self.guild
        return guild.voice_client if guild else None

    def busy(self) -> bool:
        vc = self.vc
        return bool(vc and (vc.is_playing() or vc.is_paused()))

    @property
    def paused(self) -> bool:
        vc = self.vc
        return bool(vc and vc.is_paused())

    @property
    def position(self) -> float:
        return self.source.position if self.source and self.current else 0.0

    @property
    def idle(self) -> bool:
        return self.current is None and not self.queue and not self.preparing

    def favorite_artists(self, n: int = 30) -> list[str]:
        """Artists this server requests most (used to nudge plain-text searches)."""
        return [a for a, _ in sorted(self.artists.items(), key=lambda kv: -kv[1])[:n]]

    def remaining(self) -> float:
        """Seconds left of the current track plus everything queued."""
        total = sum(t.duration or 0 for t in self.queue)
        if self.current and self.current.duration:
            total += max(self.current.duration - self.position, 0)
        return total

    # -- main loop -------------------------------------------------------------

    async def _loop(self) -> None:
        while True:
            from_autoplay = False
            if self.queue:
                item = self.queue.popleft()
            elif self.autoplay and self.last:
                from_autoplay = True
                item = await self._next_autoplay()
                if item is None:
                    log.info("[%s] autoplay found nothing; retrying in 15s", self.guild_id)
                    await asyncio.sleep(15)
                    continue
            else:
                if self.last is not None:  # the queue ran out: the last card loses its buttons
                    asyncio.create_task(self.cog.queue_finished(self))
                self.wake.clear()
                await self.wake.wait()
                continue
            track = None
            try:
                self.preparing, self.drop_prepared = True, False
                track = item if item.ready else await asyncio.to_thread(sources.make_ready, item)
                self.preparing = False
                if self.drop_prepared or (from_autoplay and self.queue):  # skipped, or user queued meanwhile
                    continue
                if track is None:
                    log.info("[%s] nothing playable for %r", self.guild_id, item.display)
                    if not from_autoplay:
                        await self.cog.notice(self, f"Couldn't find a playable version of **{item.display}**, skipping")
                    continue
                listeners, started = self._listeners(), time.time()
                self._lastfm("nowplaying", track, listeners)
                await self._play(track)
                played = time.time() - started
                if track.duration > 30 and played >= min(track.duration / 2, 240):
                    still = set(self._listeners())
                    self._lastfm("scrobble", track, [u for u in listeners if u in still], timestamp=int(started))
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("[%s] error playing %r", self.guild_id, item.display)
                await asyncio.sleep(1)
            finally:
                if track is not None and self.current is track:
                    self._finished(track)
                self.preparing = False
                self.current = None
                self.source = None
                self.skipped = False

    def _listeners(self) -> list[int]:
        """People in our voice channel who can hear it (not bots, not deafened)."""
        vc = self.vc
        channel = getattr(vc, "channel", None) if vc else None
        if channel is None:
            return []
        return [m.id for m in channel.members if not m.bot and not (m.voice and (m.voice.self_deaf or m.voice.deaf))]

    def _lastfm(self, kind: str, track: Track, user_ids: list[int], **extra) -> None:
        if not user_ids or not track.artist or not LASTFM.enabled:
            return
        info = {
            "artist": track.artist,
            "track": track.title,
            "duration": track.duration or None,
            "artwork": track.artwork or None,  # the listener's status shows this cover if Last.fm has none
            **extra,
        }
        asyncio.create_task(LASTFM.lastfm(kind, user_ids, {k: v for k, v in info.items() if v is not None}))

    def _finished(self, track: Track) -> None:
        """Repeat or file away the track that just ended."""
        if track.start > 0:  # voice recovery put it back to resume
            return
        if self.repeat == "track" and not self.skipped:
            self.queue.appendleft(track)
            return
        if self.repeat == "queue":
            self.queue.append(track)
        self.history.append(track)
        asyncio.create_task(self.cog.save_history(self.guild_id, track))

    async def _voice(self) -> discord.VoiceClient | None:
        """Connected voice client. If the bot left voice (not a recovery), reset instead of rejoining."""
        for _ in range(30):
            vc = self.vc
            if vc and vc.is_connected():
                return vc
            if vc is None and not self.recovering:
                asyncio.create_task(self.cog.shutdown(self.key))
                return None
            await asyncio.sleep(1)
        return None

    async def _play(self, track: Track) -> None:
        vc = await self._voice()
        if vc is None:
            log.info("[%s] not in voice; cleared the queue", self.guild_id)
            return
        if time.time() - track.resolved_at > STREAM_TTL:
            await asyncio.to_thread(sources.load_stream, track, False)

        loop = asyncio.get_running_loop()
        done = asyncio.Event()

        def after(error):
            # Runs on discord.py's audio thread: hand back to the loop safely.
            if error:
                log.warning("[%s] playback error for %r: %s", self.guild_id, track.display, error)
            loop.call_soon_threadsafe(done.set)

        self.current = track
        self.last = track
        self.recent.append(sources.track_key(track))
        self.recent.append(sources.title_key(track.title))
        self.session_artists.extend(sources.split_artists(track.artist))
        if track.autoplay:
            self.auto_count += 1
        if not track.autoplay and track.source == "JioSaavn":  # official artist names only
            for a in sources.split_artists(track.artist):
                self.artists[a] = self.artists.get(a, 0) + 1
            asyncio.create_task(self.cog.save_artists(self))
        self.source = TrackSource(make_ffmpeg(track, self.volume, track.start), offset=track.start)
        track.start = 0.0
        vc.play(self.source, after=after)
        tag = f" (autoplay: {track.via})" if track.autoplay else ""
        log.info("Playing %r [%s]%s in #%s", track.display, track.source, tag, vc.channel.name)
        await add_spotify_info(track)
        helpers = [
            asyncio.create_task(self._watch(vc, self.source, track)),
            asyncio.create_task(self._prefetch(track)),
            asyncio.create_task(self.cog.now_playing(self, track)),
        ]
        try:
            await done.wait()
        finally:
            for h in helpers[:2]:
                h.cancel()

    async def _watch(self, vc: discord.VoiceClient, src: TrackSource, track: Track) -> None:
        """Catch "says playing but no sound" while a track plays."""
        no_keys = 0
        checked_silence = False
        while True:
            await asyncio.sleep(1)
            if src is not self.source:
                return
            st = vc._connection
            # 1) DAVE (E2EE) keys missing: clients drop our audio -> reconnect.
            # Discord only hands out keys once someone else is in the call, so alone they never come.
            listeners = vc.channel is not None and any(not m.bot for m in vc.channel.members)
            if vc.is_playing() and listeners and st.dave_protocol_version and not st.can_encrypt:
                no_keys += 1
                if no_keys >= E2EE_GRACE:
                    asyncio.create_task(self._recover_voice(track, src.position, "E2EE keys missing"))
                    return
            else:
                no_keys = 0
            # 2) The audio itself is digital silence: skip to the next song.
            if not checked_silence and src.position >= SILENCE_CHECK_AT:
                checked_silence = True
                if src.max_rms < 8 and self.volume > 0:
                    log.warning("[%s] %r is silent; skipping", self.guild_id, track.display)
                    await self.cog.notice(self, f"**{track.display}** came through silent, skipping")
                    self.skipped = True
                    vc.stop()
                    return

    async def _recover_voice(self, track: Track, pos: float, reason: str) -> None:
        log.warning("[%s] %s while playing; reconnecting voice and resuming at %.0fs", self.guild_id, reason, pos)
        vc = self.vc
        channel_id = self.channel_id or (vc.channel.id if vc and vc.channel else None)
        track.start = pos
        self.queue.appendleft(track)
        self.recovering = True
        try:
            if vc:
                try:
                    await vc.disconnect(force=True)  # stops playback; the loop picks the track back up
                except Exception:
                    log.exception("[%s] disconnect failed", self.guild_id)
            if channel_id:
                await self.cog.connect(self, channel_id)
        finally:
            self.recovering = False

    # -- autoplay ----------------------------------------------------------------

    def _autoplay_args(self, seed: Track):
        mode = self.autoplay_mode
        if mode == "mix":  # alternate: related, trending, related, ...
            mode = "trending" if self.auto_count % 2 else "related"
        return self._seeds(seed), set(self.recent), self.favorite_artists(), list(self.session_artists), mode

    def _seeds(self, seed: Track) -> list[Track]:
        """The recent plays autoplay builds on (newest first): the last song, then the
        latest songs people queued themselves, then the latest autoplay picks."""
        seeds, keys = [seed], {sources.track_key(seed)}
        recent = list(reversed(self.history))[:30]
        for track in [t for t in recent if not t.autoplay] + [t for t in recent if t.autoplay]:
            if len(seeds) >= 5:
                break
            key = sources.track_key(track)
            if key not in keys:
                seeds.append(track)
                keys.add(key)
        return seeds

    @staticmethod
    def _pick_autoplay(seeds, avoid, favorites, recent_artists, mode) -> Track | None:
        """(worker thread) Next autoplay song.

        related:  songs the recent plays lead to on YouTube Music (several recent
                  songs agreeing beats one), played from an official JioSaavn match;
                  JioSaavn's own station from the recent songs if none matches;
        trending: a song from the current charts that fits this server (its
                  favourite artists) and what's playing (related artists).
        Falls back from one to the other if it finds nothing.
        """
        picks = sources.recommend(seeds, avoid)

        def take(cands, via, strict=False, k=5):
            for cand in cands[:k]:
                track = sources.make_ready(cand, strict=strict)
                if track and sources.track_key(track) not in avoid and sources.title_key(track.title) not in avoid:
                    track.autoplay, track.via = True, via
                    return track
            return None

        def related():
            return take(picks, "related", strict=True, k=6) or take(sources.radio(seeds, avoid), "related")

        def trending():
            vibe = {a for w in picks for a in sources.split_artists(w.artist)} | set(recent_artists)
            return take(sources.trending_candidates(avoid, favorites, vibe), "trending", strict=True)

        if mode == "trending":
            return trending() or related()
        return related() or trending()

    async def _next_autoplay(self) -> Track | None:
        seed = self.last
        if self.auto_next and self.auto_next_seed == sources.track_key(seed):
            track, self.auto_next = self.auto_next, None
            return track
        track = await asyncio.to_thread(self._pick_autoplay, *self._autoplay_args(seed))
        if track:
            track.requester = self.bot.user.id
        return track

    async def _prefetch(self, playing: Track) -> None:
        """Get the next song ready while this one plays, so there's no gap."""
        await asyncio.sleep(3)
        if self.queue:
            nxt = self.queue[0]
            if not nxt.ready:
                ready = await asyncio.to_thread(sources.make_ready, nxt)
                if ready and self.queue and self.queue[0] is nxt:
                    self.queue[0] = ready
                    nxt = ready
            await add_spotify_info(nxt)
        elif self.autoplay:
            track = await asyncio.to_thread(self._pick_autoplay, *self._autoplay_args(playing))
            if track and self.current is playing:
                track.requester = self.bot.user.id
                await add_spotify_info(track)
                self.auto_next, self.auto_next_seed = track, sources.track_key(playing)
            if self.current is playing:
                await self._suggest(playing, track)

    async def _suggest(self, playing: Track, first: Track | None) -> None:
        """The Player shows 3 autoplay songs: the prefetched pick, then the next best fits."""
        seeds, avoid, *_ = self._autoplay_args(playing)
        if first:
            avoid |= {sources.track_key(first), sources.title_key(first.title)}
        more = await asyncio.to_thread(self._more_picks, seeds, avoid, 3 - bool(first))
        if self.current is playing:
            self.suggestions, self.suggested_for = ([first] if first else []) + more, playing

    @staticmethod
    def _more_picks(seeds, avoid, n: int) -> list[Track]:
        """(worker thread) Up to n songs the recent plays lead to, found on JioSaavn (no audio loaded)."""
        out = []
        for want in sources.recommend(seeds, avoid, n=10):
            track = sources.lookup(want)
            if track and not {sources.track_key(track), sources.title_key(track.title)} & avoid:
                avoid |= {sources.track_key(track), sources.title_key(track.title)}
                out.append(track)
                if len(out) >= n:
                    break
        return out

    # -- controls ----------------------------------------------------------------

    def enqueue(self, tracks: list[Track], *, first: bool = False) -> int:
        """Add tracks; returns the queue position (1-based) of the first one."""
        if first:
            for t in reversed(tracks):
                self.queue.appendleft(t)
            position = 1
        else:
            position = len(self.queue) + 1
            self.queue.extend(tracks)
        self.wake.set()
        return position

    def skip(self) -> bool:
        """Move on to the next track. False when nothing is playing or loading."""
        if self.busy():
            self.skipped = True
            self.vc.stop()  # the loop moves straight on
            return True
        if self.preparing:
            self.drop_prepared = True
            return True
        return False

    def skip_to(self, position: int) -> Track:
        """Drop everything queued before ``position`` and play it now."""
        for _ in range(position - 1):
            self.queue.popleft()
        target = self.queue[0]
        if not self.skip():
            self.wake.set()
        return target

    def remove(self, position: int) -> Track:
        track = self.queue[position - 1]
        del self.queue[position - 1]
        return track

    def move(self, position: int, new_position: int) -> Track:
        track = self.queue[position - 1]
        del self.queue[position - 1]
        self.queue.insert(new_position - 1, track)
        return track

    def shuffle(self) -> None:
        items = list(self.queue)
        random.shuffle(items)
        self.queue = deque(items)

    def clear(self) -> int:
        count = len(self.queue)
        self.queue.clear()
        return count

    def pause(self) -> bool:
        vc = self.vc
        if vc and vc.is_playing():
            vc.pause()
            return True
        return False

    def resume(self) -> bool:
        vc = self.vc
        if vc and vc.is_paused():
            vc.resume()
            return True
        return False

    async def set_volume(self, volume: int) -> None:
        self.volume = volume
        await self._restart(catch_up=True)

    async def seek(self, position: float) -> bool:
        """Jump to ``position`` seconds in the current track."""
        return await self._restart(position=max(position, 0.0))

    async def _restart(self, *, position: float | None = None, catch_up: bool = False) -> bool:
        """Restart ffmpeg with the current volume, at ``position`` or where it is now."""
        async with self.swap_lock:
            src, track = self.source, self.current
            if not (src and track and self.busy()):
                return False
            pos = src.position if position is None else position
            for attempt in range(2):
                new = make_ffmpeg(track, self.volume, start=pos)
                first = await asyncio.to_thread(new.read)
                if first:
                    break
                await asyncio.to_thread(new.cleanup)
                if attempt == 0:  # stream URL may have expired; get a fresh one
                    if not await asyncio.to_thread(sources.load_stream, track, False):
                        return False
            else:
                return False

            def skip_ahead():
                # The old source kept playing while ffmpeg started; skip ahead
                # (ffmpeg runs faster than real time) so the song doesn't jump back.
                frame, skipped = first, 0
                while catch_up and frame and pos + (skipped + 1) * TrackSource.FRAME < src.position:
                    frame = new.read()
                    skipped += 1
                return frame, skipped

            frame, skipped = await asyncio.to_thread(skip_ahead)
            if not frame or src is not self.source:  # failed, or track changed meanwhile
                await asyncio.to_thread(new.cleanup)
                return False
            old = src.swap(new, pos + skipped * TrackSource.FRAME, frame)
            await asyncio.to_thread(old.cleanup)
            return True

    def close(self) -> None:
        """Stop the loop (the cog disconnects voice)."""
        self.task.cancel()
        self.queue.clear()
        self.auto_next = None
