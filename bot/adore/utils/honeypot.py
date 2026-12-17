"""Shared honeypot UI builders (no cog - safe to import from commands and events)."""

import discord

HONEYPOT_IMAGE = "https://honeypot.riskymh.dev/honeypot.png"
HONEYPOT_BUTTON_ID = "honeypot_info"
VALID_PUNISHMENTS = ("softban", "kick", "ban")
ACCOUNT_RECOVERY_URL = (
    "https://support.discord.com/hc/en-us/articles/24160905919511-My-Discord-Account-was-Hacked-or-Compromised"
)


def punishment_phrase(punishment: str) -> str:
    return {
        "softban": "a softban",
        "kick": "a kick",
        "ban": "a ban",
    }.get(punishment, "a softban")


def build_honeypot_warning_view(kicks: int, punishment: str) -> discord.ui.LayoutView:
    """Bait channel warning with kick counter button."""
    text = (
        "## DO NOT SEND MESSAGES IN THIS CHANNEL\n"
        "This channel is used to catch spam bots. Any messages sent here will result in "
        f"**{punishment_phrase(punishment)}**."
    )

    container = discord.ui.Container()
    section = discord.ui.Section(accessory=discord.ui.Thumbnail(HONEYPOT_IMAGE))
    section.add_item(discord.ui.TextDisplay(text))
    container.add_item(section)

    button = discord.ui.Button(
        style=discord.ButtonStyle.secondary,
        label=f"Kicks: {kicks}",
        emoji="🍯",
        custom_id=HONEYPOT_BUTTON_ID,
    )
    container.add_item(discord.ui.ActionRow(button))

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(container)
    return view


def build_honeypot_dm_view(
    user: discord.abc.User,
    guild: discord.Guild,
    invite_url: str | None,
    punishment: str,
) -> discord.ui.LayoutView:
    """DM sent after a user triggers the honeypot."""
    action_word = "banned" if punishment == "ban" else "kicked"
    text = (
        "## HONEY TRAPPED\n\n"
        f"Hey {user.mention}, you have been **{action_word} from {guild.name}** "
        "because you activated the **honey trap**\n\n"
        "This may have happened if someone have access to your account because of malware, "
        "stolen sessions or leaked passwords. Please "
        f"[recover your account]({ACCOUNT_RECOVERY_URL}), "
        "scan your device and reinstall your OS if needed."
    )

    container = discord.ui.Container()
    section = discord.ui.Section(accessory=discord.ui.Thumbnail(HONEYPOT_IMAGE))
    section.add_item(discord.ui.TextDisplay(text))
    container.add_item(section)
    container.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))

    if invite_url and invite_url.startswith(("http://", "https://")):
        container.add_item(discord.ui.ActionRow(discord.ui.Button(label="Join back", url=invite_url)))

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(container)
    return view
