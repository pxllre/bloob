from typing import Literal

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils import slash
from utils.setup import hybrid

FakePermission = Literal[
    "administrator",
    "manage_guild",
    "manage_channels",
    "manage_messages",
    "manage_expressions",
    "moderate_members",
    "manage_nicknames",
    "manage_roles",
    "ban_members",
    "kick_members",
]


class FakePermissions(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def get_allowed_permissions(self) -> list:
        """Get list of Discord permissions that can be used as fake permissions"""
        return [
            "administrator",
            "manage_guild",
            "manage_channels",
            "manage_messages",
            "manage_expressions",
            "moderate_members",
            "manage_nicknames",
            "manage_roles",
            "ban_members",
            "kick_members",
        ]

    @hybrid.group(
        name="fakepermissions",
        aliases=["fakeperm", "fakeperms", "fp"],
        description="Give roles bot permissions without giving them real Discord permissions",
        syntax="{prefix}fakepermissions (subcommand)",
        example="{prefix}fakepermissions list",
        permission="server_owner",
        bot="none",
    )
    async def fakepermissions(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            await ctx.invoke(self.bot.get_command("help"), command="fakepermissions")

    @fakepermissions.command(
        name="add",
        aliases=["grant"],
        description="Grant a role fake permissions",
        syntax="{prefix}fakepermissions add (role) (permission)",
        example="{prefix}fakepermissions add @admin ban_members",
        permission="server_owner",
        bot="none",
    )
    @app_commands.describe(
        role="The role to give it to", permission="The permission bloob will treat the role as having"
    )
    async def fakepermissions_add(self, ctx: commands.Context, role: discord.Role, permission: FakePermission):
        permission_list = [permission]

        # Validate all permissions first
        allowed_perms = self.get_allowed_permissions()
        invalid_perms = [perm for perm in permission_list if perm not in allowed_perms]

        if invalid_perms:
            return await embeds.warn(
                ctx,
                f"Invalid permission(s): **{', '.join(invalid_perms)}**, "
                f"**allowed permissions:** {', '.join([f'`{p}`' for p in allowed_perms])}",
            )

        # Get current role permissions
        role_perms = await self.bot.guildsdb.get_fake_permissions(str(ctx.guild.id), str(role.id))

        # Check which permissions are already granted
        already_granted = [perm for perm in permission_list if perm in role_perms]
        new_permissions = [perm for perm in permission_list if perm not in role_perms]

        if not new_permissions:
            if len(already_granted) == 1:
                return await embeds.warn(
                    ctx, f"**Fake permission** `{already_granted[0]}` already exists for {role.mention}"
                )
            else:
                return await embeds.warn(
                    ctx, f"**Fake permissions** `{', '.join(already_granted)}` already exist for {role.mention}"
                )

        # Add new permissions
        for permission in new_permissions:
            await self.bot.guildsdb.add_fake_permission(str(ctx.guild.id), str(role.id), permission)

        # Create success message
        if len(new_permissions) == 1:
            success_msg = f"Granted **fake permission** `{new_permissions[0]}` for {role.mention}"
        else:
            success_msg = f"Granted **fake permissions** `{', '.join(new_permissions)}` for {role.mention}"

        await embeds.success(ctx, success_msg)

    @fakepermissions.command(
        name="remove",
        description="Remove fake permissions from a role",
        syntax="{prefix}fakepermissions remove (role) (permission)",
        example="{prefix}fakepermissions remove @admin ban_members",
        permission="server_owner",
        bot="none",
    )
    @app_commands.describe(role="The role to take it from", permission="The fake permission to remove")
    async def fakepermissions_remove(self, ctx: commands.Context, role: discord.Role, permission: FakePermission):
        permission_list = [permission]

        # Get current role permissions
        role_perms = await self.bot.guildsdb.get_fake_permissions(str(ctx.guild.id), str(role.id))

        # Check which permissions the role actually has
        not_granted = [perm for perm in permission_list if perm not in role_perms]
        can_remove = [perm for perm in permission_list if perm in role_perms]

        if not can_remove:
            if len(not_granted) == 1:
                return await embeds.warn(
                    ctx, f"**Fake permission** `{not_granted[0]}` doesn't exist for {role.mention}"
                )
            else:
                return await embeds.warn(
                    ctx, f"**Fake permissions** `{', '.join(not_granted)}` don't exist for {role.mention}"
                )

        # Remove permissions
        for permission in can_remove:
            await self.bot.guildsdb.remove_fake_permission(str(ctx.guild.id), str(role.id), permission)

        # Create success message
        if len(can_remove) == 1:
            success_msg = f"Removed **fake permission** `{can_remove[0]}` for {role.mention}"
        else:
            success_msg = f"Removed **fake permissions** `{', '.join(can_remove)}` for {role.mention}"

        await embeds.success(ctx, success_msg)

    @fakepermissions.command(
        name="reset",
        description="Remove every fake permission in the server",
        syntax="{prefix}fakepermissions reset",
        example="{prefix}fakepermissions reset",
        permission="server_owner",
        bot="none",
    )
    async def fakepermissions_reset(self, ctx: commands.Context):
        fake_perms = await self.bot.guildsdb.get_all_fake_permissions(str(ctx.guild.id))

        if not fake_perms:
            return await embeds.warn(ctx, "This server doesn't have any **fake permissions** to reset")

        count = sum(len(perms) for perms in fake_perms.values())

        confirmed, message = await embeds.confirm(ctx, f"fake permissions ({count})")
        if not confirmed:
            return

        success = await self.bot.guildsdb.reset_fake_permissions(str(ctx.guild.id))

        if success:
            await embeds.success(
                ctx,
                f"successfully reset **{count}** fake permission(s) in this server",
                message=message,
            )
        else:
            await embeds.deny(
                ctx,
                "Failed to reset the fake permissions in this server",
                message=message,
            )

    @fakepermissions.command(
        name="list",
        description="View a list of fake permissions",
        syntax="{prefix}fakepermissions list (role)",
        example="{prefix}fakepermissions list @admin",
        permission="server_owner",
        bot="none",
    )
    @app_commands.describe(role="Only show this role (leave empty for every role)")
    async def fakepermissions_list(self, ctx: commands.Context, role: discord.Role = None):
        fake_perms = await self.bot.guildsdb.get_all_fake_permissions(str(ctx.guild.id))

        if not fake_perms:
            return await embeds.warn(ctx, "This server doesn't have any **fake permissions** set")

        # If a specific role is provided, filter for that role only
        if role:
            role_permissions = fake_perms.get(str(role.id), [])
            if not role_permissions:
                return await embeds.warn(ctx, f"The role {role.mention} doesn't have any **fake permissions** set")

            # Create items list for the specific role
            items = [(role, perm) for perm in role_permissions]
            title = f"Fake Permissions for {role.name}"
        else:
            # Flatten the data into a list of (role, permission) tuples for all roles
            items = []
            for role_id, permissions in fake_perms.items():
                role_obj = ctx.guild.get_role(int(role_id))
                if role_obj:
                    for perm in permissions:
                        items.append((role_obj, perm))
            title = f"Fake Permissions in {ctx.guild.name}"

        def format_fp(idx: int, item: tuple) -> str:
            role_obj, perm = item
            return f"{idx}. {role_obj.mention} - **{perm}**"

        return await embeds.list_paginated(
            ctx=ctx,
            items=items,
            title=title,
            formatter=format_fp,
            empty_message="This server doesn't have any **fake permissions** set",
        )


async def setup(bot: commands.Bot):
    cog = FakePermissions(bot)
    slash.mount(bot, cog, "access", {"fakepermissions": None})
    await bot.add_cog(cog)
