"""Crowns, with .fmbot's rules: in each server an artist's crown belongs to its top listener with at
least 30 plays. The holder's count follows their plays; when someone passes them, the holder's own
library is updated first (they may have listened since), and only then is the crown stolen. Holders
who left the server lose it. "Claim crowns" takes every crown someone leads in one go."""

from __future__ import annotations

from dataclasses import dataclass

from ._library import Library, key

MIN_PLAYS = 30


@dataclass
class CrownResult:
    holder: int | None  # user id with the crown after the check
    plays: int = 0
    claimed: bool = False  # first crown for this artist here
    stolen_from: int | None = None
    stolen_plays: int = 0


class Crowns:
    def __init__(self, bot, library: Library):
        self.bot = bot
        self.library = library

    @property
    def pg(self):
        return self.bot.pg

    async def current(self, guild_id: int, artist: str):
        return await self.pg.fetchrow(
            "SELECT * FROM lastfm_crowns WHERE guild_id = $1 AND artist_key = $2 AND active", guild_id, key(artist)
        )

    async def check(
        self, guild_id: int, artist: str, listeners: list[tuple[int, int]], members: set[int]
    ) -> CrownResult:
        """``listeners``: (user id, plays) for this artist among the server's members, most first."""
        crown = await self.current(guild_id, artist)
        top = next(((uid, plays) for uid, plays in listeners if plays >= MIN_PLAYS), None)
        if crown and crown["user_id"] not in members:  # the holder left
            await self._end(crown["id"])
            crown = None
        if top is None:
            return CrownResult(holder=crown["user_id"] if crown else None, plays=crown["plays"] if crown else 0)
        uid, plays = top
        if crown is None:
            await self._give(guild_id, uid, artist, plays)
            return CrownResult(holder=uid, plays=plays, claimed=True)
        if crown["user_id"] == uid:
            if plays != crown["plays"]:
                await self.pg.execute(
                    "UPDATE lastfm_crowns SET plays = $2, updated_at = NOW() WHERE id = $1", crown["id"], plays
                )
            return CrownResult(holder=uid, plays=plays)
        # someone passed the holder: count the holder's newest plays before taking it
        holder = crown["user_id"]
        try:
            await self.library.ready(holder, force=True)
        except Exception:
            pass
        holder_plays = await self.library.plays("lastfm_artists", holder, key(artist)) or 0
        if holder_plays >= plays:
            await self.pg.execute(
                "UPDATE lastfm_crowns SET plays = $2, updated_at = NOW() WHERE id = $1", crown["id"], holder_plays
            )
            return CrownResult(holder=holder, plays=holder_plays)
        await self._end(crown["id"], holder_plays)
        await self._give(guild_id, uid, artist, plays)
        return CrownResult(holder=uid, plays=plays, stolen_from=holder, stolen_plays=holder_plays)

    async def _end(self, crown_id: int, plays: int | None = None) -> None:
        await self.pg.execute(
            "UPDATE lastfm_crowns SET active = FALSE, plays = COALESCE($2, plays), updated_at = NOW() WHERE id = $1",
            crown_id,
            plays,
        )

    async def _give(self, guild_id: int, user_id: int, artist: str, plays: int, *, seeded: bool = False) -> None:
        await self.pg.execute(
            """INSERT INTO lastfm_crowns (guild_id, user_id, artist_key, artist, start_plays, plays, seeded)
               VALUES ($1, $2, $3, $4, $5, $5, $6) ON CONFLICT DO NOTHING""",
            guild_id,
            user_id,
            key(artist),
            artist,
            plays,
            seeded,
        )

    async def claim(self, guild_id: int, user_id: int, members: set[int]) -> int:
        """Every crown this person leads in the server (30+ plays, more than any other member); how many
        they got."""
        rows = await self.pg.fetch(
            """WITH mine AS (SELECT key, name, plays FROM lastfm_artists WHERE user_id = $1 AND plays >= $3),
                    others AS (SELECT a.key, max(a.plays) AS best FROM lastfm_artists a JOIN mine USING (key)
                               WHERE a.user_id = ANY($2::bigint[]) AND a.user_id <> $1 GROUP BY a.key)
               SELECT m.key, m.name, m.plays, c.id AS crown_id, c.user_id AS holder
               FROM mine m LEFT JOIN others o USING (key)
               LEFT JOIN lastfm_crowns c ON c.guild_id = $4 AND c.artist_key = m.key AND c.active
               WHERE m.plays > COALESCE(o.best, 0)""",
            user_id,
            list(members),
            MIN_PLAYS,
            guild_id,
        )
        got = 0
        for r in rows:
            if r["holder"] == user_id:
                await self.pg.execute(
                    "UPDATE lastfm_crowns SET plays = $2, updated_at = NOW() WHERE id = $1", r["crown_id"], r["plays"]
                )
                continue
            if r["crown_id"]:
                await self._end(r["crown_id"])
            await self._give(guild_id, user_id, r["name"], r["plays"], seeded=True)
            got += 1
        return got

    async def of(self, guild_id: int, user_id: int):
        return await self.pg.fetch(
            "SELECT artist, plays FROM lastfm_crowns WHERE guild_id = $1 AND user_id = $2 AND active ORDER BY plays DESC",
            guild_id,
            user_id,
        )

    async def most(self, guild_id: int, members: set[int]):
        return await self.pg.fetch(
            """SELECT user_id, count(*) AS crowns FROM lastfm_crowns
               WHERE guild_id = $1 AND active AND user_id = ANY($2::bigint[])
               GROUP BY user_id ORDER BY crowns DESC LIMIT 100""",
            guild_id,
            list(members),
        )
