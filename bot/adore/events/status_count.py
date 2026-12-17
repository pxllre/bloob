"""Keeps a channel's name on the number of bloob.lol status accounts (STATUS_COUNT_CHANNEL_ID).

Checked every 10 minutes (Discord allows two renames a channel per 10 minutes). Only the number
in the name changes, "139 live" becomes "141 live", so its wording can be changed in Discord.
"""

import logging
import re

import discord
from discord.ext import commands, tasks
from utils.constants import STATUS_COUNT_CHANNEL_ID

log = logging.getLogger(__name__)

NUMBER = re.compile(r"\d+")


class StatusCount(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.rename.start()

    def cog_unload(self):
        self.rename.cancel()

    @tasks.loop(minutes=10)
    async def rename(self):
        channel = self.bot.get_channel(STATUS_COUNT_CHANNEL_ID)
        if channel is None:
            return
        try:
            total = await self.bot.pg.fetchval("SELECT COUNT(*) FROM bloob_status.users")
        except Exception as e:
            log.warning("status count: couldn't count bloob.lol accounts: %s", e)
            return
        name = (
            NUMBER.sub(str(total), channel.name, count=1) if NUMBER.search(channel.name) else f"{total} {channel.name}"
        )
        if name == channel.name:
            return
        try:
            await channel.edit(name=name, reason="Number of bloob.lol status accounts")
        except discord.HTTPException as e:
            log.warning("status count: couldn't rename the channel: %s", e)

    @rename.before_loop
    async def before_rename(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(StatusCount(bot))
