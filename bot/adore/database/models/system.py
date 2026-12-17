"""
PostgreSQL System Model - Global platform state.

Handles system_users and user_premium.
"""

import logging
from datetime import datetime

from ..postgres import PostgresDB
from ._sql import checked_columns

log = logging.getLogger(__name__)


class SystemModel:
    def __init__(self, bot):
        self.bot = bot

    @property
    def pg(self) -> PostgresDB:
        return self.bot.pg

    # =========================================================================
    # System Users (global identity + blacklist)
    # =========================================================================

    async def ensure_user(self, user_id: int) -> None:
        """Ensure a system_users row exists."""
        await self.pg.execute(
            """
            INSERT INTO system_users (user_id)
            VALUES ($1)
            ON CONFLICT (user_id) DO UPDATE SET last_seen = NOW()
        """,
            int(user_id),
        )

    async def is_blacklisted(self, user_id: int) -> bool:
        """Check if user is blacklisted globally."""
        # Try Redis first (1 minute TTL for security)
        if self.bot.redis and self.bot.redis.enabled:
            try:
                cached = await self.bot.redis.get(f"blacklist:{user_id}")
                if cached is not None:
                    return cached
            except Exception as e:
                print(f"Failed to get blacklist from Redis: {e}")

        # Fetch from database
        result = await self.pg.fetchval(
            """
            SELECT is_blacklisted FROM system_users WHERE user_id = $1
        """,
            int(user_id),
        )

        is_blacklisted = result or False

        # Cache the result in Redis
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.set(f"blacklist:{user_id}", is_blacklisted, ttl=60)
            except Exception as e:
                print(f"Failed to cache blacklist in Redis: {e}")

        return is_blacklisted

    async def blacklist_user(self, user_id: int, reason: str = None) -> bool:
        """Blacklist a user globally."""
        await self.ensure_user(user_id)
        await self.pg.execute(
            """
            UPDATE system_users SET is_blacklisted = TRUE, blacklist_reason = $2
            WHERE user_id = $1
        """,
            int(user_id),
            reason,
        )

        # Invalidate Redis cache
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"blacklist:{user_id}")
            except Exception as e:
                print(f"Failed to invalidate blacklist cache: {e}")

        return True

    async def unblacklist_user(self, user_id: int) -> bool:
        """Remove global blacklist from a user."""
        result = await self.pg.execute(
            """
            UPDATE system_users SET is_blacklisted = FALSE, blacklist_reason = NULL
            WHERE user_id = $1
        """,
            int(user_id),
        )

        # Invalidate Redis cache
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"blacklist:{user_id}")
            except Exception as e:
                print(f"Failed to invalidate blacklist cache: {e}")

        return result != "UPDATE 0"

    async def get_blacklisted_users(self) -> list[int]:
        """Get all blacklisted user IDs."""
        rows = await self.pg.fetch("""
            SELECT user_id FROM system_users WHERE is_blacklisted = TRUE
        """)
        return [r["user_id"] for r in rows]

    # =========================================================================
    # User premium (user_premium table)
    # =========================================================================

    async def has_premium(self, user_id: int) -> bool:
        """Check if user has active premium."""
        result = await self.pg.fetchval(
            """
            SELECT 1 FROM user_premium
            WHERE user_id = $1
            AND (expires_at IS NULL OR expires_at > NOW())
        """,
            int(user_id),
        )
        return result is not None

    async def get_premium(self, user_id: int) -> dict | None:
        """Get user's active premium info."""
        row = await self.pg.fetchrow(
            """
            SELECT tier, expires_at, source, created_at FROM user_premium
            WHERE user_id = $1
            AND (expires_at IS NULL OR expires_at > NOW())
            ORDER BY tier DESC
            LIMIT 1
        """,
            int(user_id),
        )
        return dict(row) if row else None

    async def grant_premium(self, user_id: int, tier: int = 1, expires_at: datetime = None, source: str = None) -> bool:
        """Grant premium to a user."""
        await self.ensure_user(user_id)
        await self.pg.execute(
            """
            INSERT INTO user_premium (user_id, tier, expires_at, source)
            VALUES ($1, $2, $3, $4)
        """,
            int(user_id),
            tier,
            expires_at,
            source,
        )
        return True

    async def revoke_premium(self, user_id: int) -> bool:
        """Revoke all premium from a user."""
        result = await self.pg.execute(
            """
            DELETE FROM user_premium WHERE user_id = $1
        """,
            int(user_id),
        )
        return result != "DELETE 0"

    # =========================================================================
    # Blocked Guilds
    # =========================================================================

    async def is_blocked_guild(self, guild_id: int) -> bool:
        if self.bot.redis and self.bot.redis.enabled:
            try:
                cached = await self.bot.redis.get(f"blocked_guild:{guild_id}")
                if cached is not None:
                    return cached
            except Exception:
                log.exception("is_blocked_guild failed")

        result = await self.pg.fetchval(
            """
            SELECT 1 FROM blocked_guilds WHERE guild_id = $1
        """,
            int(guild_id),
        )
        is_blocked = result is not None

        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.set(f"blocked_guild:{guild_id}", is_blocked, ttl=300)
            except Exception:
                log.exception("is_blocked_guild failed")

        return is_blocked

    async def block_guild(self, guild_id: int, reason: str = None, blocked_by: int = None) -> bool:
        await self.pg.execute(
            """
            INSERT INTO blocked_guilds (guild_id, reason, blocked_by)
            VALUES ($1, $2, $3)
            ON CONFLICT (guild_id) DO UPDATE SET
                reason = EXCLUDED.reason,
                blocked_by = EXCLUDED.blocked_by,
                created_at = NOW()
        """,
            int(guild_id),
            reason,
            blocked_by,
        )
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"blocked_guild:{guild_id}")
            except Exception:
                log.exception("block_guild failed")
        return True

    async def unblock_guild(self, guild_id: int) -> bool:
        result = await self.pg.execute(
            """
            DELETE FROM blocked_guilds WHERE guild_id = $1
        """,
            int(guild_id),
        )
        if self.bot.redis and self.bot.redis.enabled:
            try:
                await self.bot.redis.delete(f"blocked_guild:{guild_id}")
            except Exception:
                log.exception("unblock_guild failed")
        return result != "DELETE 0"

    async def get_blocked_guilds(self) -> list[dict]:
        rows = await self.pg.fetch("""
            SELECT guild_id, reason, blocked_by, created_at
            FROM blocked_guilds
            ORDER BY created_at DESC
        """)
        return [dict(r) for r in rows]

    # =========================================================================
    # Whitelisted Guilds (only whitelisted servers can use the bot)
    # =========================================================================

    # =========================================================================
    # Suggestions (Bloob support guild)
    # =========================================================================

    async def get_suggestion_config(self) -> dict:
        row = await self.pg.fetchrow("SELECT * FROM suggestion_config WHERE id = 1")
        if not row:
            await self.pg.execute("INSERT INTO suggestion_config (id) VALUES (1) ON CONFLICT DO NOTHING")
            row = await self.pg.fetchrow("SELECT * FROM suggestion_config WHERE id = 1")
        return (
            dict(row)
            if row
            else {
                "id": 1,
                "channel_id": 1555289057779523805,
                "threads_enabled": True,
            }
        )

    async def set_suggestion_threads(self, enabled: bool) -> bool:
        await self.pg.execute(
            """
            INSERT INTO suggestion_config (id, threads_enabled, updated_at)
            VALUES (1, $1, NOW())
            ON CONFLICT (id) DO UPDATE SET threads_enabled = $1, updated_at = NOW()
        """,
            enabled,
        )
        return True

    async def create_suggestion(self, author_id: int, command_name: str, explanation: str) -> dict | None:
        await self.ensure_user(author_id)
        row = await self.pg.fetchrow(
            """
            INSERT INTO suggestions (author_id, command_name, explanation)
            VALUES ($1, $2, $3)
            RETURNING *
        """,
            int(author_id),
            command_name,
            explanation,
        )
        return dict(row) if row else None

    async def update_suggestion(self, suggestion_id: int, **kwargs) -> dict | None:
        if not kwargs:
            return await self.get_suggestion(suggestion_id)
        cols = await checked_columns(self.pg, "suggestions", kwargs, protected=("id",))
        sets = []
        params = [suggestion_id]
        for i, (col, value) in enumerate(zip(cols, kwargs.values(), strict=True), 2):
            sets.append(f"{col} = ${i}")
            params.append(value)
        row = await self.pg.fetchrow(
            f"UPDATE suggestions SET {', '.join(sets)} WHERE id = $1 RETURNING *",
            *params,
        )
        return dict(row) if row else None

    async def get_suggestion(self, suggestion_id: int) -> dict | None:
        row = await self.pg.fetchrow("SELECT * FROM suggestions WHERE id = $1", int(suggestion_id))
        return dict(row) if row else None

    async def get_suggestion_by_message(self, message_id: int) -> dict | None:
        row = await self.pg.fetchrow(
            "SELECT * FROM suggestions WHERE message_id = $1",
            int(message_id),
        )
        return dict(row) if row else None

    async def set_suggestion_vote(self, suggestion_id: int, user_id: int, vote: int) -> dict | None:
        """Toggle or set a vote. Returns updated suggestion."""
        await self.ensure_user(user_id)
        existing = await self.pg.fetchval(
            """
            SELECT vote FROM suggestion_votes
            WHERE suggestion_id = $1 AND user_id = $2
        """,
            int(suggestion_id),
            int(user_id),
        )

        if existing == vote:
            await self.pg.execute(
                """
                DELETE FROM suggestion_votes WHERE suggestion_id = $1 AND user_id = $2
            """,
                int(suggestion_id),
                int(user_id),
            )
        else:
            await self.pg.execute(
                """
                INSERT INTO suggestion_votes (suggestion_id, user_id, vote)
                VALUES ($1, $2, $3)
                ON CONFLICT (suggestion_id, user_id) DO UPDATE SET vote = EXCLUDED.vote
            """,
                int(suggestion_id),
                int(user_id),
                int(vote),
            )

        counts = await self.pg.fetchrow(
            """
            SELECT
                COALESCE(SUM(CASE WHEN vote = 1 THEN 1 ELSE 0 END), 0) AS upvotes,
                COALESCE(SUM(CASE WHEN vote = -1 THEN 1 ELSE 0 END), 0) AS downvotes
            FROM suggestion_votes WHERE suggestion_id = $1
        """,
            int(suggestion_id),
        )
        return await self.update_suggestion(
            suggestion_id,
            upvotes=int(counts["upvotes"]),
            downvotes=int(counts["downvotes"]),
        )

    async def review_suggestion(self, suggestion_id: int, status: str, reviewer_id: int) -> dict | None:
        return await self.update_suggestion(
            suggestion_id,
            status=status,
            reviewed_by=int(reviewer_id),
            reviewed_at=datetime.utcnow(),
        )

    async def is_suggestion_blacklisted(self, user_id: int) -> bool:
        result = await self.pg.fetchval(
            "SELECT 1 FROM suggestion_blacklist WHERE user_id = $1",
            int(user_id),
        )
        return result is not None

    async def blacklist_suggestion_user(
        self, user_id: int, suggestion_id: int = None, reason: str = None, blacklisted_by: int = None
    ) -> bool:
        await self.ensure_user(user_id)
        await self.pg.execute(
            """
            INSERT INTO suggestion_blacklist (user_id, suggestion_id, reason, blacklisted_by)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (user_id) DO UPDATE SET
                suggestion_id = EXCLUDED.suggestion_id,
                reason = EXCLUDED.reason,
                blacklisted_by = EXCLUDED.blacklisted_by,
                created_at = NOW()
        """,
            int(user_id),
            suggestion_id,
            reason,
            blacklisted_by,
        )
        return True

    async def unblacklist_suggestion_user(self, user_id: int) -> bool:
        result = await self.pg.execute(
            "DELETE FROM suggestion_blacklist WHERE user_id = $1",
            int(user_id),
        )
        return result != "DELETE 0"

    async def get_suggestion_blacklist(self) -> list[dict]:
        rows = await self.pg.fetch("""
            SELECT * FROM suggestion_blacklist ORDER BY created_at DESC
        """)
        return [dict(r) for r in rows]
