import discord
from discord.ext import commands


class GuildUpdate(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_guild_update(self, before: discord.Guild, after: discord.Guild):
        """Track guild name changes using normalized table."""
        # Track name changes only (icon/banner tracking removed as not in normalized schema)
        if before.name != after.name:
            await self.bot.guildsdb.add_name_history(str(after.id), before.name)


async def setup(bot: commands.Bot):
    await bot.add_cog(GuildUpdate(bot))
