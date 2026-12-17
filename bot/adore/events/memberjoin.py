import logging
from datetime import datetime

import discord
from discord.ext import commands

log = logging.getLogger(__name__)


class OnMemberJoin(commands.Cog):
    """Handles member join events - welcomes, antiraid, autoroles, etc."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        """Handle all member join actions."""
        # Track member join for stats
        try:
            await self.bot.usersdb.track_member_join(str(member.id), str(member.guild.id))
        except Exception as e:
            log.error(f"[STATS] error tracking member join: {e}")

        # Auto-assign premium & customiser roles in the bloob support guild
        await self.handle_premium_role(member)
        await self.handle_customiser_role(member)

        # Check antiraid first
        raided = await self.check_antiraid(member)
        if raided:
            return

        # Check hardban using normalized table
        if await self.bot.guildsdb.is_hardbanned(str(member.guild.id), str(member.id)):
            try:
                await member.ban(reason="Hardban")
            except discord.Forbidden:
                pass
            return

        # Run other join handlers
        await self.send_welcome(member)
        await self.handle_autoroles(member)
        await self.handle_rejail(member)
        await self.handle_boost_award(member)
        await self.handle_filter_exempt(member)
        await self.handle_forcenick(member)
        await self.send_joinlog(member)

    async def check_antiraid(self, member: discord.Member) -> bool:
        """Check antiraid settings and take action if triggered."""
        if member.id == member.guild.owner_id:
            return False
        if await self.bot.perms.iswhitelisted(member.guild.id, member.id):
            return False

        security = await self.bot.guildsdb.get_security(str(member.guild.id)) or {}
        data = await self.bot.guildsdb.get(str(member.guild.id))

        if not security and not data:
            return False

        triggered = False
        reason = ""
        punishment = "kick"
        module = ""

        # Check bot protection first
        if member.bot:
            bot_config = data.get("antiraid_bot_config") or {"enabled": False, "punishment": "kick"}
            if bot_config.get("enabled", False):
                # Check if bot was added by a whitelisted user or security admin
                # Get recent audit log entry for bot add
                try:
                    now = datetime.utcnow()
                    async for entry in member.guild.audit_logs(limit=25, action=discord.AuditLogAction.bot_add):
                        if entry.target and entry.target.id == member.id:
                            entry_time = (
                                entry.created_at.replace(tzinfo=None) if entry.created_at.tzinfo else entry.created_at
                            )
                            if (now - entry_time).total_seconds() > 60:
                                continue
                            # Check if adder is whitelisted or security admin
                            adder_id = str(entry.user.id)
                            is_whitelisted = await self.bot.guildsdb.is_security_whitelisted(
                                str(member.guild.id), adder_id
                            )
                            is_admin = await self.bot.guildsdb.is_security_admin(str(member.guild.id), adder_id)

                            if not is_whitelisted and not is_admin and entry.user.id != member.guild.owner_id:
                                triggered = True
                                reason = f"Antiraid: Bot added by non-whitelisted user {entry.user}"
                                punishment = bot_config.get("punishment", "kick")
                                module = "bots"
                            break
                except discord.Forbidden:
                    pass

        # Check new account protection (7 days threshold)
        if not triggered and not member.bot:
            newaccount_config = security.get("antiraid_newaccount_config") or {"enabled": False, "punishment": "kick"}
            if newaccount_config.get("enabled", False):
                min_age_seconds = (security.get("antiraid_join_threshold") or 7) * 86400  # days to seconds
                account_age = (datetime.utcnow() - member.created_at.replace(tzinfo=None)).total_seconds()
                if account_age < min_age_seconds:
                    triggered = True
                    reason = f"Antiraid: Account too new ({int(account_age)}s)"
                    punishment = newaccount_config.get("punishment", "kick")
                    module = "new_accounts"

        # Check no avatar
        if not triggered and not member.bot:
            avatar_config = security.get("antiraid_avatar_config") or {"enabled": False, "punishment": "kick"}
            if avatar_config.get("enabled", False):
                if member.avatar is None:
                    triggered = True
                    reason = "Antiraid: No avatar"
                    punishment = avatar_config.get("punishment", "kick")
                    module = "avatars"

        if triggered:
            done = False
            try:
                if punishment == "ban":
                    await member.ban(reason=reason)
                else:  # default to kick
                    punishment = "kick"
                    await member.kick(reason=reason)
                done = True
            except discord.Forbidden:
                pass
            await self.bot.guildsdb.add_security_log(member.guild.id, "antiraid", module, member.id, punishment, done)
            return True

        return False

    async def send_welcome(self, member: discord.Member):
        """Send welcome messages to configured channels."""
        welcomes = await self.bot.guildsdb.get_welcomes(str(member.guild.id))

        for w in welcomes:
            channel = await self.bot.find.resolve_message_channel(member.guild, int(w["channel_id"]))
            if not channel:
                continue

            try:
                allow_mentions = w.get("allow_mentions", False) or w.get("mention", False)
                sent_msg = await self.bot.embedparser.send(
                    channel, w["message"], member, allow_mention_flag=allow_mentions
                )
                self_destruct = w.get("self_destruct")
                if self_destruct and sent_msg:
                    # Deleted in the background: the other join handlers (re-jail, autoroles) must not wait.
                    await sent_msg.delete(delay=self_destruct)
            except discord.Forbidden:
                pass

    async def handle_autoroles(self, member: discord.Member):
        """Add autoroles to new member."""
        # Get autoroles from normalized table
        autoroles = await self.bot.guildsdb.get_autoroles(str(member.guild.id))
        if not autoroles:
            return

        roles_to_add = []
        for role_id in autoroles:
            role = member.guild.get_role(int(role_id))
            if (
                role
                and not role.managed
                and role < member.guild.me.top_role
                and not self.bot.perms.has_dangerous_perms(role)
            ):
                roles_to_add.append(role)

        if roles_to_add:
            try:
                await member.add_roles(*roles_to_add, reason="Autorole")
            except discord.HTTPException:
                return
            from services import logs

            await logs.role_change(self.bot, member, "autorole_given", roles_to_add)

    async def handle_rejail(self, member: discord.Member):
        """Re-apply jailed role when a jailed member rejoins."""
        jail = await self.bot.guildsdb.get_jail(str(member.guild.id), str(member.id))
        if not jail:
            return

        role = await self.bot.moderation.role(member.guild, "jailed")
        if not role:
            return

        if role in member.roles:
            return

        roles_to_remove = [
            r for r in member.roles if r != member.guild.default_role and r < member.guild.me.top_role and not r.managed
        ]
        new_roles = [r for r in member.roles if r not in roles_to_remove and r != member.guild.default_role]
        if role not in new_roles:
            new_roles.append(role)

        try:
            await member.edit(roles=new_roles, reason="Re-jailed on rejoin")
            log.info(f"Re-jailed {member} ({member.id}) on rejoin in guild {member.guild.id}")
            return
        except (discord.Forbidden, discord.HTTPException):
            pass

        for r in roles_to_remove:
            try:
                await member.remove_roles(r, reason="Re-jailed on rejoin")
            except (discord.Forbidden, discord.HTTPException):
                pass

        try:
            await member.add_roles(role, reason="Re-jailed on rejoin")
            log.info(f"Re-jailed {member} ({member.id}) on rejoin in guild {member.guild.id}")
        except (discord.Forbidden, discord.HTTPException):
            pass

    async def handle_boost_award(self, member: discord.Member):
        """Add boost award role if a re-joining member is already boosting."""
        if not member.premium_since:
            return
        data = await self.bot.guildsdb.get(str(member.guild.id))
        award_id = data.get("boost_award") if data else None
        if not award_id:
            return
        role = member.guild.get_role(int(award_id))
        if role and role not in member.roles and role < member.guild.me.top_role:
            try:
                await member.add_roles(role, reason="Boost award: Re-joining booster")
            except discord.HTTPException:
                return
            from services import logs

            await logs.role_change(self.bot, member, "booster_role", [role])

    async def handle_filter_exempt(self, member: discord.Member):
        """Re-apply filter exempt role when an exempt user rejoins."""
        guild_id = str(member.guild.id)
        data = await self.bot.guildsdb.get(guild_id)
        exempt_users = data.get("filter_exempt_users") or []
        if member.id not in {int(user_id) for user_id in exempt_users}:
            return

        role_id = data.get("filter_exempt_role_id")
        if not role_id:
            return

        role = member.guild.get_role(int(role_id))
        if not role or role in member.roles or role >= member.guild.me.top_role:
            return

        try:
            await member.add_roles(role, reason="bloob filter exemption re-applied on rejoin")
        except discord.Forbidden:
            pass

    async def handle_forcenick(self, member: discord.Member):
        """Handle force nickname on join."""
        # Use normalized table lookup for this specific member
        nick = await self.bot.guildsdb.get_forcenick(str(member.guild.id), str(member.id))
        if nick:
            try:
                await member.edit(nick=nick, reason="Force nickname")
            except discord.HTTPException:
                return
            from services import logs

            await logs.post(
                self.bot,
                member.guild,
                "forcenick_restore",
                "Forced Nickname Restored",
                f"{member.mention} rejoined and got **{discord.utils.escape_markdown(nick)}** back",
                user_id=member.id,
                members=[member],
            )

    async def send_joinlog(self, member: discord.Member):
        """Log the join to every log group with Member Join on."""
        from services import logs

        if not await logs.destinations(self.bot, member.guild, "member_join", members=[member]):
            return
        invite = await logs.invite_line(self.bot, member)
        view = logs.card(
            "member_join",
            f"{member.name} joined",
            f"**Created**: {logs.full_stamp(member.created_at)}{invite}",
            user_id=member.id,
        )
        await logs.emit(self.bot, member.guild, "member_join", view, members=[member])

    async def handle_premium_role(self, member: discord.Member):
        """Assign the premium role when a premium user joins the support guild."""
        from utils.constants import BLOOB_GUILD_ID, PREMIUM_ROLE_IDS, SUPPORT_GUILD_IDS

        support_guild_ids = set(SUPPORT_GUILD_IDS) | {
            getattr(self.bot.config, "bloob_guild_id", None) or BLOOB_GUILD_ID
        }
        if member.guild.id not in support_guild_ids:
            return
        if not await self.bot.system.ispremium(str(member.id)):
            return
        role = None
        for rid in (getattr(self.bot.config, "premium_role_id", None), *PREMIUM_ROLE_IDS):
            if rid:
                role = member.guild.get_role(rid)
                if role:
                    break
        if not role or role in member.roles:
            return
        try:
            await member.add_roles(role, reason="Premium auto-assign on join")
        except discord.HTTPException:
            pass

    async def handle_customiser_role(self, member: discord.Member):
        """Assign the customiser role when a server owner with bloob joins the support guild."""
        from utils.constants import CUSTOMISER_ROLE_ID

        guild_id = getattr(self.bot.config, "bloob_guild_id", None)
        if not guild_id or member.guild.id != guild_id:
            return

        role_id = getattr(self.bot.config, "customiser_role_id", None) or CUSTOMISER_ROLE_ID
        role = member.guild.get_role(role_id)
        if not role or role in member.roles:
            return

        # Check if the member owns any other server where the bot is currently in
        owns_bot_guild = any(g.owner_id == member.id for g in self.bot.guilds if g.id != guild_id)
        if owns_bot_guild:
            try:
                await member.add_roles(role, reason="Customiser role (owns server with bot)")
            except discord.HTTPException:
                pass


async def setup(bot: commands.Bot):
    await bot.add_cog(OnMemberJoin(bot))
