"""Database model for guild giveaways."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from database.models._sql import checked_columns

log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from main import Bot


class GiveawayModel:
    """PostgreSQL storage and query operations for guild giveaways."""

    def __init__(self, bot: Bot):
        self.bot = bot

    @property
    def pg(self):
        return self.bot.pg

    @property
    def redis(self):
        return self.bot.redis

    async def create_giveaway(self, **fields: Any) -> dict[str, Any]:
        """Insert a newly created giveaway. ``message_id``, ``guild_id``, ``channel_id``, ``host_id``, ``prize`` and
        ``ends_at`` are required; every other column of guild_giveaways can be given too."""
        host_id = int(fields["host_id"])
        if self.bot.usersdb:
            try:
                await self.bot.usersdb.ensure(str(host_id))
            except TypeError:
                await self.bot.usersdb.ensure(host_id, int(fields["guild_id"]))
        fields.setdefault("host_ids", [host_id])

        keys = list(fields)
        columns = await checked_columns(self.pg, "guild_giveaways", keys)
        placeholders = ", ".join(f"${i}" for i in range(1, len(keys) + 1))
        row = await self.pg.fetchrow(
            f"INSERT INTO guild_giveaways ({', '.join(columns)}) VALUES ({placeholders}) RETURNING *",
            *(fields[key] for key in keys),
        )
        return dict(row) if row else {}

    async def get_giveaway(self, message_id: int) -> dict[str, Any] | None:
        """Fetch a single giveaway by message ID."""
        row = await self.pg.fetchrow(
            "SELECT * FROM guild_giveaways WHERE message_id = $1",
            int(message_id),
        )
        return dict(row) if row else None

    async def get_active_giveaways(self, guild_id: int) -> list[dict[str, Any]]:
        """Fetch all currently active giveaways in a guild, sorted by end time."""
        rows = await self.pg.fetch(
            """SELECT * FROM guild_giveaways
               WHERE guild_id = $1 AND ended = FALSE AND cancelled = FALSE
               ORDER BY ends_at ASC""",
            int(guild_id),
        )
        return [dict(r) for r in rows]

    async def get_ended_giveaways(self, guild_id: int) -> list[dict[str, Any]]:
        """The guild's 25 most recently ended giveaways, newest first."""
        rows = await self.pg.fetch(
            """SELECT * FROM guild_giveaways
               WHERE guild_id = $1 AND ended = TRUE AND cancelled = FALSE
               ORDER BY ends_at DESC LIMIT 25""",
            int(guild_id),
        )
        return [dict(r) for r in rows]

    async def reaction_message_ids(self) -> set[int]:
        """Message ids of the running giveaways members enter by reacting."""
        rows = await self.pg.fetch(
            """SELECT message_id FROM guild_giveaways
               WHERE entry = 'reaction' AND ended = FALSE AND cancelled = FALSE"""
        )
        return {r["message_id"] for r in rows}

    async def get_expired_giveaways(self) -> list[dict[str, Any]]:
        """Fetch giveaways across all guilds that have reached their end time but are not marked ended."""
        rows = await self.pg.fetch(
            """SELECT * FROM guild_giveaways
               WHERE ended = FALSE AND cancelled = FALSE AND ends_at <= NOW()
               ORDER BY ends_at ASC"""
        )
        return [dict(r) for r in rows]

    async def update_giveaway(self, message_id: int, **fields) -> dict[str, Any] | None:
        """Update arbitrary columns of a giveaway record and return the updated row."""
        valid_columns = {
            "prize",
            "winners_count",
            "ends_at",
            "color",
            "image_url",
            "thumbnail_url",
            "description",
            "host_id",
            "required_role_ids",
            "allowed_role_ids",
            "min_level",
            "max_level",
            "ended",
            "cancelled",
            "winner_ids",
            "emoji",
            "message",
            "end_message",
            "win_message",
            "hide_winners",
            "award_role_ids",
            "host_ids",
            "account_age_days",
            "server_stay_days",
        }
        updates = []
        values = [int(message_id)]
        idx = 2

        for key, val in fields.items():
            if key not in valid_columns:
                continue
            updates.append(f"{key} = ${idx}")
            values.append(val)
            idx += 1

        if not updates:
            return await self.get_giveaway(message_id)

        query = f"""UPDATE guild_giveaways
                    SET {", ".join(updates)}
                    WHERE message_id = $1
                    RETURNING *"""
        row = await self.pg.fetchrow(query, *values)
        return dict(row) if row else None

    async def claim_giveaway_for_ending(self, message_id: int) -> dict[str, Any] | None:
        """Atomically claim a giveaway for ending, preventing concurrent end races."""
        row = await self.pg.fetchrow(
            """UPDATE guild_giveaways
               SET ended = TRUE, ends_at = LEAST(ends_at, NOW())
               WHERE message_id = $1 AND ended = FALSE AND cancelled = FALSE
               RETURNING *""",
            int(message_id),
        )
        return dict(row) if row else None

    async def update_winners(self, message_id: int, winner_ids: list[int]) -> bool:
        """Update the stored winner IDs for a giveaway (e.g. after reroll)."""
        await self.pg.execute(
            """UPDATE guild_giveaways
               SET winner_ids = $2
               WHERE message_id = $1""",
            int(message_id),
            [int(w) for w in winner_ids],
        )
        return True

    async def cancel_giveaway(self, message_id: int) -> bool:
        """Mark a giveaway as cancelled."""
        res = await self.pg.execute(
            """UPDATE guild_giveaways
               SET ended = TRUE, cancelled = TRUE
               WHERE message_id = $1 AND ended = FALSE""",
            int(message_id),
        )
        return res != "UPDATE 0"

    async def delete_giveaway(self, message_id: int) -> bool:
        """Delete a giveaway record entirely."""
        await self.pg.execute(
            "DELETE FROM guild_giveaways WHERE message_id = $1",
            int(message_id),
        )
        return True

    # ------------------------------------------------------------- settings
    async def get_entry_default(self, guild_id: int) -> str:
        """How members enter a giveaway when nothing else says: ``reaction`` (until changed) or ``button``."""
        value = await self.pg.fetchval(
            "SELECT entry FROM guild_giveaway_settings WHERE guild_id = $1",
            int(guild_id),
        )
        return value or "reaction"

    async def set_entry_default(self, guild_id: int, entry: str) -> None:
        await self.bot.guildsdb.ensure(str(guild_id))
        await self.pg.execute(
            """INSERT INTO guild_giveaway_settings (guild_id, entry) VALUES ($1, $2)
               ON CONFLICT (guild_id) DO UPDATE SET entry = EXCLUDED.entry""",
            int(guild_id),
            entry,
        )

    # -------------------------------------------------------------- presets
    async def get_presets(self, guild_id: int) -> list[dict[str, Any]]:
        rows = await self.pg.fetch(
            "SELECT * FROM guild_giveaway_presets WHERE guild_id = $1 ORDER BY id",
            int(guild_id),
        )
        return [dict(r) for r in rows]

    async def get_preset(self, guild_id: int, preset_id: int) -> dict[str, Any] | None:
        row = await self.pg.fetchrow(
            "SELECT * FROM guild_giveaway_presets WHERE guild_id = $1 AND id = $2",
            int(guild_id),
            int(preset_id),
        )
        return dict(row) if row else None

    async def create_preset(self, guild_id: int, name: str) -> dict[str, Any]:
        await self.bot.guildsdb.ensure(str(guild_id))
        row = await self.pg.fetchrow(
            "INSERT INTO guild_giveaway_presets (guild_id, name) VALUES ($1, $2) RETURNING *",
            int(guild_id),
            name,
        )
        return dict(row)

    async def update_preset(self, guild_id: int, preset_id: int, **fields: Any) -> dict[str, Any] | None:
        if not fields:
            return await self.get_preset(guild_id, preset_id)
        keys = list(fields)
        columns = await checked_columns(self.pg, "guild_giveaway_presets", keys, protected=("id", "guild_id"))
        sets = ", ".join(f"{column} = ${i}" for i, column in enumerate(columns, start=3))
        row = await self.pg.fetchrow(
            f"UPDATE guild_giveaway_presets SET {sets} WHERE guild_id = $1 AND id = $2 RETURNING *",
            int(guild_id),
            int(preset_id),
            *(fields[key] for key in keys),
        )
        return dict(row) if row else None

    async def delete_presets(self, guild_id: int, preset_ids: list[int]) -> None:
        await self.pg.execute(
            "DELETE FROM guild_giveaway_presets WHERE guild_id = $1 AND id = ANY($2::int[])",
            int(guild_id),
            [int(i) for i in preset_ids],
        )

    # ------------------------------------------------------------- entrants
    async def ensure_entrants_table(self) -> None:
        """Ensure the giveaway_entrants table exists in PostgreSQL."""
        if not self.pg or not getattr(self.pg, "pool", None):
            return
        try:
            await self.pg.execute(
                """CREATE TABLE IF NOT EXISTS giveaway_entrants (
                    message_id BIGINT NOT NULL REFERENCES guild_giveaways(message_id) ON DELETE CASCADE,
                    user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    entered_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY (message_id, user_id)
                );
                CREATE INDEX IF NOT EXISTS idx_giveaway_entrants_message_id ON giveaway_entrants(message_id);"""
            )
        except Exception:
            log.exception("ensure_entrants_table failed")

    async def add_entrant(self, message_id: int, user_id: int, guild_id: int | None = None) -> bool:
        """Add a user as an entrant to a giveaway."""
        if self.bot.usersdb:
            try:
                await self.bot.usersdb.ensure(str(user_id))
            except TypeError:
                if guild_id:
                    await self.bot.usersdb.ensure(user_id, guild_id)
                else:
                    await self.bot.usersdb.ensure(user_id)
        elif hasattr(self.bot.usersdb, "ensure_user"):
            await self.bot.usersdb.ensure_user(user_id)
        else:
            await self.pg.execute(
                "INSERT INTO users (user_id) VALUES ($1) ON CONFLICT DO NOTHING",
                int(user_id),
            )
        try:
            res = await self.pg.execute(
                """INSERT INTO giveaway_entrants (message_id, user_id)
                   VALUES ($1, $2)
                   ON CONFLICT (message_id, user_id) DO NOTHING""",
                int(message_id),
                int(user_id),
            )
            return res == "INSERT 0 1"
        except Exception:
            await self.ensure_entrants_table()
            res = await self.pg.execute(
                """INSERT INTO giveaway_entrants (message_id, user_id)
                   VALUES ($1, $2)
                   ON CONFLICT (message_id, user_id) DO NOTHING""",
                int(message_id),
                int(user_id),
            )
            return res == "INSERT 0 1"

    async def remove_entrant(self, message_id: int, user_id: int) -> bool:
        """Remove a user from giveaway entrants."""
        try:
            res = await self.pg.execute(
                "DELETE FROM giveaway_entrants WHERE message_id = $1 AND user_id = $2",
                int(message_id),
                int(user_id),
            )
            return res == "DELETE 1"
        except Exception:
            await self.ensure_entrants_table()
            return False

    async def is_entrant(self, message_id: int, user_id: int) -> bool:
        """Check if user has entered the giveaway."""
        try:
            val = await self.pg.fetchval(
                "SELECT 1 FROM giveaway_entrants WHERE message_id = $1 AND user_id = $2",
                int(message_id),
                int(user_id),
            )
            return bool(val)
        except Exception:
            await self.ensure_entrants_table()
            val = await self.pg.fetchval(
                "SELECT 1 FROM giveaway_entrants WHERE message_id = $1 AND user_id = $2",
                int(message_id),
                int(user_id),
            )
            return bool(val)

    async def get_entrants(self, message_id: int) -> list[int]:
        """Fetch all entrant user IDs for a giveaway."""
        try:
            rows = await self.pg.fetch(
                "SELECT user_id FROM giveaway_entrants WHERE message_id = $1 ORDER BY entered_at",
                int(message_id),
            )
            return [r["user_id"] for r in rows]
        except Exception:
            await self.ensure_entrants_table()
            rows = await self.pg.fetch(
                "SELECT user_id FROM giveaway_entrants WHERE message_id = $1 ORDER BY entered_at",
                int(message_id),
            )
            return [r["user_id"] for r in rows]

    async def count_entrants(self, message_id: int) -> int:
        """How many members have entered a giveaway."""
        try:
            return int(
                await self.pg.fetchval(
                    "SELECT COUNT(*) FROM giveaway_entrants WHERE message_id = $1",
                    int(message_id),
                )
                or 0
            )
        except Exception:
            await self.ensure_entrants_table()
            return 0
