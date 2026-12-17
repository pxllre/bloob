"""Birthday message variables for guild announcements."""

from __future__ import annotations

import calendar
from datetime import date, datetime

import discord
from utils.embed_vars import apply_variable_map


def is_birthday_today(birthday: date, today: date) -> bool:
    if birthday.month == today.month and birthday.day == today.day:
        return True
    if birthday.month == 2 and birthday.day == 29:
        return today.month == 2 and today.day == 28 and not calendar.isleap(today.year)
    return False


def days_until_birthday(month: int, day: int, today: date | None = None) -> int:
    today = today or datetime.utcnow().date()
    for year in (today.year, today.year + 1):
        try:
            bday = date(year, month, day)
        except ValueError:
            bday = date(year, month, 28)
        if bday >= today:
            return (bday - today).days
    return (date(today.year + 1, month, 28) - today).days


def format_birthday_date(birthday: date) -> str:
    if isinstance(birthday, str):
        try:
            birthday = date.fromisoformat(birthday[:10])
        except (ValueError, TypeError):
            return ""
    elif isinstance(birthday, datetime):
        birthday = birthday.date()
    return date(2000, birthday.month, birthday.day).strftime("%B %-d")


def build_birthday_variables(
    member: discord.Member,
    birthday: date,
    config: dict | None = None,
    guild: discord.Guild | None = None,
) -> dict[str, str]:
    today = datetime.utcnow().date()
    config = config or {}
    guild = guild or member.guild

    if isinstance(birthday, str):
        try:
            birthday = date.fromisoformat(birthday[:10])
        except (ValueError, TypeError):
            birthday = today
    elif isinstance(birthday, datetime):
        birthday = birthday.date()

    role_mention = "N/A"
    role_name = "N/A"
    role_id = config.get("role_id")
    if role_id and guild:
        role = guild.get_role(int(role_id))
        if role:
            role_mention = role.mention
            role_name = role.name

    channel_mention = "N/A"
    channel_id = config.get("channel_id")
    if channel_id and guild:
        channel = guild.get_channel(int(channel_id))
        if channel:
            channel_mention = channel.mention

    days_until = days_until_birthday(birthday.month, birthday.day, today)

    return {
        "{birthday.date}": format_birthday_date(birthday),
        "{birthday.month}": birthday.strftime("%B"),
        "{birthday.day}": str(birthday.day),
        "{birthday.days_until}": str(days_until),
        "{birthday.role}": role_mention,
        "{birthday.role.name}": role_name,
        "{birthday.channel}": channel_mention,
    }


def apply_birthday_variables(
    message: str,
    member: discord.Member,
    birthday: date,
    config: dict | None = None,
) -> str:
    variables = build_birthday_variables(member, birthday, config, member.guild)
    return apply_variable_map(message, variables)
