import discord
import embeds.embed as embeds
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from utils import slash
from utils.setup import hybrid


class Color(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="color",
        aliases=["colour"],
        description="Show the color of a hex code, member or role",
        syntax="{prefix}color (hex)",
        example="{prefix}color #ff5733",
        permission="none",
        bot="none",
    )
    async def color(self, ctx: commands.Context, *, hex: str = None):
        if not hex:
            return await embeds.warn(ctx, "Please provide a **color** code or name")

        async with ctx.typing():
            result = await self.bot.find.color(hex)

            if not result.found:
                return await embeds.warn(ctx, result.error)

            hex_code = result.hex
            name = result.name
            r = int(hex_code[0:2], 16)
            g = int(hex_code[2:4], 16)
            b = int(hex_code[4:6], 16)
            embed_color = result.value

            embed = discord.Embed(title=name, color=embed_color)
            embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)

            embed.add_field(name="Hex", value=f"`#{hex_code}`", inline=True)
            embed.add_field(name="RGB", value=f"`{r}, {g}, {b}`", inline=True)

            thumbnail_url = f"https://singlecolorimage.com/get/{hex_code}/100x100"
            embed.set_thumbnail(url=thumbnail_url)

            await ctx.send(view=layout_view(*embed_items(embed), accent=embed_color), allowed_mentions=ALLOWED_MENTIONS)


async def setup(bot: commands.Bot):
    cog = Color(bot)
    slash.mount(bot, cog, "utility", {"color": "color"})
    await bot.add_cog(cog)
