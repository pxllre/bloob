import logging

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils.constants import DEV_GUILD_ID
from utils.setup import hybrid

log = logging.getLogger(__name__)


class Su(commands.Cog):
    """Make the bot act as if another user typed a message."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_check(self, ctx: commands.Context) -> bool:
        return await self.bot.is_owner(ctx.author)

    @hybrid.command(
        name="su",
        description="Act as if another user typed a message",
        syntax="/su (user) (message)",
        example="/su @user hello",
        permission="Developer",
    )
    @app_commands.guilds(DEV_GUILD_ID)
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(user="User to impersonate", message="Message content to simulate")
    @commands.is_owner()
    async def su(self, ctx: commands.Context, user: discord.User, *, message: str):
        if ctx.message is None:
            return await embeds.warn(ctx, "`su` requires a message context (use prefix invocation)")

        author = ctx.guild.get_member(user.id) if ctx.guild else None
        author = author or user

        msg = ctx.message
        old_author = msg.author
        old_content = msg.content

        try:
            msg.author = author
            msg.content = message

            # Run every on_message listener so commands, aliases, Last.fm cc,
            # autoresponders, autoreacts, etc. all behave as if they typed it.
            for cog in list(self.bot.cogs.values()):
                for name, method in cog.get_listeners():
                    if name != "on_message":
                        continue
                    try:
                        await method(msg)
                    except Exception:
                        log.exception("su failed")
        finally:
            msg.author = old_author
            msg.content = old_content


async def setup(bot: commands.Bot):
    await bot.add_cog(Su(bot), guild=discord.Object(id=DEV_GUILD_ID))
