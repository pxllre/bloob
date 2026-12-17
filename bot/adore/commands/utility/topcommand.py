import embeds.embed as embeds
from discord.ext import commands
from utils import slash
from utils.setup import hybrid

TOP_LIMIT = 10


class TopCommand(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def _tracker(self):
        return self.bot.get_cog("CommandStatsTracker")

    @hybrid.command(
        name="topcommand",
        aliases=["cmdstats", "commandstats", "cmdusage"],
        description="View the most used commands",
        syntax="{prefix}topcommand",
        example="{prefix}topcommand",
        permission="none",
        bot="none",
    )
    async def topcommand(self, ctx: commands.Context):
        tracker = self._tracker()
        if not tracker:
            return await embeds.warn(ctx, "Command stats tracker is **not loaded**")

        stats = await tracker.get_stats()
        if not stats:
            return await embeds.warn(ctx, "No command usage recorded yet")

        def format_stat(idx: int, item: tuple) -> str:
            name, count = item
            label = "time" if count == 1 else "times"
            return f"`{idx}` **{name}** used **{count:,}** {label}"

        return await embeds.leaderboard(
            ctx=ctx,
            items=stats,
            title="Command leaderboard",
            formatter=format_stat,
            empty_message="No command usage recorded yet",
            per_page=TOP_LIMIT,
            entry_noun=("entry", "entries"),
        )


async def setup(bot: commands.Bot):
    cog = TopCommand(bot)
    slash.mount(bot, cog, "utility", {"topcommand": "topcommand"})
    await bot.add_cog(cog)
