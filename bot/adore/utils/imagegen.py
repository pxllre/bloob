"""
Stats image generator using PIL for Discord bot statistics.

Everything is drawn from scratch on a blank canvas (no pre-made templates).
The whole card is authored in a 1280x720 "design space" and rendered at a
higher supersampled resolution for crisp text and graphics.
"""

import logging
import os
from io import BytesIO

from PIL import Image, ImageChops, ImageDraw, ImageFont

log = logging.getLogger(__name__)


class _ScaledDraw:
    """Thin ImageDraw wrapper that scales design-space coords by a factor.

    Fonts passed in are expected to already be sized for the scaled space
    (see StatsImageGenerator._font). Coordinate/length inputs are in design
    units and multiplied by ``s`` before hitting the real ImageDraw.
    """

    def __init__(self, draw: ImageDraw.ImageDraw, s: float):
        self._d = draw
        self._s = s

    def _p(self, xy):
        return (xy[0] * self._s, xy[1] * self._s)

    def _seq(self, pts):
        return [(x * self._s, y * self._s) for (x, y) in pts]

    def _box(self, box):
        return [box[0] * self._s, box[1] * self._s, box[2] * self._s, box[3] * self._s]

    def text(self, xy, *args, **kwargs):
        self._d.text(self._p(xy), *args, **kwargs)

    def line(self, pts, **kwargs):
        if "width" in kwargs and kwargs["width"]:
            kwargs["width"] = max(1, int(kwargs["width"] * self._s))
        self._d.line(self._seq(pts), **kwargs)

    def ellipse(self, box, **kwargs):
        if "width" in kwargs and kwargs["width"]:
            kwargs["width"] = max(1, int(kwargs["width"] * self._s))
        self._d.ellipse(self._box(box), **kwargs)

    def rounded_rectangle(self, box, radius=0, **kwargs):
        if "width" in kwargs and kwargs["width"]:
            kwargs["width"] = max(1, int(kwargs["width"] * self._s))
        self._d.rounded_rectangle(self._box(box), radius=radius * self._s, **kwargs)

    def rectangle(self, box, **kwargs):
        if "width" in kwargs and kwargs["width"]:
            kwargs["width"] = max(1, int(kwargs["width"] * self._s))
        self._d.rectangle(self._box(box), **kwargs)

    def polygon(self, pts, **kwargs):
        self._d.polygon(self._seq(pts), **kwargs)


