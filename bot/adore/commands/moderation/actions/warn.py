import asyncio

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from handlers.parser import parse_silent_flag
from utils import slash
from utils.setup import hybrid


class Warn(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _get_warn_cases(self, guild_id: str, user_id: str) -> list:
        cases = await self.bot.guildsdb.get_cases(guild_id, user_id)
        return [c for c in cases if c["action"] == "warn"]

    @hybrid.command(
        name="warn",
        description="Warn a member and private message them the warning",
        syntax="{prefix}warn (user) (reason)",
        example="{prefix}warn bob rude",
        permission="manage_messages",
        bot="none",
    )
    @app_commands.describe(member="The member to warn", reason="Why they are being warned")
    async def warn(self, ctx: commands.Context, member: discord.Member, *, reason: str = None):
        silent, reason = parse_silent_flag(reason)

        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        if not await self.bot.perms.checkhierarchy(ctx, member, "warn"):
            return

        await self.bot.moderation.add_case_and_log(ctx.guild, "warn", ctx.author, member, reason)

        if not silent:
            asyncio.create_task(self.bot.moderation.dm_user(member, ctx.guild, "warn", ctx.author, reason))

        await self.bot.moderation.send_response(
            ctx,
            "warn",
            member,
            reason,
            default=f"successfully **{member.name}** has been **warned**",
        )

    @hybrid.command(
        name="clearwarns",
        description="Clear all warnings for the mentioned member",
        syntax="{prefix}clearwarns (user)",
        example="{prefix}clearwarns bob",
        permission="manage_messages",
        bot="none",
    )
    @app_commands.describe(member="The member whose warnings to clear")
    async def clearwarns(self, ctx: commands.Context, member: discord.Member):
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result
        guild_id = str(ctx.guild.id)
        user_id = str(member.id)

        warn_cases = await self._get_warn_cases(guild_id, user_id)
        if not warn_cases:
            return await embeds.warn(ctx, f"**{member.name} has no warnings**")

        count = len(warn_cases)
        confirmed, message = await embeds.confirm(ctx, f"warning for **{member.name}** ({count})")
        if not confirmed:
            return

        await self.bot.guildsdb.clear_warn_cases(guild_id, user_id)
        await self.bot.moderation.add_case_and_log(ctx.guild, "clearwarns", ctx.author, member)

        await embeds.success(
            ctx,
            f"Cleared **{count}** warning(s) for **{member.name}**",
            message=message,
        )

    @hybrid.command(
        name="warnings",
        aliases=["warns"],
        description="View warnings for a member",
        syntax="{prefix}warnings (user)",
        example="{prefix}warnings bob",
        permission="manage_messages",
        bot="none",
    )
    @app_commands.describe(member="Whose warnings to view")
    async def warnings(self, ctx: commands.Context, member: discord.User):
        result = await self.bot.find.user(ctx, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result
        guild_id = str(ctx.guild.id)
        warn_cases = await self._get_warn_cases(guild_id, str(member.id))

        if not warn_cases:
            return await embeds.warn(ctx, f"**{member.name}** was never warned")

        mod = self.bot.moderation

        def format_case(idx, case):
            mod_id = str(case["moderator_id"])
            mod_member = ctx.guild.get_member(int(mod_id))
            mod_name = mod_member.name if mod_member else "Unknown"
            reason = case.get("reason") or "No reason provided"
            unix_ts = int(case["created_at"].timestamp())
            return "\n".join(
                [
                    mod.format_case_header(case["case_id"], "warn"),
                    f"**Punished:** <t:{unix_ts}:f>",
                    f"**Moderator:** {mod_name} (`{mod_id}`)",
                    f"**Reason:** {reason}",
                ]
            )

        await embeds.list_paginated(
            ctx,
            warn_cases,
            f"Punishment History for {member.name} on {mod.format_action('warn')}",
            format_case,
            entry_noun=("punishment", "punishments"),
            separator="\n\n",
        )


async def setup(bot: commands.Bot):
    cog = Warn(bot)
    slash.mount(bot, cog, "warn", {"warn": "add", "warnings": "list", "clearwarns": "clear"})
    await bot.add_cog(cog)
