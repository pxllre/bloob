import asyncio

import discord
import embeds.embed as embeds
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


class Poll(commands.Cog):
    """Poll command for creating simple yes/no polls"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="poll",
        description="Create a simple poll with up/down vote reactions",
        syntax="{prefix}poll (question)",
        example="{prefix}poll Should we add more emojis to the server?",
        permission="none",
        bot="add_reactions",
    )
    async def poll(self, ctx: commands.Context, *, question: str = None):
        if not question:
            return await ctx.invoke(self.bot.get_command("help"), command="poll")

        # Send the poll message
        try:
            poll_message = await ctx.send(question)

            # Add reactions in background
            asyncio.create_task(self._add_poll_reactions(poll_message))

        except discord.HTTPException as e:
            print(f"[Poll] Failed to create poll: {e}")
            return await embeds.deny(ctx, "Failed to create poll. Please try again.")

    async def _add_poll_reactions(self, message: discord.Message):
        """Add up and down arrow reactions to the poll message"""
        try:
            await message.add_reaction("⬆️")  # Up arrow
            await message.add_reaction("⬇️")  # Down arrow
        except discord.HTTPException:
            pass  # Ignore if reactions fail to add


async def setup(bot: commands.Bot):
    cog = Poll(bot)
    slash.mount(bot, cog, "utility", {"poll": "poll"})
    await bot.add_cog(cog)
