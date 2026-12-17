import asyncio
from datetime import datetime

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from handlers.parser import parse_duration_and_reason, parse_silent_flag
from handlers.permission import bot_missing
from utils import slash
from utils.setup import hybrid


class Jail(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="jail",
        description="Jail a member",
        syntax="{prefix}jail (user) (duration) (reason)",
        example="{prefix}jail bob 1h being weird",
        permission="kick_members+moderate_members",
        bot="manage_roles",
    )
    @app_commands.describe(member="Jails the mentioned user", args="Optional duration followed by reason")
    async def jail(self, ctx: commands.Context, member: discord.Member, *, args: str = None):
        silent, args = parse_silent_flag(args)
        delta, reason = parse_duration_and_reason(args)

        # Find the member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        role = await self.bot.moderation.role(ctx.guild, "jailed")
        if not role:
            return await embeds.warn(ctx, "The **jailed** role is lost, please run `/overview jail` first")

        if role in member.roles:
            return await embeds.warn(ctx, f"**{member.name}** is **already** jailed")

        if not await self.bot.perms.checkhierarchy(ctx, member, "jail"):
            return

        roles_to_remove = [
            r for r in member.roles if r != ctx.guild.default_role and r < ctx.guild.me.top_role and not r.managed
        ]
        saved_role_ids = [r.id for r in roles_to_remove]

        expires_at = None
        duration = None
        if delta:
            expires_at = datetime.utcnow() + delta
            duration = args.strip().split(maxsplit=1)[0]

        new_roles = [r for r in member.roles if r not in roles_to_remove and r != ctx.guild.default_role]
        if role not in new_roles:
            new_roles.append(role)

        try:
            await member.edit(roles=new_roles, reason=reason or f"Jailed by {ctx.author}")
        except (discord.Forbidden, discord.HTTPException):
            # Fallback to individual role changes if bulk edit fails
            for r in roles_to_remove:
                try:
                    await member.remove_roles(r, reason=f"Jailed by {ctx.author}")
                except discord.Forbidden:
                    pass

            try:
                await member.add_roles(role, reason=reason or f"Jailed by {ctx.author}")
            except discord.Forbidden:
                return await embeds.warn(ctx, bot_missing(ctx))

        await self.bot.guildsdb.add_jail(
            str(ctx.guild.id), str(member.id), expires_at=expires_at, saved_roles=saved_role_ids
        )

        time_str = f" for **{duration}**" if duration and expires_at else ""

        asyncio.create_task(self.bot.moderation.notify_jail_channel(ctx.guild, member, ctx.author, reason, duration))

        if not silent:
            asyncio.create_task(self.bot.moderation.dm_user(member, ctx.guild, "jail", ctx.author, reason, duration))

        await asyncio.gather(
            self.bot.moderation.send_response(
                ctx,
                "jail",
                member,
                reason,
                duration,
                default=f"**{member.name}** has been **jailed**{time_str} successfully",
            ),
            self.bot.moderation.add_case_and_log(ctx.guild, "jail", ctx.author, member, reason, duration),
        )

    @hybrid.command(
        name="unjail",
        description="Unjail a member",
        syntax="{prefix}unjail (user)",
        example="{prefix}unjail bob",
        permission="kick_members+moderate_members",
        bot="manage_roles",
    )
    @app_commands.describe(member="The member to unjail")
    async def unjail(self, ctx: commands.Context, member: discord.Member):
        # Find the member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        role = await self.bot.moderation.role(ctx.guild, "jailed")
        if not role:
            return await embeds.warn(ctx, "The **jailed** role is lost, please run `/overview jail` first")

        if role not in member.roles:
            return await embeds.warn(ctx, f"**{member.name}** is **not** jailed")

        # Remove jail and get saved roles (atomic DELETE RETURNING)
        saved_roles = await self.bot.guildsdb.remove_jail(str(ctx.guild.id), str(member.id))

        restored_roles = []
        if saved_roles:
            for role_id in saved_roles:
                r = ctx.guild.get_role(role_id)
                if r and r < ctx.guild.me.top_role and not r.managed:
                    # Skip roles with moderation permissions
                    if self.bot.perms.has_dangerous_perms(r):
                        continue
                    restored_roles.append(r)

        new_roles = [r for r in member.roles if r != role and r != ctx.guild.default_role]
        for r in restored_roles:
            if r not in new_roles:
                new_roles.append(r)

        try:
            await member.edit(roles=new_roles, reason=f"Unjailed by {ctx.author} - restoring roles")
        except (discord.Forbidden, discord.HTTPException):
            try:
                await member.remove_roles(role, reason=f"Unjailed by {ctx.author}")
            except discord.Forbidden:
                pass
            for r in restored_roles:
                try:
                    await member.add_roles(r, reason=f"Unjailed by {ctx.author} - restoring roles")
                except discord.Forbidden:
                    pass

        asyncio.create_task(self.bot.moderation.dm_user(member, ctx.guild, "unjail", ctx.author))

        await asyncio.gather(
            self.bot.moderation.send_response(
                ctx,
                "unjail",
                member,
                default=f"**{member.name}** has been **unjailed** successfully",
            ),
            self.bot.moderation.add_case_and_log(ctx.guild, "unjail", ctx.author, member),
        )

    @hybrid.command(
        name="jaillist",
        description="View a list of all jailed members",
        syntax="{prefix}jail list",
        example="{prefix}jail list",
        permission="kick_members+moderate_members",
        bot="none",
    )
    async def jaillist(self, ctx: commands.Context):
        guild_id = str(ctx.guild.id)
        db_jails = await self.bot.guildsdb.get_jails(guild_id)
        by_user: dict[int, datetime | None] = {int(r["user_id"]): r.get("expires_at") for r in db_jails}

        role = await self.bot.moderation.role(ctx.guild, "jailed")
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
            title="Jailed Members",
            formatter=lambda idx, item: f"{idx}. {item}",
            empty_message="There are **no jailed members** in this server",
        )


async def setup(bot: commands.Bot):
    cog = Jail(bot)
    slash.mount(bot, cog, "jail", {"jail": "add", "unjail": "remove", "jaillist": "list"})
    await bot.add_cog(cog)
