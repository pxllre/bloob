import logging

import discord
from commands.server.badge import DEFAULT_MESSAGE, apply_badge_roles
from discord.ext import commands

log = logging.getLogger(__name__)


class BadgeSync(commands.Cog):
    """Grants/removes roles in real time when a member displays this server's tag."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _handle(self, guild: discord.Guild, member: discord.Member, *, announce: bool):
        if await self.bot.system.isblacklisteduser(str(member.id)):
            return

        config = await self.bot.guildsdb.get_badge(str(guild.id))
        if not config or not config.get("enabled"):
            return

        role_ids = await self.bot.guildsdb.get_badge_roles(str(guild.id))
        if not role_ids:
            return

        result = await apply_badge_roles(guild, member, role_ids, bot=self.bot)
        if result == "added" and announce:
            await self._announce(guild, member, config)

    async def _announce(self, guild: discord.Guild, member: discord.Member, config: dict):
        channel_id = config.get("channel_id")
        if not channel_id:
            return

        channel = await self.bot.find.resolve_message_channel(guild, int(channel_id))
        if not channel:
            return

        message = config.get("message") or DEFAULT_MESSAGE
        try:
            await self.bot.embedparser.send(channel, message, member)
        except Exception:
            log.exception("_announce failed")

    @commands.Cog.listener()
    async def on_user_update(self, before: discord.User, after: discord.User):
        """Server tag (primary guild) changes are dispatched as user updates."""
        before_pg = getattr(before, "primary_guild", None)
        after_pg = getattr(after, "primary_guild", None)

        before_state = (before_pg.id, before_pg.identity_enabled) if before_pg else (None, None)
        after_state = (after_pg.id, after_pg.identity_enabled) if after_pg else (None, None)

        if before_state == after_state:
            return

        for guild in self.bot.guilds:
            member = guild.get_member(after.id)
            if member is None or member.bot:
                continue
            await self._handle(guild, member, announce=True)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        """Apply the badge role if a joining member is already displaying the tag."""
        if member.bot:
            return
        await self._handle(member.guild, member, announce=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(BadgeSync(bot))
