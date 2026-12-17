"""PostgreSQL model for the anonymous phone system."""

from __future__ import annotations

import random
import re

USERNAME_RE = re.compile(r"^[a-zA-Z0-9]{4,12}$")


class PhoneModel:
    """Phone profiles, guild lines, bans, and blocks."""

    def __init__(self, bot):
        self.bot = bot

    @property
    def pg(self):
        return self.bot.pg

    async def _ensure_system_user(self, user_id: int) -> None:
        await self.pg.execute(
            """
            INSERT INTO system_users (user_id)
            VALUES ($1)
            ON CONFLICT (user_id) DO UPDATE SET last_seen = NOW()
            """,
            int(user_id),
        )

    async def _generate_phone_id(self) -> int:
        for _ in range(64):
            phone_id = random.randint(10000, 99999)
            exists = await self.pg.fetchval("SELECT 1 FROM phone_users WHERE phone_id = $1", phone_id)
            if not exists:
                return phone_id
        raise RuntimeError("Unable to allocate a unique phone id")

    async def ensure_user(self, user_id: int) -> dict:
        await self._ensure_system_user(user_id)
        row = await self.pg.fetchrow("SELECT * FROM phone_users WHERE user_id = $1", int(user_id))
        if row:
            return dict(row)

        phone_id = await self._generate_phone_id()
        await self.pg.execute(
            """
            INSERT INTO phone_users (user_id, phone_id, enabled)
            VALUES ($1, $2, TRUE)
            ON CONFLICT (user_id) DO NOTHING
            """,
            int(user_id),
            phone_id,
        )
        row = await self.pg.fetchrow("SELECT * FROM phone_users WHERE user_id = $1", int(user_id))
        return dict(row)

    async def get_by_user(self, user_id: int) -> dict | None:
        row = await self.pg.fetchrow("SELECT * FROM phone_users WHERE user_id = $1", int(user_id))
        return dict(row) if row else None

    async def get_by_phone_id(self, phone_id: int) -> dict | None:
        row = await self.pg.fetchrow("SELECT * FROM phone_users WHERE phone_id = $1", int(phone_id))
        return dict(row) if row else None

    async def resolve_target(self, token: str) -> dict | None:
        """Resolve a phone id or Discord user id to a phone profile."""
        token = (token or "").strip().lstrip("#")
        if not token.isdigit():
            return None
        value = int(token)
        if 10000 <= value <= 99999:
            profile = await self.get_by_phone_id(value)
            if profile:
                return profile
        return await self.get_by_user(value) or await self.ensure_user(value)

    def is_receiving(self, profile: dict | None) -> bool:
        """Userphone is enabled by default when no profile exists."""
        if profile is None:
            return True
        if profile.get("banned"):
            return False
        # Explicit False only - NULL/missing still means receiving on
        return profile.get("enabled") is not False

    async def set_enabled(self, user_id: int, enabled: bool) -> dict:
        await self.ensure_user(user_id)
        await self.pg.execute(
            """
            UPDATE phone_users
            SET enabled = $2, updated_at = NOW()
            WHERE user_id = $1
            """,
            int(user_id),
            bool(enabled),
        )
        row = await self.get_by_user(user_id)
        return dict(row) if row else {"user_id": int(user_id), "enabled": bool(enabled)}

    async def set_missed(self, user_id: int, missed: bool) -> None:
        """A missed random call stops new ones until the person makes a call."""
        await self.ensure_user(user_id)
        await self.pg.execute(
            "UPDATE phone_users SET missed_call = $2, updated_at = NOW() WHERE user_id = $1",
            int(user_id),
            bool(missed),
        )

    async def set_username(self, user_id: int, username: str) -> dict:
        profile = await self.ensure_user(user_id)
        username = username.strip()
        if not USERNAME_RE.fullmatch(username):
            raise ValueError("Username must be **4-12** letters or numbers only")

        taken = await self.pg.fetchval(
            """
            SELECT 1 FROM phone_users
            WHERE lower(username) = lower($1) AND user_id <> $2
            """,
            username,
            int(user_id),
        )
        if taken:
            raise ValueError("That username is **already taken**")

        await self.pg.execute(
            """
            UPDATE phone_users
            SET username = $2, updated_at = NOW()
            WHERE user_id = $1
            """,
            int(user_id),
            username,
        )
        profile["username"] = username
        return profile

    async def touch_call(self, user_id: int) -> None:
        await self.ensure_user(user_id)
        await self.pg.execute(
            """
            UPDATE phone_users
            SET last_call_at = NOW(), updated_at = NOW()
            WHERE user_id = $1
            """,
            int(user_id),
        )

    async def increment_calls(self, user_id: int) -> None:
        await self.ensure_user(user_id)
        await self.pg.execute(
            """
            UPDATE phone_users
            SET total_calls = COALESCE(total_calls, 0) + 1,
                last_call_at = NOW(),
                updated_at = NOW()
            WHERE user_id = $1
            """,
            int(user_id),
        )

    async def increment_hangups(self, user_id: int) -> None:
        await self.ensure_user(user_id)
        await self.pg.execute(
            """
            UPDATE phone_users
            SET total_hangups = COALESCE(total_hangups, 0) + 1,
                last_call_at = NOW(),
                updated_at = NOW()
            WHERE user_id = $1
            """,
            int(user_id),
        )

    async def is_banned(self, user_id: int) -> bool:
        profile = await self.get_by_user(user_id)
        return bool(profile and profile.get("banned"))

    async def ban(self, user_id: int, reason: str | None, banned_by: int) -> dict:
        profile = await self.ensure_user(user_id)
        await self.pg.execute(
            """
            UPDATE phone_users
            SET banned = TRUE,
                ban_reason = $2,
                banned_at = NOW(),
                banned_by = $3,
                enabled = FALSE,
                updated_at = NOW()
            WHERE user_id = $1
            """,
            int(user_id),
            reason,
            int(banned_by),
        )
        profile.update(
            {
                "banned": True,
                "ban_reason": reason,
                "banned_by": banned_by,
                "enabled": False,
            }
        )
        return profile

    async def unban(self, user_id: int) -> dict | None:
        profile = await self.get_by_user(user_id)
        if not profile:
            return None
        await self.pg.execute(
            """
            UPDATE phone_users
            SET banned = FALSE,
                ban_reason = NULL,
                banned_at = NULL,
                banned_by = NULL,
                enabled = TRUE,
                updated_at = NOW()
            WHERE user_id = $1
            """,
            int(user_id),
        )
        profile.update(
            {
                "banned": False,
                "ban_reason": None,
                "banned_at": None,
                "banned_by": None,
                "enabled": True,
            }
        )
        return profile

    async def add_warn(self, user_id: int, reason: str, warned_by: int) -> dict:
        await self.ensure_user(user_id)
        row = await self.pg.fetchrow(
            """
            INSERT INTO phone_warns (user_id, reason, warned_by)
            VALUES ($1, $2, $3)
            RETURNING *
            """,
            int(user_id),
            reason,
            int(warned_by),
        )
        return dict(row)

    async def warn_count(self, user_id: int) -> int:
        return int(
            await self.pg.fetchval(
                "SELECT COUNT(*) FROM phone_warns WHERE user_id = $1",
                int(user_id),
            )
            or 0
        )

    async def block(self, blocker_id: int, blocked_id: int) -> bool:
        if blocker_id == blocked_id:
            return False
        await self._ensure_system_user(blocker_id)
        await self._ensure_system_user(blocked_id)
        await self.ensure_user(blocker_id)
        await self.ensure_user(blocked_id)
        await self.pg.execute(
            """
            INSERT INTO phone_blocks (blocker_id, blocked_id)
            VALUES ($1, $2)
            ON CONFLICT DO NOTHING
            """,
            int(blocker_id),
            int(blocked_id),
        )
        return True

    async def unblock(self, blocker_id: int, blocked_id: int) -> bool:
        result = await self.pg.execute(
            """
            DELETE FROM phone_blocks
            WHERE blocker_id = $1 AND blocked_id = $2
            """,
            int(blocker_id),
            int(blocked_id),
        )
        return result != "DELETE 0"

    async def is_blocked_either(self, user_a: int, user_b: int) -> bool:
        return bool(
            await self.pg.fetchval(
                """
                SELECT 1 FROM phone_blocks
                WHERE (blocker_id = $1 AND blocked_id = $2)
                   OR (blocker_id = $2 AND blocked_id = $1)
                """,
                int(user_a),
                int(user_b),
            )
        )

    async def list_blocks(self, blocker_id: int) -> list[dict]:
        rows = await self.pg.fetch(
            """
            SELECT b.blocked_id, p.phone_id, p.username, b.created_at
            FROM phone_blocks b
            LEFT JOIN phone_users p ON p.user_id = b.blocked_id
            WHERE b.blocker_id = $1
            ORDER BY b.created_at DESC
            """,
            int(blocker_id),
        )
        return [dict(r) for r in rows]

    async def set_blocks(self, blocker_id: int, phone_ids: set[int]) -> tuple[int, int, list[int]]:
        """Make the block list exactly ``phone_ids``. Returns (blocked, unblocked, unknown ids)."""
        current = {
            int(r["phone_id"]): int(r["blocked_id"]) for r in await self.list_blocks(blocker_id) if r["phone_id"]
        }
        unknown: list[int] = []
        added = 0
        for phone_id in sorted(phone_ids - set(current)):
            profile = await self.get_by_phone_id(phone_id)
            if not profile or int(profile["user_id"]) == int(blocker_id):
                unknown.append(phone_id)
                continue
            await self.block(blocker_id, int(profile["user_id"]))
            added += 1
        removed = 0
        for phone_id in set(current) - phone_ids:
            if await self.unblock(blocker_id, current[phone_id]):
                removed += 1
        return added, removed, unknown

    async def ensure_guild(self, guild_id: int) -> None:
        await self.pg.execute(
            """
            INSERT INTO guilds (guild_id)
            VALUES ($1)
            ON CONFLICT (guild_id) DO NOTHING
            """,
            int(guild_id),
        )

    async def get_guild_phone(self, guild_id: int) -> dict | None:
        row = await self.pg.fetchrow("SELECT * FROM guild_phone WHERE guild_id = $1", int(guild_id))
        return dict(row) if row else None

    async def set_guild_phone(
        self,
        guild_id: int,
        *,
        channel_id: int | None = None,
        enabled: bool | None = None,
        clear_channel: bool = False,
    ) -> dict:
        await self.ensure_guild(guild_id)
        current = await self.get_guild_phone(guild_id) or {}

        new_channel = current.get("channel_id")
        if clear_channel:
            new_channel = None
        elif channel_id is not None:
            new_channel = int(channel_id)

        new_enabled = current.get("enabled", False) if enabled is None else enabled

        await self.pg.execute(
            """
            INSERT INTO guild_phone (guild_id, channel_id, enabled)
            VALUES ($1, $2, $3)
            ON CONFLICT (guild_id) DO UPDATE
            SET channel_id = EXCLUDED.channel_id,
                enabled = EXCLUDED.enabled,
                updated_at = NOW()
            """,
            int(guild_id),
            new_channel,
            bool(new_enabled),
        )
        return await self.get_guild_phone(guild_id)

    async def get_configured_guilds(self, exclude_guild_id: int | None = None) -> list[dict]:
        if exclude_guild_id is None:
            rows = await self.pg.fetch(
                """
                SELECT * FROM guild_phone
                WHERE channel_id IS NOT NULL AND enabled = TRUE
                """
            )
        else:
            rows = await self.pg.fetch(
                """
                SELECT * FROM guild_phone
                WHERE channel_id IS NOT NULL
                  AND enabled = TRUE
                  AND guild_id <> $1
                """,
                int(exclude_guild_id),
            )
        return [dict(r) for r in rows]

    @staticmethod
    def display_name(profile: dict) -> str:
        phone_id = profile.get("phone_id")
        username = profile.get("username")
        if username:
            return f"{username}#{phone_id}"
        return f"Bloob user#{phone_id}"
