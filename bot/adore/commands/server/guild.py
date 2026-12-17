import re

import aiohttp
import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from handlers.permission import bot_missing
from utils import slash
from utils.setup import hybrid


class Guild(commands.Cog):
    """Server appearance management commands"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def is_valid_url(self, url: str) -> bool:
        """Check if URL is a valid image URL"""
        pattern = r"^https?://.*\.(png|jpg|jpeg|gif|webp)(\?.*)?$"
        return bool(re.match(pattern, url, re.IGNORECASE))

    def _image_from_message(self, message: discord.Message) -> str | None:
        """Extract an image or GIF URL from attachments, embeds, or stickers."""
        if message.attachments:
            attachment = message.attachments[0]
            if attachment.content_type and attachment.content_type.startswith("image/"):
                return attachment.url
            if any(attachment.filename.lower().endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".gif", ".webp")):
                return attachment.url

        for embed in message.embeds:
            if embed.image and embed.image.url:
                url = embed.image.url
                if not any(token in url.lower() for token in (".mp4", ".webm", "video")):
                    return url
            if embed.thumbnail and embed.thumbnail.url:
                url = embed.thumbnail.url
                if not any(token in url.lower() for token in (".mp4", ".webm", "video")):
                    return url

        if message.stickers:
            sticker = message.stickers[0]
            if sticker.format in (
                discord.StickerFormatType.png,
                discord.StickerFormatType.apng,
                discord.StickerFormatType.gif,
            ):
                return sticker.url

        return None

    async def get_image_url(
        self,
        ctx: commands.Context,
        url: str = None,
        image: discord.Attachment | None = None,
    ) -> str | None:
        """Get image URL from argument, slash attachment, message attachments, or replied message."""
        if url:
            return url.strip()

        if image is not None:
            if (image.content_type or "").startswith("image/") or image.filename.lower().endswith(
                (".png", ".jpg", ".jpeg", ".gif", ".webp")
            ):
                return image.url
            return None

        if ctx.message:
            found = self._image_from_message(ctx.message)
            if found:
                return found

            if ctx.message.reference:
                try:
                    replied = await ctx.channel.fetch_message(ctx.message.reference.message_id)
                    return self._image_from_message(replied)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    pass

        return None

    async def fetch_image_bytes(self, url: str) -> bytes | None:
        """Fetch image from URL and return as bytes"""
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url) as resp:
                    if resp.status != 200:
                        return None

                    content_type = resp.headers.get("Content-Type", "image/png")
                    if not content_type.startswith("image/"):
                        return None

                    return await resp.read()
        except Exception:
            return None

    @hybrid.command(
        name="seticon",
        description="Set a new server icon",
        syntax="{prefix}seticon (url)",
        example="{prefix}seticon https://example.com/icon.png",
        permission="manage_guild",
        bot="manage_guild",
    )
    @app_commands.describe(
        url="The image URL for the new server icon", image="Upload an image file for the server icon"
    )
    @commands.cooldown(1, 60, commands.BucketType.guild)
    async def seticon(self, ctx: commands.Context, url: str | None = None, image: discord.Attachment | None = None):
        """Change the server's icon"""

        image_url = await self.get_image_url(ctx, url, image)

        async with ctx.typing():
            if not image_url:
                # Remove icon
                try:
                    await ctx.guild.edit(icon=None, reason=f"Icon removed by {ctx.author} ({ctx.author.id})")
                    return await embeds.success(ctx, "Server **icon has been removed** successfully")
                except discord.Forbidden:
                    return await embeds.warn(ctx, bot_missing(ctx))
                except discord.HTTPException as e:
                    return await embeds.warn(ctx, f"Failed to remove icon: **{str(e)}**")

            if url and not self.is_valid_url(image_url):
                return await embeds.warn(ctx, "Please provide a **valid image URL** for the icon")

            image_bytes = await self.fetch_image_bytes(image_url)
            if not image_bytes:
                return await embeds.warn(ctx, "Failed to fetch image, provide a **valid URL**")

            try:
                await ctx.guild.edit(icon=image_bytes, reason=f"Icon changed by {ctx.author} ({ctx.author.id})")
                return await embeds.success(ctx, f"Set **server icon** to [`Image`]({image_url})")
            except discord.Forbidden:
                return await embeds.warn(ctx, bot_missing(ctx))
            except discord.HTTPException as e:
                return await embeds.warn(ctx, f"Failed to set icon: **{str(e)}**")

    @hybrid.command(
        name="setbanner",
        description="Set a new server banner",
        syntax="{prefix}setbanner (url)",
        example="{prefix}setbanner https://example.com/banner.png",
        permission="manage_guild",
        bot="manage_guild",
    )
    @app_commands.describe(
        url="The image URL for the new server banner", image="Upload an image file for the server banner"
    )
    @commands.cooldown(1, 60, commands.BucketType.guild)
    async def setbanner(self, ctx: commands.Context, url: str | None = None, image: discord.Attachment | None = None):
        """Change the server's banner"""

        if "BANNER" not in ctx.guild.features:
            return await embeds.warn(ctx, "This server doesn't have **banner** unlocked (requires boost level 2)")

        image_url = await self.get_image_url(ctx, url, image)

        async with ctx.typing():
            if not image_url:
                # Remove banner
                try:
                    await ctx.guild.edit(banner=None, reason=f"Banner removed by {ctx.author} ({ctx.author.id})")
                    return await embeds.success(ctx, "Server **banner has been removed** successfully")
                except discord.Forbidden:
                    return await embeds.warn(ctx, bot_missing(ctx))
                except discord.HTTPException as e:
                    return await embeds.warn(ctx, f"Failed to remove banner: **{str(e)}**")

            if url and not self.is_valid_url(image_url):
                return await embeds.warn(ctx, "Please provide a **valid image URL** for the banner")

            image_bytes = await self.fetch_image_bytes(image_url)
            if not image_bytes:
                return await embeds.warn(ctx, "Failed to fetch image, provide a **valid URL**")

            try:
                await ctx.guild.edit(banner=image_bytes, reason=f"Banner changed by {ctx.author} ({ctx.author.id})")
                return await embeds.success(ctx, f"Set **server banner** to [`Image`]({image_url})")
            except discord.Forbidden:
                return await embeds.warn(ctx, bot_missing(ctx))
            except discord.HTTPException as e:
                return await embeds.warn(ctx, f"Failed to set banner: **{str(e)}**")

    @hybrid.command(
        name="setsplash",
        description="Set a new server splash background",
        syntax="{prefix}setsplash (url)",
        example="{prefix}setsplash https://example.com/splash.png",
        permission="manage_guild",
        bot="manage_guild",
    )
    @app_commands.describe(
        url="The image URL for the new server splash", image="Upload an image file for the server splash"
    )
    @commands.cooldown(1, 60, commands.BucketType.guild)
    async def setsplash(self, ctx: commands.Context, url: str | None = None, image: discord.Attachment | None = None):
        """Change the server's invite splash"""

        if "INVITE_SPLASH" not in ctx.guild.features:
            return await embeds.warn(
                ctx, "This server doesn't have **invite splash** unlocked (requires boost level 1)"
            )

        image_url = await self.get_image_url(ctx, url, image)

        async with ctx.typing():
            if not image_url:
                # Remove splash
                try:
                    await ctx.guild.edit(splash=None, reason=f"Splash removed by {ctx.author} ({ctx.author.id})")
                    return await embeds.success(ctx, "Server **splash has been removed** successfully")
                except discord.Forbidden:
                    return await embeds.warn(ctx, bot_missing(ctx))
                except discord.HTTPException as e:
                    return await embeds.warn(ctx, f"Failed to remove splash: **{str(e)}**")

            if url and not self.is_valid_url(image_url):
                return await embeds.warn(ctx, "Please provide a **valid image URL** for the splash")

            image_bytes = await self.fetch_image_bytes(image_url)
            if not image_bytes:
                return await embeds.warn(ctx, "Failed to fetch image, provide a **valid URL**")

            try:
                await ctx.guild.edit(splash=image_bytes, reason=f"Splash changed by {ctx.author} ({ctx.author.id})")
                return await embeds.success(ctx, f"Set **server splash** to [`Image`]({image_url})")
            except discord.Forbidden:
                return await embeds.warn(ctx, bot_missing(ctx))
            except discord.HTTPException as e:
                return await embeds.warn(ctx, f"Failed to set splash: **{str(e)}**")


async def setup(bot: commands.Bot):
    cog = Guild(bot)
    slash.mount(bot, cog, "setup", {"seticon": "icon", "setbanner": "banner", "setsplash": "splash"})
    await bot.add_cog(cog)
