import re

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from handlers.embedparser import EmbedCodeError
from handlers.permission import bot_missing
from utils import slash
from utils.setup import hybrid


class CreateEmbed(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

        self.copy_context_menu = app_commands.ContextMenu(
            name="Copy Embed",
            callback=self.copy_context_callback,
        )
        self.copy_context_menu.allowed_installs = app_commands.AppInstallationType(guild=True, user=True)
        self.copy_context_menu.allowed_contexts = app_commands.AppCommandContext(
            guild=True, dm_channel=True, private_channel=True
        )
        self.bot.tree.add_command(self.copy_context_menu)

    async def cog_unload(self):
        self.bot.tree.remove_command(self.copy_context_menu.name, type=self.copy_context_menu.type)

    def embed_code(self, msg: discord.Message, components: list) -> str | None:
        """The bloob code for a message's embed, container or plain content and buttons; None if nothing to copy."""
        if msg.embeds:
            return self.bot.embedparser.toembed(msg.embeds[0], content=msg.content, components=components)

        # Components V2 messages carry a container (type 17) at the top level
        if any(c.get("type") == 17 for c in components):
            return self.bot.embedparser.tocontainer(components)

        # No embed and no container, but there is still something to copy:
        # plain content and/or buttons.
        buttonparts = self.bot.embedparser.buttonparts(components)
        if msg.content or buttonparts:
            code = "{embed}"
            if msg.content:
                code += f"$v{{content: {msg.content}}}"
            return code + "".join(buttonparts)
        return None

    async def copy_context_callback(self, interaction: discord.Interaction, message: discord.Message):
        """Get a message's embed code via right-click Apps > Copy Embed."""
        # The interaction carries the raw message (buttons, Components V2 layout), so nothing
        # needs fetching and it works where bloob isn't in the server.
        resolved = (interaction.data or {}).get("resolved", {}).get("messages", {})
        components = resolved.get(str(message.id), {}).get("components", [])
        code = self.embed_code(message, components)
        if not code:
            return await embeds.interaction_respond(
                interaction, "That message has no embeds or containers", level="warn"
            )
        await interaction.response.send_message(f"```\n{code}\n```", ephemeral=True)

    @hybrid.command(
        name="createembed",
        aliases=["ce"],
        description="Create your own embed or components message",
        syntax="/embed create (code)",
        example="/embed create {embed}$v{title: Hello}$v{description: World}",
        permission="manage_messages",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @app_commands.describe(code="The embed code to create")
    async def createembed(self, ctx: commands.Context, *, code: str = None):
        if not code:
            return await embeds.warn(ctx, "Please provide embed content")

        try:
            out = self.bot.embedparser.build(
                code, ctx, roles_by=ctx.author if isinstance(ctx.author, discord.Member) else None
            )
        except EmbedCodeError as e:
            return await embeds.warn(ctx, str(e))
        except Exception:
            return await embeds.warn(ctx, "Embed code is **invalid**. Please check your syntax")

        view = out.get("view")
        if isinstance(view, discord.ui.LayoutView) and not view.children:
            return await embeds.warn(ctx, "Container is **empty**")
        # Content-only or button-only codes are valid; an empty embed is not (Discord rejects it).
        if not (out.get("content") or out.get("embeds") or view or out.get("poll")):
            return await embeds.warn(ctx, "Embed is **empty**")
        await ctx.send(**out)

    @hybrid.command(
        name="copyembed",
        description="Copy an existing embed's code for creating an embed",
        syntax="/embed copy (message)",
        example="/embed copy 1234567890123456789",
        permission="manage_messages",
        bot="read_message_history",
    )
    @app_commands.describe(message="The message ID or link to copy the embed from")
    async def copyembed(self, ctx: commands.Context, *, message: str = None):
        msg = None

        if not message:
            if ctx.message.reference:
                try:
                    msg = await ctx.channel.fetch_message(ctx.message.reference.message_id)
                except discord.NotFound:
                    return await embeds.warn(ctx, "I was unable to find the **replied message**")
                except discord.Forbidden:
                    return await embeds.warn(
                        ctx,
                        bot_missing(ctx, "read_message_history", channel=ctx.channel),
                    )
            else:
                return await ctx.invoke(self.bot.get_command("help"), command="embed copy")
        else:
            messageinput = message.strip()

            linkmatch = re.match(
                r"https?://(?:ptb\.|canary\.)?discord(?:app)?\.com/channels/(\d+)/(\d+)/(\d+)", messageinput
            )

            if linkmatch:
                channelid = int(linkmatch.group(2))
                messageid = int(linkmatch.group(3))

                channel = self.bot.get_channel(channelid)
                if not channel:
                    return await embeds.warn(ctx, f"I was unable to find a **channel** with the ID: **{channelid}**")

                try:
                    msg = await channel.fetch_message(messageid)
                except discord.NotFound:
                    return await embeds.warn(ctx, f"I was unable to find a **message** with the ID: **{messageid}**")
                except discord.Forbidden:
                    return await embeds.warn(
                        ctx,
                        bot_missing(ctx, "read_message_history", channel=channel),
                    )

            else:
                try:
                    messageid = int(messageinput)
                    msg = await ctx.channel.fetch_message(messageid)
                except ValueError:
                    return await embeds.warn(ctx, "Please **provide a valid** message ID or link")
                except discord.NotFound:
                    return await embeds.warn(ctx, f"I was unable to find a **message** with the ID: **{messageinput}**")

        # Raw payload gives us the buttons and any Components V2 layout, which
        # the cached Message object doesn't expose in a code-friendly shape.
        try:
            rawdata = await self.bot.http.get_message(msg.channel.id, msg.id)
        except discord.HTTPException:
            rawdata = {}
        code = self.embed_code(msg, rawdata.get("components", []))
        if code:
            return await ctx.send(f"```\n{code}\n```")
        return await embeds.warn(ctx, "That message has no embeds or containers")


async def setup(bot: commands.Bot):
    cog = CreateEmbed(bot)
    slash.mount(bot, cog, "embed", {"createembed": "create"})
    slash.mount(bot, cog, "embed", {"copyembed": "copy"}, guild_only=True)
    await bot.add_cog(cog)
