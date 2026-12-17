import asyncio

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.views import ConfirmView
from handlers.parser import parse_silent_flag
from handlers.permission import bot_missing
from utils.setup import hybrid


class Kick(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="kick",
        aliases=["boot"],
        description="Kick a member from the server",
        syntax="{prefix}kick (user) (reason)",
        example="{prefix}kick bob You need a break",
        permission="kick_members",
        bot="kick_members",
    )
    @app_commands.describe(member="Kicks the mentioned user from the guild", reason="Reason for the kick")
    async def kick(self, ctx: commands.Context, member: discord.Member, *, reason: str = None):
        silent, reason = parse_silent_flag(reason)

        # Find the member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        if not await self.bot.perms.checkhierarchy(ctx, member, "kick"):
            return

        msg = None
        if member.premium_since:
            view = ConfirmView(ctx.author.id)
            msg = await embeds.warn(ctx, "Are you sure about kicking a **server booster**?", view=view)
            await view.wait()
            if not view.value:
                return await msg.delete()

        # Start DM in background (unless silent)
        if not silent:
            asyncio.create_task(self.bot.moderation.dm_user(member, ctx.guild, "kick", ctx.author, reason))

        # Mark so the audit log listener skips the duplicate event; we log the
        # case directly below with the real moderator (the audit actor is the bot).
        self.bot.moderation.mark_audit_handled(ctx.guild.id, member.id, "kick")

        try:
            await member.kick(reason=reason or f"Kicked by {ctx.author}")
        except discord.Forbidden:
            self.bot.moderation.unmark_audit_handled(ctx.guild.id, member.id, "kick")
            if member.premium_since:
                return await embeds.warn(ctx, bot_missing(ctx), message=msg)
            return await embeds.warn(ctx, bot_missing(ctx))

        await self.bot.moderation.add_case_and_log(ctx.guild, "kick", ctx.author, member, reason)

        await self.bot.moderation.send_response(
            ctx,
            "kick",
            member,
            reason,
            default=f"**{member.name}** has been **kicked** successfully",
            message=msg,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(Kick(bot))
