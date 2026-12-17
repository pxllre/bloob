"""
PostgreSQL User Model v2 - Per-member state & progression.

All user operations use normalized tables. The users table only stores
scalar fields (prefix, birthday, timezone). Economy is excluded.
"""

import logging
from datetime import date, datetime

from database.models._sql import checked_columns

log = logging.getLogger(__name__)


class UserModel:
    """PostgreSQL user data operations."""

    def __init__(self, bot):
        self.bot = bot

    @property
    def pg(self):
        return self.bot.pg

    # =========================================================================
    # Core User Operations
    # =========================================================================

    @staticmethod
    def _deserialize_user(data: dict) -> dict:
        """Deserialize cached user fields from Redis (convert ISO date strings back to objects)."""
        bday = data.get("birthday")
        if isinstance(bday, str):
            try:
                data["birthday"] = date.fromisoformat(bday[:10])
            except (ValueError, TypeError):
                data["birthday"] = None
        elif isinstance(bday, datetime):
            data["birthday"] = bday.date()

        for dt_field in ("created_at", "updated_at", "lastfm_synced_at"):
            val = data.get(dt_field)
            if isinstance(val, str):
                try:
                    data[dt_field] = datetime.fromisoformat(val)
                except (ValueError, TypeError):
                    pass
        return data

    async def get(self, user_id: str) -> dict | None:
        if not self.pg:
            return None
        uid = str(user_id)
        if self.bot.redis and self.bot.redis.enabled:
            try:
                cached = await self.bot.redis.get(f"user:{uid}")
                if isinstance(cached, dict):
                    if not cached.get("_exists", True):
                        return None
                    return self._deserialize_user(cached)
            except Exception:
                log.exception("get failed")

        row = await self.pg.fetchrow("SELECT * FROM users WHERE user_id = $1", int(uid))
        data = dict(row) if row else None
        if self.bot.redis and self.bot.redis.enabled:
            try:
                cache_payload = data if data is not None else {"_exists": False}
                await self.bot.redis.set(f"user:{uid}", cache_payload, ttl=1800)
            except Exception:
                log.exception("get failed")
        return data

    async def create(self, user_id: str) -> dict:
        if not self.pg:
            return {}
        uid = int(user_id)
        # Ensure system_users row exists first (FK requirement)
        await self.pg.execute(
            "INSERT INTO system_users (user_id) VALUES ($1) ON CONFLICT (user_id) DO UPDATE SET last_seen = NOW()",
            uid,
        )
        await self.pg.execute(
            "INSERT INTO users (user_id) VALUES ($1) ON CONFLICT (user_id) DO NOTHING",
            uid,
        )
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"user:{uid}")
            except Exception:
                log.exception("create failed")
        return await self.get(user_id)

    async def ensure(self, user_id: str) -> dict:
        user = await self.get(user_id)
        if not user:
            user = await self.create(user_id)
        return user

    # =========================================================================
    # Website OAuth verifications (bloob.lol /verify + /dashboard-verify)
    # =========================================================================

    async def record_verification(
        self,
        user_id: str,
        *,
        username: str | None = None,
        global_name: str | None = None,
        email: str | None = None,
        email_verified: bool | None = None,
        avatar: str | None = None,
        locale: str | None = None,
        flow: str | None = None,
        role_id=None,
        scopes: str | None = None,
    ) -> dict:
        """Persist a completed website OAuth verification.

        Called by the internal API when a user finishes the flow on the site.
        Upserts into user_verifications and mirrors the email onto users.email.
        """
        if not self.pg:
            return {}

        uid = int(user_id)
        role = int(role_id) if role_id not in (None, "") else None
        is_dashboard = flow == "dashboard"

        # Ensure the FK parents exist before writing child rows.
        await self.ensure(user_id)

        # Mirror the captured email onto the canonical users table.
        if email:
            await self.pg.execute(
                "UPDATE users SET email = $1, updated_at = NOW() WHERE user_id = $2",
                email,
                uid,
            )

        # Upsert the verification record. Flags accumulate: a dashboard
        # verification implies a normal verification too, and neither flag is
        # ever cleared by a subsequent verify-only run.
        row = await self.pg.fetchrow(
            """
            INSERT INTO user_verifications (
                user_id, username, global_name, email, email_verified,
                avatar, locale, verified, dashboard_access,
                last_flow, last_role_id, last_scopes,
                verify_count, first_verified_at, last_verified_at
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, TRUE, $8, $9, $10, $11, 1, NOW(), NOW())
            ON CONFLICT (user_id) DO UPDATE SET
                username         = COALESCE(EXCLUDED.username, user_verifications.username),
                global_name      = COALESCE(EXCLUDED.global_name, user_verifications.global_name),
                email            = COALESCE(EXCLUDED.email, user_verifications.email),
                email_verified   = COALESCE(EXCLUDED.email_verified, user_verifications.email_verified),
                avatar           = COALESCE(EXCLUDED.avatar, user_verifications.avatar),
                locale           = COALESCE(EXCLUDED.locale, user_verifications.locale),
                verified         = TRUE,
                dashboard_access = user_verifications.dashboard_access OR EXCLUDED.dashboard_access,
                last_flow        = EXCLUDED.last_flow,
                last_role_id     = EXCLUDED.last_role_id,
                last_scopes      = EXCLUDED.last_scopes,
                verify_count     = user_verifications.verify_count + 1,
                last_verified_at = NOW()
            RETURNING *
            """,
            uid,
            username,
            global_name,
            email,
            email_verified,
            avatar,
            locale,
            is_dashboard,
            flow,
            role,
            scopes,
        )
        return dict(row) if row else {}

    # Valid columns for the users table (prevents SQL injection via kwargs keys)
    USER_COLUMNS = frozenset(
        {
            "email",
            "prefix",
            "self_prefix",
            "birthday",
            "timezone",
            "lastfm",
            "lastfm_cc",
            "lastfm_mode",
            "lastfm_color",
            "lastfm_reactions",
            "lastfm_session",
            "lastfm_synced_at",
            "lastfm_synced_plays",
            "spotify",
            "blacktea",
            "tts_voice",
        }
    )

    async def update(self, user_id: str, **kwargs) -> bool:
        if not self.pg or not kwargs:
            return False
        # Filter out invalid column names to prevent SQL injection
        safe_kwargs = {k: v for k, v in kwargs.items() if k in self.USER_COLUMNS}
        if not safe_kwargs:
            return False
        await self.ensure(user_id)
        set_parts = []
        values = []
        for i, (key, value) in enumerate(safe_kwargs.items(), 1):
            set_parts.append(f'"{key}" = ${i}')
            values.append(value)
        values.append(int(user_id))
        result = await self.pg.execute(
            f"UPDATE users SET {', '.join(set_parts)}, updated_at = NOW() WHERE user_id = ${len(values)}",
            *values,
        )
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"user:{user_id}")
                if "self_prefix" in safe_kwargs:
                    await self.bot.redis.delete(f"self_prefix:{user_id}")
            except Exception:
                log.exception("update failed")
        return result != "UPDATE 0"

    async def delete(self, user_id: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute("DELETE FROM users WHERE user_id = $1", int(user_id))
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"user:{user_id}")
                await self.bot.redis.delete(f"self_prefix:{user_id}")
            except Exception:
                log.exception("delete failed")
        return result != "DELETE 0"

    async def get_birthdays(self, user_ids: list) -> dict:
        if not self.pg or not user_ids:
            return {}
        int_ids = [int(uid) for uid in user_ids]
        rows = await self.pg.fetch(
            "SELECT user_id, birthday FROM users WHERE user_id = ANY($1) AND birthday IS NOT NULL",
            int_ids,
        )
        return {str(r["user_id"]): r["birthday"] for r in rows}

    async def get_all_birthdays(self) -> list:
        """Return all users with a birthday set."""
        if not self.pg:
            return []
        rows = await self.pg.fetch("SELECT user_id, birthday, timezone FROM users WHERE birthday IS NOT NULL")
        return [dict(r) for r in rows]

    # =========================================================================
    # Last.fm library sync bookkeeping
    # =========================================================================

    # =========================================================================
    # Last.fm custom "now playing" commands (per guild)
    # =========================================================================

    # =========================================================================
    # Last.fm submitted album artwork
    # =========================================================================

    # =========================================================================
    # Level Data (Redis-first with PostgreSQL persistence)
    # =========================================================================

    async def get_xp(self, user_id: str, guild_id: str) -> int:
        """Get user XP from Redis (fast) or PostgreSQL (fallback)."""
        # Try Redis first
        if self.bot.redis and self.bot.redis.enabled:
            xp = await self.bot.redis.get(f"xp:{guild_id}:{user_id}")
            if xp is not None:
                return int(xp)

        # Fallback to PostgreSQL
        if not self.pg:
            return 0
        xp = await self.pg.fetchval(
            "SELECT xp FROM user_level_data WHERE user_id = $1 AND guild_id = $2",
            int(user_id),
            int(guild_id),
        )

        # Cache in Redis for next time
        if xp and self.bot.redis and self.bot.redis.enabled:
            await self.bot.redis.set(f"xp:{guild_id}:{user_id}", xp, ttl=3600)

        return xp or 0

    async def set_xp(self, user_id: str, guild_id: str, xp: int) -> bool:
        """Set user XP in Redis and PostgreSQL."""
        # Update Redis immediately
        if self.bot.redis and self.bot.redis.enabled:
            await self.bot.redis.set(f"xp:{guild_id}:{user_id}", xp, ttl=3600)
            # Update in sorted set for leaderboard
            await self.bot.redis.update_user_xp(guild_id, user_id, xp)

        # Update PostgreSQL
        if not self.pg:
            return False
        await self.ensure(user_id)
        await self.pg.execute(
            """INSERT INTO user_level_data (user_id, guild_id, xp, last_xp_at)
               VALUES ($1, $2, $3, NOW())
               ON CONFLICT (user_id, guild_id) DO UPDATE SET xp = EXCLUDED.xp, last_xp_at = NOW()""",
            int(user_id),
            int(guild_id),
            xp,
        )
        return True

    async def add_xp(self, user_id: str, guild_id: str, amount: int) -> int:
        """Add XP to user in Redis (instant) and queue for PostgreSQL sync."""
        if not self.pg:
            return -1

        # Update Redis immediately for fast reads
        new_xp = amount
        if self.bot.redis and self.bot.redis.enabled:
            # Increment in Redis
            key = f"xp:{guild_id}:{user_id}"
            current = await self.bot.redis.get(key)
            if current is not None:
                new_xp = int(current) + amount
            else:
                # Get from DB first
                db_xp = await self.pg.fetchval(
                    "SELECT xp FROM user_level_data WHERE user_id = $1 AND guild_id = $2",
                    int(user_id),
                    int(guild_id),
                )
                new_xp = (db_xp or 0) + amount

            # Update Redis
            await self.bot.redis.set(key, new_xp, ttl=3600)

            # Update sorted set for leaderboard
            await self.bot.redis.update_user_xp(guild_id, user_id, new_xp)

        # Update PostgreSQL
        await self.ensure(user_id)
        row = await self.pg.fetchrow(
            """INSERT INTO user_level_data (user_id, guild_id, xp, last_xp_at)
               VALUES ($1, $2, $3, NOW())
               ON CONFLICT (user_id, guild_id) DO UPDATE SET
                   xp = user_level_data.xp + $3, last_xp_at = NOW()
               RETURNING xp""",
            int(user_id),
            int(guild_id),
            amount,
        )
        return row["xp"] if row else new_xp

    async def get_leaderboard(self, guild_id: str, limit: int = 250) -> list[dict]:
        """Get leaderboard from Redis (instant) or PostgreSQL (fallback)."""
        # Try Redis first (O(log N) sorted set query)
        if self.bot.redis and self.bot.redis.enabled:
            leaderboard = await self.bot.redis.get_leaderboard(guild_id, limit)
            if leaderboard:
                return leaderboard

        # Fallback to PostgreSQL
        if not self.pg:
            return []

        # Optimized query with proper index usage
        rows = await self.pg.fetch(
            """SELECT user_id, xp 
               FROM user_level_data 
               WHERE guild_id = $1 AND xp > 0 
               ORDER BY xp DESC 
               LIMIT $2""",
            int(guild_id),
            limit,
        )

        leaderboard = [{"user_id": str(r["user_id"]), "xp": r["xp"]} for r in rows]

        # Cache in Redis for next time
        if leaderboard and self.bot.redis and self.bot.redis.enabled:
            await self.bot.redis.set_leaderboard(guild_id, leaderboard, ttl=300)

        return leaderboard

    async def get_user_rank(self, user_id: str, guild_id: str) -> int | None:
        if not self.pg:
            return None
        rank = await self.pg.fetchval(
            """SELECT rank FROM (
                SELECT user_id, RANK() OVER (ORDER BY xp DESC) as rank
                FROM user_level_data WHERE guild_id = $1 AND xp > 0
            ) ranked WHERE user_id = $2""",
            int(guild_id),
            int(user_id),
        )
        return rank

    async def reset_guild_xp(self, guild_id: str) -> int:
        if not self.pg:
            return 0
        result = await self.pg.execute("DELETE FROM user_level_data WHERE guild_id = $1", int(guild_id))
        return int(result.split()[-1])

    # =========================================================================
    # Reminders
    # =========================================================================

    async def get_expired_reminders(self) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """SELECT id, user_id, reminder_text, channel_id, guild_id, message_id
               FROM user_reminders WHERE expires_at <= NOW() ORDER BY expires_at"""
        )
        return [dict(r) for r in rows]

    async def add_reminder(
        self,
        user_id: str,
        reminder_text: str,
        expires_at: datetime,
        channel_id: str = None,
        guild_id: str = None,
        message_id: str = None,
    ) -> int:
        if not self.pg:
            return -1
        await self.ensure(user_id)
        return await self.pg.fetchval(
            """INSERT INTO user_reminders (user_id, reminder_text, expires_at, channel_id, guild_id, message_id)
               VALUES ($1, $2, $3, $4, $5, $6) RETURNING id""",
            int(user_id),
            reminder_text,
            expires_at,
            int(channel_id) if channel_id else None,
            int(guild_id) if guild_id else None,
            int(message_id) if message_id else None,
        )

    async def delete_reminder(self, reminder_id: int) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute("DELETE FROM user_reminders WHERE id = $1", reminder_id)
        return result != "DELETE 0"

    async def get_user_reminders(self, user_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            "SELECT id, reminder_text, expires_at, channel_id, guild_id, message_id FROM user_reminders WHERE user_id = $1 ORDER BY expires_at",
            int(user_id),
        )
        return [dict(r) for r in rows]

    # =========================================================================
    # AFK
    # =========================================================================

    async def set_afk(self, user_id: str, reason: str = None) -> bool:
        if not self.pg:
            return False
        await self.ensure(user_id)
        await self.pg.execute(
            """INSERT INTO user_afk (user_id, enabled, reason, since) VALUES ($1, TRUE, $2, NOW())
               ON CONFLICT (user_id) DO UPDATE SET enabled = TRUE, reason = $2, since = NOW()""",
            int(user_id),
            reason,
        )

        # Invalidate Redis cache
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"afk:{user_id}")
            except Exception as e:
                print(f"Redis AFK cache invalidation failed: {e}")

        return True

    async def clear_afk(self, user_id: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "UPDATE user_afk SET enabled = FALSE, reason = NULL, since = NULL WHERE user_id = $1 AND enabled = TRUE",
            int(user_id),
        )

        # Invalidate Redis cache
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"afk:{user_id}")
            except Exception as e:
                print(f"Redis AFK cache invalidation failed: {e}")

        return result != "UPDATE 0"

    async def get_afk(self, user_id: str) -> dict | None:
        """Get user's AFK status from Redis (fast) or PostgreSQL (fallback)."""
        # Try Redis first
        if self.bot.redis and self.bot.redis.enabled:
            afk = await self.bot.redis.get(f"afk:{user_id}")
            if afk is not None:
                return afk if afk.get("enabled") else None

        # Fallback to PostgreSQL
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "SELECT enabled, reason, since FROM user_afk WHERE user_id = $1 AND enabled = TRUE",
            int(user_id),
        )
        if row:
            afk = {"enabled": row["enabled"], "reason": row["reason"], "since": row["since"]}
        else:
            afk = {"enabled": False}

        # Cache in Redis for 30 minutes
        if self.bot.redis and self.bot.redis.enabled:
            await self.bot.redis.set(f"afk:{user_id}", afk, ttl=1800)

        return afk if afk.get("enabled") else None

    # =========================================================================
    # Aliases
    # =========================================================================

    async def get_aliases(self, user_id: str) -> dict[str, str]:
        """Get user's aliases from Redis (fast) or PostgreSQL (fallback)."""
        # Try Redis first
        if self.bot.redis and self.bot.redis.enabled:
            aliases = await self.bot.redis.get(f"aliases:{user_id}")
            if aliases is not None:
                return aliases

        # Fallback to PostgreSQL
        if not self.pg:
            return {}
        rows = await self.pg.fetch(
            "SELECT alias_name, command_text FROM user_aliases WHERE user_id = $1",
            int(user_id),
        )
        aliases = {r["alias_name"]: r["command_text"] for r in rows}

        # Cache in Redis for 1 hour (aliases don't change often)
        if self.bot.redis and self.bot.redis.enabled:
            await self.bot.redis.set(f"aliases:{user_id}", aliases, ttl=3600)

        return aliases

    async def set_alias(self, user_id: str, alias_name: str, command_text: str) -> bool:
        if not self.pg:
            return False
        await self.ensure(user_id)
        await self.pg.execute(
            """INSERT INTO user_aliases (user_id, alias_name, command_text) VALUES ($1, $2, $3)
               ON CONFLICT (user_id, alias_name) DO UPDATE SET command_text = $3""",
            int(user_id),
            alias_name,
            command_text,
        )

        # Invalidate Redis cache
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"aliases:{user_id}")
            except Exception as e:
                print(f"Redis alias cache invalidation failed: {e}")

        return True

    async def delete_alias(self, user_id: str, alias_name: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM user_aliases WHERE user_id = $1 AND alias_name = $2",
            int(user_id),
            alias_name,
        )

        # Invalidate Redis cache
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"aliases:{user_id}")
            except Exception as e:
                print(f"Redis alias cache invalidation failed: {e}")

        return result != "DELETE 0"

    async def clear_aliases(self, user_id: str) -> int:
        if not self.pg:
            return 0
        result = await self.pg.execute("DELETE FROM user_aliases WHERE user_id = $1", int(user_id))

        # Invalidate Redis cache
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"aliases:{user_id}")
            except Exception as e:
                print(f"Redis alias cache invalidation failed: {e}")

        return int(result.split()[-1])

    # =========================================================================
    # Roleplay Stats
    # =========================================================================

    async def track_roleplay(self, user_id: str, target_id: str, action: str) -> int:
        if not self.pg:
            return 0
        await self.ensure(user_id)
        count = await self.pg.fetchval(
            """INSERT INTO user_roleplay_stats (user_id, target_user_id, action_name, count)
               VALUES ($1, $2, $3, 1)
               ON CONFLICT (user_id, action_name, target_user_id) DO UPDATE SET
                   count = user_roleplay_stats.count + 1
               RETURNING count""",
            int(user_id),
            int(target_id),
            action,
        )
        return count or 0

    async def get_roleplay_count(self, user_id: str, target_id: str, action: str) -> int:
        if not self.pg:
            return 0
        count = await self.pg.fetchval(
            "SELECT count FROM user_roleplay_stats WHERE user_id = $1 AND target_user_id = $2 AND action_name = $3",
            int(user_id),
            int(target_id),
            action,
        )
        return count or 0

    async def get_total_roleplay_count(self, user_id: str, action: str) -> int:
        if not self.pg:
            return 0
        count = await self.pg.fetchval(
            "SELECT SUM(count) FROM user_roleplay_stats WHERE user_id = $1 AND action_name = $2",
            int(user_id),
            action,
        )
        return count or 0

    async def get_roleplay_stats(self, user_id: str) -> dict[str, dict]:
        if not self.pg:
            return {}
        rows = await self.pg.fetch(
            "SELECT action_name, target_user_id, count FROM user_roleplay_stats WHERE user_id = $1",
            int(user_id),
        )
        stats = {}
        for r in rows:
            action = r["action_name"]
            target = str(r["target_user_id"])
            count = r["count"]
            if action not in stats:
                stats[action] = {"count": 0, "targets": {}}
            stats[action]["targets"][target] = count
            stats[action]["count"] += count
        return stats

    # =========================================================================
    # Notes (normalized table - replaces JSONB)
    # =========================================================================

    # =========================================================================
    # Spotlights
    # =========================================================================

    async def add_spotlight(self, user_id: str, guild_id: int, keyword: str) -> bool:
        if not self.pg:
            return False
        await self.ensure(user_id)
        result = await self.pg.execute(
            """INSERT INTO user_spotlights (user_id, guild_id, keyword) VALUES ($1, $2, $3)
               ON CONFLICT (user_id, guild_id, keyword) DO NOTHING""",
            int(user_id),
            guild_id,
            keyword,
        )
        return result != "INSERT 0 0"

    async def remove_spotlight(self, user_id: str, guild_id: int, keyword: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM user_spotlights WHERE user_id = $1 AND guild_id = $2 AND keyword = $3",
            int(user_id),
            guild_id,
            keyword,
        )
        return result != "DELETE 0"

    async def get_user_spotlights(self, user_id: str, guild_id: int) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """SELECT id, keyword, created_at FROM user_spotlights
               WHERE user_id = $1 AND guild_id = $2 ORDER BY keyword""",
            int(user_id),
            guild_id,
        )
        return [dict(r) for r in rows]

    async def reset_spotlights(self, user_id: str, guild_id: int) -> int:
        if not self.pg:
            return 0
        result = await self.pg.execute(
            "DELETE FROM user_spotlights WHERE user_id = $1 AND guild_id = $2",
            int(user_id),
            guild_id,
        )
        return int(result.split()[-1])

    async def get_all_spotlights(self) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            "SELECT user_id, guild_id, keyword FROM user_spotlights",
        )
        return [dict(r) for r in rows]

    async def toggle_spotlight_ignore(
        self,
        user_id: str,
        target_type: str,
        target_id: int,
    ) -> bool:
        """Toggle an ignore entry. Returns True if now ignored, False if removed."""
        if not self.pg:
            return False
        await self.ensure(user_id)
        existing = await self.pg.fetchrow(
            """SELECT id FROM user_spotlight_ignores
               WHERE user_id = $1 AND target_type = $2 AND target_id = $3""",
            int(user_id),
            target_type,
            target_id,
        )
        if existing:
            await self.pg.execute(
                """DELETE FROM user_spotlight_ignores
                   WHERE user_id = $1 AND target_type = $2 AND target_id = $3""",
                int(user_id),
                target_type,
                target_id,
            )
            return False
        await self.pg.execute(
            """INSERT INTO user_spotlight_ignores (user_id, target_type, target_id)
               VALUES ($1, $2, $3)""",
            int(user_id),
            target_type,
            target_id,
        )
        return True

    async def get_spotlight_ignores(self, user_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """SELECT id, target_type, target_id, created_at
               FROM user_spotlight_ignores WHERE user_id = $1
               ORDER BY target_type, target_id""",
            int(user_id),
        )
        return [dict(r) for r in rows]

    # =========================================================================
    # Name History (normalized table - replaces JSONB)
    # =========================================================================

    async def add_name_history(self, user_id: str, old_name: str) -> bool:
        if not self.pg:
            return False
        await self.ensure(user_id)
        await self.pg.execute(
            "INSERT INTO user_name_history (user_id, old_name) VALUES ($1, $2)",
            int(user_id),
            old_name,
        )
        return True

    async def get_name_history(self, user_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            "SELECT old_name, changed_at FROM user_name_history WHERE user_id = $1 ORDER BY changed_at DESC",
            int(user_id),
        )
        return [dict(r) for r in rows]

    async def clear_name_history(self, user_id: str) -> int:
        """Clear all name history for a user, returns count deleted."""
        if not self.pg:
            return 0
        result = await self.pg.execute("DELETE FROM user_name_history WHERE user_id = $1", int(user_id))
        return int(result.split()[-1])

    # =========================================================================
    # Privacy Preferences & Data Deletion
    # =========================================================================

    DEFAULT_PRIVACY = {
        "track_stats": True,
        "track_names": True,
        "ai_sharing": True,
    }

    async def get_privacy(self, user_id: str) -> dict[str, bool]:
        """Get a user's privacy preferences (cached in Redis)."""
        uid = str(user_id)
        if self.bot.redis and self.bot.redis.enabled:
            try:
                cached = await self.bot.redis.get(f"privacy:{uid}")
                if isinstance(cached, dict):
                    return {
                        "track_stats": bool(cached.get("track_stats", True)),
                        "track_names": bool(cached.get("track_names", True)),
                        "ai_sharing": bool(cached.get("ai_sharing", True)),
                    }
            except Exception:
                log.exception("get_privacy failed")

        if not self.pg:
            return dict(self.DEFAULT_PRIVACY)

        row = await self.pg.fetchrow(
            "SELECT track_stats, track_names, ai_sharing FROM user_privacy WHERE user_id = $1",
            int(uid),
        )
        prefs = (
            {
                "track_stats": bool(row["track_stats"]),
                "track_names": bool(row["track_names"]),
                "ai_sharing": bool(row["ai_sharing"]),
            }
            if row
            else dict(self.DEFAULT_PRIVACY)
        )

        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.set(f"privacy:{uid}", prefs, ttl=3600)
            except Exception:
                log.exception("get_privacy failed")
        return prefs

    async def set_privacy(
        self,
        user_id: str,
        *,
        track_stats: bool,
        track_names: bool,
        ai_sharing: bool,
    ) -> dict[str, bool]:
        """Save a user's privacy preferences."""
        prefs = {
            "track_stats": bool(track_stats),
            "track_names": bool(track_names),
            "ai_sharing": bool(ai_sharing),
        }
        if not self.pg:
            return prefs

        uid = int(user_id)
        await self.ensure(str(uid))
        await self.pg.execute(
            """INSERT INTO user_privacy (user_id, track_stats, track_names, ai_sharing, updated_at)
               VALUES ($1, $2, $3, $4, NOW())
               ON CONFLICT (user_id) DO UPDATE SET
                   track_stats = EXCLUDED.track_stats,
                   track_names = EXCLUDED.track_names,
                   ai_sharing = EXCLUDED.ai_sharing,
                   updated_at = NOW()""",
            uid,
            prefs["track_stats"],
            prefs["track_names"],
            prefs["ai_sharing"],
        )

        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.set(f"privacy:{uid}", prefs, ttl=3600)
            except Exception:
                log.exception("set_privacy failed")
        return prefs

    async def clear_user_stats(self, user_id: str) -> int:
        """Delete all saved message and voice statistics for a user across all guilds."""
        if not self.pg:
            return 0

        uid = int(user_id)
        guild_ids: set[int] = set()
        deleted = 0

        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                for table in (
                    "user_message_activity",
                    "daily_user_message_activity",
                    "hourly_user_message_activity",
                    "user_voice_activity",
                    "daily_user_voice_activity",
                    "user_voice_time",
                ):
                    rows = await conn.fetch(
                        f"DELETE FROM {table} WHERE user_id = $1 RETURNING guild_id",
                        uid,
                    )
                    deleted += len(rows)
                    for row in rows:
                        if row["guild_id"] is not None:
                            guild_ids.add(int(row["guild_id"]))

        if self.bot.redis and self.bot.redis.enabled:
            for gid in guild_ids:
                try:
                    await self.bot.redis.delete(f"leaderboard:voice:{gid}")
                    await self.bot.redis.delete(f"stats:messages:{gid}:{uid}")
                    await self.bot.redis.delete(f"stats:voice:{gid}:{uid}")
                    for days in (1, 7, 14, 30):
                        await self.bot.redis.delete(f"stats:daily:user:messages:{gid}:{uid}:{days}")
                        await self.bot.redis.delete(f"stats:daily:user:voice:{gid}:{uid}:{days}")
                except Exception:
                    log.exception("clear_user_stats failed")

        return deleted

    # =========================================================================
    # Family / Marriage (normalized table - replaces JSONB)
    # =========================================================================

    async def marry(
        self,
        user_id: str,
        partner_id: str,
        relation: str = "spouse",
        ring_id: str | None = None,
    ) -> bool:
        if not self.pg:
            return False
        await self.ensure(user_id)
        await self.pg.execute(
            """INSERT INTO user_family (user_id, partner_id, relation, ring_id)
               VALUES ($1, $2, $3, $4)
               ON CONFLICT (user_id, partner_id) DO UPDATE
               SET relation = EXCLUDED.relation, ring_id = EXCLUDED.ring_id""",
            int(user_id),
            int(partner_id),
            relation,
            ring_id,
        )
        return True

    async def divorce(self, user_id: str, partner_id: str) -> bool:
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM user_family WHERE user_id = $1 AND partner_id = $2",
            int(user_id),
            int(partner_id),
        )
        return result != "DELETE 0"

    async def get_family(self, user_id: str) -> list[dict]:
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            "SELECT partner_id, relation, married_at, ring_id FROM user_family WHERE user_id = $1",
            int(user_id),
        )
        return [dict(r) for r in rows]

    async def get_pair_roleplay_counts(self, user_id: str, partner_id: str, actions: list[str]) -> dict[str, int]:
        """Combined roleplay counts between two users (both directions)."""
        if not self.pg or not actions:
            return {}
        rows = await self.pg.fetch(
            """SELECT action_name, SUM(count) AS total FROM user_roleplay_stats
               WHERE action_name = ANY($3::text[])
                 AND ((user_id = $1 AND target_user_id = $2)
                   OR (user_id = $2 AND target_user_id = $1))
               GROUP BY action_name""",
            int(user_id),
            int(partner_id),
            list(actions),
        )
        return {r["action_name"]: int(r["total"] or 0) for r in rows}

    # =========================================================================
    # Economy items (rings, etc.)
    # =========================================================================

    # =========================================================================
    # Tic-Tac-Toe stats
    # =========================================================================

    async def get_tictactoe(self, user_id: str) -> dict:
        if not self.pg:
            return {"wins": 0, "losses": 0, "draws": 0}
        row = await self.pg.fetchrow("SELECT wins, losses, draws FROM user_tictactoe WHERE user_id = $1", int(user_id))
        return dict(row) if row else {"wins": 0, "losses": 0, "draws": 0}

    async def update_tictactoe(self, user_id: str, result: str) -> bool:
        """Increment a tic-tac-toe stat. result must be 'win', 'loss', or 'draw'."""
        if not self.pg:
            return False
        column = {"win": "wins", "loss": "losses", "draw": "draws"}.get(result)
        if not column:
            return False
        await self.ensure(user_id)
        await self.pg.execute(
            f"""INSERT INTO user_tictactoe (user_id, {column}) VALUES ($1, 1)
               ON CONFLICT (user_id) DO UPDATE SET {column} = user_tictactoe.{column} + 1""",
            int(user_id),
        )
        return True

    # =========================================================================
    # Voice Time Tracking (per guild)
    # =========================================================================

    async def add_voice_time(self, user_id: str, guild_id: str, seconds: int) -> int:
        """Add voice time for a user in a guild, returns new total."""
        if not self.pg:
            return 0
        await self.ensure(user_id)
        row = await self.pg.fetchrow(
            """INSERT INTO user_voice_time (user_id, guild_id, total_time)
               VALUES ($1, $2, $3)
               ON CONFLICT (user_id, guild_id) DO UPDATE SET
                   total_time = user_voice_time.total_time + $3
               RETURNING total_time""",
            int(user_id),
            int(guild_id),
            seconds,
        )

        # Invalidate voice leaderboard cache
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"leaderboard:voice:{guild_id}")
            except Exception as e:
                print(f"Redis voice leaderboard cache invalidation failed: {e}")

        return row["total_time"] if row else 0

    async def get_voice_leaderboard(self, guild_id: str, limit: int = 250) -> list[dict]:
        """Get voice time leaderboard from Redis (instant) or PostgreSQL (fallback)."""
        # Try Redis first
        if self.bot.redis and self.bot.redis.enabled:
            key = f"leaderboard:voice:{guild_id}"
            leaderboard = await self.bot.redis.get(key)
            if leaderboard:
                return leaderboard[:limit]

        # Fallback to PostgreSQL
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            "SELECT user_id, total_time FROM user_voice_time WHERE guild_id = $1 AND total_time > 0 ORDER BY total_time DESC LIMIT $2",
            int(guild_id),
            limit,
        )
        leaderboard = [{"user_id": str(r["user_id"]), "total_time": r["total_time"]} for r in rows]

        # Cache in Redis
        if leaderboard and self.bot.redis and self.bot.redis.enabled:
            await self.bot.redis.set(f"leaderboard:voice:{guild_id}", leaderboard, ttl=300)

        return leaderboard

    # =========================================================================
    # Gambling Economy (normalized tables - replaces JSONB)
    # =========================================================================

    async def get_gambling_economy(self, user_id: str) -> dict:
        """Get user's gambling economy data from Redis (fast) or PostgreSQL (fallback)."""
        if getattr(self.bot, "economydb", None):
            return await self.bot.economydb.get_economy(int(user_id))

        # Try Redis first
        if self.bot.redis and self.bot.redis.enabled:
            economy = await self.bot.redis.get(f"economy:{user_id}")
            if economy:
                cap = int(economy.get("bank_capacity") or 100000)
                if cap > 1_000_000_000_000:
                    cap = 100000
                economy["bank_capacity"] = max(cap, 100000)
                return economy

        # Fallback to PostgreSQL
        if not self.pg:
            return {"wallet": 0, "bank": 0, "bank_capacity": 100000}
        row = await self.pg.fetchrow(
            "SELECT wallet, bank, bank_capacity FROM user_gambling_economy WHERE user_id = $1", int(user_id)
        )
        economy = dict(row) if row else {"wallet": 0, "bank": 0, "bank_capacity": 100000}
        cap = int(economy.get("bank_capacity", 100000) or 100000)
        if cap > 1_000_000_000_000:
            cap = 100000
        economy["bank_capacity"] = max(cap, 100000)

        # Cache in Redis for 30 minutes
        if self.bot.redis and self.bot.redis.enabled:
            await self.bot.redis.set(f"economy:{user_id}", economy, ttl=1800)

        return economy

    async def add_gambling_wallet(self, user_id: str, amount: int) -> int:
        """
        Atomically add/subtract amount from wallet and return new balance.
        This prevents race conditions when multiple operations happen simultaneously.
        """
        if not self.pg:
            return 0
        await self.ensure(user_id)

        # Use atomic UPDATE with RETURNING to get new balance
        new_wallet = await self.pg.fetchval(
            """INSERT INTO user_gambling_economy (user_id, wallet, bank, bank_capacity)
               VALUES ($1, $2, 0, 100000)
               ON CONFLICT (user_id) DO UPDATE 
               SET wallet = user_gambling_economy.wallet + $2, updated_at = NOW()
               RETURNING wallet""",
            int(user_id),
            amount,
        )

        # Invalidate Redis cache
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"economy:{user_id}")
            except Exception as e:
                print(f"Redis economy cache invalidation failed: {e}")

        return new_wallet if new_wallet is not None else 0

    async def atomic_deposit(self, user_id: str, amount: int, bank_capacity: int) -> dict:
        """
        Atomically deposit from wallet to bank with capacity check.
        Returns dict with success status and new balances, or error message.
        """
        if not self.pg:
            return {"success": False, "error": "Database unavailable"}
        await self.ensure(user_id)

        # Use a transaction to ensure atomicity
        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                # Lock the row and get current values
                row = await conn.fetchrow(
                    """SELECT wallet, bank, bank_capacity
                       FROM user_gambling_economy
                       WHERE user_id = $1
                       FOR UPDATE""",
                    int(user_id),
                )

                if not row:
                    # Create with defaults if doesn't exist
                    await conn.execute(
                        """INSERT INTO user_gambling_economy (user_id, wallet, bank, bank_capacity)
                           VALUES ($1, 0, 0, 100000)""",
                        int(user_id),
                    )
                    row = await conn.fetchrow(
                        """SELECT wallet, bank, bank_capacity
                           FROM user_gambling_economy
                           WHERE user_id = $1
                           FOR UPDATE""",
                        int(user_id),
                    )

                wallet = row["wallet"]
                bank = row["bank"]
                current_capacity = max(int(row["bank_capacity"] or bank_capacity or 100000), 100000)

                # Validation
                if amount > wallet:
                    return {"success": False, "error": "insufficient_wallet"}

                available_space = current_capacity - bank
                if available_space <= 0:
                    return {"success": False, "error": "bank_full"}

                # Cap amount to available space
                actual_amount = min(amount, available_space)

                # Update both values atomically
                new_wallet = wallet - actual_amount
                new_bank = bank + actual_amount

                await conn.execute(
                    """UPDATE user_gambling_economy
                       SET wallet = $2, bank = $3, bank_capacity = GREATEST(COALESCE(bank_capacity, 100000), $4), updated_at = NOW()
                       WHERE user_id = $1""",
                    int(user_id),
                    new_wallet,
                    new_bank,
                    current_capacity,
                )

        # Invalidate Redis cache after commit
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"economy:{user_id}")
            except Exception as e:
                print(f"Redis economy cache invalidation failed: {e}")

        return {"success": True, "deposited": actual_amount, "new_wallet": new_wallet, "new_bank": new_bank}

    async def atomic_withdraw(self, user_id: str, amount: int) -> dict:
        """
        Atomically withdraw from bank to wallet.
        Returns dict with success status and new balances, or error message.
        """
        if not self.pg:
            return {"success": False, "error": "Database unavailable"}
        await self.ensure(user_id)

        # Use a transaction to ensure atomicity
        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                # Lock the row and get current values
                row = await conn.fetchrow(
                    """SELECT wallet, bank
                       FROM user_gambling_economy
                       WHERE user_id = $1
                       FOR UPDATE""",
                    int(user_id),
                )

                if not row:
                    # Create with defaults if doesn't exist
                    await conn.execute(
                        """INSERT INTO user_gambling_economy (user_id, wallet, bank, bank_capacity)
                           VALUES ($1, 0, 0, 100000)""",
                        int(user_id),
                    )
                    return {"success": False, "error": "insufficient_bank"}

                wallet = row["wallet"]
                bank = row["bank"]

                # Validation
                if amount > bank:
                    return {"success": False, "error": "insufficient_bank"}

                # Update both values atomically
                new_wallet = wallet + amount
                new_bank = bank - amount

                await conn.execute(
                    """UPDATE user_gambling_economy
                       SET wallet = $2, bank = $3, updated_at = NOW()
                       WHERE user_id = $1""",
                    int(user_id),
                    new_wallet,
                    new_bank,
                )

        # Invalidate Redis cache after commit
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"economy:{user_id}")
            except Exception as e:
                print(f"Redis economy cache invalidation failed: {e}")

        return {"success": True, "withdrawn": amount, "new_wallet": new_wallet, "new_bank": new_bank}

    async def atomic_transfer(self, sender_id: str, receiver_id: str, amount: int) -> dict:
        """
        Atomically transfer coins from sender's wallet to receiver's wallet.
        Returns dict with success status and new balances, or error message.
        """
        if not self.pg:
            return {"success": False, "error": "Database unavailable"}
        amount = int(amount)
        # Both rows would be the same row: the receiver update would overwrite the
        # sender's debit and mint `amount` coins.
        if int(sender_id) == int(receiver_id):
            return {"success": False, "error": "self_transfer"}
        if amount <= 0:
            return {"success": False, "error": "invalid_amount"}
        await self.ensure(sender_id)
        await self.ensure(receiver_id)

        # Use a transaction to ensure atomicity
        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                # Lock both rows in consistent order (by user_id) to prevent deadlocks
                user_ids = sorted([int(sender_id), int(receiver_id)])

                # Lock first user
                row1 = await conn.fetchrow(
                    """SELECT user_id, wallet
                       FROM user_gambling_economy
                       WHERE user_id = $1
                       FOR UPDATE""",
                    user_ids[0],
                )

                # Lock second user
                row2 = await conn.fetchrow(
                    """SELECT user_id, wallet
                       FROM user_gambling_economy
                       WHERE user_id = $1
                       FOR UPDATE""",
                    user_ids[1],
                )

                # Create missing rows
                if not row1:
                    await conn.execute(
                        """INSERT INTO user_gambling_economy (user_id, wallet, bank, bank_capacity)
                           VALUES ($1, 0, 0, 100000)""",
                        user_ids[0],
                    )
                    row1 = {"user_id": user_ids[0], "wallet": 0}

                if not row2:
                    await conn.execute(
                        """INSERT INTO user_gambling_economy (user_id, wallet, bank, bank_capacity)
                           VALUES ($1, 0, 0, 100000)""",
                        user_ids[1],
                    )
                    row2 = {"user_id": user_ids[1], "wallet": 0}

                # Map back to sender/receiver
                sender_wallet = row1["wallet"] if row1["user_id"] == int(sender_id) else row2["wallet"]
                receiver_wallet = row2["wallet"] if row2["user_id"] == int(receiver_id) else row1["wallet"]

                # Validation
                if amount > sender_wallet:
                    return {"success": False, "error": "insufficient_wallet"}

                # Update both wallets atomically
                new_sender_wallet = sender_wallet - amount
                new_receiver_wallet = receiver_wallet + amount

                await conn.execute(
                    """UPDATE user_gambling_economy
                       SET wallet = $2, updated_at = NOW()
                       WHERE user_id = $1""",
                    int(sender_id),
                    new_sender_wallet,
                )

                await conn.execute(
                    """UPDATE user_gambling_economy
                       SET wallet = $2, updated_at = NOW()
                       WHERE user_id = $1""",
                    int(receiver_id),
                    new_receiver_wallet,
                )

        # Invalidate Redis cache for both users after commit
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"economy:{sender_id}")
                await self.bot.redis.delete(f"economy:{receiver_id}")
            except Exception:
                log.exception("atomic_transfer failed")

        return {
            "success": True,
            "transferred": amount,
            "sender_new_wallet": new_sender_wallet,
            "receiver_new_wallet": new_receiver_wallet,
        }

    @staticmethod
    def _parse_timestamp(value) -> datetime | None:
        """Normalize timestamps from PostgreSQL or Redis (ISO strings)."""
        if value is None:
            return None
        if isinstance(value, datetime):
            return value
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                return None
        return None

    def _normalize_gambling_cooldowns(self, cooldowns: dict) -> dict:
        """Ensure cooldown timestamps are datetime objects, not Redis ISO strings."""
        if not cooldowns:
            return {}
        return {
            key: self._parse_timestamp(cooldowns.get(key))
            for key in ("last_worked", "last_slut", "beg_cooldown", "rob_cooldown", "robbed_cooldown", "padlock_expiry")
        }

    async def get_gambling_cooldowns(self, user_id: str) -> dict:
        """Get user's gambling cooldowns from Redis (fast) or PostgreSQL (fallback)."""
        # Try Redis first
        if self.bot.redis and self.bot.redis.enabled:
            cooldowns = await self.bot.redis.get(f"cooldowns:{user_id}")
            if cooldowns is not None:
                return self._normalize_gambling_cooldowns(cooldowns)

        # Fallback to PostgreSQL
        if not self.pg:
            return {}
        try:
            row = await self.pg.fetchrow(
                "SELECT last_worked, last_slut, beg_cooldown, rob_cooldown, robbed_cooldown, padlock_expiry FROM user_gambling_cooldowns WHERE user_id = $1",
                int(user_id),
            )
        except Exception:
            row = await self.pg.fetchrow(
                "SELECT last_worked, last_slut, beg_cooldown, rob_cooldown, padlock_expiry FROM user_gambling_cooldowns WHERE user_id = $1",
                int(user_id),
            )
        cooldowns = self._normalize_gambling_cooldowns(dict(row) if row else {})

        # Cache in Redis for 15 minutes (cooldowns are time-sensitive)
        if self.bot.redis and self.bot.redis.enabled:
            await self.bot.redis.set(f"cooldowns:{user_id}", cooldowns, ttl=900)

        return cooldowns

    async def update_gambling_cooldowns(self, user_id: str, **kwargs) -> bool:
        """Update user's gambling cooldowns in both Redis and PostgreSQL."""
        if not self.pg or not kwargs:
            return False
        await self.ensure(user_id)

        # Build column names and values
        columns = await checked_columns(self.pg, "user_gambling_cooldowns", kwargs, protected=("user_id",))
        values = list(kwargs.values())

        # Build placeholders for INSERT
        insert_placeholders = ", ".join([f"${i + 2}" for i in range(len(values))])

        # Build UPDATE SET clause
        update_set = ", ".join([f"{col} = ${i + 2}" for i, col in enumerate(columns)])

        # Execute with user_id as $1 and values as $2, $3, etc. and get new values
        try:
            row = await self.pg.fetchrow(
                f"""INSERT INTO user_gambling_cooldowns (user_id, {", ".join(columns)})
                    VALUES ($1, {insert_placeholders})
                    ON CONFLICT (user_id) DO UPDATE SET {update_set}
                    RETURNING last_worked, last_slut, beg_cooldown, rob_cooldown, robbed_cooldown, padlock_expiry""",
                int(user_id),
                *values,
            )
        except Exception:
            row = await self.pg.fetchrow(
                f"""INSERT INTO user_gambling_cooldowns (user_id, {", ".join(columns)})
                    VALUES ($1, {insert_placeholders})
                    ON CONFLICT (user_id) DO UPDATE SET {update_set}
                    RETURNING last_worked, last_slut, beg_cooldown, rob_cooldown, padlock_expiry""",
                int(user_id),
                *values,
            )

        # Update Redis cache
        if row and self.bot.redis and self.bot.redis.enabled:
            try:
                cooldowns = dict(row)
                await self.bot.redis.set(f"cooldowns:{user_id}", cooldowns, ttl=900)
            except Exception as e:
                print(f"Redis cooldowns cache update failed: {e}")
                # Invalidate on failure
                try:
                    await self.bot.redis.delete(f"cooldowns:{user_id}")
                except Exception:
                    log.exception("update_gambling_cooldowns failed")

        return True

    async def get_gambling_daily(self, user_id: str) -> dict:
        """Get user's daily claim data from Redis (fast) or PostgreSQL (fallback)."""
        # Try Redis first
        if self.bot.redis and self.bot.redis.enabled:
            daily = await self.bot.redis.get(f"daily:{user_id}")
            if daily:
                return {
                    "last_claimed": self._parse_timestamp(daily.get("last_claimed")),
                    "streak": daily.get("streak", 0),
                }

        # Fallback to PostgreSQL
        if not self.pg:
            return {"last_claimed": None, "streak": 0}
        row = await self.pg.fetchrow(
            "SELECT last_claimed, streak FROM user_gambling_daily WHERE user_id = $1", int(user_id)
        )
        daily = {
            "last_claimed": self._parse_timestamp(row["last_claimed"]) if row else None,
            "streak": row["streak"] if row else 0,
        }

        # Cache in Redis for 2 hours (daily data changes once per day)
        if self.bot.redis and self.bot.redis.enabled:
            await self.bot.redis.set(f"daily:{user_id}", daily, ttl=7200)

        return daily

    async def update_gambling_daily(self, user_id: str, last_claimed: datetime = None, streak: int = None) -> bool:
        """Update user's daily claim data."""
        if not self.pg:
            return False
        await self.ensure(user_id)

        await self.pg.execute(
            """INSERT INTO user_gambling_daily (user_id, last_claimed, streak)
               VALUES ($1, $2, $3)
               ON CONFLICT (user_id) DO UPDATE SET last_claimed = $2, streak = $3""",
            int(user_id),
            last_claimed,
            streak,
        )

        # Invalidate Redis cache
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"daily:{user_id}")
            except Exception as e:
                print(f"Redis daily cache invalidation failed: {e}")

        return True

    async def get_gambling_leaderboard(self, limit: int = 10) -> list[dict]:
        """Get gambling leaderboard from Redis (instant) or PostgreSQL (fallback)."""
        # Try Redis sorted set first (O(log N) fast read)
        if self.bot.redis and self.bot.redis.enabled:
            zset_lb = await self.bot.redis.get_gambling_leaderboard(limit)
            if zset_lb:
                return zset_lb

            leaderboard = await self.bot.redis.get(f"leaderboard:gambling:{limit}")
            if leaderboard:
                return leaderboard

        # Fallback to PostgreSQL
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """SELECT user_id, wallet, bank, (wallet + bank) as total
               FROM user_gambling_economy
               WHERE (wallet + bank) > 0
               ORDER BY total DESC
               LIMIT $1""",
            limit,
        )
        leaderboard = [
            {"user_id": str(r["user_id"]), "wallet": r["wallet"], "bank": r["bank"], "total": r["total"]} for r in rows
        ]

        # Cache in Redis for 5 minutes
        if leaderboard and self.bot.redis and self.bot.redis.enabled:
            await self.bot.redis.set(f"leaderboard:gambling:{limit}", leaderboard, ttl=300)

        return leaderboard

    # =========================================================================
    # Activity Tracking
    # =========================================================================

    async def track_reaction(self, user_id: str, guild_id: str, emoji: str) -> bool:
        """Track a reaction added by a user (for dashboard analytics)."""
        if not self.pg:
            return False
        gid = int(guild_id)
        uid = int(user_id)
        em = emoji[:100]
        try:
            await self.pg.execute(
                """WITH ins_g AS (
                    INSERT INTO guilds (guild_id) VALUES ($1) ON CONFLICT (guild_id) DO NOTHING
                ),
                ins_u AS (
                    INSERT INTO system_users (user_id) VALUES ($2) ON CONFLICT (user_id) DO UPDATE SET last_seen = NOW()
                ),
                ins_ra AS (
                    INSERT INTO daily_reaction_activity (guild_id, activity_date, reaction_count, updated_at)
                    VALUES ($1, CURRENT_DATE, 1, NOW())
                    ON CONFLICT ON CONSTRAINT daily_reaction_activity_unique
                    DO UPDATE SET reaction_count = daily_reaction_activity.reaction_count + 1, updated_at = NOW()
                ),
                ins_ura AS (
                    INSERT INTO daily_user_reaction_activity (user_id, guild_id, activity_date, reaction_count, updated_at)
                    VALUES ($2, $1, CURRENT_DATE, 1, NOW())
                    ON CONFLICT ON CONSTRAINT daily_user_reaction_activity_unique
                    DO UPDATE SET reaction_count = daily_user_reaction_activity.reaction_count + 1, updated_at = NOW()
                )
                INSERT INTO guild_reaction_usage (guild_id, emoji, use_count, updated_at)
                VALUES ($1, $3, 1, NOW())
                ON CONFLICT ON CONSTRAINT guild_reaction_usage_unique
                DO UPDATE SET use_count = guild_reaction_usage.use_count + 1, updated_at = NOW()""",
                gid,
                uid,
                em,
            )
            return True
        except Exception:
            return False

    async def batch_track_messages(
        self,
        activity: dict[tuple[str, str, str], int],
    ) -> bool:
        """Batch-track aggregated message counts from a buffered flush."""
        if not self.pg or not activity:
            return False

        from collections import Counter

        all_user_ids = list({int(uid) for uid, _, _ in activity})
        opted_out_rows = await self.pg.fetch(
            "SELECT user_id FROM user_privacy WHERE user_id = ANY($1::bigint[]) AND track_stats = FALSE",
            all_user_ids,
        )
        opted_out = {str(r["user_id"]) for r in opted_out_rows}
        if opted_out:
            activity = {k: v for k, v in activity.items() if str(k[0]) not in opted_out}
            if not activity:
                return False

        guild_daily = Counter()
        user_daily = Counter()
        user_ids = set()
        guild_ids = set()
        for (user_id, guild_id, _channel_id), count in activity.items():
            if count <= 0:
                continue
            guild_daily[guild_id] += count
            user_daily[(user_id, guild_id)] += count
            user_ids.add(int(user_id))
            guild_ids.add(int(guild_id))

        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                for guild_id in guild_ids:
                    await conn.execute(
                        "INSERT INTO guilds (guild_id) VALUES ($1) ON CONFLICT (guild_id) DO NOTHING",
                        guild_id,
                    )
                for user_id in user_ids:
                    await conn.execute(
                        "INSERT INTO system_users (user_id) VALUES ($1) "
                        "ON CONFLICT (user_id) DO UPDATE SET last_seen = NOW()",
                        user_id,
                    )
                for (user_id, guild_id, channel_id), count in activity.items():
                    await conn.execute(
                        """INSERT INTO user_message_activity
                           (user_id, guild_id, channel_id, message_count, last_message_at)
                           VALUES ($1, $2, $3, $4, NOW())
                           ON CONFLICT ON CONSTRAINT user_message_activity_unique
                           DO UPDATE SET
                             message_count = user_message_activity.message_count + $4,
                             last_message_at = NOW()""",
                        int(user_id),
                        int(guild_id),
                        int(channel_id),
                        count,
                    )
                for guild_id, count in guild_daily.items():
                    await conn.execute(
                        """INSERT INTO daily_message_activity
                           (guild_id, activity_date, message_count, updated_at)
                           VALUES ($1, CURRENT_DATE, $2, NOW())
                           ON CONFLICT ON CONSTRAINT daily_message_activity_unique
                           DO UPDATE SET
                             message_count = daily_message_activity.message_count + $2,
                             updated_at = NOW()""",
                        int(guild_id),
                        count,
                    )
                for (user_id, guild_id), count in user_daily.items():
                    await conn.execute(
                        """INSERT INTO daily_user_message_activity
                           (user_id, guild_id, activity_date, message_count, updated_at)
                           VALUES ($1, $2, CURRENT_DATE, $3, NOW())
                           ON CONFLICT ON CONSTRAINT daily_user_message_activity_unique
                           DO UPDATE SET
                             message_count = daily_user_message_activity.message_count + $3,
                             updated_at = NOW()""",
                        int(user_id),
                        int(guild_id),
                        count,
                    )
                    await conn.execute(
                        """INSERT INTO hourly_user_message_activity
                           (user_id, guild_id, activity_hour, message_count)
                           VALUES ($1, $2, date_trunc('hour', NOW()), $3)
                           ON CONFLICT ON CONSTRAINT hourly_user_message_activity_unique
                           DO UPDATE SET
                             message_count = hourly_user_message_activity.message_count + $3""",
                        int(user_id),
                        int(guild_id),
                        count,
                    )

        if self.bot.redis and self.bot.redis.enabled:
            try:
                for (user_id, guild_id, _channel_id), count in activity.items():
                    await self.bot.redis.increment_user_stat(guild_id, user_id, "messages", count)
            except Exception as e:
                print(f"Redis message count increment failed: {e}")

        return True

    async def track_voice_activity(self, user_id: str, guild_id: str, channel_id: str, seconds: int) -> bool:
        """Track voice activity for a user in a channel."""
        if not self.pg:
            return False
        # Ensure guild exists in guilds table (FK requirement)
        await self.pg.execute(
            "INSERT INTO guilds (guild_id) VALUES ($1) ON CONFLICT (guild_id) DO NOTHING", int(guild_id)
        )
        # Ensure user exists in system_users table (FK requirement)
        await self.pg.execute(
            "INSERT INTO system_users (user_id) VALUES ($1) ON CONFLICT (user_id) DO UPDATE SET last_seen = NOW()",
            int(user_id),
        )
        await self.pg.execute(
            """INSERT INTO user_voice_activity (user_id, guild_id, channel_id, total_time, last_active_at)
               VALUES ($1, $2, $3, $4, NOW())
               ON CONFLICT ON CONSTRAINT user_voice_activity_unique
               DO UPDATE SET total_time = user_voice_activity.total_time + $4, last_active_at = NOW()""",
            int(user_id),
            int(guild_id),
            int(channel_id),
            seconds,
        )
        # Also increment daily counters (guild + user)
        await self.pg.execute(
            """INSERT INTO daily_voice_activity (guild_id, activity_date, total_seconds, updated_at)
               VALUES ($1, CURRENT_DATE, $2, NOW())
               ON CONFLICT ON CONSTRAINT daily_voice_activity_unique
               DO UPDATE SET total_seconds = daily_voice_activity.total_seconds + $2, updated_at = NOW()""",
            int(guild_id),
            seconds,
        )
        await self.pg.execute(
            """INSERT INTO daily_user_voice_activity (user_id, guild_id, activity_date, total_seconds, updated_at)
               VALUES ($1, $2, CURRENT_DATE, $3, NOW())
               ON CONFLICT ON CONSTRAINT daily_user_voice_activity_unique
               DO UPDATE SET total_seconds = daily_user_voice_activity.total_seconds + $3, updated_at = NOW()""",
            int(user_id),
            int(guild_id),
            seconds,
        )

        # Increment Redis cache
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.increment_user_stat(guild_id, user_id, "voice", seconds)
            except Exception as e:
                print(f"Redis voice time increment failed: {e}")

        return True

    async def track_member_join(self, user_id: str, guild_id: str) -> bool:
        """Track when a member joins a guild."""
        if not self.pg:
            return False
        # Ensure guild + user exist (FK requirements)
        await self.pg.execute(
            "INSERT INTO guilds (guild_id) VALUES ($1) ON CONFLICT (guild_id) DO NOTHING",
            int(guild_id),
        )
        await self.pg.execute(
            "INSERT INTO system_users (user_id) VALUES ($1) ON CONFLICT (user_id) DO UPDATE SET last_seen = NOW()",
            int(user_id),
        )
        await self.pg.execute(
            "INSERT INTO guild_member_joins (user_id, guild_id, joined_at) VALUES ($1, $2, NOW())",
            int(user_id),
            int(guild_id),
        )
        # Also increment daily counter
        await self.pg.execute(
            """INSERT INTO daily_join_activity (guild_id, activity_date, join_count, updated_at)
               VALUES ($1, CURRENT_DATE, 1, NOW())
               ON CONFLICT ON CONSTRAINT daily_join_activity_unique
               DO UPDATE SET join_count = daily_join_activity.join_count + 1, updated_at = NOW()""",
            int(guild_id),
        )
        return True

    async def get_user_top_channels(self, user_id: str, guild_id: str, since: datetime, limit: int = 5) -> list[dict]:
        """
        Get top channels where a user was active since a given time.

        Flow:
        1. Check Redis for cached list
        2. If not found, query PostgreSQL and cache result
        3. Return list of {"channel_id": str, "count": int} (max 5)
        """
        if not self.pg:
            return []

        # Try Redis first
        if self.bot.redis and self.bot.redis.enabled:
            try:
                cached_channels = await self.bot.redis.get_user_top_channels(guild_id, user_id)
                if cached_channels is not None:
                    return cached_channels
            except Exception as e:
                print(f"Redis top channels lookup failed: {e}")

        # Fallback to PostgreSQL
        rows = await self.pg.fetch(
            """SELECT channel_id, SUM(message_count) as count
               FROM user_message_activity
               WHERE user_id = $1 AND guild_id = $2 AND last_message_at >= $3
               GROUP BY channel_id
               ORDER BY count DESC
               LIMIT $4""",
            int(user_id),
            int(guild_id),
            since,
            min(limit, 5),
        )
        channels = [{"channel_id": str(r["channel_id"]), "count": r["count"]} for r in rows]

        # Cache result (max 5 channels)
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.set_user_top_channels(guild_id, user_id, channels, ttl=1800)
            except Exception as e:
                print(f"Redis top channels caching failed: {e}")

        return channels

    # =========================================================================
    # User Backups (normalized table)
    # =========================================================================

    async def get_backup(self, user_id: str, backup_id: str) -> dict | None:
        """Get backup from database (user-owned)"""
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "SELECT backup_data FROM user_backups WHERE user_id = $1 AND backup_id = $2", int(user_id), backup_id
        )
        if row:
            data = row["backup_data"]
            if isinstance(data, str):
                import json

                return json.loads(data)
            return data
        return None

    async def save_backup(self, user_id: str, backup_data: dict) -> bool:
        """Save backup to database (user-owned)"""
        if not self.pg:
            return False
        await self.ensure(user_id)
        import json
        from datetime import datetime

        def default_serializer(obj):
            if isinstance(obj, datetime):
                return obj.isoformat()
            return str(obj)

        await self.pg.execute(
            """INSERT INTO user_backups (user_id, backup_id, backup_data, created_at)
               VALUES ($1, $2, $3, $4)""",
            int(user_id),
            backup_data["backup_id"],
            # Round-trip to turn datetimes etc. into JSON types; the jsonb codec encodes the result.
            json.loads(json.dumps(backup_data, default=default_serializer)),
            datetime.utcnow(),
        )
        return True

    async def list_backups(self, user_id: str) -> list[dict]:
        """List all backups for a user"""
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            "SELECT backup_id, created_at FROM user_backups WHERE user_id = $1 ORDER BY created_at DESC", int(user_id)
        )
        return [dict(r) for r in rows]

    async def delete_backup(self, user_id: str, backup_id: str) -> bool:
        """Delete a backup"""
        if not self.pg:
            return False
        result = await self.pg.execute(
            "DELETE FROM user_backups WHERE user_id = $1 AND backup_id = $2", int(user_id), backup_id
        )
        return result != "DELETE 0"

    async def get_backup_data_for_name(self, backup_id: str) -> dict | None:
        """Get backup data for displaying name (used in list command)"""
        if not self.pg:
            return None
        row = await self.pg.fetchrow("SELECT backup_data FROM user_backups WHERE backup_id = $1", backup_id)
        if row:
            data = row["backup_data"]
            if isinstance(data, str):
                import json

                return json.loads(data)
            return data
        return None

    # =========================================================================
    # Invite Tracking
    # =========================================================================

    async def track_invite(self, guild_id: str, user_id: str, inviter_id: str, invite_code: str = None) -> bool:
        """Track who invited a member."""
        if not self.pg:
            return False
        try:
            await self.pg.execute(
                """INSERT INTO member_invites (guild_id, user_id, inviter_id, invite_code, joined_at)
                   VALUES ($1, $2, $3, $4, NOW())
                   ON CONFLICT (guild_id, user_id) DO UPDATE SET inviter_id = $3, invite_code = $4, joined_at = NOW()""",
                int(guild_id),
                int(user_id),
                int(inviter_id),
                invite_code,
            )

            # Increment Redis cache for inviter and invalidate cached leaderboard
            if self.bot.redis and self.bot.redis.enabled:
                try:
                    await self.bot.redis.increment_user_stat(guild_id, inviter_id, "invites", 1)
                    await self.bot.redis.invalidate_pattern(f"leaderboard:invites:{guild_id}:*")
                except Exception as e:
                    print(f"Redis invite tracking update failed: {e}")

            return True
        except Exception:
            return False

    async def get_inviter(self, guild_id: str, user_id: str) -> dict | None:
        """Get who invited a specific member."""
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "SELECT inviter_id, invite_code, joined_at FROM member_invites WHERE guild_id = $1 AND user_id = $2",
            int(guild_id),
            int(user_id),
        )
        return dict(row) if row else None

    async def get_user_invited_members(self, guild_id: str, inviter_id: str, limit: int = 10) -> list[dict]:
        """Get list of members invited by a specific user."""
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """SELECT user_id, invite_code, joined_at
               FROM member_invites
               WHERE guild_id = $1 AND inviter_id = $2
               ORDER BY joined_at DESC
               LIMIT $3""",
            int(guild_id),
            int(inviter_id),
            limit,
        )
        return [
            {"user_id": str(r["user_id"]), "invite_code": r["invite_code"], "joined_at": r["joined_at"]} for r in rows
        ]

    async def get_invite_leaderboard(self, guild_id: str, limit: int = 250) -> list[dict]:
        """Get invite leaderboard from Redis (instant) or PostgreSQL (fallback)."""
        # Try Redis first
        if self.bot.redis and self.bot.redis.enabled:
            leaderboard = await self.bot.redis.get(f"leaderboard:invites:{guild_id}:{limit}")
            if leaderboard:
                return leaderboard

        # Fallback to PostgreSQL
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """SELECT inviter_id, COUNT(*) as invite_count
               FROM member_invites
               WHERE guild_id = $1
               GROUP BY inviter_id
               ORDER BY invite_count DESC
               LIMIT $2""",
            int(guild_id),
            limit,
        )
        leaderboard = [{"user_id": str(r["inviter_id"]), "invite_count": r["invite_count"]} for r in rows]

        # Cache in Redis for 5 minutes
        if leaderboard and self.bot.redis and self.bot.redis.enabled:
            await self.bot.redis.set(f"leaderboard:invites:{guild_id}:{limit}", leaderboard, ttl=300)

        return leaderboard

    # =========================================================================
    # Boost Tracking
    # =========================================================================

    async def track_boost_event(self, guild_id: str, user_id: str, event_type: str) -> bool:
        """Track a boost event (gained or lost)."""
        if not self.pg:
            return False
        try:
            # Ensure user exists in system_users table (FK requirement)
            await self.pg.execute(
                "INSERT INTO system_users (user_id) VALUES ($1) ON CONFLICT (user_id) DO UPDATE SET last_seen = NOW()",
                int(user_id),
            )

            # Ensure guild exists in guilds table (FK requirement)
            await self.pg.execute(
                "INSERT INTO guilds (guild_id) VALUES ($1) ON CONFLICT (guild_id) DO NOTHING", int(guild_id)
            )

            # Insert boost event
            await self.pg.execute(
                "INSERT INTO guild_boost_events (guild_id, user_id, event_type, event_at) VALUES ($1, $2, $3, NOW())",
                int(guild_id),
                int(user_id),
                event_type,
            )
            return True
        except Exception as e:
            # Log the actual error for debugging
            print(f"Error tracking boost event: {e}")
            return False

    async def get_recent_boost_gains(self, guild_id: str, limit: int = 10) -> list[dict]:
        """Get recently gained boosts."""
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """SELECT user_id, event_at
               FROM guild_boost_events
               WHERE guild_id = $1 AND event_type = 'gained'
               ORDER BY event_at DESC
               LIMIT $2""",
            int(guild_id),
            limit,
        )
        return [{"user_id": str(r["user_id"]), "event_at": r["event_at"]} for r in rows]

    async def get_recent_boost_losses(self, guild_id: str, limit: int = 10) -> list[dict]:
        """Get recently lost boosts."""
        if not self.pg:
            return []
        rows = await self.pg.fetch(
            """SELECT user_id, event_at
               FROM guild_boost_events
               WHERE guild_id = $1 AND event_type = 'lost'
               ORDER BY event_at DESC
               LIMIT $2""",
            int(guild_id),
            limit,
        )
        return [{"user_id": str(r["user_id"]), "event_at": r["event_at"]} for r in rows]

    async def get_user_boost_count(self, guild_id: str, user_id: str) -> int:
        """Count how many times a user has boosted this guild."""
        if not self.pg:
            return 0
        row = await self.pg.fetchrow(
            """SELECT 
               COALESCE(SUM(CASE WHEN event_type = 'gained' THEN 1 WHEN event_type = 'lost' THEN -1 ELSE 0 END), 0) AS count
               FROM guild_boost_events
               WHERE guild_id = $1 AND user_id = $2""",
            int(guild_id),
            int(user_id),
        )
        return max(0, int(row["count"])) if row else 0

    # =========================================================================
    # Voice Channel Stats (per-channel tracking)
    # =========================================================================

    # =========================================================================
    # Guild Invite Code Tracking
    # =========================================================================

    async def get_invite_info(self, guild_id: str, invite_code: str) -> dict | None:
        """Get information about a specific invite code."""
        if not self.pg:
            return None
        row = await self.pg.fetchrow(
            "SELECT inviter_id, uses, created_at, updated_at FROM guild_invites WHERE guild_id = $1 AND invite_code = $2",
            int(guild_id),
            invite_code,
        )
        return dict(row) if row else None
