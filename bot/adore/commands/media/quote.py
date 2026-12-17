import asyncio
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from io import BytesIO

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from PIL import Image, ImageDraw, ImageFont
from utils.http_cache import fetch_bytes, fetch_many_bytes

_MARKDOWN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("code", re.compile(r"`([^`\n]+)`")),
    ("custom_emoji", re.compile(r"<a?:[A-Za-z0-9_]+:(\d+)>")),
    ("bold_italic_star", re.compile(r"\*\*\*(.+?)\*\*\*", re.DOTALL)),
    ("bold_italic_under", re.compile(r"___(.+?)___", re.DOTALL)),
    ("bold", re.compile(r"\*\*(.+?)\*\*", re.DOTALL)),
    ("underline", re.compile(r"__(.+?)__", re.DOTALL)),
    ("strikethrough", re.compile(r"~~(.+?)~~", re.DOTALL)),
    ("italic_star", re.compile(r"(?<!\*)\*([^\*\n]+?)\*(?!\*)")),
    ("italic_under", re.compile(r"(?<!_)(?<!\w)_([^_\n]+?)_(?!\w)(?!_)")),
)
_WORD_SPLIT_RE = re.compile(r"(\s+)")
_USER_MENTION_RE = re.compile(r"<@!?(\d+)>")
_ROLE_MENTION_RE = re.compile(r"<@&(\d+)>")
_CHANNEL_MENTION_RE = re.compile(r"<#(\d+)>")


@dataclass(frozen=True)
class Style:
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strikethrough: bool = False
    code: bool = False


@dataclass
class StyledSegment:
    text: str = ""
    style: Style = Style()
    is_emoji: bool = False
    emoji_id: str | None = None


