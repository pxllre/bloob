import logging
import secrets
from datetime import datetime

import aiohttp
import discord
import embeds.embed as embeds
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from embeds.views import not_for_you
from utils.setup import color, emote, hybrid

log = logging.getLogger(__name__)


def _card(e: discord.Embed) -> dict:
    """send/edit arguments that show an embed as a Components V2 card."""
    return {
        "view": layout_view(*embed_items(e), accent=e.colour.value if e.colour else None),
        "allowed_mentions": ALLOWED_MENTIONS,
    }


class Backup(commands.Cog):
    """Server backup system for roles, channels, and settings"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def generate_backup_id(self) -> str:
        """Generate a unique backup ID"""
        return secrets.token_urlsafe(16)

    async def can_create_backup(self, ctx: commands.Context) -> bool:
        """Check if user can create backup (owner or fake owner)"""
        if ctx.author.id == ctx.guild.owner_id:
            return True

        # Check fake owner
        guild_data = await self.bot.guildsdb.get(str(ctx.guild.id))
        fakeowner_id = guild_data.get("fakeowner")
        if fakeowner_id and int(fakeowner_id) == ctx.author.id:
            return True

        return False

    async def create_backup_data(self, guild: discord.Guild) -> dict:
        """Create a complete backup of the server"""
        backup = {
            "backup_id": self.generate_backup_id(),
            "created_at": datetime.utcnow().isoformat(),
            "guild_id": guild.id,
            "guild_name": guild.name,
            # Server settings
            "settings": {
                "name": guild.name,
                "icon_url": str(guild.icon.url) if guild.icon else None,
                "banner_url": str(guild.banner.url) if guild.banner else None,
                "splash_url": str(guild.splash.url) if guild.splash else None,
                "description": guild.description,
                "verification_level": str(guild.verification_level),
                "explicit_content_filter": str(guild.explicit_content_filter),
                "default_notifications": str(guild.default_notifications),
                "afk_channel_id": guild.afk_channel.id if guild.afk_channel else None,
                "afk_timeout": guild.afk_timeout,
                "system_channel_id": guild.system_channel.id if guild.system_channel else None,
                "preferred_locale": str(guild.preferred_locale),
            },
            # Roles
            "roles": [],
            # Channels
            "channels": [],
            # Bans
            "bans": [],
            # Bot settings from database (excluding security)
            "adore_setup": {},
            # Server settings
            "server_setup": {},
            # Security settings (antinuke, antiraid, fake permissions)
            "security_setup": {},
        }

        # Backup roles (skip @everyone and managed roles) - sorted by position to preserve order
        for role in sorted(guild.roles, key=lambda r: r.position):
            if role.is_default() or role.managed:
                continue

            backup["roles"].append(
                {
                    "id": role.id,
                    "name": role.name,
                    "color": role.color.value,
                    "hoist": role.hoist,
                    "mentionable": role.mentionable,
                    "position": role.position,
                    "permissions": role.permissions.value,
                }
            )

        # Backup channels - sorted by position to preserve order
        for channel in sorted(guild.channels, key=lambda c: (c.category.position if c.category else -1, c.position)):
            channel_data = {
                "id": channel.id,
                "name": channel.name,
                "type": str(channel.type),
                "position": channel.position,
                "category_id": channel.category.id if channel.category else None,
                "overwrites": [],
            }

            # Add type-specific data
            if isinstance(channel, discord.TextChannel):
                channel_data.update(
                    {"topic": channel.topic, "nsfw": channel.nsfw, "slowmode_delay": channel.slowmode_delay}
                )
            elif isinstance(channel, discord.VoiceChannel):
                channel_data.update({"bitrate": channel.bitrate, "user_limit": channel.user_limit})
            elif isinstance(channel, discord.ForumChannel):
                channel_data.update(
                    {
                        "topic": channel.topic,
                        "nsfw": channel.nsfw,
                        "slowmode_delay": channel.slowmode_delay,
                        "default_auto_archive_duration": channel.default_auto_archive_duration,
                    }
                )
            elif isinstance(channel, discord.StageChannel):
                channel_data.update({"bitrate": channel.bitrate, "user_limit": channel.user_limit})

            # Backup permission overwrites
            for target, overwrite in channel.overwrites.items():
                channel_data["overwrites"].append(
                    {
                        "id": target.id,
                        "type": "role" if isinstance(target, discord.Role) else "member",
                        "allow": overwrite.pair()[0].value,
                        "deny": overwrite.pair()[1].value,
                    }
                )

            backup["channels"].append(channel_data)

        # Backup bans
        try:
            async for ban_entry in guild.bans():
                backup["bans"].append({"user_id": ban_entry.user.id, "reason": ban_entry.reason})
        except discord.Forbidden:
            pass

        # Backup bot-specific settings from database (Bloob Setup)
        guild_data = await self.bot.guildsdb.get(str(guild.id))
        if guild_data:
            # Get all bloob setup data
            poj_channels = await self.bot.guildsdb.get_poj_channels(str(guild.id))
            imgonly_channels = await self.bot.guildsdb.get_imgonly_channels(str(guild.id))

            # Get starboard settings
            starboard_channel = await self.bot.guildsdb.get_starboard_channel(str(guild.id))
            starboard_threshold = await self.bot.guildsdb.get_starboard_threshold(str(guild.id))
            starboard_emoji = await self.bot.guildsdb.get_starboard_emoji(str(guild.id))

            # Get clownboard settings
            clownboard_channel = await self.bot.guildsdb.get_clownboard_channel(str(guild.id))
            clownboard_threshold = await self.bot.guildsdb.get_clownboard_threshold(str(guild.id))
            clownboard_emoji = await self.bot.guildsdb.get_clownboard_emoji(str(guild.id))

            # Get ticket system (v2 config)
            ticket_system = await self.bot.guildsdb.get_ticket_config(str(guild.id))

            # Get welcomes, leaves, boosts
            welcomes = await self.bot.guildsdb.get_welcomes(str(guild.id))
            leaves = await self.bot.guildsdb.get_leaves(str(guild.id))
            boosts = await self.bot.guildsdb.get_boosts(str(guild.id))

            backup["adore_setup"] = {
                "prefix": guild_data.get("prefix"),
                "autoroles": await self.bot.guildsdb.get_autoroles(str(guild.id)),
                "autoresponders": await self.bot.guildsdb.get_autoresponders(str(guild.id)),
                "welcomes": welcomes,
                "leaves": leaves,
                "boosts": boosts,
                "poj_channels": poj_channels,
                "imgonly_channels": imgonly_channels,
                "starboard": {
                    "channel_id": starboard_channel,
                    "threshold": starboard_threshold,
                    "emoji": starboard_emoji,
                }
                if starboard_channel
                else None,
                "clownboard": {
                    "channel_id": clownboard_channel,
                    "threshold": clownboard_threshold,
                    "emoji": clownboard_emoji,
                }
                if clownboard_channel
                else None,
                "ticket_system": ticket_system,
                "logs": guild_data.get("logs"),
            }

        # Backup server settings (Server Setup)
        backup["server_setup"] = {
            "name": guild.name,
            "icon_url": str(guild.icon.url) if guild.icon else None,
            "banner_url": str(guild.banner.url) if guild.banner else None,
            "splash_url": str(guild.splash.url) if guild.splash else None,
            "description": guild.description,
        }

        # Backup security settings (Security Setup)
        backup["security_setup"] = {}

        # Fake permissions
        fake_perms = await self.bot.guildsdb.get_all_fake_permissions(str(guild.id))
        if fake_perms:
            backup["security_setup"]["fake_permissions"] = {
                str(role_id): perms for role_id, perms in fake_perms.items()
            }

        # Antinuke and Antiraid settings from security table
        security_data = await self.bot.guildsdb.get_security(str(guild.id))
        if security_data:
            backup["security_setup"]["security"] = security_data

        return backup

    async def save_backup(self, user_id: int, backup_data: dict) -> bool:
        """Save backup to database (user-owned)"""
        try:
            return await self.bot.usersdb.save_backup(str(user_id), backup_data)
        except Exception as e:
            import logging

            logging.getLogger("adore").error(f"Error saving backup for user {user_id}: {e}", exc_info=True)
            return False

    async def get_backup(self, user_id: int, backup_id: str) -> dict | None:
        """Get backup from database (user-owned)"""
        try:
            return await self.bot.usersdb.get_backup(str(user_id), backup_id)
        except Exception as e:
            import logging

            logging.getLogger("adore").error(f"Error getting backup {backup_id} for user {user_id}: {e}", exc_info=True)
            return None

    async def list_backups(self, user_id: int) -> list[dict]:
        """List all backups for a user"""
        try:
            return await self.bot.usersdb.list_backups(str(user_id))
        except Exception as e:
            import logging

            logging.getLogger("adore").error(f"Error listing backups for user {user_id}: {e}", exc_info=True)
            return []

    async def delete_backup(self, user_id: int, backup_id: str) -> bool:
        """Delete a backup"""
        try:
            return await self.bot.usersdb.delete_backup(str(user_id), backup_id)
        except Exception as e:
            import logging

            logging.getLogger("adore").error(
                f"Error deleting backup {backup_id} for user {user_id}: {e}", exc_info=True
            )
            return False

    @hybrid.group(
        name="backup",
        description="Manage server backups",
        syntax="{prefix}backup (subcommand)",
        example="{prefix}backup list",
        permission="none",
        bot="none",
        invoke_without_command=True,
    )
    async def backup(self, ctx: commands.Context):
        return await ctx.invoke(self.backup_list)

    @backup.command(
        name="create",
        description="Create a backup of the server",
        syntax="{prefix}backup create (name)",
        example="{prefix}backup create my-backup",
        permission="server_owner",
        bot="none",
    )
    async def backup_create(self, ctx: commands.Context, *, name: str = None):
        """Create a server backup"""
        # Check if user can create backup
        if not await self.can_create_backup(ctx):
            return await embeds.warn(ctx, "Only the **server owner or fake owner** can create backups")

        # Check existing backups for this user
        backups = await self.list_backups(ctx.author.id)
        if len(backups) >= 10:
            return await embeds.warn(ctx, "You have reached the **maximum** of **10 backups**")

        msg = await embeds.wait(ctx, "Creating backup, this may take a moment...")

        try:
            backup_data = await self.create_backup_data(ctx.guild)

            # Add custom name if provided
            if name:
                backup_data["name"] = name[:100]

            success = await self.save_backup(ctx.author.id, backup_data)

            if not success:
                return await embeds.deny(ctx, "Failed to save backup to database", message=msg)

            backup_id = backup_data["backup_id"]
            name_text = f" **{name}**" if name else ""
            return await embeds.success(
                ctx,
                f"I created your {name_text} backup with ID `{backup_id}`, You can use this backup in **any server** where you're the owner",
                message=msg,
            )

        except Exception as e:
            import logging

            logging.getLogger("adore").error(f"Exception while creating backup: {e}", exc_info=True)
            return await embeds.deny(ctx, "An error occurred while creating the backup", message=msg)

    @backup.command(
        name="list",
        description="List all your backups",
        syntax="{prefix}backup list",
        example="{prefix}backup list",
        permission="none",
        bot="none",
    )
    async def backup_list(self, ctx: commands.Context):
        """List all user backups"""
        backups = await self.list_backups(ctx.author.id)

        # Pre-fetch all backup data to get names
        backup_items = []
        for backup in backups:
            created = backup["created_at"]
            timestamp = (
                int(created.timestamp())
                if hasattr(created, "timestamp")
                else int(datetime.fromisoformat(str(created)).timestamp())
            )

            # Get backup data to check for name
            backup_data = await self.bot.usersdb.get_backup_data_for_name(backup["backup_id"])

            name_text = f" **{backup_data.get('name')}**" if backup_data and backup_data.get("name") else ""
            guild_name = backup_data.get("guild_name", "Unknown") if backup_data else "Unknown"
            backup_items.append((backup["backup_id"], name_text, guild_name, timestamp))

        def format_backup(idx: int, item: tuple) -> str:
            backup_id, name_text, guild_name, timestamp = item
            return f"{idx}. `{backup_id}`{name_text} - **{guild_name}** - <t:{timestamp}:R>"

        return await embeds.list_paginated(
            ctx=ctx,
            items=backup_items,
            title="Your Backups",
            formatter=format_backup,
            empty_message="You don't have any **backups**",
        )

    @backup.command(
        name="info",
        description="View information about a backup",
        syntax="{prefix}backup info (backup id)",
        example="{prefix}backup info abc123",
        permission="none",
        bot="none",
    )
    async def backup_info(self, ctx: commands.Context, backup_id: str = None):
        """View backup information"""
        if not backup_id:
            return await ctx.invoke(self.bot.get_command("help"), command="backup info")

        backup_data = await self.get_backup(ctx.author.id, backup_id)
        if not backup_data:
            return await embeds.warn(ctx, f"Backup `{backup_id}` not found")

        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(title="Backup Information", color=embed_color)
        embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)

        # Basic info
        created = datetime.fromisoformat(backup_data["created_at"])
        timestamp = int(created.timestamp())

        name_text = f"\n**Name:** {backup_data['name']}" if backup_data.get("name") else ""

        info_text = f"**ID:** `{backup_data['backup_id']}`{name_text}\n**Created:** <t:{timestamp}:F>\n**Server:** {backup_data['guild_name']}"
        embed.add_field(name="Details", value=info_text, inline=False)

        # Counts
        role_count = len(backup_data.get("roles", []))
        channel_count = len(backup_data.get("channels", []))
        ban_count = len(backup_data.get("bans", []))

        counts_text = f"**Roles:** {role_count}\n**Channels:** {channel_count}\n**Bans:** {ban_count}"
        embed.add_field(name="Contents", value=counts_text, inline=True)

        # Bot settings
        adore_setup = backup_data.get("adore_setup", {})
        autorole_count = len(adore_setup.get("autoroles", []))
        ar_count = len(adore_setup.get("autoresponders", []))
        welcome_count = len(adore_setup.get("welcomes", []))
        leave_count = len(adore_setup.get("leaves", []))
        boost_count = len(adore_setup.get("boosts", []))
        poj_count = len(adore_setup.get("poj_channels", []))
        imgonly_count = len(adore_setup.get("imgonly_channels", []))
        has_starboard = "Yes" if adore_setup.get("starboard") else "No"
        has_clownboard = "Yes" if adore_setup.get("clownboard") else "No"
        ticket_system = adore_setup.get("ticket_system")
        has_ticket = (
            "Yes" if (ticket_system and isinstance(ticket_system, dict) and ticket_system.get("enabled")) else "No"
        )
        has_logs = "Yes" if adore_setup.get("logs") else "No"

        # Security settings
        security_setup = backup_data.get("security_setup", {})
        fake_perms = security_setup.get("fake_permissions", {})
        fp_count = sum(len(perms) for perms in fake_perms.values()) if fake_perms else 0

        security_data = security_setup.get("security", {})
        has_antinuke = "Yes" if security_data.get("antinuke_enabled") else "No"
        has_antiraid = (
            "Yes" if (security_data.get("antiraid_newaccount") or security_data.get("antiraid_avatar")) else "No"
        )

        adore_text = (
            f"**Autoroles:** {autorole_count}\n"
            f"**Autoresponders:** {ar_count}\n"
            f"**Welcomes:** {welcome_count}\n"
            f"**Leaves:** {leave_count}\n"
            f"**Boosts:** {boost_count}\n"
            f"**POJ Channels:** {poj_count}\n"
            f"**Imgonly Channels:** {imgonly_count}\n"
            f"**Starboard:** {has_starboard}\n"
            f"**Clownboard:** {has_clownboard}\n"
            f"**Ticket System:** {has_ticket}\n"
            f"**Logs:** {has_logs}"
        )
        embed.add_field(name="Bloob Setup", value=adore_text, inline=True)

        security_text = f"**Fake Perms:** {fp_count}\n**Antinuke:** {has_antinuke}\n**Antiraid:** {has_antiraid}"
        embed.add_field(name="Security Setup", value=security_text, inline=True)

        await ctx.send(**_card(embed))

    @backup.command(
        name="delete",
        description="Delete a backup",
        syntax="{prefix}backup delete (backup id)",
        example="{prefix}backup delete abc123",
        permission="none",
        bot="none",
    )
    async def backup_delete(self, ctx: commands.Context, backup_id: str = None):
        """Delete a backup"""
        if not backup_id:
            return await ctx.invoke(self.bot.get_command("help"), command="backup delete")

        # Check if backup exists and belongs to user
        backup_data = await self.get_backup(ctx.author.id, backup_id)
        if not backup_data:
            return await embeds.warn(ctx, f"Backup `{backup_id}` not found")

        confirmed, message = await embeds.confirm(ctx, f"backup `{backup_id}`")
        if not confirmed:
            return

        success = await self.delete_backup(ctx.author.id, backup_id)
        if not success:
            return await embeds.deny(ctx, "Failed to delete backup", message=message)

        return await embeds.success(ctx, f"Deleted backup `{backup_id}`", message=message)

    @backup.command(
        name="load",
        description="Load a backup (interactive menu)",
        syntax="{prefix}backup load (backup id)",
        example="{prefix}backup load abc123",
        permission="server_owner",
        bot="manage_roles,manage_channels",
    )
    async def backup_load(self, ctx: commands.Context, backup_id: str = None):
        """Load a backup with interactive options"""
        if not backup_id:
            return await ctx.invoke(self.bot.get_command("help"), command="backup load")

        # Check if user can load backup
        if not await self.can_create_backup(ctx):
            return await embeds.warn(ctx, "Only the **server owner or fake owner** can load backups")

        backup_data = await self.get_backup(ctx.author.id, backup_id)
        if not backup_data:
            return await embeds.warn(ctx, f"Backup `{backup_id}` not found")

        # Show interactive menu
        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(
            title="Load Backup",
            description=f"Select what to load from backup `{backup_id}`, **warning:** this will modify your server - make sure you know what you're doing!",
            color=embed_color,
        )
        embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)

        view = BackupLoadView(ctx.author.id, backup_data)
        message = await ctx.send(embed=embed, view=view)
        await view.wait()

        if not view.confirmed:
            try:
                return await message.delete()
            except Exception:
                return

        # Re-verify permissions and backup existence/ownership after interactive wait
        if not await self.can_create_backup(ctx):
            try:
                await message.delete()
            except Exception:
                log.exception("backup_load failed")
            return await embeds.warn(ctx, "You are no longer authorized to load backups for this server")

        backup_data = await self.get_backup(ctx.author.id, backup_id)
        if not backup_data:
            try:
                await message.delete()
            except Exception:
                log.exception("backup_load failed")
            return await embeds.warn(ctx, f"Backup `{backup_id}` is no longer available")

        # Send loading message to DM
        try:
            embed_color = await embeds.getcolor(ctx)
            dm_embed = discord.Embed(
                title="Backup Loading",
                description=f"{emote.wait} Loading backup `{backup_id}`, this may take a while, please be patient...",
                color=embed_color,
            )
            dm_msg = await ctx.author.send(**_card(dm_embed))
        except Exception:
            dm_msg = None

        # Delete the menu message
        try:
            await message.delete()
        except Exception:
            log.exception("backup_load failed")

        try:
            results = []

            # Delete current roles
            if view.delete_roles:
                deleted = 0
                for role in ctx.guild.roles:
                    if role.is_default() or role.managed or role >= ctx.guild.me.top_role:
                        continue
                    try:
                        await role.delete(reason=f"Backup load by {ctx.author}")
                        deleted += 1
                    except Exception:
                        log.exception("backup_load failed")
                results.append(f"Deleted {deleted} roles")

            # Delete current channels
            if view.delete_channels:
                deleted = 0
                for channel in ctx.guild.channels:
                    try:
                        await channel.delete(reason=f"Backup load by {ctx.author}")
                        deleted += 1
                    except Exception:
                        log.exception("backup_load failed")
                results.append(f"Deleted {deleted} channels")

            # Load roles - create in DESCENDING order (highest position first) to preserve hierarchy
            if view.load_roles:
                created = 0
                role_map = {}
                # Sort by position in DESCENDING order (highest first)
                # When you create roles, they get added at position 1, pushing others down
                # So we create highest roles first, then they end up at the top
                for role_data in sorted(backup_data.get("roles", []), key=lambda r: r["position"], reverse=True):
                    try:
                        new_role = await ctx.guild.create_role(
                            name=role_data["name"],
                            color=discord.Color(role_data["color"]),
                            hoist=role_data["hoist"],
                            mentionable=role_data["mentionable"],
                            permissions=discord.Permissions(role_data["permissions"]),
                            reason=f"Backup load by {ctx.author}",
                        )
                        role_map[role_data["id"]] = new_role
                        created += 1
                    except Exception:
                        log.exception("backup_load failed")

                results.append(f"Created {created} roles")

            # Load channels - preserve position order and permissions
            if view.load_channels:
                created = 0
                category_map = {}
                channel_map = {}

                # Create categories first - sorted by position
                for channel_data in sorted(backup_data.get("channels", []), key=lambda c: c["position"]):
                    if channel_data["type"] == "category":
                        try:
                            # Build permission overwrites for category
                            overwrites = {}
                            for ow in channel_data.get("overwrites", []):
                                if ow["type"] == "role":
                                    # Check if this is @everyone role (ID equals old guild ID)
                                    if ow["id"] == backup_data["guild_id"]:
                                        # Map to new guild's @everyone role
                                        target = ctx.guild.default_role
                                    else:
                                        # First try to get from role_map (newly created roles)
                                        target = role_map.get(ow["id"])
                                        if not target:
                                            # Try to find existing role by ID
                                            target = discord.utils.get(ctx.guild.roles, id=ow["id"])
                                        if target:
                                            pass
                                else:
                                    target = ctx.guild.get_member(ow["id"])
                                    if target:
                                        pass

                                if target:
                                    overwrites[target] = discord.PermissionOverwrite.from_pair(
                                        discord.Permissions(ow["allow"]), discord.Permissions(ow["deny"])
                                    )
                                else:
                                    pass

                            category = await ctx.guild.create_category(
                                name=channel_data["name"],
                                position=channel_data["position"],
                                overwrites=overwrites,
                                reason=f"Backup load by {ctx.author}",
                            )
                            category_map[channel_data["id"]] = category
                            created += 1
                        except Exception:
                            log.exception("backup_load failed")

                # Create other channels - sorted by position
                for channel_data in sorted(backup_data.get("channels", []), key=lambda c: c["position"]):
                    if channel_data["type"] == "category":
                        continue

                    try:
                        category = (
                            category_map.get(channel_data["category_id"]) if channel_data["category_id"] else None
                        )

                        # Build permission overwrites for channel
                        overwrites = {}
                        for ow in channel_data.get("overwrites", []):
                            if ow["type"] == "role":
                                # Check if this is @everyone role (ID equals old guild ID)
                                if ow["id"] == backup_data["guild_id"]:
                                    # Map to new guild's @everyone role
                                    target = ctx.guild.default_role
                                else:
                                    # First try to get from role_map (newly created roles)
                                    target = role_map.get(ow["id"])
                                    if not target:
                                        # Try to find existing role by ID
                                        target = discord.utils.get(ctx.guild.roles, id=ow["id"])
                                    if target:
                                        pass
                            else:
                                target = ctx.guild.get_member(ow["id"])
                                if target:
                                    pass

                            if target:
                                overwrites[target] = discord.PermissionOverwrite.from_pair(
                                    discord.Permissions(ow["allow"]), discord.Permissions(ow["deny"])
                                )
                            else:
                                pass

                        if channel_data["type"] == "text":
                            new_channel = await ctx.guild.create_text_channel(
                                name=channel_data["name"],
                                category=category,
                                position=channel_data["position"],
                                topic=channel_data.get("topic"),
                                nsfw=channel_data.get("nsfw", False),
                                slowmode_delay=channel_data.get("slowmode_delay", 0),
                                overwrites=overwrites,
                                reason=f"Backup load by {ctx.author}",
                            )
                            channel_map[channel_data["id"]] = new_channel
                            created += 1
                        elif channel_data["type"] == "voice":
                            new_channel = await ctx.guild.create_voice_channel(
                                name=channel_data["name"],
                                category=category,
                                position=channel_data["position"],
                                bitrate=channel_data.get("bitrate", 64000),
                                user_limit=channel_data.get("user_limit", 0),
                                overwrites=overwrites,
                                reason=f"Backup load by {ctx.author}",
                            )
                            channel_map[channel_data["id"]] = new_channel
                            created += 1
                        elif channel_data["type"] == "forum":
                            new_channel = await ctx.guild.create_forum(
                                name=channel_data["name"],
                                category=category,
                                position=channel_data["position"],
                                topic=channel_data.get("topic"),
                                nsfw=channel_data.get("nsfw", False),
                                slowmode_delay=channel_data.get("slowmode_delay", 0),
                                default_auto_archive_duration=channel_data.get("default_auto_archive_duration", 1440),
                                overwrites=overwrites,
                                reason=f"Backup load by {ctx.author}",
                            )
                            channel_map[channel_data["id"]] = new_channel
                            created += 1
                        elif channel_data["type"] == "stage_voice":
                            new_channel = await ctx.guild.create_stage_channel(
                                name=channel_data["name"],
                                category=category,
                                position=channel_data["position"],
                                overwrites=overwrites,
                                reason=f"Backup load by {ctx.author}",
                            )
                            channel_map[channel_data["id"]] = new_channel
                            created += 1
                    except Exception:
                        log.exception("backup_load failed")

                results.append(f"Created {created} channels")

            # Load bans
            if view.load_bans:
                banned = 0
                for ban_data in backup_data.get("bans", []):
                    try:
                        user = await self.bot.fetch_user(ban_data["user_id"])
                        await ctx.guild.ban(user, reason=ban_data.get("reason") or f"Backup load by {ctx.author}")
                        banned += 1
                    except Exception:
                        log.exception("backup_load failed")
                results.append(f"Banned {banned} users")

            # Load Bloob Setup (bot settings)
            if view.load_adore_setup:
                adore_setup = backup_data.get("adore_setup", {})

                # Restore prefix
                if adore_setup.get("prefix"):
                    await self.bot.guildsdb.setprefix(str(ctx.guild.id), adore_setup["prefix"])

                # Restore autoroles
                if adore_setup.get("autoroles"):
                    await self.bot.guildsdb.set_autoroles(str(ctx.guild.id), adore_setup["autoroles"])

                # Restore autoresponders
                if adore_setup.get("autoresponders"):
                    for ar in adore_setup["autoresponders"]:
                        await self.bot.guildsdb.add_autoresponder(
                            str(ctx.guild.id),
                            ar["trigger_text"],
                            ar["response"],
                            not_strict=ar.get("not_strict", False),
                            allowed_channel_ids=ar.get("allowed_channel_ids"),
                            allowed_role_ids=ar.get("allowed_role_ids"),
                            ignore_role_id=ar.get("ignore_role_id"),
                            cooldown_seconds=ar.get("cooldown_seconds"),
                            allow_mentions=ar.get("allow_mentions", False),
                            reply_to_trigger=ar.get("reply_to_trigger", False),
                            delete_trigger=ar.get("delete_trigger", False),
                            self_destruct_seconds=ar.get("self_destruct_seconds"),
                        )

                # Restore welcomes
                if adore_setup.get("welcomes"):
                    for welcome in adore_setup["welcomes"]:
                        # Map old channel ID to new channel ID
                        old_channel_id = welcome["channel_id"]
                        new_channel = channel_map.get(old_channel_id)

                        if new_channel:
                            await self.bot.guildsdb.add_welcome(
                                str(ctx.guild.id),
                                new_channel.id,
                                welcome["message"],
                                allow_mentions=welcome.get("allow_mentions", False),
                                self_destruct=welcome.get("self_destruct"),
                            )
                        else:
                            pass

                # Restore leaves
                if adore_setup.get("leaves"):
                    for leave in adore_setup["leaves"]:
                        # Map old channel ID to new channel ID
                        old_channel_id = leave["channel_id"]
                        new_channel = channel_map.get(old_channel_id)

                        if new_channel:
                            await self.bot.guildsdb.add_leave(
                                str(ctx.guild.id),
                                new_channel.id,
                                leave["message"],
                                allow_mentions=leave.get("allow_mentions", False),
                                self_destruct=leave.get("self_destruct"),
                            )
                        else:
                            pass

                # Restore boosts
                if adore_setup.get("boosts"):
                    for boost in adore_setup["boosts"]:
                        # Map old channel ID to new channel ID
                        old_channel_id = boost["channel_id"]
                        new_channel = channel_map.get(old_channel_id)

                        if new_channel:
                            await self.bot.guildsdb.add_boost(
                                str(ctx.guild.id),
                                new_channel.id,
                                boost["message"],
                                allow_mentions=boost.get("allow_mentions", False),
                                self_destruct=boost.get("self_destruct"),
                            )
                        else:
                            pass

                # Restore POJ channels
                if adore_setup.get("poj_channels"):
                    for old_channel_id in adore_setup["poj_channels"]:
                        new_channel = channel_map.get(old_channel_id)
                        if new_channel:
                            await self.bot.guildsdb.add_poj_channel(str(ctx.guild.id), new_channel.id)
                        else:
                            pass

                # Restore imgonly channels
                if adore_setup.get("imgonly_channels"):
                    for imgonly in adore_setup["imgonly_channels"]:
                        old_channel_id = imgonly["channel_id"]
                        new_channel = channel_map.get(old_channel_id)
                        if new_channel:
                            await self.bot.guildsdb.add_imgonly_channel(str(ctx.guild.id), new_channel.id)
                        else:
                            pass

                # Restore starboard
                if adore_setup.get("starboard"):
                    starboard = adore_setup["starboard"]
                    old_channel_id = starboard["channel_id"]
                    new_channel = channel_map.get(old_channel_id)

                    if new_channel:
                        await self.bot.guildsdb.set_starboard_channel(str(ctx.guild.id), new_channel.id)
                        await self.bot.guildsdb.set_starboard_threshold(str(ctx.guild.id), starboard["threshold"])
                        await self.bot.guildsdb.set_starboard_emoji(str(ctx.guild.id), starboard["emoji"])
                    else:
                        pass

                # Restore clownboard
                if adore_setup.get("clownboard"):
                    clownboard = adore_setup["clownboard"]
                    old_channel_id = clownboard["channel_id"]
                    new_channel = channel_map.get(old_channel_id)

                    if new_channel:
                        await self.bot.guildsdb.set_clownboard_channel(str(ctx.guild.id), new_channel.id)
                        await self.bot.guildsdb.set_clownboard_threshold(str(ctx.guild.id), clownboard["threshold"])
                        await self.bot.guildsdb.set_clownboard_emoji(str(ctx.guild.id), clownboard["emoji"])
                    else:
                        pass

                # Restore ticket system (v2 ticket_config)
                if adore_setup.get("ticket_system"):
                    ticket = adore_setup["ticket_system"]
                    if ticket.get("enabled"):
                        await self.bot.guildsdb.ensure_ticket_config(str(ctx.guild.id))
                        updates = {"enabled": True}

                        # Legacy backups used support_role_id; v2 uses staff_role_id
                        old_role_id = ticket.get("staff_role_id") or ticket.get("support_role_id")
                        if old_role_id:
                            new_role = role_map.get(old_role_id)
                            if new_role:
                                updates["staff_role_id"] = new_role.id

                        old_channel_id = ticket.get("transcript_channel_id") or ticket.get("log_channel_id")
                        if old_channel_id:
                            new_channel = channel_map.get(old_channel_id)
                            if new_channel:
                                updates["transcript_channel_id"] = new_channel.id

                        await self.bot.guildsdb.update_ticket_config(str(ctx.guild.id), **updates)

                # Restore logs
                if adore_setup.get("logs"):
                    await self.bot.guildsdb.update(str(ctx.guild.id), logs=adore_setup["logs"])

                results.append("Restored Bloob setup")

            # Load Security Setup (antinuke, antiraid, fake permissions)
            if view.load_security_setup:
                security_setup = backup_data.get("security_setup", {})

                # Restore fake permissions
                fake_perms = security_setup.get("fake_permissions", {})
                if fake_perms:
                    for role_id, perms in fake_perms.items():
                        for perm in perms:
                            await self.bot.guildsdb.add_fake_permission(str(ctx.guild.id), role_id, perm)

                # Restore antinuke and antiraid settings from security table
                security_data = security_setup.get("security", {})
                if security_data:
                    await self.bot.guildsdb.set_security(str(ctx.guild.id), **security_data)

                results.append("Restored security setup")

            # Load Server Setup (name, icon, etc.)
            if view.load_server_setup:
                server_setup = backup_data.get("server_setup", {})
                try:
                    # Download icon if available
                    icon_bytes = None
                    if server_setup.get("icon_url"):
                        try:
                            async with aiohttp.ClientSession() as session:
                                async with session.get(server_setup["icon_url"]) as resp:
                                    if resp.status == 200:
                                        icon_bytes = await resp.read()
                        except Exception:
                            log.exception("backup_load failed")

                    await ctx.guild.edit(
                        name=server_setup.get("name", ctx.guild.name),
                        description=server_setup.get("description"),
                        icon=icon_bytes,
                        reason=f"Backup load by {ctx.author}",
                    )
                    results.append("Restored server setup")
                except Exception:
                    log.exception("backup_load failed")

            result_text = "\n".join(f"• {r}" for r in results)

            # Send success to DM
            if dm_msg:
                try:
                    success_embed = discord.Embed(
                        title="Backup Loaded Successfully",
                        description=f"{emote.approve} Backup `{backup_id}` has been loaded, **results:**\n{result_text}",
                        color=color.success,
                    )
                    await dm_msg.edit(**_card(success_embed), embed=None)
                except Exception:
                    log.exception("backup_load failed")
            else:
                try:
                    success_embed = discord.Embed(
                        title="Backup Loaded Successfully",
                        description=f"{emote.approve} Backup `{backup_id}` has been loaded, **results:**\n{result_text}",
                        color=color.success,
                    )
                    await ctx.author.send(**_card(success_embed))
                except Exception:
                    log.exception("backup_load failed")

        except Exception:
            pass
            import traceback

            traceback.print_exc()
            # Send error to DM
            if dm_msg:
                try:
                    error_embed = discord.Embed(
                        title="Backup Load Failed",
                        description=f"{emote.deny} An error occurred while loading the backup, please try again or contact support if the issue persists.",
                        color=color.deny,
                    )
                    await dm_msg.edit(**_card(error_embed), embed=None)
                except Exception:
                    log.exception("backup_load failed")
            else:
                try:
                    error_embed = discord.Embed(
                        title="Backup Load Failed",
                        description=f"{emote.deny} An error occurred while loading the backup, please try again or contact support if the issue persists.",
                        color=color.deny,
                    )
                    await ctx.author.send(**_card(error_embed))
                except Exception:
                    log.exception("backup_load failed")


class BackupLoadView(discord.ui.View):
    """Interactive view for backup loading options using dropdown menu"""

    def __init__(self, author_id: int, backup_data: dict):
        super().__init__(timeout=120.0)
        self.author_id = author_id
        self.backup_data = backup_data
        self.confirmed = False

        # Options selected from dropdown
        self.delete_roles = False
        self.delete_channels = False
        self.load_roles = False
        self.load_channels = False
        self.load_bans = False
        self.load_adore_setup = False
        self.load_server_setup = False
        self.load_security_setup = False

        # Add dropdown menu
        self.add_item(BackupLoadSelect())

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await not_for_you(interaction, "menu")
            return False
        return True

    @discord.ui.button(label="Continue", style=discord.ButtonStyle.green, row=4)
    async def confirm_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        # Get selected values from the select menu
        select = None
        for child in self.children:
            if isinstance(child, discord.ui.Select):
                select = child
                break

        if select and select.values:
            for value in select.values:
                if value == "delete_roles":
                    self.delete_roles = True
                elif value == "delete_channels":
                    self.delete_channels = True
                elif value == "load_roles":
                    self.load_roles = True
                elif value == "load_channels":
                    self.load_channels = True
                elif value == "load_bans":
                    self.load_bans = True
                elif value == "load_adore_setup":
                    self.load_adore_setup = True
                elif value == "load_server_setup":
                    self.load_server_setup = True
                elif value == "load_security_setup":
                    self.load_security_setup = True

        self.confirmed = True
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(view=self)
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.red, row=4)
    async def cancel_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.confirmed = False
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(view=self)
        self.stop()


class BackupLoadSelect(discord.ui.Select):
    """Dropdown select menu for backup load options"""

    def __init__(self):
        options = [
            discord.SelectOption(
                label="Delete Current Roles",
                description="Remove all existing roles before loading",
                value="delete_roles",
            ),
            discord.SelectOption(
                label="Delete Current Channels",
                description="Remove all existing channels before loading",
                value="delete_channels",
            ),
            discord.SelectOption(label="Load Backup Roles", description="Create roles from backup", value="load_roles"),
            discord.SelectOption(
                label="Load Backup Channels",
                description="Create channels from backup (with permissions)",
                value="load_channels",
            ),
            discord.SelectOption(label="Load Backup Bans", description="Restore banned users", value="load_bans"),
            discord.SelectOption(
                label="Load Bloob Setup",
                description="Restore prefix, autoroles, autoresponders, welcomes, etc.",
                value="load_adore_setup",
            ),
            discord.SelectOption(
                label="Load Server Setup",
                description="Restore server name, icon, description, etc.",
                value="load_server_setup",
            ),
            discord.SelectOption(
                label="Load Security Setup",
                description="Restore antinuke, antiraid, and fake permissions",
                value="load_security_setup",
            ),
        ]

        super().__init__(
            placeholder="Select what to load from backup...",
            min_values=0,
            max_values=len(options),
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        # Just acknowledge the interaction, actual processing happens in Continue button
        await interaction.response.defer()


async def setup(bot: commands.Bot):
    await bot.add_cog(Backup(bot))
