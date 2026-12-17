import re

import discord
import embeds.embed as embeds
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


class StickyMessage(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def parse_flags(self, message: str) -> dict:
        """Parse flags from message string."""
        flags = {"mention": False, "reply": False, "role": None, "ignore": None, "message": message}

        text = message

        # Check for --mention (allow pings)
        if "--mention" in text:
            flags["mention"] = True
            text = text.replace("--mention", "").strip()

        # Check for --reply
        if "--reply" in text:
            flags["reply"] = True
            text = text.replace("--reply", "").strip()

        # Check for --role (captures role mention/id/name)
        role_match = re.search(r"--role\s+(\S+)", text)
        if role_match:
            flags["role"] = role_match.group(1)
            text = re.sub(r"--role\s+\S+", "", text).strip()

        # Check for --ignore (captures role mention/id/name)
        ignore_match = re.search(r"--ignore\s+(\S+)", text)
        if ignore_match:
            flags["ignore"] = ignore_match.group(1)
            text = re.sub(r"--ignore\s+\S+", "", text).strip()

        flags["message"] = text
        return flags

    @hybrid.group(
        name="stickymessage",
        aliases=["sm"],
        description="Manage sticky messages in channels",
        syntax="{prefix}stickymessage (subcommand)",
        example="{prefix}stickymessage add #general Welcome!",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
    )
    async def stickymessage(self, ctx: commands.Context):
        return await ctx.invoke(self.stickymessage_list)

    @stickymessage.command(
        name="add",
        description="Add a sticky message to a channel",
        syntax="{prefix}stickymessage add (channel) (message) (para)",
        example="{prefix}stickymessage add #general Welcome to the server! --mention",
        permission="manage_guild",
        bot="none",
    )
    async def stickymessage_add(self, ctx: commands.Context, channel: discord.TextChannel, *, message: str = None):
        if not message:
            return await ctx.invoke(self.bot.get_command("help"), command="stickymessage add")

        # Find the channel
        result = await self.bot.find.textchannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        channel = result.result

        if len(message) > 2000:
            return await embeds.warn(ctx, "Message must be **2000 characters or less**")

        # Check if channel already has a sticky
        existing = await self.bot.guildsdb.get_sticky(str(ctx.guild.id), channel.id)
        if existing:
            return await embeds.warn(ctx, f"{channel.mention} **already has a sticky message**. Remove it first")

        stickies = await self.bot.guildsdb.get_stickies(str(ctx.guild.id))
        if len(stickies) >= 25:
            return await embeds.warn(ctx, "You have reached the **maximum** of **25 sticky messages**")

        # Store raw message (flags are parsed at send time by the sticky handler)
        await self.bot.guildsdb.set_sticky(str(ctx.guild.id), channel.id, message)

        return await embeds.success(ctx, f"Added sticky message to {channel.mention}")

    @stickymessage.command(
        name="remove",
        description="Remove a sticky message from a channel",
        syntax="{prefix}stickymessage remove (channel)",
        example="{prefix}stickymessage remove #general",
        permission="manage_guild",
        bot="none",
    )
    async def stickymessage_remove(self, ctx: commands.Context, channel: discord.TextChannel):
        # Find the channel
        result = await self.bot.find.textchannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        channel = result.result

        existing = await self.bot.guildsdb.get_sticky(str(ctx.guild.id), channel.id)
        if not existing:
            return await embeds.warn(ctx, f"{channel.mention} **doesn't have a sticky message**")

        # Try to delete the last sticky message
        if existing.get("last_message_id"):
            try:
                msg = await channel.fetch_message(existing["last_message_id"])
                await msg.delete()
            except (discord.NotFound, discord.HTTPException):
                pass

        await self.bot.guildsdb.remove_sticky(str(ctx.guild.id), channel.id)

        return await embeds.success(ctx, f"Removed sticky message from {channel.mention}")

    @stickymessage.command(
        name="list",
        description="List all sticky messages",
        syntax="{prefix}stickymessage list",
        example="{prefix}stickymessage list",
        permission="manage_guild",
        bot="none",
    )
    async def stickymessage_list(self, ctx: commands.Context):
        stickies = await self.bot.guildsdb.get_stickies(str(ctx.guild.id))

        # Filter out deleted channels and clean up stale entries
        valid_items = []
        for sm in stickies:
            channel = ctx.guild.get_channel(sm["channel_id"])
            if channel:
                valid_items.append((sm, channel))
            else:
                await self.bot.guildsdb.remove_sticky(str(ctx.guild.id), sm["channel_id"])

        def format_sticky(idx: int, item: tuple) -> str:
            sm, channel = item
            return f"{idx}. {channel.mention}"

        return await embeds.list_paginated(
            ctx=ctx,
            items=valid_items,
            title=f"Sticky Messages in {ctx.guild.name}",
            formatter=format_sticky,
            empty_message="This server doesn't have any **sticky messages** set",
        )

    @stickymessage.command(
        name="view",
        description="View a sticky message configuration",
        syntax="{prefix}stickymessage view (channel)",
        example="{prefix}stickymessage view #general",
        permission="manage_guild",
        bot="none",
    )
    async def stickymessage_view(self, ctx: commands.Context, channel: discord.TextChannel):
        # Find the channel
        result = await self.bot.find.textchannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        channel = result.result

        existing = await self.bot.guildsdb.get_sticky(str(ctx.guild.id), channel.id)
        if not existing:
            return await embeds.warn(ctx, f"{channel.mention} **doesn't have a sticky message**")

        message = existing["message"]

        # If it's plain text, just send it
        if not message.startswith("{embed}") and not message.startswith("{container}"):
            return await ctx.send(message)

        # Parse and send the actual message/embed
        try:
            first, second, content, _ = self.bot.embedparser.parse(message, ctx)
        except Exception:
            return await ctx.send(message)

        if isinstance(first, discord.ui.LayoutView):
            await ctx.send(view=first)
        elif isinstance(first, discord.Embed):
            if second:
                await ctx.send(content=content, embed=first, view=second)
            else:
                await ctx.send(content=content, embed=first)
        else:
            await ctx.send(message)

    @stickymessage.command(
        name="reset",
        description="Remove all sticky messages",
        syntax="{prefix}stickymessage reset",
        example="{prefix}stickymessage reset",
        permission="manage_guild",
        bot="none",
    )
    async def stickymessage_reset(self, ctx: commands.Context):
        stickies = await self.bot.guildsdb.get_stickies(str(ctx.guild.id))

        if not stickies:
            return await embeds.warn(ctx, "This server **doesn't have any sticky messages** to reset")

        count = len(stickies)

        confirmed, message = await embeds.confirm(ctx, f"sticky message ({count})")
        if not confirmed:
            return

        # Try to delete all last sticky messages
        for sm in stickies:
            if sm.get("last_message_id"):
                try:
                    channel = ctx.guild.get_channel(sm["channel_id"])
                    if channel:
                        msg = await channel.fetch_message(sm["last_message_id"])
                        await msg.delete()
                except (discord.NotFound, discord.HTTPException):
                    pass

        # Remove all stickies for this guild
        for sm in stickies:
            await self.bot.guildsdb.remove_sticky(str(ctx.guild.id), sm["channel_id"])

        return await embeds.success(ctx, f"Cleared **{count}** sticky message(s)", message=message)


async def setup(bot: commands.Bot):
    cog = StickyMessage(bot)
    slash.mount(bot, cog, "setup", {"stickymessage": "stickymessage"})
    await bot.add_cog(cog)