class Quote(commands.Cog):
    CUSTOM_EMOJI_RE = re.compile(r"<(?P<animated>a?):(?P<name>[A-Za-z0-9_]+):(?P<id>\d+)>")

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._assets_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "assets")
        self._fonts_dir = os.path.join(self._assets_dir, "fonts")
        self._font_cache: dict[tuple[int, bool, bool], ImageFont.FreeTypeFont] = {}
        self._quote_overlay: Image.Image | None = None
        self._quote_overlay_loaded = False

        # Create context menu for messages
        self.quote_context_menu = app_commands.ContextMenu(
            name="Create Quote",
            callback=self.quote_context_callback,
        )
        self.quote_context_menu.allowed_installs = app_commands.AppInstallationType(guild=True, user=True)
        self.quote_context_menu.allowed_contexts = app_commands.AppCommandContext(
            guild=True, dm_channel=True, private_channel=True
        )
        self.bot.tree.add_command(self.quote_context_menu)

    async def cog_unload(self):
        self.bot.tree.remove_command(self.quote_context_menu.name, type=self.quote_context_menu.type)

    def _get_overlay(self, canvas_width: int, canvas_height: int) -> Image.Image | None:
        if not self._quote_overlay_loaded:
            self._quote_overlay_loaded = True
            quote_path = os.path.join(self._assets_dir, "overlays", "quote.png")
            try:
                overlay = Image.open(quote_path).convert("RGBA")
                if overlay.size != (canvas_width, canvas_height):
                    overlay = overlay.resize((canvas_width, canvas_height), Image.Resampling.LANCZOS)
                self._quote_overlay = overlay
            except Exception as e:
                print(f"[Quote] Failed to load quote.png overlay: {e}")
                self._quote_overlay = None
        return self._quote_overlay

    def parse_markdown(self, text: str, current_style: Style = Style()) -> list[StyledSegment]:
        """Parse Discord Markdown tokens into structured styled segments."""
        if not text:
            return []

        earliest_match = None
        earliest_kind = None

        for kind, pat in _MARKDOWN_PATTERNS:
            m = pat.search(text)
            if m:
                if earliest_match is None or m.start() < earliest_match.start():
                    earliest_match = m
                    earliest_kind = kind

        if not earliest_match:
            return [StyledSegment(text=text, style=current_style)]

        start, end = earliest_match.span()
        segments = []

        if start > 0:
            segments.extend(self.parse_markdown(text[:start], current_style))

        if earliest_kind == "code":
            segments.append(StyledSegment(text=earliest_match.group(1), style=replace(current_style, code=True)))
        elif earliest_kind == "custom_emoji":
            segments.append(
                StyledSegment(text="", style=current_style, is_emoji=True, emoji_id=earliest_match.group(1))
            )
        elif earliest_kind in ("bold_italic_star", "bold_italic_under"):
            segments.extend(
                self.parse_markdown(earliest_match.group(1), replace(current_style, bold=True, italic=True))
            )
        elif earliest_kind == "bold":
            segments.extend(self.parse_markdown(earliest_match.group(1), replace(current_style, bold=True)))
        elif earliest_kind == "underline":
            segments.extend(self.parse_markdown(earliest_match.group(1), replace(current_style, underline=True)))
        elif earliest_kind == "strikethrough":
            segments.extend(self.parse_markdown(earliest_match.group(1), replace(current_style, strikethrough=True)))
        elif earliest_kind in ("italic_star", "italic_under"):
            segments.extend(self.parse_markdown(earliest_match.group(1), replace(current_style, italic=True)))

        if end < len(text):
            segments.extend(self.parse_markdown(text[end:], current_style))

        return segments

    def split_segment_into_words(self, segments: list[StyledSegment]) -> list[StyledSegment]:
        """Break text segments into words and whitespace tokens for word wrapping."""
        tokens = []
        for seg in segments:
            if seg.is_emoji:
                tokens.append(seg)
            else:
                parts = _WORD_SPLIT_RE.split(seg.text)
                for p in parts:
                    if p:
                        tokens.append(StyledSegment(text=p, style=seg.style))
        return tokens

    def get_token_width(self, tok: StyledSegment, font_getter: Callable, emoji_size: int, emoji_images: dict) -> int:
        """Measure the pixel width of a single token."""
        if tok.is_emoji:
            return emoji_size if tok.emoji_id in emoji_images else 0
        font = font_getter(bold=tok.style.bold, italic=tok.style.italic)
        bbox = font.getbbox(tok.text)
        return bbox[2] - bbox[0]

    def wrap_styled_tokens(
        self,
        tokens: list[StyledSegment],
        font_getter: Callable,
        max_width: int,
        max_height: int,
        line_height: int,
        line_spacing: int,
        emoji_images: dict,
    ) -> list[list[StyledSegment]]:
        """Wrap styled tokens across lines respecting bounding dimensions."""
        lines: list[list[StyledSegment]] = []
        curr_line: list[StyledSegment] = []
        curr_w = 0

        total_line_step = line_height + line_spacing
        max_lines = max(1, max_height // total_line_step)

        for tok in tokens:
            # Handle explicit newlines
            if not tok.is_emoji and "\n" in tok.text:
                sub_parts = tok.text.split("\n")
                for i, sp in enumerate(sub_parts):
                    if i > 0:
                        if curr_line:
                            lines.append(curr_line)
                            curr_line = []
                            curr_w = 0
                    if sp:
                        sub_tok = StyledSegment(text=sp, style=tok.style)
                        w = self.get_token_width(sub_tok, font_getter, line_height, emoji_images)
                        if curr_w + w <= max_width or not curr_line:
                            curr_line.append(sub_tok)
                            curr_w += w
                        else:
                            lines.append(curr_line)
                            curr_line = [sub_tok]
                            curr_w = w
                continue

            w = self.get_token_width(tok, font_getter, line_height, emoji_images)

            # Skip leading whitespace at start of a line
            if not curr_line and not tok.is_emoji and tok.text.isspace():
                continue

            if curr_w + w <= max_width or not curr_line:
                curr_line.append(tok)
                curr_w += w
            else:
                lines.append(curr_line)
                if not tok.is_emoji and tok.text.isspace():
                    curr_line = []
                    curr_w = 0
                else:
                    curr_line = [tok]
                    curr_w = w

        if curr_line:
            lines.append(curr_line)

        if len(lines) > max_lines:
            lines = lines[:max_lines]
            if lines:
                last_line = lines[-1]
                last_line.append(StyledSegment(text="...", style=Style()))

        return lines

    def format_mentions(self, text: str, guild: discord.Guild = None) -> str:
        """Replace mention tokens with readable names for image output."""
        if not text:
            return text

        def replace_user(match: re.Match) -> str:
            user_id = int(match.group(1))
            member = guild.get_member(user_id) if guild else None
            if member:
                return f"@{member.name}"
            user = self.bot.get_user(user_id)
            if user:
                display_name = user.name
                return f"@{display_name}"
            return "@unknown-user"

        def replace_role(match: re.Match) -> str:
            role_id = int(match.group(1))
            role = guild.get_role(role_id) if guild else None
            return f"@{role.name}" if role else "@deleted-role"

        def replace_channel(match: re.Match) -> str:
            channel_id = int(match.group(1))
            channel = guild.get_channel(channel_id) if guild else self.bot.get_channel(channel_id)
            return f"#{channel.name}" if channel else "#deleted-channel"

        text = _USER_MENTION_RE.sub(replace_user, text)
        text = _ROLE_MENTION_RE.sub(replace_role, text)
        text = _CHANNEL_MENTION_RE.sub(replace_channel, text)
        return text

    async def fetch_custom_emoji_images(self, text: str) -> dict[str, Image.Image]:
        """Fetch custom Discord emoji images found in text concurrently via shared cache."""
        if not text:
            return {}

        urls: dict[str, str] = {}
        for m in self.CUSTOM_EMOJI_RE.finditer(text):
            emoji_id = m.group("id")
            if emoji_id not in urls:
                urls[emoji_id] = f"https://cdn.discordapp.com/emojis/{emoji_id}.png?size=96"

        if not urls:
            return {}

        raw_map = await fetch_many_bytes(urls, bot=self.bot, timeout=3.0, concurrency=16)
        emoji_map: dict[str, Image.Image] = {}
        for emoji_id, data in raw_map.items():
            try:
                emoji_map[emoji_id] = Image.open(BytesIO(data)).convert("RGBA")
            except Exception:
                continue
        return emoji_map

    async def fetch_image(self, url: str) -> Image.Image:
        """Fetch and return image as PIL Image using shared session and cache."""
        data = await fetch_bytes(str(url), bot=self.bot, timeout=4.0)
        if not data:
            raise Exception("Failed to fetch image")
        return Image.open(BytesIO(data)).convert("RGBA")

    def get_font(self, size: int, bold: bool = False, italic: bool = False) -> ImageFont.FreeTypeFont:
        """Get bundled font for quote text with bold and italic support (cached)."""
        key = (size, bold, italic)
        cached = self._font_cache.get(key)
        if cached is not None:
            return cached

        if bold and italic:
            font_path = os.path.join(self._fonts_dir, "OpenSans-BoldItalic.ttf")
        elif bold:
            font_path = os.path.join(self._fonts_dir, "OpenSans-Bold.ttf")
        elif italic:
            font_path = os.path.join(self._fonts_dir, "OpenSans-Italic.ttf")
        else:
            font_path = os.path.join(self._fonts_dir, "OpenSans.ttf")

        try:
            font = ImageFont.truetype(font_path, size)
        except OSError:
            try:
                font = ImageFont.truetype(os.path.join(self._fonts_dir, "OpenSans.ttf"), size)
            except OSError:
                try:
                    font = ImageFont.load_default(size)
                except Exception:
                    font = ImageFont.load_default()

        self._font_cache[key] = font
        return font

    def get_styled_line_width(
        self,
        line: list[StyledSegment],
        font_getter: Callable,
        line_height: int,
        emoji_images: dict[str, Image.Image],
    ) -> int:
        """Measure the total pixel width of a styled line."""
        total_w = 0
        for seg in line:
            if seg.is_emoji:
                if seg.emoji_id in emoji_images:
                    total_w += line_height
            elif seg.text:
                font = font_getter(bold=seg.style.bold, italic=seg.style.italic)
                bbox = font.getbbox(seg.text)
                total_w += bbox[2] - bbox[0]
        return total_w

    def draw_styled_line(
        self,
        canvas: Image.Image,
        draw: ImageDraw.ImageDraw,
        line: list[StyledSegment],
        x: int,
        y: int,
        font_getter: Callable,
        line_height: int,
        emoji_images: dict[str, Image.Image],
    ) -> None:
        """Draw a line composed of styled segments (bold, italic, underline, strikethrough, code, custom emoji)."""
        cursor_x = x

        for seg in line:
            if seg.is_emoji:
                emoji_img = emoji_images.get(seg.emoji_id)
                if emoji_img:
                    emoji_resized = emoji_img.resize((line_height, line_height), Image.Resampling.LANCZOS)
                    canvas.paste(emoji_resized, (cursor_x, y), emoji_resized)
                cursor_x += line_height
                continue

            if not seg.text:
                continue

            font = font_getter(bold=seg.style.bold, italic=seg.style.italic)
            bbox = font.getbbox(seg.text)
            seg_width = bbox[2] - bbox[0]

            # If inline code, draw rounded background
            if seg.style.code:
                pad_x = 4
                pad_y = 2
                code_bg_box = (
                    cursor_x - pad_x,
                    y - pad_y,
                    cursor_x + seg_width + pad_x,
                    y + line_height + pad_y,
                )
                draw.rounded_rectangle(code_bg_box, radius=4, fill=(40, 43, 48))

            # Draw the text in white
            draw.text((cursor_x, y), seg.text, font=font, fill=(255, 255, 255))

            # Draw underline if requested
            if seg.style.underline and not seg.text.isspace():
                underline_y = y + line_height - 2
                draw.line(
                    [(cursor_x, underline_y), (cursor_x + seg_width, underline_y)],
                    fill=(255, 255, 255),
                    width=max(2, line_height // 24),
                )

            # Draw strikethrough if requested
            if seg.style.strikethrough and not seg.text.isspace():
                strike_y = y + (line_height // 2) + 2
                draw.line(
                    [(cursor_x, strike_y), (cursor_x + seg_width, strike_y)],
                    fill=(255, 255, 255),
                    width=max(2, line_height // 24),
                )

            cursor_x += seg_width

    def create_quote_image(
        self,
        avatar: Image.Image,
        quote_text: str = None,
        author_name: str = None,
        emoji_images: dict[str, Image.Image] | None = None,
    ) -> BytesIO:
        """Generate a quote image with avatar on left half and quote.png overlay."""

        # Canvas dimensions
        canvas_width = 1600
        canvas_height = 800

        # Create black background
        canvas = Image.new("RGB", (canvas_width, canvas_height), (0, 0, 0))

        # Resize avatar to fit left half (800x800)
        avatar_size = 800
        avatar_rgb = avatar.convert("RGB")
        if avatar_rgb.size != (avatar_size, avatar_size):
            avatar_rgb = avatar_rgb.resize((avatar_size, avatar_size), Image.Resampling.BILINEAR)

        # Paste avatar on left half
        canvas.paste(avatar_rgb, (0, 0))

        # Paste cached RGBA quote overlay directly onto RGB canvas
        quote_overlay = self._get_overlay(canvas_width, canvas_height)
        if quote_overlay is not None:
            canvas.paste(quote_overlay, (0, 0), quote_overlay)

        # Add text on the right side if provided
        if quote_text:
            draw = ImageDraw.Draw(canvas)

            # Text area dimensions (right half with padding)
            text_area_x = 800  # Start after avatar
            text_area_width = 800  # Right half width
            padding = 50  # Padding

            max_text_width = text_area_width - (padding * 2)
            max_text_height = canvas_height - (padding * 2)

            # Parse markdown into styled segments
            raw_segments = self.parse_markdown(quote_text)
            words = self.split_segment_into_words(raw_segments)

            # Dynamic font sizing based on text length
            plain_text = "".join(seg.text for seg in raw_segments)
            text_length = len(plain_text)

            # Calculate quote font size (48-65px range)
            if text_length < 50:
                quote_font_size = 65
            elif text_length < 100:
                quote_font_size = 56
            elif text_length < 200:
                quote_font_size = 52
            else:
                quote_font_size = 48

            # Calculate author font size (32-42px range, proportional to quote size)
            author_font_size = int(quote_font_size * 0.65)

            def quote_font_getter(bold=False, italic=False):
                return self.get_font(quote_font_size, bold=bold, italic=italic)

            author_font = self.get_font(author_font_size, italic=True)

            # Base font metrics for line calculation
            base_font = quote_font_getter(bold=False, italic=False)
            quote_bbox = base_font.getbbox("Ay")
            quote_line_height = quote_bbox[3] - quote_bbox[1]
            quote_line_spacing = int(quote_line_height * 0.3)

            # Calculate author attribution text and its height
            author_text = f"- {author_name}" if author_name else ""
            author_bbox = author_font.getbbox(author_text if author_text else "Ay")
            author_text_height = author_bbox[3] - author_bbox[1]
            spacing_between = 30

            # Reserve space for author text
            reserved_height = author_text_height + spacing_between if author_text else 0
            max_quote_height = max_text_height - reserved_height

            # Wrap styled tokens with reserved space
            wrapped_lines = self.wrap_styled_tokens(
                words,
                quote_font_getter,
                max_text_width,
                max_quote_height,
                quote_line_height,
                quote_line_spacing,
                emoji_images or {},
            )

            if wrapped_lines:
                quote_text_height = (quote_line_height * len(wrapped_lines)) + (
                    quote_line_spacing * (len(wrapped_lines) - 1)
                )
                total_text_height = quote_text_height + spacing_between + author_text_height

                # Center the entire block vertically
                start_y = (canvas_height - total_text_height) // 2

                # Draw each quote line centered horizontally
                current_y = start_y
                for line in wrapped_lines:
                    line_width = self.get_styled_line_width(
                        line,
                        quote_font_getter,
                        quote_line_height,
                        emoji_images or {},
                    )

                    # Center horizontally in text area
                    text_x = text_area_x + (text_area_width - line_width) // 2

                    self.draw_styled_line(
                        canvas=canvas,
                        draw=draw,
                        line=line,
                        x=text_x,
                        y=current_y,
                        font_getter=quote_font_getter,
                        line_height=quote_line_height,
                        emoji_images=emoji_images or {},
                    )

                    current_y += quote_line_height + quote_line_spacing

                # Add spacing before author
                current_y += spacing_between - quote_line_spacing

                # Draw author attribution centered
                if author_text:
                    author_width = author_bbox[2] - author_bbox[0]
                    author_x = text_area_x + (text_area_width - author_width) // 2
                    draw.text((author_x, current_y), author_text, font=author_font, fill=(255, 255, 255))

        # Save as PNG with fast compression (named bloob.gif for Discord compatibility)
        output = BytesIO()
        canvas.save(output, format="PNG", compress_level=1)
        output.seek(0)
        return output

    async def quote_context_callback(self, interaction: discord.Interaction, message: discord.Message):
        """Context menu callback for creating quotes from messages."""

        # Check if message has content
        if not message.content:
            return await interaction.response.send_message(
                view=embeds.interaction_card("This message has **no text** to quote", level="warn"), ephemeral=True
            )

        quote_text = self.format_mentions(message.clean_content, message.guild)
        target = message.author

        # Limit text length
        if len(quote_text) > 500:
            quote_text = quote_text[:497] + "..."

        # Defer the response since image generation takes time
        await interaction.response.defer()

        try:
            # Fetch the user's PNG avatar (512px) and any custom emojis concurrently
            avatar_url = str(target.display_avatar.with_format("png").with_size(512))
            avatar, emoji_images = await asyncio.gather(
                self.fetch_image(avatar_url),
                self.fetch_custom_emoji_images(quote_text),
            )

            # Generate quote image
            quote_bytes = await asyncio.to_thread(
                self.create_quote_image,
                avatar=avatar,
                quote_text=quote_text,
                author_name=target.name,
                emoji_images=emoji_images,
            )

            # Send the quote image
            file = discord.File(quote_bytes, filename="bloob.gif")
            await interaction.followup.send(file=file)

        except Exception as e:
            print(f"[Quote Context Menu] Error: {e}")
            await interaction.followup.send(
                view=embeds.interaction_card("Failed to **generate** quote image", level="warn"), ephemeral=True
            )


async def setup(bot: commands.Bot):
    await bot.add_cog(Quote(bot))
