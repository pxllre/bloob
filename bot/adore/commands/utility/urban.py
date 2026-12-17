import aiohttp
import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items
from embeds.views import PagedCard
from utils import slash
from utils.setup import hybrid


class Urban(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="urban",
        aliases=["ud", "urbansearch"],
        description="Get the definition of a word or slang from Urban Dictionary",
        syntax="{prefix}urban (word)",
        example="{prefix}urban pineapple",
        permission="none",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @app_commands.describe(term="The word or phrase to look up")
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def urban(self, ctx: commands.Context, *, term: str = None):
        if not term:
            return await ctx.invoke(self.bot.get_command("help"), command="urban")

        async with ctx.typing():
            url = f"https://api.urbandictionary.com/v0/define?term={term}"

            async with aiohttp.ClientSession() as session:
                async with session.get(url) as resp:
                    if resp.status != 200:
                        return await embeds.deny(ctx, "**Failed** to fetch Urban Dictionary definition")

                    data = await resp.json()

            definitions = data.get("list", [])[:10]
            if not definitions:
                return await embeds.warn(ctx, f"No Urban Dictionary definition found for **{term}**")

            embed_color = await embeds.getcolor(ctx)
            pages = []

            for i, definition in enumerate(definitions, 1):
                # Clean up text (remove brackets)
                clean_def = definition.get("definition", "").replace("[", "").replace("]", "")
                clean_example = definition.get("example", "").replace("[", "").replace("]", "")

                # Truncate if too long
                if len(clean_def) > 1000:
                    clean_def = clean_def[:997] + "..."
                if len(clean_example) > 1000:
                    clean_example = clean_example[:997] + "..."

                embed = discord.Embed(title=f"{definition.get('word', term)}", color=embed_color)
                embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)

                embed.add_field(name="Definition", value=clean_def or "No definition", inline=False)

                if clean_example:
                    embed.add_field(name="Example", value=clean_example, inline=False)

                thumbs_up = definition.get("thumbs_up", 0)
                thumbs_down = definition.get("thumbs_down", 0)
                embed.add_field(name="Votes", value=f"``👍 {thumbs_up} | 👎 {thumbs_down}``", inline=True)

                author = definition.get("author", "Unknown")
                embed.add_field(name="Author", value=f"``By {author}``", inline=True)

                embed.set_footer(text=f"Page {i}/{len(definitions)}")
                pages.append(embed)

            view = PagedCard(ctx.author.id, len(pages), lambda i: embed_items(pages[i]))
            view.message = await ctx.send(view=view, allowed_mentions=ALLOWED_MENTIONS)


async def setup(bot: commands.Bot):
    cog = Urban(bot)
    slash.mount(bot, cog, "utility", {"urban": "urban"})
    await bot.add_cog(cog)
