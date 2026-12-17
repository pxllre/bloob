"""/lastfm collage: a grid of album covers (3x3 to 5x5), drawn with Pillow. Covers load side by side;
an album without one gets a dark tile with its name."""

from __future__ import annotations

import asyncio
import io
import textwrap

import aiohttp
from PIL import Image, ImageDraw

TILE = 300


async def _fetch(session: aiohttp.ClientSession, url: str) -> bytes | None:
    if not url:
        return None
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            return await resp.read() if resp.status == 200 else None
    except (aiohttp.ClientError, TimeoutError):
        return None


def _draw(size: int, covers: list[tuple[str, bytes | None]]) -> bytes:
    canvas = Image.new("RGB", (size * TILE, size * TILE), (24, 24, 28))
    draw = ImageDraw.Draw(canvas)
    for i, (name, data) in enumerate(covers[: size * size]):
        x, y = (i % size) * TILE, (i // size) * TILE
        tile = None
        if data:
            try:
                tile = Image.open(io.BytesIO(data)).convert("RGB").resize((TILE, TILE))
            except Exception:
                tile = None
        if tile:
            canvas.paste(tile, (x, y))
        else:
            draw.rectangle((x, y, x + TILE - 1, y + TILE - 1), fill=(36, 36, 42))
            draw.multiline_text((x + 16, y + 16), "\n".join(textwrap.wrap(name, 22)[:6]), fill=(200, 200, 210))
    out = io.BytesIO()
    canvas.save(out, "JPEG", quality=88)
    return out.getvalue()


async def collage(size: int, albums: list[tuple[str, str]]) -> bytes:
    """``albums``: (name, cover url) in order; the JPEG of the grid."""
    async with aiohttp.ClientSession(headers={"User-Agent": "bloob (Discord bot)"}) as session:
        data = await asyncio.gather(*(_fetch(session, url) for _, url in albums[: size * size]))
    return await asyncio.to_thread(_draw, size, [(name, d) for (name, _), d in zip(albums, data, strict=False)])
