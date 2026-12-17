"""Shared reaction-board logic for starboard and clownboard."""

from __future__ import annotations

import asyncio
import logging
import random
from typing import Any

import discord
import embeds.embed as embeds
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view


class BoardEvents(commands.Cog):
    """Base cog for starboard / clownboard reaction handling.

    Subclasses set:
      board_label, log_name, message_id_key,
      get_channel / get_threshold / get_emoji /
      get_board_message / add_board_message / remove_board_message
    """

    board_label: str = "board"
    log_name: str = "bloob.board"
    message_id_key: str = "board_message_id"

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.locks: dict[int, asyncio.Lock] = {}
        self.log = logging.getLogger(self.log_name)

    async def get_channel(self, guild_id: str) -> Any: ...
    async def get_threshold(self, guild_id: str) -> int: ...
    async def get_emoji(self, guild_id: str) -> str: ...
    async def get_board_message(self, guild_id: str, message_id: int) -> Any: ...
    async def add_board_message(self, guild_id: str, message_id: int, board_message_id: int, count: int) -> Any: ...
    async def remove_board_message(self, guild_id: str, message_id: int) -> Any: ...
    def _is_restricted_source(self, source_channel: discord.TextChannel, board_channel: discord.TextChannel) -> bool:
        """Check if source channel is more restricted than the board channel."""
        guild = source_channel.guild
        everyone = guild.default_role

        # If board channel is visible to @everyone but source channel is hidden from @everyone
        board_everyone = board_channel.permissions_for(everyone).view_channel
        source_everyone = source_channel.permissions_for(everyone).view_channel
        if board_everyone and not source_everyone:
            return True

        return False

    async def is_ignored(self, guild: discord.Guild, channel: discord.TextChannel, message: discord.Message) -> bool:
        return False

    def cleanup_old_locks(self):
        self.locks = {msg_id: lock for msg_id, lock in self.locks.items() if lock.locked()}

    async def create_board_embed(
        self, message: discord.Message, reaction_count: int, emoji: str
    ) -> tuple[str, discord.Embed]:
        embed_color = await embeds.getcolor_for_guild(self.bot, message.guild.id)

        content_text = message.content or ""
        if content_text.strip().startswith("http") and len(content_text.strip().split()) == 1:
            content_text = ""

        embed = discord.Embed(
            color=embed_color,
            description=content_text,
            timestamp=message.created_at,
        )
        embed.set_author(
            name=message.author.name,
            icon_url=message.author.display_avatar.url,
        )
        embed.add_field(
            name=f"**#{message.channel.name}**",
            value=f"[Jump to message]({message.jump_url})",
            inline=True,
        )

        if message.attachments:
            attachment = message.attachments[0]
            if attachment.content_type and (
                attachment.content_type.startswith("image/") or attachment.content_type.startswith("video/")
            ):
                embed.set_image(url=attachment.url)
        elif message.stickers:
            embed.set_thumbnail(url=message.stickers[0].url)
        elif message.embeds:
            for msg_embed in message.embeds:
                if msg_embed.thumbnail and msg_embed.thumbnail.url:
                    embed.set_thumbnail(url=msg_embed.thumbnail.url)
                    break
                if msg_embed.image and msg_embed.image.url:
                    embed.set_thumbnail(url=msg_embed.image.url)
                    break

        return f"{emoji} **#{reaction_count}**", embed

    async def handle_board_update(self, payload: discord.RawReactionActionEvent, is_add: bool):
        lock = self.locks.setdefault(payload.message_id, asyncio.Lock())

        async with lock:
            try:
                await self._process_reaction(payload)
            except Exception as e:
                self.log.error(f"[{self.board_label.upper()}] Error handling reaction: {e}")

        if random.randint(1, 100) == 1:
            self.cleanup_old_locks()

    async def _process_reaction(self, payload: discord.RawReactionActionEvent):
        guild = self.bot.get_guild(payload.guild_id)
        if not guild:
            return

        guild_id = str(guild.id)
        board_channel_id = await self.get_channel(guild_id)
        if not board_channel_id:
            return

        threshold = await self.get_threshold(guild_id)
        board_emoji = await self.get_emoji(guild_id)

        if str(payload.emoji) != board_emoji:
            return

        channel = guild.get_channel(payload.channel_id)
        if not channel or not isinstance(channel, discord.TextChannel):
            return

        if channel.id == int(board_channel_id):
            return

        try:
            message = await channel.fetch_message(payload.message_id)
        except (discord.NotFound, discord.Forbidden):
            # If source message was deleted, remove board message if it exists
            board_data = await self.get_board_message(guild_id, payload.message_id)
            if board_data:
                board_channel = guild.get_channel(int(board_channel_id))
                if board_channel and isinstance(board_channel, discord.TextChannel):
                    try:
                        board_msg = await board_channel.fetch_message(board_data[self.message_id_key])
                        await board_msg.delete()
                    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                        pass
                await self.remove_board_message(guild_id, payload.message_id)
            return

        if message.author.bot:
            return

        if await self.is_ignored(guild, channel, message):
            return

        reaction_count = 0
        for reaction in message.reactions:
            if str(reaction.emoji) == board_emoji:
                reaction_count = reaction.count
                break

        board_channel = guild.get_channel(int(board_channel_id))
        if not board_channel or not isinstance(board_channel, discord.TextChannel):
            return

        board_data = await self.get_board_message(guild_id, message.id)

        if reaction_count >= threshold:
            if self._is_restricted_source(channel, board_channel):
                return

            content, embed = await self.create_board_embed(message, reaction_count, board_emoji)
            accent = embed.colour.value if embed.colour else None
            view = layout_view(discord.ui.TextDisplay(content), *embed_items(embed), accent=accent)

            if board_data:
                try:
                    board_msg = await board_channel.fetch_message(board_data[self.message_id_key])
                    await board_msg.edit(content=None, embed=None, view=view, allowed_mentions=ALLOWED_MENTIONS)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    await self.remove_board_message(guild_id, message.id)
                    board_msg = await board_channel.send(view=view, allowed_mentions=ALLOWED_MENTIONS)
                    await self.add_board_message(guild_id, message.id, board_msg.id, reaction_count)
            else:
                board_msg = await board_channel.send(view=view, allowed_mentions=ALLOWED_MENTIONS)
                await self.add_board_message(guild_id, message.id, board_msg.id, reaction_count)

        elif board_data:
            # Below threshold: remove the board copy rather than retaining it
            try:
                board_msg = await board_channel.fetch_message(board_data[self.message_id_key])
                await board_msg.delete()
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass
            await self.remove_board_message(guild_id, message.id)
