"""Shared helpers for starboard / clownboard command cogs."""

from __future__ import annotations

import re

import discord
import embeds.embed as embeds
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from handlers.permission import bot_missing


class BoardCommandsMixin:
    """Mixin providing shared board admin command logic.

    Subclasses must set: board_label (str, capitalized for display).
    And implement get/set channel, threshold, emoji methods.
    """

    board_label: str
    bot: commands.Bot

    async def get_board_channel(self, guild_id: str): ...
    async def set_board_channel(self, guild_id: str, channel_id): ...
    async def get_board_threshold(self, guild_id: str): ...
    async def set_board_threshold(self, guild_id: str, threshold: int): ...
    async def get_board_emoji(self, guild_id: str): ...
    async def set_board_emoji(self, guild_id: str, emoji: str): ...

    async def board_channel_cmd(self, ctx: commands.Context, channel: str = None):
        label = self.board_label
        guild_id = str(ctx.guild.id)

        if not channel:
            channel_id = await self.get_board_channel(guild_id)
            if not channel_id:
                return await embeds.warn(
                    ctx,
                    f"{label} is not configured. Use `{label.lower()} channel #channel` to set it up",
                )

            channel_obj = ctx.guild.get_channel(int(channel_id))
            if not channel_obj:
                await self.set_board_channel(guild_id, None)
                return await embeds.warn(
                    ctx,
                    f"The {label.lower()} channel was **deleted**. {label} has been **disabled**",
                )

            return await embeds.success(ctx, f"{label} channel is set to {channel_obj.mention}")

        if channel.lower() == "remove":
            channel_id = await self.get_board_channel(guild_id)
            if not channel_id:
                return await embeds.warn(ctx, f"{label} is **not currently enabled**")

            await self.set_board_channel(guild_id, None)
            return await embeds.success(ctx, f"{label} has been **disabled**")

        result = await self.bot.find.textchannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        board_channel = result.result
        bot_member = ctx.guild.me
        perms = board_channel.permissions_for(bot_member)
        if not perms.send_messages or not perms.embed_links:
            return await embeds.warn(
                ctx,
                bot_missing(ctx, "send_messages", "embed_links", channel=board_channel),
            )

        await self.set_board_channel(guild_id, board_channel.id)
        return await embeds.success(ctx, f"**{label} enabled!** Set {label.lower()} channel to {board_channel.mention}")

    async def board_threshold_cmd(self, ctx: commands.Context, threshold: int = None):
        label = self.board_label
        guild_id = str(ctx.guild.id)
        lower = label.lower()

        if threshold is None:
            current = await self.get_board_threshold(guild_id)
            return await embeds.info(ctx, f"Current {lower} threshold: **{current}** reactions")

        if threshold < 1 or threshold > 100:
            return await embeds.warn(ctx, "Please provide a **valid number between 1 and 100**")

        channel_id = await self.get_board_channel(guild_id)
        if not channel_id:
            return await embeds.warn(ctx, f"Please set a {lower} channel first using `,{lower} set #channel`")

        success = await self.set_board_threshold(guild_id, threshold)
        if not success:
            return await embeds.warn(ctx, f"Please set a {lower} channel first using `,{lower} set #channel`")

        return await embeds.success(ctx, f"Set {lower} threshold to **{threshold}** reactions")

    async def board_emoji_cmd(self, ctx: commands.Context, emoji: str = None):
        label = self.board_label
        guild_id = str(ctx.guild.id)
        lower = label.lower()

        if not emoji:
            current = await self.get_board_emoji(guild_id)
            return await embeds.info(ctx, f"Current {lower} emoji: {current}")

        if not re.match(r"^<a?:\w+:\d+>$", emoji):
            if len(emoji) > 10 or len(emoji) == 0:
                return await embeds.warn(ctx, "Please provide a valid **emoji**")

        channel_id = await self.get_board_channel(guild_id)
        if not channel_id:
            return await embeds.warn(ctx, f"Please set a **{lower} channel** first using `,{lower} set #channel`")

        success = await self.set_board_emoji(guild_id, emoji)
        if not success:
            return await embeds.warn(ctx, f"Please set a {lower} channel first using `,{lower} set #channel`")

        return await embeds.success(ctx, f"Set {lower} emoji to {emoji}")

    async def board_overview_cmd(self, ctx: commands.Context):
        label = self.board_label
        guild_id = str(ctx.guild.id)
        lower = label.lower()

        channel_id = await self.get_board_channel(guild_id)
        threshold = await self.get_board_threshold(guild_id)
        emoji = await self.get_board_emoji(guild_id)

        if not channel_id:
            return await embeds.warn(
                ctx,
                f"{label} is not configured. Use `{lower} channel #channel` to set it up",
            )

        channel = ctx.guild.get_channel(int(channel_id))
        if not channel:
            await self.set_board_channel(guild_id, None)
            return await embeds.warn(
                ctx,
                f"The {lower} channel was **deleted**. {label} has been **disabled**",
            )

        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(title=f"{label} Settings", color=embed_color)
        embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
        embed.add_field(name="Channel", value=channel.mention, inline=True)
        embed.add_field(name="Threshold", value=f"{threshold} reactions", inline=True)
        embed.add_field(name="Emoji", value=emoji, inline=True)

        accent = embed.colour.value if embed.colour else None
        return await ctx.send(view=layout_view(*embed_items(embed), accent=accent), allowed_mentions=ALLOWED_MENTIONS)
