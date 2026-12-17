"""
PostgreSQL Guild Model v2 - 3-Bounded-Context Architecture.

All guild operations use normalized tables instead of JSONB blobs.
The guilds table only stores scalar config (prefix, fakeowner, channels, etc.)
"""

import json
import logging
from datetime import datetime
from typing import Any

from database.models._sql import checked_columns, decode_json
from utils.setup import color

log = logging.getLogger(__name__)


def _with_json(row, **columns) -> dict | None:
    """Turn a record into a dict, decoding the named JSONB columns (value = default)."""
    if row is None:
        return None
    result = dict(row)
    for col, default in columns.items():
        if col in result:
            result[col] = decode_json(result[col], default)
    return result


def _invalidate_event_cache(bot, guild_id: str) -> None:
    cache = getattr(bot, "event_cache", None)
    if cache:
        cache.invalidate_guild(str(guild_id))


class GuildModel:
    """PostgreSQL guild data operations."""

    def __init__(self, bot):
        self.bot = bot

    @property
    def pg(self):
        return self.bot.pg

    @property
    def redis(self):
        return self.bot.redis

    # =========================================================================
    # Core Guild Operations
    # =========================================================================

    async def get(self, guild_id: str) -> dict:
        """Get guild by ID, returns empty dict if not found."""
        if not self.pg:
            return {}
        gid = str(guild_id)
        if self.bot.redis and self.bot.redis.enabled:
            try:
                cached = await self.bot.redis.get(f"guild:{gid}")
                if isinstance(cached, dict):
                    return cached if cached.get("_exists", True) else {}
            except Exception:
                log.exception("get failed")

        row = await self.pg.fetchrow("SELECT * FROM guilds WHERE guild_id = $1", int(gid))

        if not row:
            if self.bot.redis and self.bot.redis.enabled:
                try:
                    await self.bot.redis.set(f"guild:{gid}", {"_exists": False}, ttl=1800)
                except Exception:
                    log.exception("get failed")
            return {}

        result = dict(row)

        # Parse JSONB strings back to dictionaries for antiraid_bot_config
        if "antiraid_bot_config" in result and isinstance(result["antiraid_bot_config"], str):
            try:
                result["antiraid_bot_config"] = json.loads(result["antiraid_bot_config"])
            except (json.JSONDecodeError, TypeError):
                log.warning(
                    f"[DB] Failed to parse antiraid_bot_config for guild {guild_id}: {result['antiraid_bot_config']}"
                )
                result["antiraid_bot_config"] = {"enabled": False, "punishment": "kick"}

        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.set(f"guild:{gid}", result, ttl=1800)
            except Exception:
                log.exception("get failed")

        return result

    async def create(self, guild_id: str) -> dict:
        """Create guild with default values."""
        if not self.pg:
            return {}
        # Ensure system_users exists for the bot to reference
        try:
            await self.pg.execute(
                "INSERT INTO guilds (guild_id) VALUES ($1) ON CONFLICT (guild_id) DO NOTHING",
                int(guild_id),
            )
        except Exception as e:
            # Check if this is a foreign key violation related to table name mismatch
            if "guilds_backup_phase3" in str(e) or "relation" in str(e).lower():
                log.error(f"[DB] CRITICAL: guilds table may be renamed or missing. Error: {e}")
                log.error("[DB] Check scheme.sql / auto_sync - guilds table may be renamed or missing")
            raise
        # get() may have cached {"_exists": False} for this guild; drop it so the new row is read.
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"guild:{guild_id}")
            except Exception:
                log.exception("create failed")
        return await self.get(guild_id)

    async def ensure(self, guild_id: str) -> dict:
        """Get guild, creating if doesn't exist."""
        guild = await self.get(guild_id)
        if not guild:
            guild = await self.create(guild_id)
        return guild

    # Valid columns for the guilds table (prevents SQL injection via kwargs keys)
    GUILD_COLUMNS = frozenset(
        {
            "prefix",
            "fakeowner",
            "logs",
            "nsfw_bypass",
            "boosterrole_baserole",
            "boosterrole_premium",
            "boosterrole_limit",
            "boosterrole_share_max",
            "boosterrole_share_limit",
            "boosterrole_filter",
            "lockdown_role",
            "lockdown_ignore",
            "antiraid_bot",
            "antiraid_bot_config",
            "antinuke_permissions",
            "antinuke_vanity",
            "boost_award",
            "username_config",
            "filter_exempt_users",
            "filter_exempt_role_id",
            "filter_config",
            "lastfm_hide",
            "lastfm_reactions",
            "lastfm_cc_blacklist",
            "vanity_code",
            "vanity_roles",
            "vanity_enabled",
            "vanity_strict",
            "vanity_channel",
            "vanity_message",
            "server_store_enabled",
        }
    )

    async def is_server_store_enabled(self, guild_id: str | int) -> bool:
        """Check if the server store is enabled for this guild."""
        if not self.pg:
            return False
        data = await self.get(str(guild_id))
        return bool(data.get("server_store_enabled", False))

    async def set_server_store_enabled(self, guild_id: str | int, enabled: bool) -> bool:
        """Enable or disable the server store for this guild."""
        return await self.update(str(guild_id), server_store_enabled=bool(enabled))

    async def update(self, guild_id: str, **kwargs) -> bool:
        """Update guild scalar fields only (prefix, fakeowner, modlog_channel, etc.)."""
        if not self.pg or not kwargs:
            return False
        # Filter out invalid column names to prevent SQL injection
        safe_kwargs = {k: v for k, v in kwargs.items() if k in self.GUILD_COLUMNS}
        if not safe_kwargs:
            return False
        await self.ensure(guild_id)
        set_parts = []
        values = []
        for i, (key, value) in enumerate(safe_kwargs.items(), 1):
            set_parts.append(f'"{key}" = ${i}')
            values.append(value)
        values.append(int(guild_id))
        result = await self.pg.execute(
            f"UPDATE guilds SET {', '.join(set_parts)}, updated_at = NOW() WHERE guild_id = ${len(values)}",
            *values,
        )
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"guild:{guild_id}")
            except Exception:
                log.exception("update failed")
        return result != "UPDATE 0"

    async def delete(self, guild_id: str) -> bool:
        """Delete guild and all related data (CASCADE)."""
        if not self.pg:
            return False
        result = await self.pg.execute("DELETE FROM guilds WHERE guild_id = $1", int(guild_id))
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"guild:{guild_id}")
            except Exception:
                log.exception("delete failed")
        return result != "DELETE 0"

    async def getprefix(self, guild_id: str) -> str:
        if not self.pg:
            return ","

        # Try Redis first
        if self.bot.redis and self.bot.redis.enabled:
            try:
                cached = await self.bot.redis.get(f"prefix:{guild_id}")
                if cached is not None:
                    return cached
            except Exception as e:
                print(f"Failed to get prefix from Redis: {e}")

        # Fetch from database
        prefix = await self.pg.fetchval("SELECT prefix FROM guilds WHERE guild_id = $1", int(guild_id))
        prefix = prefix or ","

        # Cache the result in Redis
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.set(f"prefix:{guild_id}", prefix, ttl=3600)
            except Exception as e:
                print(f"Failed to cache prefix in Redis: {e}")

        return prefix

    async def setprefix(self, guild_id: str, prefix: str) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute("UPDATE guilds SET prefix = $2 WHERE guild_id = $1", int(guild_id), prefix)

        # Invalidate Redis cache
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"prefix:{guild_id}")
            except Exception as e:
                print(f"Failed to invalidate prefix cache: {e}")

        return True

    async def getcolor(self, guild_id: str) -> int:
        if not self.pg:
            return color.default

        # Try Redis first
        if self.bot.redis and self.bot.redis.enabled:
            try:
                cached = await self.bot.redis.get(f"color:{guild_id}")
                if cached is not None:
                    return int(cached)
            except Exception as e:
                print(f"Failed to get color from Redis: {e}")

        # Fetch from database
        hex_color = await self.pg.fetchval(
            "SELECT customize_color FROM guild_config WHERE guild_id = $1",
            int(guild_id),
        )

        result = color.default
        if hex_color:
            try:
                result = int(hex_color.replace("#", ""), 16)
            except ValueError:
                pass

        # Cache the result in Redis (skip when there is no color set, so we
        # don't cache/parse a None value on later reads)
        if result is not None and self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.set(f"color:{guild_id}", result, ttl=3600)
            except Exception as e:
                print(f"Failed to cache color in Redis: {e}")

        return result

    # =========================================================================
    # Guild Config (customization)
    # =========================================================================

    async def setcustomize(self, guild_id: str, key: str, value: str) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        col = f"customize_{key}" if not key.startswith("customize_") else key
        (col,) = await checked_columns(self.pg, "guild_config", [col], protected=("guild_id",))
        await self.pg.execute(
            f"""INSERT INTO guild_config (guild_id, {col}) VALUES ($1, $2)
                ON CONFLICT (guild_id) DO UPDATE SET {col} = $2""",
            int(guild_id),
            value,
        )

        # Invalidate color cache if color was changed
        if self.bot.redis and self.bot.redis.enabled and key == "color":
            try:
                await self.bot.redis.delete(f"color:{guild_id}")
            except Exception as e:
                print(f"Failed to invalidate color cache: {e}")

        return True

    # =========================================================================
    # Autoroles
    # =========================================================================

    async def get_autoroles(self, guild_id: str) -> list[str]:
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT role_id FROM guild_autoroles WHERE guild_id = $1", int(guild_id))
        return [str(r["role_id"]) for r in rows]

    async def set_autoroles(self, guild_id: str, autoroles: list[str]) -> bool:
        """Replace all autoroles (backward compat)."""
        if not self.pg:
            return False
        await self.ensure(guild_id)
        async with self.pg.pool.acquire() as conn:
            await conn.execute("DELETE FROM guild_autoroles WHERE guild_id = $1", int(guild_id))
            for r in autoroles:
                await conn.execute(
                    """INSERT INTO guild_autoroles (guild_id, role_id) VALUES ($1, $2)
                       ON CONFLICT DO NOTHING""",
                    int(guild_id),
                    int(r),
                )
        return True

    # =========================================================================
    # Mutes (normalized table)
    # =========================================================================

    async def get_expired_mutes(self) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """SELECT id, guild_id, user_id, mute_type, moderator_id, reason
               FROM guild_mutes WHERE expires_at IS NOT NULL AND expires_at <= NOW()
               ORDER BY expires_at"""
        )
        return [dict(r) for r in rows]

    async def add_mute(
        self,
        guild_id: str,
        user_id: str,
        mute_type: str,
        expires_at: datetime = None,
        moderator_id: str = None,
        reason: str = None,
    ) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_mutes (guild_id, user_id, mute_type, expires_at, moderator_id, reason)
               VALUES ($1, $2, $3, $4, $5, $6)
               ON CONFLICT (guild_id, user_id, mute_type) DO UPDATE SET
                   expires_at = $4, moderator_id = $5, reason = $6""",
            int(guild_id),
            int(user_id),
            mute_type,
            expires_at,
            int(moderator_id) if moderator_id else None,
            reason,
        )
        return True

    async def remove_mute(self, guild_id: str, user_id: str, mute_type: str = None) -> bool:
        if not self.pg:
            return False
        if mute_type:
            result = await self.pg.execute(
                "DELETE FROM guild_mutes WHERE guild_id = $1 AND user_id = $2 AND mute_type = $3",
                int(guild_id),
                int(user_id),
                mute_type,
            )
        else:
            result = await self.pg.execute(
                "DELETE FROM guild_mutes WHERE guild_id = $1 AND user_id = $2",
                int(guild_id),
                int(user_id),
            )
        return result != "DELETE 0"

    async def get_mutes(self, guild_id: str, mute_type: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            "SELECT user_id, expires_at FROM guild_mutes WHERE guild_id = $1 AND mute_type = $2",
            int(guild_id),
            mute_type,
        )
        return [dict(r) for r in rows]

    # =========================================================================
    # Jails (normalized table)
    # =========================================================================

    async def get_jails(self, guild_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """SELECT id, guild_id, user_id, expires_at, saved_roles FROM guild_jails
               WHERE guild_id = $1 AND (expires_at IS NULL OR expires_at > NOW())
               ORDER BY id DESC""",
            int(guild_id),
        )
        return [dict(r) for r in rows]

    async def get_jail(self, guild_id: str, user_id: str) -> dict | None:
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            """SELECT id, guild_id, user_id, expires_at, saved_roles FROM guild_jails
               WHERE guild_id = $1 AND user_id = $2 AND (expires_at IS NULL OR expires_at > NOW())""",
            int(guild_id),
            int(user_id),
        )
        return dict(row) if row else None

    async def get_expired_jails(self) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """SELECT id, guild_id, user_id, saved_roles FROM guild_jails
               WHERE expires_at IS NOT NULL AND expires_at <= NOW()
               ORDER BY expires_at"""
        )
        return [dict(r) for r in rows]

    async def add_jail(
        self, guild_id: str, user_id: str, expires_at: datetime = None, saved_roles: list[int] = None
    ) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_jails (guild_id, user_id, expires_at, saved_roles)
               VALUES ($1, $2, $3, $4)
               ON CONFLICT (guild_id, user_id) DO UPDATE SET expires_at = $3, saved_roles = $4""",
            int(guild_id),
            int(user_id),
            expires_at,
            saved_roles or [],
        )
        return True

    async def remove_jail(self, guild_id: str, user_id: str) -> list[int] | None:
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "DELETE FROM guild_jails WHERE guild_id = $1 AND user_id = $2 RETURNING saved_roles",
            int(guild_id),
            int(user_id),
        )
        return row["saved_roles"] if row else None

    # =========================================================================
    # Warnings
    # =========================================================================

    async def clear_warn_cases(self, guild_id: str, user_id: str) -> int:
        """Remove warn entries from the mod-case audit trail."""
        if not self.pg:
            return 0
        result = await self.pg.execute(
            "DELETE FROM guild_cases WHERE guild_id = $1 AND target_id = $2 AND action = 'warn'",
            int(guild_id),
            int(user_id),
        )
        return int(result.split()[-1])

    # =========================================================================
    # Mod Cases (normalized table - replaces JSONB)
    # =========================================================================

    async def add_case(self, guild_id: str, action: str, target_id: str, moderator_id: str, reason: str = None) -> int:
        if not self.pg:
            return -1
        await self.ensure(guild_id)

        # Get the next case_id for this specific guild
        max_case = await self.pg.fetchval(
            "SELECT COALESCE(MAX(case_id), 0) FROM guild_cases WHERE guild_id = $1", int(guild_id)
        )
        next_case_id = (max_case or 0) + 1

        # Insert with the per-guild case_id
        await self.pg.execute(
            """INSERT INTO guild_cases (guild_id, case_id, action, target_id, moderator_id, reason)
               VALUES ($1, $2, $3, $4, $5, $6)""",
            int(guild_id),
            next_case_id,
            action,
            int(target_id),
            int(moderator_id),
            reason,
        )

        return next_case_id

    async def get_cases(self, guild_id: str, target_id: str = None) -> list[dict]:
        if not self.pg:
            return []
        if target_id:
            rows = await self.pg.fetch(
                """SELECT * FROM guild_cases WHERE guild_id = $1 AND target_id = $2
                   ORDER BY created_at DESC""",
                int(guild_id),
                int(target_id),
            )
        else:
            rows = await self.pg.fetch(
                "SELECT * FROM guild_cases WHERE guild_id = $1 ORDER BY created_at DESC",
                int(guild_id),
            )
        return [dict(r) for r in rows]

    async def get_case(self, guild_id: str, case_id: int) -> dict | None:
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "SELECT * FROM guild_cases WHERE guild_id = $1 AND case_id = $2", int(guild_id), int(case_id)
        )
        return dict(row) if row else None

    async def set_case_reason(self, guild_id: str, case_id: int, reason: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "UPDATE guild_cases SET reason = $1 WHERE guild_id = $2 AND case_id = $3",
            reason,
            int(guild_id),
            int(case_id),
        )
        return result != "UPDATE 0"

    async def set_case_entries(self, guild_id: str, case_id: int, entries: list) -> None:
        if self.pg:
            await self.pg.execute(
                "UPDATE guild_cases SET entries = $1 WHERE guild_id = $2 AND case_id = $3",
                entries,
                int(guild_id),
                int(case_id),
            )

    async def get_latest_case_id(self, guild_id: str) -> int | None:
        if not self.pg:
            return None
        return await self.pg.fetchval("SELECT MAX(case_id) FROM guild_cases WHERE guild_id = $1", int(guild_id))

    async def get_notes(self, guild_id: str, user_id: int | None = None) -> list[dict]:
        if not self.pg:
            return []
        if user_id:
            rows = await self.pg.fetch(
                "SELECT * FROM guild_member_notes WHERE guild_id = $1 AND user_id = $2 ORDER BY id DESC",
                int(guild_id),
                int(user_id),
            )
        else:
            rows = await self.pg.fetch(
                "SELECT * FROM guild_member_notes WHERE guild_id = $1 ORDER BY id DESC", int(guild_id)
            )
        return [dict(r) for r in rows]

    async def add_note(self, guild_id: str, user_id: int, author_id: int, note: str) -> int | None:
        if not self.pg:
            return None
        await self.ensure(guild_id)
        return await self.pg.fetchval(
            "INSERT INTO guild_member_notes (guild_id, user_id, author_id, note) VALUES ($1, $2, $3, $4) RETURNING id",
            int(guild_id),
            int(user_id),
            int(author_id),
            note,
        )

    async def remove_note(self, guild_id: str, user_id: int, note_id: int) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_member_notes WHERE guild_id = $1 AND user_id = $2 AND id = $3",
            int(guild_id),
            int(user_id),
            int(note_id),
        )
        return result != "DELETE 0"

    async def remove_case(self, guild_id: str, case_id: int) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_cases WHERE guild_id = $1 AND case_id = $2", int(guild_id), case_id
        )
        return result != "DELETE 0"

    async def clear_cases(self, guild_id: str, target_id: str = None) -> int:
        if not self.pg:
            return 0
        if target_id:
            result = await self.pg.execute(
                "DELETE FROM guild_cases WHERE guild_id = $1 AND target_id = $2",
                int(guild_id),
                int(target_id),
            )
        else:
            result = await self.pg.execute("DELETE FROM guild_cases WHERE guild_id = $1", int(guild_id))
        return int(result.split()[-1])

    async def reconcile_hardban_cases(self, guild_id: str) -> int:
        """Fix legacy ban cases that should be recorded as hardban."""
        if not self.pg:
            return 0
        result = await self.pg.execute(
            """UPDATE guild_cases SET action = 'hardban'
               WHERE guild_id = $1 AND action = 'ban'
                 AND target_id IN (
                     SELECT user_id FROM guild_hardbans WHERE guild_id = $1
                 )""",
            int(guild_id),
        )
        try:
            return int(result.split()[-1])
        except (ValueError, IndexError):
            return 0

    # =========================================================================
    # Hardbans (normalized table - replaces JSONB)
    # =========================================================================

    async def add_hardban(self, guild_id: str, user_id: str, reason: str = None) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_hardbans (guild_id, user_id, reason) VALUES ($1, $2, $3)
               ON CONFLICT (guild_id, user_id) DO UPDATE SET reason = $3""",
            int(guild_id),
            int(user_id),
            reason,
        )
        return True

    async def remove_hardban(self, guild_id: str, user_id: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_hardbans WHERE guild_id = $1 AND user_id = $2",
            int(guild_id),
            int(user_id),
        )
        return result != "DELETE 0"

    async def is_hardbanned(self, guild_id: str, user_id: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.fetchval(
            "SELECT 1 FROM guild_hardbans WHERE guild_id = $1 AND user_id = $2",
            int(guild_id),
            int(user_id),
        )
        return result is not None

    async def get_hardbans(self, guild_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT * FROM guild_hardbans WHERE guild_id = $1", int(guild_id))
        return [dict(r) for r in rows]

    # =========================================================================
    # Forcenicks (normalized table - replaces JSONB)
    # =========================================================================

    async def add_forcenick(
        self,
        guild_id: str,
        user_id: str,
        nickname: str,
        expires_at: datetime | None = None,
    ) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_forcenicks (guild_id, user_id, nickname, expires_at)
               VALUES ($1, $2, $3, $4)
               ON CONFLICT (guild_id, user_id) DO UPDATE
               SET nickname = EXCLUDED.nickname, expires_at = EXCLUDED.expires_at""",
            int(guild_id),
            int(user_id),
            nickname,
            expires_at,
        )
        return True

    async def remove_forcenick(self, guild_id: str, user_id: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_forcenicks WHERE guild_id = $1 AND user_id = $2",
            int(guild_id),
            int(user_id),
        )
        return result != "DELETE 0"

    async def remove_forcenick_if_match(
        self,
        guild_id: str,
        user_id: str,
        nickname: str,
        expires_at: datetime | None = None,
    ) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            """DELETE FROM guild_forcenicks
               WHERE guild_id = $1 AND user_id = $2 AND nickname = $3
                 AND expires_at IS NOT DISTINCT FROM $4""",
            int(guild_id),
            int(user_id),
            nickname,
            expires_at,
        )
        return result != "DELETE 0"

    async def get_forcenick(self, guild_id: str, user_id: str) -> str | None:
        if not self.pg:
            return None
        return await self.pg.fetchval(
            """SELECT nickname FROM guild_forcenicks
               WHERE guild_id = $1 AND user_id = $2
                 AND (expires_at IS NULL OR expires_at > NOW())""",
            int(guild_id),
            int(user_id),
        )

    async def get_forcenicks(self, guild_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """SELECT * FROM guild_forcenicks
               WHERE guild_id = $1 AND (expires_at IS NULL OR expires_at > NOW())""",
            int(guild_id),
        )
        return [dict(r) for r in rows]

    async def get_expired_forcenicks(self) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """SELECT guild_id, user_id, nickname, expires_at
               FROM guild_forcenicks
               WHERE expires_at IS NOT NULL AND expires_at <= NOW()"""
        )
        return [dict(r) for r in rows]

    # =========================================================================
    # Leveling
    # =========================================================================

    async def get_leveling(self, guild_id: str) -> dict | None:
        """Get guild leveling config from Redis (fast) or PostgreSQL (fallback)."""
        # Try Redis first
        if self.bot.redis and self.bot.redis.enabled:
            config = await self.bot.redis.get(f"guild:leveling:{guild_id}")
            if config is not None:
                return config

        # Fallback to PostgreSQL
        if not self.pg:
            return None
        row = await self.pg.fetchrow("SELECT * FROM guild_leveling WHERE guild_id = $1", int(guild_id))
        config = dict(row) if row else None

        # Cache in Redis for 1 hour (guild configs change rarely)
        if self.bot.redis and self.bot.redis.enabled:
            await self.bot.redis.set(f"guild:leveling:{guild_id}", config, ttl=3600)

        return config

    async def set_leveling(self, guild_id: str, **kwargs) -> bool:
        """
        Update guild leveling configuration.

        Flow:
        1. Merge kwargs with existing config (partial updates preserve other fields)
        2. Update PostgreSQL with new configuration
        3. Invalidate Redis cache for guild leveling config
        4. Return success status
        """
        if not self.pg:
            return False
        await self.ensure(guild_id)

        defaults = {
            "enabled": False,
            "multiplier": 1,
            "message_mode": "context",
            "level_up_message": "{user.mention} has reached level **{level}**!",
            "channel_id": None,
            "stack_roles": True,
            "leaderboard_title": None,
        }

        current = await self.get_leveling(guild_id) or {}
        data = {key: current.get(key, default) for key, default in defaults.items()}
        for key, value in kwargs.items():
            if key in data:
                data[key] = value

        # Update PostgreSQL
        await self.pg.execute(
            """INSERT INTO guild_leveling (guild_id, enabled, multiplier, message_mode, level_up_message, channel_id, stack_roles, leaderboard_title)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
               ON CONFLICT (guild_id) DO UPDATE SET
                   enabled=$2, multiplier=$3, message_mode=$4, level_up_message=$5, channel_id=$6, stack_roles=$7, leaderboard_title=$8""",
            int(guild_id),
            data["enabled"],
            data["multiplier"],
            data["message_mode"],
            data["level_up_message"],
            int(data["channel_id"]) if data["channel_id"] else None,
            data["stack_roles"],
            data["leaderboard_title"],
        )

        # Invalidate Redis cache
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"guild:leveling:{guild_id}")
            except Exception:
                log.exception("set_leveling failed")

        _invalidate_event_cache(self.bot, guild_id)
        return True

    async def get_level_rewards(self, guild_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            "SELECT role_id, level_required FROM guild_level_rewards WHERE guild_id = $1 ORDER BY level_required",
            int(guild_id),
        )
        return [{"role_id": str(r["role_id"]), "level": r["level_required"]} for r in rows]

    async def add_level_reward(self, guild_id: str, role_id: str, level: int) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_level_rewards (guild_id, role_id, level_required) VALUES ($1, $2, $3)
               ON CONFLICT (guild_id, level_required) DO UPDATE SET role_id = $2""",
            int(guild_id),
            int(role_id),
            level,
        )
        return True

    async def remove_level_reward(self, guild_id: str, level: int) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_level_rewards WHERE guild_id = $1 AND level_required = $2",
            int(guild_id),
            level,
        )
        return result != "DELETE 0"

    # =========================================================================
    # Server Tag (Badge)
    # =========================================================================

    async def get_badge(self, guild_id: str) -> dict | None:
        """Get guild server-tag (badge) config from Redis (fast) or PostgreSQL (fallback)."""
        if self.bot.redis and self.bot.redis.enabled:
            config = await self.bot.redis.get(f"guild:badge:{guild_id}")
            if config is not None:
                return config

        if not self.pg:
            return None
        row = await self.pg.fetchrow("SELECT * FROM guild_badge WHERE guild_id = $1", int(guild_id))
        config = dict(row) if row else None

        if self.bot.redis and self.bot.redis.enabled:
            await self.bot.redis.set(f"guild:badge:{guild_id}", config, ttl=3600)

        return config

    async def set_badge(self, guild_id: str, **kwargs) -> bool:
        """Update guild server-tag (badge) configuration (partial updates supported)."""
        if not self.pg:
            return False
        await self.ensure(guild_id)

        defaults = {
            "enabled": False,
            "channel_id": None,
            "message": None,
        }

        current = await self.get_badge(guild_id) or {}
        data = {key: current.get(key, default) for key, default in defaults.items()}
        for key, value in kwargs.items():
            if key in data:
                data[key] = value

        await self.pg.execute(
            """INSERT INTO guild_badge (guild_id, enabled, channel_id, message)
               VALUES ($1, $2, $3, $4)
               ON CONFLICT (guild_id) DO UPDATE SET
                   enabled=$2, channel_id=$3, message=$4""",
            int(guild_id),
            data["enabled"],
            int(data["channel_id"]) if data["channel_id"] else None,
            data["message"],
        )

        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"guild:badge:{guild_id}")
            except Exception:
                log.exception("set_badge failed")

        return True

    async def get_badge_roles(self, guild_id: str) -> list[str]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            "SELECT role_id FROM guild_badge_roles WHERE guild_id = $1 ORDER BY id",
            int(guild_id),
        )
        return [str(r["role_id"]) for r in rows]

    async def add_badge_role(self, guild_id: str, role_id: str) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_badge_roles (guild_id, role_id) VALUES ($1, $2)
               ON CONFLICT (guild_id, role_id) DO NOTHING""",
            int(guild_id),
            int(role_id),
        )
        return True

    async def remove_badge_role(self, guild_id: str, role_id: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_badge_roles WHERE guild_id = $1 AND role_id = $2",
            int(guild_id),
            int(role_id),
        )
        return result != "DELETE 0"

    # =========================================================================
    # Text Transform (normalized table)
    # =========================================================================

    async def has_text_transform(self, guild_id: str, user_id: str, transform_type: str) -> bool:
        if not self.pg:
            return False
        users = await self.get_text_transform_users(str(guild_id), transform_type)
        return str(user_id) in users

    async def add_text_transform(
        self, guild_id: str, user_id: str, transform_type: str, expires_at: datetime | None = None
    ) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_text_transform (guild_id, user_id, transform_type, expires_at) VALUES ($1, $2, $3, $4)
               ON CONFLICT (guild_id, user_id, transform_type) DO UPDATE SET expires_at = EXCLUDED.expires_at""",
            int(guild_id),
            int(user_id),
            transform_type,
            expires_at,
        )
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"tt:{guild_id}:{transform_type}")
            except Exception:
                log.exception("add_text_transform failed")
        return True

    async def remove_text_transform(self, guild_id: str, user_id: str, transform_type: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_text_transform WHERE guild_id = $1 AND user_id = $2 AND transform_type = $3",
            int(guild_id),
            int(user_id),
            transform_type,
        )
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"tt:{guild_id}:{transform_type}")
            except Exception:
                log.exception("remove_text_transform failed")
        return result != "DELETE 0"

    async def get_text_transform_users(self, guild_id: str, transform_type: str) -> list[str]:
        if not self.pg:
            return []
        gid = str(guild_id)
        if self.bot.redis and self.bot.redis.enabled:
            try:
                cached = await self.bot.redis.get(f"tt:{gid}:{transform_type}")
                if isinstance(cached, list):
                    return cached
            except Exception:
                log.exception("get_text_transform_users failed")

        rows = await self.pg.fetch(
            "SELECT user_id FROM guild_text_transform WHERE guild_id = $1 AND transform_type = $2 AND (expires_at IS NULL OR expires_at > NOW())",
            int(gid),
            transform_type,
        )
        users = [str(r["user_id"]) for r in rows]
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.set(f"tt:{gid}:{transform_type}", users, ttl=300)
            except Exception:
                log.exception("get_text_transform_users failed")
        return users

    async def get_expired_text_transforms(self) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            "SELECT guild_id, user_id, transform_type FROM guild_text_transform WHERE expires_at IS NOT NULL AND expires_at <= NOW()"
        )
        return [dict(r) for r in rows]

    # =========================================================================
    # Autoresponders (normalized table)
    # =========================================================================

    async def get_autoresponders(self, guild_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT * FROM guild_autoresponders WHERE guild_id = $1", int(guild_id))
        return [dict(r) for r in rows]

    async def add_autoresponder(self, guild_id: str, trigger: str, response: str, **kwargs) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_autoresponders
               (guild_id, trigger_text, response, not_strict, allowed_channel_ids, allowed_role_ids,
                ignore_role_id, cooldown_seconds, allow_mentions, reply_to_trigger, delete_trigger,
                self_destruct_seconds)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)
               ON CONFLICT (guild_id, trigger_text) DO UPDATE SET
                 response=$3, not_strict=$4, allowed_channel_ids=$5, allowed_role_ids=$6,
                 ignore_role_id=$7, cooldown_seconds=$8, allow_mentions=$9, reply_to_trigger=$10,
                 delete_trigger=$11, self_destruct_seconds=$12""",
            int(guild_id),
            trigger,
            response,
            kwargs.get("not_strict", False),
            [int(c) for c in kwargs.get("allowed_channel_ids") or []],
            [int(r) for r in kwargs.get("allowed_role_ids") or []],
            int(kwargs["ignore_role_id"]) if kwargs.get("ignore_role_id") else None,
            kwargs.get("cooldown_seconds"),
            kwargs.get("allow_mentions", False),
            kwargs.get("reply_to_trigger", False),
            kwargs.get("delete_trigger", False),
            kwargs.get("self_destruct_seconds"),
        )
        _invalidate_event_cache(self.bot, guild_id)
        return True

    async def remove_autoresponder(self, guild_id: str, trigger: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_autoresponders WHERE guild_id = $1 AND trigger_text = $2",
            int(guild_id),
            trigger,
        )
        if result != "DELETE 0":
            _invalidate_event_cache(self.bot, guild_id)
        return result != "DELETE 0"

    # =========================================================================
    # Snipes (In-Memory Cache)
    # =========================================================================

    async def add_deleted_snipe(self, guild_id: str, channel_id: str, data: dict):
        """Add a deleted message snipe to Redis cache."""
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.add_snipe(guild_id, channel_id, "deleted", data)
            except Exception as e:
                print(f"Failed to add deleted snipe: {e}")

    async def get_deleted_snipe(self, guild_id: str, channel_id: str, index: int = 0) -> dict:
        """Get a deleted message snipe from Redis cache."""
        if self.bot.redis and self.bot.redis.enabled:
            try:
                return await self.bot.redis.get_snipe(guild_id, channel_id, "deleted", index)
            except Exception as e:
                print(f"Failed to get deleted snipe: {e}")
        return None

    async def get_deleted_snipe_count(self, guild_id: str, channel_id: str) -> int:
        """Get count of deleted message snipes from Redis cache."""
        if self.bot.redis and self.bot.redis.enabled:
            try:
                return await self.bot.redis.get_snipe_count(guild_id, channel_id, "deleted")
            except Exception as e:
                print(f"Failed to get deleted snipe count: {e}")
        return 0

    async def add_edited_snipe(self, guild_id: str, channel_id: str, data: dict):
        """Add an edited message snipe to Redis cache."""
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.add_snipe(guild_id, channel_id, "edited", data)
            except Exception as e:
                print(f"Failed to add edited snipe: {e}")

    async def get_edited_snipe(self, guild_id: str, channel_id: str, index: int = 0) -> dict:
        """Get an edited message snipe from Redis cache."""
        if self.bot.redis and self.bot.redis.enabled:
            try:
                return await self.bot.redis.get_snipe(guild_id, channel_id, "edited", index)
            except Exception as e:
                print(f"Failed to get edited snipe: {e}")
        return None

    async def get_edited_snipe_count(self, guild_id: str, channel_id: str) -> int:
        """Get count of edited message snipes from Redis cache."""
        if self.bot.redis and self.bot.redis.enabled:
            try:
                return await self.bot.redis.get_snipe_count(guild_id, channel_id, "edited")
            except Exception as e:
                print(f"Failed to get edited snipe count: {e}")
        return 0

    async def get_reaction_snipe_count(self, guild_id: str, channel_id: str) -> int:
        """Get count of reaction snipes from Redis cache."""
        if self.bot.redis and self.bot.redis.enabled:
            try:
                return await self.bot.redis.get_snipe_count(guild_id, channel_id, "reaction")
            except Exception as e:
                print(f"Failed to get reaction snipe count: {e}")
        return 0

    async def add_reaction_snipe(self, guild_id: str, channel_id: str, data: dict):
        """Add a reaction snipe to Redis cache."""
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.add_snipe(guild_id, channel_id, "reaction", data)
            except Exception as e:
                print(f"Failed to add reaction snipe: {e}")

    async def get_reaction_snipe(self, guild_id: str, channel_id: str, index: int = 0) -> dict:
        """Get a reaction snipe from Redis cache."""
        if self.bot.redis and self.bot.redis.enabled:
            try:
                return await self.bot.redis.get_snipe(guild_id, channel_id, "reaction", index)
            except Exception as e:
                print(f"Failed to get reaction snipe: {e}")
        return None

    async def clear_snipes(self, guild_id: str, channel_id: str):
        """Clear all snipes for a channel from Redis cache."""
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.clear_snipes(guild_id, channel_id)
            except Exception as e:
                print(f"Failed to clear snipes: {e}")

    # =========================================================================
    # Disabled Commands (normalized table)
    # =========================================================================

    async def get_disabled_commands(self, guild_id: str) -> dict:
        """Get all disabled commands grouped by scope."""
        gid = str(guild_id)
        if self.redis and self.redis.enabled:
            try:
                cached = await self.redis.get(f"disabled_cmds:{gid}")
                if cached is not None:
                    return cached
            except Exception:
                log.exception("get_disabled_commands failed")

        if not self.pg:
            return {"global": [], "channels": {}, "roles": {}}

        rows = await self.pg.fetch(
            "SELECT scope, scope_id, command_name FROM guild_disabled_commands WHERE guild_id = $1",
            int(gid),
        )

        result = {"global": [], "channels": {}, "roles": {}}

        for row in rows:
            scope = row["scope"]
            command_name = row["command_name"]
            scope_id = str(row["scope_id"]) if row["scope_id"] else None

            if scope == "global":
                result["global"].append(command_name)
            elif scope == "channel" and scope_id:
                if scope_id not in result["channels"]:
                    result["channels"][scope_id] = []
                result["channels"][scope_id].append(command_name)
            elif scope == "role" and scope_id:
                if scope_id not in result["roles"]:
                    result["roles"][scope_id] = []
                result["roles"][scope_id].append(command_name)

        if self.redis and self.redis.enabled:
            try:
                await self.redis.set(f"disabled_cmds:{gid}", result, ttl=120)
            except Exception:
                log.exception("get_disabled_commands failed")

        return result

    async def is_command_disabled(
        self, guild_id: str, command_name: str, channel_id: str = None, role_ids: list[str] = None
    ) -> bool:
        disabled_data = await self.get_disabled_commands(guild_id)
        if not disabled_data.get("global") and not disabled_data.get("channels") and not disabled_data.get("roles"):
            return False

        if command_name in disabled_data.get("global", []):
            return True

        if channel_id:
            channel_cmds = disabled_data.get("channels", {}).get(str(channel_id), [])
            if command_name in channel_cmds:
                return True

        if role_ids:
            roles_dict = disabled_data.get("roles", {})
            for role_id in role_ids:
                if command_name in roles_dict.get(str(role_id), []):
                    return True

        return False

    async def disable_command(
        self, guild_id: str, command_name: str, scope: str = "global", scope_id: str = None
    ) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_disabled_commands (guild_id, scope, scope_id, command_name)
               VALUES ($1, $2, $3, $4) ON CONFLICT DO NOTHING""",
            int(guild_id),
            scope,
            int(scope_id) if scope_id else None,
            command_name,
        )
        if self.redis and self.redis.enabled:
            try:
                await self.redis.delete(f"disabled_cmds:{guild_id}")
            except Exception:
                log.exception("disable_command failed")
        return True

    async def disable_command_global(self, guild_id: str, command_name: str) -> bool:
        """Disable a command globally in the server."""
        if not self.pg:
            return False

        # Check if already disabled
        exists = await self.pg.fetchval(
            "SELECT 1 FROM guild_disabled_commands WHERE guild_id = $1 AND scope = 'global' AND command_name = $2",
            int(guild_id),
            command_name,
        )
        if exists:
            return False

        return await self.disable_command(guild_id, command_name, scope="global")

    async def disable_command_channel(self, guild_id: str, channel_id: str, command_name: str) -> bool:
        """Disable a command in a specific channel."""
        if not self.pg:
            return False

        # Check if already disabled
        exists = await self.pg.fetchval(
            "SELECT 1 FROM guild_disabled_commands WHERE guild_id = $1 AND scope = 'channel' AND scope_id = $2 AND command_name = $3",
            int(guild_id),
            int(channel_id),
            command_name,
        )
        if exists:
            return False

        return await self.disable_command(guild_id, command_name, scope="channel", scope_id=channel_id)

    async def enable_command(
        self, guild_id: str, command_name: str, scope: str = "global", scope_id: str = None
    ) -> bool:
        if not self.pg:
            return False
        if scope_id:
            result = await self.pg.execute(
                "DELETE FROM guild_disabled_commands WHERE guild_id = $1 AND scope = $2 AND scope_id = $3 AND command_name = $4",
                int(guild_id),
                scope,
                int(scope_id),
                command_name,
            )
        else:
            result = await self.pg.execute(
                "DELETE FROM guild_disabled_commands WHERE guild_id = $1 AND scope = $2 AND scope_id IS NULL AND command_name = $3",
                int(guild_id),
                scope,
                command_name,
            )
        if self.redis and self.redis.enabled:
            try:
                await self.redis.delete(f"disabled_cmds:{guild_id}")
            except Exception:
                log.exception("enable_command failed")
        return result != "DELETE 0"

    async def enable_command_global(self, guild_id: str, command_name: str) -> bool:
        """Enable a globally disabled command."""
        return await self.enable_command(guild_id, command_name, scope="global")

    async def enable_command_channel(self, guild_id: str, channel_id: str, command_name: str) -> bool:
        """Enable a command in a specific channel."""
        return await self.enable_command(guild_id, command_name, scope="channel", scope_id=channel_id)

    # =========================================================================
    # Disabled Modules (normalized table)
    # =========================================================================

    async def get_disabled_modules(self, guild_id: str) -> dict:
        """Get all disabled modules grouped by scope."""
        gid = str(guild_id)
        if self.redis and self.redis.enabled:
            try:
                cached = await self.redis.get(f"disabled_mods:{gid}")
                if cached is not None:
                    return cached
            except Exception:
                log.exception("get_disabled_modules failed")

        if not self.pg:
            return {"global": [], "channels": {}, "roles": {}}

        rows = await self.pg.fetch(
            "SELECT scope, scope_id, module_name FROM guild_disabled_modules WHERE guild_id = $1",
            int(gid),
        )

        result = {"global": [], "channels": {}, "roles": {}}

        for row in rows:
            scope = row["scope"]
            module_name = row["module_name"]
            scope_id = str(row["scope_id"]) if row["scope_id"] else None

            if scope == "global":
                result["global"].append(module_name)
            elif scope == "channel" and scope_id:
                if scope_id not in result["channels"]:
                    result["channels"][scope_id] = []
                result["channels"][scope_id].append(module_name)
            elif scope == "role" and scope_id:
                if scope_id not in result["roles"]:
                    result["roles"][scope_id] = []
                result["roles"][scope_id].append(module_name)

        if self.redis and self.redis.enabled:
            try:
                await self.redis.set(f"disabled_mods:{gid}", result, ttl=120)
            except Exception:
                log.exception("get_disabled_modules failed")

        return result

    async def is_module_disabled(
        self, guild_id: str, module_names: list[str], channel_id: str = None, role_ids: list[str] = None
    ) -> bool:
        """Check whether any of a command's module names is disabled for this context."""
        if not module_names:
            return False

        disabled_data = await self.get_disabled_modules(guild_id)
        if not disabled_data.get("global") and not disabled_data.get("channels") and not disabled_data.get("roles"):
            return False

        module_set = set(module_names)
        if any(m in module_set for m in disabled_data.get("global", [])):
            return True

        if channel_id:
            channel_mods = disabled_data.get("channels", {}).get(str(channel_id), [])
            if any(m in module_set for m in channel_mods):
                return True

        if role_ids:
            roles_dict = disabled_data.get("roles", {})
            for role_id in role_ids:
                if any(m in module_set for m in roles_dict.get(str(role_id), [])):
                    return True

        return False

    async def disable_module(
        self, guild_id: str, module_name: str, scope: str = "global", scope_id: str = None
    ) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_disabled_modules (guild_id, scope, scope_id, module_name)
               VALUES ($1, $2, $3, $4) ON CONFLICT DO NOTHING""",
            int(guild_id),
            scope,
            int(scope_id) if scope_id else None,
            module_name,
        )
        if self.redis and self.redis.enabled:
            try:
                await self.redis.delete(f"disabled_mods:{guild_id}")
            except Exception:
                log.exception("disable_module failed")
        return True

    async def disable_module_global(self, guild_id: str, module_name: str) -> bool:
        """Disable a module globally in the server."""
        if not self.pg:
            return False

        # Check if already disabled
        exists = await self.pg.fetchval(
            "SELECT 1 FROM guild_disabled_modules WHERE guild_id = $1 AND scope = 'global' AND module_name = $2",
            int(guild_id),
            module_name,
        )
        if exists:
            return False

        return await self.disable_module(guild_id, module_name, scope="global")

    async def disable_module_channel(self, guild_id: str, channel_id: str, module_name: str) -> bool:
        """Disable a module in a specific channel."""
        if not self.pg:
            return False

        # Check if already disabled
        exists = await self.pg.fetchval(
            "SELECT 1 FROM guild_disabled_modules WHERE guild_id = $1 AND scope = 'channel' AND scope_id = $2 AND module_name = $3",
            int(guild_id),
            int(channel_id),
            module_name,
        )
        if exists:
            return False

        return await self.disable_module(guild_id, module_name, scope="channel", scope_id=channel_id)

    async def disable_module_role(self, guild_id: str, role_id: str, module_name: str) -> bool:
        """Disable a module for a specific role."""
        if not self.pg:
            return False

        # Check if already disabled
        exists = await self.pg.fetchval(
            "SELECT 1 FROM guild_disabled_modules WHERE guild_id = $1 AND scope = 'role' AND scope_id = $2 AND module_name = $3",
            int(guild_id),
            int(role_id),
            module_name,
        )
        if exists:
            return False

        return await self.disable_module(guild_id, module_name, scope="role", scope_id=role_id)

    async def enable_module(self, guild_id: str, module_name: str, scope: str = "global", scope_id: str = None) -> bool:
        if not self.pg:
            return False
        if scope_id:
            result = await self.pg.execute(
                "DELETE FROM guild_disabled_modules WHERE guild_id = $1 AND scope = $2 AND scope_id = $3 AND module_name = $4",
                int(guild_id),
                scope,
                int(scope_id),
                module_name,
            )
        else:
            result = await self.pg.execute(
                "DELETE FROM guild_disabled_modules WHERE guild_id = $1 AND scope = $2 AND scope_id IS NULL AND module_name = $3",
                int(guild_id),
                scope,
                module_name,
            )
        if self.redis and self.redis.enabled:
            try:
                await self.redis.delete(f"disabled_mods:{guild_id}")
            except Exception:
                log.exception("enable_module failed")
        return result != "DELETE 0"

    async def enable_module_global(self, guild_id: str, module_name: str) -> bool:
        """Enable a globally disabled module."""
        return await self.enable_module(guild_id, module_name, scope="global")

    async def enable_module_channel(self, guild_id: str, channel_id: str, module_name: str) -> bool:
        """Enable a module in a specific channel."""
        return await self.enable_module(guild_id, module_name, scope="channel", scope_id=channel_id)

    async def enable_module_role(self, guild_id: str, role_id: str, module_name: str) -> bool:
        """Enable a module for a specific role."""
        return await self.enable_module(guild_id, module_name, scope="role", scope_id=role_id)

    # =========================================================================
    # Restricted Commands (normalized table)
    # =========================================================================

    async def add_restricted_command(self, guild_id: str, command_name: str, role_id: str) -> bool:
        """Restrict a command to a specific role."""
        if not self.pg:
            return False

        # Check if already restricted to this role
        exists = await self.pg.fetchval(
            "SELECT 1 FROM guild_restricted_commands WHERE guild_id = $1 AND command_name = $2 AND role_id = $3",
            int(guild_id),
            command_name,
            int(role_id),
        )
        if exists:
            return False

        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_restricted_commands (guild_id, command_name, role_id)
               VALUES ($1, $2, $3) ON CONFLICT DO NOTHING""",
            int(guild_id),
            command_name,
            int(role_id),
        )
        if self.redis and self.redis.enabled:
            try:
                await self.redis.delete(f"cmd_restrictions:{guild_id}")
            except Exception:
                log.exception("add_restricted_command failed")
        return True

    async def remove_restricted_command(self, guild_id: str, command_name: str, role_id: str) -> bool:
        """Remove a command restriction for a specific role."""
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_restricted_commands WHERE guild_id = $1 AND command_name = $2 AND role_id = $3",
            int(guild_id),
            command_name,
            int(role_id),
        )
        if self.redis and self.redis.enabled:
            try:
                await self.redis.delete(f"cmd_restrictions:{guild_id}")
            except Exception:
                log.exception("remove_restricted_command failed")
        return result != "DELETE 0"

    async def get_restricted_commands(self, guild_id: str) -> dict[str, list[str]]:
        """Get all restricted commands grouped by command name."""
        gid = str(guild_id)
        if self.redis and self.redis.enabled:
            try:
                cached = await self.redis.get(f"cmd_restrictions:{gid}")
                if cached is not None:
                    return cached
            except Exception:
                log.exception("get_restricted_commands failed")

        if not self.pg:
            return {}

        rows = await self.pg.fetch(
            "SELECT command_name, role_id FROM guild_restricted_commands WHERE guild_id = $1",
            int(gid),
        )

        result = {}
        for row in rows:
            command_name = row["command_name"]
            role_id = str(row["role_id"])

            if command_name not in result:
                result[command_name] = []
            result[command_name].append(role_id)

        if self.redis and self.redis.enabled:
            try:
                await self.redis.set(f"cmd_restrictions:{gid}", result, ttl=300)
            except Exception:
                log.exception("get_restricted_commands failed")

        return result

    async def get_command_restrictions(self, guild_id: str, command_name: str) -> list[str]:
        """Get all role IDs that can use a specific command."""
        all_restrictions = await self.get_restricted_commands(guild_id)
        return all_restrictions.get(command_name, [])

    async def reset_restricted_commands(self, guild_id: str) -> int:
        """Remove all command restrictions for a guild."""
        if not self.pg:
            return 0
        result = await self.pg.execute(
            "DELETE FROM guild_restricted_commands WHERE guild_id = $1",
            int(guild_id),
        )
        if self.redis and self.redis.enabled:
            try:
                await self.redis.delete(f"cmd_restrictions:{guild_id}")
            except Exception:
                log.exception("reset_restricted_commands failed")
        return int(result.split()[-1])

    # =========================================================================
    # Fake Permissions (normalized table)
    # =========================================================================

    async def get_all_fake_permissions(self, guild_id: str) -> dict[str, list[str]]:
        """Get all fake permissions for a guild, grouped by role_id"""
        gid = str(guild_id)
        if self.redis and self.redis.enabled:
            try:
                cached = await self.redis.get(f"fake_perms:{gid}")
                if cached is not None:
                    return cached
            except Exception:
                log.exception("get_all_fake_permissions failed")

        if not self.pg:
            return {}
        rows = await self.pg.fetch(
            "SELECT role_id, permission_name FROM guild_fake_permissions WHERE guild_id = $1",
            int(gid),
        )
        result = {}
        for row in rows:
            role_id = str(row["role_id"])
            if role_id not in result:
                result[role_id] = []
            result[role_id].append(row["permission_name"])

        if self.redis and self.redis.enabled:
            try:
                await self.redis.set(f"fake_perms:{gid}", result, ttl=300)
            except Exception:
                log.exception("get_all_fake_permissions failed")

        return result

    async def has_fake_permission(self, guild_id: str, role_ids: list[int], permission: str) -> bool:
        if not role_ids:
            return False
        all_perms = await self.get_all_fake_permissions(guild_id)
        if not all_perms:
            return False
        clean_perm = permission.strip().lower().replace(" ", "_")
        for role_id in role_ids:
            role_perms = all_perms.get(str(role_id), [])
            if clean_perm in role_perms or "administrator" in role_perms:
                return True
        return False

    async def get_fake_permissions(self, guild_id: str, role_id: str) -> list[str]:
        all_perms = await self.get_all_fake_permissions(guild_id)
        return all_perms.get(str(role_id), [])

    async def add_fake_permission(self, guild_id: str, role_id: str, permission: str) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            "INSERT INTO guild_fake_permissions (guild_id, role_id, permission_name) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING",
            int(guild_id),
            int(role_id),
            permission,
        )
        if self.redis and self.redis.enabled:
            try:
                await self.redis.delete(f"fake_perms:{guild_id}")
            except Exception:
                log.exception("add_fake_permission failed")
        return True

    async def remove_fake_permission(self, guild_id: str, role_id: str, permission: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_fake_permissions WHERE guild_id = $1 AND role_id = $2 AND permission_name = $3",
            int(guild_id),
            int(role_id),
            permission,
        )
        if self.redis and self.redis.enabled:
            try:
                await self.redis.delete(f"fake_perms:{guild_id}")
            except Exception:
                log.exception("remove_fake_permission failed")
        return result != "DELETE 0"

    async def reset_fake_permissions(self, guild_id: str) -> bool:
        if not self.pg:
            return False
        await self.pg.execute("DELETE FROM guild_fake_permissions WHERE guild_id = $1", int(guild_id))
        if self.redis and self.redis.enabled:
            try:
                await self.redis.delete(f"fake_perms:{guild_id}")
            except Exception:
                log.exception("reset_fake_permissions failed")
        return True

    # =========================================================================
    # Security (normalized table)
    # =========================================================================

    async def get_security(self, guild_id: str) -> dict | None:
        gid = str(guild_id)
        if self.redis and self.redis.enabled:
            try:
                cached = await self.redis.get(f"security:{gid}")
                if isinstance(cached, dict):
                    return cached if cached.get("_exists", True) else None
            except Exception:
                log.exception("get_security failed")

        if not self.pg:
            return None

        row = await self.pg.fetchrow("SELECT * FROM guild_security WHERE guild_id = $1", int(gid))

        if not row:
            if self.redis and self.redis.enabled:
                try:
                    await self.redis.set(f"security:{gid}", {"_exists": False}, ttl=600)
                except Exception:
                    log.exception("get_security failed")
            return None

        result = dict(row)

        # Parse JSONB strings back to dictionaries
        for key, value in result.items():
            if key.endswith("_config") and isinstance(value, str):
                try:
                    result[key] = json.loads(value)
                except (json.JSONDecodeError, TypeError):
                    log.warning(f"[DB] Failed to parse JSONB for {key}: {value}")
                    result[key] = {"enabled": False, "punishment": "kick"}

        if self.redis and self.redis.enabled:
            try:
                await self.redis.set(f"security:{gid}", result, ttl=600)
            except Exception:
                log.exception("get_security failed")

        return result

    async def set_security(self, guild_id: str, **kwargs) -> bool:
        if not self.pg:
            return False
        if not kwargs:
            return False
        await self.ensure(guild_id)

        cols = await checked_columns(self.pg, "guild_security", kwargs, protected=("guild_id",))
        vals = list(kwargs.values())
        placeholders = ", ".join(f"${i + 2}" for i in range(len(cols)))
        col_names = ", ".join(cols)
        updates = ", ".join(f"{c} = ${i + 2}" for i, c in enumerate(cols))

        query = f"""INSERT INTO guild_security (guild_id, {col_names}) VALUES ($1, {placeholders})
                ON CONFLICT (guild_id) DO UPDATE SET {updates}"""

        await self.pg.execute(query, int(guild_id), *vals)
        if self.redis and self.redis.enabled:
            try:
                await self.redis.delete(f"security:{guild_id}")
            except Exception:
                log.exception("set_security failed")

        return True

    async def add_security_log(
        self, guild_id: int, system: str, module: str, user_id: int, punishment: str, done: bool
    ) -> None:
        """One antinuke or antiraid punishment, shown on the dashboard's Security › Logs."""
        if not self.pg:
            return
        try:
            await self.pg.execute(
                "INSERT INTO guild_security_log (guild_id, system, module, user_id, punishment, done)"
                " VALUES ($1, $2, $3, $4, $5, $6)",
                int(guild_id),
                system,
                module,
                int(user_id),
                punishment,
                done,
            )
        except Exception:
            log.exception("add_security_log failed")

    async def is_security_admin(self, guild_id: str, user_id: str) -> bool:
        if not self.pg:
            return False
        exists = await self.pg.fetchval(
            "SELECT 1 FROM guild_security_admins WHERE guild_id = $1 AND user_id = $2",
            int(guild_id),
            int(user_id),
        )
        return exists is not None

    async def is_security_whitelisted(self, guild_id: str, user_id: str) -> bool:
        if not self.pg:
            return False
        exists = await self.pg.fetchval(
            "SELECT 1 FROM guild_security_whitelist WHERE guild_id = $1 AND user_id = $2",
            int(guild_id),
            int(user_id),
        )
        return exists is not None

    async def add_security_admin(self, guild_id: str, user_id: str) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            "INSERT INTO guild_security_admins (guild_id, user_id) VALUES ($1, $2) ON CONFLICT DO NOTHING",
            int(guild_id),
            int(user_id),
        )
        return True

    async def remove_security_admin(self, guild_id: str, user_id: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_security_admins WHERE guild_id = $1 AND user_id = $2",
            int(guild_id),
            int(user_id),
        )
        return result != "DELETE 0"

    # =========================================================================
    # Voicemaster (normalized table)
    # =========================================================================

    async def get_music(self, guild_id: str) -> dict | None:
        """Music player settings, or None when the server never changed them."""
        if not self.pg:
            return None
        row = await self.pg.fetchrow("SELECT * FROM guild_music WHERE guild_id = $1", int(guild_id))
        if not row:
            return None
        res = dict(row)
        res["artists"] = decode_json(res.get("artists"), {}) or {}
        return res

    async def set_music(self, guild_id: str, **kwargs) -> bool:
        if not self.pg or not kwargs:
            return False
        await self.ensure(guild_id)
        cols = await checked_columns(self.pg, "guild_music", kwargs, protected=("guild_id",))
        placeholders = ", ".join(f"${i + 2}" for i in range(len(cols)))
        updates = ", ".join(f"{c} = ${i + 2}" for i, c in enumerate(cols))
        await self.pg.execute(
            f"""INSERT INTO guild_music (guild_id, {", ".join(cols)}) VALUES ($1, {placeholders})
                ON CONFLICT (guild_id) DO UPDATE SET {updates}""",
            int(guild_id),
            *kwargs.values(),
        )
        return True

    async def get_voicemaster(self, guild_id: str) -> dict | None:
        gid = str(guild_id)
        if self.redis and self.redis.enabled:
            try:
                cached = await self.redis.get(f"voicemaster:{gid}")
                if isinstance(cached, dict):
                    return cached if cached.get("_exists", True) else None
            except Exception:
                log.exception("get_voicemaster failed")

        if not self.pg:
            return None
        row = await self.pg.fetchrow("SELECT * FROM guild_voicemaster WHERE guild_id = $1", int(gid))
        if not row:
            if self.redis and self.redis.enabled:
                try:
                    await self.redis.set(f"voicemaster:{gid}", {"_exists": False}, ttl=600)
                except Exception:
                    log.exception("get_voicemaster failed")
            return None

        res = dict(row)
        if self.redis and self.redis.enabled:
            try:
                await self.redis.set(f"voicemaster:{gid}", res, ttl=600)
            except Exception:
                log.exception("get_voicemaster failed")
        return res

    async def set_voicemaster(self, guild_id: str, **kwargs) -> bool:
        if not self.pg:
            return False
        if not kwargs:
            return False
        await self.ensure(guild_id)
        cols = await checked_columns(self.pg, "guild_voicemaster", kwargs, protected=("guild_id",))
        vals = list(kwargs.values())
        placeholders = ", ".join(f"${i + 2}" for i in range(len(cols)))
        col_names = ", ".join(cols)
        updates = ", ".join(f"{c} = ${i + 2}" for i, c in enumerate(cols))
        await self.pg.execute(
            f"""INSERT INTO guild_voicemaster (guild_id, {col_names}) VALUES ($1, {placeholders})
                ON CONFLICT (guild_id) DO UPDATE SET {updates}""",
            int(guild_id),
            *vals,
        )
        if self.redis and self.redis.enabled:
            try:
                await self.redis.delete(f"voicemaster:{guild_id}")
            except Exception:
                log.exception("set_voicemaster failed")
        return True

    async def add_voicemaster_channel(self, guild_id: str, channel_id: int, owner_id: int) -> bool:
        if not self.pg:
            return False
        await self.pg.execute(
            """INSERT INTO guild_voicemaster_channels (guild_id, channel_id, owner_id) VALUES ($1, $2, $3)
               ON CONFLICT (guild_id, channel_id) DO UPDATE SET owner_id = $3""",
            int(guild_id),
            channel_id,
            owner_id,
        )
        if self.redis and self.redis.enabled:
            try:
                await self.redis.delete(f"vm_channel:{channel_id}")
            except Exception:
                log.exception("add_voicemaster_channel failed")
        return True

    async def remove_voicemaster_channel(self, guild_id: str, channel_id: int) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_voicemaster_channels WHERE guild_id = $1 AND channel_id = $2",
            int(guild_id),
            channel_id,
        )
        if self.redis and self.redis.enabled:
            try:
                await self.redis.delete(f"vm_channel:{channel_id}")
            except Exception:
                log.exception("remove_voicemaster_channel failed")
        return result != "DELETE 0"

    async def get_voicemaster_channel(self, guild_id: str, channel_id: int) -> dict | None:
        cid = str(channel_id)
        if self.redis and self.redis.enabled:
            try:
                cached = await self.redis.get(f"vm_channel:{cid}")
                if isinstance(cached, dict):
                    return cached if cached.get("_exists", True) else None
            except Exception:
                log.exception("get_voicemaster_channel failed")

        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "SELECT * FROM guild_voicemaster_channels WHERE guild_id = $1 AND channel_id = $2",
            int(guild_id),
            channel_id,
        )
        if not row:
            if self.redis and self.redis.enabled:
                try:
                    await self.redis.set(f"vm_channel:{cid}", {"_exists": False}, ttl=600)
                except Exception:
                    log.exception("get_voicemaster_channel failed")
            return None

        res = dict(row)
        if self.redis and self.redis.enabled:
            try:
                await self.redis.set(f"vm_channel:{cid}", res, ttl=600)
            except Exception:
                log.exception("get_voicemaster_channel failed")
        return res

    async def get_voicemaster_channels(self, guild_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT * FROM guild_voicemaster_channels WHERE guild_id = $1", int(guild_id))
        return [dict(r) for r in rows]

    async def get_voicemaster_moderators(self, guild_id: str) -> list[int]:
        gid = str(guild_id)
        if self.redis and self.redis.enabled:
            try:
                cached = await self.redis.get(f"vm_moderators:{gid}")
                if isinstance(cached, list):
                    return [int(x) for x in cached]
            except Exception:
                log.exception("get_voicemaster_moderators failed")

        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT role_id FROM guild_voicemaster_moderators WHERE guild_id = $1", int(gid))
        roles = [int(r["role_id"]) for r in rows]
        if self.redis and self.redis.enabled:
            try:
                await self.redis.set(f"vm_moderators:{gid}", roles, ttl=600)
            except Exception:
                log.exception("get_voicemaster_moderators failed")
        return roles

    async def toggle_voicemaster_moderator(self, guild_id: str, role_id: int) -> bool:
        """Toggle a voicemaster moderator role. Returns True if added, False if removed."""
        if not self.pg:
            return False
        await self.ensure(guild_id)
        exists = await self.pg.fetchval(
            "SELECT 1 FROM guild_voicemaster_moderators WHERE guild_id = $1 AND role_id = $2",
            int(guild_id),
            int(role_id),
        )
        if exists:
            await self.pg.execute(
                "DELETE FROM guild_voicemaster_moderators WHERE guild_id = $1 AND role_id = $2",
                int(guild_id),
                int(role_id),
            )
            is_added = False
        else:
            await self.pg.execute(
                """INSERT INTO guild_voicemaster_moderators (guild_id, role_id) VALUES ($1, $2)
                   ON CONFLICT DO NOTHING""",
                int(guild_id),
                int(role_id),
            )
            is_added = True

        if self.redis and self.redis.enabled:
            try:
                await self.redis.delete(f"vm_moderators:{guild_id}")
            except Exception:
                log.exception("toggle_voicemaster_moderator failed")
        return is_added

    async def is_voicemaster_moderator(self, member) -> bool:
        """Check if a member is a voicemaster moderator (or admin)."""
        if member is None:
            return False
        guild = getattr(member, "guild", None)
        if not guild:
            return False
        if getattr(guild, "owner_id", None) == getattr(member, "id", None):
            return True
        guild_perms = getattr(member, "guild_permissions", None)
        if guild_perms and getattr(guild_perms, "administrator", False):
            return True
        mod_roles = await self.get_voicemaster_moderators(str(guild.id))
        if not mod_roles:
            return False
        roles = getattr(member, "roles", [])
        member_role_ids = {r.id for r in roles}
        return any(r in member_role_ids for r in mod_roles)

    # =========================================================================
    # Left Members (normalized table)
    # =========================================================================

    async def save_left_member(self, guild_id: str, user_id: str, roles: list[int]) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_left_members (guild_id, user_id, roles) VALUES ($1, $2, $3)
               ON CONFLICT (guild_id, user_id) DO UPDATE SET roles = $3, left_at = NOW()""",
            int(guild_id),
            int(user_id),
            roles,
        )
        return True

    async def get_left_member(self, guild_id: str, user_id: str) -> list[int] | None:
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "SELECT roles FROM guild_left_members WHERE guild_id = $1 AND user_id = $2 AND (left_at IS NULL OR left_at > NOW() - INTERVAL '6 hours')",
            int(guild_id),
            int(user_id),
        )
        return row["roles"] if row else None

    async def clear_left_member(self, guild_id: str, user_id: str) -> bool:
        if not self.pg:
            return False
        await self.pg.execute(
            "DELETE FROM guild_left_members WHERE guild_id = $1 AND user_id = $2",
            int(guild_id),
            int(user_id),
        )
        return True

    # =========================================================================
    # Guild Name History (normalized table)
    # =========================================================================

    async def add_name_history(self, guild_id: str, old_name: str) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            "INSERT INTO guild_name_history (guild_id, old_name) VALUES ($1, $2)",
            int(guild_id),
            old_name,
        )
        return True

    async def get_name_history(self, guild_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            "SELECT old_name, changed_at FROM guild_name_history WHERE guild_id = $1 ORDER BY changed_at DESC",
            int(guild_id),
        )
        return [dict(r) for r in rows]

    async def clear_name_history(self, guild_id: str) -> bool:
        if not self.pg:
            return False
        await self.pg.execute("DELETE FROM guild_name_history WHERE guild_id = $1", int(guild_id))
        return True

    # =========================================================================
    # Aliases (normalized table)
    # =========================================================================

    async def get_aliases(self, guild_id: str) -> dict[str, str]:
        # Try Redis first
        if self.bot.redis and self.bot.redis.enabled:
            aliases = await self.bot.redis.get(f"guild_aliases:{guild_id}")
            if aliases is not None:
                return aliases

        # Fallback to PostgreSQL
        if not self.pg:
            return {}
        rows = await self.pg.fetch(
            "SELECT alias_name, command_text FROM guild_aliases WHERE guild_id = $1",
            int(guild_id),
        )
        aliases = {r["alias_name"]: r["command_text"] for r in rows}

        # Cache in Redis for 1 hour
        if self.bot.redis and self.bot.redis.enabled:
            await self.bot.redis.set(f"guild_aliases:{guild_id}", aliases, ttl=3600)

        return aliases

    async def set_alias(self, guild_id: str, alias_name: str, command_text: str) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_aliases (guild_id, alias_name, command_text) VALUES ($1, $2, $3)
               ON CONFLICT (guild_id, alias_name) DO UPDATE SET command_text = $3""",
            int(guild_id),
            alias_name,
            command_text,
        )

        # Invalidate Redis cache
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"guild_aliases:{guild_id}")
            except Exception as e:
                print(f"Redis guild alias cache invalidation failed: {e}")

        return True

    async def remove_alias(self, guild_id: str, alias_name: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_aliases WHERE guild_id = $1 AND alias_name = $2",
            int(guild_id),
            alias_name,
        )

        # Invalidate Redis cache
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"guild_aliases:{guild_id}")
            except Exception as e:
                print(f"Redis guild alias cache invalidation failed: {e}")

        return result != "DELETE 0"

    async def clear_aliases(self, guild_id: str) -> bool:
        if not self.pg:
            return False
        await self.pg.execute("DELETE FROM guild_aliases WHERE guild_id = $1", int(guild_id))

        # Invalidate Redis cache
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"guild_aliases:{guild_id}")
            except Exception as e:
                print(f"Redis guild alias cache invalidation failed: {e}")

        return True

    # =========================================================================
    # Welcomes (normalized table)
    # =========================================================================

    async def get_welcomes(self, guild_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT * FROM guild_welcomes WHERE guild_id = $1", int(guild_id))
        return [dict(r) for r in rows]

    async def add_welcome(
        self, guild_id: str, channel_id: int, message: str, allow_mentions: bool = False, self_destruct: int = None
    ) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_welcomes (guild_id, channel_id, message, allow_mentions, self_destruct)
               VALUES ($1, $2, $3, $4, $5)
               ON CONFLICT (guild_id, channel_id) DO UPDATE SET message = $3, allow_mentions = $4, self_destruct = $5""",
            int(guild_id),
            channel_id,
            message,
            allow_mentions,
            self_destruct,
        )
        return True

    async def remove_welcome(self, guild_id: str, channel_id: int) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_welcomes WHERE guild_id = $1 AND channel_id = $2",
            int(guild_id),
            channel_id,
        )
        return result != "DELETE 0"

    # =========================================================================
    # Leaves (normalized table)
    # =========================================================================

    async def get_leaves(self, guild_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT * FROM guild_leaves WHERE guild_id = $1", int(guild_id))
        return [dict(r) for r in rows]

    async def add_leave(
        self, guild_id: str, channel_id: int, message: str, allow_mentions: bool = False, self_destruct: int = None
    ) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_leaves (guild_id, channel_id, message, allow_mentions, self_destruct)
               VALUES ($1, $2, $3, $4, $5)
               ON CONFLICT (guild_id, channel_id) DO UPDATE SET message = $3, allow_mentions = $4, self_destruct = $5""",
            int(guild_id),
            channel_id,
            message,
            allow_mentions,
            self_destruct,
        )
        return True

    async def remove_leave(self, guild_id: str, channel_id: int) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_leaves WHERE guild_id = $1 AND channel_id = $2",
            int(guild_id),
            channel_id,
        )
        return result != "DELETE 0"

    # =========================================================================
    # Boosts (normalized table)
    # =========================================================================

    async def get_boosts(self, guild_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT * FROM guild_boosts WHERE guild_id = $1", int(guild_id))
        return [dict(r) for r in rows]

    async def add_boost(
        self, guild_id: str, channel_id: int, message: str, allow_mentions: bool = False, self_destruct: int = None
    ) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_boosts (guild_id, channel_id, message, allow_mentions, self_destruct)
               VALUES ($1, $2, $3, $4, $5)
               ON CONFLICT (guild_id, channel_id) DO UPDATE SET message = $3, allow_mentions = $4, self_destruct = $5""",
            int(guild_id),
            channel_id,
            message,
            allow_mentions,
            self_destruct,
        )
        return True

    async def remove_boost(self, guild_id: str, channel_id: int) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_boosts WHERE guild_id = $1 AND channel_id = $2",
            int(guild_id),
            channel_id,
        )
        return result != "DELETE 0"

    # =========================================================================
    # Booster Roles (normalized table)
    # =========================================================================

    async def get_booster_role(self, guild_id: str, user_id: str) -> dict | None:
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "SELECT * FROM guild_booster_roles WHERE guild_id = $1 AND user_id = $2",
            int(guild_id),
            int(user_id),
        )
        return dict(row) if row else None

    async def set_booster_role(self, guild_id: str, user_id: int, role_id: int) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_booster_roles (guild_id, user_id, role_id) VALUES ($1, $2, $3)
               ON CONFLICT (guild_id, user_id) DO UPDATE SET role_id = $3""",
            int(guild_id),
            user_id,
            role_id,
        )
        return True

    async def remove_booster_role(self, guild_id: str, user_id: int) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_booster_roles WHERE guild_id = $1 AND user_id = $2",
            int(guild_id),
            user_id,
        )
        return result != "DELETE 0"

    async def get_all_booster_roles(self, guild_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT * FROM guild_booster_roles WHERE guild_id = $1", int(guild_id))
        return [dict(r) for r in rows]

    async def get_booster_role_shares(self, guild_id: str, owner_id: int) -> list[int]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            "SELECT shared_with FROM guild_booster_role_shares WHERE guild_id = $1 AND owner_id = $2",
            int(guild_id),
            owner_id,
        )
        return [r["shared_with"] for r in rows]

    async def add_booster_role_share(self, guild_id: str, owner_id: int, shared_with: int) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            "INSERT INTO guild_booster_role_shares (guild_id, owner_id, shared_with) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING",
            int(guild_id),
            owner_id,
            shared_with,
        )
        return True

    async def remove_booster_role_share(self, guild_id: str, owner_id: int, shared_with: int) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_booster_role_shares WHERE guild_id = $1 AND owner_id = $2 AND shared_with = $3",
            int(guild_id),
            owner_id,
            shared_with,
        )
        return result != "DELETE 0"

    async def clear_booster_role_shares(self, guild_id: str, owner_id: int) -> bool:
        if not self.pg:
            return False
        await self.pg.execute(
            "DELETE FROM guild_booster_role_shares WHERE guild_id = $1 AND owner_id = $2",
            int(guild_id),
            owner_id,
        )
        return True

    async def get_guild_booster_roles_count(self, guild_id: str) -> int:
        if not self.pg:
            return 0
        val = await self.pg.fetchval("SELECT COUNT(*) FROM guild_booster_roles WHERE guild_id = $1", int(guild_id))
        return val or 0

    async def get_user_shared_roles_count(self, guild_id: str, user_id: int) -> int:
        if not self.pg:
            return 0
        val = await self.pg.fetchval(
            "SELECT COUNT(*) FROM guild_booster_role_shares WHERE guild_id = $1 AND shared_with = $2",
            int(guild_id),
            int(user_id),
        )
        return val or 0

    async def get_shared_roles_for_user(self, guild_id: str, user_id: int) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """SELECT s.owner_id, s.shared_with, r.role_id
               FROM guild_booster_role_shares s
               JOIN guild_booster_roles r ON s.guild_id = r.guild_id AND s.owner_id = r.user_id
               WHERE s.guild_id = $1 AND s.shared_with = $2""",
            int(guild_id),
            int(user_id),
        )
        return [dict(r) for r in rows]

    # =========================================================================
    # Autoreacts (normalized table)
    # =========================================================================

    async def get_autoreacts(self, guild_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT * FROM guild_autoreacts WHERE guild_id = $1", int(guild_id))
        return [dict(r) for r in rows]

    async def add_autoreact(self, guild_id: str, trigger: str, emojis: list) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_autoreacts (guild_id, trigger, emojis) VALUES ($1, $2, $3)
               ON CONFLICT (guild_id, trigger) DO UPDATE SET emojis = $3""",
            int(guild_id),
            trigger,
            emojis,
        )
        _invalidate_event_cache(self.bot, guild_id)
        return True

    async def remove_autoreact(self, guild_id: str, trigger: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_autoreacts WHERE guild_id = $1 AND trigger = $2",
            int(guild_id),
            trigger,
        )
        if result != "DELETE 0":
            _invalidate_event_cache(self.bot, guild_id)
        return result != "DELETE 0"

    # =========================================================================
    # Sticky Messages (normalized table)
    # =========================================================================

    async def get_sticky(self, guild_id: str, channel_id: int) -> dict | None:
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "SELECT * FROM guild_sticky_messages WHERE guild_id = $1 AND channel_id = $2",
            int(guild_id),
            channel_id,
        )
        return dict(row) if row else None

    async def get_stickies(self, guild_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT * FROM guild_sticky_messages WHERE guild_id = $1", int(guild_id))
        return [dict(r) for r in rows]

    async def set_sticky(self, guild_id: str, channel_id: int, message: str) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_sticky_messages (guild_id, channel_id, message) VALUES ($1, $2, $3)
               ON CONFLICT (guild_id, channel_id) DO UPDATE SET message = $3""",
            int(guild_id),
            channel_id,
            message,
        )
        _invalidate_event_cache(self.bot, guild_id)
        return True

    async def remove_sticky(self, guild_id: str, channel_id: int) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_sticky_messages WHERE guild_id = $1 AND channel_id = $2",
            int(guild_id),
            channel_id,
        )
        if result != "DELETE 0":
            _invalidate_event_cache(self.bot, guild_id)
            return True
        return False

    async def update_sticky_message_id(self, guild_id: str, channel_id: int, message_id: int) -> bool:
        if not self.pg:
            return False
        await self.pg.execute(
            "UPDATE guild_sticky_messages SET last_message_id = $3 WHERE guild_id = $1 AND channel_id = $2",
            int(guild_id),
            channel_id,
            message_id,
        )
        return True

    # =========================================================================
    # Image-Only Channels (normalized table)
    # =========================================================================

    async def get_imgonly_channels(self, guild_id: str) -> list[dict]:
        """Get all image-only channels for a guild."""
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            "SELECT * FROM guild_imgonly_channels WHERE guild_id = $1",
            int(guild_id),
        )
        return [dict(r) for r in rows]

    async def add_imgonly_channel(self, guild_id: str, channel_id: int) -> bool:
        """Add a channel to image-only mode."""
        if not self.pg:
            return False

        # Check if already exists
        exists = await self.pg.fetchval(
            "SELECT 1 FROM guild_imgonly_channels WHERE guild_id = $1 AND channel_id = $2",
            int(guild_id),
            channel_id,
        )
        if exists:
            return False

        await self.ensure(guild_id)
        await self.pg.execute(
            "INSERT INTO guild_imgonly_channels (guild_id, channel_id) VALUES ($1, $2)",
            int(guild_id),
            channel_id,
        )
        _invalidate_event_cache(self.bot, guild_id)
        return True

    async def remove_imgonly_channel(self, guild_id: str, channel_id: int) -> bool:
        """Remove a channel from image-only mode."""
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_imgonly_channels WHERE guild_id = $1 AND channel_id = $2",
            int(guild_id),
            channel_id,
        )
        if result != "DELETE 0":
            _invalidate_event_cache(self.bot, guild_id)
        return result != "DELETE 0"

    # =========================================================================
    # Honeypot Channels (normalized table)
    # =========================================================================

    async def get_honeypot_channels(self, guild_id: str) -> list[dict]:
        """Get all honeypot channels for a guild."""
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            "SELECT * FROM guild_honeypot_channels WHERE guild_id = $1",
            int(guild_id),
        )
        return [dict(r) for r in rows]

    async def get_honeypot_channel(self, guild_id: str, channel_id: int) -> dict | None:
        """Get a single honeypot channel config."""
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "SELECT * FROM guild_honeypot_channels WHERE guild_id = $1 AND channel_id = $2",
            int(guild_id),
            channel_id,
        )
        return dict(row) if row else None

    async def add_honeypot_channel(
        self,
        guild_id: str,
        channel_id: int,
        punishment: str = "softban",
        message_id: int = None,
    ) -> bool:
        """Add a honeypot bait channel."""
        if not self.pg:
            return False

        exists = await self.pg.fetchval(
            "SELECT 1 FROM guild_honeypot_channels WHERE guild_id = $1 AND channel_id = $2",
            int(guild_id),
            channel_id,
        )
        if exists:
            return False

        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_honeypot_channels (guild_id, channel_id, punishment, message_id)
               VALUES ($1, $2, $3, $4)""",
            int(guild_id),
            channel_id,
            punishment,
            message_id,
        )
        _invalidate_event_cache(self.bot, guild_id)
        return True

    async def remove_honeypot_channel(self, guild_id: str, channel_id: int) -> bool:
        """Remove a honeypot bait channel."""
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_honeypot_channels WHERE guild_id = $1 AND channel_id = $2",
            int(guild_id),
            channel_id,
        )
        if result != "DELETE 0":
            _invalidate_event_cache(self.bot, guild_id)
        return result != "DELETE 0"

    async def increment_honeypot_kicks(self, guild_id: str, channel_id: int) -> int | None:
        """Increment the kick counter and return the new value."""
        if not self.pg:
            return None
        kicks = await self.pg.fetchval(
            """UPDATE guild_honeypot_channels
               SET kicks = kicks + 1
               WHERE guild_id = $1 AND channel_id = $2
               RETURNING kicks""",
            int(guild_id),
            channel_id,
        )
        return int(kicks) if kicks is not None else None

    # =========================================================================
    # Button Roles (normalized table)
    # =========================================================================

    async def get_button_roles(self, guild_id: str, message_id: int = None) -> list[dict]:
        if not self.pg:
            return []
        if message_id:
            rows = await self.pg.fetch(
                "SELECT * FROM guild_button_roles WHERE guild_id = $1 AND message_id = $2",
                int(guild_id),
                message_id,
            )
        else:
            rows = await self.pg.fetch("SELECT * FROM guild_button_roles WHERE guild_id = $1", int(guild_id))
        return [dict(r) for r in rows]

    async def add_button_role(
        self,
        guild_id: str,
        message_id: int,
        channel_id: int,
        button_id: str,
        role_id: int,
        label: str = None,
        style: str = "secondary",
        emoji: str = None,
    ) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_button_roles (guild_id, message_id, channel_id, button_id, role_id, label, style, emoji)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
               ON CONFLICT (guild_id, message_id, button_id) DO UPDATE SET role_id = $5, label = $6, style = $7, emoji = $8""",
            int(guild_id),
            message_id,
            channel_id,
            button_id,
            role_id,
            label,
            style,
            emoji,
        )
        return True

    async def remove_button_role(self, guild_id: str, message_id: int, button_id: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_button_roles WHERE guild_id = $1 AND message_id = $2 AND button_id = $3",
            int(guild_id),
            message_id,
            button_id,
        )
        return result != "DELETE 0"

    async def clear_button_roles(self, guild_id: str, message_id: int = None) -> bool:
        if not self.pg:
            return False
        if message_id:
            await self.pg.execute(
                "DELETE FROM guild_button_roles WHERE guild_id = $1 AND message_id = $2",
                int(guild_id),
                message_id,
            )
        else:
            await self.pg.execute("DELETE FROM guild_button_roles WHERE guild_id = $1", int(guild_id))
        return True

    # =========================================================================
    # Dropdown Roles & Settings (normalized tables)
    # =========================================================================

    async def get_dropdown_roles(self, guild_id: str, message_id: int = None) -> list[dict]:
        if not self.pg:
            return []
        if message_id:
            rows = await self.pg.fetch(
                "SELECT * FROM guild_dropdown_roles WHERE guild_id = $1 AND message_id = $2 ORDER BY position ASC, id ASC",
                int(guild_id),
                message_id,
            )
        else:
            rows = await self.pg.fetch(
                "SELECT * FROM guild_dropdown_roles WHERE guild_id = $1 ORDER BY position ASC, id ASC",
                int(guild_id),
            )
        return [dict(r) for r in rows]

    async def add_dropdown_role(
        self,
        guild_id: str,
        message_id: int,
        channel_id: int,
        role_id: int,
        label: str = None,
        description: str = None,
        emoji: str = None,
        position: int = None,
    ) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        if position is None:
            count = await self.pg.fetchval(
                "SELECT COUNT(*) FROM guild_dropdown_roles WHERE guild_id = $1 AND message_id = $2",
                int(guild_id),
                message_id,
            )
            position = count or 0
        await self.pg.execute(
            """INSERT INTO guild_dropdown_roles (guild_id, message_id, channel_id, role_id, label, description, emoji, position)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
               ON CONFLICT (guild_id, message_id, role_id) DO UPDATE
               SET label = $5, description = $6, emoji = $7, position = $8""",
            int(guild_id),
            message_id,
            channel_id,
            role_id,
            label,
            description,
            emoji,
            position,
        )
        return True

    async def update_dropdown_role_description(
        self, guild_id: str, message_id: int, role_id: int, description: str = None
    ) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "UPDATE guild_dropdown_roles SET description = $4 WHERE guild_id = $1 AND message_id = $2 AND role_id = $3",
            int(guild_id),
            message_id,
            role_id,
            description,
        )
        return result != "UPDATE 0"

    async def remove_dropdown_role(self, guild_id: str, message_id: int, role_id: int) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_dropdown_roles WHERE guild_id = $1 AND message_id = $2 AND role_id = $3",
            int(guild_id),
            message_id,
            role_id,
        )
        return result != "DELETE 0"

    async def clear_dropdown_roles(self, guild_id: str, message_id: int = None) -> bool:
        if not self.pg:
            return False
        if message_id:
            await self.pg.execute(
                "DELETE FROM guild_dropdown_roles WHERE guild_id = $1 AND message_id = $2",
                int(guild_id),
                message_id,
            )
        else:
            await self.pg.execute("DELETE FROM guild_dropdown_roles WHERE guild_id = $1", int(guild_id))
        return True

    async def get_dropdown_settings(self, guild_id: str, message_id: int) -> dict | None:
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "SELECT * FROM guild_dropdown_settings WHERE guild_id = $1 AND message_id = $2",
            int(guild_id),
            message_id,
        )
        return dict(row) if row else None

    async def set_dropdown_placeholder(
        self, guild_id: str, message_id: int, channel_id: int, placeholder: str = None
    ) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_dropdown_settings (guild_id, message_id, channel_id, placeholder)
               VALUES ($1, $2, $3, $4)
               ON CONFLICT (guild_id, message_id) DO UPDATE SET placeholder = $4""",
            int(guild_id),
            message_id,
            channel_id,
            placeholder,
        )
        return True

    async def clear_dropdown_settings(self, guild_id: str, message_id: int = None) -> bool:
        if not self.pg:
            return False
        if message_id:
            await self.pg.execute(
                "DELETE FROM guild_dropdown_settings WHERE guild_id = $1 AND message_id = $2",
                int(guild_id),
                message_id,
            )
        else:
            await self.pg.execute("DELETE FROM guild_dropdown_settings WHERE guild_id = $1", int(guild_id))
        return True

    # =========================================================================
    # Button Responders (normalized table)
    # =========================================================================

    async def get_button_responders(self, guild_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT * FROM guild_button_responders WHERE guild_id = $1", int(guild_id))
        return [dict(r) for r in rows]

    async def add_button_responder(
        self, guild_id: str, button_id: str, label: str, response: str, style: str = "secondary", emote: str = None
    ) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_button_responders (guild_id, button_id, label, style, emote, response)
               VALUES ($1, $2, $3, $4, $5, $6)
               ON CONFLICT (guild_id, button_id) DO UPDATE SET label = $3, style = $4, emote = $5, response = $6""",
            int(guild_id),
            button_id,
            label,
            style,
            emote,
            response,
        )
        return True

    async def remove_button_responder(self, guild_id: str, button_id: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_button_responders WHERE guild_id = $1 AND button_id = $2",
            int(guild_id),
            button_id,
        )
        return result != "DELETE 0"

    async def clear_button_responders(self, guild_id: str) -> bool:
        if not self.pg:
            return False
        await self.pg.execute("DELETE FROM guild_button_responders WHERE guild_id = $1", int(guild_id))
        return True

    # =========================================================================
    # Channel Reactions (normalized table)
    # =========================================================================

    async def get_channel_reactions(self, guild_id: str, channel_id: int = None) -> Any:
        if not self.pg:
            return [] if not channel_id else None
        if channel_id:
            row = await self.pg.fetchrow(
                "SELECT emojis FROM guild_channel_reactions WHERE guild_id = $1 AND channel_id = $2",
                int(guild_id),
                channel_id,
            )
            return row["emojis"] if row else None
        rows = await self.pg.fetch("SELECT * FROM guild_channel_reactions WHERE guild_id = $1", int(guild_id))
        return [dict(r) for r in rows]

    async def set_channel_reactions(self, guild_id: str, channel_id: int, emojis: list) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_channel_reactions (guild_id, channel_id, emojis) VALUES ($1, $2, $3)
               ON CONFLICT (guild_id, channel_id) DO UPDATE SET emojis = $3""",
            int(guild_id),
            channel_id,
            emojis,
        )
        _invalidate_event_cache(self.bot, guild_id)
        return True

    async def remove_channel_reactions(self, guild_id: str, channel_id: int) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_channel_reactions WHERE guild_id = $1 AND channel_id = $2",
            int(guild_id),
            channel_id,
        )
        if result != "DELETE 0":
            _invalidate_event_cache(self.bot, guild_id)
        return result != "DELETE 0"

    # =========================================================================
    # Anti-Self-React (normalized table)
    # =========================================================================

    # =========================================================================
    # POJ Channels (normalized table)
    # =========================================================================

    async def get_poj_channels(self, guild_id: str) -> list[int]:
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT channel_id FROM guild_poj_channels WHERE guild_id = $1", int(guild_id))
        return [r["channel_id"] for r in rows]

    async def add_poj_channel(self, guild_id: str, channel_id: int) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            "INSERT INTO guild_poj_channels (guild_id, channel_id) VALUES ($1, $2) ON CONFLICT DO NOTHING",
            int(guild_id),
            channel_id,
        )
        return True

    # =========================================================================
    # Reaction Roles (normalized table)
    # =========================================================================

    async def get_reaction_roles(self, guild_id: str, message_id: int = None) -> list[dict]:
        if not guild_id:
            return []
        cache_key = f"rr:{guild_id}:{message_id}" if message_id else f"rr:{guild_id}:all"
        if self.bot.redis and self.bot.redis.enabled:
            try:
                cached = await self.bot.redis.get(cache_key)
                if isinstance(cached, list):
                    return cached
            except Exception:
                log.exception("get_reaction_roles failed")

        if not self.pg:
            return []
        if message_id:
            rows = await self.pg.fetch(
                "SELECT * FROM guild_reaction_roles WHERE guild_id = $1 AND message_id = $2",
                int(guild_id),
                message_id,
            )
        else:
            rows = await self.pg.fetch("SELECT * FROM guild_reaction_roles WHERE guild_id = $1", int(guild_id))
        result = [dict(r) for r in rows]
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.set(cache_key, result, ttl=600)
            except Exception:
                log.exception("get_reaction_roles failed")
        return result

    async def add_reaction_role(
        self, guild_id: str, message_id: int, channel_id: int, emoji: str, role_id: int
    ) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_reaction_roles (guild_id, message_id, channel_id, emoji, role_id)
               VALUES ($1, $2, $3, $4, $5)
               ON CONFLICT (guild_id, message_id, emoji) DO UPDATE SET role_id = $5""",
            int(guild_id),
            message_id,
            channel_id,
            emoji,
            role_id,
        )
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"rr:{guild_id}:{message_id}")
                await self.bot.redis.delete(f"rr:{guild_id}:all")
            except Exception:
                log.exception("add_reaction_role failed")
        return True

    async def remove_reaction_role(self, guild_id: str, message_id: int, emoji: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_reaction_roles WHERE guild_id = $1 AND message_id = $2 AND emoji = $3",
            int(guild_id),
            message_id,
            emoji,
        )
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"rr:{guild_id}:{message_id}")
                await self.bot.redis.delete(f"rr:{guild_id}:all")
            except Exception:
                log.exception("remove_reaction_role failed")
        return result != "DELETE 0"

    async def clear_reaction_roles(self, guild_id: str, message_id: int = None) -> bool:
        if not self.pg:
            return False
        if message_id:
            await self.pg.execute(
                "DELETE FROM guild_reaction_roles WHERE guild_id = $1 AND message_id = $2",
                int(guild_id),
                message_id,
            )
        else:
            await self.pg.execute("DELETE FROM guild_reaction_roles WHERE guild_id = $1", int(guild_id))
        if self.bot.redis and self.bot.redis.enabled:
            try:
                if message_id:
                    await self.bot.redis.delete(f"rr:{guild_id}:{message_id}")
                    await self.bot.redis.delete(f"rr:{guild_id}:all")
                else:
                    await self.bot.redis.delete_pattern(f"rr:{guild_id}:*")
            except Exception:
                log.exception("clear_reaction_roles failed")
        return True

    # =========================================================================
    # Scheduled Nukes (normalized table)
    # =========================================================================

    async def get_scheduled_nukes(self, guild_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT * FROM guild_scheduled_nukes WHERE guild_id = $1", int(guild_id))
        return [dict(r) for r in rows]

    async def add_scheduled_nuke(
        self, guild_id: str, channel_id: int, next_nuke_at, interval_seconds: int = 86400, nuke_message: str = None
    ) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_scheduled_nukes (guild_id, channel_id, next_nuke_at, interval_seconds, nuke_message)
               VALUES ($1, $2, $3, $4, $5)
               ON CONFLICT (guild_id, channel_id) DO UPDATE SET next_nuke_at = $3, interval_seconds = $4, nuke_message = $5""",
            int(guild_id),
            channel_id,
            next_nuke_at,
            interval_seconds,
            nuke_message,
        )
        return True

    async def remove_scheduled_nuke(self, guild_id: str, channel_id: int) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_scheduled_nukes WHERE guild_id = $1 AND channel_id = $2",
            int(guild_id),
            channel_id,
        )
        return result != "DELETE 0"

    async def get_expired_nukes(self) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT * FROM guild_scheduled_nukes WHERE next_nuke_at <= NOW()")
        return [dict(r) for r in rows]

    # =========================================================================
    # Security Whitelist (normalized table)
    # =========================================================================

    async def add_security_whitelist(self, guild_id: str, user_id: str) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            "INSERT INTO guild_security_whitelist (guild_id, user_id) VALUES ($1, $2) ON CONFLICT DO NOTHING",
            int(guild_id),
            int(user_id),
        )
        return True

    async def remove_security_whitelist(self, guild_id: str, user_id: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_security_whitelist WHERE guild_id = $1 AND user_id = $2",
            int(guild_id),
            int(user_id),
        )
        return result != "DELETE 0"

    async def get_security_whitelist(self, guild_id: str) -> list[int]:
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT user_id FROM guild_security_whitelist WHERE guild_id = $1", int(guild_id))
        return [r["user_id"] for r in rows]

    async def get_security_admins(self, guild_id: str) -> list[int]:
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT user_id FROM guild_security_admins WHERE guild_id = $1", int(guild_id))
        return [r["user_id"] for r in rows]

    # =========================================================================
    # Starboard (normalized table)
    # =========================================================================

    async def get_starboard_config(self, guild_id: str) -> dict | None:
        """Get starboard full config with Redis caching."""
        if not guild_id:
            return None
        cache_key = f"starboard:{guild_id}"
        if self.bot.redis and self.bot.redis.enabled:
            try:
                cached = await self.bot.redis.get(cache_key)
                if isinstance(cached, dict):
                    return None if cached.get("_exists") is False else cached
            except Exception:
                log.exception("get_starboard_config failed")
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "SELECT channel_id, threshold, emoji FROM guild_starboard WHERE guild_id = $1",
            int(guild_id),
        )
        if not row:
            if self.bot.redis and self.bot.redis.enabled:
                try:
                    await self.bot.redis.set(cache_key, {"_exists": False}, ttl=600)
                except Exception:
                    log.exception("get_starboard_config failed")
            return None
        data = dict(row)
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.set(cache_key, data, ttl=600)
            except Exception:
                log.exception("get_starboard_config failed")
        return data

    async def get_starboard_channel(self, guild_id: str) -> int | None:
        """Get starboard channel ID."""
        cfg = await self.get_starboard_config(guild_id)
        return cfg.get("channel_id") if cfg else None

    async def set_starboard_channel(self, guild_id: str, channel_id: int = None) -> bool:
        """Set or disable starboard channel."""
        if not self.pg:
            return False
        await self.ensure(guild_id)

        if channel_id is None:
            # Disable starboard
            await self.pg.execute("DELETE FROM guild_starboard WHERE guild_id = $1", int(guild_id))
            if self.bot.redis and self.bot.redis.enabled:
                try:
                    await self.bot.redis.delete(f"starboard:{guild_id}")
                except Exception:
                    log.exception("set_starboard_channel failed")
            return True

        # Enable/update starboard - ensure row exists first
        await self.pg.execute(
            """INSERT INTO guild_starboard (guild_id, channel_id, threshold, emoji)
               VALUES ($1, $2, 5, '⭐')
               ON CONFLICT (guild_id) DO UPDATE SET channel_id = $2""",
            int(guild_id),
            int(channel_id),
        )
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"starboard:{guild_id}")
            except Exception:
                log.exception("set_starboard_channel failed")
        return True

    async def get_starboard_threshold(self, guild_id: str) -> int:
        """Get starboard reaction threshold."""
        cfg = await self.get_starboard_config(guild_id)
        if cfg and cfg.get("threshold") is not None:
            return cfg["threshold"]
        return 5

    async def set_starboard_threshold(self, guild_id: str, threshold: int) -> bool:
        """Set starboard reaction threshold."""
        if not self.pg:
            return False
        await self.ensure(guild_id)
        # Check if row exists
        exists = await self.pg.fetchval("SELECT 1 FROM guild_starboard WHERE guild_id = $1", int(guild_id))
        if exists:
            # Update existing row
            await self.pg.execute(
                "UPDATE guild_starboard SET threshold = $2 WHERE guild_id = $1", int(guild_id), threshold
            )
            if self.bot.redis and self.bot.redis.enabled:
                try:
                    await self.bot.redis.delete(f"starboard:{guild_id}")
                except Exception:
                    log.exception("set_starboard_threshold failed")
        else:
            # Can't set threshold without channel being set first
            return False
        return True

    async def get_starboard_emoji(self, guild_id: str) -> str:
        """Get starboard emoji."""
        cfg = await self.get_starboard_config(guild_id)
        if cfg and cfg.get("emoji"):
            return cfg["emoji"]
        return "⭐"

    async def set_starboard_emoji(self, guild_id: str, emoji: str) -> bool:
        """Set starboard emoji."""
        if not self.pg:
            return False
        await self.ensure(guild_id)
        # Check if row exists
        exists = await self.pg.fetchval("SELECT 1 FROM guild_starboard WHERE guild_id = $1", int(guild_id))
        if exists:
            # Update existing row
            await self.pg.execute("UPDATE guild_starboard SET emoji = $2 WHERE guild_id = $1", int(guild_id), emoji)
            if self.bot.redis and self.bot.redis.enabled:
                try:
                    await self.bot.redis.delete(f"starboard:{guild_id}")
                except Exception:
                    log.exception("set_starboard_emoji failed")
        else:
            # Can't set emoji without channel being set first
            return False
        return True

    async def get_starboard_message(self, guild_id: str, original_message_id: int) -> dict | None:
        """Get starboard message data for an original message."""
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            """SELECT starboard_message_id, reaction_count FROM guild_starboard_messages
               WHERE guild_id = $1 AND original_message_id = $2""",
            int(guild_id),
            int(original_message_id),
        )
        return dict(row) if row else None

    async def add_starboard_message(
        self, guild_id: str, original_message_id: int, starboard_message_id: int, reaction_count: int
    ) -> bool:
        """Add or update a starboard message entry."""
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_starboard_messages (guild_id, original_message_id, starboard_message_id, reaction_count)
               VALUES ($1, $2, $3, $4)
               ON CONFLICT (guild_id, original_message_id) DO UPDATE SET
                   starboard_message_id = $3, reaction_count = $4""",
            int(guild_id),
            int(original_message_id),
            int(starboard_message_id),
            reaction_count,
        )
        return True

    async def remove_starboard_message(self, guild_id: str, original_message_id: int) -> bool:
        """Remove a starboard message entry."""
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_starboard_messages WHERE guild_id = $1 AND original_message_id = $2",
            int(guild_id),
            int(original_message_id),
        )
        return result != "DELETE 0"

    async def toggle_starboard_ignore(self, guild_id: str, target_type: str, target_id: int) -> bool:
        """Toggle an ignore entry for starboard. Returns True if now ignored, False if un-ignored."""
        if not self.pg:
            return False
        await self.ensure(guild_id)
        existing = await self.pg.fetchrow(
            """SELECT id FROM guild_starboard_ignores
               WHERE guild_id = $1 AND target_type = $2 AND target_id = $3""",
            int(guild_id),
            target_type,
            int(target_id),
        )
        if existing:
            await self.pg.execute(
                """DELETE FROM guild_starboard_ignores
                   WHERE guild_id = $1 AND target_type = $2 AND target_id = $3""",
                int(guild_id),
                target_type,
                int(target_id),
            )
            return False
        await self.pg.execute(
            """INSERT INTO guild_starboard_ignores (guild_id, target_type, target_id)
               VALUES ($1, $2, $3)""",
            int(guild_id),
            target_type,
            int(target_id),
        )
        return True

    async def get_starboard_ignores(self, guild_id: str) -> list[dict]:
        """Get all ignored entities (channel, role, member) for starboard."""
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """SELECT target_type, target_id FROM guild_starboard_ignores
               WHERE guild_id = $1 ORDER BY id ASC""",
            int(guild_id),
        )
        return [dict(r) for r in rows]

    async def is_starboard_ignored(
        self, guild_id: str, channel_id: int = None, user_id: int = None, role_ids: list[int] = None
    ) -> bool:
        """Check if a channel, user, or any of the user's roles are ignored by starboard."""
        if not self.pg:
            return False

        role_ids_int = [int(r) for r in role_ids] if role_ids else []
        channel_id_int = int(channel_id) if channel_id else None
        user_id_int = int(user_id) if user_id else None

        row = await self.pg.fetchval(
            """SELECT 1 FROM guild_starboard_ignores
               WHERE guild_id = $1 AND (
                   ($2::bigint IS NOT NULL AND target_type = 'channel' AND target_id = $2)
                   OR ($3::bigint IS NOT NULL AND target_type IN ('member', 'user') AND target_id = $3)
                   OR (cardinality($4::bigint[]) > 0 AND target_type = 'role' AND target_id = ANY($4::bigint[]))
               )
               LIMIT 1""",
            int(guild_id),
            channel_id_int,
            user_id_int,
            role_ids_int,
        )
        return row is not None

    # =========================================================================
    # Clownboard
    # =========================================================================

    async def get_clownboard_config(self, guild_id: str) -> dict | None:
        """Get clownboard full config with Redis caching."""
        if not guild_id:
            return None
        cache_key = f"clownboard:{guild_id}"
        if self.bot.redis and self.bot.redis.enabled:
            try:
                cached = await self.bot.redis.get(cache_key)
                if isinstance(cached, dict):
                    return None if cached.get("_exists") is False else cached
            except Exception:
                log.exception("get_clownboard_config failed")
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "SELECT channel_id, threshold, emoji FROM guild_clownboard WHERE guild_id = $1",
            int(guild_id),
        )
        if not row:
            if self.bot.redis and self.bot.redis.enabled:
                try:
                    await self.bot.redis.set(cache_key, {"_exists": False}, ttl=600)
                except Exception:
                    log.exception("get_clownboard_config failed")
            return None
        data = dict(row)
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.set(cache_key, data, ttl=600)
            except Exception:
                log.exception("get_clownboard_config failed")
        return data

    async def get_clownboard_channel(self, guild_id: str) -> int | None:
        """Get clownboard channel ID."""
        cfg = await self.get_clownboard_config(guild_id)
        return cfg.get("channel_id") if cfg else None

    async def set_clownboard_channel(self, guild_id: str, channel_id: int = None) -> bool:
        """Set or disable clownboard channel."""
        if not self.pg:
            return False
        await self.ensure(guild_id)

        if channel_id is None:
            # Disable clownboard
            await self.pg.execute("DELETE FROM guild_clownboard WHERE guild_id = $1", int(guild_id))
            if self.bot.redis and self.bot.redis.enabled:
                try:
                    await self.bot.redis.delete(f"clownboard:{guild_id}")
                except Exception:
                    log.exception("set_clownboard_channel failed")
            return True

        # Enable/update clownboard - ensure row exists first
        await self.pg.execute(
            """INSERT INTO guild_clownboard (guild_id, channel_id, threshold, emoji)
               VALUES ($1, $2, 5, '🤡')
               ON CONFLICT (guild_id) DO UPDATE SET channel_id = $2""",
            int(guild_id),
            int(channel_id),
        )
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"clownboard:{guild_id}")
            except Exception:
                log.exception("set_clownboard_channel failed")
        return True

    async def get_clownboard_threshold(self, guild_id: str) -> int:
        """Get clownboard reaction threshold."""
        cfg = await self.get_clownboard_config(guild_id)
        if cfg and cfg.get("threshold") is not None:
            return cfg["threshold"]
        return 5

    async def set_clownboard_threshold(self, guild_id: str, threshold: int) -> bool:
        """Set clownboard reaction threshold."""
        if not self.pg:
            return False
        await self.ensure(guild_id)
        # Check if row exists
        exists = await self.pg.fetchval("SELECT 1 FROM guild_clownboard WHERE guild_id = $1", int(guild_id))
        if exists:
            # Update existing row
            await self.pg.execute(
                "UPDATE guild_clownboard SET threshold = $2 WHERE guild_id = $1", int(guild_id), threshold
            )
            if self.bot.redis and self.bot.redis.enabled:
                try:
                    await self.bot.redis.delete(f"clownboard:{guild_id}")
                except Exception:
                    log.exception("set_clownboard_threshold failed")
        else:
            # Can't set threshold without channel being set first
            return False
        return True

    async def get_clownboard_emoji(self, guild_id: str) -> str:
        """Get clownboard emoji."""
        cfg = await self.get_clownboard_config(guild_id)
        if cfg and cfg.get("emoji"):
            return cfg["emoji"]
        return "🤡"

    async def set_clownboard_emoji(self, guild_id: str, emoji: str) -> bool:
        """Set clownboard emoji."""
        if not self.pg:
            return False
        await self.ensure(guild_id)
        # Check if row exists
        exists = await self.pg.fetchval("SELECT 1 FROM guild_clownboard WHERE guild_id = $1", int(guild_id))
        if exists:
            # Update existing row
            await self.pg.execute("UPDATE guild_clownboard SET emoji = $2 WHERE guild_id = $1", int(guild_id), emoji)
            if self.bot.redis and self.bot.redis.enabled:
                try:
                    await self.bot.redis.delete(f"clownboard:{guild_id}")
                except Exception:
                    log.exception("set_clownboard_emoji failed")
        else:
            # Can't set emoji without channel being set first
            return False
        return True

    # =========================================================================
    # Tags (custom command responses)
    # =========================================================================

    # =========================================================================
    # Ticket System v2 - Comprehensive Ticket Management
    # =========================================================================

    # -------------------------------------------------------------------------
    # Ticket Config (Server-wide settings)
    # -------------------------------------------------------------------------

    async def get_ticket_config(self, guild_id: str) -> dict | None:
        """Get server-wide ticket configuration."""
        if not self.pg:
            return None
        row = await self.pg.fetchrow("SELECT * FROM ticket_config WHERE guild_id = $1", int(guild_id))
        return dict(row) if row else None

    async def ensure_ticket_config(self, guild_id: str) -> dict:
        """Ensure ticket config exists and return it."""
        if not self.pg:
            return {}
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO ticket_config (guild_id)
               VALUES ($1)
               ON CONFLICT (guild_id) DO NOTHING""",
            int(guild_id),
        )
        return await self.get_ticket_config(guild_id) or {}

    async def update_ticket_config(self, guild_id: str, **kwargs) -> bool:
        """Update ticket config fields."""
        if not self.pg or not kwargs:
            return False
        await self.ensure_ticket_config(guild_id)

        cols = await checked_columns(self.pg, "ticket_config", kwargs, protected=("guild_id",))
        sets = []
        params = [int(guild_id)]
        for i, (col, value) in enumerate(zip(cols, kwargs.values(), strict=True), 2):
            sets.append(f"{col} = ${i}")
            params.append(value)

        await self.pg.execute(f"UPDATE ticket_config SET {', '.join(sets)} WHERE guild_id = $1", *params)
        return True

    # -------------------------------------------------------------------------
    # Ticket Panels
    # -------------------------------------------------------------------------

    async def get_ticket_panels(self, guild_id: str) -> list[dict]:
        """Get all ticket panels for a guild."""
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT * FROM ticket_panels WHERE guild_id = $1 ORDER BY created_at", int(guild_id))
        return [dict(r) for r in rows]

    async def get_ticket_panel(self, panel_id: int) -> dict | None:
        """Get a ticket panel by ID."""
        if not self.pg:
            return None
        row = await self.pg.fetchrow("SELECT * FROM ticket_panels WHERE id = $1", panel_id)
        return dict(row) if row else None

    async def get_ticket_panel_by_name(self, guild_id: str, name: str) -> dict | None:
        """Get a ticket panel by name."""
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "SELECT * FROM ticket_panels WHERE guild_id = $1 AND LOWER(name) = LOWER($2)", int(guild_id), name
        )
        return dict(row) if row else None

    async def create_ticket_panel(self, guild_id: str, name: str, mode: str = "button") -> int | None:
        """Create a new ticket panel. Returns panel ID."""
        if not self.pg:
            return None
        await self.ensure(guild_id)

        # Check limit (15 panels per server)
        count = await self.pg.fetchval("SELECT COUNT(*) FROM ticket_panels WHERE guild_id = $1", int(guild_id))
        if count >= 15:
            return None

        row = await self.pg.fetchrow(
            """INSERT INTO ticket_panels (guild_id, name, mode)
               VALUES ($1, $2, $3)
               RETURNING id""",
            int(guild_id),
            name,
            mode,
        )
        return row["id"] if row else None

    async def update_ticket_panel(self, panel_id: int, **kwargs) -> bool:
        """Update a ticket panel."""
        if not self.pg or not kwargs:
            return False

        cols = await checked_columns(self.pg, "ticket_panels", kwargs, protected=("id", "guild_id"))
        sets = []
        params = [panel_id]
        for i, (col, value) in enumerate(zip(cols, kwargs.values(), strict=True), 2):
            sets.append(f"{col} = ${i}")
            params.append(value)

        result = await self.pg.execute(f"UPDATE ticket_panels SET {', '.join(sets)} WHERE id = $1", *params)
        return result != "UPDATE 0"

    async def delete_ticket_panel(self, panel_id: int) -> bool:
        """Delete a ticket panel and its options."""
        if not self.pg:
            return False
        result = await self.pg.execute("DELETE FROM ticket_panels WHERE id = $1", panel_id)
        return result != "DELETE 0"

    async def increment_guild_ticket_case_id(self, guild_id: str) -> int:
        """Increment and return the next guild-wide ticket case ID."""
        if not self.pg:
            return 1
        await self.ensure_ticket_config(guild_id)
        row = await self.pg.fetchrow(
            """UPDATE ticket_config
               SET next_case_id = next_case_id + 1
               WHERE guild_id = $1
               RETURNING next_case_id - 1 AS case_id""",
            int(guild_id),
        )
        return row["case_id"] if row else 1

    # -------------------------------------------------------------------------
    # Ticket Options
    # -------------------------------------------------------------------------

    async def get_ticket_options(self, panel_id: int, active_only: bool = False) -> list[dict]:
        """Get all options for a panel."""
        if not self.pg:
            return []

        query = "SELECT * FROM ticket_options WHERE panel_id = $1"
        if active_only:
            query += " AND active = TRUE"
        query += " ORDER BY position, created_at"

        rows = await self.pg.fetch(query, panel_id)
        return [dict(r) for r in rows]

    async def get_ticket_option(self, option_id: int) -> dict | None:
        """Get a ticket option by ID."""
        if not self.pg:
            return None
        row = await self.pg.fetchrow("SELECT * FROM ticket_options WHERE id = $1", option_id)
        return dict(row) if row else None

    async def count_active_options(self, panel_id: int) -> int:
        """Count active options for a panel."""
        if not self.pg:
            return 0
        return (
            await self.pg.fetchval(
                "SELECT COUNT(*) FROM ticket_options WHERE panel_id = $1 AND active = TRUE", panel_id
            )
            or 0
        )

    async def count_guild_active_options(self, guild_id: str) -> int:
        """Count total active options across all panels in a guild."""
        if not self.pg:
            return 0
        return (
            await self.pg.fetchval(
                "SELECT COUNT(*) FROM ticket_options WHERE guild_id = $1 AND active = TRUE", int(guild_id)
            )
            or 0
        )

    async def create_ticket_option(self, panel_id: int, guild_id: str, label: str, **kwargs) -> int | None:
        """Create a new ticket option. Returns option ID."""
        if not self.pg:
            return None

        # bleed's limits: 10 active per panel, 150 active per server
        active_count = await self.count_active_options(panel_id)
        if active_count >= 10:
            return None

        guild_active = await self.count_guild_active_options(guild_id)
        if guild_active >= 150:
            return None

        # Get next position
        position = await self.pg.fetchval(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM ticket_options WHERE panel_id = $1", panel_id
        )

        # Default claim button to gray unless caller overrides
        kwargs.setdefault("claim_button_style", "secondary")

        # Build insert
        columns = ["panel_id", "guild_id", "label", "position"]
        values = [panel_id, int(guild_id), label, position]
        placeholders = ["$1", "$2", "$3", "$4"]

        extra = await checked_columns(
            self.pg, "ticket_options", kwargs, protected=("id", "panel_id", "guild_id", "label", "position")
        )
        for i, (col, value) in enumerate(zip(extra, kwargs.values(), strict=True), 5):
            columns.append(col)
            values.append(value)
            placeholders.append(f"${i}")

        row = await self.pg.fetchrow(
            f"""INSERT INTO ticket_options ({", ".join(columns)})
                VALUES ({", ".join(placeholders)})
                RETURNING id""",
            *values,
        )
        return row["id"] if row else None

    async def update_ticket_option(self, option_id: int, **kwargs) -> bool:
        """Update a ticket option."""
        if not self.pg or not kwargs:
            return False

        cols = await checked_columns(self.pg, "ticket_options", kwargs, protected=("id", "guild_id"))
        sets = []
        params = [option_id]
        for i, (col, value) in enumerate(zip(cols, kwargs.values(), strict=True), 2):
            sets.append(f"{col} = ${i}")
            params.append(value)

        result = await self.pg.execute(f"UPDATE ticket_options SET {', '.join(sets)} WHERE id = $1", *params)
        return result != "UPDATE 0"

    async def swap_ticket_option_modes(self, panel_id: int) -> None:
        """A panel changed mode: its saved options for the other mode become the active ones."""
        if self.pg:
            await self.pg.execute("UPDATE ticket_options SET active = NOT active WHERE panel_id = $1", panel_id)

    async def delete_ticket_option(self, option_id: int) -> bool:
        """Delete a ticket option."""
        if not self.pg:
            return False
        result = await self.pg.execute("DELETE FROM ticket_options WHERE id = $1", option_id)
        return result != "DELETE 0"

    # -------------------------------------------------------------------------
    # Ticket Forms
    # -------------------------------------------------------------------------

    async def get_ticket_forms(self, guild_id: str) -> list[dict]:
        """Get all forms for a guild."""
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT * FROM ticket_forms WHERE guild_id = $1 ORDER BY created_at", int(guild_id))
        return [dict(r) for r in rows]

    async def get_ticket_form(self, form_id: int) -> dict | None:
        """Get a form by ID."""
        if not self.pg:
            return None
        row = await self.pg.fetchrow("SELECT * FROM ticket_forms WHERE id = $1", form_id)
        return dict(row) if row else None

    async def get_ticket_form_by_name(self, guild_id: str, name: str) -> dict | None:
        """Get a form by name."""
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "SELECT * FROM ticket_forms WHERE guild_id = $1 AND LOWER(name) = LOWER($2)", int(guild_id), name
        )
        return dict(row) if row else None

    async def create_ticket_form(self, guild_id: str, name: str, title: str) -> int | None:
        """Create a new form. Returns form ID."""
        if not self.pg:
            return None
        await self.ensure(guild_id)

        # Check limit (25 forms per server)
        count = await self.pg.fetchval("SELECT COUNT(*) FROM ticket_forms WHERE guild_id = $1", int(guild_id))
        if count >= 25:
            return None

        row = await self.pg.fetchrow(
            """INSERT INTO ticket_forms (guild_id, name, title)
               VALUES ($1, $2, $3)
               RETURNING id""",
            int(guild_id),
            name,
            title,
        )
        return row["id"] if row else None

    async def update_ticket_form(self, form_id: int, **kwargs) -> bool:
        """Update a form."""
        if not self.pg or not kwargs:
            return False

        cols = await checked_columns(self.pg, "ticket_forms", kwargs, protected=("id", "guild_id"))
        sets = []
        params = [form_id]
        for i, (col, value) in enumerate(zip(cols, kwargs.values(), strict=True), 2):
            sets.append(f"{col} = ${i}")
            params.append(value)

        result = await self.pg.execute(f"UPDATE ticket_forms SET {', '.join(sets)} WHERE id = $1", *params)
        return result != "UPDATE 0"

    async def delete_ticket_form(self, form_id: int) -> bool:
        """Delete a form and its fields."""
        if not self.pg:
            return False
        # Clear form_id from any options using this form
        await self.pg.execute("UPDATE ticket_options SET form_id = NULL WHERE form_id = $1", form_id)
        result = await self.pg.execute("DELETE FROM ticket_forms WHERE id = $1", form_id)
        return result != "DELETE 0"

    async def get_options_using_form(self, form_id: int) -> list[dict]:
        """Get ticket options linked to a form, with panel names."""
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """
            SELECT o.*, p.name AS panel_name
            FROM ticket_options o
            LEFT JOIN ticket_panels p ON p.id = o.panel_id
            WHERE o.form_id = $1
            ORDER BY p.name, o.position
            """,
            form_id,
        )
        return [dict(r) for r in rows]

    # -------------------------------------------------------------------------
    # Form Fields
    # -------------------------------------------------------------------------

    async def get_form_fields(self, form_id: int) -> list[dict]:
        """Get all fields for a form."""
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT * FROM ticket_form_fields WHERE form_id = $1 ORDER BY position", form_id)
        return [_with_json(r, settings={}) for r in rows]

    async def get_form_field(self, field_id: int) -> dict | None:
        """Get a form field by ID."""
        if not self.pg:
            return None
        row = await self.pg.fetchrow("SELECT * FROM ticket_form_fields WHERE id = $1", field_id)
        return _with_json(row, settings={})

    async def create_form_field(
        self, form_id: int, field_key: str, label: str, field_type: str, **kwargs
    ) -> int | None:
        """Create a new form field. Returns field ID."""
        if not self.pg:
            return None

        # Check limit (5 fields per form)
        count = await self.pg.fetchval("SELECT COUNT(*) FROM ticket_form_fields WHERE form_id = $1", form_id)
        if count >= 5:
            return None

        # Get next position
        position = await self.pg.fetchval(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM ticket_form_fields WHERE form_id = $1", form_id
        )

        settings = kwargs.pop("settings", {})

        row = await self.pg.fetchrow(
            """INSERT INTO ticket_form_fields (form_id, field_key, label, field_type, position, settings)
               VALUES ($1, $2, $3, $4, $5, $6)
               RETURNING id""",
            form_id,
            field_key,
            label,
            field_type,
            position,
            settings or {},
        )
        return row["id"] if row else None

    async def update_form_field(self, field_id: int, **kwargs) -> bool:
        """Update a form field."""
        if not self.pg or not kwargs:
            return False

        cols = await checked_columns(self.pg, "ticket_form_fields", kwargs, protected=("id", "form_id"))
        sets = []
        params = [field_id]
        for i, (col, value) in enumerate(zip(cols, kwargs.values(), strict=True), 2):
            sets.append(f"{col} = ${i}")
            params.append(value)

        result = await self.pg.execute(f"UPDATE ticket_form_fields SET {', '.join(sets)} WHERE id = $1", *params)
        return result != "UPDATE 0"

    async def delete_form_field(self, field_id: int) -> bool:
        """Delete a form field."""
        if not self.pg:
            return False
        result = await self.pg.execute("DELETE FROM ticket_form_fields WHERE id = $1", field_id)
        return result != "DELETE 0"

    # -------------------------------------------------------------------------
    # Tickets
    # -------------------------------------------------------------------------

    async def get_ticket(self, ticket_id: int) -> dict | None:
        """Get a ticket by ID."""
        if not self.pg:
            return None
        row = await self.pg.fetchrow("SELECT * FROM tickets WHERE id = $1", ticket_id)
        return _with_json(row, form_data=None, form_meta=None)

    async def get_ticket_by_case(self, guild_id: str, case_id: int) -> dict | None:
        """Get a ticket by its case number in a server."""
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "SELECT * FROM tickets WHERE guild_id = $1 AND case_id = $2", int(guild_id), case_id
        )
        return _with_json(row, form_data=None, form_meta=None)

    async def get_ticket_by_channel(self, channel_id: int) -> dict | None:
        """Get a ticket by channel ID."""
        if not channel_id:
            return None
        cid = int(channel_id)
        if self.bot.redis and self.bot.redis.enabled:
            try:
                cached = await self.bot.redis.get(f"ticket:channel:{cid}")
                if isinstance(cached, dict):
                    if not cached.get("is_ticket", True):
                        return None
                    for key in (
                        "opened_at",
                        "claimed_at",
                        "migrated_at",
                        "closed_at",
                        "reopened_at",
                        "deleted_at",
                        "last_author_message_at",
                        "last_inactivity_notice_at",
                        "auto_delete_at",
                        "last_remind_at",
                        "remind_close_at",
                        "created_at",
                    ):
                        val = cached.get(key)
                        if isinstance(val, str):
                            try:
                                cached[key] = datetime.fromisoformat(val)
                            except (ValueError, TypeError):
                                pass
                    return cached
            except Exception:
                log.exception("get_ticket_by_channel failed")

        if not self.pg:
            return None
        row = await self.pg.fetchrow("SELECT * FROM tickets WHERE channel_id = $1", cid)
        if not row:
            if self.bot.redis and self.bot.redis.enabled:
                try:
                    await self.bot.redis.set(f"ticket:channel:{cid}", {"is_ticket": False}, ttl=600)
                except Exception:
                    log.exception("get_ticket_by_channel failed")
            return None

        result = _with_json(row, form_data=None, form_meta=None)
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.set(f"ticket:channel:{cid}", result, ttl=600)
            except Exception:
                log.exception("get_ticket_by_channel failed")
        return result

    async def get_user_open_tickets(self, guild_id: str, user_id: str, panel_id: int = None) -> list[dict]:
        """Get all open tickets for a user, optionally filtered by panel."""
        if not self.pg:
            return []

        query = """SELECT * FROM tickets
                   WHERE guild_id = $1 AND creator_id = $2 AND status = 'open'"""
        params = [int(guild_id), int(user_id)]

        if panel_id:
            query += " AND panel_id = $3"
            params.append(panel_id)

        query += " ORDER BY opened_at DESC"
        rows = await self.pg.fetch(query, *params)
        return [dict(r) for r in rows]

    async def get_guild_tickets(self, guild_id: str, status: str = None, limit: int = 100) -> list[dict]:
        """Get tickets for a guild, optionally filtered by status."""
        if not self.pg:
            return []

        query = "SELECT * FROM tickets WHERE guild_id = $1"
        params = [int(guild_id)]

        if status:
            query += " AND status = $2"
            params.append(status)

        query += f" ORDER BY opened_at DESC LIMIT {limit}"
        rows = await self.pg.fetch(query, *params)
        return [dict(r) for r in rows]

    async def create_ticket(
        self,
        guild_id: str,
        panel_id: int,
        option_id: int,
        case_id: int,
        channel_id: int,
        creator_id: int,
        form_data: dict = None,
        form_meta: dict = None,
    ) -> int | None:
        """Create a new ticket. Returns ticket ID. ``form_meta`` is the submitted form's snapshot."""
        if not self.pg:
            return None

        # Pass a dict for JSONB (asyncpg codec). Avoid double-encoding via dumps.
        payload = form_data if form_data else None
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except Exception:
                payload = {"raw": payload}
        row = await self.pg.fetchrow(
            """INSERT INTO tickets (guild_id, panel_id, option_id, case_id, channel_id, creator_id, form_data,
                                    form_meta, last_author_message_at)
               VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8::jsonb, NOW())
               RETURNING id""",
            int(guild_id),
            panel_id,
            option_id,
            case_id,
            channel_id,
            creator_id,
            payload,
            form_meta or None,
        )
        if row and self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"ticket:channel:{int(channel_id)}")
            except Exception:
                log.exception("create_ticket failed")
        return row["id"] if row else None

    async def update_ticket(self, ticket_id: int, **kwargs) -> bool:
        """Update a ticket."""
        if not self.pg or not kwargs:
            return False

        cols = await checked_columns(self.pg, "tickets", kwargs, protected=("id", "guild_id"))
        sets = []
        params = [ticket_id]
        for i, (col, value) in enumerate(zip(cols, kwargs.values(), strict=True), 2):
            sets.append(f"{col} = ${i}")
            params.append(value)

        row = await self.pg.fetchrow(
            f"UPDATE tickets SET {', '.join(sets)} WHERE id = $1 RETURNING channel_id", *params
        )
        await self._drop_ticket_cache(row)
        return row is not None

    async def _drop_ticket_cache(self, row) -> None:
        """Forget the cached ticket for the channel in ``row`` (an UPDATE ... RETURNING channel_id)."""
        if row and row["channel_id"] and self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"ticket:channel:{int(row['channel_id'])}")
            except Exception:
                log.exception("ticket cache delete failed")

    async def claim_ticket(self, ticket_id: int, claimer_id: int, reason: str = None) -> bool:
        """Claim a ticket."""
        if not self.pg:
            return False
        row = await self.pg.fetchrow(
            """UPDATE tickets
               SET claimer_id = $2, claimed_at = NOW(), claim_reason = $3
               WHERE id = $1
               RETURNING channel_id""",
            ticket_id,
            claimer_id,
            reason,
        )
        if row and row["channel_id"] and self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"ticket:channel:{int(row['channel_id'])}")
            except Exception:
                log.exception("claim_ticket failed")
        return row is not None

    async def unclaim_ticket(self, ticket_id: int) -> bool:
        """Unclaim a ticket."""
        if not self.pg:
            return False
        row = await self.pg.fetchrow(
            """UPDATE tickets
               SET claimer_id = NULL, claimed_at = NULL, claim_reason = NULL
               WHERE id = $1
               RETURNING channel_id""",
            ticket_id,
        )
        if row and row["channel_id"] and self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"ticket:channel:{int(row['channel_id'])}")
            except Exception:
                log.exception("unclaim_ticket failed")
        return row is not None

    async def close_ticket(
        self, ticket_id: int, closer_id: int, reason: str = None, auto: bool = False, auto_delete_at=None
    ) -> bool:
        """Close a ticket."""
        if not self.pg:
            return False
        row = await self.pg.fetchrow(
            """UPDATE tickets
               SET status = 'closed', closer_id = $2, closed_at = NOW(),
                   close_reason = $3, closed_automatically = $4, auto_delete_at = $5,
                   remind_close_at = NULL, reminder_staff_id = NULL,
                   close_request_reason = NULL, close_request_message_id = NULL
               WHERE id = $1
               RETURNING channel_id""",
            ticket_id,
            closer_id,
            reason,
            auto,
            auto_delete_at,
        )
        if row and row["channel_id"] and self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"ticket:channel:{int(row['channel_id'])}")
            except Exception:
                log.exception("close_ticket failed")
        return row is not None

    async def reopen_ticket(self, ticket_id: int, reopener_id: int, reason: str = None) -> bool:
        """Reopen a closed ticket."""
        if not self.pg:
            return False
        row = await self.pg.fetchrow(
            """UPDATE tickets
               SET status = 'open', reopener_id = $2, reopened_at = NOW(),
                   reopen_reason = $3, closer_id = NULL, closed_at = NULL,
                   close_reason = NULL, closed_automatically = FALSE, auto_delete_at = NULL,
                   remind_close_at = NULL, reminder_staff_id = NULL
               WHERE id = $1
               RETURNING channel_id""",
            ticket_id,
            reopener_id,
            reason,
        )
        if row and row["channel_id"] and self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"ticket:channel:{int(row['channel_id'])}")
            except Exception:
                log.exception("reopen_ticket failed")
        return row is not None

    async def delete_ticket(self, ticket_id: int, deleter_id: int, reason: str = None) -> bool:
        """Mark a ticket as deleted."""
        if not self.pg:
            return False
        # The channel may wait out a Delete Delay, so forget its cached ticket now
        row = await self.pg.fetchrow(
            """UPDATE tickets t
               SET status = 'deleted', deleter_id = $2, deleted_at = NOW(),
                   delete_reason = $3, channel_id = NULL
               FROM (SELECT id, channel_id FROM tickets WHERE id = $1) prev
               WHERE t.id = prev.id
               RETURNING prev.channel_id""",
            ticket_id,
            deleter_id,
            reason,
        )
        await self._drop_ticket_cache(row)
        return row is not None

    async def move_ticket(self, ticket_id: int, new_option_id: int, reason: str = None) -> bool:
        """Move a ticket to another option."""
        if not self.pg:
            return False

        # Get new option's panel
        option = await self.get_ticket_option(new_option_id)
        if not option:
            return False

        row = await self.pg.fetchrow(
            """UPDATE tickets
               SET option_id = $2, panel_id = $3, migrated_at = NOW(), migrate_reason = $4
               WHERE id = $1
               RETURNING channel_id""",
            ticket_id,
            new_option_id,
            option["panel_id"],
            reason,
        )
        await self._drop_ticket_cache(row)
        return row is not None

    async def update_ticket_activity(self, ticket_id: int) -> bool:
        """Update the last author message timestamp."""
        if not self.pg:
            return False
        result = await self.pg.execute("UPDATE tickets SET last_author_message_at = NOW() WHERE id = $1", ticket_id)
        return result != "UPDATE 0"

    # -------------------------------------------------------------------------
    # Ticket Reminders (staff nudge + auto-close deadline)
    # -------------------------------------------------------------------------

    async def set_close_request(self, ticket_id: int, staff_id: int, closes_at, reason: str | None) -> bool:
        """Record a close request (/ticket closerequest); ``closes_at`` None waits for an answer."""
        if not self.pg:
            return False
        row = await self.pg.fetchrow(
            """UPDATE tickets
               SET remind_count = COALESCE(remind_count, 0) + 1,
                   last_remind_at = NOW(),
                   remind_close_at = $2,
                   reminder_staff_id = $3,
                   close_request_reason = $4,
                   close_request_message_id = NULL
               WHERE id = $1
               RETURNING channel_id""",
            ticket_id,
            closes_at,
            staff_id,
            reason,
        )
        await self._drop_ticket_cache(row)
        return row is not None

    async def clear_ticket_reminder(self, ticket_id: int) -> bool:
        """Stop a close request's timer (the creator replied); its buttons keep working."""
        if not self.pg:
            return False
        row = await self.pg.fetchrow(
            """UPDATE tickets
               SET remind_close_at = NULL
               WHERE id = $1 AND remind_close_at IS NOT NULL
               RETURNING channel_id""",
            ticket_id,
        )
        await self._drop_ticket_cache(row)
        return row is not None

    async def end_close_request(self, ticket_id: int) -> bool:
        """End a close request (Keep Open)."""
        return await self.update_ticket(
            ticket_id,
            remind_close_at=None,
            reminder_staff_id=None,
            close_request_reason=None,
            close_request_message_id=None,
        )

    async def get_tickets_pending_remind_close(self, skip=()) -> list[dict]:
        """Open tickets whose close request ran out of time (``skip``: ticket ids to leave out)."""
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """SELECT * FROM tickets
               WHERE status = 'open'
                 AND remind_close_at IS NOT NULL
                 AND remind_close_at < NOW()
                 AND id <> ALL($1::int[])
               LIMIT 25""",
            list(skip),
        )
        return [dict(r) for r in rows]

    async def get_quiet_tickets(self, timer: str, skip=()) -> list[dict]:
        """Open tickets whose creator went quiet past the option's ``timer``: 'inactivity' or 'autoclose'.

        Quiet means no message from the creator since the ticket opened or reopened. An inactivity
        reminder is sent once per quiet spell. With the timer's Do Once (bleed) it counts from the
        opening only, so replies and reopens don't restart it.
        """
        if not self.pg:
            return []
        once = "o.inactivity_once" if timer == "inactivity" else "o.autoclose_once"
        last_active = (
            f"CASE WHEN {once} THEN t.opened_at ELSE GREATEST(t.opened_at, t.reopened_at, t.last_author_message_at) END"
        )
        if timer == "inactivity":
            where = f"""o.inactivity_enabled AND o.inactivity_time > 0
                 AND {last_active} < NOW() - make_interval(secs => o.inactivity_time)
                 AND (t.last_inactivity_notice_at IS NULL OR t.last_inactivity_notice_at < {last_active})"""
        else:
            where = f"""o.autoclose_enabled AND o.auto_close_after > 0
                 AND {last_active} < NOW() - make_interval(secs => o.auto_close_after)"""
        rows = await self.pg.fetch(
            f"""SELECT t.* FROM tickets t JOIN ticket_options o ON o.id = t.option_id
               WHERE t.status = 'open' AND t.channel_id IS NOT NULL AND t.id <> ALL($1::int[]) AND {where}
               LIMIT 25""",
            list(skip),
        )
        return [dict(r) for r in rows]

    async def get_tickets_due_auto_delete(self, skip=()) -> list[dict]:
        """Closed tickets whose Auto-Delete timer ran out."""
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """SELECT * FROM tickets
               WHERE status = 'closed' AND auto_delete_at IS NOT NULL AND auto_delete_at < NOW()
                 AND id <> ALL($1::int[])
               LIMIT 25""",
            list(skip),
        )
        return [dict(r) for r in rows]

    # -------------------------------------------------------------------------
    # Ticket Messages (for transcripts)
    # -------------------------------------------------------------------------

    async def log_ticket_message(
        self,
        ticket_id: int,
        message_id: int,
        author_id: int,
        author_name: str,
        author_avatar: str = None,
        content: str = None,
        attachments: list = None,
        embeds: list = None,
    ) -> bool:
        """Log a message for ticket transcript."""
        if not self.pg:
            return False
        await self.pg.execute(
            """INSERT INTO ticket_messages
               (ticket_id, message_id, author_id, author_name, author_avatar, content, attachments, embeds)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8)""",
            ticket_id,
            message_id,
            author_id,
            author_name,
            author_avatar,
            content,
            attachments or [],
            embeds or [],
        )
        return True

    async def get_ticket_messages(self, ticket_id: int) -> list[dict]:
        """Get all messages for a ticket transcript."""
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            "SELECT * FROM ticket_messages WHERE ticket_id = $1 ORDER BY created_at ASC", ticket_id
        )
        return [_with_json(r, attachments=[], embeds=[]) for r in rows]

    async def delete_ticket_messages(self, ticket_id: int) -> bool:
        """Delete all transcript messages for a ticket."""
        if not self.pg:
            return False
        result = await self.pg.execute("DELETE FROM ticket_messages WHERE ticket_id = $1", ticket_id)
        return result != "DELETE 0"

    # -------------------------------------------------------------------------
    # Ticket Transcripts
    # -------------------------------------------------------------------------

    async def create_transcript(
        self, ticket_id: int, guild_id: str, case_id: int, url: str = None, expires_at=None
    ) -> int | None:
        """Create or update a transcript record."""
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            """INSERT INTO ticket_transcripts (ticket_id, guild_id, case_id, url, expires_at)
               VALUES ($1, $2, $3, $4, $5)
               ON CONFLICT (ticket_id) DO UPDATE SET url = $4, expires_at = $5, created_at = NOW()
               RETURNING id""",
            ticket_id,
            int(guild_id),
            case_id,
            url,
            expires_at,
        )
        return row["id"] if row else None

    async def get_transcript(self, ticket_id: int) -> dict | None:
        """A ticket's saved transcript record (``url`` links the message carrying the file)."""
        if not self.pg:
            return None
        row = await self.pg.fetchrow("SELECT * FROM ticket_transcripts WHERE ticket_id = $1", ticket_id)
        return dict(row) if row else None

    # -------------------------------------------------------------------------
    # Ticket notes and claim profiles
    # -------------------------------------------------------------------------

    async def get_ticket_notes(self, ticket_id: int) -> list[dict]:
        """A ticket's staff notes, newest first."""
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            "SELECT * FROM ticket_notes WHERE ticket_id = $1 ORDER BY created_at DESC, id DESC", ticket_id
        )
        return [dict(r) for r in rows]

    async def add_ticket_note(self, ticket_id: int, author_id: int, content: str) -> int | None:
        """Add a note; None when the ticket already has 50."""
        if not self.pg:
            return None
        return await self.pg.fetchval(
            """INSERT INTO ticket_notes (ticket_id, author_id, content)
               SELECT $1, $2, $3 WHERE (SELECT COUNT(*) FROM ticket_notes WHERE ticket_id = $1) < 50
               RETURNING id""",
            ticket_id,
            author_id,
            content,
        )

    async def remove_ticket_note(self, ticket_id: int, note_id: int) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute("DELETE FROM ticket_notes WHERE id = $1 AND ticket_id = $2", note_id, ticket_id)
        return result != "DELETE 0"

    async def get_noted_tickets(self, guild_id: str, creator_id: int, limit: int = 25) -> list[dict]:
        """The member's tickets that have notes, the newest note first (``note_count`` added)."""
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """SELECT t.*, n.note_count FROM tickets t
               JOIN (SELECT ticket_id, COUNT(*) AS note_count, MAX(created_at) AS newest
                     FROM ticket_notes GROUP BY ticket_id) n ON n.ticket_id = t.id
               WHERE t.guild_id = $1 AND t.creator_id = $2
               ORDER BY n.newest DESC LIMIT $3""",
            int(guild_id),
            creator_id,
            limit,
        )
        return [_with_json(r, form_data=None, form_meta=None) for r in rows]

    async def get_ticket_profile(self, guild_id: str, user_id: int) -> dict | None:
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "SELECT * FROM ticket_profiles WHERE guild_id = $1 AND user_id = $2", int(guild_id), user_id
        )
        return dict(row) if row else None

    async def get_ticket_profiles(self, guild_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            "SELECT * FROM ticket_profiles WHERE guild_id = $1 ORDER BY updated_at DESC", int(guild_id)
        )
        return [dict(r) for r in rows]

    async def set_ticket_profile(self, guild_id: str, user_id: int, **values) -> None:
        """Save profile fields (None clears one). A profile with every field blank is removed."""
        if not self.pg or not values:
            return
        await self.ensure(guild_id)
        cols = await checked_columns(self.pg, "ticket_profiles", values, protected=("guild_id", "user_id"))
        names = ", ".join(cols)
        params = ", ".join(f"${i}" for i in range(3, len(cols) + 3))
        updates = ", ".join(f"{col} = EXCLUDED.{col}" for col in cols)
        await self.pg.execute(
            f"""INSERT INTO ticket_profiles (guild_id, user_id, {names}) VALUES ($1, $2, {params})
                ON CONFLICT (guild_id, user_id) DO UPDATE SET {updates}, updated_at = NOW()""",
            int(guild_id),
            user_id,
            *values.values(),
        )
        await self.pg.execute(
            """DELETE FROM ticket_profiles WHERE guild_id = $1 AND user_id = $2 AND claim_category_id IS NULL
               AND claim_rename_template IS NULL AND claim_message IS NULL""",
            int(guild_id),
            user_id,
        )

    # -------------------------------------------------------------------------
    # Ticket Access (allow/deny)
    # -------------------------------------------------------------------------

    async def get_ticket_access(self, ticket_id: int) -> list[dict]:
        """Get all access entries for a ticket."""
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT * FROM ticket_access WHERE ticket_id = $1", ticket_id)
        return [dict(r) for r in rows]

    async def add_ticket_access(self, ticket_id: int, target_id: int, target_type: str, granted_by: int) -> bool:
        """Add access for a user/role to a ticket."""
        if not self.pg:
            return False
        await self.pg.execute(
            """INSERT INTO ticket_access (ticket_id, target_id, target_type, granted_by)
               VALUES ($1, $2, $3, $4)
               ON CONFLICT (ticket_id, target_id, target_type) DO NOTHING""",
            ticket_id,
            target_id,
            target_type,
            granted_by,
        )
        return True

    async def remove_ticket_access(self, ticket_id: int, target_id: int, target_type: str) -> bool:
        """Remove access for a user/role from a ticket."""
        if not self.pg:
            return False
        result = await self.pg.execute(
            """DELETE FROM ticket_access
               WHERE ticket_id = $1 AND target_id = $2 AND target_type = $3""",
            ticket_id,
            target_id,
            target_type,
        )
        return result != "DELETE 0"

    # -------------------------------------------------------------------------
    # Ticket Blacklist
    # -------------------------------------------------------------------------

    async def get_ticket_blacklist(self, guild_id: str) -> list[dict]:
        """Get all blacklist entries for a guild."""
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT * FROM ticket_blacklist WHERE guild_id = $1", int(guild_id))
        return [dict(r) for r in rows]

    async def is_ticket_blacklisted(self, guild_id: str, user_id: int, role_ids: list = None) -> bool:
        """Check if a user or any of their roles is blacklisted."""
        if not self.pg:
            return False

        # Check user
        row = await self.pg.fetchrow(
            """SELECT 1 FROM ticket_blacklist
               WHERE guild_id = $1 AND target_id = $2 AND target_type = 'user'""",
            int(guild_id),
            user_id,
        )
        if row:
            return True

        # Check roles
        if role_ids:
            row = await self.pg.fetchrow(
                """SELECT 1 FROM ticket_blacklist
                   WHERE guild_id = $1 AND target_id = ANY($2) AND target_type = 'role'""",
                int(guild_id),
                role_ids,
            )
            if row:
                return True

        return False

    async def add_ticket_blacklist(self, guild_id: str, target_id: int, target_type: str, added_by: int) -> bool:
        """Add a user/role to the blacklist."""
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO ticket_blacklist (guild_id, target_id, target_type, added_by)
               VALUES ($1, $2, $3, $4)
               ON CONFLICT (guild_id, target_id, target_type) DO NOTHING""",
            int(guild_id),
            target_id,
            target_type,
            added_by,
        )
        return True

    async def remove_ticket_blacklist(self, guild_id: str, target_id: int, target_type: str) -> bool:
        """Remove a user/role from the blacklist."""
        if not self.pg:
            return False
        result = await self.pg.execute(
            """DELETE FROM ticket_blacklist
               WHERE guild_id = $1 AND target_id = $2 AND target_type = $3""",
            int(guild_id),
            target_id,
            target_type,
        )
        return result != "DELETE 0"

    async def toggle_ticket_blacklist(self, guild_id: str, target_id: int, target_type: str, added_by: int) -> bool:
        """Toggle blacklist status. Returns True if added, False if removed."""
        if not self.pg:
            return False

        # Check if exists
        row = await self.pg.fetchrow(
            """SELECT 1 FROM ticket_blacklist
               WHERE guild_id = $1 AND target_id = $2 AND target_type = $3""",
            int(guild_id),
            target_id,
            target_type,
        )

        if row:
            await self.remove_ticket_blacklist(guild_id, target_id, target_type)
            return False
        else:
            await self.add_ticket_blacklist(guild_id, target_id, target_type, added_by)
            return True

    # -------------------------------------------------------------------------
    # Ticket Trainee Overrides
    # -------------------------------------------------------------------------

    async def get_ticket_trainee_overrides(self, ticket_id: int) -> list[dict]:
        """List trainee permission overrides for a ticket."""
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            "SELECT * FROM ticket_trainee_overrides WHERE ticket_id = $1 ORDER BY granted_at",
            ticket_id,
        )
        return [dict(r) for r in rows]

    async def upsert_ticket_trainee_override(
        self,
        ticket_id: int,
        target_id: int,
        target_type: str,
        granted_by: int,
        can_speak: bool = True,
        can_claim: bool = True,
        can_close: bool = True,
    ) -> bool:
        """Grant/update trainee overrides for a user or role on a ticket."""
        if not self.pg:
            return False
        await self.pg.execute(
            """INSERT INTO ticket_trainee_overrides
               (ticket_id, target_id, target_type, can_speak, can_claim, can_close, granted_by)
               VALUES ($1, $2, $3, $4, $5, $6, $7)
               ON CONFLICT (ticket_id, target_id, target_type) DO UPDATE SET
                   can_speak = EXCLUDED.can_speak,
                   can_claim = EXCLUDED.can_claim,
                   can_close = EXCLUDED.can_close,
                   granted_by = EXCLUDED.granted_by,
                   granted_at = NOW()""",
            ticket_id,
            target_id,
            target_type,
            can_speak,
            can_claim,
            can_close,
            granted_by,
        )
        return True

    async def remove_ticket_trainee_override(self, ticket_id: int, target_id: int, target_type: str) -> bool:
        """Revoke trainee overrides for a user or role on a ticket."""
        if not self.pg:
            return False
        result = await self.pg.execute(
            """DELETE FROM ticket_trainee_overrides
               WHERE ticket_id = $1 AND target_id = $2 AND target_type = $3""",
            ticket_id,
            target_id,
            target_type,
        )
        return result != "DELETE 0"

    async def get_ticket_option_by_label(self, guild_id: str, label: str) -> dict | None:
        """Find a ticket option by label within a guild (case-insensitive)."""
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            """SELECT * FROM ticket_options
               WHERE guild_id = $1 AND LOWER(label) = LOWER($2)
               ORDER BY active DESC, id
               LIMIT 1""",
            int(guild_id),
            label,
        )
        return dict(row) if row else None

    # -------------------------------------------------------------------------
    # Ticket Stats
    # -------------------------------------------------------------------------

    async def get_ticket_stats(self, guild_id: str, since=None) -> dict:
        """Ticket counts. With ``since``, each counts what happened from then: opened (``total``),
        closed, deleted. ``open`` is the tickets open now. A deleted ticket that was closed counts
        as closed (bleed)."""
        if not self.pg:
            return {}
        row = await self.pg.fetchrow(
            """SELECT COUNT(*) FILTER (WHERE $2::timestamptz IS NULL OR opened_at >= $2) AS total,
                      COUNT(*) FILTER (WHERE status = 'open') AS open,
                      COUNT(*) FILTER (WHERE status IN ('closed', 'deleted') AND closed_at IS NOT NULL
                                       AND ($2::timestamptz IS NULL OR closed_at >= $2)) AS closed,
                      COUNT(*) FILTER (WHERE status = 'deleted'
                                       AND ($2::timestamptz IS NULL OR deleted_at >= $2)) AS deleted
               FROM tickets WHERE guild_id = $1""",
            int(guild_id),
            since,
        )
        return dict(row)

    async def get_staff_ticket_stats(self, guild_id: str, user_id: int, since=None) -> dict:
        """A staff member's workload: tickets claimed and closed (since ``since``) and claimed ones open now."""
        if not self.pg:
            return {}
        row = await self.pg.fetchrow(
            """SELECT COUNT(*) FILTER (WHERE claimer_id = $2
                                       AND ($3::timestamptz IS NULL OR claimed_at >= $3)) AS claimed,
                      COUNT(*) FILTER (WHERE closer_id = $2
                                       AND ($3::timestamptz IS NULL OR closed_at >= $3)) AS closed,
                      COUNT(*) FILTER (WHERE claimer_id = $2 AND status = 'open') AS handling
               FROM tickets WHERE guild_id = $1""",
            int(guild_id),
            user_id,
            since,
        )
        return dict(row)

    # =========================================================================
    # Bump Reminder Methods
    # =========================================================================

    async def get_bump_reminder(self, guild_id: str) -> dict | None:
        """Get bump reminder configuration for a guild."""
        if not self.pg:
            return None
        row = await self.pg.fetchrow("SELECT * FROM guild_bump_reminder WHERE guild_id = $1", int(guild_id))
        return dict(row) if row else None

    async def set_bump_reminder_enabled(self, guild_id: str, enabled: bool) -> bool:
        """Enable or disable bump reminder system."""
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_bump_reminder (guild_id, enabled)
               VALUES ($1, $2)
               ON CONFLICT (guild_id)
               DO UPDATE SET enabled = $2""",
            int(guild_id),
            enabled,
        )
        return True

    async def set_bump_reminder_channel(self, guild_id: str, channel_id: int) -> bool:
        """Set bump reminder channel."""
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_bump_reminder (guild_id, channel_id, enabled)
               VALUES ($1, $2, true)
               ON CONFLICT (guild_id)
               DO UPDATE SET channel_id = $2, enabled = true""",
            int(guild_id),
            int(channel_id),
        )
        return True

    async def set_bump_reminder_thankyou(
        self, guild_id: str, message: str = None, allow_mentions: bool = False
    ) -> bool:
        """Set bump reminder thank you message."""
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_bump_reminder (guild_id, thankyou_message, thankyou_allow_mentions)
               VALUES ($1, $2, $3)
               ON CONFLICT (guild_id)
               DO UPDATE SET thankyou_message = $2, thankyou_allow_mentions = $3""",
            int(guild_id),
            message,
            allow_mentions,
        )
        return True

    async def set_bump_reminder_message(self, guild_id: str, message: str = None, allow_mentions: bool = False) -> bool:
        """Set bump reminder reminder message."""
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_bump_reminder (guild_id, reminder_message, reminder_allow_mentions)
               VALUES ($1, $2, $3)
               ON CONFLICT (guild_id)
               DO UPDATE SET reminder_message = $2, reminder_allow_mentions = $3""",
            int(guild_id),
            message,
            allow_mentions,
        )
        return True

    async def update_bump_reminder_last_bump(self, guild_id: str, user_id: str, timestamp: datetime) -> bool:
        """Update last bump information."""
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_bump_reminder (guild_id, last_bumper_id, last_bump_time)
               VALUES ($1, $2, $3)
               ON CONFLICT (guild_id)
               DO UPDATE SET last_bumper_id = $2, last_bump_time = $3""",
            int(guild_id),
            int(user_id),
            timestamp,
        )
        return True

    # =========================================================================
    # Chat Revive Methods
    # =========================================================================

    # =========================================================================
    # Invoke messages (custom mod responses / DMs)
    # =========================================================================

    async def get_invoke(self, guild_id: str, action: str, message_type: str) -> str | None:
        """Get a custom invoke message for an action (message or dm)."""
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            """SELECT content FROM guild_invokes
               WHERE guild_id = $1 AND action = $2 AND message_type = $3""",
            int(guild_id),
            action,
            message_type,
        )
        return row["content"] if row else None

    async def set_invoke(self, guild_id: str, action: str, message_type: str, content: str) -> bool:
        """Set a custom invoke message for an action."""
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_invokes (guild_id, action, message_type, content)
               VALUES ($1, $2, $3, $4)
               ON CONFLICT (guild_id, action, message_type)
               DO UPDATE SET content = $4""",
            int(guild_id),
            action,
            message_type,
            content,
        )
        return True

    async def remove_invoke(self, guild_id: str, action: str, message_type: str) -> bool:
        """Remove a custom invoke message, restoring the default."""
        if not self.pg:
            return False
        result = await self.pg.execute(
            """DELETE FROM guild_invokes
               WHERE guild_id = $1 AND action = $2 AND message_type = $3""",
            int(guild_id),
            action,
            message_type,
        )
        return result != "DELETE 0"

    # =========================================================================
    # Social notifications
    # =========================================================================

    async def get_social_notifications(self, guild_id: str = None, platform: str = None) -> list[dict]:
        if not self.pg:
            return []
        if guild_id and platform:
            rows = await self.pg.fetch(
                """SELECT * FROM guild_social_notifications
                   WHERE guild_id = $1 AND platform = $2
                   ORDER BY id""",
                int(guild_id),
                platform,
            )
        elif guild_id:
            rows = await self.pg.fetch(
                """SELECT * FROM guild_social_notifications
                   WHERE guild_id = $1 ORDER BY platform, id""",
                int(guild_id),
            )
        elif platform:
            rows = await self.pg.fetch(
                """SELECT * FROM guild_social_notifications
                   WHERE platform = $1 ORDER BY id""",
                platform,
            )
        else:
            rows = await self.pg.fetch("SELECT * FROM guild_social_notifications ORDER BY id")
        return [_with_json(row, options={}) for row in rows]

    async def remove_social_notification_by_id(self, notification_id: int) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM guild_social_notifications WHERE id = $1",
            int(notification_id),
        )
        return result != "DELETE 0"

    async def remove_social_notifications_for_guild(self, guild_id: str) -> int:
        """Delete all social notification subscriptions for a guild. Returns rows removed."""
        if not self.pg:
            return 0
        result = await self.pg.execute(
            "DELETE FROM guild_social_notifications WHERE guild_id = $1",
            int(guild_id),
        )
        try:
            return int(str(result).split()[-1])
        except (ValueError, IndexError):
            return 0

    # =========================================================================
    # Vanity (for bloob-vanity bot)
    # =========================================================================

    # =========================================================================
    # Birthday System
    # =========================================================================

    async def get_birthday_config(self, guild_id: str) -> dict | None:
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "SELECT * FROM guild_birthday WHERE guild_id = $1",
            int(guild_id),
        )
        return dict(row) if row else None

    async def set_birthday_enabled(self, guild_id: str, enabled: bool) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_birthday (guild_id, enabled)
               VALUES ($1, $2)
               ON CONFLICT (guild_id)
               DO UPDATE SET enabled = $2""",
            int(guild_id),
            enabled,
        )
        return True

    async def set_birthday_role(self, guild_id: str, role_id: int | None) -> bool:
        """Set the birthday role, or clear it with None."""
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_birthday (guild_id, role_id)
               VALUES ($1, $2)
               ON CONFLICT (guild_id)
               DO UPDATE SET role_id = $2""",
            int(guild_id),
            int(role_id) if role_id else None,
        )
        return True

    async def set_birthday_channel(self, guild_id: str, channel_id: int | None) -> bool:
        """Set the birthday channel, or clear it with None."""
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_birthday (guild_id, channel_id)
               VALUES ($1, $2)
               ON CONFLICT (guild_id)
               DO UPDATE SET channel_id = $2""",
            int(guild_id),
            int(channel_id) if channel_id else None,
        )
        return True

    async def set_birthday_message(self, guild_id: str, message: str = None, allow_mentions: bool = False) -> bool:
        if not self.pg:
            return False
        await self.ensure(guild_id)
        await self.pg.execute(
            """INSERT INTO guild_birthday (guild_id, message, allow_mentions)
               VALUES ($1, $2, $3)
               ON CONFLICT (guild_id)
               DO UPDATE SET message = $2, allow_mentions = $3""",
            int(guild_id),
            message,
            allow_mentions,
        )
        return True

    async def get_enabled_birthday_guilds(self) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT * FROM guild_birthday WHERE enabled = true")
        return [dict(r) for r in rows]

    async def try_log_birthday_dm(self, user_id: str, celebrated_on) -> bool:
        """Return True if this is the first DM log for user on this date."""
        if not self.pg:
            return False
        result = await self.pg.execute(
            """INSERT INTO birthday_dm_log (user_id, celebrated_on)
               VALUES ($1, $2)
               ON CONFLICT (user_id, celebrated_on) DO NOTHING""",
            int(user_id),
            celebrated_on,
        )
        return result == "INSERT 0 1"

    async def try_log_birthday_guild(self, guild_id: str, user_id: str, celebrated_on) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            """INSERT INTO birthday_guild_log (guild_id, user_id, celebrated_on)
               VALUES ($1, $2, $3)
               ON CONFLICT (guild_id, user_id, celebrated_on) DO NOTHING""",
            int(guild_id),
            int(user_id),
            celebrated_on,
        )
        return result == "INSERT 0 1"

    async def add_birthday_role_grant(self, guild_id: str, user_id: str, role_id: int, expires_at: datetime) -> bool:
        if not self.pg:
            return False
        await self.pg.execute(
            """INSERT INTO birthday_role_grants (guild_id, user_id, role_id, expires_at)
               VALUES ($1, $2, $3, $4)""",
            int(guild_id),
            int(user_id),
            int(role_id),
            expires_at,
        )
        return True

    async def get_expired_birthday_roles(self) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT * FROM birthday_role_grants WHERE expires_at <= NOW()")
        return [dict(r) for r in rows]

    async def get_birthday_role_grant(self, guild_id: str, grant_id: int) -> dict | None:
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "SELECT * FROM birthday_role_grants WHERE id = $1 AND guild_id = $2",
            int(grant_id),
            int(guild_id),
        )
        return dict(row) if row else None

    async def remove_birthday_role_grant(self, grant_id: int) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM birthday_role_grants WHERE id = $1",
            int(grant_id),
        )
        return result != "DELETE 0"

    # =========================================================================
    # Reply Templates and Clicks
    # =========================================================================

    async def save_reply_template(self, template_id: str, options: list[str]) -> None:
        """Store a reply template in PostgreSQL and Redis."""
        if not options:
            return
        tid = str(template_id)
        opts = [str(o) for o in options]

        if self.redis and self.redis.enabled:
            await self.redis.set(f"reply:template:{tid}", opts, ttl=86400 * 30)

        if self.pg:
            await self.pg.execute(
                """INSERT INTO reply_templates (id, options)
                   VALUES ($1, $2::jsonb)
                   ON CONFLICT (id) DO NOTHING""",
                tid,
                opts,
            )

    async def get_reply_template(self, template_id: str) -> list[str]:
        """Fetch reply options for a template, checking Redis first."""
        import json

        tid = str(template_id)
        if self.redis and self.redis.enabled:
            cached = await self.redis.get(f"reply:template:{tid}")
            if cached is not None and isinstance(cached, list):
                return [str(item) for item in cached]

        if not self.pg:
            return []

        row = await self.pg.fetchrow(
            "SELECT options FROM reply_templates WHERE id = $1",
            tid,
        )
        if not row:
            return []

        raw_options = row["options"]
        if isinstance(raw_options, str):
            try:
                options = json.loads(raw_options)
            except Exception:
                options = []
        elif isinstance(raw_options, list):
            options = raw_options
        else:
            options = []

        opts = [str(o) for o in options]
        if self.redis and self.redis.enabled and opts:
            await self.redis.set(f"reply:template:{tid}", opts, ttl=86400 * 30)

        return opts

    async def claim_reply_click(self, message_id: int, user_id: int) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            """INSERT INTO reply_clicks (message_id, user_id) VALUES ($1, $2)
               ON CONFLICT (message_id, user_id) DO NOTHING""",
            int(message_id),
            int(user_id),
        )
        return result != "INSERT 0 0"

    async def release_reply_click(self, message_id: int, user_id: int) -> None:
        if not self.pg:
            return
        await self.pg.execute(
            "DELETE FROM reply_clicks WHERE message_id = $1 AND user_id = $2",
            int(message_id),
            int(user_id),
        )

    async def prune_reply_clicks(self, older_than_seconds: int) -> int:
        if not self.pg:
            return 0
        result = await self.pg.execute(
            """DELETE FROM reply_clicks
               WHERE clicked_at < NOW() - ($1 || ' seconds')::interval""",
            str(int(older_than_seconds)),
        )
        return int(result.rsplit(" ", 1)[-1])

    async def get_markov_messages(self, guild_id: int, limit: int = 500) -> list[str]:
        """Fetch recent cleaned messages for a guild to construct Markov model."""
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """SELECT content FROM guild_markov_corpus 
               WHERE guild_id = $1 
               ORDER BY id DESC 
               LIMIT $2""",
            int(guild_id),
            limit,
            guild_id=guild_id,
        )
        return [row["content"] for row in rows]

    async def get_markov_config(self, guild_id: int) -> dict:
        """Get the Markov chatter config for a guild."""
        default = {
            "guild_id": int(guild_id),
            "channel_id": None,
            "enabled": False,
            "cooldown_seconds": 1200,
            "reply_enabled": True,
            "reply_chance": 0.30,
            "last_message_at": None,
        }
        if not self.pg:
            return default
        row = await self.pg.fetchrow(
            """SELECT guild_id, channel_id, enabled, cooldown_seconds, reply_enabled, reply_chance, last_message_at
               FROM guild_markov_config WHERE guild_id = $1""",
            int(guild_id),
            guild_id=guild_id,
        )
        if not row:
            return default
        data = dict(row)
        data["reply_chance"] = float(data.get("reply_chance") if data.get("reply_chance") is not None else 0.30)
        return data

    async def set_markov_config(
        self,
        guild_id: int,
        channel_id: int | None = None,
        enabled: bool | None = None,
        cooldown_seconds: int | None = None,
        reply_enabled: bool | None = None,
        reply_chance: float | None = None,
        last_message_at: datetime | None = None,
    ) -> dict:
        """Update or insert Markov chatter configuration for a guild."""
        if not self.pg:
            return {}
        existing = await self.get_markov_config(guild_id)
        new_channel_id = channel_id if channel_id is not None else existing.get("channel_id")
        new_enabled = enabled if enabled is not None else existing.get("enabled", False)
        new_cooldown = cooldown_seconds if cooldown_seconds is not None else existing.get("cooldown_seconds", 1200)
        new_reply_enabled = reply_enabled if reply_enabled is not None else existing.get("reply_enabled", True)
        new_reply_chance = reply_chance if reply_chance is not None else existing.get("reply_chance", 0.30)
        new_last_msg = last_message_at if last_message_at is not None else existing.get("last_message_at")

        await self.pg.execute(
            """INSERT INTO guild_markov_config (guild_id, channel_id, enabled, cooldown_seconds, reply_enabled, reply_chance, last_message_at, updated_at)
               VALUES ($1, $2, $3, $4, $5, $6, $7, NOW())
               ON CONFLICT (guild_id) DO UPDATE SET
                   channel_id = EXCLUDED.channel_id,
                   enabled = EXCLUDED.enabled,
                   cooldown_seconds = EXCLUDED.cooldown_seconds,
                   reply_enabled = EXCLUDED.reply_enabled,
                   reply_chance = EXCLUDED.reply_chance,
                   last_message_at = EXCLUDED.last_message_at,
                   updated_at = NOW()""",
            int(guild_id),
            new_channel_id,
            new_enabled,
            new_cooldown,
            new_reply_enabled,
            new_reply_chance,
            new_last_msg,
            guild_id=guild_id,
        )
        return {
            "guild_id": int(guild_id),
            "channel_id": new_channel_id,
            "enabled": new_enabled,
            "cooldown_seconds": new_cooldown,
            "reply_enabled": new_reply_enabled,
            "reply_chance": new_reply_chance,
            "last_message_at": new_last_msg,
        }

    async def get_markov_filters(self, guild_id: int) -> list[str]:
        """Fetch list of blacklisted Markov filter words for a guild."""
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            "SELECT word FROM guild_markov_filters WHERE guild_id = $1 ORDER BY word ASC",
            int(guild_id),
            guild_id=guild_id,
        )
        return [r["word"] for r in rows]
