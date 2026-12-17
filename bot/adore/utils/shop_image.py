"""
Pillow-based shop UI renderer for Bloob.

Renders a 1024x1024 or 1024x526 shop grid matching the game shop aesthetic:
- Dynamic card centering for rows of 1, 2, or 3 items
- Custom Avant Garde / URW Gothic typography
- Item display boxes with pixel sprites (auto-resolved from assets)
- Vibrant green purchase buttons with coin icon and formatted price
- In-memory category image caching for instantaneous page navigation
- Fallback empty shelf rendering for sections with no active stock
"""

from __future__ import annotations

from pathlib import Path

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
SHOP_DIR = ASSETS_DIR / "shop"
EMOJI_DIR = ASSETS_DIR / "emoji"

# In-memory caches for instantaneous rendering
_cached_default_bytes: bytes | None = None


def resolve_item_thumbnail_file(item_id: str) -> Path | None:
    """Find a local image suitable as an embed thumbnail for an item."""
    clean_id = item_id.lower().strip()
    # Check emoji directory first for transparent sprite
    for ext in (".png", ".gif"):
        p = EMOJI_DIR / f"{clean_id}{ext}"
        if p.exists():
            return p

    # Check shop boxes
    candidates = [
        SHOP_DIR / f"{clean_id}_box.png",
        SHOP_DIR / f"banknote_{clean_id.replace('_banknote', '')}_box.png",
        SHOP_DIR / f"{clean_id.replace('_banknote', '')}_box.png",
        SHOP_DIR / "banknote_raw.png",
    ]
    for p in candidates:
        if p.exists():
            return p

    return None
