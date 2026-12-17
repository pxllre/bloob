import discord
import embeds.embed as embeds
from commands.security.disablecommand import resolve_command_name
from discord import app_commands
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


class EnableCommand(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="enablecommand",
        description="Enable a disabled command in a channel or the whole server",
        syntax="{prefix}enablecommand (command) [channel]",
        example="{prefix}enablecommand avatar #general",
        permission="administrator",
        bot="none",
    )
    @app_commands.describe(
        command="The command to turn back on",
        channel="Only turn it back on here (leave empty for everywhere)",
    )
    @app_commands.autocomplete(command=slash.command_autocomplete)
    async def enablecommand(self, ctx: commands.Context, command: str, channel: discord.TextChannel | None = None):
        command = await resolve_command_name(self.bot, ctx, command)
        if not slash.resolve(self.bot, command):
            return await embeds.warn(ctx, f"The command **{command}** does not exist in the bot")

        guild_id = str(ctx.guild.id)
        if channel is not None:
            if await self.bot.guildsdb.enable_command_channel(guild_id, str(channel.id), command):
                return await embeds.success(
                    ctx, f"successfully **enabled** the command **{command}** in {channel.mention}"
                )
            return await embeds.warn(
                ctx, f"The command **{command}** is not currently **disabled** in {channel.mention}"
            )

        # No channel: turn it back on everywhere it was turned off.
        disabled = await self.bot.guildsdb.get_disabled_commands(guild_id)
        globally_disabled = command in (disabled.get("global") or [])
        channel_disabled = [
            channel_id for channel_id, names in (disabled.get("channels") or {}).items() if command in names
        ]
        if not globally_disabled and not channel_disabled:
            return await embeds.warn(
                ctx, f"The command **{command}** is not currently **disabled** anywhere in this server"
            )

        if globally_disabled:
            await self.bot.guildsdb.enable_command_global(guild_id, command)
        for channel_id in channel_disabled:
            await self.bot.guildsdb.enable_command_channel(guild_id, channel_id, command)

        where = []
        if globally_disabled:
            where.append("in this server")
        if channel_disabled:
            where.append(f"in {len(channel_disabled)} channel(s)")
        return await embeds.success(ctx, f"successfully **enabled** the command **{command}** {' and '.join(where)}")


async def setup(bot: commands.Bot):
    cog = EnableCommand(bot)
    slash.mount(bot, cog, "access command", {"enablecommand": "enable"})
    await bot.add_cog(cog)
