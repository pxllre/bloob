"""Stat cards drawn with Pillow: avatar on the left, the name, then rows of stats.

Shared by the server level card (``/levels``) and the business level card
(``/economy level``) so both look the same.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import discord

log = logging.getLogger(__name__)

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"

WIDTH = 720
PADDING = 10  # transparent margin around the card
AVATAR = 128
AVATAR_X = 40
TEXT_GAP = 25
ROW_HEIGHT = 62  # header + value
NAME_HEIGHT = 56  # name line and the gap under it
BAR_HEIGHT = 9
ICON = 32

BACKGROUND = (30, 31, 34, 255)
TRACK = (43, 45, 49)
HEADER_COLOR = (180, 183, 188)
VALUE_COLOR = (255, 255, 255)
SUB_COLOR = (160, 163, 168)
DEFAULT_ACCENT = (88, 101, 242)


@dataclass
class Stat:
    header: str
    value: str
    sub: str = ""  # smaller grey text after the value ("/ 110")
    width: int = 140  # column width in pixels
    icon: bytes = b""  # image drawn in front of the value (an emoji)


def _fonts():
    from PIL import ImageFont

    path = FONT_DIR / "Rubik-Variable.ttf"
    if not path.exists():
        path = FONT_DIR / "OpenSans.ttf"

    def get(size: int, variation: str | None = None):
        try:
            font = ImageFont.truetype(str(path), size)
            if variation and hasattr(font, "set_variation_by_name"):
                try:
                    font.set_variation_by_name(variation)
                except Exception:
                    log.exception("get failed")
            return font
        except Exception:
            return ImageFont.load_default()

    return get(36, "Bold"), get(26, "Regular"), get(18, "Light")


def _fit(text: str, font, max_width: float) -> str:
    """Cut text with '..' so it fits in max_width."""
    if not hasattr(font, "getlength") or font.getlength(text) <= max_width:
        return text
    while len(text) > 1 and font.getlength(text + "..") > max_width:
        text = text[:-1]
    return text.rstrip() + ".."


def draw_stat_card(
    avatar_bytes: bytes,
    name: str,
    rows: Sequence[Sequence[Stat]],
    progress: float,
    accent: tuple[int, int, int] = DEFAULT_ACCENT,
) -> BytesIO:
    """Draw the card and return it as PNG bytes."""
    from PIL import Image, ImageDraw, ImageOps

    if not accent or tuple(accent) == (0, 0, 0):
        accent = DEFAULT_ACCENT
    progress = max(0.0, min(1.0, progress))

    row_height = ROW_HEIGHT if len(rows) <= 1 else ROW_HEIGHT + 12
    content_height = NAME_HEIGHT + row_height * len(rows)
    height = max(AVATAR, content_height) + 2 * 56
    card = Image.new("RGBA", (WIDTH, height), BACKGROUND)
    draw = ImageDraw.Draw(card)

    # Progress bar along the bottom edge, clipped by the rounded corners below.
    bar_top = height - PADDING - BAR_HEIGHT
    draw.rectangle((PADDING, bar_top, WIDTH - PADDING, height - PADDING), fill=TRACK)
    fill_right = int(PADDING + progress * (WIDTH - 2 * PADDING))
    if fill_right > PADDING:
        draw.rectangle((PADDING, bar_top, fill_right, height - PADDING), fill=tuple(accent))

    # Rounded card shape (drawn at 4x and scaled down for smooth corners).
    scale = 4
    mask = Image.new("L", (WIDTH * scale, height * scale), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (PADDING * scale, PADDING * scale, (WIDTH - PADDING) * scale - 1, (height - PADDING) * scale - 1),
        radius=20 * scale,
        fill=255,
    )
    card.putalpha(mask.resize((WIDTH, height), Image.Resampling.LANCZOS))

    font_bold, font_regular, font_light = _fonts()
    avatar_y = (height - AVATAR) // 2
    text_x = AVATAR_X + AVATAR + TEXT_GAP
    text_y = (height - content_height) // 2 - 4

    draw = ImageDraw.Draw(card)
    draw.text((text_x, text_y), _fit(name.upper(), font_bold, WIDTH - text_x - 30), fill=VALUE_COLOR, font=font_bold)

    y = text_y + NAME_HEIGHT + 10
    for row in rows:
        x = text_x
        for stat in row:
            draw.text((x, y), stat.header.upper(), fill=HEADER_COLOR, font=font_light)
            vx = x
            if stat.icon:
                try:
                    icon = Image.open(BytesIO(stat.icon)).convert("RGBA")
                    icon.thumbnail((ICON, ICON), Image.Resampling.NEAREST)  # crisp pixel art
                    card.alpha_composite(icon, (int(x), int(y + 25 + (ICON - icon.height) // 2)))
                    vx = x + ICON + 8
                except Exception:
                    log.exception("draw_stat_card failed")
            value = _fit(stat.value, font_regular, x + stat.width - 12 - vx) if stat.value else ""
            if value:
                draw.text((vx, y + 24), value, fill=VALUE_COLOR, font=font_regular)
            if stat.sub and hasattr(font_regular, "getlength"):
                vx = vx + font_regular.getlength(value) + (6 if value else 0)
                room = x + stat.width - 12 - vx
                if room > 20:
                    draw.text((vx, y + 30), _fit(stat.sub, font_light, room), fill=SUB_COLOR, font=font_light)
            x += stat.width
        y += row_height

    # Round avatar
    try:
        avatar = Image.open(BytesIO(avatar_bytes)).convert("RGBA")
    except Exception:
        avatar = Image.new("RGBA", (AVATAR, AVATAR), (50, 50, 50, 255))
    circle = Image.new("L", (AVATAR * 4, AVATAR * 4), 0)
    ImageDraw.Draw(circle).ellipse((0, 0, AVATAR * 4, AVATAR * 4), fill=255)
    circle = circle.resize((AVATAR, AVATAR), Image.Resampling.LANCZOS)
    avatar = ImageOps.fit(avatar, (AVATAR, AVATAR), centering=(0.5, 0.5))
    avatar.putalpha(circle)
    card.paste(avatar, (AVATAR_X, avatar_y), avatar)

    out = BytesIO()
    card.save(out, "PNG")
    out.seek(0)
    return out


_EMOJI_CACHE: dict = {}


async def fetch_emoji(bot, emoji: str) -> bytes:
    """PNG bytes for a custom emoji like ``<:name:123>`` (cached; empty bytes if it fails)."""
    try:
        parsed = discord.PartialEmoji.from_str(emoji or "")
    except Exception:
        return b""
    if not parsed.id:
        return b""
    if parsed.id in _EMOJI_CACHE:
        return _EMOJI_CACHE[parsed.id]
    import aiohttp

    url = f"https://cdn.discordapp.com/emojis/{parsed.id}.png?size=64"
    data = b""
    try:
        session = getattr(bot, "http_session", None)
        if session and not getattr(session, "closed", False):
            async with session.get(url) as res:
                data = await res.read() if res.status == 200 else b""
        else:
            async with aiohttp.ClientSession() as temp:
                async with temp.get(url) as res:
                    data = await res.read() if res.status == 200 else b""
    except Exception:
        data = b""
    if data:
        _EMOJI_CACHE[parsed.id] = data
    return data


async def fetch_avatar(bot, user: discord.abc.User) -> bytes:
    """Download a user's avatar (empty bytes if it fails)."""
    try:
        return await (user.avatar or user.default_avatar).with_size(256).read()
    except Exception:
        log.exception("fetch_avatar failed")
    import aiohttp

    url = (user.avatar or user.default_avatar).with_size(256).url
    try:
        session = getattr(bot, "http_session", None)
        if session and not getattr(session, "closed", False):
            async with session.get(url) as res:
                return await res.read()
        async with aiohttp.ClientSession() as temp:
            async with temp.get(url) as res:
                return await res.read()
    except Exception:
        return b""


async def stat_card_file(
    bot,
    user: discord.abc.User,
    rows: list[list[Stat]],
    progress: float,
    accent: tuple[int, int, int] = DEFAULT_ACCENT,
    filename: str = "card.png",
) -> discord.File:
    """Build a stat card for ``user`` (shown by username) as a Discord file."""
    avatar = await fetch_avatar(bot, user)
    image = await asyncio.to_thread(draw_stat_card, avatar, user.name, rows, progress, accent)
    return discord.File(fp=image, filename=filename)
