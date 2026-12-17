import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


class Names(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="names",
        aliases=["namehistory", "nh"],
        description="View name history for a user",
        syntax="{prefix}names (user)",
        example="{prefix}names bob",
        bot="none",
    )
    @app_commands.describe(user="Whose name history to view (defaults to you)")
    async def names(self, ctx: commands.Context, user: discord.Member = None):
        if user:
            # Find the member in the current guild
            result = await self.bot.find.member(ctx.guild, user)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            user = result.result
        else:
            user = ctx.author

        history = await self.bot.usersdb.get_name_history(str(user.id))

        if not history:
            return await embeds.warn(ctx, f"**{user.name}** has **no recorded** name history")

        # Show newest first, limit to 50
        history_items = list(history[:50])

        def format_name(idx: int, entry: dict) -> str:
            name = entry.get("old_name", "Unknown")
            changed_at = entry.get("changed_at")
            ts_display = f"<t:{int(changed_at.timestamp())}:R>" if changed_at else "Unknown"
            return f"{idx}. **{name}** - {ts_display}"

        return await embeds.list_paginated(
            ctx=ctx,
            items=history_items,
            title=f"Name History for {user.name}",
            formatter=format_name,
            empty_message=f"**{user.name}** has **no recorded** name history",
        )

    @hybrid.command(
        name="clearnames",
        aliases=["clearhistory", "cnh"],
        description="Clear your name history",
        syntax="{prefix}clearnames",
        example="{prefix}clearnames",
        bot="none",
    )
    async def clearnames(self, ctx: commands.Context):
        history = await self.bot.usersdb.get_name_history(str(ctx.author.id))

        if not history:
            return await embeds.warn(ctx, "You don't have any **name history** to clear")

        count = len(history)

        confirmed, message = await embeds.confirm(ctx, f"name history ({count} records)")
        if not confirmed:
            return

        await self.bot.usersdb.clear_name_history(str(ctx.author.id))

        return await embeds.success(
            ctx,
            f"Cleared **{count}** name history record(s)",
            message=message,
        )


async def setup(bot: commands.Bot):
    cog = Names(bot)
    slash.mount(bot, cog, "names", {"names": "history", "clearnames": "clearhistory"})
    await bot.add_cog(cog)
