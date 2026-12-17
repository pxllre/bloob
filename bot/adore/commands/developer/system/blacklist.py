import logging
from typing import Literal

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils.constants import DEV_GUILD_ID
from utils.setup import hybrid

log = logging.getLogger(__name__)


class Blacklist(commands.Cog):
    """Global user and server blacklist."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_check(self, ctx: commands.Context) -> bool:
        return await self.bot.is_owner(ctx.author)

    @hybrid.group(
        name="blacklist",
        description="Manage blacklisted users and servers",
        syntax="/blacklist (subcommand)",
        example="/blacklist add user 123456789 abuse",
        permission="Developer",
        invoke_without_command=True,
    )
    @app_commands.guilds(DEV_GUILD_ID)
    @app_commands.default_permissions(administrator=True)
    @commands.is_owner()
    async def blacklist(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="blacklist")

    @blacklist.command(
        name="add",
        description="Blacklist a user or server",
        syntax="/blacklist add (user|server) (id) [reason]",
        example="/blacklist add user 123456789 abuse",
        permission="Developer",
    )
    @app_commands.rename(kind="type", target_id="id")
    @app_commands.describe(
        kind="Whether to blacklist a user or server",
        target_id="The user ID or server ID to blacklist",
        reason="Reason for blacklisting",
    )
    @commands.is_owner()
    async def blacklist_add(
        self,
        ctx: commands.Context,
        kind: Literal["user", "server"],
        target_id: str,
        *,
        reason: str | None = None,
    ):
        clean_id = target_id.strip().strip("<@!>")
        if not clean_id.isdigit():
            return await embeds.warn(ctx, f"Please provide a **valid {kind} ID**")

        reason_txt = f" - `{reason}`" if reason else ""

        if kind == "user":
            if await self.bot.system.isblacklisteduser(clean_id):
                return await embeds.warn(ctx, f"User `{clean_id}` is **already** blacklisted")

            await self.bot.system.blacklistuser(clean_id, reason)
            user = self.bot.get_user(int(clean_id))
            label = f"`{user}` (`{clean_id}`)" if user else f"`{clean_id}`"
            return await embeds.success(ctx, f"**Blacklisted** user {label}{reason_txt}")

        # kind == "server"
        guild_id = int(clean_id)
        guild = self.bot.get_guild(guild_id)
        name = guild.name if guild else clean_id

        if await self.bot.system.isblockedserver(clean_id):
            return await embeds.warn(ctx, f"Server `{name}` (`{clean_id}`) is **already** blacklisted")

        await self.bot.system.blockserver(clean_id, reason, ctx.author.id)
        if guild:
            try:
                await guild.leave()
            except Exception:
                log.exception("blacklist_add failed")

        return await embeds.success(ctx, f"**Blacklisted** server `{name}` (`{clean_id}`){reason_txt}")

    @blacklist.command(
        name="remove",
        description="Remove a user or server from the blacklist",
        syntax="/blacklist remove (user|server) (id) [reason]",
        example="/blacklist remove user 123456789",
        permission="Developer",
    )
    @app_commands.rename(kind="type", target_id="id")
    @app_commands.describe(
        kind="Whether to unblacklist a user or server",
        target_id="The user ID or server ID to remove",
        reason="Reason for removing from blacklist",
    )
    @commands.is_owner()
    async def blacklist_remove(
        self,
        ctx: commands.Context,
        kind: Literal["user", "server"],
        target_id: str,
        *,
        reason: str | None = None,
    ):
        clean_id = target_id.strip().strip("<@!>")
        if not clean_id.isdigit():
            return await embeds.warn(ctx, f"Please provide a **valid {kind} ID**")

        reason_txt = f" - `{reason}`" if reason else ""

        if kind == "user":
            if not await self.bot.system.isblacklisteduser(clean_id):
                return await embeds.warn(ctx, f"User `{clean_id}` is **not** blacklisted")

            await self.bot.system.unblacklistuser(clean_id)
            return await embeds.success(ctx, f"**Unblacklisted** user `{clean_id}`{reason_txt}")

        # kind == "server"
        if not await self.bot.system.isblockedserver(clean_id):
            return await embeds.warn(ctx, f"Server `{clean_id}` is **not** blacklisted")

        await self.bot.system.unblockserver(clean_id)
        return await embeds.success(ctx, f"**Unblacklisted** server `{clean_id}`{reason_txt}")

    @blacklist.command(
        name="list",
        description="List blacklisted users or servers",
        syntax="/blacklist list [user|server]",
        example="/blacklist list user",
        permission="Developer",
    )
    @app_commands.rename(kind="type")
    @app_commands.describe(kind="Whether to list blacklisted users or servers")
    @commands.is_owner()
    async def blacklist_list(
        self,
        ctx: commands.Context,
        kind: Literal["user", "server"] = "user",
    ):
        if kind == "user":
            users = await self.bot.system.getblacklistedusers()

            def format_user(idx: int, userid: str) -> str:
                return f"{idx}. <@{userid}> (`{userid}`)"

            return await embeds.list_paginated(
                ctx=ctx,
                items=users,
                title="Blacklisted Users",
                formatter=format_user,
                empty_message="No **blacklisted** users",
            )

        rows = await self.bot.system.getblockedservers()

        def format_row(idx: int, row: dict) -> str:
            gid = row["guild_id"]
            guild = self.bot.get_guild(int(gid))
            name = guild.name if guild else "Unknown"
            reason = row.get("reason") or "-"
            return f"{idx}. **{name}** (`{gid}`) - `{reason}`"

        return await embeds.list_paginated(
            ctx=ctx,
            items=rows,
            title="Blacklisted Servers",
            formatter=format_row,
            empty_message="No **blacklisted** servers",
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(Blacklist(bot), guild=discord.Object(id=DEV_GUILD_ID))
