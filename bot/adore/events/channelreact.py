import discord
from discord.ext import commands


class ChannelReactEvents(commands.Cog):
    """Handles adding reactions to messages in configured reaction channels."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild or message.author.bot:
            return

        # Get reactions for this specific channel
        channel_id = message.channel.id

        async def load_reactions():
            return await self.bot.guildsdb.get_channel_reactions(str(message.guild.id), channel_id)

        emojis = await self.bot.event_cache.channel_reactions(
            str(message.guild.id),
            channel_id,
            load_reactions,
        )
        if not emojis:
            return

        for emoji in emojis:
            try:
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
    await bot.add_cog(ChannelReactEvents(bot))
