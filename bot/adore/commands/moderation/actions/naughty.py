import asyncio

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from handlers.permission import bot_missing
from utils import slash
from utils.setup import hybrid


class Naughty(commands.Cog):
    """NSFW channel management commands"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="naughty",
        aliases=["nsfw"],
        description="Temporarily make a channel NSFW for 30 seconds",
        syntax="{prefix}naughty (channel)",
        example="{prefix}naughty #hentai",
        permission="manage_channels",
        bot="manage_channels",
    )
    @app_commands.describe(channel="Temporarily make the channel NSFW for 30 seconds")
    @app_commands.describe(channel="The channel to make NSFW for 30 seconds (defaults to this one)")
    async def naughty(self, ctx: commands.Context, channel: discord.TextChannel = None):
        """Temporarily enable NSFW in a channel for 30 seconds"""

        channel = channel or ctx.channel

        # Check if it's a text channel
        if not isinstance(channel, discord.TextChannel):
            return await embeds.warn(ctx, "NSFW can only be toggled on **text channels**")

        # Check if user can manage this channel
        if not channel.permissions_for(ctx.author).manage_channels:
            return await embeds.warn(ctx, f"You don't have **permission** to manage {channel.mention}")

        # Store original NSFW status
        original_nsfw = channel.nsfw

        # If already NSFW, inform user
        if original_nsfw:
            return await embeds.warn(ctx, f"{channel.mention} is **already marked as NSFW**")

        try:
            # Enable NSFW
            await channel.edit(nsfw=True, reason=f"Temporary NSFW enabled by {ctx.author} ({ctx.author.id})")

            await embeds.success(ctx, f"{channel.mention} is now marked as **NSFW** for **30 seconds**")

            # Revert NSFW in background after 30 seconds
            async def revert_nsfw():
                await asyncio.sleep(30)
                try:
                    await channel.edit(nsfw=original_nsfw, reason="Temporary NSFW expired")
                except (discord.Forbidden, discord.HTTPException):
                    pass

            asyncio.create_task(revert_nsfw())

        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx))


async def setup(bot: commands.Bot):
    cog = Naughty(bot)
    slash.mount(bot, cog, "channel", {"naughty": None})
    await bot.add_cog(cog)
