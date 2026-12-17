import asyncio
from datetime import datetime, timedelta

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from handlers.parser import parse_duration, parse_duration_and_reason, parse_silent_flag
from handlers.permission import bot_missing
from utils import slash
from utils.setup import hybrid


class Mute(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def do_mute(
        self,
        ctx,
        member: discord.Member,
        role_name: str,
        mute_type: str,
        duration: str = None,
        reason: str = None,
        silent: bool = False,
    ):
        role = await self.bot.moderation.role(ctx.guild, role_name)
        if not role:
            return await embeds.warn(ctx, "The **mute** role is lost, please run `/overview mute` first")

        if role in member.roles:
            return await embeds.warn(ctx, f"**{member.name}** is **already {mute_type}d**")

        if not await self.bot.perms.checkhierarchy(ctx, member, mute_type):
            return

        try:
            await member.add_roles(role, reason=reason or f"{mute_type.capitalize()}d by {ctx.author}")
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx))

        expires_at = None
        if duration:
            delta = parse_duration(duration)
            if delta:
                expires_at = datetime.utcnow() + delta

        if not await self.bot.guildsdb.add_mute(
            str(ctx.guild.id),
            str(member.id),
            mute_type,
            expires_at=expires_at,
            moderator_id=str(ctx.author.id),
            reason=reason,
        ):
            try:
                await member.remove_roles(role, reason="Mute rollback")
            except discord.Forbidden:
                pass
            return await embeds.warn(ctx, "Failed to record mute")

        mute_names = {"mute": "muted", "imute": "image muted", "rmute": "reaction muted"}
        mute_name = mute_names.get(mute_type, f"{mute_type}d")
        time_str = f" for **{duration}**" if duration and expires_at else ""

        await self.bot.moderation.add_case_and_log(ctx.guild, mute_type, ctx.author, member, reason, duration)

        if not silent:
            asyncio.create_task(self.bot.moderation.dm_user(member, ctx.guild, mute_type, ctx.author, reason, duration))

        await self.bot.moderation.send_response(
            ctx,
            mute_type,
            member,
            reason,
            duration,
            default=f"**{member.name}** is now **{mute_name}**{time_str} successfully",
        )

    async def do_unmute(self, ctx, member: discord.Member, role_name: str, mute_type: str):
        role = await self.bot.moderation.role(ctx.guild, role_name)
        if not role:
            return await embeds.warn(ctx, "The **mute** role is lost, please run `/overview mute` first")

        if role not in member.roles:
            return await embeds.warn(ctx, f"**{member.name}** is **not {mute_type}d**")

        try:
            await member.remove_roles(role, reason=f"Un{mute_type}d by {ctx.author}")
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx))

        # Remove mute using normalized table
        await self.bot.guildsdb.remove_mute(str(ctx.guild.id), str(member.id), mute_type)

        unmute_names = {"mute": "unmuted", "imute": "image unmuted", "rmute": "reaction unmuted"}
        unmute_name = unmute_names.get(mute_type, f"un{mute_type}d")

        await self.bot.moderation.add_case_and_log(ctx.guild, f"un{mute_type}", ctx.author, member)

        asyncio.create_task(self.bot.moderation.dm_user(member, ctx.guild, f"un{mute_type}", ctx.author))

        await self.bot.moderation.send_response(
            ctx,
            f"un{mute_type}",
            member,
            default=f"**{member.name}** is now **{unmute_name}** successfully",
        )

    @hybrid.command(
        name="mute",
        aliases=["sybau"],
        description="Mute a member",
        syntax="{prefix}mute (user) (duration) (reason)",
        example="{prefix}mute bob 1h too awesome",
        permission="manage_messages",
        bot="manage_roles",
    )
    @app_commands.describe(member="Mute a member in current channel", args="(duration) (reason) for the mute")
    async def mute(self, ctx: commands.Context, member: discord.Member, *, args: str = None):
        silent, args = parse_silent_flag(args)
        delta, reason = parse_duration_and_reason(args)
        duration = args.strip().split(maxsplit=1)[0] if (delta and args) else None

        # Find the member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        await self.do_mute(ctx, member, "muted", "mute", duration, reason, silent)

    @hybrid.command(
        name="unmute",
        description="Unmute a member",
        syntax="{prefix}unmute (user)",
        example="{prefix}unmute bob",
        permission="manage_messages",
        bot="manage_roles",
    )
    @app_commands.describe(member="The member to unmute")
    async def unmute(self, ctx: commands.Context, member: discord.Member):
        # Find the member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        await self.do_unmute(ctx, member, "muted", "mute")

    @hybrid.command(
        name="imute",
        description="Remove a member's attach files and embed links permission",
        syntax="{prefix}imute (user) (duration) (reason)",
        example="{prefix}imute bob 2h spam",
        permission="manage_messages",
        bot="manage_roles",
    )
    @app_commands.describe(member="The member to image mute", args="(duration) (reason) for the image mute")
    async def imute(self, ctx: commands.Context, member: discord.Member, *, args: str = None):
        silent, args = parse_silent_flag(args)
        delta, reason = parse_duration_and_reason(args)
        duration = args.strip().split(maxsplit=1)[0] if (delta and args) else None

        # Find the member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        await self.do_mute(ctx, member, "imuted", "imute", duration, reason, silent)

    @hybrid.command(
        name="iunmute",
        description="Restore a member's attach files and embed links permission",
        syntax="{prefix}iunmute (user)",
        example="{prefix}iunmute bob",
        permission="manage_messages",
        bot="manage_roles",
    )
    @app_commands.describe(member="The member to unimage mute")
    async def iunmute(self, ctx: commands.Context, member: discord.Member):
        # Find the member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        await self.do_unmute(ctx, member, "imuted", "imute")

    @hybrid.command(
        name="rmute",
        description="Remove a member's reaction permission",
        syntax="{prefix}rmute (user) (duration) (reason)",
        example="{prefix}rmute bob 1d spam",
        permission="manage_messages",
        bot="manage_roles",
    )
    @app_commands.describe(member="The member to reaction mute", args="(duration) (reason) for the reaction mute")
    async def rmute(self, ctx: commands.Context, member: discord.Member, *, args: str = None):
        silent, args = parse_silent_flag(args)
        delta, reason = parse_duration_and_reason(args)
        duration = args.strip().split(maxsplit=1)[0] if (delta and args) else None

        # Find the member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        await self.do_mute(ctx, member, "rmuted", "rmute", duration, reason, silent)

    @hybrid.command(
        name="runmute",
        description="Restore a member's reaction permission",
        syntax="{prefix}runmute (user)",
        example="{prefix}runmute bob",
        permission="manage_messages",
        bot="manage_roles",
    )
    @app_commands.describe(member="The member to unreaction mute")
    async def runmute(self, ctx: commands.Context, member: discord.Member):
        # Find the member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        await self.do_unmute(ctx, member, "rmuted", "rmute")

    @hybrid.command(
        name="timeout",
        aliases=["to"],
        description="Mute a member using Discord's timeout feature",
        syntax="{prefix}timeout (user) (duration) (reason)",
        example="{prefix}timeout bob 1h bad boy",
        permission="moderate_members",
        bot="moderate_members",
    )
    @app_commands.describe(member="Timeout the provided member", args="(duration) (reason) for the timeout")
    async def timeout(self, ctx: commands.Context, member: discord.Member, *, args: str = None):
        silent, args = parse_silent_flag(args)
        delta, reason = parse_duration_and_reason(args)

        # Find the member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        if not await self.bot.perms.checkhierarchy(ctx, member, "timeout"):
            return

        if not delta:
            return await embeds.warn(ctx, "Please provide a **valid format** like, **10m**, **20h**, **30d**")

        if delta > timedelta(days=28):
            return await embeds.warn(ctx, "Timeout duration cannot exceed **28 days**")

        duration = args.strip().split(maxsplit=1)[0]

        self.bot.moderation.mark_audit_handled(ctx.guild.id, member.id, "timeout")

        try:
            await member.timeout(delta, reason=reason or f"Timed out by {ctx.author}")
        except discord.Forbidden:
            self.bot.moderation.unmark_audit_handled(ctx.guild.id, member.id, "timeout")
            return await embeds.warn(ctx, bot_missing(ctx))

        await self.bot.moderation.add_case_and_log(ctx.guild, "timeout", ctx.author, member, reason, duration)

        if not silent:
            asyncio.create_task(self.bot.moderation.dm_user(member, ctx.guild, "timeout", ctx.author, reason, duration))

        await self.bot.moderation.send_response(
            ctx,
            "timeout",
            member,
            reason,
            duration,
            default=f"**{member.name}** is now **timed out** for **{duration}** successfully",
        )

    @hybrid.command(
        name="untimeout",
        aliases=["uto"],
        description="Untimeout a member",
        syntax="{prefix}untimeout (user)",
        example="{prefix}untimeout bob",
        permission="moderate_members",
        bot="moderate_members",
    )
    @app_commands.describe(member="Removes the timeout for a member")
    async def untimeout(self, ctx: commands.Context, member: discord.Member):
        # Find the member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        if not member.is_timed_out():
            return await embeds.warn(ctx, f"**{member.name}** is **not timed out**")

        self.bot.moderation.mark_audit_handled(ctx.guild.id, member.id, "untimeout")

        try:
            await member.timeout(None, reason=f"Timeout removed by {ctx.author}")
        except discord.Forbidden:
            self.bot.moderation.unmark_audit_handled(ctx.guild.id, member.id, "untimeout")
            return await embeds.warn(ctx, bot_missing(ctx))

        await self.bot.moderation.add_case_and_log(ctx.guild, "untimeout", ctx.author, member)

        asyncio.create_task(self.bot.moderation.dm_user(member, ctx.guild, "untimeout", ctx.author))

        await self.bot.moderation.send_response(
            ctx,
            "untimeout",
            member,
            default=f"**{member.name}** is **no longer timed out**",
        )

    async def mute_list(self, ctx: commands.Context, role_name: str, mute_type: str, title: str, empty: str):
        """Members with a mute, from the database and from whoever holds the role."""
        by_user = {
            int(r["user_id"]): r.get("expires_at")
            for r in await self.bot.guildsdb.get_mutes(str(ctx.guild.id), mute_type)
        }
        role = await self.bot.moderation.role(ctx.guild, role_name)
        if role:
            for member in role.members:
                by_user.setdefault(member.id, None)

        entries = []
        for uid, expires_at in by_user.items():
            member = ctx.guild.get_member(uid)
            label = f"{member.mention} (`{uid}`)" if member else f"`{uid}`"
            if expires_at:
                label += f" — ends <t:{int(expires_at.timestamp())}:R>"
            entries.append(label)

        return await embeds.list_paginated(
            ctx=ctx,
            items=entries,
            title=title,
            formatter=lambda idx, item: f"{idx}. {item}",
            empty_message=empty,
        )

    @hybrid.command(
        name="mutelist",
        description="View list of muted members",
        syntax="{prefix}mute list",
        example="{prefix}mute list",
        permission="manage_messages",
        bot="none",
    )
    async def mutelist(self, ctx: commands.Context):
        await self.mute_list(ctx, "muted", "mute", "Muted Members", "There are **no muted members** in this server")

    @hybrid.command(
        name="imutelist",
        description="View list of image muted members",
        syntax="{prefix}mute image list",
        example="{prefix}mute image list",
        permission="manage_messages",
        bot="none",
    )
    async def imutelist(self, ctx: commands.Context):
        await self.mute_list(
            ctx, "imuted", "imute", "Image Muted Members", "There are **no image muted members** in this server"
        )

    @hybrid.command(
        name="rmutelist",
        description="View list of reaction muted members",
        syntax="{prefix}mute reaction list",
        example="{prefix}mute reaction list",
        permission="manage_messages",
        bot="none",
    )
    async def rmutelist(self, ctx: commands.Context):
        await self.mute_list(
            ctx, "rmuted", "rmute", "Reaction Muted Members", "There are **no reaction muted members** in this server"
        )

    @hybrid.command(
        name="timeoutlist",
        description="View list of timed out members",
        syntax="{prefix}timeout list",
        example="{prefix}timeout list",
        permission="moderate_members",
        bot="none",
    )
    async def timeoutlist(self, ctx: commands.Context):
        members = [m for m in ctx.guild.members if m.is_timed_out()]
        return await embeds.list_paginated(
            ctx=ctx,
            items=members,
            title="Timed Out Members",
            formatter=lambda idx, m: f"{idx}. {m.mention} (`{m.id}`) — ends <t:{int(m.timed_out_until.timestamp())}:R>",
            empty_message="There are **no timed out members** in this server",
        )


async def setup(bot: commands.Bot):
    cog = Mute(bot)
    slash.mount(bot, cog, "mute", {"mute": "add", "unmute": "remove", "mutelist": "list"})
    slash.mount(bot, cog, "mute image", {"imute": "add", "iunmute": "remove", "imutelist": "list"})
    slash.mount(bot, cog, "mute reaction", {"rmute": "add", "runmute": "remove", "rmutelist": "list"})
    slash.mount(bot, cog, "timeout", {"timeout": "add", "untimeout": "remove", "timeoutlist": "list"})
    await bot.add_cog(cog)
