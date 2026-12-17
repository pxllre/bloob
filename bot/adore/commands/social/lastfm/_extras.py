"""/lastfm settings and extras: the now playing colour and layout, up/down reactions on now playing
posts (and their scoreboards), members hidden from whoknows, and album artwork people submit and vote
on. Personal settings live in the users table's lastfm_* columns, server ones in guilds."""

from __future__ import annotations

import re

from database.models._sql import decode_json

from ._library import key

HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")
# a custom emoji (<:name:id> or <a:name:id>) or a short unicode one
EMOJI = re.compile(r"^(<a?:\w{2,32}:\d{15,21}>|[^\s\w<>]{1,8})$")

# {track.name} … in a custom now playing layout, filled in by layout_values()
LAYOUT_VARS = {
    "{track.name}": "Song name",
    "{track.url}": "Song link on Last.fm",
    "{track.plays}": "Your plays of the song",
    "{artist.name}": "Artist name",
    "{artist.url}": "Artist link on Last.fm",
    "{artist.plays}": "Your plays of the artist",
    "{album.name}": "Album name",
    "{album.cover}": "Album cover",
    "{lastfm.name}": "Last.fm username",
    "{lastfm.url}": "Last.fm profile link",
    "{lastfm.scrobbles}": "Total scrobbles",
    "{lastfm.status}": "Now playing / Last played",
}


def fill_layout(script: str, values: dict[str, str]) -> str:
    for var, value in values.items():
        script = script.replace(var, value)
    return script


class Extras:
    def __init__(self, bot):
        self.bot = bot

    @property
    def pg(self):
        return self.bot.pg

    # ---- personal settings (users.lastfm_color / lastfm_mode / lastfm_reactions) -----

    async def user(self, user_id: int) -> dict:
        return await self.bot.usersdb.get(str(user_id)) or {}

    async def set_user(self, user_id: int, **fields) -> None:
        await self.bot.usersdb.update(str(user_id), **fields)

    async def color(self, user_id: int) -> int | None:
        value = (await self.user(user_id)).get("lastfm_color")
        m = HEX.match(value or "")
        return int(m.group(1), 16) if m else None

    async def layout(self, user_id: int) -> str | None:
        return (await self.user(user_id)).get("lastfm_mode") or None

    # ---- reactions on now playing --------------------------------------------------

    async def reactions(self, guild_id: int | None, user_id: int) -> tuple[str, str] | None:
        """Their own up/down reactions, else the server's; None when neither is set."""
        mine = decode_json((await self.user(user_id)).get("lastfm_reactions"))
        if isinstance(mine, dict) and mine.get("up") and mine.get("down"):
            return mine["up"], mine["down"]
        if guild_id:
            server = decode_json((await self.bot.guildsdb.get(str(guild_id)) or {}).get("lastfm_reactions"))
            if isinstance(server, dict) and server.get("up") and server.get("down"):
                return server["up"], server["down"]
        return None

    async def record_post(self, message_id: int, guild_id: int, user_id: int, up: str, down: str) -> None:
        await self.pg.execute(
            """INSERT INTO lastfm_np_posts (message_id, guild_id, user_id, up, down) VALUES ($1, $2, $3, $4, $5)
               ON CONFLICT DO NOTHING""",
            message_id,
            guild_id,
            user_id,
            up,
            down,
        )

    async def count_reaction(self, message_id: int, emoji: str, voter: int, delta: int) -> None:
        """A reaction added (+1) or removed (-1) on a now playing post; the poster's own don't count."""
        post = await self.pg.fetchrow("SELECT user_id, up, down FROM lastfm_np_posts WHERE message_id = $1", message_id)
        if not post or post["user_id"] == voter:
            return
        column = "upvotes" if emoji == post["up"] else "downvotes" if emoji == post["down"] else None
        if column:
            await self.pg.execute(
                f"UPDATE lastfm_np_posts SET {column} = GREATEST(0, {column} + $2) WHERE message_id = $1",
                message_id,
                delta,
            )

    async def scoreboard(self, guild_id: int | None, limit: int = 100):
        """Members by the votes on their now playing posts (here, or everywhere when None)."""
        return await self.pg.fetch(
            """SELECT user_id, sum(upvotes)::int AS up, sum(downvotes)::int AS down
               FROM lastfm_np_posts WHERE ($1::bigint IS NULL OR guild_id = $1)
               GROUP BY user_id HAVING sum(upvotes) + sum(downvotes) > 0
               ORDER BY sum(upvotes) - sum(downvotes) DESC, sum(upvotes) DESC LIMIT $2""",
            guild_id,
            limit,
        )

    # ---- hidden from whoknows (guilds.lastfm_hide) ---------------------------------------

    async def hidden(self, guild_id: int) -> set[int]:
        raw = decode_json((await self.bot.guildsdb.get(str(guild_id)) or {}).get("lastfm_hide"), [])
        return {int(x) for x in raw or [] if str(x).isdigit()}

    async def set_hidden(self, guild_id: int, ids: set[int]) -> None:
        await self.bot.guildsdb.update(str(guild_id), lastfm_hide=[str(x) for x in sorted(ids)])

    # ---- album artwork ---------------------------------------------------------------------

    async def artwork(self, artist: str, album: str) -> str | None:
        """The submitted cover with the most votes for an album."""
        return await self.pg.fetchval(
            """SELECT a.url FROM lastfm_artworks a LEFT JOIN lastfm_artwork_votes v ON v.artwork_id = a.id
               WHERE a.album_key = $1 GROUP BY a.id ORDER BY count(v.user_id) DESC, a.created_at DESC LIMIT 1""",
            key(artist, album),
        )

    async def submit_artwork(self, artist: str, album: str, url: str, user_id: int) -> None:
        """Their cover for an album (one each; a new one replaces theirs), with their own vote on it."""
        k = key(artist, album)
        art_id = await self.pg.fetchval(
            """INSERT INTO lastfm_artworks (album_key, artist, album, url, user_id) VALUES ($1, $2, $3, $4, $5)
               ON CONFLICT (album_key, user_id) DO UPDATE SET url = EXCLUDED.url, created_at = NOW() RETURNING id""",
            k,
            artist,
            album,
            url,
            user_id,
        )
        await self.vote(k, user_id, art_id)

    async def remove_artwork(self, artist: str, album: str, user_id: int) -> bool:
        res = await self.pg.execute(
            "DELETE FROM lastfm_artworks WHERE album_key = $1 AND user_id = $2", key(artist, album), user_id
        )
        return res.endswith("1")

    async def artworks(self, artist: str, album: str):
        return await self.pg.fetch(
            """SELECT a.id, a.url, a.user_id, count(v.user_id)::int AS votes
               FROM lastfm_artworks a LEFT JOIN lastfm_artwork_votes v ON v.artwork_id = a.id
               WHERE a.album_key = $1 GROUP BY a.id ORDER BY votes DESC, a.created_at DESC LIMIT 25""",
            key(artist, album),
        )

    async def vote(self, album_key: str, user_id: int, artwork_id: int) -> None:
        """One vote per person per album; voting again moves it."""
        await self.pg.execute(
            """INSERT INTO lastfm_artwork_votes (album_key, user_id, artwork_id) VALUES ($1, $2, $3)
               ON CONFLICT (album_key, user_id) DO UPDATE SET artwork_id = EXCLUDED.artwork_id""",
            album_key,
            user_id,
            artwork_id,
        )
