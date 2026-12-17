import asyncio
import ipaddress
import logging
import socket
from collections import Counter
from io import BytesIO
from urllib.parse import urlparse

import aiohttp
import discord
import embeds.embed as embeds
import numpy as np
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from PIL import Image
from sklearn.cluster import KMeans
from utils import slash
from utils.setup import hybrid

log = logging.getLogger(__name__)


class Hex(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def is_safe_ip(self, ip_str: str) -> bool:
        """Check if an IP address string is safe (not private, loopback, link-local, reserved)."""
        try:
            ip = ipaddress.ip_address(ip_str)
            return not (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_reserved
                or ip.is_multicast
                or ip.is_unspecified
            )
        except ValueError:
            return False

    async def is_safe_url(self, url: str) -> bool:
        """Validate URL schemes, reject userinfo, and resolve IPs to block SSRF."""
        if not url:
            return False
        try:
            parsed = urlparse(url)
        except Exception:
            return False

        if parsed.scheme not in ("http", "https"):
            return False
        if parsed.username or parsed.password:
            return False
        hostname = parsed.hostname
        if not hostname:
            return False
        hostname = hostname.lower()
        if hostname in ("localhost", "0.0.0.0") or hostname.endswith(".local") or hostname.endswith(".internal"):
            return False

        # If hostname is an IP literal
        try:
            ip = ipaddress.ip_address(hostname)
            return self.is_safe_ip(str(ip))
        except ValueError:
            pass

        # Resolve hostname via getaddrinfo to block private/loopback IPs and DNS rebinding
        loop = asyncio.get_running_loop()
        try:
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            addrinfo = await loop.run_in_executor(
                None, socket.getaddrinfo, hostname, port, socket.AF_UNSPEC, socket.SOCK_STREAM
            )
            if not addrinfo:
                return False
            for res in addrinfo:
                sockaddr = res[4]
                ip_candidate = sockaddr[0]
                if not self.is_safe_ip(ip_candidate):
                    return False
        except Exception:
            return False

        return True

    async def fetch_image(self, url: str) -> Image.Image:
        if not await self.is_safe_url(url):
            return None
        timeout = aiohttp.ClientTimeout(total=10)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(url, allow_redirects=False) as resp:
                    if resp.status != 200:
                        return None
                    content_type = resp.headers.get("Content-Type", "")
                    if content_type and not content_type.startswith("image/"):
                        return None
                    data = await resp.read()
                    if len(data) > 10 * 1024 * 1024:
                        return None
                    return Image.open(BytesIO(data)).convert("RGB")
        except Exception:
            return None

    def get_dominant_colors(self, image: Image.Image, n_colors: int = 5) -> list:
        image = image.resize((150, 150))
        pixels = np.array(image).reshape(-1, 3)

        kmeans = KMeans(n_clusters=n_colors, random_state=42, n_init=10)
        kmeans.fit(pixels)

        labels = kmeans.labels_
        label_counts = Counter(labels)
        total = len(labels)

        colors = []
        for label, count in label_counts.most_common(n_colors):
            rgb = tuple(int(c) for c in kmeans.cluster_centers_[label])
            percentage = (count / total) * 100
            hex_color = "#{:02x}{:02x}{:02x}".format(*rgb)
            colors.append({"hex": hex_color, "rgb": rgb, "percentage": percentage})

        return colors

    def format_colors(self, colors: list) -> str:
        lines = ["-# The dominant colors are:"]
        for i, c in enumerate(colors[:5], 1):
            r, g, b = c["rgb"]
            lines.append(f"{i}. `{c['hex']}` (RGB: (`{r}, {g}, {b}`)) - {c['percentage']:.1f}%")
        return "\n".join(lines)

    def is_image_url(self, url: str) -> bool:
        """Check if a string is a valid image URL"""
        if not url:
            return False
        try:
            parsed = urlparse(url)
        except Exception:
            return False
        if parsed.scheme not in ("http", "https"):
            return False
        if parsed.username or parsed.password:
            return False
        if not parsed.hostname:
            return False
        path_lower = parsed.path.lower()
        image_extensions = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")
        if any(path_lower.endswith(ext) for ext in image_extensions):
            return True
        image_hosts = ("imgur.com", "i.imgur.com", "cdn.discordapp.com", "media.discordapp.net")
        return any(
            parsed.hostname.lower() == host or parsed.hostname.lower().endswith("." + host) for host in image_hosts
        )

    @hybrid.command(
        name="hex",
        aliases=["dominant"],
        description="Get dominant colors from a picture",
        syntax="{prefix}hex (target)",
        example="{prefix}hex bob",
        permission="none",
        bot="read_message_history",
    )
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def hex(
        self,
        ctx: commands.Context,
        userinput: str | None = None,
        image: discord.Attachment | None = None,
    ):
        image_url = None

        if image is not None:
            if not image.content_type or not image.content_type.startswith("image"):
                return await embeds.warn(ctx, "Please **attach** a valid image file")
            image_url = image.url
            source_name = image.filename
            thumbnail_url = image.url
        elif ctx.message and ctx.message.attachments:
            attachment = ctx.message.attachments[0]
            if not attachment.content_type or not attachment.content_type.startswith("image"):
                return await embeds.warn(ctx, "Please **attach** a valid image file")
            image_url = attachment.url
            source_name = attachment.filename
            thumbnail_url = attachment.url
        elif ctx.message and ctx.message.reference:
            try:
                replied = await ctx.channel.fetch_message(ctx.message.reference.message_id)
                if replied.attachments:
                    attachment = replied.attachments[0]
                    if attachment.content_type and attachment.content_type.startswith("image"):
                        image_url = attachment.url
                        source_name = attachment.filename
                        thumbnail_url = attachment.url
            except Exception:
                log.exception("hex failed")

        if not image_url and userinput and self.is_image_url(userinput):
            image_url = userinput
            source_name = "Image URL"
            thumbnail_url = userinput

        if not image_url:
            if userinput:
                result = await self.bot.find.user(ctx, userinput)
                if not result.found:
                    return await embeds.warn(ctx, result.error)
                target = result.result
            else:
                target = ctx.author
            image_url = target.display_avatar.url
            source_name = target.name
            thumbnail_url = target.display_avatar.url

        async with ctx.typing():
            image = await self.fetch_image(str(image_url))
            if not image:
                return await embeds.deny(ctx, "**Failed** to fetch the image")

            colors = self.get_dominant_colors(image)
            if not colors:
                return await embeds.deny(ctx, "Could **not** extract colors from the image")

            primary_color = int(colors[0]["hex"].lstrip("#"), 16)
            description = self.format_colors(colors)

            embed = discord.Embed(
                title=f"Dominant Colors - {source_name}", description=description, color=primary_color
            )
            embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
            embed.set_thumbnail(url=thumbnail_url)

            await ctx.send(
                view=layout_view(*embed_items(embed), accent=primary_color), allowed_mentions=ALLOWED_MENTIONS
            )


async def setup(bot: commands.Bot):
    cog = Hex(bot)
    slash.mount(bot, cog, "utility", {"hex": "hex"})
    await bot.add_cog(cog)
