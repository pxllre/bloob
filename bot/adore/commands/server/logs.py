import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from services import logs
from utils.setup import hybrid


def parse_categories(text: str | None) -> tuple[list[logs.Category], list[str]]:
    """``all`` or comma-separated category names, as ``/logs forum`` takes them. Returns (found, unknown)."""
    words = [word.strip().lower() for word in (text or "all").replace(",", " ").split() if word.strip()]
    found, unknown = [], []
    for word in words:
        if word == "all":
            keys = logs.FORUM_CATEGORIES
        else:
            match = logs.CATEGORY_BY_KEY.get(word) or next(
                (c for c in logs.CATEGORIES if c.title.lower() == word), None
            )
            if match is None:
                unknown.append(word)
                continue
            keys = (match.key,)
        for key in keys:
            category = logs.CATEGORY_BY_KEY[key]
            if category not in found:
                found.append(category)
    return found, unknown


class Logs(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.group(
        name="logs",
        description="Manage server logs",
        syntax="{prefix}logs (subcommand)",
        example="{prefix}logs menu",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
    )
    @commands.guild_only()
    async def logs_group(self, ctx: commands.Context):
        await ctx.invoke(self.bot.get_command("help"), command="logs")

    @logs_group.command(
        name="menu",
        aliases=["overview", "config", "settings"],
        description="Manage server logs",
        syntax="{prefix}logs menu",
        example="{prefix}logs menu",
        permission="manage_guild",
        bot="none",
        extras={"legacy_name": "logs overview"},
    )
    async def logs_overview(self, ctx: commands.Context):
        from commands.security.overview import LogsPanel, open_panel

        await open_panel(ctx, LogsPanel)

    @logs_group.command(
        name="add",
        description="Add a log group for a channel or thread",
        syntax="{prefix}logs add [channel]",
        example="{prefix}logs add #mod-logs",
        permission="manage_guild",
        bot="manage_webhooks",
    )
    @app_commands.describe(channel="Channel or thread to log to, leave empty to pick one")
    async def logs_add(self, ctx: commands.Context, channel: discord.TextChannel | discord.Thread | None = None):
        from commands.security.overview import LogGroupPanel, NewLogGroupCard, create_log_group, open_panel

        if channel is None:
            return await ctx.send(view=NewLogGroupCard(self.bot, ctx.guild), ephemeral=True)

        group, error = await create_log_group(self.bot, ctx.guild, channel)
        if error:
            return await embeds.warn(ctx, error)
        # Straight to the new group's setup, to pick what it logs.
        await open_panel(ctx, LogGroupPanel, group_id=group["id"])

    @logs_group.command(
        name="forum",
        description="Log each kind of event in its own forum post",
        syntax="{prefix}logs forum (channel) [events]",
        example="{prefix}logs forum #logs messages, members",
        permission="manage_guild",
        bot="send_messages,manage_webhooks",
    )
    @app_commands.describe(
        channel="Forum to create the log posts in",
        events="Events to log, separated by commas, or all of them",
    )
    async def logs_forum(self, ctx: commands.Context, channel: discord.ForumChannel, *, events: str = "all"):
        categories, unknown = parse_categories(events)
        if unknown or not categories:
            names = ", ".join(f"`{key}`" for key in ("all", *logs.CATEGORY_BY_KEY))
            return await embeds.warn(ctx, f"Pick events from {names}")

        if ctx.interaction is not None:
            await ctx.defer()
        picks = [(category, [event for event, _ in category.events]) for category in categories]
        posts, error = await logs.create_forum_posts(self.bot, channel, picks, f"Log posts set up by {ctx.author}")
        if error:
            return await embeds.warn(ctx, error)
        mentions = ", ".join(post.mention for post in posts)
        await embeds.success(ctx, f"Created **{len(posts)}** log posts in {channel.mention}: {mentions}")

    @logs_forum.autocomplete("events")
    async def events_autocomplete(self, interaction: discord.Interaction, current: str):
        done, _, typing = current.rpartition(",")
        prefix = f"{done}, " if done else ""
        picked = {word.strip().lower() for word in done.split(",") if word.strip()}
        typing = typing.strip().lower()
        keys = ("all", *logs.FORUM_CATEGORIES, *(k for k in logs.CATEGORY_BY_KEY if k not in logs.FORUM_CATEGORIES))
        return [
            app_commands.Choice(name=f"{prefix}{key}"[:100], value=f"{prefix}{key}"[:100])
            for key in keys
            if key not in picked and key.startswith(typing)
        ][:25]


async def setup(bot: commands.Bot):
    await bot.add_cog(Logs(bot))
