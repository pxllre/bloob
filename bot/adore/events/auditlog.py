import asyncio
import logging
import time
from datetime import UTC, datetime

import discord
from discord.ext import commands
from services import logs

log = logging.getLogger("bloob.auditlog")


class AuditLogEvents(commands.Cog):
    """Turns bans, kicks and timeouts done outside bloob into mod cases, and handles boosts."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Actions performed by the bot's own commands are logged directly by
        # those commands (with the real invoker as moderator). We mark them here
        # so the audit log listener skips the duplicate event instead of doing a
        # wasted audit-log fetch and mis-attributing the case to the bot.
        # Key: "{guild_id}:{target_id}:{action}" -> monotonic timestamp.
        self._handled = {}
        self._handled_ttl = 30  # seconds

    def mark_handled(self, guild_id: int, target_id: int, action: str):
        """Mark an action as already logged by a command, so the listener skips it."""
        self._handled[f"{guild_id}:{target_id}:{action}"] = time.monotonic()

    def unmark_handled(self, guild_id: int, target_id: int, action: str):
        """Remove a mark (e.g. if the command's action failed)."""
        self._handled.pop(f"{guild_id}:{target_id}:{action}", None)

    def is_handled(self, guild_id: int, target_id: int, action: str) -> bool:
        """Return True (once) if this action was already logged by a command."""
        key = f"{guild_id}:{target_id}:{action}"
        ts = self._handled.pop(key, None)
        return ts is not None and (time.monotonic() - ts) <= self._handled_ttl

    def is_boost_handled(self, guild_id: int, user_id: int) -> bool:
        """Check if a boost was already handled recently (within 15s) without removing the mark."""
        key = f"boost:{guild_id}:{user_id}"
        ts = self._handled.get(key)
        return ts is not None and (time.monotonic() - ts) <= 15

    def mark_boost_handled(self, guild_id: int, user_id: int):
        """Mark a boost as handled."""
        self._handled[f"boost:{guild_id}:{user_id}"] = time.monotonic()

    async def get_audit_entry(
        self, guild: discord.Guild, action: discord.AuditLogAction, target_id: int
    ) -> discord.AuditLogEntry | None:
        """Get the most recent audit log entry for an action."""
        await asyncio.sleep(0.5)
        try:
            now_ts = datetime.now(UTC).timestamp()
            async for entry in guild.audit_logs(limit=5, action=action):
                try:
                    target = entry.target
                    if target and getattr(target, "id", None) == target_id:
                        if now_ts - entry.created_at.timestamp() < 10:
                            return entry
                except (TypeError, AttributeError):
                    continue
        except (discord.Forbidden, discord.NotFound, discord.HTTPException, OSError, TypeError, AttributeError):
            pass
        return None

    # ==================== DISCORD AUDIT LOG LISTENERS ====================
    # For native Discord actions (ban, kick, timeout, etc.)

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User):
        # Skip actions already logged by a bot command (ban, softban)
        if self.is_handled(guild.id, user.id, "ban"):
            return

        entry = await self.get_audit_entry(guild, discord.AuditLogAction.ban, user.id)
        if not entry:
            return

        await self.bot.moderation.add_case_and_log(guild, "ban", entry.user, user, entry.reason)

    @commands.Cog.listener()
    async def on_member_unban(self, guild: discord.Guild, user: discord.User):
        # Skip actions already logged by a bot command (unban, softban)
        if self.is_handled(guild.id, user.id, "unban"):
            return

        entry = await self.get_audit_entry(guild, discord.AuditLogAction.unban, user.id)
        if not entry:
            return

        await self.bot.moderation.add_case_and_log(guild, "unban", entry.user, user, entry.reason)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        """Handles kick detection via audit log."""
        # Skip kicks already logged by a bot command
        if self.is_handled(member.guild.id, member.id, "kick"):
            return

        entry = await self.get_audit_entry(member.guild, discord.AuditLogAction.kick, member.id)
        if not entry:
            return

        await self.bot.moderation.add_case_and_log(member.guild, "kick", entry.user, member, entry.reason)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        """Handles timeout changes and boost detection."""
        # Boost started (first boost)
        if before.premium_since is None and after.premium_since is not None:
            # Skip if already handled by on_message
            if not self.is_boost_handled(after.guild.id, after.id):
                self.mark_boost_handled(after.guild.id, after.id)
                # Track boost gain first so boost_count in message reflects the current boost
                try:
                    success = await self.bot.usersdb.track_boost_event(str(after.guild.id), str(after.id), "gained")
                    if not success:
                        log.error(f"[BOOST] Failed to track boost gain for user {after.id} in guild {after.guild.id}")
                except Exception as e:
                    log.error(f"[BOOST] Error tracking boost gain for user {after.id} in guild {after.guild.id}: {e}")

                await self._send_boost_message(after)
                # Award configured boost award role
                await self._sync_boost_award(after, boosting=True)
                # Sync premium access for boosters in the support guild
                await self._sync_boost_premium(after, boosting=True)

        # Boost lost
        elif before.premium_since is not None and after.premium_since is None:
            # Remove configured boost award role
            await self._sync_boost_award(after, boosting=False)
            # Remove premium access previously granted for boosting
            await self._sync_boost_premium(after, boosting=False)
            # Track boost loss
            try:
                active_count = await self.bot.usersdb.get_user_boost_count(str(after.guild.id), str(after.id))
                losses_to_record = max(1, active_count)
                for _ in range(losses_to_record):
                    await self.bot.usersdb.track_boost_event(str(after.guild.id), str(after.id), "lost")
            except Exception as e:
                log.error(f"[BOOST] Error tracking boost loss for user {after.id} in guild {after.guild.id}: {e}")

        # Premium role changes (PREMIUM_ROLE_ID from .env + PREMIUM_ROLE_IDS)
        from utils.constants import premium_role_ids

        before_role_ids = {r.id for r in before.roles}
        after_role_ids = {r.id for r in after.roles}
        target_premium_roles = premium_role_ids(self.bot)

        if (after_role_ids - before_role_ids) & target_premium_roles:
            try:
                if await self.bot.system.isblacklisteduser(str(after.id)):
                    return
                current = await self.bot.system.getpremium(str(after.id))
                if not current:
                    await self.bot.system.addpremium(str(after.id), source="role", replace=False)
                    log.info(f"[PREMIUM ROLE] Granted premium to {after} ({after.id}) from role update")
            except Exception as e:
                log.error(f"[PREMIUM ROLE] Error granting premium for role update: {e}")

        elif (before_role_ids - after_role_ids) & target_premium_roles:
            if not (after_role_ids & target_premium_roles):
                try:
                    current = await self.bot.system.getpremium(str(after.id))
                    if current and current.get("source") in ("role", "boost"):
                        await self.bot.system.removepremium(str(after.id))
                        log.info(f"[PREMIUM ROLE] Removed premium from {after} ({after.id}) after role removed")
                except Exception as e:
                    log.error(f"[PREMIUM ROLE] Error removing premium for role update: {e}")

        # Timeout added
        if before.timed_out_until is None and after.timed_out_until is not None:
            # Skip timeouts already logged by a bot command
            if self.is_handled(after.guild.id, after.id, "timeout"):
                return

            entry = await self.get_audit_entry(after.guild, discord.AuditLogAction.member_update, after.id)
            if not entry:
                return

            # Calculate duration
            duration = None
            if after.timed_out_until:
                delta = after.timed_out_until - datetime.now(after.timed_out_until.tzinfo)
                total_seconds = int(delta.total_seconds())
                if total_seconds > 0:
                    if total_seconds >= 86400:
                        duration = f"{total_seconds // 86400}d"
                    elif total_seconds >= 3600:
                        duration = f"{total_seconds // 3600}h"
                    elif total_seconds >= 60:
                        duration = f"{total_seconds // 60}m"
                    else:
                        duration = f"{total_seconds}s"

            await self.bot.moderation.add_case_and_log(
                after.guild, "timeout", entry.user, after, entry.reason, duration
            )

        # Timeout removed
        elif before.timed_out_until is not None and after.timed_out_until is None:
            # Skip untimeouts already logged by a bot command
            if self.is_handled(after.guild.id, after.id, "untimeout"):
                return

            entry = await self.get_audit_entry(after.guild, discord.AuditLogAction.member_update, after.id)
            if not entry:
                return

            await self.bot.moderation.add_case_and_log(after.guild, "untimeout", entry.user, after, entry.reason)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """Handle Discord system boost messages (supports 1st, 2nd, and subsequent boosts)."""
        if not message.guild:
            return

        BOOST_MESSAGE_TYPES = (
            discord.MessageType.premium_guild_subscription,
            discord.MessageType.premium_guild_tier_1,
            discord.MessageType.premium_guild_tier_2,
            discord.MessageType.premium_guild_tier_3,
        )
        if message.type not in BOOST_MESSAGE_TYPES:
            return

        member = message.author
        if not isinstance(member, discord.Member):
            member = message.guild.get_member(message.author.id)
            if not member:
                try:
                    member = await message.guild.fetch_member(message.author.id)
                except (discord.NotFound, discord.HTTPException):
                    member = None
        if not member:
            return

        # Deduplication check: skip if already handled (e.g. by on_member_update just now)
        if self.is_boost_handled(message.guild.id, member.id):
            return

        self.mark_boost_handled(message.guild.id, member.id)

        # Determine how many boosts were gained in this transaction
        boost_count_added = 1
        if message.content and message.content.strip().isdigit():
            try:
                boost_count_added = max(1, int(message.content.strip()))
            except Exception:
                boost_count_added = 1

        try:
            for _ in range(boost_count_added):
                success = await self.bot.usersdb.track_boost_event(str(message.guild.id), str(member.id), "gained")
                if not success:
                    log.error(f"[BOOST] Failed to track boost gain for user {member.id} in guild {message.guild.id}")
        except Exception as e:
            log.error(f"[BOOST] Error tracking boost gain for user {member.id} in guild {message.guild.id}: {e}")

        await self._send_boost_message(member)
        await self._sync_boost_award(member, boosting=True)
        await self._sync_boost_premium(member, boosting=True)

    async def _sync_boost_premium(self, member: discord.Member, *, boosting: bool):
        """Grant/remove premium + the premium role for boosters of the support guild.

        Boosting the Bloob support server grants premium access (source="boost")
        and the premium role. Un-boosting revokes that premium and removes the
        role, but only if the premium actually came from boosting (so purchased
        or otherwise-granted premium is never touched).
        """
        from utils.constants import BLOOB_GUILD_ID, PREMIUM_ROLE_IDS, SUPPORT_GUILD_IDS

        support_guild_ids = set(SUPPORT_GUILD_IDS) | {
            getattr(self.bot.config, "bloob_guild_id", None) or BLOOB_GUILD_ID
        }
        if member.guild.id not in support_guild_ids:
            return

        role = None
        for rid in (getattr(self.bot.config, "premium_role_id", None), *PREMIUM_ROLE_IDS):
            if rid:
                role = member.guild.get_role(rid)
                if role:
                    break

        if boosting:
            if await self.bot.system.isblacklisteduser(str(member.id)):
                return

            # Only grant boost premium if they don't already have premium from
            # another source, so we never clobber purchased/granted premium.
            try:
                current = await self.bot.system.getpremium(str(member.id))
            except Exception as e:
                log.error(f"[BOOST] Failed to read premium for {member.id}: {e}")
                current = None

            if not current:
                try:
                    await self.bot.system.addpremium(str(member.id), source="boost", replace=False)
                except Exception as e:
                    log.error(f"[BOOST] Failed to grant boost premium for {member.id}: {e}")

            if role and role not in member.roles:
                try:
                    await member.add_roles(role, reason="Premium access for boosting the support server")
                except discord.HTTPException as e:
                    log.error(f"[BOOST] Failed to add premium role for {member.id}: {e}")
            return

        # Un-boost: only revoke premium that was granted via boosting
        try:
            current = await self.bot.system.getpremium(str(member.id))
        except Exception as e:
            log.error(f"[BOOST] Failed to read premium for {member.id}: {e}")
            current = None

        if current and current.get("source") == "boost":
            try:
                await self.bot.system.removepremium(str(member.id))
            except Exception as e:
                log.error(f"[BOOST] Failed to revoke boost premium for {member.id}: {e}")

            if role and role in member.roles:
                try:
                    await member.remove_roles(role, reason="Removed premium access after un-boosting")
                except discord.HTTPException as e:
                    log.error(f"[BOOST] Failed to remove premium role for {member.id}: {e}")

    async def _sync_boost_award(self, member: discord.Member, *, boosting: bool):
        """Grant or remove the configured boost award role when someone boosts or un-boosts."""
        try:
            data = await self.bot.guildsdb.get(str(member.guild.id))
            award_id = data.get("boost_award") if data else None
            if not award_id:
                return

            role = member.guild.get_role(int(award_id))
            if not role:
                return

            # Check bot permissions and role hierarchy
            if role >= member.guild.me.top_role:
                log.warning(
                    f"[BOOST AWARD] Role {role.name} ({role.id}) is higher than or equal to bot top role in {member.guild.id}"
                )
                return

            if boosting:
                if await self.bot.system.isblacklisteduser(str(member.id)):
                    return
                if role not in member.roles:
                    await member.add_roles(role, reason="Boost award: User boosted the server")
                    await logs.role_change(self.bot, member, "booster_role", [role])
                    log.info(
                        f"[BOOST AWARD] Granted role {role.name} ({role.id}) to booster {member} ({member.id}) in {member.guild.name}"
                    )
            else:
                if role in member.roles:
                    await member.remove_roles(role, reason="Boost award: User stopped boosting the server")
                    await logs.role_change(self.bot, member, "booster_role", [role], given=False)
                    log.info(
                        f"[BOOST AWARD] Removed role {role.name} ({role.id}) from ex-booster {member} ({member.id}) in {member.guild.name}"
                    )
        except discord.HTTPException as e:
            log.error(
                f"[BOOST AWARD] HTTPException updating boost award role for {member.id} in {member.guild.id}: {e}"
            )
        except Exception as e:
            log.error(f"[BOOST AWARD] Error updating boost award role for {member.id} in {member.guild.id}: {e}")

    async def _send_boost_message(self, member: discord.Member):
        """Send boost messages to configured channels."""
        import asyncio

        # Get boosts from normalized table
        boosts = await self.bot.guildsdb.get_boosts(str(member.guild.id))
        boost_count = await self.bot.usersdb.get_user_boost_count(str(member.guild.id), str(member.id))
        if boost_count < 1:
            boost_count = 1

        for b in boosts:
            channel = await self.bot.find.resolve_message_channel(member.guild, int(b["channel_id"]))
            if not channel:
                continue

            try:
                allow_mentions = b.get("allow_mentions", b.get("mention", False))
                message = (
                    b["message"]
                    .replace("{boost.count}", str(boost_count))
                    .replace("{user.boost_count}", str(boost_count))
                )
                message = message.replace(
                    "{guild.boost_count}",
                    str(member.guild.premium_subscription_count or 0),
                )
                sent_msg = await self.bot.embedparser.send(channel, message, member, allow_mention_flag=allow_mentions)
                self_destruct = b.get("self_destruct")
                if self_destruct and sent_msg:

                    async def _delete_later(msg: discord.Message, delay: int):
                        await asyncio.sleep(delay)
                        try:
                            await msg.delete()
                        except (discord.HTTPException, discord.Forbidden):
                            pass

                    asyncio.create_task(_delete_later(sent_msg, self_destruct))
            except discord.Forbidden:
                log.warning(
                    f"[BOOST] Forbidden to send boost message in channel {b.get('channel_id')} of guild {member.guild.id}"
                )
            except Exception as e:
                log.error(f"[BOOST] Error sending boost message to channel {b.get('channel_id')}: {e}", exc_info=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(AuditLogEvents(bot))
