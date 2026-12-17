"""Music: the slash layout, the cards against the agreed design, and the queue logic.

Nothing here touches the network or Discord; the player's loop task is cancelled
right away so queue edits can be checked on their own.
"""

from __future__ import annotations

import asyncio
import json
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import discord
import pytest
from discord import app_commands
from discord.ext import commands
from test_slash_budget import BOT_DIR

if str(BOT_DIR) not in sys.path:
    sys.path.insert(0, str(BOT_DIR))

USER = 100000000000000001
MISERY = "https://open.spotify.com/track/6De8sirPzVyAoBDlQpcutY"
MISERY_ART = "https://i.scdn.co/image/ab67616d0000b273316b7fde50dfbf4be72735c2"
SHOW_ME_HOW = "https://open.spotify.com/track/75IQVo8hqI1iwVZyvkN2VT"


@pytest.fixture(autouse=True)
def _in_bot_dir(monkeypatch):
    monkeypatch.chdir(BOT_DIR)


def _track(title, artist, duration, link="", **kwargs):
    from services.music_sources import Track

    return Track(title=title, artist=artist, duration=duration, link=link, requester=USER, **kwargs)


def _player(settings=None):
    from services.music_player import MusicPlayer

    bot = SimpleNamespace(get_guild=lambda _id: None, user=SimpleNamespace(id=1))

    async def save_history(*_):
        pass

    cog = SimpleNamespace(bot=bot, save_history=save_history)
    player = MusicPlayer(cog, SimpleNamespace(id=10), settings or {})
    player.task.cancel()
    return player


def _texts(view: discord.ui.LayoutView) -> list[str]:
    return [item.content for item in view.walk_children() if isinstance(item, discord.ui.TextDisplay)]


# --------------------------------------------------------------------------
# Slash layout
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_music_slash_commands_match_the_requested_list():
    bot = commands.Bot(command_prefix=",", intents=discord.Intents.none())
    bot.config = MagicMock()
    bot.guildsdb = None
    for ext in ("commands.music.music", "commands.music.shazam", "commands.utility.lyrics"):
        await bot.load_extension(ext)

    names = set()
    for cmd in bot.tree.get_commands():
        if isinstance(cmd, app_commands.Group):
            names.update(f"{cmd.name} {sub.name}" for sub in cmd.commands)
        elif isinstance(cmd, app_commands.Command):
            names.add(cmd.name)
    assert names == {
        "lyrics",
        "shazam",
        "play",
        "skip",
        "volume",
        "disconnect",
        "queue view",
        "queue empty",
        "queue shuffle",
        "queue remove",
        "queue move",
        "queue repeat",
        "queue pause",
        "queue resume",
        "queue fastforward",
        "queue rewind",
        "music menu",
        "music player",
    }
    play = bot.tree.get_command("play")
    assert [p.display_name for p in play.parameters] == ["query", "next", "attachment", "user"]


# --------------------------------------------------------------------------
# Formatting
# --------------------------------------------------------------------------


def test_time_formatting():
    from commands.music.music import fmt_length, fmt_time, parse_time

    assert fmt_time(166) == "2:46"
    assert fmt_time(3725) == "1:02:05"
    assert fmt_length(272) == "4 mins, 32 secs"
    assert fmt_length(3601) == "1 hour, 1 sec"
    assert parse_time("4:17") == 257
    assert parse_time("90") == parse_time("90s") == 90
    assert parse_time("1:02:03") == 3723
    assert parse_time("abc") is None
    assert parse_time("4:177") is None


def test_titles_cant_break_the_markdown():
    from commands.music.music import title_link

    track = _track("Song `with` [brackets]", "X", 100, link=MISERY)
    assert title_link(track) == f"[`Song 'with' (brackets)`]({MISERY})"
    assert title_link(_track("No link", "X", 1)) == "`No link`"


def test_lyrics_pages_split_on_verses_and_stay_short():
    from commands.utility.lyrics import PAGE_CHARS, paginate

    short = "line one\nline two\n\nverse two"
    assert paginate(short) == [short]
    long = "\n\n".join(f"verse {n}\n" + "words " * 60 for n in range(20))
    pages = paginate(long)
    assert len(pages) > 1
    assert all(len(p) <= PAGE_CHARS for p in pages)
    assert "\n\n".join(pages) == long.strip()


# --------------------------------------------------------------------------
# Cards (the design the user gave)
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_queue_view_matches_design():
    from commands.music.music import QueueView

    player = _player()
    player.current = _track("misery.", "pupsies", 166, link=MISERY, artwork=MISERY_ART)
    player.source = SimpleNamespace(position=109)
    player.queue.append(_track("Show Me How", "Men I Trust", 215, link=SHOW_ME_HOW))

    view = QueueView(SimpleNamespace(), player, USER)
    texts = _texts(view)
    assert texts[0] == (f"### Now Playing\n**[misery.]({MISERY})**\n-# pupsies • <@{USER}>\n-# `1:49/2:46`")
    assert texts[1] == f"`1` **Show Me How** `3:35`\n-# Men I Trust • <@{USER}>"
    assert texts[2] == "-# Tracks in queue: **1** • Length: **4 mins, 32 secs**"
    thumbnails = [i for i in view.walk_children() if isinstance(i, discord.ui.Thumbnail)]
    assert [t.media.url for t in thumbnails] == [MISERY_ART]
    buttons = [i for i in view.walk_children() if isinstance(i, discord.ui.Button)]
    assert len(buttons) == 6  # trash + left, right, skip to, history, cancel
    assert buttons[-1].style is discord.ButtonStyle.danger
    json.dumps(view.to_components())


