import asyncio

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from handlers.parser import parse_silent_flag
from handlers.permission import bot_missing
from utils.emoji_assets import fetch_custom_emoji_bytes
from utils.role_colors import (
    apply_role_color,
    format_color_message,
    has_gradient_colors,
    parse_role_colors,
)
from utils.setup import hybrid


class Role(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.pending_tasks = {}  # task for mass role operations

    @hybrid.group(
        name="role",
        aliases=["r"],
        description="Manage roles for members",
        syntax="{prefix}role (user) (roles...)",
        example="{prefix}role user member, staff",
        permission="manage_roles",
        bot="manage_roles",
        invoke_without_command=True,
        fallback="give",
    )
    @app_commands.describe(member="Member to manage roles", roles="Roles to add or remove")
    async def role(self, ctx: commands.Context, member: discord.Member = None, *, roles: str = None):
        if not member or not roles:
            return await ctx.invoke(self.bot.get_command("help"), command="role")

        # Find the member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        # Parse roles - handle both comma-separated and +/- syntax
        return await self._handle_multiple_roles(ctx, member, roles)

    async def _handle_multiple_roles(self, ctx: commands.Context, member: discord.Member, roles_input: str):
        """Handle multiple roles with +/- syntax or comma-separated roles."""

        if not await self.bot.perms.check(ctx, target=member, allow_self=True):
            return

        # Check if using +/- syntax
        if "+" in roles_input or "-" in roles_input:
            return await self._handle_plus_minus_roles(ctx, member, roles_input)

        # Handle comma-separated roles (toggle behavior)
        role_names = [r.strip() for r in roles_input.split(",")]

        added_roles = []
        removed_roles = []
        errors = []

        # Check if member is fake owner once (only real owner can manage fake owner's roles)
        if (
            ctx.author.id != member.id
            and ctx.author.id != ctx.guild.owner_id
            and await self.bot.perms.isfakeowner(ctx.guild.id, member.id)
        ):
            return await embeds.warn(ctx, "You **can't** manage roles for the **fake owner**")

        # Check if author is owner/fake owner for hierarchy bypass
        is_owner = await self.bot.perms.isowner(ctx)

        for role_name in role_names:
            if not role_name:
                continue

            result = await self.bot.find.role(ctx.guild, role_name)
            if not result.found:
                errors.append(f"Role '{role_name}' not found")
                continue

            role = result.result

            # Use synchronous check to collect errors
            can_manage, error_msg = self.bot.perms.check_role_manageable(ctx, role, member)
            if not can_manage:
                errors.append(error_msg)
                continue

            # Additional hierarchy check for fake owner
            if not is_owner and role >= ctx.author.top_role:
                errors.append(f"You **can't** manage **{role.name}**, it's **higher or equal to your top role**")
                continue

            # Toggle role
            try:
                if role in member.roles:
                    await member.remove_roles(role, reason=f"Role removed by {ctx.author}")
                    removed_roles.append(role)
                else:
                    await member.add_roles(role, reason=f"Role added by {ctx.author}")
                    added_roles.append(role)
            except discord.Forbidden:
                errors.append(bot_missing(ctx))

        return await self._send_role_result(ctx, member, added_roles, removed_roles, errors)

    async def _handle_plus_minus_roles(self, ctx: commands.Context, member: discord.Member, roles_input: str):
        """Handle roles with +/- prefix syntax."""

        # Check if member is fake owner once (only real owner can manage fake owner's roles)
        if (
            ctx.author.id != member.id
            and ctx.author.id != ctx.guild.owner_id
            and await self.bot.perms.isfakeowner(ctx.guild.id, member.id)
        ):
            return await embeds.warn(ctx, "You **can't** manage roles for the **fake owner**")

        # Check if author is owner/fake owner for hierarchy bypass
        is_owner = await self.bot.perms.isowner(ctx)

        # Split by spaces and parse +/- prefixes
        parts = roles_input.split()

        added_roles = []
        removed_roles = []
        errors = []

        for part in parts:
            if not part:
                continue

            action = None
            role_name = part

            if part.startswith("+"):
                action = "add"
                role_name = part[1:]
            elif part.startswith("-"):
                action = "remove"
                role_name = part[1:]
            else:
                # Default to toggle if no prefix
                action = "toggle"

            if not role_name:
                continue

            result = await self.bot.find.role(ctx.guild, role_name)
            if not result.found:
                errors.append(f"Role '{role_name}' not found")
                continue

            role = result.result

            # Use synchronous check to collect errors
            can_manage, error_msg = self.bot.perms.check_role_manageable(ctx, role, member)
            if not can_manage:
                errors.append(error_msg)
                continue

            # Additional hierarchy check for fake owner
            if not is_owner and role >= ctx.author.top_role:
                errors.append(f"You **can't** manage **{role.name}**, it's **higher or equal to your top role**")
                continue

            try:
                if action == "add":
                    if role not in member.roles:
                        await member.add_roles(role, reason=f"Role added by {ctx.author}")
                        added_roles.append(role)
                elif action == "remove":
                    if role in member.roles:
                        await member.remove_roles(role, reason=f"Role removed by {ctx.author}")
                        removed_roles.append(role)
                elif action == "toggle":
                    if role in member.roles:
                        await member.remove_roles(role, reason=f"Role removed by {ctx.author}")
                        removed_roles.append(role)
                    else:
                        await member.add_roles(role, reason=f"Role added by {ctx.author}")
                        added_roles.append(role)
            except discord.Forbidden:
                errors.append(bot_missing(ctx))

        return await self._send_role_result(ctx, member, added_roles, removed_roles, errors)

    async def _send_role_result(
        self, ctx: commands.Context, member: discord.Member, added_roles: list, removed_roles: list, errors: list
    ):
        """Send the result of role operations."""
        messages = []

        if added_roles:
            role_mentions = ", ".join([r.mention for r in added_roles])
            messages.append(f"Added {role_mentions} to **{member.name}**")

        if removed_roles:
            role_mentions = ", ".join([r.mention for r in removed_roles])
            messages.append(f"Removed {role_mentions} from **{member.name}**")

        if errors:
            error_msg = "\n".join([f"• {error}" for error in errors])
            messages.append(error_msg)

        if not messages:
            return await embeds.warn(ctx, "No **role changes** were made")

        result_msg = "\n".join(messages)

        if errors and not (added_roles or removed_roles):
            return await embeds.warn(ctx, result_msg)
        else:
            return await embeds.success(ctx, result_msg)

    @role.command(
        name="add",
        description="Add a role to a member",
        syntax="{prefix}role add (user) (role)",
        example="{prefix}role add user member",
        permission="manage_roles",
        bot="manage_roles",
    )
    @app_commands.describe(member="Member to give role", role="Role to give")
    async def role_add(self, ctx: commands.Context, member: discord.Member = None, *, role: discord.Role = None):
        if not member or not role:
            return await ctx.invoke(self.bot.get_command("help"), command="role add")

        # Find the member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        if not await self.bot.perms.check(ctx, target=member, allow_self=True):
            return

        # Find role using finder
        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role_obj = result.result

        # Use permission handler to check role management
        if not await self.bot.perms.can_manage_role(ctx, role_obj, member):
            return

        if role_obj in member.roles:
            return await embeds.warn(ctx, f"**{member.name}** already has {role_obj.mention}")

        await member.add_roles(role_obj, reason=f"Role added by {ctx.author}")
        return await embeds.success(ctx, f"Successfully added {role_obj.mention} to **{member.name}**")

    @role.group(
        name="has",
        description="Manage role assignments for members with a specific role",
        syntax="{prefix}role has (role)",
        example="{prefix}role has member",
        permission="manage_roles",
        bot="none",
        invoke_without_command=True,
        fallback="list",
    )
    @app_commands.describe(role="Role to check members")
    async def role_has(self, ctx: commands.Context, *, role: discord.Role = None):
        if not role:
            return await ctx.invoke(self.bot.get_command("help"), command="role has")

        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role = result.result

        members = [m for m in ctx.guild.members if role in m.roles]

        def format_member(idx: int, member: discord.Member) -> str:
            return f"{idx}. {member.mention}"

        return await embeds.list_paginated(
            ctx=ctx,
            items=members,
            title=f"Members with {role.name}",
            formatter=format_member,
            empty_message=f"No members have {role.mention}",
        )

    @role_has.command(
        name="add",
        description="Add a role to members with a specific role",
        syntax="{prefix}role has add (has_role) (give_role)",
        example="{prefix}role has add member verified",
        permission="administrator",
        bot="manage_roles",
    )
    @app_commands.describe(has_role="Members with this role", give_role="Role to give them")
    @commands.cooldown(1, 3600, commands.BucketType.guild)
    async def role_has_add(self, ctx: commands.Context, has_role: discord.Role = None, give_role: discord.Role = None):
        if not has_role or not give_role:
            return await ctx.invoke(self.bot.get_command("help"), command="role has add")

        # Find has_role
        result = await self.bot.find.role(ctx.guild, has_role)
        if not result.found:
            return await embeds.warn(ctx, result.error)
        has_role = result.result

        # Find give_role
        result = await self.bot.find.role(ctx.guild, give_role)
        if not result.found:
            return await embeds.warn(ctx, result.error)
        give_role = result.result

        # Use permission handler to check role management (no member check for mass operations)
        if not await self.bot.perms.can_manage_role(ctx, give_role):
            return

        guild_data = await self.bot.guildsdb.get(str(ctx.guild.id)) or {}
        fake_owner_id = int(guild_data["fakeowner"]) if guild_data.get("fakeowner") else None
        exempt_ids = {ctx.guild.owner_id}
        if ctx.author.id != ctx.guild.owner_id and fake_owner_id:
            exempt_ids.add(fake_owner_id)

        members = [
            m for m in ctx.guild.members if m.id not in exempt_ids and has_role in m.roles and give_role not in m.roles
        ]
        if not members:
            return await embeds.warn(ctx, f"No members with {has_role.mention} need {give_role.mention}")

        task_key = f"{ctx.guild.id}:{ctx.author.id}"
        if task_key in self.pending_tasks:
            return await embeds.warn(
                ctx, "You already have a **pending role operation**. Use `role cancel` to cancel it"
            )

        msg = await embeds.wait(ctx, f"Adding {give_role.mention} to **{len(members)} members**...")

        async def add_roles():
            added = 0
            for member in members:
                if task_key not in self.pending_tasks:
                    return added, True
                try:
                    await member.add_roles(give_role, reason=f"Mass role add by {ctx.author}")
                    added += 1
                    await asyncio.sleep(0.5)
                except discord.HTTPException:  # Forbidden, or the member left mid-run
                    pass
            return added, False

        self.pending_tasks[task_key] = True
        added, cancelled = await add_roles()
        self.pending_tasks.pop(task_key, None)

        if cancelled:
            return await embeds.success(
                ctx,
                f"Operation cancelled - added {give_role.mention} to **{added} members**",
                message=msg,
            )
        return await embeds.success(
            ctx,
            f"Successfully added {give_role.mention} to **{added} members**",
            message=msg,
        )

    @role_has.command(
        name="remove",
        description="Remove a role from members with a specific role",
        syntax="{prefix}role has remove (has_role) (remove_role)",
        example="{prefix}role has remove member unverified",
        permission="administrator",
        bot="manage_roles",
    )
    @app_commands.describe(has_role="Members with this role", remove_role="Role to remove from them")
    @commands.cooldown(1, 3600, commands.BucketType.guild)
    async def role_has_remove(
        self, ctx: commands.Context, has_role: discord.Role = None, remove_role: discord.Role = None
    ):
        if not has_role or not remove_role:
            return await ctx.invoke(self.bot.get_command("help"), command="role has remove")

        # Find has_role
        result = await self.bot.find.role(ctx.guild, has_role)
        if not result.found:
            return await embeds.warn(ctx, result.error)
        has_role = result.result

        # Find remove_role
        result = await self.bot.find.role(ctx.guild, remove_role)
        if not result.found:
            return await embeds.warn(ctx, result.error)
        remove_role = result.result

        # Use permission handler to check role management (no member check for mass operations)
        if not await self.bot.perms.can_manage_role(ctx, remove_role):
            return

        guild_data = await self.bot.guildsdb.get(str(ctx.guild.id)) or {}
        fake_owner_id = int(guild_data["fakeowner"]) if guild_data.get("fakeowner") else None
        exempt_ids = {ctx.guild.owner_id}
        if ctx.author.id != ctx.guild.owner_id and fake_owner_id:
            exempt_ids.add(fake_owner_id)

        members = [
            m for m in ctx.guild.members if m.id not in exempt_ids and has_role in m.roles and remove_role in m.roles
        ]
        if not members:
            return await embeds.warn(ctx, f"No members with {has_role.mention} have {remove_role.mention}")

        task_key = f"{ctx.guild.id}:{ctx.author.id}"
        if task_key in self.pending_tasks:
            return await embeds.warn(
                ctx, "You already have a **pending role operation**. Use `role cancel` to cancel it"
            )

        msg = await embeds.wait(ctx, f"Removing {remove_role.mention} from **{len(members)} members**...")

        async def remove_roles():
            removed = 0
            for member in members:
                if task_key not in self.pending_tasks:
                    return removed, True
                try:
                    await member.remove_roles(remove_role, reason=f"Mass role remove by {ctx.author}")
                    removed += 1
                    await asyncio.sleep(0.5)
                except discord.HTTPException:  # Forbidden, or the member left mid-run
                    pass
            return removed, False

        self.pending_tasks[task_key] = True
        removed, cancelled = await remove_roles()
        self.pending_tasks.pop(task_key, None)

        if cancelled:
            return await embeds.success(
                ctx,
                f"Operation cancelled - removed {remove_role.mention} from **{removed} members**",
                message=msg,
            )
        return await embeds.success(
            ctx,
            f"Successfully removed {remove_role.mention} from **{removed} members**",
            message=msg,
        )

    @role.command(
        name="humans",
        description="Add a role to all human members",
        syntax="{prefix}role humans (role)",
        example="{prefix}role humans member",
        permission="administrator",
        bot="manage_roles",
    )
    @app_commands.describe(role="Role to give all humans")
    @commands.cooldown(1, 3600, commands.BucketType.guild)
    async def role_humans(self, ctx: commands.Context, *, role: discord.Role = None):
        if not role:
            return await ctx.invoke(self.bot.get_command("help"), command="role humans")

        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role = result.result

        # Use permission handler to check role management (no member check for mass operations)
        if not await self.bot.perms.can_manage_role(ctx, role):
            return

        guild_data = await self.bot.guildsdb.get(str(ctx.guild.id)) or {}
        fake_owner_id = int(guild_data["fakeowner"]) if guild_data.get("fakeowner") else None
        exempt_ids = {ctx.guild.owner_id}
        if ctx.author.id != ctx.guild.owner_id and fake_owner_id:
            exempt_ids.add(fake_owner_id)

        members = [m for m in ctx.guild.members if not m.bot and m.id not in exempt_ids and role not in m.roles]
        if not members:
            return await embeds.warn(ctx, f"All **humans** already have {role.mention}")

        task_key = f"{ctx.guild.id}:{ctx.author.id}"
        if task_key in self.pending_tasks:
            return await embeds.warn(
                ctx, "You already have a **pending role operation**. Use `role cancel` to cancel it"
            )

        msg = await embeds.wait(ctx, f"Adding {role.mention} to **{len(members)} humans**...")

        async def add_roles():
            added = 0
            for member in members:
                if task_key not in self.pending_tasks:
                    return added, True
                try:
                    await member.add_roles(role, reason=f"Mass role add (humans) by {ctx.author}")
                    added += 1
                    await asyncio.sleep(0.5)
                except discord.HTTPException:  # Forbidden, or the member left mid-run
                    pass
            return added, False

        self.pending_tasks[task_key] = True
        added, cancelled = await add_roles()
        self.pending_tasks.pop(task_key, None)

        if cancelled:
            return await embeds.success(
                ctx,
                f"Operation cancelled - added {role.mention} to **{added} humans**",
                message=msg,
            )
        return await embeds.success(
            ctx,
            f"Successfully added {role.mention} to **{added} humans**",
            message=msg,
        )

    @role.command(
        name="bots",
        description="Add a role to all bot members",
        syntax="{prefix}role bots (role)",
        example="{prefix}role bots bots",
        permission="administrator",
        bot="manage_roles",
    )
    @app_commands.describe(role="Role to give all bots")
    @commands.cooldown(1, 3600, commands.BucketType.guild)
    async def role_bots(self, ctx: commands.Context, *, role: discord.Role = None):
        if not role:
            return await ctx.invoke(self.bot.get_command("help"), command="role bots")

        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role = result.result

        # Use permission handler to check role management (no member check for mass operations)
        if not await self.bot.perms.can_manage_role(ctx, role):
            return

        members = [m for m in ctx.guild.members if m.bot and role not in m.roles]
        if not members:
            return await embeds.warn(ctx, f"All **bots** already have {role.mention}")

        task_key = f"{ctx.guild.id}:{ctx.author.id}"
        if task_key in self.pending_tasks:
            return await embeds.warn(
                ctx, "You already have a **pending role operation**. Use `role cancel` to cancel it"
            )

        msg = await embeds.wait(ctx, f"Adding {role.mention} to **{len(members)} bots**...")

        async def add_roles():
            added = 0
            for member in members:
                if task_key not in self.pending_tasks:
                    return added, True
                try:
                    await member.add_roles(role, reason=f"Mass role add (bots) by {ctx.author}")
                    added += 1
                    await asyncio.sleep(0.5)
                except discord.HTTPException:  # Forbidden, or the member left mid-run
                    pass
            return added, False

        self.pending_tasks[task_key] = True
        added, cancelled = await add_roles()
        self.pending_tasks.pop(task_key, None)

        if cancelled:
            return await embeds.success(
                ctx,
                f"Operation cancelled - added {role.mention} to **{added} bots**",
                message=msg,
            )
        return await embeds.success(
            ctx,
            f"Successfully added {role.mention} to **{added} bots**",
            message=msg,
        )

    @role.command(
        name="cancel",
        description="Cancel a running mass role task",
        syntax="{prefix}role cancel",
        example="{prefix}role cancel",
        permission="manage_roles",
        bot="none",
    )
    async def role_cancel(self, ctx: commands.Context):
        task_key = f"{ctx.guild.id}:{ctx.author.id}"
        if task_key not in self.pending_tasks:
            return await embeds.warn(ctx, "You don't have any **pending role operations**")

        self.pending_tasks.pop(task_key, None)
        return await embeds.success(ctx, "Successfully cancelled pending role operation")

    @role.command(
        name="create",
        description="Create a new role",
        syntax="{prefix}role create (name)",
        example="{prefix}role create member",
        permission="manage_roles",
        bot="manage_roles",
    )
    @app_commands.describe(name="Name for new role")
    async def role_create(self, ctx: commands.Context, *, name: str = None):
        if not name:
            return await ctx.invoke(self.bot.get_command("help"), command="role create")

        if len(name) > 100:
            return await embeds.warn(ctx, "Role name must be **100 characters or less**")

        role = await ctx.guild.create_role(name=name, reason=f"Created by {ctx.author}")
        return await embeds.success(ctx, f"Successfully created role {role.mention}")

    @role.command(
        name="delete",
        description="Delete a role",
        syntax="{prefix}role delete (role)",
        example="{prefix}role delete oldrole",
        permission="manage_roles",
        bot="manage_roles",
    )
    @app_commands.describe(role="Role to delete")
    async def role_delete(self, ctx: commands.Context, *, role: discord.Role = None):
        if not role:
            return await ctx.invoke(self.bot.get_command("help"), command="role delete")

        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role = result.result

        # Check bot can manage and hierarchy (no member check, no managed check for deletion)
        if role >= ctx.guild.me.top_role:
            return await embeds.warn(ctx, f"I **can't** delete {role.mention}, it's **higher or equal to my top role**")

        # Owner/fake owner can bypass role hierarchy
        is_owner = await self.bot.perms.isowner(ctx)
        if not is_owner and role >= ctx.author.top_role:
            return await embeds.warn(
                ctx, f"You **can't** delete **{role.name}**, it's **higher or equal to your top role**"
            )

        if role.managed:
            return await embeds.warn(ctx, f"{role.mention} is a **managed role** and can't be deleted")

        name = role.name
        await role.delete(reason=f"Deleted by {ctx.author}")
        return await embeds.success(ctx, f"Successfully deleted role **{name}**")

    async def _can_edit_role(self, ctx: commands.Context, role: discord.Role) -> bool:
        if role >= ctx.guild.me.top_role:
            await embeds.warn(ctx, f"I **can't** edit {role.mention}, it's **higher or equal to my top role**")
            return False

        is_owner = await self.bot.perms.isowner(ctx)
        if not is_owner and role >= ctx.author.top_role:
            await embeds.warn(ctx, f"You **can't** edit **{role.name}**, it's **higher or equal to your top role**")
            return False

        return True

    @role.group(
        name="color",
        description="Change a role's color",
        syntax="{prefix}role color (role) (color)",
        example="{prefix}role color member #ff0000",
        permission="manage_roles",
        bot="manage_roles",
        invoke_without_command=True,
        fallback="set",
    )
    @app_commands.describe(role="Role to change color", hex_color="New color hex code")
    async def role_color(self, ctx: commands.Context, role: discord.Role = None, hex_color: str = None):
        if ctx.invoked_subcommand is not None:
            return

        if not role or not hex_color:
            return await ctx.invoke(self.bot.get_command("help"), command="role color")

        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role = result.result

        if not await self._can_edit_role(ctx, role):
            return

        colors, error = await parse_role_colors(self.bot.find, hex_color)
        if error:
            return await embeds.warn(ctx, error)

        primary, secondary = colors
        if secondary and not has_gradient_colors(ctx.guild):
            return await embeds.warn(
                ctx,
                "This server doesn't have **gradient role colors** unlocked (requires the Enhanced Role Styles perk)",
            )

        await apply_role_color(
            role,
            primary.value,
            secondary.value if secondary else None,
            reason=f"Color changed by {ctx.author}",
        )
        return await embeds.success(
            ctx,
            format_color_message(role, primary.hex, secondary.hex if secondary else None),
        )

    @role_color.command(
        name="gradient",
        description="Set a gradient color for a role",
        syntax="{prefix}role color gradient (color) (second color) (role)",
        example="{prefix}role color gradient #ffffff #000001 BigMoneyBoss",
        permission="manage_roles",
        bot="manage_roles",
    )
    @app_commands.describe(
        color1="The first gradient color",
        color2="The second gradient color",
        role="Role to change",
    )
    async def role_color_gradient(
        self,
        ctx: commands.Context,
        color1: str = None,
        color2: str = None,
        *,
        role: discord.Role = None,
    ):
        if not color1 or not color2 or not role:
            return await ctx.invoke(self.bot.get_command("help"), command="role color gradient")

        if not has_gradient_colors(ctx.guild):
            return await embeds.warn(
                ctx,
                "This server doesn't have **gradient role colors** unlocked (requires the Enhanced Role Styles perk)",
            )

        primary = await self.bot.find.color(color1)
        if not primary.found:
            return await embeds.warn(ctx, primary.error)

        secondary = await self.bot.find.color(color2)
        if not secondary.found:
            return await embeds.warn(ctx, secondary.error)

        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role = result.result

        if not await self._can_edit_role(ctx, role):
            return

        await apply_role_color(
            role,
            primary.value,
            secondary.value,
            reason=f"Gradient color changed by {ctx.author}",
        )
        return await embeds.success(ctx, format_color_message(role, primary.hex, secondary.hex))

    @role.command(
        name="icon",
        description="Set an icon for a role",
        syntax="{prefix}role icon (role) (icon)",
        example="{prefix}role icon member 🎮",
        permission="manage_roles",
        bot="manage_roles",
    )
    @app_commands.describe(
        role="Role to change icon", icon="Emoji or image URL", image="Upload an image file for the role icon"
    )
    async def role_icon(
        self,
        ctx: commands.Context,
        role: discord.Role = None,
        icon: str = None,
        image: discord.Attachment | None = None,
    ):
        if not role:
            return await ctx.invoke(self.bot.get_command("help"), command="role icon")

        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role = result.result

        # Check bot can manage and hierarchy (no member check, no managed check for editing)
        if role >= ctx.guild.me.top_role:
            return await embeds.warn(ctx, f"I **can't** edit {role.mention}, it's **higher or equal to my top role**")

        # Owner/fake owner can bypass role hierarchy
        is_owner = await self.bot.perms.isowner(ctx)
        if not is_owner and role >= ctx.author.top_role:
            return await embeds.warn(
                ctx, f"You **can't** edit **{role.name}**, it's **higher or equal to your top role**"
            )

        if "ROLE_ICONS" not in ctx.guild.features:
            return await embeds.warn(
                ctx, "This server doesn't have the **role icons feature** (requires boost level 2)"
            )

        # Check for slash attachment or message attachment
        att = image or (ctx.message.attachments[0] if ctx.message and ctx.message.attachments else None)
        if att is not None:
            if not att.content_type or not att.content_type.startswith("image/"):
                return await embeds.warn(ctx, "Attachment must be an **image**")
            icon_bytes = await att.read()
            await role.edit(display_icon=icon_bytes, reason=f"Icon changed by {ctx.author}")
            return await embeds.success(ctx, f"Successfully changed {role.mention} icon")

        if not icon:
            # Remove icon
            await role.edit(display_icon=None, reason=f"Icon removed by {ctx.author}")
            return await embeds.success(ctx, f"Successfully removed {role.mention} icon")

        # Check if it's a URL
        if icon.startswith(("http://", "https://")):
            import aiohttp

            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(icon) as resp:
                        if resp.status != 200:
                            return await embeds.warn(ctx, "Failed to fetch image from URL")
                        icon_bytes = await resp.read()
                await role.edit(display_icon=icon_bytes, reason=f"Icon changed by {ctx.author}")
                return await embeds.success(ctx, f"Successfully changed {role.mention} icon")
            except Exception:
                return await embeds.warn(ctx, "Failed to fetch image from URL")

        icon_bytes = await fetch_custom_emoji_bytes(icon, bot=self.bot, guild=ctx.guild)
        if icon_bytes is not None:
            await role.edit(display_icon=icon_bytes, reason=f"Icon changed by {ctx.author}")
            return await embeds.success(ctx, f"Successfully changed {role.mention} icon to {icon}")

        import re

        if re.match(r"<(a?):(\w+):(\d+)>", icon) or icon.strip(":") != icon:
            return await embeds.warn(ctx, "Failed to fetch custom emoji image")

        # Unicode emoji - pass directly
        await role.edit(display_icon=icon, reason=f"Icon changed by {ctx.author}")
        return await embeds.success(ctx, f"Successfully changed {role.mention} icon to {icon}")

    @role.command(
        name="rename",
        description="Rename a role",
        syntax="{prefix}role rename (role) (new name)",
        example="{prefix}role rename member verified",
        permission="manage_roles",
        bot="manage_roles",
    )
    @app_commands.describe(role="Role to rename", name="New name for role")
    async def role_rename(self, ctx: commands.Context, role: discord.Role = None, *, name: str = None):
        if not role or not name:
            return await ctx.invoke(self.bot.get_command("help"), command="role rename")

        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role = result.result

        # Check bot can manage and hierarchy (no member check, no managed check for editing)
        if role >= ctx.guild.me.top_role:
            return await embeds.warn(ctx, f"I **can't** edit {role.mention}, it's **higher or equal to my top role**")

        # Owner/fake owner can bypass role hierarchy
        is_owner = await self.bot.perms.isowner(ctx)
        if not is_owner and role >= ctx.author.top_role:
            return await embeds.warn(
                ctx, f"You **can't** edit **{role.name}**, it's **higher or equal to your top role**"
            )

        if len(name) > 100:
            return await embeds.warn(ctx, "Role name must be **100 characters or less**")

        old_name = role.name
        await role.edit(name=name, reason=f"Renamed by {ctx.author}")
        return await embeds.success(ctx, f"Successfully renamed **{old_name}** to {role.mention}")

    @role.command(
        name="restore",
        description="Restore roles to a member",
        syntax="{prefix}role restore (member)",
        example="{prefix}role restore user",
        permission="manage_roles",
        bot="manage_roles",
    )
    @app_commands.describe(member="Member to restore roles")
    async def role_restore(self, ctx: commands.Context, member: discord.Member = None):
        if not member:
            return await ctx.invoke(self.bot.get_command("help"), command="role restore")

        # Find the member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        if not await self.bot.perms.check(ctx, target=member, allow_self=True):
            return

        # Use the memberleave cog to get saved roles
        leave_cog = self.bot.get_cog("OnMemberLeave")
        if not leave_cog:
            return await embeds.warn(ctx, "Role restore service is **unavailable**")

        member_data = await leave_cog.get_saved_roles(str(ctx.guild.id), str(member.id))
        if not member_data:
            return await embeds.warn(ctx, f"No **saved roles** found for {member.name} (expires after **6 hours**)")

        if isinstance(member_data, str):
            try:
                import json

                parsed = json.loads(member_data)
                if isinstance(parsed, dict):
                    saved_role_ids = parsed.get("roles", [])
                elif isinstance(parsed, (list, tuple, set)):
                    saved_role_ids = list(parsed)
                else:
                    saved_role_ids = []
            except Exception:
                saved_role_ids = []
        elif isinstance(member_data, dict):
            saved_role_ids = member_data.get("roles", [])
        elif isinstance(member_data, (list, tuple, set)):
            saved_role_ids = list(member_data)
        else:
            saved_role_ids = []

        if not saved_role_ids:
            return await embeds.warn(ctx, f"No **saved roles** found for {member.name} (expires after **6 hours**)")

        restored = 0
        skipped = 0
        for role_id in saved_role_ids:
            try:
                role = ctx.guild.get_role(int(role_id))
            except (ValueError, TypeError):
                continue

            if not role or role >= ctx.guild.me.top_role or role.managed:
                continue

            # Skip roles above the user's top role (unless owner or fake owner)
            is_owner = await self.bot.perms.isowner(ctx)
            if not is_owner and role >= ctx.author.top_role:
                skipped += 1
                continue

            # Skip roles with dangerous permissions
            if self.bot.perms.has_dangerous_perms(role):
                skipped += 1
                continue

            if role not in member.roles:
                try:
                    await member.add_roles(role, reason=f"Roles restored by {ctx.author}")
                    restored += 1
                except (discord.Forbidden, discord.HTTPException):
                    pass

        # Clear saved roles after restore
        if hasattr(leave_cog, "clear_saved_roles"):
            await leave_cog.clear_saved_roles(str(ctx.guild.id), str(member.id))

        msg = f"Restored **{restored} role(s)** to {member.name}"
        if skipped:
            msg += f" (skipped **{skipped} moderation role(s)**)"
        return await embeds.success(ctx, msg)

    @role.command(
        name="inrole",
        aliases=["rolemembers"],
        description="View all members with a specific role",
        syntax="/role inrole (role)",
        example="/role inrole moderator",
        permission="none",
        bot="none",
    )
    @app_commands.describe(role="Role to check members")
    async def inrole(self, ctx: commands.Context, *, role: discord.Role = None):
        """View all members with a specific role"""
        if not role:
            return await ctx.invoke(self.bot.get_command("help"), command=ctx.command.qualified_name)

        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        target = result.result
        members = target.members

        if not members:
            return await embeds.warn(ctx, f"No members have the role {target.mention}")

        memberlist = sorted(members, key=lambda m: m.joined_at or discord.utils.utcnow())
        await embeds.list_paginated(
            ctx,
            memberlist,
            f"Members in {target.name}",
            lambda i, m: f"`{i}` {m.mention} (`{m.id}`)",
            entry_noun=("member", "members"),
        )

    @role.command(
        name="stripstaff",
        aliases=["strip"],
        description="Strip staff roles from a member",
        syntax="{prefix}role stripstaff (user) (reason)",
        example="{prefix}role stripstaff bob bozo",
        permission="manage_roles",
        bot="manage_roles",
    )
    @app_commands.describe(
        user="Strip moderation roles and fake permissions from the user",
        reason="Reason for stripping roles",
    )
    async def role_stripstaff(self, ctx: commands.Context, user: discord.Member, *, reason: str = None):
        if not user:
            return await ctx.invoke(self.bot.get_command("help"), command="role stripstaff")

        _, reason = parse_silent_flag(reason)

        result = await self.bot.find.member(ctx.guild, user)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        if not await self.bot.perms.checkhierarchy(ctx, member, "strip roles from"):
            return

        moderation_permissions = [
            "administrator",
            "manage_guild",
            "manage_channels",
            "manage_roles",
            "manage_messages",
            "manage_webhooks",
            "manage_nicknames",
            "manage_emojis",
            "manage_events",
            "manage_threads",
            "kick_members",
            "ban_members",
            "moderate_members",
            "mention_everyone",
        ]

        fake_perms = await self.bot.guildsdb.get_all_fake_permissions(str(ctx.guild.id))

        roles_to_remove = []
        for role in member.roles:
            if role == ctx.guild.default_role or role.managed:
                continue
            if role >= ctx.guild.me.top_role:
                continue

            role_perms = role.permissions
            has_mod_perms = any(getattr(role_perms, perm, False) for perm in moderation_permissions)

            has_fake_perms = False
            if fake_perms and str(role.id) in fake_perms:
                has_fake_perms = len(fake_perms[str(role.id)]) > 0

            if has_mod_perms or has_fake_perms:
                roles_to_remove.append(role)

        if not roles_to_remove:
            return await embeds.warn(ctx, f"**{member.name} has no moderation roles or fake permissions** to remove")

        removed_roles = []
        failed_roles = []

        for role in roles_to_remove:
            try:
                await member.remove_roles(role, reason=reason or f"Staff stripped by {ctx.author}")
                removed_roles.append(role)
                await asyncio.sleep(0.2)
            except (discord.Forbidden, discord.HTTPException):
                failed_roles.append(role)

        if removed_roles:
            role_mentions = ", ".join([role.mention for role in removed_roles])
            success_msg = f"Removed **{len(removed_roles)} staff role**(s) from **{member.name}**: {role_mentions}"

            if failed_roles:
                failed_mentions = ", ".join([role.mention for role in failed_roles])
                success_msg += f", failed to remove **{len(failed_roles)}** role(s): {failed_mentions}"

            await embeds.success(ctx, success_msg)

            await self.bot.moderation.add_case_and_log(ctx.guild, "stripstaff", ctx.author, member, reason)
        else:
            failed_mentions = ", ".join([role.mention for role in failed_roles])
            await embeds.warn(ctx, f"Failed to remove any roles from **{member.name}**: {failed_mentions}")


async def setup(bot: commands.Bot):
    await bot.add_cog(Role(bot))
