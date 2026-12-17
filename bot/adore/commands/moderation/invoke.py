from __future__ import annotations

import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from services.moderation import INVOKE_ACTIONS
from utils.setup import hybrid

RESET_KEYWORDS = {"none", "clear", "reset", "default"}

# Keep action as a choice option instead of nested subcommand groups.
ACTION_CHOICES = [app_commands.Choice(name=action, value=action) for action in INVOKE_ACTIONS][:25]


class Invoke(commands.Cog):
    """Customize moderation command responses and DMs."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.group(
        name="invoke",
        description="Customize moderation command responses and DMs",
        syntax="{prefix}invoke (message or dm) (action) [message]",
        example="{prefix}invoke message jail {user.mention} has been jailed for {reason}",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
    )
    async def invoke(self, ctx: commands.Context):
        await ctx.invoke(self.bot.get_command("help"), command="invoke")

    @invoke.command(
        name="message",
        description="Set, view or reset the channel response for a moderation action",
        syntax="{prefix}invoke message (action) [message, view or reset]",
        example="{prefix}invoke message jail {user.mention} has been jailed for {reason}",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(
        action="The moderation action to customize",
        message="The new response, 'view' to preview it or 'reset' for the default",
    )
    @app_commands.choices(action=ACTION_CHOICES)
    async def invoke_message(self, ctx: commands.Context, action: str, *, message: str = None):
        await self._handle(ctx, action, "message", message)

    @invoke.command(
        name="dm",
        description="Set, view or reset the DM sent to the member for a moderation action",
        syntax="{prefix}invoke dm (action) [message, view or reset]",
        example="{prefix}invoke dm ban You have been banned for {reason}",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(
        action="The moderation action to customize",
        message="The new DM, 'view' to preview it or 'reset' for the default",
    )
    @app_commands.choices(action=ACTION_CHOICES)
    async def invoke_dm(self, ctx: commands.Context, action: str, *, message: str = None):
        await self._handle(ctx, action, "dm", message)

    async def _handle(
        self,
        ctx: commands.Context,
        action: str,
        message_type: str,
        message: str | None,
    ):
        action = (action or "").lower()
        if action not in INVOKE_ACTIONS:
            return await embeds.warn(ctx, f"**{action}** is not a moderation action that can be customized")

        if not message:
            return await ctx.invoke(self.bot.get_command("help"), command=f"invoke {message_type}")

        if message.lower() == "view":
            content = await self.bot.guildsdb.get_invoke(str(ctx.guild.id), action, message_type)
            if not content:
                kind = "`dm`" if message_type == "dm" else "`message`"
                return await embeds.warn(
                    ctx,
                    f"No custom **{action}** {kind} is set",
                )

            await self.bot.moderation.send_invoke_content(
                ctx.channel,
                content,
                ctx.guild,
                ctx.author,
                ctx.author,
                reason="Example reason",
                duration="1h",
                action=action,
                invite_url="https://discord.gg/cupi",
            )
            if ctx.interaction is not None and not ctx.interaction.response.is_done():
                await ctx.send(view=embeds.interaction_card("Preview sent above.", level="success"), ephemeral=True)
            return

        if message.lower() in RESET_KEYWORDS:
            removed = await self.bot.guildsdb.remove_invoke(str(ctx.guild.id), action, message_type)
            kind = "`dm`" if message_type == "dm" else "`message`"
            if not removed:
                return await embeds.warn(
                    ctx,
                    f"No custom **{action}** {kind} is set",
                )
            return await embeds.success(
                ctx,
                f"Reset the **{action}** {kind} to default",
            )

        await self.bot.guildsdb.set_invoke(str(ctx.guild.id), action, message_type, message)
        kind = "`dm`" if message_type == "dm" else "`message`"
        return await embeds.success(
            ctx,
            f"Updated the **{action}** {kind}",
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(Invoke(bot))
