from database.models.user import UserModel


class UserService:
    """Service for handling user-related operations using PostgreSQL."""

    def __init__(self, bot):
        self.bot = bot
        self.model: UserModel = UserModel(bot)

    # ==================== ROLEPLAY INTERACTIONS ====================

    async def get_roleplay_count(self, user_id: str, target_id: str, action: str) -> int:
        """Get the number of times a user has performed a specific action on a target."""
        return await self.model.get_roleplay_count(user_id, target_id, action)

    async def get_roleplay_stats(self, user_id: str, action: str = None) -> dict:
        """Get roleplay statistics for a user."""
        stats = await self.model.get_roleplay_stats(user_id)
        if action:
            return stats.get(action, {"count": 0, "targets": {}})
        return stats

    async def get_total_roleplay_count(self, user_id: str, action: str) -> int:
        """Get the total number of times a user has performed a specific action."""
        return await self.model.get_total_roleplay_count(user_id, action)

    # ==================== USER PROFILE MANAGEMENT ====================

    # ==================== AFK SYSTEM ====================

    async def set_afk(self, user_id: str, reason: str = None, since: int = None) -> bool:
        """Set a user as AFK"""
        return await self.model.set_afk(user_id, reason)

    async def get_afk(self, user_id: str) -> dict:
        """Get a user's AFK status"""
        afk = await self.model.get_afk(user_id)
        if afk:
            return afk
        return {"enabled": False, "reason": None, "since": None}

    # ==================== REMINDERS ====================

    async def add_reminder(self, user_id: str, reminder_data: dict) -> bool:
        """Add a reminder for a user"""
        from datetime import datetime

        expires_at = reminder_data.get("expires_at")
        if isinstance(expires_at, float) or isinstance(expires_at, int):
            expires_at = datetime.fromtimestamp(expires_at)

        reminder_id = await self.model.add_reminder(
            user_id,
            reminder_data["reminder_text"],
            expires_at,
            reminder_data.get("channel_id"),
            reminder_data.get("guild_id"),
            reminder_data.get("message_id"),
        )
        return reminder_id != -1

    # ==================== ALIASES ====================

    async def remove_alias(self, user_id: str, alias: str) -> bool:
        """Remove a command alias for a user"""
        return await self.model.delete_alias(user_id, alias)

    async def get_aliases(self, user_id: str) -> dict:
        """Get all aliases for a user"""
        return await self.model.get_aliases(user_id)
