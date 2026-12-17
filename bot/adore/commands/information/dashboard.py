import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils.setup import hybrid


class Dashboard(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="dashboard",
        description="Open bloob's dashboard inside Discord",
        syntax="/dashboard",
        example="/dashboard",
        permission="none",
        bot="none",
    )
    @app_commands.guild_only()
    async def dashboard(self, ctx: commands.Context):
        if ctx.interaction is None or ctx.interaction.response.is_done():
            return await embeds.warn(ctx, "Use `/dashboard` to open the dashboard")
        # bloob's Activity shows the whole dashboard instead of the player when it finds this note
        # (dashboard/server/activity.ts, /activity/mode)
        await self.bot.redis.set(f"activity:dashboard:{ctx.guild.id}:{ctx.author.id}", "1", ttl=120)
        try:
            await ctx.interaction.response.launch_activity()
        except discord.HTTPException:
            await embeds.warn(ctx, "Discord couldn't open the **dashboard** here")


async def setup(bot: commands.Bot):
    await bot.add_cog(Dashboard(bot))
