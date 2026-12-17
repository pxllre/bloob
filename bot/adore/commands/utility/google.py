import os
from urllib.parse import quote

import aiohttp
import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items
from embeds.views import PagedCard
from utils import slash
from utils.setup import hybrid

GOOGLE_ICON = "https://www.google.com/images/branding/googleg/1x/googleg_standard_color_128dp.png"
RESULTS_PER_PAGE = 3
MAX_RESULTS = 10


class Google(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.api_key = os.getenv("GOOGLE_IMG")
        self.search_engine_id = os.getenv("GOOGLE_SEARCH_ENGINE_ID")

    async def _fetch_results(self, query: str) -> list[dict]:
        url = (
            "https://www.googleapis.com/customsearch/v1"
            f"?key={self.api_key}"
            f"&cx={self.search_engine_id}"
            f"&q={quote(query)}"
            f"&num={MAX_RESULTS}"
            f"&safe=active"
        )

        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status == 403:
                    raise ValueError("Google Custom Search API **quota exceeded** or invalid API key")
                if resp.status == 400:
                    raise ValueError("Invalid search query. Please try a **different** search term")
                if resp.status != 200:
                    raise Exception("Google API error")

                data = await resp.json()

        return data.get("items", [])

    async def _build_pages(
        self,
        ctx: commands.Context,
        items: list[dict],
    ) -> list[discord.Embed]:
        embed_color = await embeds.getcolor(ctx)
        total_pages = (len(items) + RESULTS_PER_PAGE - 1) // RESULTS_PER_PAGE
        pages = []

        for page_index in range(total_pages):
            chunk = items[page_index * RESULTS_PER_PAGE : (page_index + 1) * RESULTS_PER_PAGE]
            embed = discord.Embed(
                title="Search Results",
                color=embed_color,
            )
            embed.set_author(
                name=ctx.author.name,
                icon_url=ctx.author.display_avatar.url,
            )

            for item in chunk:
                title = item.get("title", "Untitled").strip()
                link = item.get("link", "").strip()
                snippet = item.get("snippet", "").strip() or "\u200b"

                if link:
                    link_suffix = f"\n\n[View result]({link})"
                    max_snippet = max(0, 1024 - len(link_suffix))
                    field_value = f"{snippet[:max_snippet]}{link_suffix}"
                else:
                    field_value = snippet[:1024]

                embed.add_field(
                    name=title[:256],
                    value=field_value,
                    inline=False,
                )

            embed.set_footer(
                text=f"Page {page_index + 1}/{total_pages} of Google Results",
                icon_url=GOOGLE_ICON,
            )
            pages.append(embed)

        return pages

    @hybrid.command(
        name="google",
        aliases=["g", "gsearch"],
        description="Search Google for Web Results",
        syntax="{prefix}google (search)",
        example="{prefix}google bloob bot",
        permission="none",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def google(self, ctx: commands.Context, *, search: str = None):
        if not search:
            return await ctx.invoke(self.bot.get_command("help"), command="google")

        if not self.api_key:
            return await embeds.warn(ctx, "Please check your **Google Custom Search** API")

        if not self.search_engine_id:
            return await embeds.warn(ctx, "Please check your Google Custom Search **Engine ID**")

        async with ctx.typing():
            try:
                items = await self._fetch_results(search)
            except ValueError as exc:
                return await embeds.warn(ctx, str(exc))
            except Exception:
                return await embeds.api_error(ctx, "Google")

            if not items:
                return await embeds.warn(ctx, f"No results found for **{search}**")

            pages = await self._build_pages(ctx, items)

            view = PagedCard(ctx.author.id, len(pages), lambda i: embed_items(pages[i]))
            view.message = await ctx.send(view=view, allowed_mentions=ALLOWED_MENTIONS)


async def setup(bot: commands.Bot):
    cog = Google(bot)
    slash.mount(bot, cog, "utility", {"google": "google"})
    await bot.add_cog(cog)
