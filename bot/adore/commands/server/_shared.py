"""Helpers shared by buttonrole, buttonresponse, dropdownrole, reactionrole and reaction."""

import re

import discord

MESSAGE_LINK = re.compile(r"https?://(?:ptb\.|canary\.)?discord(?:app)?\.com/channels/(\d+)/(\d+)/(\d+)")

BUTTON_STYLES = {
    "primary": discord.ButtonStyle.primary,
    "secondary": discord.ButtonStyle.secondary,
    "success": discord.ButtonStyle.success,
    "danger": discord.ButtonStyle.danger,
    "blurple": discord.ButtonStyle.primary,
    "grey": discord.ButtonStyle.secondary,
    "gray": discord.ButtonStyle.secondary,
    "green": discord.ButtonStyle.success,
    "red": discord.ButtonStyle.danger,
}


def button_style(style: str | None) -> discord.ButtonStyle:
    return BUTTON_STYLES.get((style or "").lower(), discord.ButtonStyle.secondary)


async def message_from_link(guild: discord.Guild, link: str | None) -> discord.Message | None:
    """The message a link points at, if it is in this server."""
    match = MESSAGE_LINK.match(link or "")
    if not match or int(match.group(1)) != guild.id:
        return None
    channel = guild.get_channel(int(match.group(2)))
    if not isinstance(channel, discord.abc.Messageable):
        return None
    try:
        return await channel.fetch_message(int(match.group(3)))
    except discord.HTTPException:
        return None


async def split_label_and_role(bot, guild: discord.Guild, text: str | None):
    """Split a combined label + role string. Role is resolved from the end."""
    text = (text or "").strip()
    if not text:
        return None, None

    quoted = re.match(r'^"(.+)"\s+(.+)$', text, re.DOTALL)
    if quoted:
        result = await bot.find.role(guild, quoted.group(2).strip())
        if result.found:
            return quoted.group(1).strip() or result.result.name, result.result
        return None, None

    tokens = text.split()
    for i in range(len(tokens) - 1, -1, -1):
        result = await bot.find.role(guild, " ".join(tokens[i:]))
        if result.found:
            return " ".join(tokens[:i]).strip() or result.result.name, result.result
    return None, None


def parse_emoji(bot, emoji_str: str) -> str | None:
    """A custom emoji the bot can use, or a short unicode emoji."""
    custom = re.match(r"<a?:\w+:(\d+)>", emoji_str)
    if custom:
        return emoji_str if bot.get_emoji(int(custom.group(1))) else None
    return emoji_str if len(emoji_str) <= 4 else None
