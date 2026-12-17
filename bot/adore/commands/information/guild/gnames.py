import embeds.embed as embeds
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


class GuildHistory(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="gnames",
        aliases=["guildhistory", "gh", "serverhistory", "sh"],
        description="View guild name changes",
        syntax="{prefix}gnames",
        example="{prefix}gnames",
        bot="none",
    )
    async def gnames(self, ctx: commands.Context):
        guild = ctx.guild
        history = await self.bot.guildsdb.get_name_history(str(guild.id))

        if not history:
            return await embeds.warn(ctx, f"{guild.name} has **no recorded** name history")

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
            title=f"Server History for {guild.name}",
            formatter=format_name,
            empty_message=f"{guild.name} has **no recorded** name history",
        )

    @hybrid.command(
        name="cleargnames",
        aliases=["clearguildnames", "cgn"],
        description="Reset your guild's name history",
        syntax="{prefix}cleargnames",
        example="{prefix}cleargnames",
        permission="manage_guild",
        bot="none",
    )
    async def cleargnames(self, ctx: commands.Context):
        guild = ctx.guild
        history = await self.bot.guildsdb.get_name_history(str(guild.id))

        if not history:
            return await embeds.warn(ctx, "This server doesn't have any **name history** to clear")

        count = len(history)

        confirmed, message = await embeds.confirm(ctx, "server name history")
        if not confirmed:
            return

        await self.bot.guildsdb.clear_name_history(str(guild.id))

        return await embeds.success(
            ctx,
            f"Successfully cleared **{count} server name** history",
            message=message,
        )


async def setup(bot: commands.Bot):
    cog = GuildHistory(bot)
    slash.mount(bot, cog, "server", {"gnames": "names", "cleargnames": "clearnames"})
    await bot.add_cog(cog)
