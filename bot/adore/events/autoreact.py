import discord
from discord.ext import commands


class AutoreactEvents(commands.Cog):
    """Handles adding reactions to messages based on trigger words."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild or message.author.bot:
            return

        autoreacts = await self.bot.event_cache.autoreacts(
            str(message.guild.id),
            lambda: self.bot.guildsdb.get_autoreacts(str(message.guild.id)),
        )
        if not autoreacts:
            return

        content_lower = message.content.lower()

        for ar in autoreacts:
            trigger = ar["trigger"]
            if trigger in content_lower:
                emojis = ar.get("emojis", [])
                for emoji in emojis:
                    try:
                        # Handle custom emojis
                        if emoji.startswith("<"):
                            emoji_id = int(emoji.split(":")[-1].rstrip(">"))
                            emoji_obj = self.bot.get_emoji(emoji_id)
                            if emoji_obj:
                                await message.add_reaction(emoji_obj)
                        else:
                            await message.add_reaction(emoji)
                    except (discord.Forbidden, discord.HTTPException, discord.NotFound):
                        pass


async def setup(bot: commands.Bot):
    await bot.add_cog(AutoreactEvents(bot))