@pytest.mark.asyncio
async def test_queue_view_empty_queue_and_paging():
    from commands.music.music import PER_PAGE, QueueView

    player = _player()
    player.current = _track("I Ran (So Far Away)", "A Flock Of Seagulls", 306, link=MISERY)
    player.source = SimpleNamespace(position=157)
    view = QueueView(SimpleNamespace(), player, USER)
    assert _texts(view)[-1] == "-# No tracks are in the queue."
    assert not [i for i in view.walk_children() if isinstance(i, discord.ui.Button)]

    for n in range(23):
        player.queue.append(_track(f"Song {n}", "Artist", 200))
    view = QueueView(SimpleNamespace(), player, USER)
    assert view.total_children_count <= 40
    assert "Page 1/5" in _texts(view)[-1]
    view.page = 4
    view.build()
    assert _texts(view)[1].startswith(f"`{4 * PER_PAGE + 1}` **Song 20**")
    view.page = 5  # wraps back to the first page
    view.build()
    assert view.page == 0


@pytest.mark.asyncio
async def test_now_playing_card_matches_design():
    from commands.music.music import NowPlayingView
    from utils.constants import emote

    player = _player()
    track = player.current = _track("misery.", "pupsies", 166, link=MISERY)
    view = NowPlayingView(SimpleNamespace(), player, track)
    assert _texts(view) == [
        f"Now playing [`misery.`]({MISERY}) by **pupsies**\n> -# Queued by <@{USER}> • 2:46 remaining"
    ]
    emojis = [str(b.emoji) for b in view.walk_children() if isinstance(b, discord.ui.Button)]
    assert emojis == [emote.music_rewind, emote.music_pause, emote.music_forward, emote.music_skip, emote.music_loop]

    view.build(controls=False)
    assert not [b for b in view.walk_children() if isinstance(b, discord.ui.Button)]


@pytest.mark.asyncio
async def test_music_panel_rows():
    from commands.security.overview import MusicPanel, OverviewView

    settings = {
        "dj_role_id": None,
        "volume": 50,
        "autoplay": True,
        "max_bitrate": True,
        "artists": {},
        "everyone_controls": False,
    }

    class FakeCog:
        async def get_settings(self, guild_id):
            return settings

    bot = SimpleNamespace(get_cog=lambda name: FakeCog())
    panel = MusicPanel(bot=bot, guild=SimpleNamespace(id=10), viewer=None)
    await panel.load()
    view = OverviewView(panel, USER, None)
    texts = _texts(view)
    assert texts[0].endswith(" Music")
    assert texts[1:] == [
        "**DJ Role**: None",
        "**Volume**: 50%",
        "**Autoplay**",
        "**Max Bitrate**\n-# Set the voice channel to the max bitrate",
        "**Everyone Controls**",
    ]
    assert view.total_children_count <= 40
    json.dumps(view.to_components())


# --------------------------------------------------------------------------
# Queue logic
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_queue_edits():
    player = _player({"volume": 50, "autoplay": False})
    assert (player.volume, player.autoplay) == (50, False)
    a, b, c, d = (_track(name, "X", 60) for name in "abcd")

    assert player.enqueue([a, b]) == 1
    assert player.enqueue([c]) == 3
    assert player.enqueue([d], first=True) == 1
    assert [t.title for t in player.queue] == ["d", "a", "b", "c"]

    assert player.move(1, 4) is d
    assert [t.title for t in player.queue] == ["a", "b", "c", "d"]
    assert player.remove(2) is b
    assert player.skip_to(2) is c  # drops "a", nothing playing so it just wakes the loop
    assert [t.title for t in player.queue] == ["c", "d"]
    assert player.remaining() == 120
    player.shuffle()
    assert sorted(t.title for t in player.queue) == ["c", "d"]
    assert player.clear() == 2 and not player.queue


@pytest.mark.asyncio
async def test_repeat_modes_after_a_track_ends():
    player = _player()
    song = _track("song", "X", 60)

    player.repeat = "track"
    player._finished(song)
    assert list(player.queue) == [song] and not player.history

    player.queue.clear()
    player.skipped = True  # skipping moves on even when repeating the track
    player._finished(song)
    assert not player.queue and list(player.history) == [song]

    player.skipped = False
    player.repeat = "queue"
    player._finished(song)
    assert list(player.queue) == [song]

    player.queue.clear()
    song.start = 42.0  # put back by voice recovery: resumes, isn't filed away
    player._finished(song)
    assert not player.queue and len(player.history) == 2


@pytest.mark.asyncio
async def test_skip_while_loading_drops_the_loading_track():
    player = _player()
    assert player.skip() is False
    player.preparing = True
    assert player.skip() is True and player.drop_prepared


def test_spotify_match_picks_the_right_song(monkeypatch):
    from services import music_player

    results = [
        {"name": "Misery. - super slowed", "artists": [{"name": "pupsies"}], "duration_ms": 208050},
        {
            "name": "misery.",
            "artists": [{"name": "pupsies"}],
            "duration_ms": 166401,
            "external_urls": {"spotify": MISERY},
        },
    ]

    class FakeSpotify:
        async def search_tracks(self, query, limit=5):
            return results

    monkeypatch.setattr(music_player, "get_spotify_service", lambda: FakeSpotify())
    match = asyncio.run(music_player.spotify_match("misery.", "pupsies", 166))
    assert match["external_urls"]["spotify"] == MISERY
    assert asyncio.run(music_player.spotify_match("completely different", "nobody", 10)) is None
