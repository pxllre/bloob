import logging

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from handlers.permission import bot_missing
from utils.setup import hybrid

log = logging.getLogger(__name__)


def _plural(count: int, word: str) -> str:
    return word if count == 1 else f"{word}s"


class Purge(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.group(
        name="purge",
        aliases=["clear", "c"],
        description="Deletes messages from the current channel",
        syntax="/purge chat [amount] [user]",
        example="/purge chat 50 @bob",
        permission="manage_messages",
        bot="manage_messages,read_message_history",
        invoke_without_command=True,
        fallback="chat",
    )
    @app_commands.describe(
        amount="Number of messages to delete (1-1000), 100 when left empty",
        user="Only delete messages from this member",
    )
    async def purge(self, ctx: commands.Context, amount: int = 100, user: discord.Member = None):
        if amount < 1:
            return await embeds.warn(ctx, "Please provide a **valid amount** to clear message")

        amount = min(amount, 1000)

        if ctx.interaction is not None:
            if not ctx.interaction.response.is_done():
                await ctx.defer(ephemeral=True)
        else:
            try:
                await ctx.message.delete()
            except Exception:
                log.exception("purge failed")

        try:
            if user:

                def check(msg):
                    return msg.author.id == user.id

                deleted = await ctx.channel.purge(limit=amount, check=check)
            else:
                deleted = await ctx.channel.purge(limit=amount)
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx))

        if ctx.interaction is not None:
            await embeds.success(ctx, f"Deleted **{len(deleted)}** {_plural(len(deleted), 'message')}")

    @purge.command(
        name="bots",
        aliases=["bc", "botclear"],
        description="Deletes bot messages and bot commands from the current channel",
        syntax="/purge bots [amount]",
        example="/purge bots 100",
        permission="manage_messages",
        bot="manage_messages,read_message_history",
    )
    @app_commands.describe(amount="Number of messages to scan (1-1000)")
    async def purge_bots(self, ctx: commands.Context, amount: int = 100):
        if amount < 1:
            amount = 100
        amount = min(amount, 1000)

        prefixes = (",", ".", "?", "!", "$", ",,", ";")

        def check(msg):
            if msg.author.bot:
                return True
            if msg.content and msg.content.startswith(prefixes):
                return True
            return False

        if ctx.interaction is not None:
            if not ctx.interaction.response.is_done():
                await ctx.defer(ephemeral=True)
        else:
            try:
                await ctx.message.delete()
            except Exception:
                log.exception("purge_bots failed")

        try:
            deleted = await ctx.channel.purge(limit=amount, check=check)
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx))

        if ctx.interaction is not None:
            await embeds.success(ctx, f"Deleted **{len(deleted)}** bot {_plural(len(deleted), 'message')}")


async def setup(bot: commands.Bot):
    await bot.add_cog(Purge(bot))
