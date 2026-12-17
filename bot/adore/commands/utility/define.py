import aiohttp
import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from utils import slash
from utils.setup import hybrid


class Define(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="define",
        aliases=["def"],
        description="Get the definition of a word",
        syntax="{prefix}define (word)",
        example="{prefix}define serendipity",
        permission="none",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @app_commands.describe(word="The word to define")
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def define(self, ctx: commands.Context, *, word: str = None):
        if not word:
            return await ctx.invoke(self.bot.get_command("help"), command="define")

        word = word.lower()

        async with ctx.typing():
            url = f"https://api.dictionaryapi.dev/api/v2/entries/en/{word}"

            async with aiohttp.ClientSession() as session:
                async with session.get(url) as resp:
                    if resp.status == 404:
                        return await embeds.warn(ctx, f"No **definition** found for **{word}**")
                    if resp.status != 200:
                        return await embeds.api_error(ctx, "Dictionary")

                    data = await resp.json()

            if not data:
                return await embeds.warn(ctx, f"No **definition** found for **{word}**")

            entry = data[0]
            meaning = entry.get("meanings", [{}])[0]
            definition = meaning.get("definitions", [{}])[0]

            embed_color = await embeds.getcolor(ctx)
            embed = discord.Embed(color=embed_color)
            embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)

            # Build title with word and pronunciation
            title_parts = [entry.get("word", word)]
            phonetic = entry.get("phonetic")
            if phonetic:
                title_parts.append(f"/{phonetic}/")
            embed.title = " ".join(title_parts)

            # Build definition text
            part_of_speech = meaning.get("partOfSpeech", "unknown")
            def_text = definition.get("definition", "No definition available")
            definition_text = f"**{part_of_speech}**\n{def_text}"

            # Add example
            example = definition.get("example")
            if example:
                definition_text += f"\n\n**Example:** *{example}*"

            # Add synonyms
            synonyms = definition.get("synonyms", [])[:5]
            if synonyms:
                definition_text += f"\n\n**Synonyms:** {', '.join(synonyms)}"

            # Truncate if needed
            if len(definition_text) > 1024:
                definition_text = definition_text[:1021] + "..."

            embed.add_field(name="Definition", value=definition_text, inline=False)

            # Add source
            source_urls = entry.get("sourceUrls", [])
            if source_urls:
                embed.set_footer(text=f"Source: {source_urls[0]}")

            await ctx.send(view=layout_view(*embed_items(embed), accent=embed_color), allowed_mentions=ALLOWED_MENTIONS)


async def setup(bot: commands.Bot):
    cog = Define(bot)
    slash.mount(bot, cog, "utility", {"define": "define"})
    await bot.add_cog(cog)
