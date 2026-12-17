import re

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from handlers.permission import bot_missing
from utils import slash
from utils.setup import hybrid

# A bare message ID, or the ID at the end of a message link.
MESSAGE_ID = re.compile(r"(\d{15,25})/?$")


def _message_id(text: str) -> int:
    match = MESSAGE_ID.search(text.strip())
    if not match:
        raise ValueError(text)
    return int(match.group(1))


class Pin(commands.Cog):
    """Message pinning commands"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="pin",
        description="Pin the most recent message or by URL",
        syntax="{prefix}pin (message)",
        example="{prefix}pin 1234567890123456789",
        permission="manage_messages",
        bot="manage_messages,read_message_history",
    )
    @app_commands.rename(message_id="message")
    @app_commands.describe(message_id="Link or ID of the message")
    async def pin(self, ctx: commands.Context, message_id: str = None):
        """Pin a message in the channel"""

        message = None

        # Check if replying to a message
        if ctx.message.reference:
            try:
                message = await ctx.channel.fetch_message(ctx.message.reference.message_id)
            except discord.NotFound:
                return await embeds.warn(ctx, "Please reply to a **valid message** to pin")
            except discord.Forbidden:
                return await embeds.warn(
                    ctx,
                    bot_missing(ctx, "read_message_history", channel=ctx.channel),
                )

        # Check if message ID provided
        elif message_id:
            try:
                message = await ctx.channel.fetch_message(_message_id(message_id))
            except ValueError:
                return await embeds.warn(ctx, "Please provide a valid **message** to pin")
            except discord.NotFound:
                return await embeds.warn(ctx, "Given message was **not found** in this channel")
            except discord.Forbidden:
                return await embeds.warn(
                    ctx,
                    bot_missing(ctx, "read_message_history", channel=ctx.channel),
                )

        else:
            return await embeds.warn(ctx, "Please provide a valid **message** to pin")

        # Check if message is already pinned
        if message.pinned:
            return await embeds.warn(ctx, "Given message was **already pinned**")

        try:
            await message.pin(reason=f"Pinned by {ctx.author} ({ctx.author.id})")
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx, channel=ctx.channel))
        except discord.HTTPException as e:
            if "Maximum number of pins reached" in str(e):
                return await embeds.warn(ctx, "This channel has reached the **maximum number of pinned messages** (50)")
            else:
                print(f"[Pin] Failed to pin message: {e}")
                return await embeds.deny(ctx, "Failed to pin message")
        # A reply, not a reaction: a slash command has no message of its own to react to.
        return await embeds.success(ctx, f"Pinned [this message]({message.jump_url})")

    @hybrid.command(
        name="unpin",
        description="Unpin a message",
        syntax="{prefix}unpin (message)",
        example="{prefix}unpin 1234567890123456789",
        permission="manage_messages",
        bot="manage_messages,read_message_history",
    )
    @app_commands.rename(message_id="message")
    @app_commands.describe(message_id="Link or ID of the message")
    async def unpin(self, ctx: commands.Context, message_id: str = None):
        """Unpin a message in the channel"""

        message = None

        # Check if replying to a message
        if ctx.message.reference:
            try:
                message = await ctx.channel.fetch_message(ctx.message.reference.message_id)
            except discord.NotFound:
                return await embeds.warn(ctx, "Please reply to a **valid message** to unpin")
            except discord.Forbidden:
                return await embeds.warn(
                    ctx,
                    bot_missing(ctx, "read_message_history", channel=ctx.channel),
                )

        # Check if message ID provided
        elif message_id:
            try:
                message = await ctx.channel.fetch_message(_message_id(message_id))
            except ValueError:
                return await embeds.warn(ctx, "Please provide a valid **message** to unpin")
            except discord.NotFound:
                return await embeds.warn(ctx, "Given message was **not found** in this channel")
            except discord.Forbidden:
                return await embeds.warn(
                    ctx,
                    bot_missing(ctx, "read_message_history", channel=ctx.channel),
                )

        else:
            return await embeds.warn(ctx, "Please provide a valid **message** to unpin")

        # Check if message is pinned
        if not message.pinned:
            return await embeds.warn(ctx, "Given message was **not pinned**")

        try:
            await message.unpin(reason=f"Unpinned by {ctx.author} ({ctx.author.id})")
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx, channel=ctx.channel))
        return await embeds.success(ctx, f"Unpinned [this message]({message.jump_url})")


async def setup(bot: commands.Bot):
    cog = Pin(bot)
    slash.mount(bot, cog, "channel", {"pin": None, "unpin": None})
    await bot.add_cog(cog)
