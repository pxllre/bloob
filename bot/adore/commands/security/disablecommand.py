import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


async def resolve_command_name(bot: commands.Bot, ctx: commands.Context, command_input: str) -> str:
    """Resolve a command name, old name or server alias to the command's qualified name."""
    command_input = command_input.lower().strip().lstrip("/")

    cmd = slash.resolve(bot, command_input)
    if cmd:
        return cmd.qualified_name.lower()

    if ctx.guild:
        guild_aliases = await bot.guildsdb.get_aliases(str(ctx.guild.id))
        if command_input in guild_aliases:
            aliased_cmd = guild_aliases[command_input].split()[0].lower()
            cmd = slash.resolve(bot, aliased_cmd)
            if cmd:
                return cmd.qualified_name.lower()

    return command_input


def is_access_command(name: str) -> bool:
    """The /access commands can't be disabled or restricted (it would lock the server out)."""
    root = name.split()[0] if name else ""
    return root in ("access", "disablecommand", "enablecommand", "disablemodule", "enablemodule", "restrictcommand")


class DisableCommand(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="disablecommand",
        description="Disable a command in a channel or the whole server",
        syntax="{prefix}disablecommand (command) [channel]",
        example="{prefix}disablecommand avatar #general",
        permission="administrator",
        bot="none",
    )
    @app_commands.describe(
        command="The command to turn off",
        channel="Only turn it off here (leave empty for the whole server)",
    )
    @app_commands.autocomplete(command=slash.command_autocomplete)
    async def disablecommand(self, ctx: commands.Context, command: str, channel: discord.TextChannel | None = None):
        command = await resolve_command_name(self.bot, ctx, command)
        if not slash.resolve(self.bot, command):
            return await embeds.warn(ctx, f"The command **{command}** does not exist in the bot")
        if is_access_command(command):
            return await embeds.warn(ctx, "You are not allowed to disable the **/access** commands")

        guild_id = str(ctx.guild.id)
        if channel is None:
            if await self.bot.guildsdb.disable_command_global(guild_id, command):
                return await embeds.success(ctx, f"successfully **disabled** the command **{command}** in this server")
            return await embeds.warn(ctx, f"The command **{command}** is already **disabled** in this server")

        if await self.bot.guildsdb.disable_command_channel(guild_id, str(channel.id), command):
            return await embeds.success(
                ctx, f"successfully **disabled** the command **{command}** in {channel.mention}"
            )
        return await embeds.warn(ctx, f"The command **{command}** is already **disabled** in {channel.mention}")

    @hybrid.command(
        name="disabledcommands",
        description="View a list of disabled commands",
        syntax="{prefix}disabledcommands",
        example="{prefix}disabledcommands",
        permission="administrator",
        bot="none",
    )
    async def disabledcommands(self, ctx: commands.Context):
        disabled = await self.bot.guildsdb.get_disabled_commands(str(ctx.guild.id))

        items = [(cmd, "whole server") for cmd in disabled.get("global") or []]
        for channel_id, names in (disabled.get("channels") or {}).items():
            channel = ctx.guild.get_channel(int(channel_id))
            if channel:
                items.extend((cmd, channel.mention) for cmd in names)

        def format_disabled(idx: int, item: tuple) -> str:
            cmd, scope = item
            return f"{idx}. **{cmd}** - {scope}"

        return await embeds.list_paginated(
            ctx=ctx,
            items=items,
            title="Disabled Commands",
            formatter=format_disabled,
            empty_message="This server doesn't have any **disabled commands**",
        )


async def setup(bot: commands.Bot):
    cog = DisableCommand(bot)
    slash.mount(bot, cog, "access command", {"disablecommand": "disable", "disabledcommands": "list"})
    await bot.add_cog(cog)
