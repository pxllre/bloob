import asyncio
from collections import defaultdict
from datetime import datetime, timedelta

import discord
from discord.ext import commands


class AntiNuke(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Track actions per user in the last minute
        self.user_actions = defaultdict(lambda: defaultdict(list))
        # Track everyone pings per user
        self.everyone_pings = defaultdict(list)

    def _cleanup_old_actions(self, guild_id: int, user_id: int, action_type: str):
        """Remove actions older than 1 minute"""
        now = datetime.utcnow()
        cutoff = now - timedelta(minutes=1)
        key = (guild_id, user_id)
        self.user_actions[key][action_type] = [
            timestamp for timestamp in self.user_actions[key][action_type] if timestamp > cutoff
        ]

    def _cleanup_old_pings(self, guild_id: int, user_id: int):
        """Remove everyone pings older than 1 minute"""
        now = datetime.utcnow()
        cutoff = now - timedelta(minutes=1)
        key = (guild_id, user_id)
        self.everyone_pings[key] = [timestamp for timestamp in self.everyone_pings[key] if timestamp > cutoff]

    async def _is_whitelisted(self, guild_id: int, user_id: int) -> bool:
        """Check if user is whitelisted from antinuke"""
        guild_id_str = str(guild_id)
        user_id_str = str(user_id)

        # Fake owner check (scalar field on guilds table)
        data = await self.bot.guildsdb.get(guild_id_str)
        fakeowner = data.get("fakeowner")
        if fakeowner and int(fakeowner) == user_id:
            return True

        # Security admins are automatically immune (normalized table)
        if await self.bot.guildsdb.is_security_admin(guild_id_str, user_id_str):
            return True

        # Check explicit antinuke whitelist (normalized table)
        if await self.bot.guildsdb.is_security_whitelisted(guild_id_str, user_id_str):
            return True

        return False

    async def _execute_punishment(
        self, guild: discord.Guild, user: discord.Member, punishment: str, reason: str, module: str
    ):
        """Execute the punishment on the user, and save it for the dashboard's Security › Logs"""
        done = False
        try:
            if punishment == "strip":
                # Remove all roles except @everyone
                roles_to_remove = [role for role in user.roles if role != guild.default_role and not role.managed]
                if roles_to_remove:
                    await user.remove_roles(*roles_to_remove, reason=reason)
            elif punishment == "kick":
                await user.kick(reason=reason)
            elif punishment == "ban":
                await user.ban(reason=reason)
            done = True
        except discord.HTTPException:
            pass
        await self.bot.guildsdb.add_security_log(guild.id, "antinuke", module, user.id, punishment, done)

    async def _check_action_limit(self, guild: discord.Guild, user: discord.Member, action_type: str, config: dict):
        """Check if user exceeded action limit and execute punishment if so"""
        if not config.get("enabled", False):
            return False

        # Check if user is whitelisted
        if await self._is_whitelisted(guild.id, user.id):
            return False

        # The owner, and the bot itself (its own bans, kicks and backup loads show it as the actor)
        if user.id in (guild.owner_id, self.bot.user.id):
            return False

        # Clean up old actions and add current action
        key = (guild.id, user.id)
        self._cleanup_old_actions(guild.id, user.id, action_type)
        self.user_actions[key][action_type].append(datetime.utcnow())

        # Check if limit exceeded
        limit = config.get("limit", 3)
        if len(self.user_actions[key][action_type]) >= limit:
            punishment = config.get("punishment", "strip")
            reason = f"Antinuke: {action_type} limit exceeded ({limit})"

            # Execute punishment in background
            asyncio.create_task(self._execute_punishment(guild, user, punishment, reason, action_type))

            # Clear the user's actions for this type
            self.user_actions[key][action_type] = []
            return True

        return False

    async def _get_security_row(self, guild_id: int) -> dict:
        """Get the guild_security row from normalized table."""
        row = await self.bot.guildsdb.get_security(str(guild_id))
        return row or {}

    @commands.Cog.listener()
    async def on_guild_role_create(self, role: discord.Role):
        """Monitor role creation"""
        guild = role.guild
        security = await self._get_security_row(guild.id)
        if not security.get("antinuke_enabled"):
            return
        role_config = security.get("anti_role_create") or {"enabled": False, "limit": 3, "punishment": "strip"}

        if not role_config.get("enabled", False):
            return

        try:
            await asyncio.sleep(0.5)
            async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.role_create):
                if entry.target.id == role.id:
                    user = guild.get_member(entry.user.id)
                    if user:
                        await self._check_action_limit(guild, user, "role_create", role_config)
                    break
        except (discord.Forbidden, discord.NotFound):
            pass

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role):
        """Monitor role deletion"""
        guild = role.guild
        security = await self._get_security_row(guild.id)
        if not security.get("antinuke_enabled"):
            return
        role_config = security.get("anti_role_delete") or {"enabled": False, "limit": 3, "punishment": "strip"}

        if not role_config.get("enabled", False):
            return

        try:
            await asyncio.sleep(0.5)
            async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.role_delete):
                if entry.target.id == role.id:
                    user = guild.get_member(entry.user.id)
                    if user:
                        await self._check_action_limit(guild, user, "role_delete", role_config)
                    break
        except (discord.Forbidden, discord.NotFound):
            pass

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        """Monitor kicks and bans"""
        guild = member.guild
        security = await self._get_security_row(guild.id)
        if not security.get("antinuke_enabled"):
            return
        kick_config = security.get("anti_kick") or {"enabled": False, "limit": 3, "punishment": "strip"}
        ban_config = security.get("anti_ban") or {"enabled": False, "limit": 3, "punishment": "strip"}

        if not kick_config.get("enabled", False) and not ban_config.get("enabled", False):
            return

        try:
            await asyncio.sleep(0.5)
            async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.kick):
                try:
                    target = entry.target
                    if target and getattr(target, "id", None) == member.id:
                        user = guild.get_member(entry.user.id)
                        if user and kick_config.get("enabled", False):
                            await self._check_action_limit(guild, user, "kick", kick_config)
                        return
                except (TypeError, AttributeError):
                    continue

            async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.ban):
                try:
                    target = entry.target
                    if target and getattr(target, "id", None) == member.id:
                        user = guild.get_member(entry.user.id)
                        if user and ban_config.get("enabled", False):
                            await self._check_action_limit(guild, user, "ban", ban_config)
                        return
                except (TypeError, AttributeError):
                    continue
        except (discord.Forbidden, discord.NotFound, TypeError, AttributeError):
            pass

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel):
        """Monitor channel creation"""
        guild = channel.guild
        security = await self._get_security_row(guild.id)
        if not security.get("antinuke_enabled"):
            return
        channel_config = security.get("anti_channel_create") or {"enabled": False, "limit": 3, "punishment": "strip"}

        if not channel_config.get("enabled", False):
            return

        try:
            await asyncio.sleep(0.5)
            async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.channel_create):
                if entry.target.id == channel.id:
                    user = guild.get_member(entry.user.id)
                    if user:
                        await self._check_action_limit(guild, user, "channel_create", channel_config)
                    break
        except (discord.Forbidden, discord.NotFound):
            pass

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):
        """Monitor channel deletion"""
        guild = channel.guild
        security = await self._get_security_row(guild.id)
        if not security.get("antinuke_enabled"):
            return
        channel_config = security.get("anti_channel_delete") or {"enabled": False, "limit": 3, "punishment": "strip"}

        if not channel_config.get("enabled", False):
            return

        try:
            await asyncio.sleep(0.5)
            async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.channel_delete):
                if entry.target.id == channel.id:
                    user = guild.get_member(entry.user.id)
                    if user:
                        await self._check_action_limit(guild, user, "channel_delete", channel_config)
                    break
        except (discord.Forbidden, discord.NotFound):
            pass

    @commands.Cog.listener()
    async def on_webhooks_update(self, channel):
        """Monitor webhook creation/deletion"""
        guild = channel.guild
        security = await self._get_security_row(guild.id)
        if not security.get("antinuke_enabled"):
            return
        webhook_config = security.get("anti_webhook_create") or {"enabled": False, "limit": 3, "punishment": "strip"}

        if not webhook_config.get("enabled", False):
            return

        try:
            await asyncio.sleep(0.5)
            now = datetime.utcnow()
            async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.webhook_create):
                target_channel_id = getattr(entry.target, "channel_id", None)
                if target_channel_id and target_channel_id != channel.id:
                    continue
                entry_time = entry.created_at.replace(tzinfo=None) if entry.created_at.tzinfo else entry.created_at
                if (now - entry_time).total_seconds() > 60:
                    continue
                user = guild.get_member(entry.user.id)
                if user:
                    await self._check_action_limit(guild, user, "webhook_create", webhook_config)
                break

            async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.webhook_delete):
                target_channel_id = getattr(entry.target, "channel_id", None)
                if target_channel_id and target_channel_id != channel.id:
                    continue
                entry_time = entry.created_at.replace(tzinfo=None) if entry.created_at.tzinfo else entry.created_at
                if (now - entry_time).total_seconds() > 60:
                    continue
                user = guild.get_member(entry.user.id)
                if user:
                    await self._check_action_limit(guild, user, "webhook_delete", webhook_config)
                break
        except (discord.Forbidden, discord.NotFound):
            pass

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """Monitor everyone pings"""
        if not message.guild or message.author.bot or not message.mention_everyone:
            return

        guild = message.guild
        security = await self._get_security_row(guild.id)
        if not security.get("antinuke_enabled"):
            return
        # `/antinuke everyone` stores its config in the anti_emoji_delete column.
        everyone_config = security.get("anti_emoji_delete") or {"enabled": False, "limit": 3, "punishment": "strip"}

        if not everyone_config.get("enabled", False):
            return

        if await self._is_whitelisted(guild.id, message.author.id):
            return

        if message.author.id == guild.owner_id:
            return

        key = (guild.id, message.author.id)
        self._cleanup_old_pings(guild.id, message.author.id)
        self.everyone_pings[key].append(datetime.utcnow())

        limit = everyone_config.get("limit", 3)
        if len(self.everyone_pings[key]) >= limit:
            punishment = everyone_config.get("punishment", "strip")
            reason = f"Antinuke: everyone ping limit exceeded ({limit})"
            asyncio.create_task(self._execute_punishment(guild, message.author, punishment, reason, "everyone"))
            self.everyone_pings[key] = []

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        """Monitor dangerous permission grants"""
        guild = after.guild
        security = await self._get_security_row(guild.id)
        if not security.get("antinuke_enabled"):
            return

        # Use anti_emoji_delete as permissions config placeholder
        # In practice, permissions monitoring may use a dedicated guild scalar
        data = await self.bot.guildsdb.get(str(guild.id))
        perms_config = data.get("antinuke_permissions") or {"enabled": False, "limit": 3, "punishment": "strip"}

        if not perms_config.get("enabled", False):
            return

        before_perms = before.guild_permissions
        after_perms = after.guild_permissions

        dangerous_perms = ["administrator", "manage_guild"]
        perms_added = []

        for perm in dangerous_perms:
            if not getattr(before_perms, perm, False) and getattr(after_perms, perm, False):
                perms_added.append(perm)

        if not perms_added:
            return

        try:
            await asyncio.sleep(0.5)
            async for entry in guild.audit_logs(limit=5, action=discord.AuditLogAction.member_role_update):
                if entry.target.id == after.id:
                    user = guild.get_member(entry.user.id)
                    if user:
                        await self._check_action_limit(guild, user, "dangerous_perms", perms_config)
                    break
        except (discord.Forbidden, discord.NotFound):
            pass

    @commands.Cog.listener()
    async def on_guild_update(self, before: discord.Guild, after: discord.Guild):
        """Monitor vanity URL changes"""
        if before.vanity_url_code == after.vanity_url_code:
            return

        security = await self._get_security_row(after.id)
        if not security.get("antinuke_enabled"):
            return

        data = await self.bot.guildsdb.get(str(after.id))
        vanity_config = data.get("antinuke_vanity") or {"enabled": False, "punishment": "strip"}

        if not vanity_config.get("enabled", False):
            return

        try:
            await asyncio.sleep(0.5)
            async for entry in after.audit_logs(limit=5, action=discord.AuditLogAction.guild_update):
                # Confirm this audit entry changed the vanity URL
                changed_vanity = hasattr(entry.after, "vanity_url_code") or hasattr(entry.before, "vanity_url_code")
                if not changed_vanity and entry.created_at:
                    # Fallback: recent guild_update around vanity change
                    if (datetime.utcnow() - entry.created_at.replace(tzinfo=None)).total_seconds() > 10:
                        continue
                    changed_vanity = True

                if not changed_vanity:
                    continue

                user = after.get_member(entry.user.id) if entry.user else None
                if not user or user.bot or user.id == self.bot.user.id:
                    break

                if user.id == after.owner_id:
                    break

                if await self._is_whitelisted(after.id, user.id):
                    break

                # Restore previous vanity URL when possible
                if before.vanity_url_code is not None:
                    try:
                        await after.edit(
                            vanity_code=before.vanity_url_code,
                            reason="Antinuke: unauthorized vanity URL change reverted",
                        )
                    except (discord.Forbidden, discord.HTTPException):
                        pass

                punishment = vanity_config.get("punishment", "strip")
                reason = "Antinuke: unauthorized vanity URL change"
                asyncio.create_task(self._execute_punishment(after, user, punishment, reason, "vanity"))
                break
        except (discord.Forbidden, discord.NotFound):
            pass


async def setup(bot: commands.Bot):
    await bot.add_cog(AntiNuke(bot))