class StatsImageGenerator:
    """Generate statistics images entirely with PIL."""

    # Design space (authoring resolution)
    WIDTH = 1280
    HEIGHT = 720
    MARGIN = 40
    # Supersample factor -> final output is WIDTH*SS x HEIGHT*SS
    SS = 2

    # Base colours (dark monochrome, matching the website)
    BG_TOP = (14, 15, 19)  # ~#0e0f13
    BG_BOTTOM = (6, 7, 9)  # ~#060709
    PANEL_FILL = (19, 21, 26)
    PANEL_FILL_ALT = (25, 27, 33)
    PANEL_BORDER = (35, 38, 45)
    GRID = (30, 33, 40)

    # Text colours
    TEXT_PRIMARY = (240, 241, 244)
    TEXT_SECONDARY = (166, 169, 178)
    TEXT_MUTED = (110, 113, 123)

    # Monochrome accent ramp (one hue, stepped by lightness)
    ACCENT_MSG = (240, 241, 245)  # bright white -> messages / primary
    ACCENT_VOICE = (150, 154, 164)  # mid grey     -> voice
    ACCENT_INVITE = (92, 96, 108)  # dim grey     -> invites / members
    POS = (219, 221, 227)  # light delta (up)
    NEG = (108, 111, 121)  # dim delta (down)

    def __init__(self):
        self._font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}
        self._fonts_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets", "fonts")

    # ------------------------------------------------------------------ fonts
    def _font(self, size: int, italic: bool = False) -> ImageFont.FreeTypeFont:
        """Load (and cache) an OpenSans font, pre-scaled by the SS factor."""
        name = "OpenSans-Italic.ttf" if italic else "OpenSans.ttf"
        scaled = int(round(size * self.SS))
        key = (name, scaled)
        if key not in self._font_cache:
            try:
                path = os.path.join(self._fonts_dir, name)
                self._font_cache[key] = ImageFont.truetype(path, scaled)
            except Exception as e:
                print(f"[Stats] Failed to load font {name}@{scaled}: {e}")
                self._font_cache[key] = ImageFont.load_default()
        return self._font_cache[key]

    def _text_w(self, text: str, size: int) -> float:
        """Width of text in DESIGN units."""
        return self._font(size).getlength(text) / self.SS

    # ------------------------------------------------------------- canvas / bg
    def _new_canvas(self) -> tuple[Image.Image, "_ScaledDraw"]:
        """Supersampled canvas with a subtle dark vertical gradient background."""
        w = self.WIDTH * self.SS
        h = self.HEIGHT * self.SS
        grad = Image.new("RGB", (1, self.HEIGHT))
        for row in range(self.HEIGHT):
            t = row / self.HEIGHT
            r = int(self.BG_TOP[0] + (self.BG_BOTTOM[0] - self.BG_TOP[0]) * t)
            g = int(self.BG_TOP[1] + (self.BG_BOTTOM[1] - self.BG_TOP[1]) * t)
            b = int(self.BG_TOP[2] + (self.BG_BOTTOM[2] - self.BG_TOP[2]) * t)
            grad.putpixel((0, row), (r, g, b))
        img = grad.resize((w, h)).convert("RGBA")
        draw = _ScaledDraw(ImageDraw.Draw(img), self.SS)
        return img, draw

    def _panel(self, draw: "_ScaledDraw", box, radius: int = 18, fill=None, border=None):
        fill = self.PANEL_FILL if fill is None else fill
        border = self.PANEL_BORDER if border is None else border
        draw.rounded_rectangle(box, radius=radius, fill=fill, outline=border, width=1)

    def _finish(self, img: Image.Image) -> BytesIO:
        buffer = BytesIO()
        img.save(buffer, format="PNG")
        buffer.seek(0)
        return buffer

    def _paste_avatar(
        self,
        img: Image.Image,
        avatar: Image.Image | None,
        x: int,
        y: int,
        size: int,
        radius: int,
        fallback_letter: str = "?",
    ):
        s = self.SS
        px, py, ps = int(x * s), int(y * s), int(size * s)
        mask = Image.new("L", (ps, ps), 0)
        ImageDraw.Draw(mask).rounded_rectangle([(0, 0), (ps, ps)], radius=radius * s, fill=255)
        if avatar is not None:
            icon = avatar.resize((ps, ps), Image.Resampling.LANCZOS)
            icon.putalpha(mask)
            img.paste(icon, (px, py), icon)
        else:
            tile = Image.new("RGBA", (ps, ps), (46, 48, 55, 255))
            td = ImageDraw.Draw(tile)
            letter = (fallback_letter or "?")[0].upper()
            td.text((ps / 2, ps / 2), letter, font=self._font(int(size * 0.5)), fill=self.TEXT_SECONDARY, anchor="mm")
            tile.putalpha(mask)
            img.paste(tile, (px, py), tile)

    # --------------------------------------------------------------- utilities
    def _truncate(self, text: str, size: int, max_w: int) -> str:
        if self._text_w(text, size) <= max_w:
            return text
        ell = "..."
        while text and self._text_w(text + ell, size) > max_w:
            text = text[:-1]
        return text + ell

    def _smooth(self, data: list, window: int) -> list:
        """Light centered moving average to calm zig-zag while keeping shape."""
        if not window or window < 1 or len(data) < 3:
            return list(data)
        out = []
        n = len(data)
        for i in range(n):
            lo = max(0, i - window)
            hi = min(n, i + window + 1)
            seg = data[lo:hi]
            out.append(sum(seg) / len(seg))
        return out

    def _draw_area_chart(
        self,
        img: Image.Image,
        x,
        y,
        width,
        height,
        series: list[tuple[tuple[int, int, int], list]],
        gridlines: int = 0,
        smooth: int = 0,
    ):
        """Multi-series line/area chart (design-space coords).

        Connects the data points with straight anti-aliased segments (sharp
        corners, no curve smoothing) over a subtle gradient shade. An optional
        light moving average (``smooth``) softens the zig-zag without changing
        the chart width. Flat/zero series still render as a baseline line.
        """
        s = self.SS
        tx, ty = int(x * s), int(y * s)
        tw_out, th_out = int(width * s), int(height * s)

        datasets = [(c, d) for c, d in series if d and len(d) >= 2]
        if not datasets:
            return

        # Trim the leading span where every series is still zero, so a new /
        # sparse server uses the full chart width for the days that actually
        # have data instead of a long flat run on the left. (All series share
        # the same length/x-axis, so they stay aligned.)
        maxlen = max(len(d) for _, d in datasets)
        start = 0
        for i in range(maxlen):
            if any(i < len(d) and d[i] > 0 for _, d in datasets):
                start = i
                break
        start = min(start, max(0, maxlen - 2))  # always keep >= 2 points
        if start > 0:
            datasets = [(c, d[start:]) for c, d in datasets]

        ss2 = 3
        tw, th = tw_out * ss2, th_out * ss2
        layer = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
        ldraw = ImageDraw.Draw(layer)

        pad_top = th * 0.12
        pad_bottom = th * 0.08
        usable = th - pad_top - pad_bottom
        baseline = th - pad_bottom
        line_w = max(1, int(2.2 * s * ss2))
        fill_strength = 55  # subtle gradient shade under each line

        for color, data in datasets:
            data = self._smooth(data, smooth)
            mx = max(data) or 1
            mn = min(data)
            seg = tw / (len(data) - 1) if len(data) > 1 else tw
            pts = []
            for i, v in enumerate(data):
                norm = (v - mn) / (mx - mn) if mx > mn else 0.5
                pts.append((i * seg, pad_top + usable - (norm * usable * 0.86)))
            if len(pts) < 2:
                continue

            # gradient area fill fading quickly toward the baseline
            poly = pts + [(tw, baseline), (0, baseline)]
            mask = Image.new("L", (tw, th), 0)
            ImageDraw.Draw(mask).polygon(poly, fill=255)
            grad = Image.new("L", (1, th), 0)
            for row in range(th):
                t = row / th
                grad.putpixel((0, row), int(max(0, fill_strength * (1 - t) ** 2.2)))
            grad = grad.resize((tw, th))
            fill_alpha = ImageChops.multiply(mask, grad)
            fill_layer = Image.new("RGBA", (tw, th), color + (255,))
            fill_layer.putalpha(fill_alpha)
            layer.alpha_composite(fill_layer)

            # straight anti-aliased segments through the data points
            ldraw.line(pts, fill=color + (255,), width=line_w, joint="curve")

        layer = layer.resize((tw_out, th_out), Image.Resampling.LANCZOS)
        img.paste(layer, (tx, ty), layer)

    def _draw_sparkline(self, img: Image.Image, x, y, width, height, data: list, color: tuple[int, int, int]):
        """Tiny filled sparkline (design-space coords)."""
        if not data or not any(v > 0 for v in data):
            return
        self._draw_area_chart(img, x, y, width, height, [(color, data)])

    def _draw_donut(
        self, img: Image.Image, cx, cy, radius, thickness, segments: list[tuple[float, tuple[int, int, int]]]
    ):
        """Donut ring from (value, color) segments (design-space coords)."""
        s = self.SS
        ss2 = 3
        R = int(radius * s * ss2)
        pad = int(thickness * s * ss2)
        size = (R + pad) * 2
        layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        box = [pad, pad, pad + 2 * R, pad + 2 * R]
        total = sum(v for v, _ in segments) or 1
        start = -90.0
        w = int(thickness * s * ss2)
        # track
        d.arc(box, 0, 360, fill=(255, 255, 255, 22), width=w)
        for value, color in segments:
            if value <= 0:
                continue
            end = start + 360.0 * (value / total)
            d.arc(box, start, end, fill=color + (255,), width=w)
            start = end
        layer = layer.resize((size // ss2, size // ss2), Image.Resampling.LANCZOS)
        px = int(cx * s - layer.width / 2)
        py = int(cy * s - layer.height / 2)
        img.paste(layer, (px, py), layer)

    def _draw_donut_panel(self, img, draw, box, title, segments, center_text, legend, show_values: bool = True):
        """Panel: title, a donut on the left, and a legend on the right.

        legend: list of (label, value_str, color)
        """
        x0, y0, x1, y1 = box
        self._panel(draw, box, radius=18)
        draw.text((x0 + 24, y0 + 30), title, font=self._font(20), fill=self.TEXT_PRIMARY, anchor="lm")

        # Donut on the left, sized to the panel with breathing room
        content_top = y0 + 56
        radius = min(42, (y1 - content_top) / 2 - 8)
        dcx = x0 + 26 + radius
        dcy = (content_top + y1) / 2
        self._draw_donut(img, dcx, dcy, radius, radius * 0.34, segments)
        draw.text((dcx, dcy), center_text, font=self._font(18), fill=self.TEXT_PRIMARY, anchor="mm")

        # Legend rows on the right, with a comfortable gap from the donut
        lx = dcx + radius + 34
        n = max(1, len(legend))
        row_h = (y1 - content_top) / n
        for i, (label, value, color) in enumerate(legend):
            ry = content_top + row_h * (i + 0.5)
            draw.ellipse([lx, ry - 6, lx + 12, ry + 6], fill=color)
            draw.text((lx + 22, ry), label, font=self._font(16), fill=self.TEXT_SECONDARY, anchor="lm")
            if show_values and value:
                draw.text((x1 - 22, ry), value, font=self._font(16), fill=self.TEXT_PRIMARY, anchor="rm")

    def _draw_heatmap(self, draw: "_ScaledDraw", box, data: list, color: tuple[int, int, int]):
        """Compact GitHub-style contribution grid (design-space coords).

        Days flow down each week column (7 rows = weekdays, columns = weeks),
        using small fixed-size rounded cells with discrete intensity levels.
        The grid is centered within ``box`` rather than stretched to fill it.
        """
        x0, y0, x1, y1 = box
        n = len(data)
        rows = 7
        cols = (n + rows - 1) // rows
        gap = 4
        avail_w = x1 - x0
        avail_h = y1 - y0
        # small cell, capped so it stays GitHub-sized rather than stretching
        cell = min((avail_w - gap * (cols - 1)) / cols, (avail_h - gap * (rows - 1)) / rows, 15)
        grid_w = cols * cell + (cols - 1) * gap
        grid_h = rows * cell + (rows - 1) * gap
        ox = x0 + (avail_w - grid_w) / 2
        oy = y0 + (avail_h - grid_h) / 2

        mx = max(data) or 1
        empty = (30, 32, 38)
        base = self.PANEL_FILL
        # discrete blend steps: darker for low activity, near-white for high,
        # spread wider so levels are easy to tell apart (but not harsh)
        level_t = {1: 0.16, 2: 0.40, 3: 0.66, 4: 1.0}
        total_cells = cols * rows
        for i in range(total_cells):
            c = i // rows  # week column
            r = i % rows  # weekday row
            cx0 = ox + c * (cell + gap)
            cy0 = oy + r * (cell + gap)
            v = data[i] if i < len(data) else 0
            if v <= 0:
                fill = empty
            else:
                level = 1 + min(3, int((v / mx) * 4))  # 1..4
                t = level_t[level]
                fill = tuple(int(base[k] + (color[k] - base[k]) * t) for k in range(3))
            draw.rounded_rectangle([cx0, cy0, cx0 + cell, cy0 + cell], radius=cell * 0.25, fill=fill)

    def _draw_heatmap_panel(self, img, draw, box, title, data, color):
        """Panel with a title and a compact GitHub-style heatmap below it."""
        x0, y0, x1, y1 = box
        self._panel(draw, box, radius=18)
        draw.text((x0 + 26, y0 + 30), title, font=self._font(20), fill=self.TEXT_PRIMARY, anchor="lm")
        self._draw_heatmap(draw, (x0 + 26, y0 + 56, x1 - 26, y1 - 20), data, color)

    def _draw_hbars(
        self, draw: "_ScaledDraw", box, title: str, rows: list[tuple[str, str, float, tuple[int, int, int]]]
    ):
        """Panel with horizontal progress bars: (label, value, frac, color)."""
        x0, y0, x1, y1 = box
        self._panel(draw, box, radius=18)
        draw.text((x0 + 26, y0 + 30), title, font=self._font(20), fill=self.TEXT_PRIMARY, anchor="lm")
        if not rows:
            return
        bar_x0 = x0 + 26
        bar_x1 = x1 - 26
        bar_h = 12
        label_gap = 20  # space between label row and its bar

        list_top = y0 + 58
        list_bottom = y1 - 20
        row_h = (list_bottom - list_top) / len(rows)
        for i, (label, value, frac, color) in enumerate(rows):
            row_top = list_top + row_h * i
            text_y = row_top + row_h * 0.32
            draw.text(
                (bar_x0, text_y),
                self._truncate(label, 17, (x1 - x0) * 0.55),
                font=self._font(17),
                fill=self.TEXT_PRIMARY,
                anchor="lm",
            )
            draw.text((bar_x1, text_y), value, font=self._font(16), fill=self.TEXT_SECONDARY, anchor="rm")
            # bar track
            tby = text_y + label_gap
            draw.rounded_rectangle([bar_x0, tby, bar_x1, tby + bar_h], radius=bar_h / 2, fill=(48, 51, 59))
            frac = max(0.04, min(1.0, frac))
            fill_x1 = bar_x0 + (bar_x1 - bar_x0) * frac
            draw.rounded_rectangle([bar_x0, tby, fill_x1, tby + bar_h], radius=bar_h / 2, fill=color)

    def _draw_kpi_card(
        self,
        img: Image.Image,
        draw: "_ScaledDraw",
        box,
        label: str,
        value: str,
        color: tuple[int, int, int],
        spark: list,
        delta: float | None,
    ):
        """A metric card: label, big value, delta chip, and a sparkline."""
        x0, y0, x1, y1 = box
        self._panel(draw, box, radius=16, fill=self.PANEL_FILL)
        # accent dot + label
        draw.ellipse([x0 + 24, y0 + 28, x0 + 36, y0 + 40], fill=color)
        draw.text((x0 + 48, y0 + 34), label, font=self._font(17), fill=self.TEXT_SECONDARY, anchor="lm")
        # big value
        draw.text((x0 + 24, y0 + 74), value, font=self._font(34), fill=self.TEXT_PRIMARY, anchor="lm")
        # delta chip
        if delta is not None:
            up = delta >= 0
            chip = f"{'+' if up else ''}{delta:.0f}%"
            col = self.POS if up else self.NEG
            draw.text((x1 - 24, y0 + 40), chip, font=self._font(16), fill=col, anchor="rm")
        # sparkline along the bottom
        self._draw_sparkline(img, x0 + 20, y1 - 44, (x1 - x0) - 40, 34, spark, color)

    # ============================================================== sections
    def _draw_header(self, img, draw, title, subtitle, avatar, info):
        m = self.MARGIN
        icon_size = 92
        self._paste_avatar(img, avatar, m, 40, icon_size, 22, fallback_letter=title)
        tx = m + icon_size + 24
        draw.text((tx, 58), self._truncate(title, 38, 560), font=self._font(38), fill=self.TEXT_PRIMARY, anchor="lm")
        draw.text((tx, 100), subtitle, font=self._font(20), fill=self.TEXT_MUTED, anchor="lm")
        right = self.WIDTH - m
        gap = 190
        for i, (label, value) in enumerate(reversed(info)):
            cx = right - i * gap
            draw.text((cx, 58), label, font=self._font(16), fill=self.TEXT_MUTED, anchor="rm")
            draw.text((cx, 88), value, font=self._font(22), fill=self.TEXT_SECONDARY, anchor="rm")

    def _draw_stat_column(self, draw, box, title, dot_color, rows):
        x0, y0, x1, y1 = box
        self._panel(draw, box, radius=18)
        cx, cy = x0 + 26, y0 + 34
        draw.ellipse([cx - 6, cy - 6, cx + 6, cy + 6], fill=dot_color)
        draw.text((cx + 20, cy), title, font=self._font(22), fill=self.TEXT_PRIMARY, anchor="lm")
        draw.line([(x0 + 24, y0 + 60), (x1 - 24, y0 + 60)], fill=self.PANEL_BORDER, width=1)
        row_top = y0 + 60
        row_h = (y1 - row_top) / len(rows)
        for i, (label, value) in enumerate(rows):
            ry = row_top + row_h * (i + 0.5)
            draw.text((x0 + 26, ry), label, font=self._font(18), fill=self.TEXT_MUTED, anchor="lm")
            draw.text((x1 - 26, ry), value, font=self._font(22), fill=self.TEXT_PRIMARY, anchor="rm")

    def _draw_top_list(self, draw, box, title, entries):
        x0, y0, x1, y1 = box
        self._panel(draw, box, radius=18)
        draw.text((x0 + 26, y0 + 30), title, font=self._font(22), fill=self.TEXT_PRIMARY, anchor="lm")
        draw.line([(x0 + 24, y0 + 56), (x1 - 24, y0 + 56)], fill=self.PANEL_BORDER, width=1)
        top = y0 + 56
        row_h = (y1 - top) / max(1, len(entries))
        rank_colors = [self.ACCENT_MSG, self.ACCENT_VOICE, self.ACCENT_INVITE]
        for i, (name, value) in enumerate(entries):
            ry = top + row_h * (i + 0.5)
            bx = x0 + 26
            color = rank_colors[i % len(rank_colors)]
            draw.ellipse([bx - 3, ry - 13, bx + 23, ry + 13], fill=color)
            draw.text((bx + 10, ry), str(i + 1), font=self._font(16), fill=(20, 20, 22), anchor="mm")
            draw.text(
                (bx + 44, ry), self._truncate(name, 19, 220), font=self._font(19), fill=self.TEXT_PRIMARY, anchor="lm"
            )
            draw.text((x1 - 26, ry), value, font=self._font(19), fill=self.TEXT_SECONDARY, anchor="rm")

    def _draw_chart_panel(self, img, draw, box, title, series, heatmap=False):
        x0, y0, x1, y1 = box
        self._panel(draw, box, radius=18)
        draw.text((x0 + 26, y0 + 30), title, font=self._font(22), fill=self.TEXT_PRIMARY, anchor="lm")
        lx = x1 - 26
        for label, color, _ in reversed(series):
            tw = self._text_w(label, 16)
            draw.text((lx, y0 + 30), label, font=self._font(16), fill=self.TEXT_SECONDARY, anchor="rm")
            dot_x = lx - tw - 12
            draw.ellipse([dot_x - 6, y0 + 24, dot_x + 6, y0 + 36], fill=color)
            lx = dot_x - 22
        cx0, cy0, cx1, cy1 = x0 + 26, y0 + 56, x1 - 26, y1 - 20
        for i in range(1, 4):
            gy = cy0 + (cy1 - cy0) * i / 4
            draw.line([(cx0, gy), (cx1, gy)], fill=self.GRID, width=1)
        self._draw_area_chart(
            img, cx0, cy0, cx1 - cx0, cy1 - cy0, [(color, data) for _, color, data in series], smooth=2
        )

    # ================================================================ layouts
    def _layout_columns(self, img, draw, d):
        """Layout A: header + 3 stat columns + top list + area chart."""
        self._draw_header(img, draw, d["title"], d["subtitle"], d["avatar"], d["info"])
        m = self.MARGIN
        gap = 24
        col_y0, col_y1 = 168, 400
        col_w = (self.WIDTH - 2 * m - 2 * gap) / 3
        for i, col in enumerate(d["columns"]):
            x0 = m + i * (col_w + gap)
            self._draw_stat_column(draw, (x0, col_y0, x0 + col_w, col_y1), *col)
        bot_y0, bot_y1 = 424, self.HEIGHT - m
        left_w = 540
        self._draw_top_list(draw, (m, bot_y0, m + left_w, bot_y1), d["list_title"], d["list"])
        self._draw_chart_panel(
            img, draw, (m + left_w + gap, bot_y0, self.WIDTH - m, bot_y1), "Activity  ·  last 30 days", d["series"]
        )

    def _layout_kpi(self, img, draw, d):
        """Layout B: header + 4 KPI cards + tall activity chart + bottom row.

        Bottom row is 4 panels when ``list2`` is present (top members,
        secondary list, activity-split donut, message heatmap), otherwise the
        3-panel form (top members, donut, heatmap).

        Vertical bands (design units), 40px side/bottom margins:
          KPI 150..290, chart 308..508, bottom row 526..680.
        """
        self._draw_header(img, draw, d["title"], d["subtitle"], d["avatar"], d["info"])
        m = self.MARGIN
        gap = 20

        # KPI cards (a touch shorter to free vertical space for the chart)
        kpi_y0, kpi_y1 = 150, 290
        kpis = d["kpis"]
        kw = (self.WIDTH - 2 * m - gap * (len(kpis) - 1)) / len(kpis)
        for i, (label, value, color, spark, delta) in enumerate(kpis):
            x0 = m + i * (kw + gap)
            self._draw_kpi_card(img, draw, (x0, kpi_y0, x0 + kw, kpi_y1), label, value, color, spark, delta)

        # Full-width activity chart (taller now)
        ch_y0, ch_y1 = 308, 508
        self._draw_chart_panel(img, draw, (m, ch_y0, self.WIDTH - m, ch_y1), "Activity  ·  last 30 days", d["series"])

        # Bottom row
        r_y0, r_y1 = 526, self.HEIGHT - m
        donut_legend = list(
            zip(
                [l for l, _ in d["donut_labels"]],
                d.get("donut_values", ["" for _ in d["donut_labels"]]),
                [c for _, c in d["donut_labels"]],
                strict=False,
            )
        )

        if d.get("list2"):
            # 3 panels: top members | secondary list | message heatmap
            top_w, list2_w = 440, 380
            tx0 = m
            l2x0 = tx0 + top_w + gap
            hx0 = l2x0 + list2_w + gap
            self._draw_top_list(draw, (tx0, r_y0, tx0 + top_w, r_y1), d["list_title"], d["list"])
            self._draw_top_list(draw, (l2x0, r_y0, l2x0 + list2_w, r_y1), d["list2_title"], d["list2"])
            self._draw_heatmap_panel(
                img, draw, (hx0, r_y0, self.WIDTH - m, r_y1), "Messages  ·  90d", d["heatmap"], self.ACCENT_MSG
            )
        else:
            # 3 panels: top members | donut | heatmap
            top_w, donut_w = 520, 360
            tx0 = m
            dx0 = tx0 + top_w + gap
            hx0 = dx0 + donut_w + gap
            self._draw_top_list(draw, (tx0, r_y0, tx0 + top_w, r_y1), d["list_title"], d["list"])
            self._draw_donut_panel(
                img,
                draw,
                (dx0, r_y0, dx0 + donut_w, r_y1),
                d.get("donut_title", "Activity split"),
                d["donut"],
                d["donut_center"],
                donut_legend,
            )
            self._draw_heatmap_panel(
                img, draw, (hx0, r_y0, self.WIDTH - m, r_y1), "Messages  ·  90d", d["heatmap"], self.ACCENT_MSG
            )

    def _layout_mixed(self, img, draw, d):
        """Layout C: header + big chart + donut split; heatmap + hbar ranking."""
        self._draw_header(img, draw, d["title"], d["subtitle"], d["avatar"], d["info"])
        m = self.MARGIN
        gap = 24
        top_y0, top_y1 = 168, 430
        chart_w = 760
        self._draw_chart_panel(img, draw, (m, top_y0, m + chart_w, top_y1), "Activity  ·  last 30 days", d["series"])
        # donut panel
        dx0 = m + chart_w + gap
        self._panel(draw, (dx0, top_y0, self.WIDTH - m, top_y1), radius=18)
        draw.text((dx0 + 26, top_y0 + 30), "Split", font=self._font(22), fill=self.TEXT_PRIMARY, anchor="lm")
        cx = (dx0 + self.WIDTH - m) / 2
        cy = (top_y0 + top_y1) / 2 + 16
        self._draw_donut(img, cx, cy, 66, 22, d["donut"])
        draw.text((cx, cy), d["donut_center"], font=self._font(26), fill=self.TEXT_PRIMARY, anchor="mm")
        # legend under donut
        ly = top_y1 - 34
        total_lbls = d["donut_labels"]
        step = (self.WIDTH - m - dx0) / (len(total_lbls) + 1)
        for i, (lbl, col) in enumerate(total_lbls):
            lx = dx0 + step * (i + 1)
            draw.ellipse([lx - 24, ly - 6, lx - 12, ly + 6], fill=col)
            draw.text((lx - 6, ly), lbl, font=self._font(15), fill=self.TEXT_SECONDARY, anchor="lm")
        # bottom: heatmap + ranking
        bot_y0, bot_y1 = 454, self.HEIGHT - m
        hm_w = 620
        self._panel(draw, (m, bot_y0, m + hm_w, bot_y1), radius=18)
        draw.text(
            (m + 26, bot_y0 + 30),
            "Daily messages  ·  30 days",
            font=self._font(22),
            fill=self.TEXT_PRIMARY,
            anchor="lm",
        )
        self._draw_heatmap(draw, (m + 26, bot_y0 + 66, m + hm_w - 26, bot_y1 - 26), d["heatmap"], self.ACCENT_MSG)
        self._draw_hbars(draw, (m + hm_w + gap, bot_y0, self.WIDTH - m, bot_y1), d["list_title"], d["hbars"])

    LAYOUTS = {"a": "_layout_columns", "b": "_layout_kpi", "c": "_layout_mixed"}

    # ============================================================== generators
    def _dispatch(self, img, draw, data, layout: str):
        method = getattr(self, self.LAYOUTS.get(layout, "_layout_columns"))
        method(img, draw, data)
        return self._finish(img)
