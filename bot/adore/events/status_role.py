"""Gives bloob.lol status users the status role in the community server (COMMUNITY_GUILD_ID, STATUS_ROLE_ID).

Anyone with a bloob.lol account (bloob_status.users: they logged in to the status site at least
once) who is in the server gets the role: new logins within a couple of minutes, and people
who join the server later as soon as they join. It only ever adds the role.
"""

import logging

import discord
from discord.ext import commands, tasks
from utils.constants import COMMUNITY_GUILD_ID, STATUS_ROLE_ID

log = logging.getLogger(__name__)

SWEEP_MINUTES = 2
REASON = "Uses bloob activity (bloob.lol)"


class StatusRole(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.sweep.start()

    def cog_unload(self):
        self.sweep.cancel()

    def _role(self) -> discord.Role | None:
        guild = self.bot.get_guild(COMMUNITY_GUILD_ID)
        return guild.get_role(STATUS_ROLE_ID) if guild else None

    async def _give(self, member: discord.Member, role: discord.Role) -> None:
        try:
            await member.add_roles(role, reason=REASON)
        except discord.HTTPException as e:
            log.warning("status role for %s failed: %s", member.id, e)

    @tasks.loop(minutes=SWEEP_MINUTES)
    async def sweep(self):
        role = self._role()
        if role is None:
            return
        try:
            rows = await self.bot.pg.fetch("SELECT id FROM bloob_status.users")
        except Exception as e:
            log.warning("status role: couldn't read bloob.lol users: %s", e)
            return
        users = {int(r["id"]) for r in rows}
        if not role.guild.chunked:
            await role.guild.chunk()
        for member in role.guild.members:
            if member.id in users and not member.bot and role not in member.roles:
                await self._give(member, role)

    @sweep.before_loop
    async def before_sweep(self):
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        role = self._role()
        if role is None or member.guild.id != role.guild.id or member.bot:
            return
        try:
            uses_status = await self.bot.pg.fetchval("SELECT 1 FROM bloob_status.users WHERE id = $1", str(member.id))
        except Exception:
            return
        if uses_status:
            await self._give(member, role)


async def setup(bot: commands.Bot):
    await bot.add_cog(StatusRole(bot))
