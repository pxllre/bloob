import logging

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils.constants import DEV_GUILD_ID
from utils.setup import hybrid

log = logging.getLogger(__name__)


class ServerDev(commands.Cog):
    """Developer guild blocklist + listing."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_check(self, ctx: commands.Context) -> bool:
        return await self.bot.is_owner(ctx.author)

    @hybrid.group(
        name="devserver",
        aliases=["devguild"],
        description="Manage blacklisted servers",
        syntax="/devserver (subcommand)",
        example="/devserver blacklist 123456789 abuse",
        permission="Developer",
        invoke_without_command=True,
    )
    @app_commands.guilds(DEV_GUILD_ID)
    @app_commands.default_permissions(administrator=True)
    @commands.is_owner()
    async def server(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="devserver")

    @server.command(
        name="blacklist",
        aliases=["block"],
        description="Blacklist a server and leave it",
        syntax="/devserver blacklist (server id) [reason]",
        example="/devserver blacklist 123456789 abuse",
        permission="Developer",
    )
    @app_commands.describe(guild_id="Server ID to blacklist", reason="Reason for blacklisting")
    @commands.is_owner()
    async def server_blacklist(self, ctx: commands.Context, guild_id: str, *, reason: str | None = None):
        if not guild_id.isdigit():
            return await embeds.warn(ctx, "Please provide a **valid server ID**")

        gid = int(guild_id)
        guild = self.bot.get_guild(gid)
        name = guild.name if guild else guild_id

        if await self.bot.system.isblockedserver(guild_id):
            return await embeds.warn(ctx, f"`{name}` (`{guild_id}`) is **already** blacklisted")

        await self.bot.system.blockserver(guild_id, reason, ctx.author.id)
        if guild:
            try:
                await guild.leave()
            except Exception:
                log.exception("server_blacklist failed")

        reason_txt = f" - `{reason}`" if reason else ""
        return await embeds.success(ctx, f"**Blacklisted** `{name}` (`{guild_id}`){reason_txt}")

    @server.command(
        name="unblacklist",
        aliases=["unblock"],
        description="Remove a server from the blacklist",
        syntax="/devserver unblacklist (server id) [reason]",
        example="/devserver unblacklist 123456789",
        permission="Developer",
    )
    @app_commands.describe(guild_id="Server ID to unblacklist", reason="Reason for unblacklisting")
    @commands.is_owner()
    async def server_unblacklist(self, ctx: commands.Context, guild_id: str, *, reason: str | None = None):
        if not guild_id.isdigit():
            return await embeds.warn(ctx, "Please provide a **valid server ID**")

        if not await self.bot.system.isblockedserver(guild_id):
            return await embeds.warn(ctx, f"Server `{guild_id}` is **not** blacklisted")

        await self.bot.system.unblockserver(guild_id)
        reason_txt = f" - `{reason}`" if reason else ""
        return await embeds.success(ctx, f"**Unblacklisted** `{guild_id}`{reason_txt}")

    @server.command(
        name="blacklists",
        aliases=["blocks", "blocklist", "blocked"],
        description="List blacklisted servers",
        syntax="/devserver blacklists",
        example="/devserver blacklists",
        permission="Developer",
    )
    @commands.is_owner()
    async def server_blacklists(self, ctx: commands.Context):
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

    @hybrid.command(
        name="servers",
        description="List all servers the bot is in",
        syntax="/servers",
        example="/servers",
        permission="Developer",
    )
    @app_commands.guilds(DEV_GUILD_ID)
    @app_commands.default_permissions(administrator=True)
    @commands.is_owner()
    async def servers(self, ctx: commands.Context):
        guilds = sorted(self.bot.guilds, key=lambda g: g.member_count or 0, reverse=True)

        def format_guild(idx: int, guild: discord.Guild) -> str:
            owner = guild.owner
            if owner:
                owner_txt = f"**{owner}**(`{owner.id}`)"
            else:
                owner_txt = f"**unknown**(`{guild.owner_id}`)"
            members = guild.member_count or 0
            return f"{idx}. `{guild.id}` owned by {owner_txt} with {members} members"

        return await embeds.list_paginated(
            ctx=ctx,
            items=guilds,
            title="Servers",
            formatter=format_guild,
            empty_message="Bot is not in any servers",
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(ServerDev(bot), guild=discord.Object(id=DEV_GUILD_ID))
