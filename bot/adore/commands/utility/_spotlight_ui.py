"""Spotlight DM notification helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

import discord
from embeds.components import layout_view

CONTEXT_MESSAGE_LIMIT = 4

_PATTERN_CACHE: dict[str, re.Pattern[str]] = {}


def keyword_pattern(keyword: str) -> re.Pattern[str]:
    """Match a keyword only as a whole word, not inside other words."""
    return re.compile(rf"(?<!\w){re.escape(keyword)}(?!\w)", re.IGNORECASE)


def get_keyword_pattern(keyword: str) -> re.Pattern[str]:
    cached = _PATTERN_CACHE.get(keyword)
    if cached is not None:
        return cached
    compiled = keyword_pattern(keyword)
    _PATTERN_CACHE[keyword] = compiled
    return compiled


def invalidate_keyword_patterns(keyword: str | None = None) -> None:
    if keyword is None:
        _PATTERN_CACHE.clear()
    else:
        _PATTERN_CACHE.pop(keyword, None)


@dataclass(frozen=True)
class SpotlightMessage:
    message_id: int
    author_name: str
    content: str
    created_at: datetime
    jump_url: str


def highlight_keyword(content: str, keyword: str) -> str:
    """Underline keyword matches in message content."""
    if not content:
        return "*no text content*"
    pattern = get_keyword_pattern(keyword)
    return pattern.sub(lambda match: f"__{match.group()}__", content)


def format_spotlight_line(
    message: SpotlightMessage,
    keyword: str,
    *,
    max_length: int = 300,
) -> str:
    timestamp = int(message.created_at.timestamp())
    content = highlight_keyword(message.content, keyword)
    if len(content) > max_length:
        content = content[: max_length - 3] + "..."
    return f"<t:{timestamp}:t> **{message.author_name}** {content}"


def build_spotlight_dm(
    *,
    guild: discord.Guild,
    keyword: str,
    messages: list[SpotlightMessage],
) -> discord.ui.LayoutView:
    if not messages:
        raise ValueError("spotlight DM requires at least one message")

    lines = [format_spotlight_line(message, keyword) for message in messages]
    latest = messages[-1]

    return layout_view(
        discord.ui.TextDisplay(f"**spotlight in {guild.name} for __{keyword}__**\n\n" + "\n".join(lines)),
        discord.ui.Separator(),
        discord.ui.ActionRow(
            discord.ui.Button(
                url=latest.jump_url,
                style=discord.ButtonStyle.link,
                label="Jump to the message",
            )
        ),
    )
