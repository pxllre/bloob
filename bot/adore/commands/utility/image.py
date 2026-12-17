import os

import aiohttp
import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


class Image(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.api_key = os.getenv("GOOGLE_IMG")
        self.search_engine_id = os.getenv("GOOGLE_SEARCH_ENGINE_ID")

    @hybrid.command(
        name="image",
        aliases=["img"],
        description="Search Google for an image",
        syntax="{prefix}image (query)",
        example="{prefix}image cats",
        permission="none",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @app_commands.describe(query="What to search for")
    async def image(self, ctx: commands.Context, *, query: str = None):
        if not query:
            return await ctx.invoke(self.bot.get_command("help"), command="image")

        if not self.api_key:
            return await embeds.warn(ctx, "Please check your **Google Custom Search** API")

        if not self.search_engine_id:
            return await embeds.warn(ctx, "Please check your Google Custom Search **Engine ID**")

        async with ctx.typing():
            url = (
                f"https://www.googleapis.com/customsearch/v1"
                f"?key={self.api_key}"
                f"&cx={self.search_engine_id}"
                f"&q={query}"
                f"&searchType=image"
                f"&num=10"
                f"&safe=active"
            )

            async with aiohttp.ClientSession() as session:
                async with session.get(url) as resp:
                    if resp.status == 403:
                        return await embeds.warn(ctx, "Google Custom Search API **quota exceeded** or invalid API key")
                    if resp.status == 400:
                        return await embeds.warn(ctx, "Invalid search query. Please try a **different** search term")
                    if resp.status != 200:
                        return await embeds.api_error(ctx, "Google")

                    data = await resp.json()

            items = data.get("items", [])
            if not items:
                return await embeds.warn(ctx, f"No images found for: **{query}**")

            embed_color = await embeds.getcolor(ctx)
            pages = []

            for i, item in enumerate(items, 1):
                embed = discord.Embed(title=f"{query}", color=embed_color)
                embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
                embed.url = item.get("link")
                embed.set_image(url=item.get("link"))
                embed.set_footer(text=f"Index {i}/{len(items)}")
                pages.append(embed)

            return await embeds.index(ctx, pages)


async def setup(bot: commands.Bot):
    cog = Image(bot)
    slash.mount(bot, cog, "utility", {"image": "image"})
    await bot.add_cog(cog)
