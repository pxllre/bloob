import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from handlers.permission import bot_missing
from utils import slash
from utils.setup import hybrid


class Rename(commands.Cog):
    """Member nickname management commands"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="rename",
        aliases=["nick", "nickname"],
        description="Assign a member a new nickname",
        syntax="{prefix}rename (user) (nickname)",
        example="{prefix}rename bloob :clown:",
        permission="manage_nicknames",
        bot="manage_nicknames",
    )
    @app_commands.describe(user="Assign the user a new nickname", nickname="The new nickname to assign")
    @app_commands.describe(user="The member to rename", nickname="Their new nickname (leave empty to reset)")
    async def rename(self, ctx: commands.Context, user: discord.Member, *, nickname: str = None):
        """Change a member's nickname"""

        if not user:
            return await ctx.invoke(self.bot.get_command("help"), command="rename")

        # Find the member
        result = await self.bot.find.member(ctx.guild, user)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        # Check hierarchy (allow self-rename if user has permissions)
        if member != ctx.author:
            if not await self.bot.perms.checkhierarchy(ctx, member, "rename", allow_self=True):
                return

        # Store old nickname for logging
        old_nickname = member.display_name

        try:
            # Change nickname
            await member.edit(nick=nickname, reason=f"Renamed by {ctx.author} ({ctx.author.id})")

            # Success message
            if nickname:
                await embeds.success(ctx, f"Renamed **{old_nickname}** to **{nickname}**")
            else:
                await embeds.success(ctx, f"Removed nickname from **{old_nickname}**")

        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx))


async def setup(bot: commands.Bot):
    cog = Rename(bot)
    slash.mount(bot, cog, "names", {"rename": "rename"})
    await bot.add_cog(cog)
