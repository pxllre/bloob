"""Tests for family tree big-family formats, image generation speed, and HTTP cache."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent.parent / "adore"))


def _make_big_family():
    """Build a 48-person 6-generation family similar to a large live server dynasty."""
    from utils.family import FamilyGraph

    parent_links: list[tuple[int, int]] = []
    marriages: list[tuple[int, int]] = []
    names: dict[int, str] = {}

    def add_person(uid: int, name: str):
        names[uid] = name

    def marry(a: int, b: int):
        marriages.extend([(a, b), (b, a)])

    # Gen 0 -> Gen 1 couple (focus = 2)
    add_person(1, "founder")
    add_person(2, "bob")
    add_person(3, "partner_main")
    parent_links.append((1, 2))
    marry(2, 3)

    # Gen 2: 4 major branches
    nxt = 10
    for b_idx in range(4):
        branch_head = nxt
        nxt += 1
        add_person(branch_head, f"branch{b_idx + 1}_head")
        parent_links.append((2, branch_head))
        if b_idx in (1, 2):
            sp = nxt
            nxt += 1
            add_person(sp, f"branch{b_idx + 1}_spouse")
            marry(branch_head, sp)

        # Gen 3: 2-3 kids per branch
        for c_idx in range(2 + (b_idx % 2)):
            child = nxt
            nxt += 1
            add_person(child, f"kid_{b_idx + 1}_{c_idx + 1}")
            parent_links.append((branch_head, child))
            if c_idx == 0:
                csp = nxt
                nxt += 1
                add_person(csp, f"kidsp_{b_idx + 1}_{c_idx + 1}")
                marry(child, csp)

            # Gen 4: 2-3 grandkids
            for g_idx in range(2 + (c_idx % 2)):
                gk = nxt
                nxt += 1
                add_person(gk, f"grand_{b_idx + 1}_{c_idx + 1}_{g_idx + 1}")
                parent_links.append((child, gk))

    graph = FamilyGraph.build(parent_links=parent_links, marriages=marriages)
    return graph, names


@pytest.mark.asyncio
async def test_family_tree_big_family_formats_and_auto_pick():
    from utils.family_tree import (
        focus_subgraph,
        format_text_tree,
        pick_avatar_format,
        render_family_tree,
    )

    graph, names = _make_big_family()
    assert len(graph.people) >= 40

    # Auto should pick compact cards for a big family
    assert pick_avatar_format(graph, 2, names) == "cards"

    # Cards render should produce a balanced aspect ratio (not an ultra-wide 4:1 strip)
    t0 = time.perf_counter()
    cards_file = await render_family_tree(graph, 2, names, tree_style="avatar_cards")
    cards_ms = (time.perf_counter() - t0) * 1000
    cards_img = Image.open(cards_file.fp)
    w, h = cards_img.size
    assert w / h < 2.2, f"Cards layout too wide: {w}x{h}"
    assert cards_ms < 2500, f"Cards render too slow: {cards_ms:.0f}ms"

    # Focus subgraph should trim down to close relatives and auto-pick classic tree
    sub = focus_subgraph(graph, 2)
    assert len(sub.people) <= 18
    assert sub.truncated is True
    focus_file = await render_family_tree(graph, 2, names, tree_style="avatar_focus")
    focus_img = Image.open(focus_file.fp)
    assert focus_img.width > 0 and focus_img.height > 0

    # Classic tree still works and renders fast
    tree_file = await render_family_tree(graph, 2, names, tree_style="avatar")
    tree_img = Image.open(tree_file.fp)
    assert tree_img.width > 0 and tree_img.height > 0

    # Text tree renders instantly and includes the focus user
    text = format_text_tree(graph, 2, names)
    assert "bob" in text
    assert "*(You)*" in text
    assert len(text) <= 3800


def test_quote_image_caching_and_speed():
    from commands.media.quote import Quote

    fake_tree = SimpleNamespace(add_command=lambda *a, **kw: None, remove_command=lambda *a, **kw: None)
    cog = Quote(SimpleNamespace(tree=fake_tree))
    av = Image.new("RGBA", (512, 512), (80, 120, 180, 255))

    # Warm cache
    buf1 = cog.create_quote_image(av, "Hello **world** this is a *fast* `quote` test!", "Alice")
    assert Image.open(buf1).size == (1600, 800)

    t0 = time.perf_counter()
    buf2 = cog.create_quote_image(av, "Second **cached** quote with __underline__ and ~~strike~~!", "Bob")
    warm_ms = (time.perf_counter() - t0) * 1000
    assert Image.open(buf2).size == (1600, 800)
    assert warm_ms < 500, f"Warm quote render took {warm_ms:.0f}ms"


def test_ttl_cache_eviction_and_expiry():
    from utils.http_cache import TTLCache

    cache: TTLCache[str] = TTLCache(maxsize=2, ttl=60.0)
    cache.set("a", "1")
    cache.set("b", "2")
    assert cache.get("a") == "1"
    cache.set("c", "3")  # evicts "b" (least recently used)
    assert cache.get("b") is None
    assert cache.get("a") == "1"
    assert cache.get("c") == "3"

    cache.set("short", "val", ttl=-1.0)
    assert cache.get("short") is None
