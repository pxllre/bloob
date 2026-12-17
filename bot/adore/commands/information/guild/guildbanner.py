import discord
import embeds.embed as embeds
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


class GuildBanner(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="guildbanner",
        aliases=["gbanner"],
        description="Return the server's banner",
        syntax="{prefix}guildbanner",
        example="{prefix}guildbanner",
        bot="none",
    )
    async def guildbanner(self, ctx: commands.Context):
        guild = ctx.guild

        if not guild.banner:
            return await embeds.warn(ctx, "This server **does not** have a banner")

        container = discord.ui.Container()

        container.add_item(discord.ui.TextDisplay(f"**{guild.name}'s Banner**"))

        gallery = discord.ui.MediaGallery(discord.MediaGalleryItem(media=guild.banner.url))
        container.add_item(gallery)

        container.add_item(discord.ui.Separator())

        webp = discord.ui.Button(
            label="WEBP", url=str(guild.banner.with_format("webp")), style=discord.ButtonStyle.link
        )
        png = discord.ui.Button(label="PNG", url=str(guild.banner.with_format("png")), style=discord.ButtonStyle.link)
        jpg = discord.ui.Button(label="JPG", url=str(guild.banner.with_format("jpg")), style=discord.ButtonStyle.link)

        buttons = [webp, png, jpg]
        if guild.banner.is_animated():
            gif = discord.ui.Button(
                label="GIF", url=str(guild.banner.with_format("gif")), style=discord.ButtonStyle.link
            )
            buttons.insert(0, gif)

        container.add_item(discord.ui.ActionRow(*buttons))

        view = discord.ui.LayoutView()
        view.add_item(container)
        await ctx.send(view=view)


async def setup(bot: commands.Bot):
    cog = GuildBanner(bot)
    slash.mount(bot, cog, "server", {"guildbanner": "banner"})
    await bot.add_cog(cog)
