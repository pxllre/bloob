import asyncio
from datetime import timedelta

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.views import ConfirmView
from handlers.parser import parse_duration_and_reason, parse_silent_flag
from handlers.permission import bot_missing
from utils import slash
from utils.setup import hybrid


class Ban(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.unbanning: set[int] = set()  # guilds with an unban all running; unban cancel takes them out

    @hybrid.command(
        name="ban",
        aliases=["deport"],
        description="Ban a user",
        syntax="{prefix}ban (user) (reason)",
        example="{prefix}ban bob harmful",
        permission="ban_members",
        bot="ban_members",
    )
    @app_commands.describe(user="Ban the user from the server", reason="Reason for the ban")
    async def ban(self, ctx: commands.Context, user: discord.User, *, reason: str = None):
        silent, reason = parse_silent_flag(reason)

        result = await self.bot.find.user(ctx.guild, user)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        target_user = result.result
        is_hackban = result.isglobal

        # Check if user is a booster (only for members, not hackbans)
        is_booster = not is_hackban and isinstance(target_user, discord.Member) and target_user.premium_since
        msg = None

        if not is_hackban:
            if not await self.bot.perms.checkhierarchy(ctx, target_user, "ban"):
                return

            if is_booster:
                view = ConfirmView(ctx.author.id)
                msg = await embeds.warn(ctx, "Are you sure about banning a **server booster**?", view=view)
                await view.wait()
                if not view.value:
                    return await msg.delete()

            # Start DM in background, don't wait (unless silent)
            if not silent:
                asyncio.create_task(self.bot.moderation.dm_user(target_user, ctx.guild, "ban", ctx.author, reason))

        # Mark so the audit log listener skips the duplicate event; we log the
        # case directly below with the real moderator (the audit actor is the bot).
        self.bot.moderation.mark_audit_handled(ctx.guild.id, target_user.id, "ban")

        try:
            await ctx.guild.ban(target_user, reason=reason or f"Banned by {ctx.author}")
        except discord.Forbidden:
            self.bot.moderation.unmark_audit_handled(ctx.guild.id, target_user.id, "ban")
            if is_booster:
                return await embeds.warn(ctx, bot_missing(ctx), message=msg)
            return await embeds.warn(ctx, bot_missing(ctx))

        await self.bot.moderation.add_case_and_log(ctx.guild, "ban", ctx.author, target_user, reason)

        action_text = "hackbanned" if is_hackban else "banned"
        await self.bot.moderation.send_response(
            ctx,
            "ban",
            target_user,
            reason,
            default=f"successfully **{target_user.name}** has been **{action_text}**",
            message=msg,
        )

    @hybrid.command(
        name="softban",
        description="Ban and immediately unban a member (clears their messages)",
        syntax="{prefix}softban (user) (duration) (reason)",
        example="{prefix}softban bob 7d harmful",
        permission="ban_members",
        bot="ban_members",
    )
    @app_commands.describe(member="Softban the user from the server", args="(duration) (reason) for the softban")
    async def softban(self, ctx: commands.Context, member: discord.Member, *, args: str = None):
        silent, args = parse_silent_flag(args)
        delta, reason = parse_duration_and_reason(args)

        # Find the member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        if not await self.bot.perms.checkhierarchy(ctx, member, "softban"):
            return

        delete_days = "1d"
        if delta:
            delete_days = args.strip().split(maxsplit=1)[0]
        else:
            delta = timedelta(days=1)

        seconds = int(delta.total_seconds())
        if seconds > 604800:
            seconds = 604800

        # Create rejoin invite before softban so the DM can include {invite_url}
        invite_url = None
        if not silent:
            invite_url = await self.bot.moderation.create_punishment_invite(ctx.guild)
            asyncio.create_task(
                self.bot.moderation.dm_user(member, ctx.guild, "softban", ctx.author, reason, invite_url=invite_url)
            )

        # A softban is a ban + immediate unban. Mark both so the audit log
        # listener skips them; the softban itself is logged as one case below.
        self.bot.moderation.mark_audit_handled(ctx.guild.id, member.id, "ban")
        self.bot.moderation.mark_audit_handled(ctx.guild.id, member.id, "unban")

        try:
            await member.ban(reason=reason or f"Softbanned by {ctx.author}", delete_message_seconds=seconds)
            await ctx.guild.unban(member, reason=f"Softban unban by {ctx.author}")
        except discord.Forbidden:
            self.bot.moderation.unmark_audit_handled(ctx.guild.id, member.id, "ban")
            self.bot.moderation.unmark_audit_handled(ctx.guild.id, member.id, "unban")
            return await embeds.warn(ctx, bot_missing(ctx))

        await self.bot.moderation.add_case_and_log(ctx.guild, "softban", ctx.author, member, reason, delete_days)

        await self.bot.moderation.send_response(
            ctx,
            "softban",
            member,
            reason,
            delete_days,
            default=f"successfully **{member.name}** has been **softbanned**",
        )

    @hybrid.command(
        name="unban",
        description="Unban a user",
        syntax="{prefix}unban (user) (reason)",
        example="{prefix}unban 123456789012345678",
        permission="ban_members",
        bot="ban_members",
    )
    @app_commands.describe(user="Unban the user from the server", reason="Reason for the unban")
    async def unban(self, ctx: commands.Context, user: discord.User, *, reason: str = None):
        # The discord.User converter (slash option or prefix ID/mention) already resolved the user.
        banned_user = user

        # Check if user is hardbanned using normalized table
        is_hb = await self.bot.guildsdb.is_hardbanned(str(ctx.guild.id), str(banned_user.id))

        if is_hb:
            if not await self.bot.perms.canhardban(ctx):
                return await embeds.warn(
                    ctx, f"**{banned_user.name} is hardbanned** and can only be unbanned by a **security admin**"
                )

            # Remove from hardbans table
            await self.bot.guildsdb.remove_hardban(str(ctx.guild.id), str(banned_user.id))

        # Mark so the audit log listener skips the duplicate event; we log directly below.
        self.bot.moderation.mark_audit_handled(ctx.guild.id, banned_user.id, "unban")

        try:
            await ctx.guild.unban(banned_user, reason=reason or f"Unbanned by {ctx.author}")
        except discord.NotFound:
            self.bot.moderation.unmark_audit_handled(ctx.guild.id, banned_user.id, "unban")
            return await embeds.warn(ctx, f"**{banned_user.name}** is **not banned**")
        except discord.Forbidden:
            self.bot.moderation.unmark_audit_handled(ctx.guild.id, banned_user.id, "unban")
            return await embeds.warn(ctx, bot_missing(ctx))

        await self.bot.moderation.add_case_and_log(ctx.guild, "unban", ctx.author, banned_user, reason)

        asyncio.create_task(self.bot.moderation.dm_user(banned_user, ctx.guild, "unban", ctx.author, reason))

        await self.bot.moderation.send_response(
            ctx,
            "unban",
            banned_user,
            reason,
            default=f"successfully **{banned_user.name}** has been **unbanned**",
        )

    @hybrid.command(
        name="hardban",
        aliases=["hb"],
        syntax="{prefix}hardban (user) (reason)",
        example="{prefix}hardban 123456789012345678 harmful",
        description="Keep the member banned",
        permission="security_admin",
        bot="ban_members",
    )
    @app_commands.describe(user="The user to ban permanently", reason="Why they are being hardbanned")
    async def hardban(self, ctx: commands.Context, user: discord.User, *, reason: str = None):
        silent, reason = parse_silent_flag(reason)

        # Only owner, fake owner, or security admin can use this
        if not await self.bot.perms.canhardban(ctx):
            return await embeds.warn(ctx, "Only a **security admin can use this command**")

        result = await self.bot.find.user(ctx.guild, user)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        target_user = result.result
        is_hackban = result.isglobal

        if not is_hackban:
            # Can't hardban the owner
            if target_user.id == ctx.guild.owner_id:
                return await embeds.warn(ctx, "You **can't hardban the server owner**")

            # Can't hardban fake owner (unless you're the real owner)
            if ctx.author.id != ctx.guild.owner_id and await self.bot.perms.isfakeowner(ctx.guild.id, target_user.id):
                return await embeds.warn(ctx, "You **can't hardban the fake owner**")

            # Start DM in background (unless silent)
            if not silent:
                asyncio.create_task(self.bot.moderation.dm_user(target_user, ctx.guild, "hardban", ctx.author, reason))

        # Mark so the audit log listener skips the duplicate event; we log directly below.
        self.bot.moderation.mark_audit_handled(ctx.guild.id, target_user.id, "ban")

        try:
            await ctx.guild.ban(target_user, reason=reason or f"Hardbanned by {ctx.author}")
        except discord.Forbidden:
            self.bot.moderation.unmark_audit_handled(ctx.guild.id, target_user.id, "ban")
            return await embeds.warn(ctx, bot_missing(ctx))

        await self.bot.guildsdb.add_hardban(str(ctx.guild.id), str(target_user.id), reason)
        await self.bot.moderation.add_case_and_log(ctx.guild, "hardban", ctx.author, target_user, reason)

        action_text = "hardbanned (hackban)" if is_hackban else "hardbanned"
        await self.bot.moderation.send_response(
            ctx,
            "hardban",
            target_user,
            reason,
            default=f"successfully **{target_user.name}** has been **{action_text}**",
        )

    @hybrid.command(
        name="hardbans",
        syntax="{prefix}hardbans",
        example="{prefix}hardbans",
        description="View all hardbanned users in this server",
        permission="ban_members",
        bot="none",
    )
    async def hardbans(self, ctx: commands.Context):
        guild_id = str(ctx.guild.id)
        await self.bot.guildsdb.reconcile_hardban_cases(guild_id)

        hardban_records = await self.bot.guildsdb.get_hardbans(guild_id)

        # Pre-fetch user data to avoid async issues in formatter
        user_data = []
        for record in hardban_records:
            user_id = str(record["user_id"])
            try:
                user = await self.bot.fetch_user(int(user_id))
                user_data.append((user_id, user.name))
            except discord.NotFound:
                user_data.append((user_id, "*Unknown User*"))

        def format_hardban_final(idx: int, item: tuple) -> str:
            user_id, username = item
            return f"{idx}. `{user_id}` - **{username}**"

        return await embeds.list_paginated(
            ctx=ctx,
            items=user_data,
            title="Hardbanned Users",
            formatter=format_hardban_final,
            empty_message="There are **no hardbanned users** in this server",
        )

    @hybrid.command(
        name="unbanall",
        description="Unban all banned users",
        syntax="{prefix}unbanall",
        example="{prefix}unbanall",
        permission="server_owner",
        bot="ban_members",
    )
    async def unbanall(self, ctx: commands.Context):
        # Only owner or fake owner can use this
        is_owner = await self.bot.perms.isowner(ctx)
        if not is_owner:
            return await embeds.warn(ctx, "Only the **server owner or fake owner** can use this command")

        # Confirmation
        view = ConfirmView(ctx.author.id)
        msg = await embeds.warn(
            ctx, "Are you sure you want to **unban all users**? Hardbanned users will **not be unbanned**.", view=view
        )
        await view.wait()
        if not view.value:
            return await msg.delete()

        # Get hardbans from normalized table
        hardban_records = await self.bot.guildsdb.get_hardbans(str(ctx.guild.id))
        hardban_ids = {str(r["user_id"]) for r in hardban_records}

        bans = [ban async for ban in ctx.guild.bans()]
        if not bans:
            return await embeds.warn(ctx, "There are **no banned users** in this server", message=msg)

        await embeds.wait(ctx, f"Unbanning **{len(bans)}** users...", message=msg)

        unbanned = 0
        skipped = 0
        cancelled = False
        self.unbanning.add(ctx.guild.id)
        for ban in bans:
            if ctx.guild.id not in self.unbanning:
                cancelled = True
                break
            # Skip hardbanned users
            if str(ban.user.id) in hardban_ids:
                skipped += 1
                continue
            try:
                await ctx.guild.unban(ban.user, reason=f"Unban all by {ctx.author}")
                unbanned += 1
            except discord.HTTPException:
                pass  # already unbanned, or not allowed; carry on so the guild leaves self.unbanning

        self.unbanning.discard(ctx.guild.id)

        result_msg = f"successfully **unbanned** `{unbanned}` user(s)"
        if skipped > 0:
            result_msg += f" (skipped `{skipped}` hardbanned)"
        if cancelled:
            result_msg = f"Cancelled after **unbanning** `{unbanned}` user(s)"

        await embeds.success(ctx, result_msg, message=msg)

    @hybrid.command(
        name="unbanallcancel",
        description="Cancel a running unban all task",
        syntax="{prefix}unban cancel",
        example="{prefix}unban cancel",
        permission="server_owner",
        bot="none",
    )
    async def unbanallcancel(self, ctx: commands.Context):
        if not await self.bot.perms.isowner(ctx):
            return await embeds.warn(ctx, "Only the **server owner or fake owner** can use this command")
        if ctx.guild.id not in self.unbanning:
            return await embeds.warn(ctx, "There's no **unban all** running in this server")
        self.unbanning.discard(ctx.guild.id)
        return await embeds.success(ctx, "Cancelled the running **unban all**")


async def setup(bot: commands.Bot):
    cog = Ban(bot)
    slash.mount(bot, cog, "unban", {"unban": "user", "unbanall": "all", "unbanallcancel": "cancel"})
    slash.mount(bot, cog, "hardban", {"hardban": "add", "hardbans": "list"})
    await bot.add_cog(cog)
