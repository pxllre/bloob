"""Shared Components v2 layout helpers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord

if TYPE_CHECKING:
    from discord.ext import commands

# CV2 text can ping @mentions by default; suppress like classic embed bodies.
ALLOWED_MENTIONS = discord.AllowedMentions.none()


def layout_view(
    *children: discord.ui.Item,
    accent: int | None = None,
    timeout: float | None = None,
) -> discord.ui.LayoutView:
    """Build a LayoutView with a single declarative container1 child."""
    container_kwargs: dict = {}
    if accent is not None:
        container_kwargs["accent_colour"] = accent

    container = discord.ui.Container(*children, **container_kwargs)
    view_cls = type("CV2View", (discord.ui.LayoutView,), {"container1": container})
    if timeout is None:
        return view_cls()
    return view_cls(timeout=timeout)


def text_card(content: str, *, accent: int | None = None) -> discord.ui.LayoutView:
    return layout_view(discord.ui.TextDisplay(content=content), accent=accent)


def build_list_view(
    title: str,
    lines: list[str],
    *,
    page: int = 1,
    total_pages: int = 1,
    total_entries: int | None = None,
    footer: str | None = None,
    accent: int | None = None,
) -> discord.ui.LayoutView:
    """Build a CV2 list card with a title, lines, and optional footer."""
    count = total_entries if total_entries is not None else len(lines)
    entry_word = "entry" if count == 1 else "entries"
    footer_text = footer or f"-# Page {page}/{total_pages} ({count} {entry_word})"

    return layout_view(
        discord.ui.TextDisplay(content=f"## {title}"),
        discord.ui.TextDisplay(content="\n".join(lines) if lines else "-# No entries"),
        discord.ui.TextDisplay(content=footer_text),
        accent=accent,
    )


async def send_cv2(
    target: commands.Context | discord.abc.Messageable | discord.User | discord.Member,
    view: discord.ui.LayoutView,
    **kwargs: Any,
) -> discord.Message:
    """Send a CV2 layout without pinging @mentions in the text."""
    kwargs.setdefault("allowed_mentions", ALLOWED_MENTIONS)
    send = getattr(target, "send", None)
    if send is None:
        raise TypeError(f"Cannot send CV2 view to {type(target)!r}")
    return await send(view=view, **kwargs)


async def edit_cv2(
    message: discord.Message,
    view: discord.ui.LayoutView,
    **kwargs: Any,
) -> discord.Message:
    """Edit a message to a CV2 layout without pinging @mentions in the text."""
    kwargs.setdefault("allowed_mentions", ALLOWED_MENTIONS)
    kwargs.setdefault("embed", None)
    return await message.edit(view=view, **kwargs)


async def reply_card(
    interaction: discord.Interaction,
    content: str,
    *,
    accent: int,
    ephemeral: bool = True,
    followup: bool = False,
) -> None:
    kwargs = {"view": text_card(content), "ephemeral": ephemeral, "allowed_mentions": ALLOWED_MENTIONS}
    if followup:
        await interaction.followup.send(**kwargs)
    else:
        await interaction.response.send_message(**kwargs)


# ===========================================================================
# Additional Components v2 primitives (ported from Cupi, additive).
# These coexist with the Bloob helpers above without changing their
# signatures. Rich output (cards, leaderboards, overviews, economy blocks)
# uses these; classic status replies still live in embeds/embed.py.
# ===========================================================================
from collections.abc import Sequence  # noqa: E402

TEXT_LIMIT = 4000


def clip(value: Any, limit: int = TEXT_LIMIT) -> str:
    body = str(value or "").strip()
    if len(body) <= limit:
        return body
    return body[: limit - 1].rstrip() + "\N{HORIZONTAL ELLIPSIS}"


def text(value: Any) -> discord.ui.TextDisplay:
    return discord.ui.TextDisplay(content=clip(value) or "\N{ZERO WIDTH SPACE}")


def separator(*, large: bool = False) -> discord.ui.Separator:
    spacing = discord.SeparatorSpacing.large if large else discord.SeparatorSpacing.small
    return discord.ui.Separator(spacing=spacing, visible=True)


def image(url: str) -> discord.ui.MediaGallery:
    """A single image (plain URL or ``attachment://<filename>``)."""
    return discord.ui.MediaGallery(discord.MediaGalleryItem(media=str(url)))


def gallery(*urls: str) -> discord.ui.MediaGallery:
    """Several images in one block."""
    return discord.ui.MediaGallery(*(discord.MediaGalleryItem(media=str(url)) for url in urls))


def view(*children: discord.ui.Item, timeout: float | None = None) -> discord.ui.LayoutView:
    layout = discord.ui.LayoutView(timeout=timeout)
    layout.add_item(discord.ui.Container(*children))
    return layout


def heading(value: Any, *, level: int = 3) -> str:
    return f"{'#' * max(1, min(level, 3))} {clip(value, 200)}"


def subtext(value: Any) -> str:
    lines = clip(value, 1000).splitlines() or ["-"]
    return "\n".join(f"-# {line}" if line else "-# \N{ZERO WIDTH SPACE}" for line in lines)


def field(label: str, value: Any) -> str:
    return f"**{clip(label, 100)}**\n{subtext(value)}"


def footer(*parts: Any) -> str:
    joined = " • ".join(str(part) for part in parts if part is not None and part != "")
    return f"-# {joined}" if joined else ""


def card(
    title: str,
    *,
    description: str = "",
    fields: Sequence[tuple[str, Any]] = (),
    footer_text: str = "",
) -> discord.ui.LayoutView:
    """One-column CV2 card with optional field-like text blocks."""
    children: list[discord.ui.Item] = [text(heading(title, level=3))]
    if description:
        children.extend((separator(), text(description)))
    if fields:
        children.append(separator())
        children.extend(text(field(label, value)) for label, value in fields)
    if footer_text:
        children.extend((separator(), text(footer_text if footer_text.startswith("-#") else subtext(footer_text))))
    return view(*children)


def ordinal(number: int) -> str:
    """``1`` -> ``1st``, ``24`` -> ``24th``. Handles the teens correctly."""
    number = int(number)
    if number % 100 in (11, 12, 13):
        return f"{number}th"
    return f"{number}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(number % 10, 'th') }"


async def send(
    target,
    layout: discord.ui.LayoutView,
    *,
    allowed_mentions: discord.AllowedMentions = ALLOWED_MENTIONS,
    file: discord.File | None = None,
    files=None,
) -> discord.Message:
    """Send a CV2 layout, optionally with attachments (no content/embed)."""
    sender = getattr(target, "send", None)
    if sender is None:
        raise TypeError(f"Cannot send a CV2 layout to {type(target)!r}")
    kwargs: dict[str, Any] = {"view": layout, "allowed_mentions": allowed_mentions}
    if file is not None:
        kwargs["file"] = file
    if files:
        kwargs["files"] = list(files)
    return await sender(**kwargs)


async def reply(
    ctx,
    layout: discord.ui.LayoutView,
    *,
    allowed_mentions: discord.AllowedMentions = ALLOWED_MENTIONS,
    file: discord.File | None = None,
    files=None,
) -> discord.Message:
    """Reply to the invocation message with a CV2 layout without pinging."""
    kwargs: dict[str, Any] = {
        "view": layout,
        "allowed_mentions": allowed_mentions,
        "mention_author": False,
    }
    if file is not None:
        kwargs["file"] = file
    if files:
        kwargs["files"] = list(files)
    try:
        return await ctx.reply(**kwargs)
    except (discord.HTTPException, discord.NotFound):
        kwargs.pop("mention_author", None)
        return await ctx.send(**kwargs)


def embed_items(embed: discord.Embed) -> list[discord.ui.Item]:
    """One classic embed as Components V2 items."""
    lines: list[str] = []
    if embed.author and embed.author.name:
        name = embed.author.name
        lines.append(f"-# [{name}]({embed.author.url})" if embed.author.url else f"-# {name}")
    if embed.title:
        lines.append(f"**[{embed.title}]({embed.url})**" if embed.url else f"**{embed.title}**")
    if embed.description:
        lines.append(str(embed.description))
    lines.extend(f"**{field.name}**\n{field.value}" for field in embed.fields)

    items: list[discord.ui.Item] = []
    body = clip("\n".join(lines))
    if body:
        if embed.thumbnail and embed.thumbnail.url:
            items.append(discord.ui.Section(body, accessory=discord.ui.Thumbnail(embed.thumbnail.url)))
        else:
            items.append(discord.ui.TextDisplay(body))
    if embed.image and embed.image.url:
        items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(embed.image.url)))
    if embed.footer and embed.footer.text:
        items.append(discord.ui.TextDisplay(clip(f"-# {embed.footer.text}")))
    return items
