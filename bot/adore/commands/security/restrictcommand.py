import discord
import embeds.embed as embeds
from commands.security.disablecommand import is_access_command
from discord import app_commands
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


class RestrictCommand(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def resolve_command_name(self, ctx: commands.Context, command_input: str) -> str:
        """Resolve a command or alias to the root name restrictions are stored under."""
        command_input = command_input.lower().strip().lstrip("/")

        cmd = slash.resolve(self.bot, command_input)
        if not cmd:
            cmd = slash.resolve(self.bot, command_input.split()[0])

        if not cmd and ctx.guild:
            guild_aliases = await self.bot.guildsdb.get_aliases(str(ctx.guild.id))
            first = command_input.split()[0]
            if first in guild_aliases:
                cmd = slash.resolve(self.bot, guild_aliases[first].split()[0].lower())

        if not cmd:
            return command_input.split()[0]

        # Restrictions live on the command's own root. A command mounted under
        # a slash group (``avatar`` -> ``user avatar``) keeps its old root name,
        # so restricting it doesn't restrict the whole group.
        return slash.legacy_path(cmd).split()[0].lower()

    @hybrid.group(
        name="restrictcommand",
        description="Only let certain roles use a command",
        syntax="{prefix}restrictcommand (subcommand)",
        example="{prefix}restrictcommand add ban @admin",
        permission="administrator",
        bot="none",
    )
    async def restrictcommand(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            await ctx.invoke(self.bot.get_command("help"), command="access restrict")

    @restrictcommand.command(
        name="add",
        description="Give a role exclusive permission to use a command",
        syntax="{prefix}restrictcommand add (command) (role)",
        example="{prefix}restrictcommand add ban @admin",
        permission="administrator",
        bot="none",
    )
    @app_commands.describe(command="The command to restrict", role="The role allowed to use it")
    @app_commands.autocomplete(command=slash.command_autocomplete)
    async def restrictcommand_add(self, ctx: commands.Context, command: str, role: discord.Role):
        command = await self.resolve_command_name(ctx, command)
        if not slash.resolve(self.bot, command):
            return await embeds.warn(ctx, f"The command **{command}** does not exist in the bot")
        if is_access_command(command):
            return await embeds.warn(ctx, "You are not allowed to restrict the **/access** commands")

        if await self.bot.guildsdb.add_restricted_command(str(ctx.guild.id), command, str(role.id)):
            return await embeds.success(
                ctx, f"successfully **restricted** the command **{command}** to role {role.mention}"
            )
        return await embeds.warn(ctx, f"The command **{command}** is already **restricted** to role {role.mention}")

    @restrictcommand.command(
        name="remove",
        description="Remove a role's exclusive permission to use a command",
        syntax="{prefix}restrictcommand remove (command) (role)",
        example="{prefix}restrictcommand remove ban @admin",
        permission="administrator",
        bot="none",
    )
    @app_commands.describe(command="The restricted command", role="The role to take off it")
    @app_commands.autocomplete(command=slash.command_autocomplete)
    async def restrictcommand_remove(self, ctx: commands.Context, command: str, role: discord.Role):
        command = await self.resolve_command_name(ctx, command)

        if await self.bot.guildsdb.remove_restricted_command(str(ctx.guild.id), command, str(role.id)):
            return await embeds.success(
                ctx, f"successfully **removed** the restriction for command **{command}** from role {role.mention}"
            )
        return await embeds.warn(
            ctx, f"The command **{command}** is not currently **restricted** to role {role.mention}"
        )

    @restrictcommand.command(
        name="list",
        description="View a list of restricted commands",
        syntax="{prefix}restrictcommand list",
        example="{prefix}restrictcommand list",
        permission="administrator",
        bot="none",
    )
    async def restrictcommand_list(self, ctx: commands.Context):
        restricted = await self.bot.guildsdb.get_restricted_commands(str(ctx.guild.id))

        items = []
        for command_name, role_ids in sorted(restricted.items()):
            roles = []
            for role_id in role_ids:
                role = ctx.guild.get_role(int(role_id))
                roles.append(role.mention if role else f"Unknown role (`{role_id}`)")
            if roles:
                items.append((command_name, roles))

        def format_restriction(idx: int, item: tuple) -> str:
            command_name, roles = item
            return f"{idx}. **{command_name}** - {', '.join(roles)}"

        return await embeds.list_paginated(
            ctx=ctx,
            items=items,
            title="Restricted Commands",
            formatter=format_restriction,
            empty_message="This server doesn't have any **restricted commands**",
        )

    @restrictcommand.command(
        name="reset",
        description="Remove every command restriction",
        syntax="{prefix}restrictcommand reset",
        example="{prefix}restrictcommand reset",
        permission="administrator",
        bot="none",
    )
    async def restrictcommand_reset(self, ctx: commands.Context):
        restricted = await self.bot.guildsdb.get_restricted_commands(str(ctx.guild.id))
        if not restricted:
            return await embeds.warn(ctx, "There are currently no **restricted commands** to reset in this server")

        count = sum(len(roles) for roles in restricted.values())
        confirmed, message = await embeds.confirm(ctx, f"restricted commands ({count} restrictions)")
        if not confirmed:
            return

        deleted = await self.bot.guildsdb.reset_restricted_commands(str(ctx.guild.id))
        return await embeds.success(
            ctx, f"successfully **reset** all **{deleted}** command restriction(s) in this server", message=message
        )


async def setup(bot: commands.Bot):
    cog = RestrictCommand(bot)
    slash.mount(bot, cog, "access", {"restrictcommand": "restrict"})
    await bot.add_cog(cog)
