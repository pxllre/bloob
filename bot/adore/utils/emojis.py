"""Emoji registry for Bloob's economy and minigames.

Provides the small registry API expected by the economy command layer while
using plain Unicode fallbacks instead of application- or guild-specific emoji
IDs. Optional overrides can be supplied through ``data/emojis.json``; without
that file the glyphs render in every server where Bloob is installed.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)

# Optional override registry. Absent by default; get_emoji falls back to Unicode.
EMOJI_FILE = Path(__file__).resolve().parent.parent / "data" / "emojis.json"
_EMOJI_CACHE: dict[str, str] = {}


def load_emojis() -> dict[str, str]:
    """Load or reload emoji tag overrides from data/emojis.json (if present)."""
    global _EMOJI_CACHE
    if EMOJI_FILE.exists():
        try:
            with open(EMOJI_FILE, encoding="utf-8") as f:
                raw = json.load(f)
                _EMOJI_CACHE = {
                    k.lower(): (v.get("tag", "") if isinstance(v, dict) else str(v)) for k, v in raw.items()
                }
        except Exception:
            log.exception("load_emojis failed")
    return _EMOJI_CACHE


# Initial load (no-op when the file is absent)
load_emojis()


def get_emoji(name: str, fallback: str = "") -> str:
    """Return the emoji tag for ``name``, or ``fallback`` (a Unicode glyph)."""
    if not _EMOJI_CACHE:
        load_emojis()
    return _EMOJI_CACHE.get(name.lower(), fallback)


COINFLIP = get_emoji("coinflip", "<:coinflip:1578342465981653116>")
HEAD = get_emoji("head", "<:bloobcoin:1578347063140286467>")
TAIL = get_emoji("tail", "<:bloobcoin:1578347063140286467>")

BLOOBCOINS = get_emoji("bloobcoins", "<:bloobcoin:1578347063140286467>")
BLOOBBANK = get_emoji("bloobbank", "<:bloobbank:1578342458327310427>")
CHERRY = get_emoji("cherry", "<:cherry:1578343428809556081>")
COWONCY = get_emoji("cowoncy", "<:bloobcoin:1578347063140286467>")
COWCASH = get_emoji("cowcash", "<:bloobcoin:1578347063140286467>")
EGGPLANT = get_emoji("eggplant", "<:eggplant:1578343434614210625>")
HEART = get_emoji("heart", "<:slot_heart:1578343431653294172>")
SLOT_O = get_emoji("slot_o", "<:slot_o:1578343437793624094>")
SLOT_B = get_emoji("slot_b", "<:slot_b:1578347069779742851>")
SLOT_GIF = get_emoji("slot_gif", "<a:slot_spin:1578343447134339153>")

# Playing cards (card_<suit>_<rank>, e.g. card_spades_ace)
_CARD_RANK_WORDS = {
    "2": "two",
    "3": "three",
    "4": "four",
    "5": "five",
    "6": "six",
    "7": "seven",
    "8": "eight",
    "9": "nine",
    "10": "ten",
    "J": "jack",
    "Q": "queen",
    "K": "king",
    "A": "ace",
}
_CARD_SUIT_NAMES = {"\u2660": "spades", "\u2665": "hearts", "\u2666": "diamonds", "\u2663": "clubs"}


def card_emoji(rank, suit):
    """Render a playing card. Falls back to the plain ``rank+suit`` text."""
    name = f"card_{_CARD_SUIT_NAMES.get(suit, suit)}_{_CARD_RANK_WORDS.get(rank, rank)}"
    return get_emoji(name, f"{rank}{suit}")


# ---------------------------------------------------------------------------
# Wedding rings (Unicode fallbacks)
# ---------------------------------------------------------------------------
CRING = get_emoji("cring", "<:ring_common:1578343397943672863>")
URING = get_emoji("uring", "<:ring_uncommon:1578343400825036901>")
RRING = get_emoji("rring", "<:ring_rare:1578343403463381152>")
ERING = get_emoji("ering", "<:ring_epic:1578343406051262605>")
MRING = get_emoji("mring", "<:ring_mythical:1578343408328646739>")
LRING = get_emoji("lring", "<:ring_legendary:1578343423667081356>")
FRING = get_emoji("fring", "<:ring_fabled:1578343426166886423>")
