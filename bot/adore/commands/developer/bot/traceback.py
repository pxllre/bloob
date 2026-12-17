import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from utils.constants import DEV_GUILD_ID
from utils.setup import color, hybrid


class Traceback(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_check(self, ctx: commands.Context) -> bool:
        return await self.bot.is_owner(ctx.author)

    @hybrid.command(
        name="traceback",
        aliases=["tb", "error"],
        description="View a stored error traceback",
        syntax="/traceback (code)",
        example="/traceback abc123",
        permission="Developer",
    )
    @app_commands.guilds(DEV_GUILD_ID)
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(errorcode="The error code to inspect")
    @commands.is_owner()
    async def traceback(self, ctx: commands.Context, errorcode: str):
        if errorcode not in self.bot.errors:
            return await embeds.warn(ctx, f"Error code `{errorcode}` not found")

        errordata = self.bot.errors[errorcode]

        embed = discord.Embed(
            description=f"Error `{errorcode}`",
            color=color.deny,
        )
        embed.add_field(name="Command", value=f"`{errordata['command']}`", inline=True)
        embed.add_field(
            name="User",
            value=f"{errordata['user']} (`{errordata['user_id']}`)",
            inline=True,
        )
        embed.add_field(
            name="Guild",
            value=f"{errordata['guild']} (`{errordata['guild_id']}`)",
            inline=True,
        )
        embed.add_field(
            name="Message",
            value=f"```{(errordata['message'] or '')[:1000]}```",
            inline=False,
        )

        tb = errordata["traceback"]
        if len(tb) > 1000:
            tb = tb[-1000:]
        embed.add_field(name="Traceback", value=f"```py\n{tb}```", inline=False)

        await ctx.send(view=layout_view(*embed_items(embed)), allowed_mentions=ALLOWED_MENTIONS)

    @hybrid.command(
        name="tracebackclear",
        aliases=["tbc"],
        description="Clear all stored errors",
        syntax="/tracebackclear",
        example="/tracebackclear",
        permission="Developer",
    )
    @app_commands.guilds(DEV_GUILD_ID)
    @app_commands.default_permissions(administrator=True)
    @commands.is_owner()
    async def tracebackclear(self, ctx: commands.Context):
        count = len(self.bot.errors)
        self.bot.errors.clear()
        return await embeds.success(ctx, f"Cleared **{count}** stored errors")


async def setup(bot: commands.Bot):
    await bot.add_cog(Traceback(bot), guild=discord.Object(id=DEV_GUILD_ID))
