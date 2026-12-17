"""Staff-channel log embeds - same layout as cupid/confess."""

from __future__ import annotations

from typing import Any

import discord
from utils.constants import color


# ANSI colour tricks used in staff embeds. Discord's ```ansi``` blocks only
# render the sequences below the way the team expects - keep them exact.
def ansi_red_id(value: Any) -> str:
    return (
        f"```ansi\n\u001b[2;34m\u001b[2;36m\u001b[2;31m {value}\u001b[0m\u001b[2;36m\u001b[0m\u001b[2;34m\u001b[0m\n```"
    )


def _clip(text: str, limit: int) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def _person_block(label: str, tag: str, user_id: int | None, username: str | None) -> str:
    return (
        f"> **{label}**: {tag or '-'}\n"
        f"> **User ID**: {user_id if user_id is not None else '-'}\n"
        f"> **Username**: {username or 'unknown'}"
    )


def error_log(
    error_code: str,
    *,
    summary: str,
    user_id: int | None,
    guild_id: int | None,
    command: str,
) -> discord.Embed:
    """Developer error report. Traceback rides as an attached file."""
    embed = discord.Embed(color=color.crash)
    embed.title = "BLOOB ERROR REPORT!"
    embed.description = f"**Error code: `{error_code}`**\n```diff\n- {_clip(summary, 900)}\n```"
    embed.add_field(
        name="User ID",
        value=ansi_red_id(user_id if user_id is not None else "n/a"),
        inline=True,
    )
    embed.add_field(
        name="Guild ID",
        value=ansi_red_id(guild_id if guild_id is not None else "n/a"),
        inline=True,
    )
    embed.set_footer(text=f"Command Used: {command}")
    embed.timestamp = discord.utils.utcnow()
    return embed


def report_log(
    *,
    headline: str,
    author_name: str = "bloob reported",
    author_icon: str | None = None,
    reported_label: str,
    reported_tag: str,
    reported_user_id: int | None,
    reported_username: str | None,
    reporter_tag: str | None = None,
    reporter_user_id: int | None = None,
    reporter_username: str | None = None,
    reason: str,
    snippet: str | None = None,
    footer: str | None = None,
    include_reporter: bool = True,
) -> discord.Embed:
    """Staff-channel entry for a report submission."""
    embed = discord.Embed(color=color.cream)
    description = f"```diff\n- {_clip(headline, 200)}\n```"
    if snippet:
        description += f"\n> {_clip(snippet, 200)}"
    embed.description = description
    if author_icon:
        embed.set_author(name=author_name, icon_url=author_icon)
    else:
        embed.set_author(name=author_name)

    embed.add_field(
        name="Reported",
        value=_person_block(
            reported_label,
            reported_tag,
            reported_user_id,
            reported_username,
        ),
        inline=True,
    )
    if include_reporter:
        embed.add_field(
            name="Reporter",
            value=_person_block(
                "Tag",
                reporter_tag or "-",
                reporter_user_id,
                reporter_username,
            ),
            inline=True,
        )
    embed.add_field(
        name="Reason",
        value=_clip(reason, 1024) or "No reason provided",
        inline=False,
    )
    if footer:
        embed.set_footer(text=footer)
    return embed
