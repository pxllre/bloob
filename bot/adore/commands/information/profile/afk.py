import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils.setup import hybrid


class Afk(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="afk",
        description="Set an AFK status for when you are mentioned",
        syntax="{prefix}afk (reason)",
        example="{prefix}afk sleeping",
        bot="none",
    )
    @app_commands.describe(reason="Reason for being AFK")
    async def afk(self, ctx: commands.Context, *, reason: str = None):
        reason = reason or "AFK"

        if len(reason) > 200:
            return await embeds.warn(ctx, "AFK reason must be **200 characters or less**")

        # Set AFK status using normalized table method
        try:
            await self.bot.usersdb.set_afk(str(ctx.author.id), reason)
        except Exception as e:
            print(f"Failed to set AFK status: {e}")
            return await embeds.deny(ctx, "Failed to set **AFK status**, please try again later")

        return await embeds.success(ctx, f"You're now **AFK** with the status: {reason}")


async def setup(bot: commands.Bot):
    await bot.add_cog(Afk(bot))
