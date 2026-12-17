import time
from datetime import UTC

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from utils import slash
from utils.setup import hybrid


class Information(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.starttime = time.time()

    @hybrid.command(
        name="uptime",
        description="Check how long bloob has been online",
        syntax="{prefix}uptime",
        example="{prefix}uptime",
        permission="none",
        bot="none",
    )
    async def uptime(self, ctx: commands.Context):
        import embeds.embed as embeds

        starttimestamp = int(self.starttime)
        await embeds.success(ctx, f"I've **been online** since <t:{starttimestamp}:R>")

    @hybrid.command(
        name="roleinfo",
        aliases=["ri"],
        description="View information about a role",
        syntax="{prefix}roleinfo (role)",
        example="{prefix}roleinfo member",
        permission="none",
        bot="none",
    )
    @app_commands.describe(role="The role to look up")
    async def roleinfo(self, ctx: commands.Context, *, role: discord.Role = None):
        if not role:
            return await ctx.invoke(self.bot.get_command("help"), command="roleinfo")

        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role = result.result

        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(color=role.color if role.color.value else embed_color)
        embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)

        # Set role icon as thumbnail if it exists (display_icon is a str for a unicode emoji icon)
        if role.icon:
            embed.set_thumbnail(url=role.icon.url)

        # Basic info
        embed.add_field(name="Role ID", value=f"`{role.id}`", inline=True)
        embed.add_field(name="Color", value=f"`{role.color}`" if role.color.value else "None", inline=True)
        embed.add_field(name="Position", value=f"`{role.position}`", inline=True)

        # Creation Date
        created_timestamp = int(role.created_at.timestamp())
        embed.add_field(
            name="Creation Date", value=f"<t:{created_timestamp}:D> (<t:{created_timestamp}:R>)", inline=False
        )

        # Members
        member_count = len(role.members)
        member_names = [member.name for member in role.members[:6]]
        member_display = ", ".join(member_names)
        if member_count > 6:
            member_display += "..."

        embed.add_field(
            name=f"{member_count} Member(s)", value=member_display if member_display else "No members", inline=False
        )

        # Permissions
        key_perms = []
        if role.permissions.administrator:
            key_perms.append("Administrator")
        if role.permissions.manage_guild:
            key_perms.append("Manage Server")
        if role.permissions.manage_roles:
            key_perms.append("Manage Roles")
        if role.permissions.manage_channels:
            key_perms.append("Manage Channels")
        if role.permissions.kick_members:
            key_perms.append("Kick Members")
        if role.permissions.ban_members:
            key_perms.append("Ban Members")
        if role.permissions.manage_messages:
            key_perms.append("Manage Messages")
        if role.permissions.mention_everyone:
            key_perms.append("Mention Everyone")

        if key_perms:
            embed.add_field(name="Key Permissions", value=", ".join(key_perms), inline=False)

        return await ctx.send(
            view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
            allowed_mentions=ALLOWED_MENTIONS,
        )

    @hybrid.command(
        name="channelinfo",
        aliases=["ci"],
        description="View information about a channel",
        syntax="{prefix}channelinfo (channel)",
        example="{prefix}channelinfo rules",
        permission="none",
        bot="none",
    )
    @app_commands.describe(channel="The channel to look up (defaults to this one)")
    async def channelinfo(self, ctx: commands.Context, channel: discord.abc.GuildChannel = None):
        channel = channel or ctx.channel
        guild = ctx.guild

        # Get channel type
        channel_type = str(channel.type).replace("_", " ").title()

        # Get category info
        category_name = channel.category.name if hasattr(channel, "category") and channel.category else "No category"
        category_id = channel.category.id if hasattr(channel, "category") and channel.category else "N/A"

        # Get topic info
        topic = "No topic on this channel"
        if isinstance(channel, discord.TextChannel) and channel.topic:
            topic = channel.topic[:100] + "..." if len(channel.topic) > 100 else channel.topic

        # Build simple embed
        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(color=embed_color)
        embed.set_author(
            name=f"#{channel.name}" if hasattr(channel, "name") else str(channel),
            icon_url=ctx.author.display_avatar.url,
        )

        embed.add_field(name="Channel ID", value=f"`{channel.id}`", inline=True)
        embed.add_field(name="Type", value=f"`{channel_type.lower()}`", inline=True)
        embed.add_field(name="Guild", value=f"{guild.name} (`{guild.id}`)", inline=True)
        embed.add_field(name="Category", value=f"{category_name} (`{category_id}`)", inline=True)
        embed.add_field(name="Topic", value=topic, inline=False)
        embed.add_field(
            name="Creation Date",
            value=f"<t:{int(channel.created_at.timestamp())}> (<t:{int(channel.created_at.timestamp())}:R>)",
            inline=True,
        )

        return await ctx.send(
            view=layout_view(*embed_items(embed), accent=embed_color), allowed_mentions=ALLOWED_MENTIONS
        )

    @hybrid.command(
        name="serverinfo",
        aliases=["si", "guildinfo"],
        description="View information about a server",
        syntax="{prefix}serverinfo (server id)",
        example="{prefix}serverinfo 123456789012345678",
        permission="none",
        bot="none",
    )
    @app_commands.describe(server_id="ID of another server bloob is in (defaults to this one)")
    async def serverinfo(self, ctx: commands.Context, server_id: str = None):
        # If server_id is provided, try to get that guild, otherwise use current guild
        if server_id:
            if not server_id.isdigit():
                return await embeds.warn(ctx, "Please provide a **valid** server ID")

            try:
                guild = self.bot.get_guild(int(server_id))
                if not guild:
                    return await embeds.warn(ctx, f"I'm not in a server with ID `{server_id}`")
            except ValueError:
                return await embeds.warn(ctx, "Please provide a **valid** server ID")
        else:
            guild = ctx.guild

        # Get owner information
        owner = guild.owner
        owner_name = owner.name if owner else "Unknown"
        owner_id = owner.id if owner else "Unknown"

        # Calculate member counts
        total_members = guild.member_count
        humans = len([m for m in guild.members if not m.bot])
        bots = len([m for m in guild.members if m.bot])

        # Calculate channel counts
        text_channels = len(guild.text_channels)
        voice_channels = len(guild.voice_channels)
        categories = len(guild.categories)
        total_channels = text_channels + voice_channels

        # Get verification level
        verification_levels = {
            discord.VerificationLevel.none: "None",
            discord.VerificationLevel.low: "Low",
            discord.VerificationLevel.medium: "Medium",
            discord.VerificationLevel.high: "High",
            discord.VerificationLevel.highest: "Highest",
        }
        verification = verification_levels.get(guild.verification_level, "Unknown")

        # Calculate shard info
        shard_id = getattr(guild, "shard_id", None)
        total_shards = getattr(self.bot, "shard_count", None)
        if total_shards is None:
            if getattr(self.bot, "pg", None) and getattr(self.bot.pg, "pool_manager", None):
                total_shards = self.bot.pg.pool_manager.shard_count
            else:
                total_shards = 2

        if shard_id is None:
            shard_id = (guild.id >> 22) % total_shards

        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(title=guild.name, color=embed_color)
        embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
        embed.description = (
            f"Server created on <t:{int(guild.created_at.timestamp())}:D> (<t:{int(guild.created_at.timestamp())}:R>)\n"
            f"__{guild.name}__ is owned by **{owner_name}** (`{owner_id}`)"
        )
        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)

        embed.add_field(
            name="Members", value=f"**Total**: {total_members}\n**Humans**: {humans}\n**Bots**: {bots}", inline=True
        )
        embed.add_field(
            name="Information",
            value=f"**Verification**: {verification}\n**Boosts**: {guild.premium_subscription_count} (level {guild.premium_tier})\n**Shard**: {shard_id}/{total_shards}",
            inline=True,
        )
        embed.add_field(
            name=f"Channels ({total_channels})",
            value=f"**Text**: {text_channels}\n**Voice**: {voice_channels}\n**Category**: {categories}",
            inline=True,
        )
        embed.add_field(
            name="Counts",
            value=f"**Roles**: {len(guild.roles)}/250\n**Emojis**: {len(guild.emojis)}/100\n**Stickers**: {len(guild.stickers)}",
            inline=True,
        )
        embed.set_footer(text=f"Guild ID: {guild.id} • Shard ID: {shard_id}/{total_shards}")

        return await ctx.send(
            view=layout_view(*embed_items(embed), accent=embed_color), allowed_mentions=ALLOWED_MENTIONS
        )

    @hybrid.command(
        name="membercount",
        aliases=["mc"],
        description="View server member count",
        syntax="{prefix}membercount",
        example="{prefix}membercount",
        permission="none",
        bot="none",
    )
    async def membercount(self, ctx: commands.Context):
        from datetime import datetime

        guild = ctx.guild

        total = guild.member_count
        humans = len([m for m in guild.members if not m.bot])
        bots = len([m for m in guild.members if m.bot])

        # Count members joined today
        today = datetime.now(UTC).date()
        joined_today = len([m for m in guild.members if m.joined_at and m.joined_at.date() == today])

        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(color=embed_color)
        embed.set_author(name=f"welc to {guild.name} statistics", icon_url=ctx.author.display_avatar.url)

        embed.add_field(name="Users", value=f"{total}", inline=True)
        embed.add_field(name="Humans", value=f"{humans}", inline=True)
        embed.add_field(name="Bots", value=f"{bots}", inline=True)

        if joined_today != 0:
            sign = "+" if joined_today > 0 else ""
            embed.set_footer(text=f"{sign}{joined_today} members today")

        return await ctx.send(
            view=layout_view(*embed_items(embed), accent=embed_color), allowed_mentions=ALLOWED_MENTIONS
        )


async def setup(bot: commands.Bot):
    cog = Information(bot)
    slash.mount(bot, cog, "channel", {"channelinfo": "info"})
    await bot.add_cog(cog)
