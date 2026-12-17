"""Each linked person's Last.fm library in our database, kept the way .fmbot does it, so play counts,
who-knows and crowns are database lookups instead of one Last.fm call per person.

- index: the first time (or on /lastfm account update full) their all-time top artists, albums and
  tracks are saved, up to 4000 / 5000 / 6000, with their last 1000 plays.
- update: before a command reads the library, plays since the last update (minus 3 hours, to catch
  scrobbles sent late) are fetched; the ones not already in lastfm_plays are added to the counts.
  At most once a minute per person.
- refresh: the cog's loop updates people who used /lastfm in the last 15 days but weren't updated
  for 48 hours.

Linking on bloob.lol or with /link lastfm counts as linked too: bloob_status.users.lastfm_user is
read when lastfm_users has no row, and a changed username there starts a fresh index.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from ._api import Lastfm, LastfmError, as_list, text

INDEX_PAGES = {"artists": 4, "albums": 5, "tracks": 6}  # pages of 1000
RECENT_PAGES = 5  # pages of 200 plays
UPDATE_EVERY = timedelta(minutes=1)
OVERLAP = timedelta(hours=3)


class NotLinked(LastfmError):
    pass


def key(*parts: str) -> str:
    return "\x1f".join(p.strip().lower() for p in parts)


@dataclass
class Account:
    user_id: int
    username: str
    playcount: int
    registered_at: datetime | None
    indexed_at: datetime | None
    updated_at: datetime | None
    last_scrobble_at: datetime | None


def _played_at(track: dict) -> datetime | None:
    uts = (track.get("date") or {}).get("uts")
    return datetime.fromtimestamp(int(uts), UTC) if uts else None


class Library:
    def __init__(self, bot, api: Lastfm):
        self.bot = bot
        self.api = api
        self._locks: dict[int, asyncio.Lock] = {}

    @property
    def pg(self):
        return self.bot.pg

    # ---- linking ---------------------------------------------------------------

    async def site_username(self, user_id: int) -> str | None:
        """The Last.fm account connected on bloob.lol or with /link lastfm."""
        try:
            return await self.pg.fetchval("SELECT lastfm_user FROM bloob_status.users WHERE id = $1", str(user_id))
        except Exception:  # the status site's tables aren't there (local runs)
            return None

    async def account(self, user_id: int) -> Account | None:
        row = await self.pg.fetchrow("SELECT * FROM lastfm_users WHERE user_id = $1", user_id)
        site = await self.site_username(user_id)
        if site and (row is None or row["username"].lower() != site.lower()):
            await self.link(user_id, site)
            row = await self.pg.fetchrow("SELECT * FROM lastfm_users WHERE user_id = $1", user_id)
        return Account(**{k: row[k] for k in Account.__dataclass_fields__}) if row else None

    async def username(self, user_id: int) -> str | None:
        acc = await self.account(user_id)
        return acc.username if acc else None

    async def link(self, user_id: int, username: str) -> None:
        """Links (or relinks) an account; a different username drops the old library."""
        old = await self.pg.fetchval("SELECT username FROM lastfm_users WHERE user_id = $1", user_id)
        await self.pg.execute(
            """INSERT INTO lastfm_users (user_id, username) VALUES ($1, $2)
               ON CONFLICT (user_id) DO UPDATE SET username = EXCLUDED.username""",
            user_id,
            username,
        )
        if old and old.lower() != username.lower():
            await self.clear(user_id)

    async def clear(self, user_id: int) -> None:
        for table in ("lastfm_artists", "lastfm_albums", "lastfm_tracks", "lastfm_plays"):
            await self.pg.execute(f"DELETE FROM {table} WHERE user_id = $1", user_id)
        await self.pg.execute(
            "UPDATE lastfm_users SET indexed_at = NULL, updated_at = NULL, last_scrobble_at = NULL WHERE user_id = $1",
            user_id,
        )

    async def unlink(self, user_id: int) -> None:
        await self.pg.execute("DELETE FROM lastfm_users WHERE user_id = $1", user_id)

    # ---- index / update ----------------------------------------------------------

    async def ready(self, user_id: int, *, force: bool = False) -> Account:
        """The account with its library up to date (indexing it the first time)."""
        acc = await self.account(user_id)
        if acc is None:
            raise NotLinked("You haven't linked **Last.fm**. Use `/lastfm account login`")
        lock = self._locks.setdefault(user_id, asyncio.Lock())
        async with lock:
            acc = await self.account(user_id)
            if acc.indexed_at is None:
                await self.index(acc)
            elif force or acc.updated_at is None or datetime.now(UTC) - acc.updated_at >= UPDATE_EVERY:
                await self.update(acc)
            await self.pg.execute("UPDATE lastfm_users SET used_at = NOW() WHERE user_id = $1", user_id)
            return await self.account(user_id)

    async def _top_all(self, kind: str, username: str) -> list[dict]:
        """All-time top list: the first page says how many there are, the rest load side by side."""
        first = await self.api.top(kind, username, "overall", limit=1000, page=1)
        pages = min(INDEX_PAGES[kind], int((first.get("@attr") or {}).get("totalPages") or 1))
        rest = await asyncio.gather(
            *(self.api.top(kind, username, "overall", limit=1000, page=p) for p in range(2, pages + 1))
        )
        return [it for data in (first, *rest) for it in as_list(data.get(kind[:-1]))]

    async def _recent_plays(self, username: str, since: datetime | None, pages: int) -> list[tuple]:
        plays: list[tuple] = []
        start = int(since.timestamp()) if since else None
        for page in range(1, pages + 1):
            data = await self.api.recent(username, limit=200, page=page, since=start)
            for t in as_list(data.get("track")):
                when = _played_at(t)
                if when:  # skip the song playing right now: it isn't scrobbled yet
                    plays.append((when, text(t.get("artist")), text(t.get("album")), t.get("name") or ""))
            if page >= int((data.get("@attr") or {}).get("totalPages") or 1):
                break
        return plays

    async def index(self, acc: Account) -> dict:
        """Saves their whole library again from Last.fm."""
        info, artists, albums, tracks, plays = await asyncio.gather(
            self.api.user(acc.username),
            self._top_all("artists", acc.username),
            self._top_all("albums", acc.username),
            self._top_all("tracks", acc.username),
            self._recent_plays(acc.username, None, RECENT_PAGES),
        )
        registered = (info.get("registered") or {}).get("unixtime")

        async with self.pg.pool.acquire() as conn, conn.transaction():
            for table in ("lastfm_artists", "lastfm_albums", "lastfm_tracks", "lastfm_plays"):
                await conn.execute(f"DELETE FROM {table} WHERE user_id = $1", acc.user_id)
            artist_rows = {}
            for a in artists:
                k = key(a.get("name") or "")
                if k and k not in artist_rows:
                    artist_rows[k] = (acc.user_id, k, a["name"], int(a.get("playcount") or 0))
            await conn.copy_records_to_table(
                "lastfm_artists", records=list(artist_rows.values()), columns=["user_id", "key", "name", "plays"]
            )
            for table, items in (("lastfm_albums", albums), ("lastfm_tracks", tracks)):
                rows = {}
                for it in items:
                    artist = text(it.get("artist"))
                    k = key(artist, it.get("name") or "")
                    if artist and it.get("name") and k not in rows:
                        rows[k] = (acc.user_id, k, key(artist), artist, it["name"], int(it.get("playcount") or 0))
                await conn.copy_records_to_table(
                    table,
                    records=list(rows.values()),
                    columns=["user_id", "key", "artist_key", "artist", "name", "plays"],
                )
            seen = {}
            for p in plays:
                seen.setdefault(p[0], (acc.user_id, *p))
            await conn.copy_records_to_table(
                "lastfm_plays",
                records=list(seen.values()),
                columns=["user_id", "played_at", "artist", "album", "track"],
            )
            await conn.execute(
                """UPDATE lastfm_users SET playcount = $2, registered_at = $3, indexed_at = NOW(), updated_at = NOW(),
                   last_scrobble_at = $4 WHERE user_id = $1""",
                acc.user_id,
                int(info.get("playcount") or 0),
                datetime.fromtimestamp(int(registered), UTC) if registered else None,
                max(seen) if seen else None,
            )
        return {"artists": len(artist_rows), "albums": len(albums), "tracks": len(tracks)}

    async def update(self, acc: Account) -> int:
        """Adds the plays since the last update to the counts; how many were new."""
        since = (acc.last_scrobble_at or datetime.now(UTC) - timedelta(days=14)) - OVERLAP
        plays = await self._recent_plays(acc.username, since, 10)
        if not plays:
            await self.pg.execute("UPDATE lastfm_users SET updated_at = NOW() WHERE user_id = $1", acc.user_id)
            return 0
        async with self.pg.pool.acquire() as conn, conn.transaction():
            new = await conn.fetch(
                """INSERT INTO lastfm_plays (user_id, played_at, artist, album, track)
                   SELECT $1, * FROM unnest($2::timestamptz[], $3::text[], $4::text[], $5::text[])
                   ON CONFLICT DO NOTHING RETURNING played_at, artist, album, track""",
                acc.user_id,
                [p[0] for p in plays],
                [p[1] for p in plays],
                [p[2] for p in plays],
                [p[3] for p in plays],
            )
            if new:
                artists: dict[str, list] = {}
                albums: dict[str, list] = {}
                tracks: dict[str, list] = {}
                for r in new:
                    artists.setdefault(key(r["artist"]), [r["artist"], 0])[1] += 1
                    if r["album"]:
                        albums.setdefault(key(r["artist"], r["album"]), [r["artist"], r["album"], 0])[2] += 1
                    tracks.setdefault(key(r["artist"], r["track"]), [r["artist"], r["track"], 0])[2] += 1
                await conn.execute(
                    """INSERT INTO lastfm_artists (user_id, key, name, plays)
                       SELECT $1, * FROM unnest($2::text[], $3::text[], $4::int[])
                       ON CONFLICT (user_id, key) DO UPDATE SET plays = lastfm_artists.plays + EXCLUDED.plays""",
                    acc.user_id,
                    list(artists),
                    [v[0] for v in artists.values()],
                    [v[1] for v in artists.values()],
                )
                for table, rows in (("lastfm_albums", albums), ("lastfm_tracks", tracks)):
                    await conn.execute(
                        f"""INSERT INTO {table} (user_id, key, artist_key, artist, name, plays)
                            SELECT $1, * FROM unnest($2::text[], $3::text[], $4::text[], $5::text[], $6::int[])
                            ON CONFLICT (user_id, key) DO UPDATE SET plays = {table}.plays + EXCLUDED.plays""",
                        acc.user_id,
                        list(rows),
                        [key(v[0]) for v in rows.values()],
                        [v[0] for v in rows.values()],
                        [v[1] for v in rows.values()],
                        [v[2] for v in rows.values()],
                    )
            await conn.execute(
                """UPDATE lastfm_users SET playcount = playcount + $2, updated_at = NOW(),
                   last_scrobble_at = GREATEST(COALESCE(last_scrobble_at, $3), $3) WHERE user_id = $1""",
                acc.user_id,
                len(new),
                max(p[0] for p in plays),
            )
        return len(new)

    async def refresh_stale(self, limit: int = 20) -> None:
        """Background: people who used /lastfm lately but weren't updated for 48 hours."""
        rows = await self.pg.fetch(
            """SELECT user_id FROM lastfm_users
               WHERE indexed_at IS NOT NULL AND used_at > NOW() - INTERVAL '15 days'
                 AND (updated_at IS NULL OR updated_at < NOW() - INTERVAL '48 hours')
               ORDER BY updated_at NULLS FIRST LIMIT $1""",
            limit,
        )
        for r in rows:
            try:
                await self.ready(r["user_id"], force=True)
            except LastfmError:
                await self.pg.execute("UPDATE lastfm_users SET updated_at = NOW() WHERE user_id = $1", r["user_id"])

    # ---- reads ---------------------------------------------------------------------

    async def plays(self, table: str, user_id: int, k: str) -> int | None:
        """Plays for one artist / album / track from the library; None when it isn't in it."""
        return await self.pg.fetchval(f"SELECT plays FROM {table} WHERE user_id = $1 AND key = $2", user_id, k)

    async def top_for_artist(self, table: str, user_id: int, artist: str, limit: int = 10) -> list:
        return await self.pg.fetch(
            f"SELECT name, plays FROM {table} WHERE user_id = $1 AND artist_key = $2 ORDER BY plays DESC LIMIT $3",
            user_id,
            key(artist),
            limit,
        )

    async def top_artist(self, user_id: int):
        return await self.pg.fetchrow(
            "SELECT name, plays FROM lastfm_artists WHERE user_id = $1 ORDER BY plays DESC LIMIT 1", user_id
        )
