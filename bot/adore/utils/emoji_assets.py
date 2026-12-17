import re

import aiohttp
import discord
from discord.ext import commands

_CUSTOM_EMOJI_PATTERN = re.compile(r"<(a?):(\w+):(\d+)>")


def _emoji_cdn_urls(emoji: discord.PartialEmoji) -> list[str]:
    """Build CDN URLs to try, newest WebP format first."""
    urls = [str(emoji.url)]
    emoji_id = emoji.id

    if emoji.animated:
        candidates = (
            f"https://cdn.discordapp.com/emojis/{emoji_id}.webp?animated=true",
            f"https://cdn.discordapp.com/emojis/{emoji_id}.gif",
        )
    else:
        candidates = (
            f"https://cdn.discordapp.com/emojis/{emoji_id}.webp",
            f"https://cdn.discordapp.com/emojis/{emoji_id}.png",
        )

    for url in candidates:
        if url not in urls:
            urls.append(url)

    return urls


async def _download_first(session: aiohttp.ClientSession, urls: list[str]) -> bytes | None:
    for url in urls:
        async with session.get(url) as resp:
            if resp.status == 200:
                return await resp.read()
    return None


async def fetch_custom_emoji_bytes(
    icon: str,
    *,
    bot: commands.Bot | None = None,
    guild: discord.Guild | None = None,
    session: aiohttp.ClientSession | None = None,
) -> bytes | None:
    """Download a custom emoji image from Discord's CDN."""
    emoji: discord.PartialEmoji | discord.Emoji | None = None

    match = _CUSTOM_EMOJI_PATTERN.match(icon)
    if match:
        emoji = discord.PartialEmoji(
            name=match.group(2),
            id=int(match.group(3)),
            animated=match.group(1) == "a",
        )
    elif bot and guild:
        name = icon.strip(":")
        result = await bot.find.emoji(guild, name)
        if result.found:
            emoji = result.result

    if not emoji or not emoji.id:
        return None

    urls = _emoji_cdn_urls(emoji)

    if session is not None:
        return await _download_first(session, urls)

    async with aiohttp.ClientSession() as new_session:
        return await _download_first(new_session, urls)
