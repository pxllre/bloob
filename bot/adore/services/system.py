import logging
from datetime import UTC, datetime, timedelta

from database.models.system import SystemModel
from handlers.parser import MAX_DURATION_SECONDS

log = logging.getLogger(__name__)

MAX_DURATION_DAYS = MAX_DURATION_SECONDS // 86400


class SystemService:
    def __init__(self, bot):
        self.bot = bot
        self.model = SystemModel(bot)

    # =========================================================================
    # Blacklisted Users
    # =========================================================================

    async def isblacklisteduser(self, user_id: str) -> bool:
        return await self.model.is_blacklisted(int(user_id))

    async def blacklistuser(self, user_id: str, reason: str = None) -> bool:
        return await self.model.blacklist_user(int(user_id), reason)

    async def unblacklistuser(self, user_id: str) -> bool:
        return await self.model.unblacklist_user(int(user_id))

    async def getblacklistedusers(self) -> list:
        ids = await self.model.get_blacklisted_users()
        return [str(uid) for uid in ids]

    # =========================================================================
    # Blocked / blacklisted servers
    # =========================================================================

    async def isblockedserver(self, server_id: str) -> bool:
        return await self.model.is_blocked_guild(int(server_id))

    async def blockserver(self, server_id: str, reason: str = None, blocked_by: int = None) -> bool:
        return await self.model.block_guild(int(server_id), reason, blocked_by)

    async def unblockserver(self, server_id: str) -> bool:
        return await self.model.unblock_guild(int(server_id))

    async def getblockedservers(self) -> list[dict]:
        return await self.model.get_blocked_guilds()

    # Back-compat aliases used by guild join / error handler
    async def isblacklistedserver(self, server_id: str) -> bool:
        return await self.isblockedserver(server_id)

    # =========================================================================
    # Whitelisted servers
    # =========================================================================

    # =========================================================================
    # Suggestions
    # =========================================================================

    async def get_suggestion_config(self) -> dict:
        return await self.model.get_suggestion_config()

    async def set_suggestion_threads(self, enabled: bool) -> bool:
        return await self.model.set_suggestion_threads(enabled)

    async def create_suggestion(self, author_id: int, command_name: str, explanation: str) -> dict | None:
        return await self.model.create_suggestion(author_id, command_name, explanation)

    async def update_suggestion(self, suggestion_id: int, **kwargs) -> dict | None:
        return await self.model.update_suggestion(suggestion_id, **kwargs)

    async def get_suggestion(self, suggestion_id: int) -> dict | None:
        return await self.model.get_suggestion(suggestion_id)

    async def get_suggestion_by_message(self, message_id: int) -> dict | None:
        return await self.model.get_suggestion_by_message(message_id)

    async def set_suggestion_vote(self, suggestion_id: int, user_id: int, vote: int) -> dict | None:
        return await self.model.set_suggestion_vote(suggestion_id, user_id, vote)

    async def review_suggestion(self, suggestion_id: int, status: str, reviewer_id: int) -> dict | None:
        return await self.model.review_suggestion(suggestion_id, status, reviewer_id)

    async def is_suggestion_blacklisted(self, user_id: int) -> bool:
        return await self.model.is_suggestion_blacklisted(user_id)

    async def blacklist_suggestion_user(
        self, user_id: int, suggestion_id: int = None, reason: str = None, blacklisted_by: int = None
    ) -> bool:
        return await self.model.blacklist_suggestion_user(user_id, suggestion_id, reason, blacklisted_by)

    async def unblacklist_suggestion_user(self, user_id: int) -> bool:
        return await self.model.unblacklist_suggestion_user(user_id)

    async def get_suggestion_blacklist(self) -> list[dict]:
        return await self.model.get_suggestion_blacklist()

    # =========================================================================
    # Premium users (user_premium table)
    # =========================================================================

    async def ispremium(self, user_id: str) -> bool:
        if await self.model.has_premium(int(user_id)):
            return True
        try:
            from utils.constants import PREMIUM_BOOST_GUILD_IDS, premium_role_ids

            uid = int(user_id)
            target_role_ids = premium_role_ids(self.bot)
            for guild in self.bot.guilds:
                member = guild.get_member(uid)
                if member and any(r.id in target_role_ids for r in member.roles):
                    return True
                if member and member.premium_since and guild.id in PREMIUM_BOOST_GUILD_IDS:
                    return True
        except Exception:
            log.exception("ispremium failed")
        return False

    async def getpremium(self, user_id: str) -> dict | None:
        return await self.model.get_premium(int(user_id))

    async def addpremium(
        self,
        user_id: str,
        expires_at: datetime = None,
        source: str = None,
        *,
        replace: bool = True,
    ) -> bool:
        if replace:
            await self.model.revoke_premium(int(user_id))
        return await self.model.grant_premium(int(user_id), tier=1, expires_at=expires_at, source=source)

    async def removepremium(self, user_id: str) -> bool:
        return await self.model.revoke_premium(int(user_id))

    @staticmethod
    def parse_premium_duration(flag: str | None) -> tuple[datetime | None, str]:
        """
        Parse duration flags into (expires_at, label).
        None expires_at = lifetime.
        """
        if not flag:
            return None, "lifetime"

        raw = flag.strip().lower().lstrip("-")
        now = datetime.now(UTC)

        presets = {
            "onetime": (None, "lifetime"),
            "lifetime": (None, "lifetime"),
            "monthly": (now + timedelta(days=30), "monthly"),
            "month": (now + timedelta(days=30), "monthly"),
            "weekly": (now + timedelta(days=7), "weekly"),
            "week": (now + timedelta(days=7), "weekly"),
        }
        if raw in presets:
            return presets[raw]

        digits = raw[:-1] if raw.endswith("d") else raw
        if digits.isdigit():
            days = int(digits)
            # Bounded so an absurd value can't overflow the datetime arithmetic
            if not 0 < days <= MAX_DURATION_DAYS:
                raise ValueError(f"Duration must be between **1** and **{MAX_DURATION_DAYS}** days")
            return now + timedelta(days=days), f"{days}d"

        raise ValueError(f"Invalid duration `{flag}`")
