import asyncio
import logging
from datetime import datetime, timedelta

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from utils import slash
from utils.setup import hybrid

log = logging.getLogger(__name__)


class Invites(commands.Cog):
    """Invite tracking commands"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.group(
        name="invite",
        aliases=["inv"],
        description="View invite statistics",
        syntax="{prefix}invite (member)",
        example="{prefix}invite bob",
        permission="none",
        invoke_without_command=True,
        fallback="count",
        bot="none",
    )
    async def invite(self, ctx: commands.Context, *, member: discord.Member = None):
        """View invite count for yourself or a member."""
        # Find target member
        if member:
            result = await self.bot.find.member(ctx.guild, member)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            target = result.result
        else:
            target = ctx.author

        guild_id = str(ctx.guild.id)
        user_id = str(target.id)

        # Get invite count
        invited_members = await self.bot.usersdb.get_user_invited_members(guild_id, user_id, limit=1000)
        invite_count = len(invited_members)

        # Get time ranges for stats
        now = datetime.utcnow()
        day_ago = now - timedelta(days=1)
        week_ago = now - timedelta(days=7)
        month_ago = now - timedelta(days=30)

        # Count invites by time period
        invites_24h = sum(
            1
            for inv in invited_members
            if (inv["joined_at"].replace(tzinfo=None) if inv["joined_at"].tzinfo else inv["joined_at"]) >= day_ago
        )
        invites_7d = sum(
            1
            for inv in invited_members
            if (inv["joined_at"].replace(tzinfo=None) if inv["joined_at"].tzinfo else inv["joined_at"]) >= week_ago
        )
        invites_30d = sum(
            1
            for inv in invited_members
            if (inv["joined_at"].replace(tzinfo=None) if inv["joined_at"].tzinfo else inv["joined_at"]) >= month_ago
        )

        # Build embed
        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(
            title=f"Invite Stats for {target.name}",
            color=embed_color,
            description=f"{target.mention} has invited **{invite_count}** member{'s' if invite_count != 1 else ''}",
        )

        embed.add_field(name="Last 24 Hours", value=f"{invites_24h} invites", inline=True)
        embed.add_field(name="Last 7 Days", value=f"{invites_7d} invites", inline=True)
        embed.add_field(name="Last 30 Days", value=f"{invites_30d} invites", inline=True)

        embed.set_thumbnail(url=target.display_avatar.url)
        embed.set_footer(text=f"User ID: {target.id}")

        await ctx.send(view=layout_view(*embed_items(embed), accent=embed_color), allowed_mentions=ALLOWED_MENTIONS)

    @invite.command(
        name="list",
        aliases=["show"],
        description="View list of members invited by a user",
        syntax="{prefix}invite list (member)",
        example="{prefix}invite list bob",
        permission="none",
        bot="none",
    )
    @app_commands.describe(member="Whose invites to list (defaults to you)")
    async def invite_list(self, ctx: commands.Context, *, member: discord.Member = None):
        """View list of members invited by a user."""
        # Find target member
        if member:
            result = await self.bot.find.member(ctx.guild, member)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            target = result.result
        else:
            target = ctx.author

        if (
            target.id != ctx.author.id
            and not ctx.author.guild_permissions.manage_guild
            and not await self.bot.perms.isowner(ctx)
        ):
            return await embeds.warn(
                ctx, "You need the **Manage Server** permission to view other members' invited list"
            )

        guild_id = str(ctx.guild.id)
        user_id = str(target.id)

        # Get invited members
        invited_members = await self.bot.usersdb.get_user_invited_members(guild_id, user_id, limit=100)

        if not invited_members:
            return await embeds.warn(ctx, f"{target.mention} hasn't **invited** anyone yet")

        # Build embed
        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(title=f"Members Invited by {target.name}", color=embed_color, description="")

        for inv in invited_members[:10]:  # Show first 10
            invited_user = ctx.guild.get_member(int(inv["user_id"]))
            user_mention = invited_user.mention if invited_user else f"<@{inv['user_id']}>"
            timestamp = int(inv["joined_at"].timestamp())
            invite_code = inv["invite_code"] or "Unknown"
            embed.description += f"{user_mention} - `{invite_code}` - <t:{timestamp}:R>\n"

        embed.set_footer(text=f"Total: {len(invited_members)} invites | Showing first 10")
        embed.set_thumbnail(url=target.display_avatar.url)

        await ctx.send(view=layout_view(*embed_items(embed), accent=embed_color), allowed_mentions=ALLOWED_MENTIONS)

    @invite.command(
        name="view",
        aliases=["info"],
        description="View information about an invite code",
        syntax="{prefix}invite view (code)",
        example="{prefix}invite view discord",
        permission="none",
        bot="none",
    )
    @app_commands.describe(invite_code="The invite code or link to look up")
    async def invite_view(self, ctx: commands.Context, invite_code: str = None):
        """View information about a specific invite code."""
        if not invite_code:
            return await ctx.invoke(self.bot.get_command("help"), command="invite view")

        if not ctx.author.guild_permissions.manage_guild and not await self.bot.perms.isowner(ctx):
            return await embeds.warn(ctx, "You need the **Manage Server** permission to inspect invite codes")

        guild_id = str(ctx.guild.id)

        # Get invite info from database
        invite_info = await self.bot.usersdb.get_invite_info(guild_id, invite_code)

        if not invite_info:
            return await embeds.warn(ctx, f"No information found for invite code `{invite_code}`")

        inviter_id = invite_info["inviter_id"]
        uses = invite_info["uses"]
        created_at = invite_info["created_at"]
        updated_at = invite_info["updated_at"]

        # Get inviter member
        inviter = ctx.guild.get_member(int(inviter_id))
        inviter_name = inviter.name if inviter else f"Unknown User ({inviter_id})"

        # Build embed
        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(title=f"Invite Code: {invite_code}", color=embed_color)

        embed.add_field(name="Inviter", value=f"{inviter.mention if inviter else inviter_name}", inline=True)
        embed.add_field(name="Uses", value=f"{uses}", inline=True)
        embed.add_field(name="Created", value=f"<t:{int(created_at.timestamp())}:R>", inline=True)
        embed.add_field(name="Last Updated", value=f"<t:{int(updated_at.timestamp())}:R>", inline=True)

        if inviter:
            embed.set_thumbnail(url=inviter.display_avatar.url)

        await ctx.send(view=layout_view(*embed_items(embed), accent=embed_color), allowed_mentions=ALLOWED_MENTIONS)

    @invite.command(
        name="inviter",
        aliases=["who"],
        description="View who invited a member",
        syntax="{prefix}invite inviter (member)",
        example="{prefix}invite inviter bob",
        permission="none",
        bot="none",
    )
    @app_commands.describe(member="Who to look up the inviter of (defaults to you)")
    async def invite_inviter(self, ctx: commands.Context, *, member: discord.Member = None):
        """View who invited a specific member."""
        if not member:
            return await ctx.invoke(self.bot.get_command("help"), command="invite inviter")

        # Find target member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)
        target = result.result

        if (
            target.id != ctx.author.id
            and not ctx.author.guild_permissions.manage_guild
            and not await self.bot.perms.isowner(ctx)
        ):
            return await embeds.warn(
                ctx, "You need the **Manage Server** permission to view who invited another member"
            )

        guild_id = str(ctx.guild.id)
        user_id = str(target.id)

        # Get inviter info
        inviter_info = await self.bot.usersdb.get_inviter(guild_id, user_id)

        if not inviter_info:
            bot_member = ctx.guild.me
            if bot_member and not bot_member.guild_permissions.manage_guild:
                return await embeds.warn(
                    ctx,
                    f"No invite info for {target.mention}. I need the **Manage Server** permission to track invites",
                )
            return await embeds.warn(
                ctx,
                f"No invite information found for {target.mention} - they may have joined before tracking started, or via an untracked method",
            )

        inviter_id = inviter_info["inviter_id"]
        invite_code = inviter_info["invite_code"] or "Unknown"
        joined_at = inviter_info["joined_at"]

        # Build embed
        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(title=f"Invite Info for {target.name}", color=embed_color)

        # Handle special cases
        if inviter_id == 1:
            embed.description = f"{target.mention} was invited by **Vanity URL**"
        elif inviter_id == 0:
            embed.description = f"{target.mention} was invited as a **Bot**"
        else:
            # Get inviter member
            inviter = ctx.guild.get_member(int(inviter_id))

            if inviter:
                embed.description = f"{target.mention} was invited by {inviter.mention}"
                embed.set_thumbnail(url=inviter.display_avatar.url)
            else:
                embed.description = f"{target.mention} was invited by <@{inviter_id}>"

        embed.add_field(name="Invite Code", value=f"`{invite_code}`", inline=True)
        embed.add_field(name="Joined", value=f"<t:{int(joined_at.timestamp())}:R>", inline=True)

        await ctx.send(view=layout_view(*embed_items(embed), accent=embed_color), allowed_mentions=ALLOWED_MENTIONS)

    @invite.command(
        name="leaderboard",
        aliases=["lb", "top"],
        description="View invite leaderboard",
        syntax="{prefix}invite leaderboard",
        example="{prefix}invite leaderboard",
        permission="none",
        bot="none",
    )
    async def invite_leaderboard(self, ctx: commands.Context):
        """View invite leaderboard for the server."""
        guild_id = str(ctx.guild.id)

        # Ensure guild members are chunked in memory
        if not ctx.guild.chunked:
            try:
                await asyncio.wait_for(ctx.guild.chunk(), timeout=1.5)
            except Exception:
                log.exception("invite_leaderboard failed")

        # Get leaderboard candidates
        leaderboard = await self.bot.usersdb.get_invite_leaderboard(guild_id, limit=250)

        if not leaderboard:
            return await embeds.warn(ctx, "No **invite data** found for this server")

        user_data = []
        for entry in leaderboard:
            uid_str = entry["user_id"]
            invite_count = entry["invite_count"]
            if uid_str == "1":
                name = "Vanity URL"
            elif uid_str == "0":
                name = "Bot Invites"
            else:
                member = ctx.guild.get_member(int(uid_str))
                if member is None:
                    # Hide users who are no longer in the server
                    continue
                name = discord.utils.escape_markdown(member.name)
            user_data.append((name, invite_count))
            if len(user_data) >= 100:
                break

        if not user_data:
            return await embeds.warn(ctx, "No valid **users** found in the leaderboard")

        def format_entry(idx: int, item: tuple) -> str:
            name, invite_count = item
            return f"`{idx}` **{name}** has **{invite_count:,}** invite{'s' if invite_count != 1 else ''}"

        return await embeds.leaderboard(
            ctx=ctx,
            items=user_data,
            title="Invite leaderboard",
            formatter=format_entry,
            empty_message="No **invite data** found for this server",
        )


async def setup(bot: commands.Bot):
    cog = Invites(bot)
    slash.mount(bot, cog, "server", {"invite": "invites"})
    await bot.add_cog(cog)
