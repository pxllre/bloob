import logging

import discord
from discord.ext import commands

log = logging.getLogger("bloob.imgonly")

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")
VIDEO_EXTENSIONS = (".mp4", ".mov", ".avi", ".webm", ".mkv", ".flv", ".wmv", ".m4v")
MEDIA_EXTENSIONS = IMAGE_EXTENSIONS + VIDEO_EXTENSIONS


class ImageOnlyEvents(commands.Cog):
    """Handles image-only channel enforcement."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """Auto-delete messages without images or videos in image-only channels."""
        if not message.guild or message.author.bot:
            return

        guild_id = str(message.guild.id)

        async def load_channels() -> set[int]:
            rows = await self.bot.guildsdb.get_imgonly_channels(guild_id)
            return {int(row["channel_id"]) for row in rows}

        channels = await self.bot.event_cache.imgonly_channels(guild_id, load_channels)
        if message.channel.id not in channels:
            return

        has_media = False

        if message.attachments:
            for attachment in message.attachments:
                if attachment.content_type and (
                    attachment.content_type.startswith("image/") or attachment.content_type.startswith("video/")
                ):
                    has_media = True
                    break
                if attachment.filename.lower().endswith(MEDIA_EXTENSIONS):
                    has_media = True
                    break

        if not has_media and message.embeds:
            for embed in message.embeds:
                if embed.image or embed.thumbnail or embed.video:
                    has_media = True
                    break

        if not has_media and message.stickers:
            has_media = True

        if not has_media:
            try:
                await message.delete()
                log.debug(
                    "[IMGONLY] Deleted text-only message from %s in %s",
                    message.author,
                    message.channel.name,
                )
            except discord.HTTPException as e:
                log.error("[IMGONLY] Failed to delete message: %s", e)


async def setup(bot: commands.Bot):
    await bot.add_cog(ImageOnlyEvents(bot))
