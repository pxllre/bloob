import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils import slash
from utils.setup import hybrid

MAX_SPOTLIGHTS = 25
MAX_KEYWORD_LENGTH = 50


class Spotlight(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def _normalize_keyword(self, keyword: str | None) -> str | None:
        if not keyword:
            return None
        keyword = keyword.strip().lower()
        if not keyword:
            return None
        return keyword

    async def _require_guild(self, ctx: commands.Context) -> discord.Guild | None:
        if not ctx.guild:
            await embeds.warn(
                ctx,
                "Spotlight commands can only be used **inside a server**",
            )
            return None
        return ctx.guild

    @hybrid.group(
        name="spotlight",
        aliases=["highlight", "sl"],
        description="Get notified when someone says a keyword in this server",
        syntax="{prefix}spotlight (subcommand)",
        example="{prefix}spotlight add bob",
        invoke_without_command=True,
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=False)
    @app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
    async def spotlight(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="spotlight")

    @spotlight.command(
        name="add",
        description="Add a keyword to watch for",
        syntax="{prefix}spotlight add (keyword)",
        example="{prefix}spotlight add bob",
        bot="none",
    )
    async def spotlight_add(self, ctx: commands.Context, *, keyword: str = None):
        guild = await self._require_guild(ctx)
        if not guild:
            return

        keyword = self._normalize_keyword(keyword)
        if not keyword:
            return await ctx.invoke(self.bot.get_command("help"), command="spotlight add")

        if len(keyword) > MAX_KEYWORD_LENGTH:
            return await embeds.warn(
                ctx,
                f"Keyword must be **{MAX_KEYWORD_LENGTH} characters or less**",
            )

        spotlights = await self.bot.usersdb.get_user_spotlights(
            str(ctx.author.id),
            guild.id,
        )
        if any(s["keyword"] == keyword for s in spotlights):
            return await embeds.warn(ctx, f"You are already watching **{keyword}** in this server")

        if len(spotlights) >= MAX_SPOTLIGHTS:
            return await embeds.warn(
                ctx,
                f"You have reached the **maximum of {MAX_SPOTLIGHTS} spotlights** in this server",
            )

        added = await self.bot.usersdb.add_spotlight(
            str(ctx.author.id),
            guild.id,
            keyword,
        )
        if not added:
            return await embeds.warn(ctx, f"You are already watching **{keyword}** in this server")

        events = self.bot.get_cog("SpotlightEvents")
        if events:
            events.invalidate_spotlight_cache(keyword)

        return await embeds.success(
            ctx,
            f"Now watching for **{keyword}** in **{guild.name}**",
        )

    @spotlight.command(
        name="remove",
        description="Remove a watched keyword",
        syntax="{prefix}spotlight remove (keyword)",
        example="{prefix}spotlight remove alice",
        bot="none",
    )
    async def spotlight_remove(self, ctx: commands.Context, *, keyword: str = None):
        guild = await self._require_guild(ctx)
        if not guild:
            return

        keyword = self._normalize_keyword(keyword)
        if not keyword:
            return await ctx.invoke(self.bot.get_command("help"), command="spotlight remove")

        removed = await self.bot.usersdb.remove_spotlight(
            str(ctx.author.id),
            guild.id,
            keyword,
        )
        if not removed:
            return await embeds.warn(ctx, f"You are not watching **{keyword}** in this server")

        events = self.bot.get_cog("SpotlightEvents")
        if events:
            events.invalidate_spotlight_cache(keyword)

        return await embeds.success(
            ctx,
            f"Stopped watching **{keyword}** in **{guild.name}**",
        )

    @spotlight.command(
        name="list",
        description="List your watched keywords",
        syntax="{prefix}spotlight list",
        example="{prefix}spotlight list",
        permission="none",
        bot="none",
    )
    async def spotlight_list(self, ctx: commands.Context):
        guild = await self._require_guild(ctx)
        if not guild:
            return

        spotlights = await self.bot.usersdb.get_user_spotlights(
            str(ctx.author.id),
            guild.id,
        )

        def format_spotlight(idx: int, entry: dict) -> str:
            keyword = entry.get("keyword", "unknown")
            created = entry.get("created_at")
            if created:
                unix_ts = int(created.timestamp())
                return f"**{keyword}** - added <t:{unix_ts}:R>"
            return f"**{keyword}**"

        return await embeds.list_paginated(
            ctx=ctx,
            items=spotlights,
            title=f"Spotlights in {guild.name}",
            formatter=format_spotlight,
            empty_message=f"You don't have any **spotlights** set in **{guild.name}**",
        )

    @spotlight.command(
        name="reset",
        description="Remove all watched keywords",
        syntax="{prefix}spotlight reset",
        example="{prefix}spotlight reset",
        permission="none",
        bot="none",
    )
    async def spotlight_reset(self, ctx: commands.Context):
        guild = await self._require_guild(ctx)
        if not guild:
            return

        spotlights = await self.bot.usersdb.get_user_spotlights(
            str(ctx.author.id),
            guild.id,
        )
        if not spotlights:
            return await embeds.warn(
                ctx,
                f"You don't have any **spotlights** to reset in **{guild.name}**",
            )

        count = len(spotlights)
        confirmed, message = await embeds.confirm(ctx, f"spotlight ({count})")
        if not confirmed:
            return

        deleted = await self.bot.usersdb.reset_spotlights(str(ctx.author.id), guild.id)
        events = self.bot.get_cog("SpotlightEvents")
        if events:
            events.invalidate_spotlight_cache()
        return await embeds.success(
            ctx,
            f"Removed all **{deleted}** spotlight(s) in **{guild.name}**",
            message=message,
        )

    @spotlight.command(
        name="ignore",
        description="Ignore a member, channel, or role for spotlight notifications (leave empty to list)",
        syntax="/utility spotlight ignore [target]",
        example="/utility spotlight ignore alice",
        bot="none",
    )
    async def spotlight_ignore(self, ctx: commands.Context, *, target: str = None):
        if not target or target.lower() == "list":
            return await self._spotlight_ignore_list(ctx)

        guild = await self._require_guild(ctx)
        if not guild:
            return

        member_result = await self.bot.find.member(guild, target)
        if member_result.found:
            target_type = "member"
            resolved = member_result.result
            label = resolved.name
        else:
            channel_result = await self.bot.find.channel(guild, target)
            if channel_result.found:
                target_type = "channel"
                resolved = channel_result.result
                label = f"#{resolved.name}"
            else:
                role_result = await self.bot.find.role(guild, target)
                if not role_result.found:
                    return await embeds.warn(
                        ctx,
                        "I couldn't find a **member**, **channel**, or **role** with that input",
                    )
                target_type = "role"
                resolved = role_result.result
                label = f"@{resolved.name}"

        now_ignored = await self.bot.usersdb.toggle_spotlight_ignore(
            str(ctx.author.id),
            target_type,
            resolved.id,
        )
        events = self.bot.get_cog("SpotlightEvents")
        if events:
            events.invalidate_ignore_cache(ctx.author.id)
        if now_ignored:
            return await embeds.success(ctx, f"Now ignoring **{label}** for spotlights")
        return await embeds.success(ctx, f"No longer ignoring **{label}** for spotlights")

    async def _spotlight_ignore_list(self, ctx: commands.Context):
        guild = await self._require_guild(ctx)
        if not guild:
            return

        ignores = await self.bot.usersdb.get_spotlight_ignores(str(ctx.author.id))
        if not ignores:
            return await embeds.warn(ctx, "You don't have any **spotlight ignores** set")

        lines = []
        for entry in ignores:
            target_type = entry["target_type"]
            target_id = entry["target_id"]
            label = f"`{target_id}`"

            if guild:
                if target_type == "member":
                    member = guild.get_member(target_id)
                    if member:
                        label = member.name
                elif target_type == "channel":
                    channel = guild.get_channel(target_id)
                    if channel:
                        label = f"#{channel.name}"
                elif target_type == "role":
                    role = guild.get_role(target_id)
                    if role:
                        label = f"@{role.name}"

            lines.append(f"**{target_type}** - {label}")

        return await embeds.list_paginated(
            ctx=ctx,
            items=lines,
            title="Spotlight Ignores",
            formatter=lambda idx, line: line,
            empty_message="You don't have any **spotlight ignores** set",
        )


async def setup(bot: commands.Bot):
    cog = Spotlight(bot)
    slash.mount(bot, cog, "utility", {"spotlight": "spotlight"})
    await bot.add_cog(cog)
