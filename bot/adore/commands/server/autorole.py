import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


class Autorole(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.group(
        name="autorole",
        description="Manage roles automatically assigned to new members",
        syntax="{prefix}autorole (subcommand)",
        example="{prefix}autorole add bob",
        permission="administrator",
        bot="none",
        invoke_without_command=True,
        fallback="show",
    )
    async def autorole(self, ctx: commands.Context):
        return await ctx.invoke(self.autorole_list)

    @autorole.command(
        name="add",
        description="Add an autorole to give members on join",
        syntax="{prefix}autorole add (role)",
        example="{prefix}autorole add bob",
        permission="administrator",
        bot="none",
    )
    @app_commands.describe(role="The role to automatically assign to new members")
    async def autorole_add(self, ctx: commands.Context, *, role: discord.Role = None):
        if not role:
            return await ctx.invoke(self.bot.get_command("help"), command="autorole add")

        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role = result.result

        if role >= ctx.guild.me.top_role:
            return await embeds.warn(ctx, f"I **can't** assign {role.mention}, it's **higher or equal** to my top role")

        if role.managed:
            return await embeds.warn(ctx, f"{role.mention} is a **managed role** and can't be assigned")

        # Check for dangerous permissions
        if not await self.bot.perms.check_dangerous_perms(ctx, role):
            return

        autoroles = await self.bot.guildsdb.get_autoroles(str(ctx.guild.id))

        if str(role.id) in autoroles:
            return await embeds.warn(ctx, f"{role.mention} is **already an autorole**")

        if len(autoroles) >= 10:
            return await embeds.warn(ctx, "You have reached the **maximum** of **10 autoroles**")

        autoroles.append(str(role.id))
        await self.bot.guildsdb.set_autoroles(str(ctx.guild.id), autoroles)

        return await embeds.success(ctx, f"Added {role.mention} as an **autorole**")

    @autorole.command(
        name="remove",
        description="Remove an autorole and stop assigning it on join",
        syntax="{prefix}autorole remove (role)",
        example="{prefix}autorole remove bob",
        permission="administrator",
        bot="none",
    )
    @app_commands.describe(role="The role to remove from autoroles")
    async def autorole_remove(self, ctx: commands.Context, *, role: discord.Role = None):
        if not role:
            return await ctx.invoke(self.bot.get_command("help"), command="autorole remove")

        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role = result.result

        autoroles = await self.bot.guildsdb.get_autoroles(str(ctx.guild.id))

        if str(role.id) not in autoroles:
            return await embeds.warn(ctx, f"{role.mention} is **not** an autorole")

        autoroles.remove(str(role.id))
        await self.bot.guildsdb.set_autoroles(str(ctx.guild.id), autoroles)

        return await embeds.success(ctx, f"Removed {role.mention} from **autoroles**")

    @autorole.command(
        name="list",
        description="List all autoroles",
        syntax="{prefix}autorole list",
        example="{prefix}autorole list",
        permission="administrator",
        bot="none",
    )
    async def autorole_list(self, ctx: commands.Context):
        autoroles = await self.bot.guildsdb.get_autoroles(str(ctx.guild.id))

        # Filter out deleted roles and update database
        valid_roles = []
        valid_role_ids = []
        for role_id in autoroles:
            role = ctx.guild.get_role(int(role_id))
            if role:
                valid_roles.append(role)
                valid_role_ids.append(role_id)

        # Update database if roles were removed
        if len(valid_role_ids) != len(autoroles):
            await self.bot.guildsdb.set_autoroles(str(ctx.guild.id), valid_role_ids)

        def format_role(idx: int, role: discord.Role) -> str:
            return f"{idx}. {role.mention}"

        return await embeds.list_paginated(
            ctx=ctx,
            items=valid_roles,
            title=f"Autoroles in {ctx.guild.name}",
            formatter=format_role,
            empty_message="This server doesn't have any **autoroles** set",
        )

    @autorole.command(
        name="reset",
        description="Remove all autoroles",
        syntax="{prefix}autorole reset",
        example="{prefix}autorole reset",
        permission="administrator",
        bot="none",
    )
    async def autorole_reset(self, ctx: commands.Context):
        autoroles = await self.bot.guildsdb.get_autoroles(str(ctx.guild.id))

        if not autoroles:
            return await embeds.warn(ctx, "This server doesn't have any **autoroles** to reset")

        count = len(autoroles)

        confirmed, message = await embeds.confirm(ctx, f"autorole ({count})")
        if not confirmed:
            return

        await self.bot.guildsdb.set_autoroles(str(ctx.guild.id), [])

        return await embeds.success(ctx, f"Cleared **{count}** autorole(s)", message=message)


async def setup(bot: commands.Bot):
    cog = Autorole(bot)
    slash.mount(bot, cog, "automation", {"autorole": "autorole"})
    await bot.add_cog(cog)
