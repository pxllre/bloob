import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils import modules, slash
from utils.setup import hybrid


class EnableModule(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="enablemodule",
        description="Enable a disabled module in a channel or the whole server",
        syntax="{prefix}enablemodule (module) [channel]",
        example="{prefix}enablemodule economy #general",
        permission="administrator",
        bot="none",
    )
    @app_commands.describe(
        module="The module to turn back on",
        channel="Only turn it back on here (leave empty for everywhere)",
    )
    @app_commands.autocomplete(module=slash.module_autocomplete)
    async def enablemodule(self, ctx: commands.Context, module: str, channel: discord.TextChannel | None = None):
        resolved = modules.resolve(self.bot, module)
        if not resolved:
            return await embeds.warn(
                ctx,
                f"The module **{module}** does not exist in the bot, run `/access module list` to see the **disabled modules**",
            )
        module = resolved

        guild_id = str(ctx.guild.id)
        if channel is not None:
            if await self.bot.guildsdb.enable_module_channel(guild_id, str(channel.id), module):
                return await embeds.success(
                    ctx, f"successfully **enabled** the module **{module}** in {channel.mention}"
                )
            return await embeds.warn(ctx, f"The module **{module}** is not currently **disabled** in {channel.mention}")

        # No channel: turn it back on everywhere it was turned off.
        disabled = await self.bot.guildsdb.get_disabled_modules(guild_id)
        globally_disabled = module in (disabled.get("global") or [])
        channel_disabled = [
            channel_id for channel_id, names in (disabled.get("channels") or {}).items() if module in names
        ]
        if not globally_disabled and not channel_disabled:
            return await embeds.warn(
                ctx, f"The module **{module}** is not currently **disabled** anywhere in this server"
            )

        if globally_disabled:
            await self.bot.guildsdb.enable_module_global(guild_id, module)
        for channel_id in channel_disabled:
            await self.bot.guildsdb.enable_module_channel(guild_id, channel_id, module)

        where = []
        if globally_disabled:
            where.append("in this server")
        if channel_disabled:
            where.append(f"in {len(channel_disabled)} channel(s)")
        return await embeds.success(ctx, f"successfully **enabled** the module **{module}** {' and '.join(where)}")


async def setup(bot: commands.Bot):
    cog = EnableModule(bot)
    slash.mount(bot, cog, "access module", {"enablemodule": "enable"})
    await bot.add_cog(cog)
