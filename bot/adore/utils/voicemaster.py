"""VoiceMaster defaults shared by the commands, the overview panel and the join event."""

from __future__ import annotations

import discord

# Discord's voice regions; "auto" lets Discord pick the closest one.
REGIONS: dict[str, str] = {
    "auto": "Automatic",
    "brazil": "Brazil",
    "hongkong": "Hong Kong",
    "india": "India",
    "japan": "Japan",
    "rotterdam": "Rotterdam",
    "singapore": "Singapore",
    "south-korea": "South Korea",
    "southafrica": "South Africa",
    "sydney": "Sydney",
    "us-central": "US Central",
    "us-east": "US East",
    "us-south": "US South",
    "us-west": "US West",
}

DEFAULT_NAME = "{user.name}'s channel"
# Discord's bitrate for a new voice channel when none is given.
DEFAULT_BITRATE = 64


def region_name(region: str | None) -> str:
    return REGIONS.get(region or "auto", region or "Automatic")


def region_options(current: str | None) -> list[discord.SelectOption]:
    current = current or "auto"
    return [discord.SelectOption(label=label, value=key, default=key == current) for key, label in REGIONS.items()]


def channel_name(bot, member: discord.Member, config: dict | None) -> str:
    """The name a new (or claimed) channel gets, from the server's Name template."""
    template = (config or {}).get("default_name") or DEFAULT_NAME
    parser = getattr(bot, "embedparser", None)
    if parser is not None:
        for key, value in parser.build_variables(guild=member.guild, user=member).items():
            template = template.replace(key, str(value))
    else:
        template = (
            template.replace("{user.display_name}", member.display_name)
            .replace("{user.name}", member.name)
            .replace("{user}", member.name)
        )
    return template[:100] or f"{member.name}'s channel"[:100]


def lock_role(guild: discord.Guild, config: dict | None) -> discord.Role:
    """The role locking and hiding a channel shuts out: the server's Lock Role, or @everyone."""
    role_id = (config or {}).get("lock_role_id")
    return (guild.get_role(int(role_id)) if role_id else None) or guild.default_role
