import discord
import embeds.embed as embeds
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


class GuildSplash(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="guildsplash",
        aliases=["gsplash", "splash"],
        description="Return the server's splash banner",
        syntax="{prefix}guildsplash",
        example="{prefix}guildsplash",
        bot="none",
    )
    async def guildsplash(self, ctx: commands.Context):
        guild = ctx.guild

        if not guild.splash:
            return await embeds.warn(ctx, "This server **does not** have a splash banner")

        container = discord.ui.Container()

        container.add_item(discord.ui.TextDisplay(f"**{guild.name}'s Splash**"))

        gallery = discord.ui.MediaGallery(discord.MediaGalleryItem(media=guild.splash.url))
        container.add_item(gallery)

        container.add_item(discord.ui.Separator())

        webp = discord.ui.Button(
            label="WEBP", url=str(guild.splash.with_format("webp")), style=discord.ButtonStyle.link
        )
        png = discord.ui.Button(label="PNG", url=str(guild.splash.with_format("png")), style=discord.ButtonStyle.link)
        jpg = discord.ui.Button(label="JPG", url=str(guild.splash.with_format("jpg")), style=discord.ButtonStyle.link)

        container.add_item(discord.ui.ActionRow(webp, png, jpg))

        view = discord.ui.LayoutView()
        view.add_item(container)
        await ctx.send(view=view)


async def setup(bot: commands.Bot):
    cog = GuildSplash(bot)
    slash.mount(bot, cog, "server", {"guildsplash": "splash"})
    await bot.add_cog(cog)
