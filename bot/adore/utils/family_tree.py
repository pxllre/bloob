"""Family tree image.

Laid out and drawn with Pillow rather than shelled out to Graphviz, which is
what produced the reference this imitates. Graphviz would need both a Python
package and the `dot` binary installed in the image, and it draws from a full
DOT document, so the couple-adjacency and the "children hang from one specific
parent" rules would have to be expressed as layout hints and hoped for. Doing
the layout here is about a hundred lines and the rules are exact.

Official styles (every one follows the saved colour theme):

* **tree**      – original tidy-tree. Boxes and lines; tall or wide.
* **icicle**    – no lines. Column = generation; a cell sits inside its parent.
* **sunburst**  – no lines. Ring = generation; a wedge sits inside its parent.
* **honeycomb** – hex tiles. Couples share an edge; lines are parents to children.
"""

from __future__ import annotations

import asyncio
import colorsys
import logging
import math
import random
from collections.abc import Mapping
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path

import discord
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
from utils.family import MAX_GENERATIONS, FamilyGraph
from utils.family import resolve as resolve_relation

log = logging.getLogger(__name__)

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"

# The attachment filename. Shared, because editing the message replaces the
# attachment and a changing name would leave the old one referenced.
TREE_FILENAME = "family.png"

# Drawn at this multiple and resampled down, which antialiases the text and
# the connectors. Pillow has no antialiasing of its own. 4x is the quality
# we actually ship; 3 and 2 exist so a huge tree still fits in memory.
SUPERSAMPLE = 4

# The PNG Discord receives is this many times the layout size, so the image
# stays sharp when Discord scales it. Never larger than the draw scale, or
# we would be inventing pixels.
OUTPUT_SCALE = 2

LINE_WIDTH = 1
FONT_SIZE = 19
BOX_HEIGHT = 42
BOX_PADDING_X = 14
BOX_MIN_WIDTH = 58
MARGIN = 20
BOX_RADIUS = 6

# How far a 90-degree connector bends instead of meeting at a point.
CORNER_RADIUS = 14

# Styles offered in customize and on the live tree. Older keys still render
# if they were saved, so a forgotten experimental name does not crash.
STYLE_LAYOUTS = ("tree", "icicle", "sunburst", "honeycomb")
# All valid layout keys. Old node-style names map to "tree".
VALID_LAYOUTS = STYLE_LAYOUTS + (
    "radial",
    "galaxy",
    "timeline",
    "grid",
    "constellation",
    "bracket",
    "lanes",
    "houses",
    "spine",
    "roster",
    "lineage",
    "river",
    "clans",
    "bubbles",
    "mosaic",
    "shelves",
)
_LEGACY_MAP = {
    "classic": "tree",
    "card": "tree",
    "pill": "tree",
    "minimal": "tree",
    "organic": "tree",
    "orbital": "tree",
    "bento": "tree",
    "hex": "honeycomb",
    "circle": "sunburst",
    "sun": "sunburst",
    "honey": "honeycomb",
}


def _normalise_layout(raw: str | None) -> str:
    """Accept old style names and return a valid layout key."""
    key = (raw or "tree").lower().strip()
    return _LEGACY_MAP.get(key, key) if key not in VALID_LAYOUTS else key


# ---------------------------------------------------------------------------
# Themes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Theme:
    background: tuple[int, int, int]
    box: tuple[int, int, int]
    text: tuple[int, int, int]
    line: tuple[int, int, int]
    focus: tuple[int, int, int]
    focus_text: tuple[int, int, int]


LIGHT = Theme(
    background=(255, 255, 255),
    box=(0, 0, 0),
    text=(255, 255, 255),
    line=(0, 0, 0),
    focus=(0, 0, 255),
    focus_text=(255, 255, 255),
)


def _luminance(rgb: tuple[int, int, int]) -> float:
    red, green, blue = (channel / 255.0 for channel in rgb)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    """Black or white, whichever sits on ``rgb``."""
    return (0, 0, 0) if _luminance(rgb) > 0.46 else (255, 255, 255)


def _mix(
    first: tuple[int, int, int],
    second: tuple[int, int, int],
    amount: float,
) -> tuple[int, int, int]:
    amount = max(0.0, min(1.0, amount))
    return tuple(int(first[i] * (1 - amount) + second[i] * amount) for i in range(3))


def _shift_lightness(rgb: tuple[int, int, int], delta: float) -> tuple[int, int, int]:
    red, green, blue = (channel / 255.0 for channel in rgb)
    hue, light, sat = colorsys.rgb_to_hls(red, green, blue)
    light = min(0.78, max(0.16, light + delta))
    red, green, blue = colorsys.hls_to_rgb(hue, light, sat)
    return (int(red * 255), int(green * 255), int(blue * 255))


def _contrast_ratio(
    first: tuple[int, int, int],
    second: tuple[int, int, int],
) -> float:
    light, dark = _luminance(first), _luminance(second)
    if dark > light:
        light, dark = dark, light
    return (light + 0.05) / (dark + 0.05)


def _ensure_contrast(
    fg: tuple[int, int, int],
    bg: tuple[int, int, int],
    *,
    min_delta: float | None = None,
    min_ratio: float = 3.2,
) -> tuple[int, int, int]:
    """Keep ``fg`` if it already reads on ``bg``, otherwise black or white."""
    if min_delta is not None:
        if abs(_luminance(fg) - _luminance(bg)) >= min_delta:
            return fg
        return _contrast(bg)
    if _contrast_ratio(fg, bg) >= min_ratio:
        return fg
    return _contrast(bg)


def _separate_from(
    color: tuple[int, int, int],
    bg: tuple[int, int, int],
    *,
    min_delta: float = 0.16,
) -> tuple[int, int, int]:
    """Push ``color`` away from ``bg`` so a fill or line does not vanish into it."""
    if abs(_luminance(color) - _luminance(bg)) >= min_delta and _contrast_ratio(color, bg) >= 2.4:
        return color
    preferred = 0.22 if _luminance(bg) < 0.5 else -0.22
    for step in (preferred, -preferred, preferred * 1.6, -preferred * 1.6):
        pushed = _shift_lightness(color, step)
        if abs(_luminance(pushed) - _luminance(bg)) >= min_delta and _contrast_ratio(pushed, bg) >= 2.4:
            return pushed
    return _mix(color, _contrast(bg), 0.22)


def _ink_on(fill: tuple[int, int, int], *, muted: bool = False) -> tuple[int, int, int]:
    """Readable ink for a label that sits on ``fill``."""
    ink = _contrast(fill)
    if not muted:
        return ink
    mixed = _mix(ink, fill, 0.32)
    if abs(_luminance(mixed) - _luminance(fill)) < 0.22:
        return ink
    return mixed


