import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils import modules, slash
from utils.setup import hybrid


class DisableModule(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def resolve_module(self, module_input: str):
        """Return (module_name, error_message); exactly one of the two is set."""
        module = modules.resolve(self.bot, module_input)
        if not module:
            return None, (
                f"The module **{module_input}** does not exist in the bot, "
                "run `/help (command)` to see the module a command belongs to"
            )
        if modules.is_protected(self.bot, module):
            return None, f"You are not allowed to disable the **{module}** module, it holds the commands that undo this"
        return module, None

    @hybrid.command(
        name="disablemodule",
        description="Disable a module in a channel or the whole server",
        syntax="{prefix}disablemodule (module) [channel]",
        example="{prefix}disablemodule economy #general",
        permission="administrator",
        bot="none",
    )
    @app_commands.describe(
        module="The module to turn off",
        channel="Only turn it off here (leave empty for the whole server)",
    )
    @app_commands.autocomplete(module=slash.module_autocomplete)
    async def disablemodule(self, ctx: commands.Context, module: str, channel: discord.TextChannel | None = None):
        module, error = self.resolve_module(module)
        if error:
            return await embeds.warn(ctx, error)

        guild_id = str(ctx.guild.id)
        total = len(modules.commands_in(self.bot, module))
        if channel is None:
            if await self.bot.guildsdb.disable_module_global(guild_id, module):
                return await embeds.success(
                    ctx, f"successfully **disabled** the module **{module}** ({total} commands) in this server"
                )
            return await embeds.warn(ctx, f"The module **{module}** is already **disabled** in this server")

        if await self.bot.guildsdb.disable_module_channel(guild_id, str(channel.id), module):
            return await embeds.success(
                ctx, f"successfully **disabled** the module **{module}** ({total} commands) in {channel.mention}"
            )
        return await embeds.warn(ctx, f"The module **{module}** is already **disabled** in {channel.mention}")

    @hybrid.command(
        name="disabledmodules",
        description="View a list of disabled modules",
        syntax="{prefix}disabledmodules",
        example="{prefix}disabledmodules",
        permission="administrator",
        bot="none",
    )
    async def disabledmodules(self, ctx: commands.Context):
        disabled = await self.bot.guildsdb.get_disabled_modules(str(ctx.guild.id))

        items = [(module, "whole server") for module in disabled.get("global") or []]
        for channel_id, names in (disabled.get("channels") or {}).items():
            channel = ctx.guild.get_channel(int(channel_id))
            if channel:
                items.extend((module, channel.mention) for module in names)

        def format_disabled(idx: int, item: tuple) -> str:
            module, scope = item
            return f"{idx}. **{module}** - {scope}"

        return await embeds.list_paginated(
            ctx=ctx,
            items=items,
            title="Disabled Modules",
            formatter=format_disabled,
            empty_message="This server doesn't have any **disabled modules**",
        )


async def setup(bot: commands.Bot):
    cog = DisableModule(bot)
    slash.mount(bot, cog, "access module", {"disablemodule": "disable", "disabledmodules": "list"})
    await bot.add_cog(cog)