def _theme_accents(theme: Theme, count: int = 8) -> tuple[tuple[int, int, int], ...]:
    """Hue-shifted clan colours that still belong to ``theme`` and stay readable."""
    dark = _luminance(theme.background) < 0.5
    target_l = 0.46 if dark else 0.60
    target_s = 0.52 if dark else 0.44

    def hue_sat(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
        red, green, blue = (channel / 255.0 for channel in rgb)
        hue, light, sat = colorsys.rgb_to_hls(red, green, blue)
        return hue, sat, light

    hue0, sat0, _light = max(
        (hue_sat(sample) for sample in (theme.line, theme.box)),
        key=lambda item: item[1],
    )
    if sat0 < 0.12:
        hue0, sat0 = 0.08, target_s

    accents: list[tuple[int, int, int]] = []
    for index in range(count):
        hue = (hue0 + index / count) % 1.0
        sat = max(target_s, min(0.72, sat0 * 0.5 + target_s * 0.55))
        light = min(0.70, max(0.28, target_l + (0.05 if index % 2 == 0 else -0.04)))
        red, green, blue = colorsys.hls_to_rgb(hue, light, sat)
        rgb = (int(red * 255), int(green * 255), int(blue * 255))
        rgb = _separate_from(rgb, theme.background, min_delta=0.16)
        accents.append(rgb)
    return tuple(accents)


# ---------------------------------------------------------------------------
# Orientation (for the classic tree layout only)
# ---------------------------------------------------------------------------

WIDE = "wide"
TALL = "tall"

WIDE_COUPLE_GAP = 22
WIDE_SIBLING_GAP = 26
TALL_COUPLE_GAP = 10
TALL_SIBLING_GAP = 14

ROW_GAP = 60
ROW_STRIDE = BOX_HEIGHT + ROW_GAP

COLUMN_GAP = 90

BUS_BASE = 22
BUS_STAGGER = 10

MAX_UNIT_MEMBERS = 3

MAX_CANVAS_WIDTH = 7000
MAX_CANVAS_HEIGHT = 7000

MAX_SUPERSAMPLED_PIXELS = 64_000_000

_font_cache: dict[int, ImageFont.FreeTypeFont] = {}


def _font(size: int) -> ImageFont.FreeTypeFont:
    cached = _font_cache.get(size)
    if cached is not None:
        return cached

    for name in ("OpenSans.ttf", "Rubik-Variable.ttf"):
        path = FONT_DIR / name
        if path.exists():
            try:
                font = ImageFont.truetype(str(path), size)
                break
            except OSError:
                continue
    else:
        font = ImageFont.load_default()

    _font_cache[size] = font
    return font


# ---------------------------------------------------------------------------
# Core data
# ---------------------------------------------------------------------------


@dataclass
class Box:
    person: int
    label: str
    width: int = 0
    x: int = 0
    y: int = 0
    focus: bool = False

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + BOX_HEIGHT

    @property
    def center_x(self) -> int:
        return self.x + self.width // 2

    @property
    def center_y(self) -> int:
        return self.y + BOX_HEIGHT // 2


@dataclass
class Unit:
    """One person, their partner and co-parents adjacent, plus their children.

    ``children`` pairs each child unit with the box it descends from, so a
    couple's connectors leave whichever of the two is the actual parent rather
    than the middle of the pair. Step-children then visibly hang off the
    step-parent, which is the information the tree exists to show.

    ``head`` is the person the unit was built for and the target every incoming
    connector aims at. Tracked separately from the box order so the boxes can be
    arranged for looks without misdirecting the line from above.

    The spans are measured along the stacking axis, whichever one that is.
    """

    head: Box
    boxes: list[Box]
    depth: int
    children: list[tuple[Box, Unit]] = field(default_factory=list)
    span: int = 0
    own_span: int = 0
    children_span: int = 0


@dataclass
class Layout:
    root: Unit
    units: list[Unit]
    size: tuple[int, int]
    orientation: str
    layout_type: str = "tree"
    # TALL only: where each generation's column starts, and how wide it is.
    columns: dict[int, tuple[int, int]] = field(default_factory=dict)
    # For non-tree layouts: explicit connector segments to draw
    connectors: list[tuple[tuple[float, float], tuple[float, float]]] = field(default_factory=list)
    # For curved connectors (galaxy layout)
    curved_connectors: list[list[tuple[float, float]]] = field(default_factory=list)
    # Household / directory layouts draw from this scene instead of Box nodes.
    scene: dict | None = None


def _measure_label(label: str, font) -> int:
    left, _, right, _ = font.getbbox(label)
    return max(BOX_MIN_WIDTH, int(right - left) + BOX_PADDING_X * 2)


# ---------------------------------------------------------------------------
# Shared: build the unit tree (relationships only, no positioning)
# ---------------------------------------------------------------------------


def _build_units(
    graph: FamilyGraph,
    root: int,
    *,
    focus: int,
    names: dict[int, str],
    font,
) -> tuple[Unit | None, list[Unit]]:
    """Build the unit tree rooted at ``root``.

    Returns ``(root_unit, all_units)``. Positioning is NOT done here - callers
    apply their own layout algorithm to the returned units.
    """
    placed: set[int] = set()
    every_unit: list[Unit] = []

    def label_for(person: int) -> str:
        return names.get(person) or f"User {person}"

    def box_for(person: int) -> Box:
        label = label_for(person)
        return Box(
            person=person,
            label=label,
            width=_measure_label(label, font),
            focus=person == focus,
        )

    def make(person: int, depth: int) -> Unit | None:
        if person in placed or depth > MAX_GENERATIONS + 1:
            return None

        placed.add(person)
        members = [person]

        partner = graph.partner_of(person)
        if partner is not None and partner not in placed:
            placed.add(partner)
            members.append(partner)

        for co_parent in sorted(graph.co_parents_of(person)):
            if len(members) >= MAX_UNIT_MEMBERS:
                break
            if co_parent not in placed:
                placed.add(co_parent)
                members.append(co_parent)

        head = box_for(person)
        boxes = [head] + [box_for(member) for member in members[1:]]

        boxes.sort(key=lambda box: not graph.children_of(box.person))

        unit = Unit(head=head, boxes=boxes, depth=depth)
        every_unit.append(unit)

        for box in boxes:
            for child in sorted(graph.children_of(box.person)):
                child_unit = make(child, depth + 1)
                if child_unit is not None:
                    unit.children.append((box, child_unit))

        return unit

    root_unit = make(int(root), 0)
    return root_unit, every_unit


# ---------------------------------------------------------------------------
# Layout 1: Tree (classic hierarchical - tall / wide)
# ---------------------------------------------------------------------------


def _layout_tree(
    graph: FamilyGraph,
    root: int,
    *,
    focus: int,
    names: dict[int, str],
    font,
    orientation: str = TALL,
) -> Layout | None:
    """Classic tidy-tree layout - the original."""
    root_unit, every_unit = _build_units(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
    )
    if root_unit is None:
        return None

    tall = orientation == TALL
    couple_gap = TALL_COUPLE_GAP if tall else WIDE_COUPLE_GAP
    sibling_gap = TALL_SIBLING_GAP if tall else WIDE_SIBLING_GAP

    def extent(box: Box) -> int:
        return BOX_HEIGHT if tall else box.width

    def measure(unit: Unit) -> None:
        unit.own_span = sum(extent(box) for box in unit.boxes) + couple_gap * (len(unit.boxes) - 1)
        for _, child in unit.children:
            measure(child)
        if unit.children:
            unit.children_span = sum(child.span for _, child in unit.children) + sibling_gap * (len(unit.children) - 1)
        else:
            unit.children_span = 0
        unit.span = max(unit.own_span, unit.children_span)

    measure(root_unit)

    columns: dict[int, tuple[int, int]] = {}
    if tall:
        widest: dict[int, int] = {}
        for unit in every_unit:
            widest[unit.depth] = max(widest.get(unit.depth, 0), *(box.width for box in unit.boxes))
        cursor = MARGIN
        for depth in sorted(widest):
            columns[depth] = (cursor, widest[depth])
            cursor += widest[depth] + COLUMN_GAP

    def place(unit: Unit, start: int) -> None:
        cursor = start + (unit.span - unit.own_span) // 2
        across = columns[unit.depth][0] if tall else MARGIN + unit.depth * ROW_STRIDE

        for box in unit.boxes:
            if tall:
                box.x, box.y = across, cursor
            else:
                box.x, box.y = cursor, across
            cursor += extent(box) + couple_gap

        cursor = start + (unit.span - unit.children_span) // 2
        for _, child in unit.children:
            place(child, cursor)
            cursor += child.span + sibling_gap

    place(root_unit, MARGIN)

    deepest = max(unit.depth for unit in every_unit)
    if tall:
        start, width = columns[deepest]
        size = (start + width + MARGIN, root_unit.span + MARGIN * 2)
    else:
        size = (
            root_unit.span + MARGIN * 2,
            MARGIN * 2 + deepest * ROW_STRIDE + BOX_HEIGHT,
        )

    return Layout(
        root=root_unit,
        units=every_unit,
        size=size,
        orientation=orientation,
        layout_type="tree",
        columns=columns,
    )


# ---------------------------------------------------------------------------
# Layout 2: Radial - concentric rings
# ---------------------------------------------------------------------------

_RADIAL_RING_GAP = 130  # px between concentric rings
_RADIAL_MIN_RADIUS = 100  # inner ring radius


def _layout_radial(
    graph: FamilyGraph,
    root: int,
    *,
    focus: int,
    names: dict[int, str],
    font,
) -> Layout | None:
    root_unit, every_unit = _build_units(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
    )
    if root_unit is None:
        return None

    deepest = max(u.depth for u in every_unit)
    total_radius = _RADIAL_MIN_RADIUS + deepest * _RADIAL_RING_GAP
    cx = total_radius + MARGIN + 80
    cy = total_radius + MARGIN + 80

    connectors: list[tuple[tuple[float, float], tuple[float, float]]] = []

    def _count_leaves(unit: Unit) -> int:
        if not unit.children:
            return 1
        return sum(_count_leaves(ch) for _, ch in unit.children)

    def place_unit_boxes(unit: Unit, x: int, y: int) -> None:
        """Place all boxes in a unit centred around (x, y)."""
        total_w = sum(b.width for b in unit.boxes) + 6 * (len(unit.boxes) - 1)
        start_x = x - total_w // 2
        for box in unit.boxes:
            box.x = start_x
            box.y = y - BOX_HEIGHT // 2
            start_x += box.width + 6

    def place(unit: Unit, angle_start: float, angle_end: float) -> None:
        radius = _RADIAL_MIN_RADIUS + unit.depth * _RADIAL_RING_GAP
        mid_angle = (angle_start + angle_end) / 2

        ux = int(cx + radius * math.cos(mid_angle))
        uy = int(cy + radius * math.sin(mid_angle))
        place_unit_boxes(unit, ux, uy)

        if not unit.children:
            return

        total_leaves = max(1, sum(_count_leaves(ch) for _, ch in unit.children))
        span = angle_end - angle_start
        cursor = angle_start

        for parent_box, child in unit.children:
            child_leaves = _count_leaves(child)
            child_span = span * child_leaves / total_leaves
            place(child, cursor, cursor + child_span)

            child_mid = (cursor + cursor + child_span) / 2
            child_r = _RADIAL_MIN_RADIUS + child.depth * _RADIAL_RING_GAP
            child_cx = cx + child_r * math.cos(child_mid)
            child_cy = cy + child_r * math.sin(child_mid)
            connectors.append(
                (
                    (parent_box.center_x, parent_box.center_y),
                    (child_cx, child_cy),
                )
            )
            cursor += child_span

    # Root at centre
    place_unit_boxes(root_unit, int(cx), int(cy))

    # Place children on rings
    if root_unit.children:
        total_leaves = max(1, sum(_count_leaves(ch) for _, ch in root_unit.children))
        cursor = -math.pi  # full circle
        full_span = 2 * math.pi
        for parent_box, child in root_unit.children:
            child_leaves = _count_leaves(child)
            child_span = full_span * child_leaves / total_leaves
            place(child, cursor, cursor + child_span)

            child_mid = (cursor + cursor + child_span) / 2
            child_r = _RADIAL_MIN_RADIUS + child.depth * _RADIAL_RING_GAP
            child_cx = cx + child_r * math.cos(child_mid)
            child_cy = cy + child_r * math.sin(child_mid)
            connectors.append(
                (
                    (parent_box.center_x, parent_box.center_y),
                    (child_cx, child_cy),
                )
            )
            cursor += child_span

    # Partner connectors within units
    for unit in every_unit:
        for first, second in zip(unit.boxes, unit.boxes[1:], strict=False):
            connectors.append(
                (
                    (first.center_x, first.center_y),
                    (second.center_x, second.center_y),
                )
            )

    canvas_size = (int(cx * 2 + MARGIN), int(cy * 2 + MARGIN))

    return Layout(
        root=root_unit,
        units=every_unit,
        size=canvas_size,
        orientation=TALL,
        layout_type="radial",
        connectors=connectors,
    )


# ---------------------------------------------------------------------------
# Layout 3: Galaxy - orbital arcs
# ---------------------------------------------------------------------------

_GALAXY_RING_GAP = 140
_GALAXY_MIN_RADIUS = 110


def _cubic_bezier(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    steps: int = 24,
) -> list[tuple[float, float]]:
    """Generate smooth cubic Bezier curve points."""
    pts = []
    for i in range(steps + 1):
        t = i / steps
        it = 1.0 - t
        x = it**3 * p0[0] + 3 * it**2 * t * p1[0] + 3 * it * t**2 * p2[0] + t**3 * p3[0]
        y = it**3 * p0[1] + 3 * it**2 * t * p1[1] + 3 * it * t**2 * p2[1] + t**3 * p3[1]
        pts.append((x, y))
    return pts


def _layout_galaxy(
    graph: FamilyGraph,
    root: int,
    *,
    focus: int,
    names: dict[int, str],
    font,
) -> Layout | None:
    root_unit, every_unit = _build_units(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
    )
    if root_unit is None:
        return None

    deepest = max(u.depth for u in every_unit)
    total_radius = _GALAXY_MIN_RADIUS + deepest * _GALAXY_RING_GAP
    cx = total_radius + MARGIN + 80
    cy = total_radius + MARGIN + 80

    connectors: list[tuple[tuple[float, float], tuple[float, float]]] = []
    curved: list[list[tuple[float, float]]] = []

    def _count_leaves(unit: Unit) -> int:
        if not unit.children:
            return 1
        return sum(_count_leaves(ch) for _, ch in unit.children)

    def place_unit_boxes(unit: Unit, x: int, y: int) -> None:
        total_w = sum(b.width for b in unit.boxes) + 6 * (len(unit.boxes) - 1)
        start_x = x - total_w // 2
        for box in unit.boxes:
            box.x = start_x
            box.y = y - BOX_HEIGHT // 2
            start_x += box.width + 6

    # Spiral offset per depth - creates the galaxy feel
    spiral_offset = 0.3  # radians of spiral twist per generation

    def place(unit: Unit, angle_start: float, angle_end: float) -> None:
        radius = _GALAXY_MIN_RADIUS + unit.depth * _GALAXY_RING_GAP
        mid_angle = (angle_start + angle_end) / 2 + unit.depth * spiral_offset

        ux = int(cx + radius * math.cos(mid_angle))
        uy = int(cy + radius * math.sin(mid_angle))
        place_unit_boxes(unit, ux, uy)

        if not unit.children:
            return

        total_leaves = max(1, sum(_count_leaves(ch) for _, ch in unit.children))
        span = angle_end - angle_start
        cursor = angle_start

        for parent_box, child in unit.children:
            child_leaves = _count_leaves(child)
            child_span = span * child_leaves / total_leaves
            place(child, cursor, cursor + child_span)

            # Curved connector from parent to child
            px, py = float(parent_box.center_x), float(parent_box.center_y)
            child_mid = (cursor + cursor + child_span) / 2 + child.depth * spiral_offset
            child_r = _GALAXY_MIN_RADIUS + child.depth * _GALAXY_RING_GAP
            chx = cx + child_r * math.cos(child_mid)
            chy = cy + child_r * math.sin(child_mid)

            # Control points perpendicular to radial direction for arc effect
            mid_r = (radius + child_r) / 2
            ctrl_angle = (mid_angle + child_mid) / 2 + 0.15
            c1 = (cx + mid_r * math.cos(ctrl_angle - 0.1), cy + mid_r * math.sin(ctrl_angle - 0.1))
            c2 = (cx + mid_r * math.cos(ctrl_angle + 0.1), cy + mid_r * math.sin(ctrl_angle + 0.1))
            curved.append(_cubic_bezier((px, py), c1, c2, (chx, chy), steps=28))
            cursor += child_span

    place_unit_boxes(root_unit, int(cx), int(cy))

    if root_unit.children:
        total_leaves = max(1, sum(_count_leaves(ch) for _, ch in root_unit.children))
        cursor_angle = -math.pi
        full_span = 2 * math.pi
        for parent_box, child in root_unit.children:
            child_leaves = _count_leaves(child)
            child_span = full_span * child_leaves / total_leaves
            place(child, cursor_angle, cursor_angle + child_span)

            px, py = float(parent_box.center_x), float(parent_box.center_y)
            child_mid = (cursor_angle + cursor_angle + child_span) / 2 + child.depth * spiral_offset
            child_r = _GALAXY_MIN_RADIUS + child.depth * _GALAXY_RING_GAP
            chx = cx + child_r * math.cos(child_mid)
            chy = cy + child_r * math.sin(child_mid)
            mid_r = _GALAXY_MIN_RADIUS / 2
            ctrl_angle = child_mid + 0.2
            c1 = (cx + mid_r * math.cos(ctrl_angle), cy + mid_r * math.sin(ctrl_angle))
            c2 = (chx - (chx - cx) * 0.3, chy - (chy - cy) * 0.3)
            curved.append(_cubic_bezier((px, py), c1, c2, (chx, chy), steps=28))
            cursor_angle += child_span

    # Partner connectors
    for unit in every_unit:
        for first, second in zip(unit.boxes, unit.boxes[1:], strict=False):
            connectors.append(
                (
                    (first.center_x, first.center_y),
                    (second.center_x, second.center_y),
                )
            )

    canvas_size = (int(cx * 2 + MARGIN), int(cy * 2 + MARGIN))

    return Layout(
        root=root_unit,
        units=every_unit,
        size=canvas_size,
        orientation=TALL,
        layout_type="galaxy",
        connectors=connectors,
        curved_connectors=curved,
    )


# ---------------------------------------------------------------------------
# Layout 4: Timeline - horizontal generation columns
# ---------------------------------------------------------------------------

_TL_COL_WIDTH = 160  # minimum column width
_TL_ROW_GAP = 16  # vertical gap between units in a column
_TL_COL_GAP = 60  # gap between columns


def _layout_timeline(
    graph: FamilyGraph,
    root: int,
    *,
    focus: int,
    names: dict[int, str],
    font,
) -> Layout | None:
    root_unit, every_unit = _build_units(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
    )
    if root_unit is None:
        return None

    # Group units by depth
    by_depth: dict[int, list[Unit]] = {}
    for unit in every_unit:
        by_depth.setdefault(unit.depth, []).append(unit)

    connectors: list[tuple[tuple[float, float], tuple[float, float]]] = []

    # Compute column widths (widest unit in each generation)
    col_widths: dict[int, int] = {}
    for depth, units in by_depth.items():
        max_w = _TL_COL_WIDTH
        for unit in units:
            unit_w = sum(b.width for b in unit.boxes) + 6 * (len(unit.boxes) - 1)
            max_w = max(max_w, unit_w)
        col_widths[depth] = max_w

    # Compute column x positions
    col_x: dict[int, int] = {}
    cursor_x = MARGIN + 30
    for depth in sorted(col_widths):
        col_x[depth] = cursor_x
        cursor_x += col_widths[depth] + _TL_COL_GAP

    # Place units within each column, stacked vertically
    cursor_y_by_depth: dict[int, int] = {}
    for depth in sorted(by_depth):
        cursor_y = MARGIN + 20
        for unit in by_depth[depth]:
            total_w = sum(b.width for b in unit.boxes) + 6 * (len(unit.boxes) - 1)
            start_x = col_x[depth] + (col_widths[depth] - total_w) // 2
            for box in unit.boxes:
                box.x = start_x
                box.y = cursor_y
                start_x += box.width + 6
            cursor_y += BOX_HEIGHT + _TL_ROW_GAP

            # Partner connectors
            for first, second in zip(unit.boxes, unit.boxes[1:], strict=False):
                connectors.append(
                    (
                        (first.right, first.center_y),
                        (second.x, second.center_y),
                    )
                )
        cursor_y_by_depth[depth] = cursor_y

    # Parent-child connectors (horizontal)
    for unit in every_unit:
        for parent_box, child in unit.children:
            connectors.append(
                (
                    (parent_box.right, parent_box.center_y),
                    (child.head.x, child.head.center_y),
                )
            )

    max_h = max(cursor_y_by_depth.values()) + MARGIN
    total_w = cursor_x + MARGIN

    return Layout(
        root=root_unit,
        units=every_unit,
        size=(total_w, max_h),
        orientation=TALL,
        layout_type="timeline",
        connectors=connectors,
    )


# ---------------------------------------------------------------------------
# Layout 5: Grid - compact matrix rows
# ---------------------------------------------------------------------------

_GRID_CELL_PAD_X = 18
_GRID_ROW_GAP = 55  # vertical gap between generation rows


def _layout_grid(
    graph: FamilyGraph,
    root: int,
    *,
    focus: int,
    names: dict[int, str],
    font,
) -> Layout | None:
    root_unit, every_unit = _build_units(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
    )
    if root_unit is None:
        return None

    by_depth: dict[int, list[Unit]] = {}
    for unit in every_unit:
        by_depth.setdefault(unit.depth, []).append(unit)

    connectors: list[tuple[tuple[float, float], tuple[float, float]]] = []

    # Place each generation as a horizontal row
    row_y = MARGIN + 10
    max_width = 0

    for depth in sorted(by_depth):
        units = by_depth[depth]
        # Compute total width of this row
        row_w = 0
        for unit in units:
            unit_w = sum(b.width for b in unit.boxes) + 6 * (len(unit.boxes) - 1)
            row_w += unit_w + _GRID_CELL_PAD_X
        row_w -= _GRID_CELL_PAD_X  # no trailing pad

        max_width = max(max_width, row_w)
        cursor_x = MARGIN + 10

        for unit in units:
            for box in unit.boxes:
                box.x = cursor_x
                box.y = row_y
                cursor_x += box.width + 6

            # Partner connectors
            for first, second in zip(unit.boxes, unit.boxes[1:], strict=False):
                connectors.append(
                    (
                        (first.right, first.center_y),
                        (second.x, second.center_y),
                    )
                )

            cursor_x += _GRID_CELL_PAD_X

        row_y += BOX_HEIGHT + _GRID_ROW_GAP

    # Parent-child connectors (vertical drop)
    for unit in every_unit:
        for parent_box, child in unit.children:
            connectors.append(
                (
                    (parent_box.center_x, parent_box.bottom),
                    (child.head.center_x, child.head.y),
                )
            )

    canvas_w = max_width + MARGIN * 2 + 20
    canvas_h = row_y + MARGIN

    return Layout(
        root=root_unit,
        units=every_unit,
        size=(canvas_w, canvas_h),
        orientation=WIDE,
        layout_type="grid",
        connectors=connectors,
    )


# ---------------------------------------------------------------------------
# Layout 6: Constellation - force-directed star map
# ---------------------------------------------------------------------------

_CONST_ITERATIONS = 120
_CONST_REPEL = 8000.0
_CONST_ATTRACT = 0.02
_CONST_DAMPING = 0.92


def _layout_constellation(
    graph: FamilyGraph,
    root: int,
    *,
    focus: int,
    names: dict[int, str],
    font,
) -> Layout | None:
    root_unit, every_unit = _build_units(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
    )
    if root_unit is None:
        return None

    # Collect all boxes and edges
    all_boxes: list[Box] = []
    box_map: dict[int, Box] = {}
    for unit in every_unit:
        for box in unit.boxes:
            all_boxes.append(box)
            box_map[box.person] = box

    # Edges: partner pairs + parent-child
    edges: list[tuple[Box, Box]] = []
    for unit in every_unit:
        for first, second in zip(unit.boxes, unit.boxes[1:], strict=False):
            edges.append((first, second))
        for parent_box, child in unit.children:
            edges.append((parent_box, child.head))

    n = len(all_boxes)
    if n == 0:
        return None

    # Initial positions: spread in a circle
    rng = random.Random(42)  # deterministic seed
    canvas_r = max(300, n * 35)
    positions: dict[int, list[float]] = {}
    for i, box in enumerate(all_boxes):
        angle = 2 * math.pi * i / n + rng.uniform(-0.3, 0.3)
        r = canvas_r * 0.4 * (0.5 + rng.random() * 0.5)
        positions[id(box)] = [canvas_r + r * math.cos(angle), canvas_r + r * math.sin(angle)]

    velocities: dict[int, list[float]] = {id(b): [0.0, 0.0] for b in all_boxes}

    # Force-directed iterations
    for _ in range(_CONST_ITERATIONS):
        # Repulsion between all pairs
        for i in range(n):
            for j in range(i + 1, n):
                bi, bj = all_boxes[i], all_boxes[j]
                pi, pj = positions[id(bi)], positions[id(bj)]
                dx = pi[0] - pj[0]
                dy = pi[1] - pj[1]
                dist_sq = max(1.0, dx * dx + dy * dy)
                dist = math.sqrt(dist_sq)
                force = _CONST_REPEL / dist_sq
                fx, fy = force * dx / dist, force * dy / dist
                velocities[id(bi)][0] += fx
                velocities[id(bi)][1] += fy
                velocities[id(bj)][0] -= fx
                velocities[id(bj)][1] -= fy

        # Attraction along edges
        for ba, bb in edges:
            pa, pb = positions[id(ba)], positions[id(bb)]
            dx = pb[0] - pa[0]
            dy = pb[1] - pa[1]
            dist = max(1.0, math.sqrt(dx * dx + dy * dy))
            force = _CONST_ATTRACT * dist
            fx, fy = force * dx / dist, force * dy / dist
            velocities[id(ba)][0] += fx
            velocities[id(ba)][1] += fy
            velocities[id(bb)][0] -= fx
            velocities[id(bb)][1] -= fy

        # Apply velocities with damping
        for box in all_boxes:
            bid = id(box)
            positions[bid][0] += velocities[bid][0]
            positions[bid][1] += velocities[bid][1]
            velocities[bid][0] *= _CONST_DAMPING
            velocities[bid][1] *= _CONST_DAMPING

    # Normalise positions to fit canvas
    min_x = min(p[0] for p in positions.values())
    min_y = min(p[1] for p in positions.values())
    max_x = max(p[0] for p in positions.values())
    max_y = max(p[1] for p in positions.values())

    # Add padding
    pad = MARGIN + 60
    spread_x = max(1, max_x - min_x)
    spread_y = max(1, max_y - min_y)

    target_w = max(800, int(spread_x * 1.3))
    target_h = max(600, int(spread_y * 1.3))

    for box in all_boxes:
        p = positions[id(box)]
        box.x = int(pad + (p[0] - min_x) / spread_x * (target_w - 2 * pad)) - box.width // 2
        box.y = int(pad + (p[1] - min_y) / spread_y * (target_h - 2 * pad)) - BOX_HEIGHT // 2

    # Build connectors
    connectors: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for ba, bb in edges:
        connectors.append(
            (
                (ba.center_x, ba.center_y),
                (bb.center_x, bb.center_y),
            )
        )

    return Layout(
        root=root_unit,
        units=every_unit,
        size=(target_w, target_h),
        orientation=TALL,
        layout_type="constellation",
        connectors=connectors,
    )


# ---------------------------------------------------------------------------
# Layout 7: Bracket - tournament bracket
# ---------------------------------------------------------------------------

_BRACKET_COL_GAP = 100
_BRACKET_ROW_GAP = 16


def _layout_bracket(
    graph: FamilyGraph,
    root: int,
    *,
    focus: int,
    names: dict[int, str],
    font,
) -> Layout | None:
    root_unit, every_unit = _build_units(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
    )
    if root_unit is None:
        return None

    connectors: list[tuple[tuple[float, float], tuple[float, float]]] = []

    def _count_leaves(unit: Unit) -> int:
        if not unit.children:
            return max(1, len(unit.boxes))
        return sum(_count_leaves(ch) for _, ch in unit.children)

    total_leaves = _count_leaves(root_unit)
    leaf_height = BOX_HEIGHT + _BRACKET_ROW_GAP
    canvas_h = max(400, total_leaves * leaf_height + MARGIN * 2)

    # Column X positions (root on left, children extend right)
    col_x: dict[int, int] = {}
    widest_per_depth: dict[int, int] = {}
    for unit in every_unit:
        for box in unit.boxes:
            widest_per_depth[unit.depth] = max(widest_per_depth.get(unit.depth, 0), box.width)

    cursor_x = MARGIN + 20
    for depth in sorted(widest_per_depth):
        col_x[depth] = cursor_x
        cursor_x += widest_per_depth[depth] + _BRACKET_COL_GAP

    def place(unit: Unit, y_start: float, y_end: float) -> None:
        """Place unit centred vertically in [y_start, y_end]."""
        mid_y = (y_start + y_end) / 2

        x = col_x[unit.depth]
        # Stack boxes vertically in the unit
        total_h = len(unit.boxes) * BOX_HEIGHT + (len(unit.boxes) - 1) * 6
        box_y = mid_y - total_h / 2

        for box in unit.boxes:
            box.x = x
            box.y = int(box_y)
            box_y += BOX_HEIGHT + 6

        # Partner connectors (vertical between stacked boxes)
        for first, second in zip(unit.boxes, unit.boxes[1:], strict=False):
            connectors.append(
                (
                    (first.center_x, first.bottom),
                    (second.center_x, second.y),
                )
            )

        if not unit.children:
            return

        total_child_leaves = sum(_count_leaves(ch) for _, ch in unit.children)
        cursor_y = y_start

        for parent_box, child in unit.children:
            child_leaves = _count_leaves(child)
            child_range = (y_end - y_start) * child_leaves / max(1, total_child_leaves)
            place(child, cursor_y, cursor_y + child_range)

            # Bracket connector: horizontal from parent, then vertical, then horizontal to child
            px = parent_box.right
            py = parent_box.center_y
            cx_mid = (parent_box.right + child.head.x) / 2
            cy = child.head.center_y

            connectors.append(((px, py), (cx_mid, py)))
            connectors.append(((cx_mid, py), (cx_mid, cy)))
            connectors.append(((cx_mid, cy), (child.head.x, cy)))

            cursor_y += child_range

    place(root_unit, float(MARGIN), float(canvas_h - MARGIN))

    canvas_w = cursor_x + MARGIN

    return Layout(
        root=root_unit,
        units=every_unit,
        size=(canvas_w, canvas_h),
        orientation=TALL,
        layout_type="bracket",
        connectors=connectors,
    )


# ---------------------------------------------------------------------------
# Readable household layouts
# ---------------------------------------------------------------------------

_GEN_TITLES = (
    "Founders",
    "Children",
    "Grandchildren",
    "Great-grandchildren",
    "4th generation",
    "5th generation",
    "6th generation",
)

_GEN_ACCENTS_DARK = (
    (232, 180, 92),
    (232, 148, 128),
    (126, 196, 168),
    (130, 176, 232),
    (186, 154, 232),
    (232, 176, 128),
    (118, 196, 196),
)


def _shorten(name: str, limit: int = 16) -> str:
    text = (name or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _initials(name: str) -> str:
    parts = [part for part in (name or "").replace("-", " ").split() if part]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def _gen_title(depth: int, count: int) -> str:
    label = _GEN_TITLES[depth] if 0 <= depth < len(_GEN_TITLES) else f"Generation {depth + 1}"
    noun = "person" if count == 1 else "people"
    return f"{label}  ·  {count} {noun}"


def _relation_label(delta: int) -> str:
    if delta == 0:
        return "You"
    if delta > 0:
        labels = {1: "Child", 2: "Grandchild", 3: "Great-grandchild"}
        return labels.get(delta, f"Descendant ×{delta}")
    up = -delta
    labels = {1: "Parent", 2: "Grandparent", 3: "Great-grandparent"}
    return labels.get(up, f"Ancestor ×{up}")


def _unit_path_to_focus(root_unit: Unit, focus: int) -> list[Unit] | None:
    if any(box.person == focus for box in root_unit.boxes):
        return [root_unit]
    for _, child in root_unit.children:
        found = _unit_path_to_focus(child, focus)
        if found is not None:
            return [root_unit] + found
    return None


def _household_people(unit: Unit, focus: int) -> list[dict]:
    people = []
    for box in unit.boxes:
        people.append(
            {
                "name": _shorten(box.label, 18),
                "initial": _initials(box.label),
                "focus": box.person == focus or box.focus,
            }
        )
    return people


def _child_names(unit: Unit, limit: int = 6) -> list[str]:
    names = [_shorten(child.head.label, 12) for _, child in unit.children]
    if len(names) > limit:
        extra = len(names) - limit
        names = names[:limit] + [f"+{extra}"]
    return names


def _readable_palette(theme: Theme) -> dict:
    """Colours for icicle / sunburst / honeycomb (and other scene layouts).

    Accents are hue-shifted from the saved theme so every premade palette still
    reads as itself. Labels that sit on a cell use the cell fill, not the
    canvas, so light names never land on a light tile.
    """
    background = theme.background
    dark = _luminance(background) < 0.45
    family = _separate_from(theme.box, background, min_delta=0.06)
    you = _separate_from(theme.focus, background, min_delta=0.10)
    title = _ensure_contrast(theme.text, background)
    muted = _ensure_contrast(_mix(title, background, 0.38), background, min_delta=0.20)
    stroke = _separate_from(theme.line, background, min_delta=0.16)
    avatar = _separate_from(_mix(family, background, 0.22), background, min_delta=0.10)
    chip = _mix(background, family, 0.28)
    return {
        "dark": dark,
        "background": background,
        "accents": _theme_accents(theme),
        "title": title,
        "muted": muted,
        "card": family,
        "card_alt": _mix(family, background, 0.12),
        "band": _mix(background, family, 0.16),
        "band_alt": _mix(background, family, 0.08),
        "stroke": stroke,
        "you": you,
        "you_text": _ensure_contrast(theme.focus_text, you),
        "avatar": avatar,
        "avatar_text": _ink_on(avatar),
        "chip": chip,
        "family_text": _ensure_contrast(theme.text, family),
    }


def _readable_layout(
    root_unit: Unit,
    every_unit: list[Unit],
    size: tuple[int, int],
    layout_type: str,
    scene: dict,
) -> Layout:
    width = min(MAX_CANVAS_WIDTH, max(320, size[0]))
    height = min(MAX_CANVAS_HEIGHT, max(240, size[1]))
    return Layout(
        root=root_unit,
        units=every_unit,
        size=(width, height),
        orientation=WIDE,
        layout_type=layout_type,
        scene=scene,
    )


def _layout_lanes(
    graph: FamilyGraph,
    root: int,
    *,
    focus: int,
    names: dict[int, str],
    font,
) -> Layout | None:
    """Generation bands. Couples share one pill. Parent names, not spaghetti."""
    root_unit, every_unit = _build_units(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
    )
    if root_unit is None:
        return None

    name_font = _font(15)
    canvas_w = 1280
    left = 36
    inner_w = canvas_w - left * 2
    y = 86
    bands: list[dict] = []
    cards: list[dict] = []
    labels: list[dict] = []
    by_depth: dict[int, list[Unit]] = {}
    for unit in every_unit:
        by_depth.setdefault(unit.depth, []).append(unit)

    def pill_width(people: list[dict]) -> int:
        width = 16
        for index, person in enumerate(people):
            name_w = _measure_label(person["name"], name_font) - BOX_PADDING_X
            width += 28 + 8 + name_w
            if index < len(people) - 1:
                width += 28
        return max(148, width)

    for depth in sorted(by_depth):
        units = by_depth[depth]
        people_count = sum(len(unit.boxes) for unit in units)
        labels.append(
            {
                "x": left,
                "y": y,
                "text": _gen_title(depth, people_count),
                "size": 15,
                "color": "muted",
            }
        )
        y += 28
        band_top = y - 8
        row_x = left
        row_h = 52
        for unit in units:
            people = _household_people(unit, focus)
            width = min(inner_w, pill_width(people))
            if row_x > left and row_x + width > left + inner_w:
                row_x = left
                y += row_h + 10
            parents = []
            for box in unit.boxes:
                parents.extend(_shorten(names.get(parent, ""), 12) for parent in sorted(graph.parents_of(box.person)))
            unique_parents = [name for name in dict.fromkeys(parents) if name]
            parent_note = ""
            if unique_parents:
                parent_note = "child of " + " & ".join(unique_parents[:2])
            cards.append(
                {
                    "x": row_x,
                    "y": y,
                    "w": width,
                    "h": 44,
                    "depth": depth,
                    "people": people,
                    "meta": parent_note,
                    "kids": [],
                    "kind": "pill",
                }
            )
            row_x += width + 10
        y += row_h + 8
        bands.append({"y": band_top, "h": y - band_top, "depth": depth})
        y += 10

    focus_name = next((box.label for unit in every_unit for box in unit.boxes if box.focus), "Family")
    height = y + 36
    scene = {
        "title": f"{focus_name}'s family",
        "subtitle": f"{len(graph.people)} members  ·  {len(by_depth)} generations  ·  grouped by generation",
        "bands": bands,
        "cards": cards,
        "labels": labels,
        "lines": [],
    }
    return _readable_layout(root_unit, every_unit, (canvas_w, height), "lanes", scene)


def _layout_houses(
    graph: FamilyGraph,
    root: int,
    *,
    focus: int,
    names: dict[int, str],
    font,
) -> Layout | None:
    """Each couple is a house card with their children listed inside."""
    root_unit, every_unit = _build_units(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
    )
    if root_unit is None:
        return None

    canvas_w = 1280
    left = 36
    gap = 14
    cols = 4
    card_w = (canvas_w - left * 2 - gap * (cols - 1)) // cols
    y = 86
    bands: list[dict] = []
    cards: list[dict] = []
    labels: list[dict] = []
    by_depth: dict[int, list[Unit]] = {}
    for unit in every_unit:
        by_depth.setdefault(unit.depth, []).append(unit)

    for depth in sorted(by_depth):
        units = by_depth[depth]
        people_count = sum(len(unit.boxes) for unit in units)
        labels.append(
            {
                "x": left,
                "y": y,
                "text": _gen_title(depth, people_count),
                "size": 15,
                "color": "muted",
            }
        )
        y += 30
        band_top = y - 10
        col = 0
        row_h = 0
        for unit in units:
            kids = _child_names(unit)
            people = _household_people(unit, focus)
            header = 22 + 22 * max(1, len(people))
            kids_h = 26 if kids else 0
            height = header + kids_h + 16
            if col == cols:
                col = 0
                y += row_h + gap
                row_h = 0
            x = left + col * (card_w + gap)
            cards.append(
                {
                    "x": x,
                    "y": y,
                    "w": card_w,
                    "h": height,
                    "depth": depth,
                    "people": people,
                    "meta": "",
                    "kids": kids,
                    "kind": "house",
                }
            )
            row_h = max(row_h, height)
            col += 1
        y += row_h + 18
        bands.append({"y": band_top, "h": y - band_top, "depth": depth})
        y += 8

    focus_name = next((box.label for unit in every_unit for box in unit.boxes if box.focus), "Family")
    scene = {
        "title": f"{focus_name}'s family houses",
        "subtitle": "Each card is a household - partners together, children listed underneath",
        "bands": bands,
        "cards": cards,
        "labels": labels,
        "lines": [],
    }
    return _readable_layout(root_unit, every_unit, (canvas_w, y + 28), "houses", scene)


def _layout_spine(
    graph: FamilyGraph,
    root: int,
    *,
    focus: int,
    names: dict[int, str],
    font,
) -> Layout | None:
    """Your bloodline down the centre. Siblings sit to the side."""
    root_unit, every_unit = _build_units(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
    )
    if root_unit is None:
        return None

    path = _unit_path_to_focus(root_unit, focus) or [root_unit]
    path_ids = {id(unit) for unit in path}
    canvas_w = 1180
    center_x = canvas_w // 2
    y = 90
    cards: list[dict] = []
    labels: list[dict] = []
    lines: list[dict] = []
    focus_index = next(
        (index for index, unit in enumerate(path) if any(box.focus or box.person == focus for box in unit.boxes)),
        len(path) - 1,
    )

    prev_center = None
    sibling_w = 132
    for index, unit in enumerate(path):
        people = _household_people(unit, focus)
        width = 260 if len(people) == 1 else 300
        height = 70
        x = center_x - width // 2
        relation = _relation_label(index - focus_index)
        labels.append(
            {
                "x": x,
                "y": y - 18,
                "text": relation,
                "size": 12,
                "color": "muted",
            }
        )
        cards.append(
            {
                "x": x,
                "y": y,
                "w": width,
                "h": height,
                "depth": unit.depth,
                "people": people,
                "meta": "",
                "kids": [],
                "kind": "spine",
            }
        )
        this_center = (x + width / 2, y)
        if prev_center is not None:
            lines.append(
                {
                    "points": [
                        (prev_center[0], prev_center[1] + 70),
                        (this_center[0], this_center[1]),
                    ]
                }
            )
        prev_center = this_center

        parent = path[index - 1] if index else None
        siblings = []
        if parent is not None:
            siblings = [child for _, child in parent.children if id(child) not in path_ids]
        left_sibs = siblings[:3]
        right_sibs = siblings[3:6]
        extra = max(0, len(siblings) - 6)

        def sibling_card(sib: Unit, sx: int, sy: int) -> dict:
            head = sib.boxes[0] if sib.boxes else sib.head
            return {
                "x": sx,
                "y": sy,
                "w": sibling_w,
                "h": 36,
                "depth": sib.depth,
                "people": [
                    {
                        "name": _shorten(head.label, 12),
                        "initial": _initials(head.label),
                        "focus": False,
                    }
                ],
                "meta": "",
                "kids": [],
                "kind": "pill",
            }

        side_y = y + 6
        for sibling in left_sibs:
            cards.append(sibling_card(sibling, 36, side_y))
            side_y += 42
        side_y = y + 6
        for sibling in right_sibs:
            cards.append(sibling_card(sibling, canvas_w - 36 - sibling_w, side_y))
            side_y += 42
        if extra:
            labels.append(
                {
                    "x": 36,
                    "y": y + height + 6,
                    "text": f"+{extra} more siblings",
                    "size": 11,
                    "color": "muted",
                }
            )
        stack = max(len(left_sibs), len(right_sibs), 1)
        y += max(108, 24 + stack * 42)

    focus_unit = path[focus_index]
    children = [child for _, child in focus_unit.children]
    if children:
        labels.append(
            {
                "x": 36,
                "y": y,
                "text": "Children",
                "size": 15,
                "color": "muted",
            }
        )
        y += 28
        per_row = min(5, max(1, len(children)))
        child_w = min(200, (canvas_w - 72 - 12 * (per_row - 1)) // per_row)
        row_x = 36
        for child in children:
            if row_x + child_w > canvas_w - 36:
                row_x = 36
                y += 56
            cards.append(
                {
                    "x": row_x,
                    "y": y,
                    "w": child_w,
                    "h": 44,
                    "depth": child.depth,
                    "people": _household_people(child, focus),
                    "meta": "",
                    "kids": [],
                    "kind": "pill",
                }
            )
            row_x += child_w + 12
        y += 60

    focus_name = next(
        (box.label for unit in path for box in unit.boxes if box.focus or box.person == focus),
        "You",
    )
    scene = {
        "title": f"{focus_name}'s lineage",
        "subtitle": "Your direct line down the middle  ·  siblings sit to the sides",
        "bands": [],
        "cards": cards,
        "labels": labels,
        "lines": lines,
    }
    return _readable_layout(root_unit, every_unit, (canvas_w, y + 36), "spine", scene)


def _layout_roster(
    graph: FamilyGraph,
    root: int,
    *,
    focus: int,
    names: dict[int, str],
    font,
) -> Layout | None:
    """Wedding-program directory. No graph lines at all."""
    root_unit, every_unit = _build_units(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
    )
    if root_unit is None:
        return None

    canvas_w = 1100
    left = 48
    col_w = (canvas_w - left * 2 - 36) // 2
    y = 86
    cards: list[dict] = []
    labels: list[dict] = []
    bands: list[dict] = []
    by_depth: dict[int, list[Unit]] = {}
    for unit in every_unit:
        by_depth.setdefault(unit.depth, []).append(unit)

    for depth in sorted(by_depth):
        units = by_depth[depth]
        people_count = sum(len(unit.boxes) for unit in units)
        band_top = y
        labels.append(
            {
                "x": left,
                "y": y,
                "text": _gen_title(depth, people_count).upper(),
                "size": 13,
                "color": "muted",
            }
        )
        y += 30
        col_y = [y, y]
        for index, unit in enumerate(units):
            col = index % 2
            people = _household_people(unit, focus)
            kids = _child_names(unit, limit=8)
            height = 28 + (18 if kids else 0)
            cards.append(
                {
                    "x": left + col * (col_w + 36),
                    "y": col_y[col],
                    "w": col_w,
                    "h": height,
                    "depth": depth,
                    "people": people,
                    "meta": "",
                    "kids": kids,
                    "kind": "roster",
                }
            )
            col_y[col] += height + 8
        y = max(col_y) + 18
        bands.append({"y": band_top - 6, "h": y - band_top, "depth": depth})
        y += 6

    focus_name = next((box.label for unit in every_unit for box in unit.boxes if box.focus), "Family")
    scene = {
        "title": f"{focus_name}'s family directory",
        "subtitle": f"{len(graph.people)} members  ·  read it like a guest list",
        "bands": bands,
        "cards": cards,
        "labels": labels,
        "lines": [],
    }
    return _readable_layout(root_unit, every_unit, (canvas_w, y + 28), "roster", scene)


def _layout_lineage(
    graph: FamilyGraph,
    root: int,
    *,
    focus: int,
    names: dict[int, str],
    font,
) -> Layout | None:
    """Only the path from the founders to you, labelled by relation."""
    root_unit, every_unit = _build_units(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
    )
    if root_unit is None:
        return None

    path = _unit_path_to_focus(root_unit, focus) or [root_unit]
    focus_index = next(
        (index for index, unit in enumerate(path) if any(box.focus or box.person == focus for box in unit.boxes)),
        len(path) - 1,
    )
    canvas_w = 720
    y = 92
    cards: list[dict] = []
    labels: list[dict] = []
    lines: list[dict] = []
    prev_bottom = None

    for index, unit in enumerate(path):
        people = _household_people(unit, focus)
        relation = _relation_label(index - focus_index)
        labels.append(
            {
                "x": 48,
                "y": y,
                "text": relation.upper(),
                "size": 12,
                "color": "muted",
            }
        )
        y += 22
        height = 28 + 26 * max(1, len(people))
        if index == focus_index and _child_names(unit, limit=5):
            height += 24
        cards.append(
            {
                "x": 48,
                "y": y,
                "w": canvas_w - 96,
                "h": height,
                "depth": unit.depth,
                "people": people,
                "meta": "",
                "kids": _child_names(unit, limit=5) if index == focus_index else [],
                "kind": "lineage",
            }
        )
        if prev_bottom is not None:
            lines.append(
                {
                    "points": [
                        (canvas_w / 2, prev_bottom),
                        (canvas_w / 2, y),
                    ]
                }
            )
        prev_bottom = y + height
        y += height + 28

    focus_name = next(
        (box.label for unit in path for box in unit.boxes if box.focus or box.person == focus),
        "You",
    )
    scene = {
        "title": f"How {focus_name} is related",
        "subtitle": "Founders at the top  ·  you in the middle  ·  skip the cousins",
        "bands": [],
        "cards": cards,
        "labels": labels,
        "lines": lines,
    }
    return _readable_layout(root_unit, every_unit, (canvas_w, y + 24), "lineage", scene)


# ---------------------------------------------------------------------------
# Connected family charts (every marriage + parent/child edge is drawn)
# ---------------------------------------------------------------------------

_LINK_CARD_W = 148
_LINK_SIBLING = 14
_LINK_COL_GAP = 86
_LINK_TOP = 108
_LINK_LEFT = 36
_LINK_BUS = 28


def _link_card_h(unit: Unit) -> int:
    return 16 + 22 * max(1, len(unit.boxes)) + 8


def _measure_linked_tall(unit: Unit) -> None:
    """Span is vertical: children stack under each other in the next column."""
    unit.own_span = _link_card_h(unit)
    for _, child in unit.children:
        _measure_linked_tall(child)
    if unit.children:
        unit.children_span = sum(child.span for _, child in unit.children) + _LINK_SIBLING * (len(unit.children) - 1)
    else:
        unit.children_span = 0
    unit.span = max(unit.own_span, unit.children_span)


def _place_linked_tall(unit: Unit, start_y: int, col_x: dict[int, int]) -> None:
    unit._w = _LINK_CARD_W
    unit._h = _link_card_h(unit)
    unit._x = col_x[unit.depth]
    unit._y = start_y + (unit.span - unit._h) // 2
    cursor = start_y + (unit.span - unit.children_span) // 2
    for _, child in unit.children:
        _place_linked_tall(child, cursor, col_x)
        cursor += child.span + _LINK_SIBLING


def _measure_linked_wide(unit: Unit) -> None:
    """Span is horizontal: children sit side by side on the next row."""
    unit.own_span = _LINK_CARD_W
    for _, child in unit.children:
        _measure_linked_wide(child)
    if unit.children:
        unit.children_span = sum(child.span for _, child in unit.children) + _LINK_SIBLING * (len(unit.children) - 1)
    else:
        unit.children_span = 0
    unit.span = max(unit.own_span, unit.children_span)


def _place_linked_wide(unit: Unit, start_x: int, origin_y: int, row_gap: int) -> None:
    unit._w = _LINK_CARD_W
    unit._h = _link_card_h(unit)
    unit._x = start_x + (unit.span - unit._w) // 2
    unit._y = origin_y + unit.depth * (_link_card_h(unit) + row_gap)
    # depth-relative: caller should pass origin and we need depth relative to clan root
    cursor = start_x + (unit.span - unit.children_span) // 2
    for _, child in unit.children:
        _place_linked_wide(child, cursor, origin_y, row_gap)
        cursor += child.span + _LINK_SIBLING


def _place_clan_wide(unit: Unit, start_x: int, y: int, row_h: int, row_gap: int, local_depth: int = 0) -> None:
    unit._w = _LINK_CARD_W
    unit._h = _link_card_h(unit)
    unit._x = start_x + (unit.span - unit._w) // 2
    unit._y = y
    cursor = start_x + (unit.span - unit.children_span) // 2
    child_y = y + row_h + row_gap
    for _, child in unit.children:
        _place_clan_wide(child, cursor, child_y, row_h, row_gap, local_depth + 1)
        cursor += child.span + _LINK_SIBLING


def _assign_clans(root_unit: Unit) -> None:
    root_unit._clan = 0

    def paint(unit: Unit, clan: int) -> None:
        unit._clan = clan
        for _, grand in unit.children:
            paint(grand, clan)

    for index, (_, child) in enumerate(root_unit.children):
        paint(child, index + 1)


def _linked_card(unit: Unit, focus: int) -> dict:
    people = _household_people(unit, focus)
    for person in people:
        person["name"] = _shorten(person["name"], 12)
    return {
        "x": unit._x,
        "y": unit._y,
        "w": unit._w,
        "h": unit._h,
        "depth": unit.depth,
        "clan": getattr(unit, "_clan", unit.depth),
        "people": people,
        "meta": "",
        "kids": [],
        "kind": "house",
    }


def _linked_connectors_right(unit: Unit, accents) -> list[dict]:
    """Parent column on the left, children to the right."""
    lines: list[dict] = []
    clan = getattr(unit, "_clan", 0)
    accent = accents[int(clan) % len(accents)]
    kids = [child for _, child in unit.children]
    if kids:
        parent_x = unit._x + unit._w
        parent_y = unit._y + unit._h / 2
        bus_x = parent_x + _LINK_BUS
        ys = [child._y + child._h / 2 for child in kids]
        if len(kids) == 1 and abs(ys[0] - parent_y) < 4:
            lines.append(
                {
                    "points": [(parent_x, parent_y), (kids[0]._x, ys[0])],
                    "fill": accent,
                    "width": 1.8,
                }
            )
        else:
            lines.append({"points": [(parent_x, parent_y), (bus_x, parent_y)], "fill": accent, "width": 1.8})
            if len(ys) > 1:
                lines.append(
                    {
                        "points": [(bus_x, min(ys)), (bus_x, max(ys))],
                        "fill": accent,
                        "width": 1.8,
                    }
                )
            for child, child_y in zip(kids, ys, strict=False):
                lines.append(
                    {
                        "points": [(bus_x, child_y), (child._x, child_y)],
                        "fill": accent,
                        "width": 1.8,
                    }
                )
    for _, child in unit.children:
        lines.extend(_linked_connectors_right(child, accents))
    return lines


def _linked_connectors_down(unit: Unit, accents) -> list[dict]:
    """Parent on top, children below."""
    lines: list[dict] = []
    clan = getattr(unit, "_clan", 0)
    accent = accents[int(clan) % len(accents)]
    kids = [child for _, child in unit.children]
    if kids:
        parent_x = unit._x + unit._w / 2
        parent_y = unit._y + unit._h
        bus_y = parent_y + _LINK_BUS
        xs = [child._x + child._w / 2 for child in kids]
        if len(kids) == 1 and abs(xs[0] - parent_x) < 4:
            lines.append(
                {
                    "points": [(parent_x, parent_y), (xs[0], kids[0]._y)],
                    "fill": accent,
                    "width": 1.8,
                }
            )
        else:
            lines.append({"points": [(parent_x, parent_y), (parent_x, bus_y)], "fill": accent, "width": 1.8})
            if len(xs) > 1:
                lines.append(
                    {
                        "points": [(min(xs), bus_y), (max(xs), bus_y)],
                        "fill": accent,
                        "width": 1.8,
                    }
                )
            for child, child_x in zip(kids, xs, strict=False):
                lines.append(
                    {
                        "points": [(child_x, bus_y), (child_x, child._y)],
                        "fill": accent,
                        "width": 1.8,
                    }
                )
    for _, child in unit.children:
        lines.extend(_linked_connectors_down(child, accents))
    return lines


def _layout_river(
    graph: FamilyGraph,
    root: int,
    *,
    focus: int,
    names: dict[int, str],
    font,
) -> Layout | None:
    """Generations as columns (left → right). Every parent and marriage link is drawn."""
    root_unit, every_unit = _build_units(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
    )
    if root_unit is None:
        return None

    _measure_linked_tall(root_unit)
    _assign_clans(root_unit)

    deepest = max(unit.depth for unit in every_unit)
    col_x = {depth: _LINK_LEFT + 8 + depth * (_LINK_CARD_W + _LINK_COL_GAP) for depth in range(deepest + 1)}
    _place_linked_tall(root_unit, _LINK_TOP + 28, col_x)

    min_y = min(unit._y for unit in every_unit)
    if min_y < _LINK_TOP + 28:
        delta = _LINK_TOP + 28 - min_y
        for unit in every_unit:
            unit._y += delta

    cards = [_linked_card(unit, focus) for unit in every_unit]
    lines = _linked_connectors_right(root_unit, _GEN_ACCENTS_DARK)
    labels = []
    bands = []
    height = max(unit._y + unit._h for unit in every_unit) + 36
    width = col_x[deepest] + _LINK_CARD_W + _LINK_LEFT

    for depth, x in col_x.items():
        count = sum(len(unit.boxes) for unit in every_unit if unit.depth == depth)
        title = _GEN_TITLES[depth] if depth < len(_GEN_TITLES) else f"Gen {depth + 1}"
        bands.append(
            {"x": x - 16, "y": _LINK_TOP - 8, "w": _LINK_CARD_W + 32, "h": height - (_LINK_TOP - 8), "depth": depth}
        )
        labels.append({"x": x, "y": 72, "text": title, "size": 13, "color": "muted"})
        labels.append({"x": x, "y": 88, "text": f"{count} people", "size": 11, "color": "muted"})

    focus_name = next((box.label for unit in every_unit for box in unit.boxes if box.focus), "Family")
    scene = {
        "title": f"{focus_name}'s family tree",
        "subtitle": f"{len(graph.people)} members  ·  couples share a card  ·  lines are parents to children",
        "bands": [],  # vertical columns drawn via labels; skip full-width bands
        "cards": cards,
        "labels": labels,
        "lines": lines,
        "columns": bands,
    }
    return _readable_layout(root_unit, every_unit, (int(width), int(height)), "river", scene)


def _place_clan_tall(unit: Unit, start_y: int, origin_x: int, root_depth: int, col_gap: int) -> None:
    local = unit.depth - root_depth
    unit._w = _LINK_CARD_W
    unit._h = _link_card_h(unit)
    unit._x = origin_x + local * (_LINK_CARD_W + col_gap)
    unit._y = start_y + (unit.span - unit._h) // 2
    cursor = start_y + (unit.span - unit.children_span) // 2
    for _, child in unit.children:
        _place_clan_tall(child, cursor, origin_x, root_depth, col_gap)
        cursor += child.span + _LINK_SIBLING


def _layout_clans(
    graph: FamilyGraph,
    root: int,
    *,
    focus: int,
    names: dict[int, str],
    font,
) -> Layout | None:
    """Founders on top, each branch is a connected mini-tree in a grid."""
    root_unit, every_unit = _build_units(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
    )
    if root_unit is None:
        return None

    _assign_clans(root_unit)
    clans = [child for _, child in root_unit.children]
    for child in clans:
        _measure_linked_tall(child)

    cols = 3 if len(clans) > 2 else max(1, len(clans))
    clan_col_gap = 64
    clan_gap_x = 56
    clan_gap_y = 48

    def clan_width(unit: Unit) -> int:
        deepest = 0

        def walk(node: Unit, depth: int) -> None:
            nonlocal deepest
            deepest = max(deepest, depth)
            for _, child in node.children:
                walk(child, depth + 1)

        walk(unit, 0)
        return (deepest + 1) * _LINK_CARD_W + deepest * clan_col_gap

    cell_w = max((clan_width(child) for child in clans), default=_LINK_CARD_W) + 24
    cell_h = max((child.span for child in clans), default=_link_card_h(root_unit)) + 36

    root_unit._w = _LINK_CARD_W
    root_unit._h = _link_card_h(root_unit)
    grid_w = cols * cell_w + max(0, cols - 1) * clan_gap_x
    canvas_w = max(grid_w, _LINK_CARD_W) + _LINK_LEFT * 2
    root_unit._x = (canvas_w - _LINK_CARD_W) // 2
    root_unit._y = _LINK_TOP

    grid_top = root_unit._y + root_unit._h + 70
    grid_left = max(_LINK_LEFT, (canvas_w - grid_w) // 2)
    accents = _GEN_ACCENTS_DARK
    lines: list[dict] = []

    for index, child in enumerate(clans):
        row, col = divmod(index, cols)
        origin_x = grid_left + col * (cell_w + clan_gap_x)
        origin_y = grid_top + row * (cell_h + clan_gap_y)
        _place_clan_tall(child, origin_y, origin_x, child.depth, clan_col_gap)
        gutter_x = origin_x - 18
        accent = accents[getattr(child, "_clan", index + 1) % len(accents)]
        rx = root_unit._x + root_unit._w / 2
        ry = root_unit._y + root_unit._h
        bus_y = ry + 26
        cy = child._y + child._h / 2
        lines.append(
            {
                "points": [
                    (rx, ry),
                    (rx, bus_y),
                    (gutter_x, bus_y),
                    (gutter_x, cy),
                    (child._x, cy),
                ],
                "fill": accent,
                "width": 1.8,
            }
        )
        lines.extend(_linked_connectors_right(child, accents))

    cards = [_linked_card(unit, focus) for unit in every_unit]
    labels = []
    for child in clans:
        head = child.boxes[0] if child.boxes else child.head
        labels.append(
            {
                "x": child._x,
                "y": child._y - 18,
                "text": f"{_shorten(head.label, 14)}'s line",
                "size": 12,
                "color": "muted",
            }
        )

    max_x = max(unit._x + unit._w for unit in every_unit)
    max_y = max(unit._y + unit._h for unit in every_unit)
    focus_name = next((box.label for unit in every_unit for box in unit.boxes if box.focus), "Family")
    scene = {
        "title": f"{focus_name}'s family",
        "subtitle": "Founders at the top  ·  each branch is a full connected tree  ·  colors follow the line",
        "bands": [],
        "cards": cards,
        "labels": labels,
        "lines": lines,
    }
    return _readable_layout(
        root_unit,
        every_unit,
        (int(max(canvas_w, max_x + _LINK_LEFT)), int(max_y + 40)),
        "clans",
        scene,
    )


def _geo_step(shape: str, radius: float) -> tuple[float, float, float]:
    """Return (center_dx, node_h, visual_radius) for a person tile."""
    if shape == "hex":
        return radius * math.sqrt(3), radius * 2.0, radius
    if shape == "bubble":
        return radius * 1.62, radius * 2.0, radius
    return radius * 1.85, radius * 2.0, radius


def _place_geometry(
    root_unit: Unit,
    every_unit: list[Unit],
    *,
    shape: str,
    radius: float,
    focus: int,
    people_count: int,
    title: str,
    subtitle: str,
) -> tuple[list[dict], list[dict], list[dict], tuple[int, int]]:
    dx, node_h, rad = _geo_step(shape, radius)
    row_gap = 66 if shape == "hex" else 52
    top = 108
    left = 48

    def measure(unit: Unit) -> None:
        count = max(1, len(unit.boxes))
        unit.own_span = dx * (count - 1) + dx
        for _, child in unit.children:
            measure(child)
        if unit.children:
            unit.children_span = sum(child.span for _, child in unit.children) + 18 * (len(unit.children) - 1)
        else:
            unit.children_span = 0
        unit.span = max(unit.own_span, unit.children_span)

    measure(root_unit)

    max_width = 1680
    if root_unit.span + left * 2 > max_width:
        shrink = max_width / (root_unit.span + left * 2)
        radius = max(18, radius * shrink)
        dx, node_h, rad = _geo_step(shape, radius)
        row_gap = rad * 2 + (22 if shape == "hex" else 14)
        measure(root_unit)

    def place(unit: Unit, start_x: float) -> None:
        stagger = dx * 0.5 if shape == "hex" and unit.depth % 2 else 0
        y = top + unit.depth * (node_h + row_gap) + rad
        cursor = start_x + (unit.span - unit.own_span) / 2 + stagger
        for box in unit.boxes:
            box._cx = cursor + dx / 2
            box._cy = y
            cursor += dx
        child_x = start_x + (unit.span - unit.children_span) / 2
        for _, child in unit.children:
            place(child, child_x)
            child_x += child.span + 18

    place(root_unit, left)
    _assign_clans(root_unit)

    min_x = min(box._cx for unit in every_unit for box in unit.boxes)
    shift = left + rad - min_x
    if abs(shift) > 1:
        for unit in every_unit:
            for box in unit.boxes:
                box._cx += shift

    cards: list[dict] = []
    for unit in every_unit:
        for box in unit.boxes:
            person = {
                "name": _shorten(box.label, 12),
                "initial": _initials(box.label),
                "focus": box.focus or box.person == focus,
            }
            cards.append(
                {
                    "kind": shape,
                    "cx": box._cx,
                    "cy": box._cy,
                    "radius": rad,
                    "x": box._cx - rad,
                    "y": box._cy - rad,
                    "w": rad * 2,
                    "h": rad * 2,
                    "depth": unit.depth,
                    "clan": getattr(unit, "_clan", unit.depth),
                    "people": [person],
                    "meta": "",
                    "kids": [],
                }
            )

    lines: list[dict] = []
    for unit in every_unit:
        clan = int(getattr(unit, "_clan", 0))
        for first, second in zip(unit.boxes, unit.boxes[1:], strict=False):
            lines.append(
                {
                    "points": [(first._cx, first._cy), (second._cx, second._cy)],
                    "clan": clan,
                    "width": 3.2 if shape == "bubble" else 2.6,
                    "alpha": 210,
                }
            )
        kids = [(parent, child) for parent, child in unit.children]
        if kids:
            parent_box = kids[0][0]
            bus_y = parent_box._cy + rad + 18
            child_pts = []
            for parent_box, child in kids:
                target = child.head
                child_pts.append((target._cx, target._cy - rad, parent_box, child))
            xs = [pt[0] for pt in child_pts]
            origin_x = kids[0][0]._cx
            origin_y = kids[0][0]._cy + rad * 0.72
            if len(child_pts) == 1 and abs(xs[0] - origin_x) < 6:
                lines.append(
                    {
                        "points": [(origin_x, origin_y), (xs[0], child_pts[0][1])],
                        "clan": clan,
                        "width": 1.9,
                    }
                )
            else:
                lines.append(
                    {
                        "points": [(origin_x, origin_y), (origin_x, bus_y)],
                        "clan": clan,
                        "width": 1.9,
                    }
                )
                if len(xs) > 1:
                    lines.append(
                        {
                            "points": [(min(xs), bus_y), (max(xs), bus_y)],
                            "clan": clan,
                            "width": 1.9,
                        }
                    )
                for cx, top_y, *_rest in child_pts:
                    lines.append(
                        {
                            "points": [(cx, bus_y), (cx, top_y)],
                            "clan": clan,
                            "width": 1.9,
                        }
                    )

    labels = []
    deepest = max(unit.depth for unit in every_unit)
    for depth in range(deepest + 1):
        y = top + depth * (node_h + row_gap) - 6
        title_g = _GEN_TITLES[depth] if depth < len(_GEN_TITLES) else f"Gen {depth + 1}"
        labels.append({"x": 16, "y": y, "text": title_g, "size": 12, "color": "muted"})

    max_x = max(box._cx + rad for unit in every_unit for box in unit.boxes)
    max_y = max(box._cy + rad + 22 for unit in every_unit for box in unit.boxes)
    size = (int(max_x + left), int(max_y + 28))
    return cards, lines, labels, size


def _layout_shaped(
    graph: FamilyGraph,
    root: int,
    *,
    focus: int,
    names: dict[int, str],
    font,
    shape: str,
    radius: float,
    title_kind: str,
    subtitle: str,
) -> Layout | None:
    root_unit, every_unit = _build_units(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
    )
    if root_unit is None:
        return None
    focus_name = next((box.label for unit in every_unit for box in unit.boxes if box.focus), "Family")
    cards, lines, labels, size = _place_geometry(
        root_unit,
        every_unit,
        shape=shape,
        radius=radius,
        focus=focus,
        people_count=len(graph.people),
        title="",
        subtitle="",
    )
    scene = {
        "title": f"{focus_name}'s {title_kind}",
        "subtitle": f"{len(graph.people)} members  ·  {subtitle}",
        "bands": [],
        "cards": cards,
        "labels": labels,
        "lines": lines,
    }
    return _readable_layout(root_unit, every_unit, size, shape if shape != "hex" else "honeycomb", scene)


def _layout_honeycomb(graph, root, *, focus, names, font):
    """Same tidy-tree as original, drawn as hex cells so a large family still reads."""
    layout = _layout_tree(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
        orientation=TALL,
    )
    if layout is None:
        return None
    _assign_clans(layout.root)
    layout.layout_type = "honeycomb"
    return layout


def _layout_bubbles(graph, root, *, focus, names, font):
    return _layout_shaped(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
        shape="bubble",
        radius=30,
        title_kind="bubbles",
        subtitle="each circle is a person  ·  overlapping circles are married",
    )


def _layout_mosaic(graph, root, *, focus, names, font):
    return _layout_shaped(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
        shape="diamond",
        radius=30,
        title_kind="mosaic",
        subtitle="isometric tiles  ·  every marriage and parent link is drawn",
    )


def _tag_parents(unit: Unit, parent: Unit | None = None) -> None:
    unit._parent = parent
    for _, child in unit.children:
        _tag_parents(child, unit)


def _leaf_weight(unit: Unit) -> int:
    if not unit.children:
        return 1
    return sum(_leaf_weight(child) for _, child in unit.children)


def _couple_label(unit: Unit, limit: int = 18) -> str:
    names = [_shorten(box.label, limit) for box in unit.boxes]
    if len(names) >= 2:
        return f"{names[0]}  &  {names[1]}"
    return names[0] if names else "?"


def _layout_icicle(
    graph: FamilyGraph,
    root: int,
    *,
    focus: int,
    names: dict[int, str],
    font,
) -> Layout | None:
    """No lines. Generation = column. Parent = the bar you sit inside of."""
    root_unit, every_unit = _build_units(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
    )
    if root_unit is None:
        return None
    _assign_clans(root_unit)
    _tag_parents(root_unit)

    col_w = 158
    col_gap = 10
    top = 118
    leaf_h = 30
    total_h = max(360, _leaf_weight(root_unit) * leaf_h)

    def place(unit: Unit, y: float, height: float) -> None:
        unit._x = 28 + unit.depth * (col_w + col_gap)
        unit._y = y
        unit._w = col_w
        unit._h = height
        if not unit.children:
            return
        total = max(1, _leaf_weight(unit))
        cursor = y
        for _, child in unit.children:
            child_h = height * _leaf_weight(child) / total
            place(child, cursor, child_h)
            cursor += child_h

    place(root_unit, top, total_h)

    cards = []
    for unit in every_unit:
        cards.append(
            {
                "kind": "icicle",
                "x": unit._x,
                "y": unit._y,
                "w": unit._w,
                "h": max(18, unit._h - 3),
                "depth": unit.depth,
                "clan": getattr(unit, "_clan", unit.depth),
                "people": _household_people(unit, focus),
                "label": _couple_label(unit, 14),
                "meta": "",
                "kids": [],
            }
        )

    labels = []
    deepest = max(unit.depth for unit in every_unit)
    for depth in range(deepest + 1):
        x = 28 + depth * (col_w + col_gap)
        title = _GEN_TITLES[depth] if depth < len(_GEN_TITLES) else f"Gen {depth + 1}"
        labels.append({"x": x, "y": 76, "text": title, "size": 13, "color": "muted"})

    focus_name = next((box.label for unit in every_unit for box in unit.boxes if box.focus), "Family")
    width = 28 + (deepest + 1) * (col_w + col_gap) + 20
    height = top + total_h + 36
    scene = {
        "title": f"{focus_name}'s family",
        "subtitle": "No lines  ·  column = generation  ·  you sit inside your parent  ·  one cell = a couple",
        "bands": [],
        "cards": cards,
        "labels": labels,
        "lines": [],
    }
    return _readable_layout(root_unit, every_unit, (int(width), int(height)), "icicle", scene)


def _layout_sunburst(
    graph: FamilyGraph,
    root: int,
    *,
    focus: int,
    names: dict[int, str],
    font,
) -> Layout | None:
    """No lines. Ring = generation. Slice of a ring = whose child you are."""
    root_unit, every_unit = _build_units(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
    )
    if root_unit is None:
        return None
    _assign_clans(root_unit)
    _tag_parents(root_unit)

    inner = 54
    ring = 72
    ring_gap = 5
    deepest = max(unit.depth for unit in every_unit)

    def assign(unit: Unit, a0: float, a1: float) -> None:
        unit._a0 = a0
        unit._a1 = a1
        if not unit.children:
            return
        total = max(1, _leaf_weight(unit))
        cursor = a0
        span = a1 - a0
        for _, child in unit.children:
            step = span * _leaf_weight(child) / total
            assign(child, cursor, cursor + step)
            cursor += step

    assign(root_unit, -90.0, 270.0)

    r_max = inner + (deepest + 1) * (ring + ring_gap)
    canvas = int(r_max * 2 + 120)
    cx = canvas / 2
    cy = canvas / 2 + 16

    cards = []
    for unit in every_unit:
        r0 = inner + unit.depth * (ring + ring_gap)
        r1 = r0 + ring
        cards.append(
            {
                "kind": "wedge",
                "cx": cx,
                "cy": cy,
                "r0": r0,
                "r1": r1,
                "a0": unit._a0,
                "a1": unit._a1,
                "x": 0,
                "y": 0,
                "w": 1,
                "h": 1,
                "depth": unit.depth,
                "clan": getattr(unit, "_clan", unit.depth),
                "people": _household_people(unit, focus),
                "label": _couple_label(unit, 12),
                "meta": "",
                "kids": [],
            }
        )

    labels = []
    for depth in range(deepest + 1):
        title = _GEN_TITLES[depth] if depth < len(_GEN_TITLES) else f"Gen {depth + 1}"
        labels.append(
            {
                "x": 24,
                "y": 76 + depth * 18,
                "text": f"{title}",
                "size": 12,
                "color": "muted",
            }
        )

    focus_name = next((box.label for unit in every_unit for box in unit.boxes if box.focus), "Family")
    scene = {
        "title": f"{focus_name}'s family",
        "subtitle": "No lines  ·  ring = generation  ·  a slice sits inside its parent  ·  one wedge = a couple",
        "bands": [],
        "cards": cards,
        "labels": labels,
        "lines": [],
    }
    return _readable_layout(root_unit, every_unit, (canvas, canvas + 20), "sunburst", scene)


def _layout_shelves(
    graph: FamilyGraph,
    root: int,
    *,
    focus: int,
    names: dict[int, str],
    font,
) -> Layout | None:
    """No lines. Shelf = generation. Cluster heading = whose children. Chip = couple."""
    root_unit, every_unit = _build_units(
        graph,
        root,
        focus=focus,
        names=names,
        font=font,
    )
    if root_unit is None:
        return None
    _assign_clans(root_unit)
    _tag_parents(root_unit)

    canvas_w = 1080
    left = 36
    chip_w = 168
    chip_h = 52
    gap = 10
    y = 96
    cards: list[dict] = []
    labels: list[dict] = []
    bands: list[dict] = []

    by_depth: dict[int, list[Unit]] = {}
    for unit in every_unit:
        by_depth.setdefault(unit.depth, []).append(unit)

    for depth in sorted(by_depth):
        units = by_depth[depth]
        title = _GEN_TITLES[depth] if depth < len(_GEN_TITLES) else f"Gen {depth + 1}"
        people_n = sum(len(unit.boxes) for unit in units)
        labels.append(
            {
                "x": left,
                "y": y,
                "text": f"{title.upper()}  ·  {people_n} people",
                "size": 14,
                "color": "muted",
            }
        )
        y += 28
        band_top = y - 8

        groups: dict[int, tuple[Unit | None, list[Unit]]] = {}
        order: list[int] = []
        for unit in units:
            parent = getattr(unit, "_parent", None)
            key = id(parent) if parent is not None else 0
            if key not in groups:
                groups[key] = (parent, [])
                order.append(key)
            groups[key][1].append(unit)

        for key in order:
            parent, members = groups[key]
            if parent is not None:
                labels.append(
                    {
                        "x": left,
                        "y": y,
                        "text": f"children of  {_couple_label(parent, 16)}",
                        "size": 12,
                        "color": "muted",
                    }
                )
                y += 22
            row_x = left
            row_h = chip_h
            for unit in members:
                if row_x + chip_w > canvas_w - left:
                    row_x = left
                    y += row_h + gap
                cards.append(
                    {
                        "kind": "house",
                        "x": row_x,
                        "y": y,
                        "w": chip_w,
                        "h": chip_h,
                        "depth": unit.depth,
                        "clan": getattr(unit, "_clan", unit.depth),
                        "people": _household_people(unit, focus),
                        "meta": "",
                        "kids": [],
                    }
                )
                row_x += chip_w + gap
            y += row_h + 16
        bands.append({"y": band_top, "h": y - band_top, "depth": depth})
        y += 8

    focus_name = next((box.label for unit in every_unit for box in unit.boxes if box.focus), "Family")
    scene = {
        "title": f"{focus_name}'s family",
        "subtitle": "No lines  ·  shelf = generation  ·  heading = whose children  ·  chip = a couple",
        "bands": bands,
        "cards": cards,
        "labels": labels,
        "lines": [],
    }
    return _readable_layout(root_unit, every_unit, (canvas_w, y + 28), "shelves", scene)


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------


def _stroke_rounded(
    draw: ImageDraw.ImageDraw,
    points: list[tuple[float, float]],
    *,
    fill,
    width: int,
    radius: float,
    scale: int,
) -> None:
    """Orthogonal polyline with quarter-circle corners.

    Routing stays axis-aligned so a wide family still reads; only the 90-degree
    joints are softened. Colinear vertices are skipped, so an only-child sitting
    directly under its parent is still one straight line.
    """
    cleaned: list[tuple[float, float]] = []
    for point in points:
        if not cleaned or cleaned[-1] != point:
            cleaned.append(point)
    if len(cleaned) < 2:
        return

    def length(a: tuple[float, float], b: tuple[float, float]) -> float:
        return math.hypot(b[0] - a[0], b[1] - a[1])

    def toward(origin: tuple[float, float], dest: tuple[float, float], travel: float) -> tuple[float, float]:
        span = length(origin, dest)
        if span == 0:
            return origin
        t = min(travel / span, 1.0)
        return (origin[0] + (dest[0] - origin[0]) * t, origin[1] + (dest[1] - origin[1]) * t)

    def pixel(point: tuple[float, float]) -> tuple[float, float]:
        return (point[0] * scale, point[1] * scale)

    if len(cleaned) == 2 or radius < 1:
        draw.line([pixel(cleaned[0]), pixel(cleaned[1])], fill=fill, width=width)
        return

    path: list[tuple[float, float]] = [cleaned[0]]
    for i in range(1, len(cleaned) - 1):
        prev, corner, nxt = cleaned[i - 1], cleaned[i], cleaned[i + 1]
        incoming = length(prev, corner)
        outgoing = length(corner, nxt)
        bend = min(radius, incoming / 2, outgoing / 2)
        if bend < 1:
            path.append(corner)
            continue

        start = toward(corner, prev, bend)
        end = toward(corner, nxt, bend)
        centre = (start[0] + end[0] - corner[0], start[1] + end[1] - corner[1])
        a0 = math.atan2(start[1] - centre[1], start[0] - centre[0])
        a1 = math.atan2(end[1] - centre[1], end[0] - centre[0])
        delta = (a1 - a0 + math.pi) % (2 * math.pi) - math.pi
        steps = max(12, int(abs(delta) / (math.pi / 32)))
        path.append(start)
        for step in range(1, steps):
            angle = a0 + delta * (step / steps)
            path.append(
                (
                    centre[0] + bend * math.cos(angle),
                    centre[1] + bend * math.sin(angle),
                )
            )
        path.append(end)
    path.append(cleaned[-1])

    draw.line([pixel(point) for point in path], fill=fill, width=width, joint="curve")


def _paint_box(
    draw: ImageDraw.ImageDraw,
    box: Box,
    theme: Theme,
    font,
    scale: int,
) -> None:
    """Draw a classic rounded-rectangle node."""

    def px(value: float) -> int:
        return int(round(value * scale))

    x1, y1 = px(box.x), px(box.y)
    x2, y2 = px(box.right), px(box.bottom)
    fill_col = theme.focus if box.focus else theme.box
    text_col = _ensure_contrast(
        theme.focus_text if box.focus else theme.text,
        fill_col,
    )

    corner = max(1, int(round(BOX_RADIUS * scale)))
    draw.rounded_rectangle((x1, y1, x2, y2), radius=corner, fill=fill_col)
    if box.focus:
        draw.rounded_rectangle(
            (x1, y1, x2, y2),
            radius=corner,
            outline=theme.line,
            width=max(1, 1 * scale),
        )

    # Positioned from the glyph box rather than with anchor="mm", so a
    # fallback bitmap font (which has no anchor support) still lands the
    # text inside the rectangle instead of raising.
    left, top, right, bottom = font.getbbox(box.label)
    draw.text(
        (
            px(box.x + box.width / 2) - (right - left) / 2 - left,
            px(box.y + BOX_HEIGHT / 2) - (bottom - top) / 2 - top,
        ),
        box.label,
        font=font,
        fill=text_col,
    )


def _scale_for(size: tuple[int, int]) -> int:
    area = max(1, size[0] * size[1])
    for scale in range(SUPERSAMPLE, 0, -1):
        if area * scale * scale <= MAX_SUPERSAMPLED_PIXELS:
            return scale
    return 1


def _new_canvas(size: tuple[int, int], theme: Theme) -> tuple[Image.Image, ImageDraw.ImageDraw, int, int]:
    scale = _scale_for(size)
    canvas = Image.new("RGB", (size[0] * scale, size[1] * scale), theme.background)
    return canvas, ImageDraw.Draw(canvas), scale, max(1, LINE_WIDTH * scale)


def _line_overlay(size: tuple[int, int], scale: int) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    layer = Image.new("RGBA", (size[0] * scale, size[1] * scale), (0, 0, 0, 0))
    return layer, ImageDraw.Draw(layer)


def _ink(rgb: tuple[int, int, int]) -> tuple[int, int, int, int]:
    return (rgb[0], rgb[1], rgb[2], 255)


def _composite_lines(canvas: Image.Image, layer: Image.Image) -> Image.Image:
    """Blur the stroke a fraction of a pixel so downsampling does not stair-step."""
    smoothed = layer.filter(ImageFilter.GaussianBlur(radius=0.8))
    return Image.alpha_composite(canvas.convert("RGBA"), smoothed).convert("RGB")


def _finish_canvas(canvas: Image.Image, size: tuple[int, int], scale: int) -> Image.Image:
    out_scale = min(OUTPUT_SCALE, scale)
    out = (max(1, size[0] * out_scale), max(1, size[1] * out_scale))
    if canvas.size == out:
        return canvas
    return canvas.resize(out, Image.Resampling.LANCZOS)


# ---------------------------------------------------------------------------
# Draw: Tree layout (classic orthogonal connectors)
# ---------------------------------------------------------------------------


def _draw_tree(layout: Layout, theme: Theme, font_size: int) -> Image.Image:
    size = layout.size
    canvas, _, scale, line_width = _new_canvas(size, theme)
    overlay, overlay_draw = _line_overlay(size, scale)
    font = _font(font_size * scale)
    tall = layout.orientation == TALL

    def connect(points: list[tuple[float, float]]) -> None:
        _stroke_rounded(
            overlay_draw,
            points,
            fill=_ink(theme.line),
            width=line_width,
            radius=CORNER_RADIUS,
            scale=scale,
        )

    for unit in layout.units:
        for first, second in zip(unit.boxes, unit.boxes[1:], strict=False):
            if tall:
                shared = min(first.center_x, second.center_x)
                connect([(shared, first.bottom), (shared, second.y)])
            else:
                connect([(first.right, first.center_y), (second.x, second.center_y)])

        order = {id(box): position for position, box in enumerate(unit.boxes)}
        by_parent: dict[int, tuple[Box, list[Unit]]] = {}
        for parent_box, child in unit.children:
            by_parent.setdefault(id(parent_box), (parent_box, []))[1].append(child)

        for parent_box, children in by_parent.values():
            offset = BUS_BASE + BUS_STAGGER * order.get(id(parent_box), 0)
            heads = [child.head for child in children]

            if tall:
                start, width = layout.columns[unit.depth]
                bus = start + width + offset
                for head in heads:
                    if head.center_y == parent_box.center_y:
                        connect(
                            [
                                (parent_box.right, parent_box.center_y),
                                (head.x, head.center_y),
                            ]
                        )
                    else:
                        connect(
                            [
                                (parent_box.right, parent_box.center_y),
                                (bus, parent_box.center_y),
                                (bus, head.center_y),
                                (head.x, head.center_y),
                            ]
                        )
            else:
                bus = parent_box.bottom + offset
                for head in heads:
                    if head.center_x == parent_box.center_x:
                        connect(
                            [
                                (parent_box.center_x, parent_box.bottom),
                                (head.center_x, head.y),
                            ]
                        )
                    else:
                        connect(
                            [
                                (parent_box.center_x, parent_box.bottom),
                                (parent_box.center_x, bus),
                                (head.center_x, bus),
                                (head.center_x, head.y),
                            ]
                        )

    canvas = _composite_lines(canvas, overlay)
    draw = ImageDraw.Draw(canvas)
    for unit in layout.units:
        for box in unit.boxes:
            _paint_box(draw, box, theme, font, scale)

    return _finish_canvas(canvas, size, scale)


def _hex_box_points(box: Box, scale: int) -> list[tuple[int, int]]:
    """Flat-top hex inscribed in the name box."""

    def px(value: float) -> int:
        return int(round(value * scale))

    x1, y1 = px(box.x), px(box.y)
    x2, y2 = px(box.right), px(box.bottom)
    width = x2 - x1
    height = y2 - y1
    return [
        (int(x1 + width * 0.22), y1),
        (int(x1 + width * 0.78), y1),
        (x2, int(y1 + height * 0.5)),
        (int(x1 + width * 0.78), y2),
        (int(x1 + width * 0.22), y2),
        (x1, int(y1 + height * 0.5)),
    ]


def _draw_honeycomb(layout: Layout, theme: Theme, font_size: int) -> Image.Image:
    """Original tidy-tree routing, honeycomb cells, theme-coloured by branch."""
    size = layout.size
    canvas, _, scale, line_width = _new_canvas(size, theme)
    overlay, overlay_draw = _line_overlay(size, scale)
    font = _font(font_size * scale)
    palette = _readable_palette(theme)
    tall = layout.orientation == TALL
    hex_line = max(1, int(round(1.4 * scale)))

    def accent_for(unit: Unit) -> tuple[int, int, int]:
        accents = palette["accents"]
        return accents[int(getattr(unit, "_clan", 0)) % len(accents)]

    def connect(points: list[tuple[float, float]], fill) -> None:
        ink = _separate_from(fill, theme.background, min_delta=0.14)
        _stroke_rounded(
            overlay_draw,
            points,
            fill=_ink(ink),
            width=max(line_width, hex_line),
            radius=CORNER_RADIUS,
            scale=scale,
        )

    for unit in layout.units:
        branch = accent_for(unit)
        for first, second in zip(unit.boxes, unit.boxes[1:], strict=False):
            if tall:
                shared = min(first.center_x, second.center_x)
                connect([(shared, first.bottom), (shared, second.y)], branch)
            else:
                connect([(first.right, first.center_y), (second.x, second.center_y)], branch)

        order = {id(box): position for position, box in enumerate(unit.boxes)}
        by_parent: dict[int, tuple[Box, list[Unit]]] = {}
        for parent_box, child in unit.children:
            by_parent.setdefault(id(parent_box), (parent_box, []))[1].append(child)

        for parent_box, children in by_parent.values():
            offset = BUS_BASE + BUS_STAGGER * order.get(id(parent_box), 0)
            heads = [child.head for child in children]
            if tall:
                start, width = layout.columns[unit.depth]
                bus = start + width + offset
                for head in heads:
                    if head.center_y == parent_box.center_y:
                        connect(
                            [(parent_box.right, parent_box.center_y), (head.x, head.center_y)],
                            branch,
                        )
                    else:
                        connect(
                            [
                                (parent_box.right, parent_box.center_y),
                                (bus, parent_box.center_y),
                                (bus, head.center_y),
                                (head.x, head.center_y),
                            ],
                            branch,
                        )
            else:
                bus = parent_box.bottom + offset
                for head in heads:
                    if head.center_x == parent_box.center_x:
                        connect(
                            [(parent_box.center_x, parent_box.bottom), (head.center_x, head.y)],
                            branch,
                        )
                    else:
                        connect(
                            [
                                (parent_box.center_x, parent_box.bottom),
                                (parent_box.center_x, bus),
                                (head.center_x, bus),
                                (head.center_x, head.y),
                            ],
                            branch,
                        )

    canvas = _composite_lines(canvas, overlay)
    draw = ImageDraw.Draw(canvas)

    def px(value: float) -> int:
        return int(round(value * scale))

    for unit in layout.units:
        accent = accent_for(unit)
        for box in unit.boxes:
            focused = bool(box.focus)
            fill = palette["you"] if focused else _mix(accent, palette["card"], 0.22)
            fill = _separate_from(fill, theme.background, min_delta=0.14)
            text = _ink_on(fill)
            outline = palette["you"] if focused else _separate_from(accent, fill, min_delta=0.10)
            pts = _hex_box_points(box, scale)
            draw.polygon(pts, fill=fill)
            draw.line(
                pts + [pts[0]],
                fill=outline,
                width=max(1, (3 if focused else 2) * scale),
                joint="curve",
            )
            left, top, right, bottom = font.getbbox(box.label)
            draw.text(
                (
                    px(box.x + box.width / 2) - (right - left) / 2 - left,
                    px(box.y + BOX_HEIGHT / 2) - (bottom - top) / 2 - top,
                ),
                box.label,
                font=font,
                fill=text,
            )

    return _finish_canvas(canvas, size, scale)


# ---------------------------------------------------------------------------
# Draw: Generic layout (straight-line connectors)
# ---------------------------------------------------------------------------


def _draw_generic(layout: Layout, theme: Theme, font_size: int) -> Image.Image:
    """Draw layouts that store explicit connector pairs (radial, timeline, grid, constellation, bracket)."""
    size = layout.size
    canvas, _, scale, line_width = _new_canvas(size, theme)
    overlay, overlay_draw = _line_overlay(size, scale)
    font = _font(font_size * scale)
    ink = _ink(theme.line)

    # Draw straight connectors
    for (x1, y1), (x2, y2) in layout.connectors:
        overlay_draw.line(
            [
                (int(round(x1 * scale)), int(round(y1 * scale))),
                (int(round(x2 * scale)), int(round(y2 * scale))),
            ],
            fill=ink,
            width=line_width,
        )

    # Draw curved connectors (galaxy)
    for curve_pts in layout.curved_connectors:
        px_pts = [(int(round(x * scale)), int(round(y * scale))) for x, y in curve_pts]
        overlay_draw.line(px_pts, fill=ink, width=line_width)

    canvas = _composite_lines(canvas, overlay)
    draw = ImageDraw.Draw(canvas)
    for unit in layout.units:
        for box in unit.boxes:
            _paint_box(draw, box, theme, font, scale)

    return _finish_canvas(canvas, size, scale)


# ---------------------------------------------------------------------------
# Draw: Bracket layout (orthogonal L-connectors)
# ---------------------------------------------------------------------------


def _draw_bracket(layout: Layout, theme: Theme, font_size: int) -> Image.Image:
    """Bracket layout uses orthogonal L-shaped connectors with rounded corners."""
    size = layout.size
    canvas, _, scale, line_width = _new_canvas(size, theme)
    overlay, overlay_draw = _line_overlay(size, scale)
    font = _font(font_size * scale)
    ink = _ink(theme.line)

    # Draw connector segments as rounded polylines
    # Connectors come in groups of 3 (horizontal, vertical, horizontal)
    segments = layout.connectors
    i = 0
    while i < len(segments):
        # Check if this is a 3-segment L-connector
        if i + 2 < len(segments):
            (x1, y1), (x2, y2) = segments[i]
            (x3, y3), (x4, y4) = segments[i + 1]
            (x5, y5), (x6, y6) = segments[i + 2]
            # Check if consecutive segments share endpoints
            if abs(x2 - x3) < 1 and abs(y2 - y3) < 1 and abs(x4 - x5) < 1 and abs(y4 - y5) < 1:
                _stroke_rounded(
                    overlay_draw,
                    [(x1, y1), (x2, y2), (x4, y4), (x6, y6)],
                    fill=ink,
                    width=line_width,
                    radius=CORNER_RADIUS,
                    scale=scale,
                )
                i += 3
                continue

        # Fallback: draw individual segment
        (x1, y1), (x2, y2) = segments[i]
        overlay_draw.line(
            [
                (int(round(x1 * scale)), int(round(y1 * scale))),
                (int(round(x2 * scale)), int(round(y2 * scale))),
            ],
            fill=ink,
            width=line_width,
        )
        i += 1

    canvas = _composite_lines(canvas, overlay)
    draw = ImageDraw.Draw(canvas)
    for unit in layout.units:
        for box in unit.boxes:
            _paint_box(draw, box, theme, font, scale)

    return _finish_canvas(canvas, size, scale)


# ---------------------------------------------------------------------------
# Draw: Timeline layout (orthogonal with rounded corners)
# ---------------------------------------------------------------------------


def _draw_timeline(layout: Layout, theme: Theme, font_size: int) -> Image.Image:
    """Timeline uses horizontal L-connectors with rounded corners + column separators."""
    size = layout.size
    canvas, _, scale, line_width = _new_canvas(size, theme)
    overlay, overlay_draw = _line_overlay(size, scale)
    font = _font(font_size * scale)
    ink = _ink(theme.line)

    # Draw subtle vertical column separators
    by_depth: dict[int, list[Unit]] = {}
    for unit in layout.units:
        by_depth.setdefault(unit.depth, []).append(unit)

    # Draw column separator lines (subtle)
    separator_ink = (theme.line[0], theme.line[1], theme.line[2], 60)
    for depth_units in by_depth.values():
        if depth_units:
            min_x = min(b.x for u in depth_units for b in u.boxes)
            overlay_draw.line(
                [
                    (int(round((min_x - 15) * scale)), 0),
                    (int(round((min_x - 15) * scale)), int(round(size[1] * scale))),
                ],
                fill=separator_ink,
                width=max(1, scale),
            )

    # Draw connectors as rounded L-shapes
    for (x1, y1), (x2, y2) in layout.connectors:
        if abs(y1 - y2) < 2:
            # Horizontal line (partner or direct)
            overlay_draw.line(
                [
                    (int(round(x1 * scale)), int(round(y1 * scale))),
                    (int(round(x2 * scale)), int(round(y2 * scale))),
                ],
                fill=ink,
                width=line_width,
            )
        else:
            # L-shaped connector
            mid_x = (x1 + x2) / 2
            _stroke_rounded(
                overlay_draw,
                [(x1, y1), (mid_x, y1), (mid_x, y2), (x2, y2)],
                fill=ink,
                width=line_width,
                radius=CORNER_RADIUS,
                scale=scale,
            )

    canvas = _composite_lines(canvas, overlay)
    draw = ImageDraw.Draw(canvas)
    for unit in layout.units:
        for box in unit.boxes:
            _paint_box(draw, box, theme, font, scale)

    return _finish_canvas(canvas, size, scale)


# ---------------------------------------------------------------------------
# Draw: Grid layout (vertical drop connectors with rounded corners)
# ---------------------------------------------------------------------------


def _draw_grid(layout: Layout, theme: Theme, font_size: int) -> Image.Image:
    """Grid layout uses vertical drop connectors with horizontal bus + rounded corners."""
    size = layout.size
    canvas, _, scale, line_width = _new_canvas(size, theme)
    overlay, overlay_draw = _line_overlay(size, scale)
    font = _font(font_size * scale)
    ink = _ink(theme.line)

    for (x1, y1), (x2, y2) in layout.connectors:
        if abs(y1 - y2) < 2:
            # Horizontal (partner connector)
            overlay_draw.line(
                [
                    (int(round(x1 * scale)), int(round(y1 * scale))),
                    (int(round(x2 * scale)), int(round(y2 * scale))),
                ],
                fill=ink,
                width=line_width,
            )
        else:
            # Vertical drop with optional horizontal offset
            bus_y = y1 + (y2 - y1) * 0.35
            _stroke_rounded(
                overlay_draw,
                [(x1, y1), (x1, bus_y), (x2, bus_y), (x2, y2)],
                fill=ink,
                width=line_width,
                radius=CORNER_RADIUS,
                scale=scale,
            )

    canvas = _composite_lines(canvas, overlay)
    draw = ImageDraw.Draw(canvas)
    for unit in layout.units:
        for box in unit.boxes:
            _paint_box(draw, box, theme, font, scale)

    return _finish_canvas(canvas, size, scale)


# ---------------------------------------------------------------------------
# Main draw dispatcher
# ---------------------------------------------------------------------------


def _draw_scene(layout: Layout, theme: Theme, font_size: int) -> Image.Image:
    """Paint household / directory layouts from a scene dict."""
    scene = layout.scene or {}
    palette = _readable_palette(theme)
    size = layout.size
    canvas, draw, scale, line_width = _new_canvas(size, theme)

    def px(value: float) -> int:
        return int(round(value * scale))

    def font(size: int):
        return _font(max(8, size) * scale)

    def fill_text(x: float, y: float, text: str, size: int, color) -> None:
        face = font(size)
        left, top, right, bottom = face.getbbox(text)
        draw.text((px(x) - left, px(y) - top), text, font=face, fill=color)

    def text_width(text: str, size: int) -> int:
        face = font(size)
        left, _, right, _ = face.getbbox(text)
        return max(1, (right - left) // max(1, scale))

    def accent_for(depth: int, clan=None) -> tuple[int, int, int]:
        accents = palette["accents"]
        if clan is not None:
            return accents[int(clan) % len(accents)]
        return accents[int(depth) % len(accents)]

    for band in scene.get("bands", []):
        depth = int(band.get("depth", 0))
        fill = palette["band"] if depth % 2 == 0 else palette["band_alt"]
        y1 = px(band["y"])
        y2 = px(band["y"] + band["h"])
        draw.rectangle((0, y1, px(size[0]), y2), fill=fill)
        draw.rectangle((0, y1, px(4), y2), fill=accent_for(depth))

    for col in scene.get("columns") or []:
        depth = int(col.get("depth", 0))
        fill = palette["band"] if depth % 2 == 0 else palette["band_alt"]
        draw.rectangle(
            (
                px(col["x"]),
                px(col["y"]),
                px(col["x"] + col["w"]),
                px(col["y"] + col["h"]),
            ),
            fill=fill,
        )

    fill_text(36, 22, scene.get("title") or "Family", 22, palette["title"])
    if scene.get("subtitle"):
        fill_text(36, 50, scene["subtitle"], 13, palette["muted"])

    overlay, overlay_draw = _line_overlay(size, scale)
    for line in scene.get("lines", []):
        points = list(line.get("points") or [])
        if len(points) < 2:
            continue
        fill = line.get("fill")
        if fill is None and line.get("clan") is not None:
            fill = accent_for(0, line["clan"])
        fill = fill or palette["stroke"]
        fill = _separate_from(fill, theme.background, min_delta=0.14)
        ink = (fill[0], fill[1], fill[2], int(line.get("alpha", 235)))
        width = max(1, int(round(float(line.get("width", 1.5)) * scale)))
        if len(points) > 2:
            _stroke_rounded(
                overlay_draw,
                points,
                fill=ink,
                width=width,
                radius=float(line.get("radius", 11)),
                scale=scale,
            )
        else:
            overlay_draw.line(
                [(px(x), px(y)) for x, y in points],
                fill=ink,
                width=width,
            )
    canvas = _composite_lines(canvas, overlay)
    draw = ImageDraw.Draw(canvas)

    def avatar(cx: int, cy: int, radius: int, initials: str, focused: bool, accent) -> None:
        fill = palette["you"] if focused else palette["avatar"]
        text = palette["you_text"] if focused else palette["avatar_text"]
        draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=fill)
        if not focused:
            draw.ellipse(
                (cx - radius, cy - radius, cx + radius, cy + radius),
                outline=accent,
                width=max(1, scale),
            )
        face = font(11 if radius < 14 * scale else 12)
        left, top, right, bottom = face.getbbox(initials)
        draw.text(
            (cx - (right - left) / 2 - left, cy - (bottom - top) / 2 - top),
            initials,
            font=face,
            fill=text,
        )

    def paint_kids(card: dict, x: float, y: float) -> None:
        cursor = x
        for kid in card.get("kids") or []:
            chip_w = text_width(kid, 11) + 16
            draw.rounded_rectangle(
                (px(cursor), px(y), px(cursor + chip_w), px(y + 18)),
                radius=9 * scale,
                fill=palette["chip"],
            )
            fill_text(cursor + 8, y + 2, kid, 11, palette["muted"])
            cursor += chip_w + 6

    def mix(base, tint, amount: float) -> tuple[int, int, int]:
        return _mix(base, tint, amount)

    def cell_fill(card: dict, focused: bool) -> tuple[int, int, int]:
        if focused:
            return palette["you"]
        accent = accent_for(card.get("depth", 0), card.get("clan"))
        fill = _mix(accent, palette["card"], 0.22)
        depth = int(card.get("depth") or 0)
        if depth:
            fill = _shift_lightness(
                fill,
                (0.045 if palette["dark"] else -0.035) * min(depth, 4),
            )
        return _separate_from(fill, theme.background, min_delta=0.14)

    def hex_points(cx: float, cy: float, radius: float, *, pointy: bool = True):
        pts = []
        start = -math.pi / 2 if pointy else 0.0
        for i in range(6):
            angle = start + i * math.pi / 3
            pts.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
        return pts

    def paint_shape(card: dict) -> None:
        people = card.get("people") or []
        person = people[0] if people else {"name": "?", "initial": "?", "focus": False}
        focused = bool(person.get("focus"))
        accent = accent_for(card.get("depth", 0), card.get("clan"))
        cx, cy, radius = card["cx"], card["cy"], card["radius"]
        fill = cell_fill(card, focused)
        outline = palette["you"] if focused else _separate_from(accent, fill, min_delta=0.12)
        text = _ink_on(fill)
        scx, scy, sr = px(cx), px(cy), radius * scale
        width = max(2, (3 if focused else 2) * scale)
        kind = card["kind"]
        if kind == "hex":
            pts = [(int(x), int(y)) for x, y in hex_points(scx, scy, sr, pointy=True)]
            draw.polygon(pts, fill=fill)
            draw.line(pts + [pts[0]], fill=outline, width=width, joint="curve")
        elif kind == "bubble":
            draw.ellipse((scx - sr, scy - sr, scx + sr, scy + sr), fill=fill, outline=outline, width=width)
            highlight = mix(fill, (255, 255, 255), 0.32)
            inner = sr * 0.28
            draw.ellipse(
                (scx - sr + inner, scy - sr + inner, scx - sr + inner * 3.2, scy - sr + inner * 2.4),
                fill=highlight,
            )
        else:
            pts = [
                (scx, scy - sr),
                (scx + sr, scy),
                (scx, scy + sr),
                (scx - sr, scy),
            ]
            draw.polygon(pts, fill=fill)
            draw.line(pts + [pts[0]], fill=outline, width=width)
            facet = mix(fill, (255, 255, 255), 0.18)
            draw.polygon([(scx, scy - sr), (scx + sr, scy), (scx, scy)], fill=facet)

        initials = person.get("initial") or "?"
        face = font(13 if radius >= 26 else 11)
        left, top, right, bottom = face.getbbox(initials)
        draw.text(
            (scx - (right - left) / 2 - left, scy - (bottom - top) / 2 - top - 2 * scale),
            initials,
            font=face,
            fill=text,
        )
        name = person.get("name") or ""
        name_w = text_width(name, 11)
        name_color = palette["you"] if focused else palette["title"]
        name_color = _ensure_contrast(name_color, theme.background, min_delta=0.22)
        fill_text(cx - name_w / 2, cy + radius + 4, name, 11, name_color)

    def paint_icicle(card: dict) -> None:
        people = card.get("people") or []
        focused = any(person.get("focus") for person in people)
        fill = cell_fill(card, focused)
        x, y, w, h = card["x"], card["y"], card["w"], card["h"]
        edge = palette["you"] if focused else _mix(fill, (0, 0, 0) if palette["dark"] else (255, 255, 255), 0.22)
        draw.rounded_rectangle(
            (px(x), px(y), px(x + w), px(y + h)),
            radius=max(4, min(10, int(h / 4))) * scale,
            fill=fill,
            outline=edge,
            width=max(1, (3 if focused else 1) * scale),
        )
        text = _ink_on(fill)
        muted = _ink_on(fill, muted=True)
        label = card.get("label") or " · ".join(p.get("name") or "" for p in people)
        if h >= 40 and w >= 70:
            fill_text(x + 10, y + 8, label, 12, text)
            if len(people) > 1 and h >= 54:
                fill_text(x + 10, y + 26, "partners", 10, muted)
        elif w >= 48:
            short = label if text_width(label, 11) < w - 16 else " & ".join(p.get("initial") or "?" for p in people)
            fill_text(x + 8, y + max(4, h / 2 - 7), short, 11, text)
        else:
            fill_text(x + 6, y + max(2, h / 2 - 6), "".join(p.get("initial", "?")[0] for p in people), 10, text)

    def paint_wedge(card: dict) -> None:
        people = card.get("people") or []
        focused = any(person.get("focus") for person in people)
        fill = cell_fill(card, focused)
        cx, cy = card["cx"], card["cy"]
        r0, r1 = card["r0"], card["r1"]
        a0, a1 = card["a0"], card["a1"]
        steps = max(8, int(abs(a1 - a0) / 4))
        pts = []
        for i in range(steps + 1):
            ang = math.radians(a0 + (a1 - a0) * i / steps)
            pts.append((px(cx + r1 * math.cos(ang)), px(cy + r1 * math.sin(ang))))
        for i in range(steps + 1):
            ang = math.radians(a1 - (a1 - a0) * i / steps)
            pts.append((px(cx + r0 * math.cos(ang)), px(cy + r0 * math.sin(ang))))
        draw.polygon(pts, fill=fill)
        outline = palette["you"] if focused else _mix(theme.background, fill, 0.35)
        draw.line(pts + [pts[0]], fill=outline, width=max(1, (3 if focused else 1) * scale))
        mid = math.radians((a0 + a1) / 2)
        rr = r0 + (r1 - r0) * 0.46
        tx = cx + rr * math.cos(mid)
        ty = cy + rr * math.sin(mid)
        span = abs(a1 - a0)
        arc = span * math.pi / 180 * rr
        chord = 2 * rr * math.sin(math.radians(span / 2.0))
        if span >= 180:
            chord = max(chord, rr)
        ring_t = max(1.0, r1 - r0)
        radial_room = ring_t / max(0.35, abs(math.cos(mid)))
        if span >= 350:
            radial_room = ring_t * 4
        text = _ink_on(fill)
        names = [person.get("name") or "?" for person in people]
        label = card.get("label") or " & ".join(names)
        name_w = text_width(label, 12)
        stacked_w = max((text_width(item, 11) for item in names), default=0)
        if arc >= 70 and name_w < chord - 10 and name_w < radial_room - 8:
            fill_text(tx - name_w / 2, ty - 7, label, 12, text)
        elif arc >= 70 and stacked_w < min(chord, radial_room) - 6 and names:
            total_h = 14 * min(2, len(names))
            y0 = ty - total_h / 2
            for index, item in enumerate(names[:2]):
                nw = text_width(item, 11)
                fill_text(tx - nw / 2, y0 + index * 14, item, 11, text)
        elif arc >= 28:
            initials = " ".join(p.get("initial") or "?" for p in people)
            nw = text_width(initials, 11)
            if nw < chord - 4 and nw < radial_room:
                fill_text(tx - nw / 2, ty - 6, initials, 11, text)

    for card in scene.get("cards", []):
        kind = card.get("kind") or "pill"
        if kind in {"hex", "bubble", "diamond"}:
            paint_shape(card)
            continue
        if kind == "icicle":
            paint_icicle(card)
            continue
        if kind == "wedge":
            paint_wedge(card)
            continue
        x, y, w, h = card["x"], card["y"], card["w"], card["h"]
        accent = accent_for(card.get("depth", 0), card.get("clan"))
        focused = any(person.get("focus") for person in card.get("people") or [])
        people = card.get("people") or []

        if kind != "roster":
            draw.rounded_rectangle(
                (px(x), px(y), px(x + w), px(y + h)),
                radius=14 * scale,
                fill=palette["card"],
                outline=palette["you"] if focused else palette["stroke"],
                width=max(1, (2 if focused else 1) * scale),
            )
            draw.rectangle((px(x), px(y + 8), px(x + 4), px(y + h - 8)), fill=accent)

        if kind in {"house", "lineage"}:
            row_y = y + (16 if kind == "house" else 18)
            for person in people:
                avatar(
                    px(x + 22 if kind == "house" else 28),
                    px(row_y + 10),
                    (11 if kind == "house" else 13) * scale,
                    person.get("initial") or "?",
                    bool(person.get("focus")),
                    accent,
                )
                name_x = x + (40 if kind == "house" else 50)
                name = person.get("name") or ""
                name_size = 13 if kind == "house" else 16
                if person.get("focus"):
                    chip_w = text_width(name, name_size) + 14
                    draw.rounded_rectangle(
                        (px(name_x - 6), px(row_y), px(name_x - 6 + chip_w), px(row_y + 20)),
                        radius=8 * scale,
                        fill=palette["you"],
                    )
                    fill_text(name_x, row_y + 2, name, name_size, palette["you_text"])
                else:
                    fill_text(name_x, row_y + 2, name, name_size, palette["title"])
                row_y += 22 if kind == "house" else 28
            if card.get("kids"):
                if kind == "lineage":
                    fill_text(x + 16, y + h - 22, "children", 11, palette["muted"])
                    paint_kids(card, x + 78, y + h - 24)
                else:
                    paint_kids(card, x + 12, y + h - 30)
            continue

        if kind == "roster":
            cursor = x
            for index, person in enumerate(people):
                name = person.get("name") or ""
                if person.get("focus"):
                    chip_w = text_width(name, 14) + 14
                    draw.rounded_rectangle(
                        (px(cursor), px(y), px(cursor + chip_w), px(y + 20)),
                        radius=8 * scale,
                        fill=palette["you"],
                    )
                    fill_text(cursor + 7, y + 2, name, 14, palette["you_text"])
                    cursor += chip_w + 8
                else:
                    fill_text(cursor, y + 2, name, 14, palette["title"])
                    cursor += text_width(name, 14) + 8
                if index < len(people) - 1:
                    fill_text(cursor, y + 2, "&", 13, palette["muted"])
                    cursor += text_width("&", 13) + 8
            if card.get("kids"):
                fill_text(x, y + 24, " · ".join(card["kids"]), 11, palette["muted"])
            continue

        cursor = x + 14
        mid_y = y + h / 2
        max_x = x + w - 10
        for index, person in enumerate(people):
            if cursor + 40 > max_x:
                break
            avatar(
                px(cursor + 12),
                px(mid_y),
                12 * scale,
                person.get("initial") or "?",
                bool(person.get("focus")),
                accent,
            )
            cursor += 30
            name = person.get("name") or ""
            room = max_x - cursor - 8
            while name and text_width(name, 14) > room:
                name = name[:-1]
            if person.get("focus"):
                chip_w = min(room, text_width(name, 14) + 14)
                draw.rounded_rectangle(
                    (px(cursor - 6), px(mid_y - 10), px(cursor - 6 + chip_w), px(mid_y + 10)),
                    radius=8 * scale,
                    fill=palette["you"],
                )
                fill_text(cursor, mid_y - 8, name, 14, palette["you_text"])
                cursor += chip_w + 6
            else:
                fill_text(cursor, mid_y - 8, name, 14, palette["title"])
                cursor += text_width(name, 14) + 10
            if index < len(people) - 1 and cursor + 18 < max_x:
                fill_text(cursor, mid_y - 8, "&", 12, palette["muted"])
                cursor += text_width("&", 12) + 10

    for label in scene.get("labels", []):
        color = palette["muted"] if label.get("color") == "muted" else palette["title"]
        fill_text(label["x"], label["y"], label["text"], int(label.get("size") or 13), color)

    return _finish_canvas(canvas, size, scale)


def _draw(layout: Layout, theme: Theme, font_size: int) -> Image.Image:
    if layout.layout_type == "honeycomb":
        return _draw_honeycomb(layout, theme, font_size)
    if layout.scene:
        return _draw_scene(layout, theme, font_size)
    lt = layout.layout_type
    if lt == "tree":
        return _draw_tree(layout, theme, font_size)
    elif lt == "timeline":
        return _draw_timeline(layout, theme, font_size)
    elif lt == "grid":
        return _draw_grid(layout, theme, font_size)
    elif lt == "bracket":
        return _draw_bracket(layout, theme, font_size)
    else:
        return _draw_generic(layout, theme, font_size)


# ---------------------------------------------------------------------------
# Layout dispatcher
# ---------------------------------------------------------------------------

_LAYOUT_BUILDERS = {
    "radial": _layout_radial,
    "galaxy": _layout_galaxy,
    "timeline": _layout_timeline,
    "grid": _layout_grid,
    "constellation": _layout_constellation,
    "bracket": _layout_bracket,
    "lanes": _layout_lanes,
    "houses": _layout_houses,
    "spine": _layout_spine,
    "roster": _layout_roster,
    "lineage": _layout_lineage,
    "river": _layout_river,
    "clans": _layout_clans,
    "honeycomb": _layout_honeycomb,
    "bubbles": _layout_bubbles,
    "mosaic": _layout_mosaic,
    "icicle": _layout_icicle,
    "sunburst": _layout_sunburst,
    "shelves": _layout_shelves,
}


def _build_layout(
    graph: FamilyGraph,
    focus: int,
    names: dict[int, str],
    *,
    font,
    orientation: str = TALL,
    layout_type: str = "tree",
) -> Layout | None:
    """Route to the correct layout builder."""
    root = graph.root_of(focus)

    if layout_type == "tree":
        return _layout_tree(
            graph,
            root,
            focus=focus,
            names=names,
            font=font,
            orientation=orientation,
        )

    builder = _LAYOUT_BUILDERS.get(layout_type)
    if builder is None:
        return _layout_tree(
            graph,
            root,
            focus=focus,
            names=names,
            font=font,
            orientation=orientation,
        )

    return builder(graph, root, focus=focus, names=names, font=font)


# ---------------------------------------------------------------------------
# Render
# ---------------------------------------------------------------------------


def _render(
    graph: FamilyGraph,
    focus: int,
    names: dict[int, str],
    theme: Theme = LIGHT,
    orientation: str = TALL,
    tree_style: str = "tree",
) -> BytesIO:
    layout_type = _normalise_layout(tree_style)
    font = _font(FONT_SIZE)

    layout = _build_layout(
        graph,
        focus,
        names,
        font=font,
        orientation=orientation,
        layout_type=layout_type,
    )
    if layout is None:
        raise ValueError("nothing to draw")

    image = _draw(layout, theme, FONT_SIZE)

    width, height = image.size
    ratio = min(MAX_CANVAS_WIDTH / width, MAX_CANVAS_HEIGHT / height, 1.0)
    if ratio < 1.0:
        image = image.resize(
            (max(1, int(width * ratio)), max(1, int(height * ratio))),
            Image.Resampling.LANCZOS,
        )

    return _png(image)


def _png(image: Image.Image) -> BytesIO:
    buffer = BytesIO()
    image.save(buffer, "PNG", compress_level=1)
    buffer.seek(0)
    return buffer


# Big-family threshold for automatic switching from wide top-down tree to branch cards
AVATAR_AUTO_MAX_PEOPLE = 14
AVATAR_AUTO_MAX_WIDTH = 1550
AVATAR_AUTO_MAX_ASPECT = 2.3


def focus_subgraph(graph: FamilyGraph, focus: int, *, radius: int = 2, max_people: int = 18) -> FamilyGraph:
    """Slice ``graph`` down to ``focus`` and their closest relatives within ``radius`` steps."""
    focus = int(focus)
    known: set[int] = {focus}
    frontier: set[int] = {focus}

    # Always include immediate partner first
    partner = graph.partner_of(focus)
    if partner is not None:
        known.add(partner)
        frontier.add(partner)

    for _ in range(radius):
        if not frontier or len(known) >= max_people:
            break
        nxt: set[int] = set()
        for uid in frontier:
            nxt |= set(graph.parents_of(uid))
            nxt |= set(graph.children_of(uid))
            sp = graph.partner_of(uid)
            if sp is not None:
                nxt.add(sp)
        # Also pull in partners of newly added immediate relatives so couples stay intact
        with_partners = set(nxt)
        for uid in nxt:
            sp = graph.partner_of(uid)
            if sp is not None:
                with_partners.add(sp)
        fresh = with_partners - known
        if len(known) + len(fresh) > max_people:
            fresh = set(sorted(fresh)[: max(0, max_people - len(known))])
        known |= fresh
        frontier = fresh

    parent_links = [
        (parent, child)
        for child, parents in graph.parents.items()
        if child in known
        for parent in parents
        if parent in known
    ]
    marriages = [(left, right) for left, right in graph.partners.items() if left in known and right in known]
    return FamilyGraph.build(
        parent_links=parent_links,
        marriages=marriages,
        truncated=len(known) < len(graph.people),
    )


def format_text_tree(graph: FamilyGraph, focus: int, names: Mapping[int, str]) -> str:
    """Render a clean, instant text tree suitable for Discord embeds/messages."""
    focus = int(focus)
    root = graph.root_of(focus)
    font = _font_named("OpenSans-SemiBold.ttf", 13)
    root_unit, _ = _build_units(graph, root, focus=focus, names=dict(names), font=font)
    if root_unit is None:
        return "No family found."

    def fmt_person(box: Box) -> str:
        safe = discord.utils.escape_markdown(box.label)
        sub = _relation_subtitle(graph, focus, box.person)
        if box.focus:
            return f"**{safe}** *(You)*"
        return f"**{safe}** *({sub})*" if sub else f"**{safe}**"

    def fmt_unit(unit: Unit) -> str:
        return " ♥ ".join(fmt_person(b) for b in unit.boxes)

    lines: list[str] = [fmt_unit(root_unit)]

    def walk(unit: Unit, prefix: str) -> None:
        total = len(unit.children)
        for idx, (_, child) in enumerate(unit.children):
            is_last = idx == total - 1
            branch = "└─ " if is_last else "├─ "
            lines.append(f"{prefix}{branch}{fmt_unit(child)}")
            ext = "   " if is_last else "│  "
            walk(child, prefix + ext)

    walk(root_unit, "")
    output = "\n".join(lines)
    if len(output) > 3800:
        clipped: list[str] = []
        used = 0
        for line in lines:
            if used + len(line) + 1 > 3750:
                clipped.append(f"… and {len(lines) - len(clipped)} more")
                break
            clipped.append(line)
            used += len(line) + 1
        output = "\n".join(clipped)
    return output


def pick_avatar_format(graph: FamilyGraph, focus: int, names: Mapping[int, str]) -> str:
    """Choose ``tree`` for small/medium families and ``cards`` when the wide tree gets hard to read."""
    people_count = len(graph.people | {int(focus)})
    if people_count > AVATAR_AUTO_MAX_PEOPLE:
        return "cards"

    root = graph.root_of(focus)
    name_font_1x = _font_named("OpenSans-SemiBold.ttf", 13)
    sub_font_1x = _font_named("OpenSans.ttf", 11)
    root_unit, every_unit = _build_units(graph, root, focus=int(focus), names=dict(names), font=name_font_1x)
    if root_unit is None:
        return "tree"

    avatar_d = 74
    avatar_gap = 7
    pill_h_sub = 44
    node_h = avatar_d + avatar_gap + pill_h_sub
    couple_gap = 38
    sibling_gap = 26
    row_stride = node_h + 64
    max_pill_text_w = 114

    for unit in every_unit:
        for box in unit.boxes:
            sub = _relation_subtitle(graph, int(focus), box.person)
            disp = _truncate_text(box.label, name_font_1x, max_pill_text_w)
            nw = int(math.ceil(name_font_1x.getlength(disp)))
            sw = int(math.ceil(sub_font_1x.getlength(sub))) if sub else 0
            pill_w = max(62 if not sub else 76, max(nw, sw) + 24)
            box.width = max(avatar_d + 14, pill_w)

    def measure(unit: Unit) -> None:
        unit.own_span = sum(b.width for b in unit.boxes) + couple_gap * (len(unit.boxes) - 1)
        for _, child in unit.children:
            measure(child)
        unit.children_span = (
            sum(c.span for _, c in unit.children) + sibling_gap * (len(unit.children) - 1) if unit.children else 0
        )
        unit.span = max(unit.own_span, unit.children_span)

    measure(root_unit)
    deepest = max(u.depth for u in every_unit)
    canvas_w = max(560, root_unit.span + 192)
    canvas_h = max(380, deepest * row_stride + node_h + 152)

    if canvas_w > AVATAR_AUTO_MAX_WIDTH or (canvas_w / max(1, canvas_h)) > AVATAR_AUTO_MAX_ASPECT:
        return "cards"
    return "tree"


async def render_family_tree(
    graph: FamilyGraph,
    focus: int,
    names: dict[int, str],
    *,
    theme: Theme = LIGHT,
    orientation: str = TALL,
    tree_style: str = "tree",
    avatars: Mapping[int, bytes] | None = None,
) -> discord.File:
    """Render the tree around ``focus`` as a PNG attachment.

    Off the event loop: layout and drawing are pure CPU, and a large tree takes
    long enough that doing it inline would stall the gateway heartbeat.
    """
    if tree_style == "avatar":
        buffer = await asyncio.to_thread(_render_avatar_tree, graph, int(focus), names, avatars)
    elif tree_style == "avatar_cards":
        buffer = await asyncio.to_thread(_render_avatar_cards, graph, int(focus), names, avatars)
    elif tree_style == "avatar_focus":
        sub = focus_subgraph(graph, int(focus))
        buffer = await asyncio.to_thread(_render_avatar_tree, sub, int(focus), names, avatars)
    else:
        buffer = await asyncio.to_thread(_render, graph, int(focus), names, theme, orientation, tree_style)
    return discord.File(fp=buffer, filename=TREE_FILENAME)


# ---------------------------------------------------------------------------
# Avatar Tree style (circular avatars + relationship pills + dashed spouses)
# ---------------------------------------------------------------------------

_AV_BG = (220, 224, 230)
_AV_LINE = (154, 161, 173)
_AV_SPOUSE_LINE = (181, 188, 199)
_AV_PILL_FILL = (229, 232, 237)
_AV_PILL_BORDER = (207, 213, 222)
_AV_CARD_FILL = (239, 241, 245)
_AV_CARD_HEADER = (228, 232, 238)
_AV_CARD_BORDER = (200, 207, 218)
_AV_RING = (210, 216, 226)
_AV_FOCUS_RING = (229, 72, 59)
_AV_FOCUS_DOT = (79, 142, 247)
_AV_TEXT = (44, 48, 56)
_AV_SUBTEXT = (110, 118, 133)
_AV_FALLBACK_BG = (218, 224, 233)

_named_font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}
_circle_mask_cache: dict[int, Image.Image] = {}


def _circle_mask(diameter: int) -> Image.Image:
    """Cached 2x-antialiased circular alpha mask."""
    cached = _circle_mask_cache.get(diameter)
    if cached is not None:
        return cached
    hi = diameter * 2
    big = Image.new("L", (hi, hi), 0)
    ImageDraw.Draw(big).ellipse((0, 0, hi - 1, hi - 1), fill=255)
    mask = big.resize((diameter, diameter), Image.Resampling.LANCZOS)
    _circle_mask_cache[diameter] = mask
    return mask


def _font_named(filename: str, size: int) -> ImageFont.FreeTypeFont:
    key = (filename, size)
    cached = _named_font_cache.get(key)
    if cached is not None:
        return cached
    for candidate in (filename, "OpenSans.ttf", "Rubik-Variable.ttf"):
        path = FONT_DIR / candidate
        if path.exists():
            try:
                font = ImageFont.truetype(str(path), size)
                _named_font_cache[key] = font
                return font
            except OSError:
                continue
    font = ImageFont.load_default()
    _named_font_cache[key] = font
    return font


def _relation_subtitle(graph: FamilyGraph, focus: int, person: int) -> str:
    if person == focus:
        return ""
    rel = resolve_relation(graph, focus, person)
    label = (rel.label or "").strip().lower()
    if label == "partner":
        return "Spouse"
    if not label or label == "distant relative":
        return "Relative"
    return label[:1].upper() + label[1:]


def _truncate_text(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> str:
    if font.getlength(text) <= max_width:
        return text
    ellipsis = "..."
    trimmed = text
    while len(trimmed) > 1 and font.getlength(trimmed + ellipsis) > max_width:
        trimmed = trimmed[:-1]
    return trimmed.rstrip() + ellipsis


def _draw_dashed_hline(
    draw: ImageDraw.ImageDraw,
    x1: float,
    x2: float,
    y: float,
    *,
    fill: tuple[int, int, int],
    width: int,
    dash: float,
    gap: float,
) -> None:
    if x2 <= x1:
        return
    cursor = x1
    while cursor < x2:
        end = min(cursor + dash, x2)
        draw.line([(cursor, y), (end, y)], fill=fill, width=width)
        cursor += dash + gap


def _paste_circular_avatar(
    canvas: Image.Image,
    raw: bytes | None,
    label: str,
    pos: tuple[int, int],
    diameter: int,
    font: ImageFont.FreeTypeFont,
) -> None:
    """Paste an antialiased circular avatar directly onto an RGB canvas."""
    mask = _circle_mask(diameter)
    if raw:
        try:
            src = Image.open(BytesIO(raw)).convert("RGB")
            if src.size == (diameter, diameter):
                fitted = src
            else:
                fitted = ImageOps.fit(src, (diameter, diameter), method=Image.Resampling.BILINEAR)
            canvas.paste(fitted, pos, mask)
            return
        except Exception:
            log.exception("_paste_circular_avatar failed")

    tile = Image.new("RGB", (diameter, diameter), _AV_FALLBACK_BG)
    draw = ImageDraw.Draw(tile)
    initial = (label.strip()[:1] or "?").upper()
    bbox = font.getbbox(initial)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tx = (diameter - tw) / 2 - bbox[0]
    ty = (diameter - th) / 2 - bbox[1]
    draw.text((tx, ty), initial, fill=_AV_TEXT, font=font)
    canvas.paste(tile, pos, mask)


def _draw_avatar_ring(
    draw: ImageDraw.ImageDraw,
    av_x: int,
    av_y: int,
    d_px: int,
    scale: int,
    *,
    focused: bool,
) -> None:
    cx = av_x + d_px / 2
    if focused:
        ring_pad = int(round(3 * scale))
        ring_w = max(2, int(round(3.0 * scale)))
        draw.ellipse(
            (av_x - ring_pad, av_y - ring_pad, av_x + d_px + ring_pad, av_y + d_px + ring_pad),
            outline=_AV_RING,
            width=ring_w + 2 * scale,
        )
        draw.ellipse(
            (av_x - ring_pad, av_y - ring_pad, av_x + d_px + ring_pad, av_y + d_px + ring_pad),
            outline=_AV_FOCUS_RING,
            width=ring_w,
        )
        dot_r = int(round(4.2 * scale))
        dot_cy = av_y + d_px + ring_pad - int(round(0.5 * scale))
        draw.ellipse(
            (cx - dot_r - scale, dot_cy - dot_r - scale, cx + dot_r + scale, dot_cy + dot_r + scale),
            fill=(255, 255, 255),
        )
        draw.ellipse(
            (cx - dot_r, dot_cy - dot_r, cx + dot_r, dot_cy + dot_r),
            fill=_AV_FOCUS_DOT,
        )
    else:
        ring_w = max(2, int(round(2.2 * scale)))
        draw.ellipse(
            (av_x - scale, av_y - scale, av_x + d_px + scale, av_y + d_px + scale),
            outline=_AV_RING,
            width=ring_w,
        )


def _render_avatar_tree(
    graph: FamilyGraph,
    focus: int,
    names: dict[int, str],
    avatars: Mapping[int, bytes] | None = None,
) -> BytesIO:
    root = graph.root_of(focus)
    name_font_1x = _font_named("OpenSans-SemiBold.ttf", 13)
    sub_font_1x = _font_named("OpenSans.ttf", 11)

    root_unit, every_unit = _build_units(graph, root, focus=focus, names=names, font=name_font_1x)
    if root_unit is None:
        raise ValueError("nothing to draw")

    avatar_d = 74
    avatar_gap = 7
    pill_h_focus = 28
    pill_h_sub = 44
    node_h = avatar_d + avatar_gap + pill_h_sub
    couple_gap = 38
    sibling_gap = 26
    row_gap = 64
    row_stride = node_h + row_gap
    pad_x = 96
    pad_y = 76
    max_pill_text_w = 114

    subtitles: dict[int, str] = {}
    pill_widths: dict[int, int] = {}
    display_names: dict[int, str] = {}

    for unit in every_unit:
        for box in unit.boxes:
            sub = _relation_subtitle(graph, focus, box.person)
            subtitles[box.person] = sub
            disp = _truncate_text(box.label, name_font_1x, max_pill_text_w)
            display_names[box.person] = disp
            nw = int(math.ceil(name_font_1x.getlength(disp)))
            sw = int(math.ceil(sub_font_1x.getlength(sub))) if sub else 0
            pill_w = max(62 if not sub else 76, max(nw, sw) + 24)
            pill_widths[box.person] = pill_w
            box.width = max(avatar_d + 14, pill_w)

    def measure(unit: Unit) -> None:
        unit.own_span = sum(b.width for b in unit.boxes) + couple_gap * (len(unit.boxes) - 1)
        for _, child in unit.children:
            measure(child)
        if unit.children:
            unit.children_span = sum(c.span for _, c in unit.children) + sibling_gap * (len(unit.children) - 1)
        else:
            unit.children_span = 0
        unit.span = max(unit.own_span, unit.children_span)

    measure(root_unit)

    deepest = max(u.depth for u in every_unit)
    content_w = root_unit.span
    content_h = deepest * row_stride + node_h
    canvas_w = max(560, content_w + pad_x * 2)
    canvas_h = max(380, content_h + pad_y * 2)
    offset_x = (canvas_w - content_w) // 2
    offset_y = (canvas_h - content_h) // 2

    def place(unit: Unit, start_x: int) -> None:
        cursor = start_x + (unit.span - unit.own_span) // 2
        y = offset_y + unit.depth * row_stride
        for box in unit.boxes:
            box.x = cursor
            box.y = y
            cursor += box.width + couple_gap

        child_cursor = start_x + (unit.span - unit.children_span) // 2
        for _, child in unit.children:
            place(child, child_cursor)
            child_cursor += child.span + sibling_gap

    place(root_unit, offset_x)

    # Render directly at crisp 2x resolution on RGB (skips huge 4x->2x LANCZOS downsample)
    scale = 2
    if canvas_w * scale > MAX_CANVAS_WIDTH or canvas_h * scale > MAX_CANVAS_HEIGHT:
        scale = 1

    img = Image.new("RGB", (canvas_w * scale, canvas_h * scale), _AV_BG)
    draw = ImageDraw.Draw(img)

    name_font = _font_named("OpenSans-SemiBold.ttf", 13 * scale)
    sub_font = _font_named("OpenSans.ttf", 11 * scale)
    initial_font = _font_named("OpenSans-Bold.ttf", 28 * scale)

    line_w = max(2, int(round(2.0 * scale)))
    spouse_w = max(2, int(round(1.8 * scale)))

    # 1. Spouse horizontal dashed connectors & parent-to-child solid orthogonal connectors
    for unit in every_unit:
        for first, second in zip(unit.boxes, unit.boxes[1:], strict=False):
            y_mid = (first.y + avatar_d / 2) * scale
            x1 = (first.center_x + avatar_d / 2 + 5) * scale
            x2 = (second.center_x - avatar_d / 2 - 5) * scale
            _draw_dashed_hline(
                draw,
                x1,
                x2,
                y_mid,
                fill=_AV_SPOUSE_LINE,
                width=spouse_w,
                dash=6 * scale,
                gap=5 * scale,
            )

        order = {id(b): idx for idx, b in enumerate(unit.boxes)}
        by_parent: dict[int, tuple[Box, list[Unit]]] = {}
        for parent_box, child in unit.children:
            by_parent.setdefault(id(parent_box), (parent_box, []))[1].append(child)

        for parent_box, children in by_parent.values():
            p_sub = subtitles.get(parent_box.person, "")
            p_pill_h = pill_h_sub if p_sub else pill_h_focus
            p_bottom = parent_box.y + avatar_d + avatar_gap + p_pill_h
            row_bottom = parent_box.y + node_h
            stagger = 8 * order.get(id(parent_box), 0)
            bus_y = row_bottom + row_gap // 2 + stagger

            px = parent_box.center_x * scale
            p_bot_px = p_bottom * scale
            bus_y_px = bus_y * scale

            child_xs = [c.head.center_x * scale for c in children]
            child_top_px = (children[0].head.y - 2) * scale

            draw.line([(px, p_bot_px), (px, bus_y_px)], fill=_AV_LINE, width=line_w)

            min_x = min([px, *child_xs])
            max_x = max([px, *child_xs])
            if max_x > min_x:
                draw.line([(min_x, bus_y_px), (max_x, bus_y_px)], fill=_AV_LINE, width=line_w)

            for cx in child_xs:
                draw.line([(cx, bus_y_px), (cx, child_top_px)], fill=_AV_LINE, width=line_w)

    # 2. Draw each person's avatar and label pill
    avatars_map = avatars or {}
    d_px = avatar_d * scale
    for unit in every_unit:
        for box in unit.boxes:
            cx = box.center_x * scale
            av_x = int(round(cx - d_px / 2))
            av_y = int(round(box.y * scale))

            _paste_circular_avatar(img, avatars_map.get(box.person), box.label, (av_x, av_y), d_px, initial_font)
            _draw_avatar_ring(draw, av_x, av_y, d_px, scale, focused=box.focus)

            sub = subtitles.get(box.person, "")
            disp = display_names[box.person]
            pill_w = pill_widths[box.person] * scale
            pill_h = (pill_h_sub if sub else pill_h_focus) * scale
            pill_x1 = int(round(cx - pill_w / 2))
            pill_y1 = int(round((box.y + avatar_d + avatar_gap) * scale))
            pill_x2 = pill_x1 + pill_w
            pill_y2 = pill_y1 + pill_h
            radius = int(round(7 * scale))

            draw.rounded_rectangle(
                (pill_x1, pill_y1, pill_x2, pill_y2),
                radius=radius,
                fill=_AV_PILL_FILL,
                outline=_AV_PILL_BORDER,
                width=max(1, scale),
            )

            nb = name_font.getbbox(disp)
            nw, nh = nb[2] - nb[0], nb[3] - nb[1]
            nx = cx - nw / 2 - nb[0]
            if sub:
                sb = sub_font.getbbox(sub)
                sw, sh = sb[2] - sb[0], sb[3] - sb[1]
                sx = cx - sw / 2 - sb[0]
                gap_lines = int(round(5 * scale))
                total_th = nh + gap_lines + sh
                top_y = pill_y1 + (pill_h - total_th) / 2
                draw.text((nx, top_y - nb[1]), disp, fill=_AV_TEXT, font=name_font)
                draw.text((sx, top_y + nh + gap_lines - sb[1]), sub, fill=_AV_SUBTEXT, font=sub_font)
            else:
                ny = pill_y1 + (pill_h - nh) / 2 - nb[1]
                draw.text((nx, ny), disp, fill=_AV_TEXT, font=name_font)

    w, h = img.size
    ratio = min(MAX_CANVAS_WIDTH / w, MAX_CANVAS_HEIGHT / h, 1.0)
    if ratio < 1.0:
        img = img.resize((max(1, int(w * ratio)), max(1, int(h * ratio))), Image.Resampling.LANCZOS)

    return _png(img)


def _render_avatar_cards(
    graph: FamilyGraph,
    focus: int,
    names: dict[int, str],
    avatars: Mapping[int, bytes] | None = None,
) -> BytesIO:
    """Compact multi-column branch-card avatar tree built for large families.

    Keeps the exact soft-slate avatar & pill aesthetic of ``_render_avatar_tree``,
    while wrapping major family branches into a balanced 2- or 3-column card grid
    with indented vertical subtrees so 30-60 person families stay sharp and readable.
    """
    root = graph.root_of(focus)
    name_font_1x = _font_named("OpenSans-SemiBold.ttf", 13)
    sub_font_1x = _font_named("OpenSans.ttf", 11)
    header_font_1x = _font_named("OpenSans-Bold.ttf", 14)

    root_unit, every_unit = _build_units(graph, root, focus=focus, names=names, font=name_font_1x)
    if root_unit is None:
        raise ValueError("nothing to draw")

    subtitles: dict[int, str] = {}
    for unit in every_unit:
        for box in unit.boxes:
            subtitles[box.person] = _relation_subtitle(graph, focus, box.person)

    # Peel single-child top trunk (e.g. Gen 0 -> Gen 1 -> branching Gen 2)
    trunk: list[Unit] = [root_unit]
    branch_host = root_unit
    while len(branch_host.children) == 1 and len(trunk) < 3:
        _, only_child = branch_host.children[0]
        if not only_child.children:
            break
        trunk.append(only_child)
        branch_host = only_child

    branches: list[Unit] = [child for _, child in branch_host.children]

    # If the family has no real branches (pure linear chain), put the whole tree in 1 card
    if not branches:
        branches = [root_unit]
        trunk = []

    def flatten_branch(unit: Unit, depth: int = 0) -> list[tuple[Unit, int, int | None]]:
        """Flatten a subtree into (unit, rel_depth, parent_row_index) rows."""
        rows: list[tuple[Unit, int, int | None]] = []

        def _walk(u: Unit, d: int, p_idx: int | None) -> None:
            my_idx = len(rows)
            rows.append((u, d, p_idx))
            for _, ch in u.children:
                _walk(ch, d + 1, my_idx)

        _walk(unit, depth, None)
        return rows

    def count_people_in(unit: Unit) -> int:
        return len(unit.boxes) + sum(count_people_in(ch) for _, ch in unit.children)

    # Geometry constants (in 1x design pixels, rendered at 2x)
    av_d = 40
    row_h = 56
    indent_step = 26
    card_pad_x = 18
    card_pad_top = 46  # room for branch header bar
    card_pad_bottom = 16
    card_gap = 20
    margin_x = 36
    margin_y = 32
    spouse_line_w = 24
    person_text_gap = 10

    branch_rows: list[tuple[Unit, list[tuple[Unit, int, int | None]], int]] = []
    for b_unit in branches:
        rows = flatten_branch(b_unit, 0)
        branch_rows.append((b_unit, rows, count_people_in(b_unit)))

    # Measure minimum comfortable width for each branch card so no names collide
    def row_needed_width(unit: Unit, rel_depth: int) -> int:
        x = card_pad_x + rel_depth * indent_step
        for idx, box in enumerate(unit.boxes):
            disp = _truncate_text(box.label, name_font_1x, 128)
            sub = subtitles.get(box.person, "")
            tw = max(
                int(math.ceil(name_font_1x.getlength(disp))),
                int(math.ceil(sub_font_1x.getlength(sub))) if sub else 0,
            )
            x += av_d + person_text_gap + max(72, tw)
            if idx < len(unit.boxes) - 1:
                x += spouse_line_w + 16
        return x + card_pad_x

    max_row_w = 420
    for _, rows, _ in branch_rows:
        for u, d, _ in rows:
            max_row_w = max(max_row_w, row_needed_width(u, d))
    col_w = min(580, max(430, max_row_w))

    total_people = sum(len(u.boxes) for u in every_unit)
    if len(branch_rows) == 1:
        num_cols = 1
    elif len(branch_rows) >= 4 and total_people >= 32:
        num_cols = 3
    else:
        num_cols = 2

    # Pack branch cards into shortest column (masonry) keeping largest branches balanced
    indexed_cards = []
    for idx, (b_unit, rows, p_count) in enumerate(branch_rows):
        h = card_pad_top + len(rows) * row_h + card_pad_bottom
        indexed_cards.append((idx, b_unit, rows, p_count, h))

    col_heights = [0] * num_cols
    col_items: list[list[tuple[int, Unit, list[tuple[Unit, int, int | None]], int, int, int]]] = [
        [] for _ in range(num_cols)
    ]
    # Place taller branches first for balanced column heights
    for item in sorted(indexed_cards, key=lambda x: (-x[4], x[0])):
        target_col = min(range(num_cols), key=lambda c: col_heights[c])
        y_off = col_heights[target_col]
        col_items[target_col].append((*item, y_off))
        col_heights[target_col] += item[4] + card_gap

    grid_w = num_cols * col_w + (num_cols - 1) * card_gap
    grid_h = max(col_heights) - card_gap if any(col_heights) else 0

    # Top trunk layout (classic centered avatars above the branch grid)
    trunk_av_d = 58
    trunk_av_gap = 6
    trunk_pill_h = 38
    trunk_node_h = trunk_av_d + trunk_av_gap + trunk_pill_h
    trunk_row_gap = 36
    trunk_couple_gap = 34

    header_bar_h = 38
    trunk_h = 0
    if trunk:
        trunk_h = len(trunk) * trunk_node_h + (len(trunk) - 1) * trunk_row_gap + 34

    canvas_w = max(560, grid_w + margin_x * 2)
    canvas_h = margin_y + header_bar_h + trunk_h + grid_h + margin_y
    grid_top = margin_y + header_bar_h + trunk_h
    grid_left = (canvas_w - grid_w) // 2

    scale = 2
    if canvas_w * scale > MAX_CANVAS_WIDTH or canvas_h * scale > MAX_CANVAS_HEIGHT:
        scale = 1

    img = Image.new("RGB", (canvas_w * scale, canvas_h * scale), _AV_BG)
    draw = ImageDraw.Draw(img)

    title_font = _font_named("OpenSans-Bold.ttf", 16 * scale)
    card_title_font = _font_named("OpenSans-Bold.ttf", 13 * scale)
    badge_font = _font_named("OpenSans-SemiBold.ttf", 11 * scale)
    name_font = _font_named("OpenSans-SemiBold.ttf", 13 * scale)
    sub_font = _font_named("OpenSans.ttf", 11 * scale)
    trunk_initial_font = _font_named("OpenSans-Bold.ttf", 22 * scale)
    card_initial_font = _font_named("OpenSans-Bold.ttf", 16 * scale)

    line_w = max(2, int(round(1.8 * scale)))
    spouse_w = max(2, int(round(1.6 * scale)))
    avatars_map = avatars or {}

    # Top title bar
    focus_name = names.get(focus) or f"User {focus}"
    header_text = f"{focus_name}'s Family Tree"
    meta_text = f"{total_people} members · {len(branch_rows)} branch{'es' if len(branch_rows) != 1 else ''}"
    draw.text((margin_x * scale, margin_y * scale), header_text, fill=_AV_TEXT, font=title_font)
    meta_w = badge_font.getlength(meta_text)
    draw.text(
        ((canvas_w - margin_x) * scale - meta_w, (margin_y + 4) * scale),
        meta_text,
        fill=_AV_SUBTEXT,
        font=badge_font,
    )

    # Draw top trunk (if any)
    trunk_bottom_cx = canvas_w / 2
    if trunk:
        trunk_positions: list[list[tuple[Box, float, float]]] = []
        y_cur = margin_y + header_bar_h + 6
        for t_unit in trunk:
            widths = []
            for box in t_unit.boxes:
                sub = subtitles.get(box.person, "")
                disp = _truncate_text(box.label, name_font_1x, 118)
                nw = int(math.ceil(name_font_1x.getlength(disp)))
                sw = int(math.ceil(sub_font_1x.getlength(sub))) if sub else 0
                widths.append(max(trunk_av_d + 12, max(nw, sw) + 22))
            total_w = sum(widths) + trunk_couple_gap * (len(widths) - 1)
            x_cur = (canvas_w - total_w) / 2
            row_pos: list[tuple[Box, float, float]] = []
            for box, bw in zip(t_unit.boxes, widths, strict=False):
                row_pos.append((box, x_cur + bw / 2, y_cur))
                x_cur += bw + trunk_couple_gap
            trunk_positions.append(row_pos)
            y_cur += trunk_node_h + trunk_row_gap

        # Vertical connectors between trunk levels
        for lvl_idx in range(len(trunk_positions) - 1):
            parent_row = trunk_positions[lvl_idx]
            child_row = trunk_positions[lvl_idx + 1]
            # Find which box in parent_row is parent of child_row[0]
            child_head_id = trunk[lvl_idx + 1].head.person
            p_cx = parent_row[0][1]
            p_y = parent_row[0][2]
            for pb, bx, by in parent_row:
                if child_head_id in graph.children_of(pb.person):
                    p_cx, p_y = bx, by
                    break
            c_cx, c_y = child_row[0][1], child_row[0][2]
            p_bot = (p_y + trunk_node_h) * scale
            mid_y = (p_y + trunk_node_h + trunk_row_gap / 2) * scale
            draw.line([(p_cx * scale, p_bot), (p_cx * scale, mid_y)], fill=_AV_LINE, width=line_w)
            draw.line([(p_cx * scale, mid_y), (c_cx * scale, mid_y)], fill=_AV_LINE, width=line_w)
            draw.line([(c_cx * scale, mid_y), (c_cx * scale, (c_y - 2) * scale)], fill=_AV_LINE, width=line_w)

        # Drop line from bottom trunk unit to branch grid
        last_row = trunk_positions[-1]
        trunk_bottom_cx = last_row[0][1]
        trunk_bottom_y = last_row[0][2] + trunk_node_h
        bus_y = grid_top - 14
        draw.line(
            [(trunk_bottom_cx * scale, trunk_bottom_y * scale), (trunk_bottom_cx * scale, bus_y * scale)],
            fill=_AV_LINE,
            width=line_w,
        )
        if num_cols > 1:
            col_centers = [grid_left + c * (col_w + card_gap) + col_w / 2 for c in range(num_cols)]
            draw.line(
                [(col_centers[0] * scale, bus_y * scale), (col_centers[-1] * scale, bus_y * scale)],
                fill=_AV_LINE,
                width=line_w,
            )
            for ccx in col_centers:
                draw.line([(ccx * scale, bus_y * scale), (ccx * scale, grid_top * scale)], fill=_AV_LINE, width=line_w)
        else:
            draw.line(
                [(trunk_bottom_cx * scale, bus_y * scale), (trunk_bottom_cx * scale, grid_top * scale)],
                fill=_AV_LINE,
                width=line_w,
            )

        # Paint trunk spouses, avatars, and pills
        td_px = trunk_av_d * scale
        for row_pos in trunk_positions:
            for (_, cx1, y1), (_, cx2, _) in zip(row_pos, row_pos[1:], strict=False):
                _draw_dashed_hline(
                    draw,
                    (cx1 + trunk_av_d / 2 + 5) * scale,
                    (cx2 - trunk_av_d / 2 - 5) * scale,
                    (y1 + trunk_av_d / 2) * scale,
                    fill=_AV_SPOUSE_LINE,
                    width=spouse_w,
                    dash=6 * scale,
                    gap=5 * scale,
                )
            for box, cx, y in row_pos:
                av_x = int(round((cx - trunk_av_d / 2) * scale))
                av_y = int(round(y * scale))
                _paste_circular_avatar(
                    img, avatars_map.get(box.person), box.label, (av_x, av_y), td_px, trunk_initial_font
                )
                _draw_avatar_ring(draw, av_x, av_y, td_px, scale, focused=box.focus)

                sub = subtitles.get(box.person, "")
                disp = _truncate_text(box.label, name_font_1x, 118)
                nw = int(math.ceil(name_font_1x.getlength(disp)))
                sw = int(math.ceil(sub_font_1x.getlength(sub))) if sub else 0
                pw = max(62 if not sub else 76, max(nw, sw) + 22) * scale
                ph = (trunk_pill_h if sub else 26) * scale
                px1 = int(round(cx * scale - pw / 2))
                py1 = int(round((y + trunk_av_d + trunk_av_gap) * scale))
                draw.rounded_rectangle(
                    (px1, py1, px1 + pw, py1 + ph),
                    radius=7 * scale,
                    fill=_AV_PILL_FILL,
                    outline=_AV_PILL_BORDER,
                    width=max(1, scale),
                )
                nb = name_font.getbbox(disp)
                nw_px, nh_px = nb[2] - nb[0], nb[3] - nb[1]
                nx = cx * scale - nw_px / 2 - nb[0]
                if sub:
                    sb = sub_font.getbbox(sub)
                    sw_px, sh_px = sb[2] - sb[0], sb[3] - sb[1]
                    sx = cx * scale - sw_px / 2 - sb[0]
                    gap_l = 4 * scale
                    top_y = py1 + (ph - (nh_px + gap_l + sh_px)) / 2
                    draw.text((nx, top_y - nb[1]), disp, fill=_AV_TEXT, font=name_font)
                    draw.text((sx, top_y + nh_px + gap_l - sb[1]), sub, fill=_AV_SUBTEXT, font=sub_font)
                else:
                    ny = py1 + (ph - nh_px) / 2 - nb[1]
                    draw.text((nx, ny), disp, fill=_AV_TEXT, font=name_font)

    # Draw branch cards
    cd_px = av_d * scale
    for col_idx, items in enumerate(col_items):
        col_x = grid_left + col_idx * (col_w + card_gap)
        for _, b_unit, rows, p_count, card_h, y_off in items:
            card_y = grid_top + y_off
            cx0, cy0 = col_x * scale, card_y * scale
            cx1, cy1 = (col_x + col_w) * scale, (card_y + card_h) * scale

            # Card container
            draw.rounded_rectangle(
                (cx0, cy0, cx1, cy1),
                radius=12 * scale,
                fill=_AV_CARD_FILL,
                outline=_AV_CARD_BORDER,
                width=max(1, scale),
            )
            # Header strip
            hdr_h = 34
            draw.rounded_rectangle(
                (cx0, cy0, cx1, (card_y + hdr_h) * scale),
                radius=12 * scale,
                fill=_AV_CARD_HEADER,
            )
            draw.rectangle(
                (cx0 + scale, (card_y + hdr_h - 10) * scale, cx1 - scale, (card_y + hdr_h) * scale),
                fill=_AV_CARD_HEADER,
            )
            draw.line(
                [(cx0, (card_y + hdr_h) * scale), (cx1, (card_y + hdr_h) * scale)],
                fill=_AV_CARD_BORDER,
                width=max(1, scale),
            )

            branch_label = _truncate_text(f"{b_unit.head.label}'s Branch", header_font_1x, col_w - 110)
            draw.text(((col_x + 14) * scale, (card_y + 9) * scale), branch_label, fill=_AV_TEXT, font=card_title_font)
            count_lbl = f"{p_count} member{'s' if p_count != 1 else ''}"
            cw = badge_font.getlength(count_lbl)
            draw.text(
                ((col_x + col_w - 14) * scale - cw, (card_y + 10) * scale),
                count_lbl,
                fill=_AV_SUBTEXT,
                font=badge_font,
            )

            # Compute row positions inside card
            row_ys = [card_y + card_pad_top + r_idx * row_h for r_idx in range(len(rows))]

            # 1. Tree elbow connectors between parent rows and child rows
            children_by_parent: dict[int, list[int]] = {}
            for r_idx, (_, _, p_idx) in enumerate(rows):
                if p_idx is not None:
                    children_by_parent.setdefault(p_idx, []).append(r_idx)

            for p_idx, child_indices in children_by_parent.items():
                _, p_depth, _ = rows[p_idx]
                stem_x = (col_x + card_pad_x + p_depth * indent_step + av_d / 2) * scale
                start_y = (row_ys[p_idx] + av_d + 2) * scale
                last_child_mid_y = (row_ys[child_indices[-1]] + av_d / 2) * scale
                draw.line([(stem_x, start_y), (stem_x, last_child_mid_y)], fill=_AV_LINE, width=line_w)

                for c_idx in child_indices:
                    _, c_depth, _ = rows[c_idx]
                    cy_mid = (row_ys[c_idx] + av_d / 2) * scale
                    child_left_x = (col_x + card_pad_x + c_depth * indent_step - 4) * scale
                    draw.line([(stem_x, cy_mid), (child_left_x, cy_mid)], fill=_AV_LINE, width=line_w)

            # 2. Draw people & dashed spouse connectors in each row
            for r_idx, (unit, rel_depth, _) in enumerate(rows):
                ry = row_ys[r_idx]
                avail_w = col_w - card_pad_x * 2 - rel_depth * indent_step
                n_boxes = len(unit.boxes)
                # Divide available text room cleanly if married/co-parented
                per_text_max = max(
                    68,
                    int(
                        (avail_w - n_boxes * (av_d + person_text_gap) - max(0, n_boxes - 1) * (spouse_line_w + 14))
                        / n_boxes
                    ),
                )

                x_cur = col_x + card_pad_x + rel_depth * indent_step
                for b_idx, box in enumerate(unit.boxes):
                    av_x = int(round(x_cur * scale))
                    av_y = int(round(ry * scale))
                    _paste_circular_avatar(
                        img, avatars_map.get(box.person), box.label, (av_x, av_y), cd_px, card_initial_font
                    )
                    _draw_avatar_ring(draw, av_x, av_y, cd_px, scale, focused=box.focus)

                    tx = x_cur + av_d + person_text_gap
                    sub = subtitles.get(box.person, "")
                    disp = _truncate_text(box.label, name_font_1x, per_text_max)
                    sub_disp = _truncate_text(sub, sub_font_1x, per_text_max) if sub else ""

                    if sub_disp:
                        draw.text((tx * scale, (ry + 5) * scale), disp, fill=_AV_TEXT, font=name_font)
                        draw.text((tx * scale, (ry + 22) * scale), sub_disp, fill=_AV_SUBTEXT, font=sub_font)
                    else:
                        draw.text((tx * scale, (ry + 12) * scale), disp, fill=_AV_TEXT, font=name_font)

                    text_w = max(
                        int(math.ceil(name_font_1x.getlength(disp))),
                        int(math.ceil(sub_font_1x.getlength(sub_disp))) if sub_disp else 0,
                    )
                    x_cur = tx + text_w + 8

                    if b_idx < n_boxes - 1:
                        _draw_dashed_hline(
                            draw,
                            x_cur * scale,
                            (x_cur + spouse_line_w) * scale,
                            (ry + av_d / 2) * scale,
                            fill=_AV_SPOUSE_LINE,
                            width=spouse_w,
                            dash=5 * scale,
                            gap=4 * scale,
                        )
                        x_cur += spouse_line_w + 6

    w, h = img.size
    ratio = min(MAX_CANVAS_WIDTH / w, MAX_CANVAS_HEIGHT / h, 1.0)
    if ratio < 1.0:
        img = img.resize((max(1, int(w * ratio)), max(1, int(h * ratio))), Image.Resampling.LANCZOS)

    return _png(img)


# ---------------------------------------------------------------------------
# Customize preview
# ---------------------------------------------------------------------------
