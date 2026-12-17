"""Server logs: every event bloob can log, the log groups that pick them, and sending.

A server has any number of log groups (like bleed's ``/logs menu``). Each
group posts to one channel or thread and logs the events picked for it. The
settings live in the ``logs`` JSONB column of ``guilds``::

    {"groups": [{"id", "name", "channel_id", "enabled", "events": [...]}],
     "ignore_bots": bool, "ignored_roles": [...], "ignored_members": [...],
     "ignored_channels": [...]}

Older servers have ``{"mod": id, "member": id, "message": id, "server": id}``;
``normalize`` turns those into groups with the events each one used to log.
"""

from __future__ import annotations

import io
import logging
import secrets
import time
from dataclasses import dataclass

import discord
from database.models._sql import decode_json
from utils.constants import emote

log = logging.getLogger("bloob.logs")

WEBHOOK_NAME = "bloob logs"


@dataclass(frozen=True)
class Category:
    key: str
    title: str
    emoji: str
    events: tuple[tuple[str, str], ...]


# Mod Actions: one event per case action (services/moderation.py ACTION_DISPLAY).
MOD_ACTIONS = (
    ("warn", "Warned"),
    ("clearwarns", "Warnings Cleared"),
    ("mute", "Muted"),
    ("unmute", "Unmuted"),
    ("imute", "Image Muted"),
    ("iunmute", "Image Unmuted"),
    ("rmute", "Reaction Muted"),
    ("runmute", "Reaction Unmuted"),
    ("timeout", "Timed Out"),
    ("untimeout", "Timeout Removed"),
    ("jail", "Jailed"),
    ("unjail", "Unjailed"),
    ("kick", "Kicked"),
    ("ban", "Banned"),
    ("hackban", "Hackbanned"),
    ("hardban", "Hardbanned"),
    ("unban", "Unbanned"),
    ("softban", "Softbanned"),
    ("stripstaff", "Staff Stripped"),
)

# Mod Actions that aren't cases: /lockdown, /unlockdown and /nuke.
MOD_EXTRAS = (
    ("lockdown", "Lockdown"),
    ("unlockdown", "Unlockdown"),
    ("nuke", "Nuke"),
)

# bloob Settings: one event per settings panel (Panel.key in commands/security/overview.py).
SETTINGS_PANELS = (
    ("antinuke", "Antinuke"),
    ("antiraid", "Antiraid"),
    ("confessions", "Confessions"),
    ("birthday", "Birthdays"),
    ("voicemaster", "VoiceMaster"),
    ("music", "Music"),
    ("logs", "Logs"),
)

CATEGORIES: tuple[Category, ...] = (
    Category(
        "messages",
        "Messages",
        emote.log_message,
        (
            ("message_delete", "Message Delete"),
            ("message_bulk_delete", "Message Bulk Delete"),
            ("message_edit", "Message Edit"),
            ("message_pin", "Message Pinned"),
            ("message_unpin", "Message Unpinned"),
        ),
    ),
    Category(
        "members",
        "Members",
        emote.log_member,
        (
            ("member_join", "Member Join"),
            ("member_leave", "Member Leave"),
            ("nickname_change", "Nickname Change"),
            ("member_timeout", "Timeout"),
            ("member_roles", "Member Roles Update"),
            ("member_avatar", "Server Avatar Change"),
            ("member_ban", "Member Banned"),
            ("member_unban", "Member Unbanned"),
            ("boost_start", "Boost Start"),
            ("boost_end", "Boost End"),
            ("bot_add", "Bot Added"),
        ),
    ),
    Category(
        "voice",
        "Voice",
        emote.log_voice,
        (
            ("voice_join", "Voice Join"),
            ("voice_leave", "Voice Leave"),
            ("voice_move", "Voice Move"),
            ("voice_mute", "Server Mute"),
            ("voice_deafen", "Server Deafen"),
        ),
    ),
    Category(
        "roles",
        "Roles",
        emote.log_member,
        (
            ("role_create", "Role Create"),
            ("role_update", "Role Update"),
            ("role_delete", "Role Delete"),
        ),
    ),
    Category(
        "channels",
        "Channels",
        emote.log_channel,
        (
            ("channel_create", "Channel Create"),
            ("channel_update", "Channel Update"),
            ("channel_delete", "Channel Delete"),
            ("permission_create", "Permission Create"),
            ("permission_update", "Permission Update"),
            ("permission_delete", "Permission Delete"),
        ),
    ),
    Category(
        "threads",
        "Threads",
        emote.log_channel,
        (
            ("thread_create", "Thread Create"),
            ("thread_update", "Thread Update"),
            ("thread_archive", "Thread Archive"),
            ("thread_delete", "Thread Delete"),
        ),
    ),
    Category(
        "invites",
        "Invites",
        emote.log_invite,
        (
            ("invite_create", "Invite Create"),
            ("invite_delete", "Invite Delete"),
        ),
    ),
    Category(
        "emojis",
        "Emojis & Stickers",
        emote.log_emoji,
        (
            ("emoji_create", "Emoji Create"),
            ("emoji_update", "Emoji Update"),
            ("emoji_delete", "Emoji Delete"),
            ("sticker_create", "Sticker Create"),
            ("sticker_update", "Sticker Update"),
            ("sticker_delete", "Sticker Delete"),
        ),
    ),
    Category(
        "server",
        "Server",
        emote.log_channel,
        (
            ("server_update", "Server Update"),
            ("vanity_change", "Vanity Change"),
            ("webhook_create", "Webhook Create"),
            ("webhook_update", "Webhook Update"),
            ("webhook_delete", "Webhook Delete"),
            ("integration_create", "Integration Create"),
            ("integration_delete", "Integration Delete"),
            ("soundboard_create", "Soundboard Add"),
            ("soundboard_update", "Soundboard Update"),
            ("soundboard_delete", "Soundboard Delete"),
        ),
    ),
    Category(
        "automod",
        "AutoMod",
        emote.log_message,
        (
            ("automod_rule_create", "Rule Create"),
            ("automod_rule_update", "Rule Update"),
            ("automod_rule_delete", "Rule Delete"),
            ("automod_block", "Message Blocked"),
            ("automod_alert", "Message Flagged"),
            ("automod_timeout", "Member Timed Out"),
        ),
    ),
    Category(
        "mod",
        "Mod Actions",
        emote.log_member,
        tuple((f"mod_{action}", label) for action, label in MOD_ACTIONS + MOD_EXTRAS),
    ),
    Category(
        "cases",
        "Cases",
        emote.log_member,
        (
            ("case_reason", "Reason Edit"),
            ("case_remove", "Case Remove"),
            ("case_remove_all", "All Cases Remove"),
            ("case_proof_add", "Proof Add"),
            ("case_proof_remove", "Proof Remove"),
            ("case_note_add", "Note Add"),
            ("case_note_remove", "Note Remove"),
        ),
    ),
    Category(
        "filters",
        "Filters",
        emote.log_message,
        (
            ("filter_punish", "Member Punished"),
            ("filter_name", "Name Filtered"),
            ("forcenick_restore", "Forced Nickname Restored"),
        ),
    ),
    Category(
        "tickets",
        "Tickets",
        emote.log_channel,
        (
            ("ticket_open", "Ticket Open"),
            ("ticket_close", "Ticket Close"),
            ("ticket_reopen", "Ticket Reopen"),
            ("ticket_claim", "Ticket Claim"),
            ("ticket_unclaim", "Ticket Unclaim"),
            ("ticket_rename", "Ticket Rename"),
            ("ticket_member_add", "Member Added"),
            ("ticket_member_remove", "Member Removed"),
            ("ticket_auto_close", "Auto Close"),
            ("ticket_transcript", "Transcript Saved"),
            ("ticket_note_add", "Note Added"),
            ("ticket_note_remove", "Note Removed"),
        ),
    ),
    Category(
        "voicemaster",
        "VoiceMaster",
        emote.log_voice,
        (
            ("vm_create", "Channel Create"),
            ("vm_delete", "Channel Delete"),
            ("vm_lock", "Channel Lock"),
            ("vm_unlock", "Channel Unlock"),
            ("vm_claim", "Channel Claim"),
            ("vm_transfer", "Channel Transfer"),
        ),
    ),
    Category(
        "rolefeatures",
        "Role Features",
        emote.log_member,
        (
            ("autorole_given", "Autorole Given"),
            ("button_role", "Button Role"),
            ("reaction_role", "Reaction Role"),
            ("dropdown_role", "Dropdown Role"),
            ("level_role", "Level Role Given"),
            ("booster_role", "Booster Role Given"),
            ("guild_tag_role", "Guild Tag Role"),
        ),
    ),
    Category(
        "community",
        "Community",
        emote.log_channel,
        (
            ("event_create", "Event Create"),
            ("event_update", "Event Update"),
            ("event_delete", "Event Delete"),
            ("event_join", "Event Join"),
            ("event_leave", "Event Leave"),
            ("stage_start", "Stage Start"),
            ("stage_update", "Stage Update"),
            ("stage_end", "Stage End"),
            ("onboarding_update", "Onboarding Update"),
        ),
    ),
    Category(
        "giveaways",
        "Giveaways",
        emote.log_message,
        (
            ("giveaway_start", "Giveaway Start"),
            ("giveaway_end", "Giveaway End"),
            ("giveaway_reroll", "Giveaway Reroll"),
            ("giveaway_cancel", "Giveaway Cancel"),
        ),
    ),
    Category(
        "confessions",
        "Confessions",
        emote.log_message,
        (
            ("confession_post", "Confession Posted"),
            ("confession_report", "Confession Reported"),
            ("confession_remove", "Confession Removed"),
            ("confession_block", "Author Blocked"),
        ),
    ),
    Category(
        "settings",
        "bloob Settings",
        emote.log_channel,
        tuple((f"settings_{key}", f"{name} Settings") for key, name in SETTINGS_PANELS),
    ),
)

CATEGORY_BY_KEY = {category.key: category for category in CATEGORIES}
EVENT_LABELS = {key: label for category in CATEGORIES for key, label in category.events}
EVENT_CATEGORY = {key: category for category in CATEGORIES for key, _ in category.events}
TOTAL_EVENTS = len(EVENT_LABELS)

# The categories ``/logs forum`` makes posts for ("all" is every one), with bleed's post name and first line.
FORUM_CATEGORIES = {
    "messages": ("Messages", "Message edits and deletes"),
    "members": ("Members", "Joins, leaves, nickname changes and timeouts"),
    "roles": ("Roles", "Roles created, changed and deleted, and roles given or taken"),
    "channels": ("Channels", "Channels and their permissions created, changed and deleted"),
    "invites": ("Invites", "Invites created and deleted"),
    "emojis": ("Emojis", "Emojis added, changed and removed"),
    "voice": ("Voice", "Joins, leaves, moves, mutes and deafens in voice channels"),
    "mod": ("Moderation", "Warns, mutes, timeouts, jails, kicks, bans, lockdowns and nukes"),
}

# What each of the old four log channels used to log.
LEGACY_GROUPS = {
    "message": ("Messages", ("message_delete", "message_bulk_delete", "message_edit")),
    "member": ("Members", ("member_join", "member_leave")),
    "server": (
        "Server",
        (
            "role_create",
            "role_update",
            "role_delete",
            "member_roles",
            "channel_create",
            "channel_update",
            "channel_delete",
            "permission_update",
            "permission_delete",
        ),
    ),
    "mod": ("Moderation", tuple(f"mod_{action}" for action, _ in MOD_ACTIONS)),
}


def new_group(channel_id: int, name: str, events: list[str] | None = None) -> dict:
    return {
        "id": secrets.token_hex(3),
        "name": name[:32],
        "channel_id": int(channel_id),
        "enabled": True,
        "events": list(events or []),
    }


async def create_forum_posts(
    bot, forum: discord.ForumChannel, picks: list[tuple[Category, list[str]]], reason: str
) -> tuple[list[discord.Thread], str | None]:
    """``/logs forum``: one post (and log group) per category in ``forum``, with the events picked for it.

    Returns ``(posts, None)``, or ``([], reason)`` when not even the first post could be made.
    """
    perms = forum.permissions_for(forum.guild.me)
    if not perms.send_messages or not perms.manage_webhooks:
        return [], f"I need **Send Messages** and **Manage Webhooks** in {forum.mention}"
    config = await get(bot, forum.guild.id)
    posts = []
    for category, events in picks:
        name, about = FORUM_CATEGORIES.get(
            category.key, (category.title, ", ".join(label for _, label in category.events))
        )
        try:
            created = await forum.create_thread(name=name, content=f"-# {about}", reason=reason)
        except discord.HTTPException as exc:
            if not posts:
                return [], f"I couldn't create a post in {forum.mention}: {exc.text or exc}"
            break
        config["groups"].append(new_group(created.thread.id, name, events))
        posts.append(created.thread)
    await save(bot, forum.guild.id, config)
    return posts, None


def group_name(channel: discord.abc.GuildChannel | discord.Thread) -> str:
    """Default name for a new group: the channel's name without decoration, capitalised."""
    name = "".join(ch if ch.isalnum() else " " for ch in channel.name).strip()
    name = " ".join(name.split())
    return (name[:1].upper() + name[1:]) if name else "Logs"


def normalize(raw) -> dict:
    """The stored ``logs`` value as a full config, with old servers' channels turned into groups."""
    data = decode_json(raw, {}) or {}
    if not isinstance(data, dict):
        data = {}
    groups = data.get("groups")
    if not isinstance(groups, list):
        groups = []
        for key, (name, events) in LEGACY_GROUPS.items():
            channel_id = data.get(key)
            if channel_id and str(channel_id).isdigit():
                group = new_group(int(channel_id), name, list(events))
                group["id"] = key
                groups.append(group)
    clean = []
    for group in groups:
        if not isinstance(group, dict) or not str(group.get("channel_id", "")).isdigit():
            continue
        clean.append(
            {
                "id": str(group.get("id") or secrets.token_hex(3)),
                "name": str(group.get("name") or "Logs")[:32],
                "channel_id": int(group["channel_id"]),
                "enabled": group.get("enabled") is not False,
                "events": [event for event in group.get("events") or [] if event in EVENT_LABELS],
            }
        )

    def ids(key: str) -> list[int]:
        return [int(value) for value in data.get(key) or [] if str(value).isdigit()]

    return {
        "groups": clean,
        "ignore_bots": bool(data.get("ignore_bots")),
        "ignored_roles": ids("ignored_roles"),
        "ignored_members": ids("ignored_members"),
        "ignored_channels": ids("ignored_channels"),
    }


async def get(bot, guild_id: int) -> dict:
    data = await bot.guildsdb.get(str(guild_id)) or {}
    return normalize(data.get("logs"))


async def save(bot, guild_id: int, config: dict) -> None:
    await bot.guildsdb.update(str(guild_id), logs=config)


def remap_channel(raw, old_id: int, new_id: int) -> dict | None:
    """Point groups and ignores at a recreated channel. Returns the new config, or None if nothing used it."""
    config = normalize(raw)
    changed = False
    for group in config["groups"]:
        if group["channel_id"] == int(old_id):
            group["channel_id"] = int(new_id)
            changed = True
    if int(old_id) in config["ignored_channels"]:
        config["ignored_channels"] = [int(new_id) if c == int(old_id) else c for c in config["ignored_channels"]]
        changed = True
    return config if changed else None


def ignored(config: dict, members=(), channel=None) -> bool:
    """Whether the settings say to skip an event about these people or in this channel."""
    roles = set(config["ignored_roles"])
    for member in members:
        if member is None:
            continue
        if config["ignore_bots"] and getattr(member, "bot", False):
            return True
        if member.id in config["ignored_members"]:
            return True
        if roles and any(role.id in roles for role in getattr(member, "roles", ())):
            return True
    if channel is not None and config["ignored_channels"]:
        ids = {channel.id, getattr(channel, "parent_id", None), getattr(channel, "category_id", None)}
        if ids & set(config["ignored_channels"]):
            return True
    return False


async def destinations(bot, guild: discord.Guild, event: str, *, members=(), channel=None) -> list:
    """The channels or threads logging ``event``, after the ignore settings."""
    if guild is None:
        return []
    config = await get(bot, guild.id)
    groups = [g for g in config["groups"] if g["enabled"] and event in g["events"]]
    if not groups or ignored(config, members, channel):
        return []
    found, seen = [], set()
    for group in groups:
        if group["channel_id"] in seen:
            continue
        seen.add(group["channel_id"])
        destination = await bot.find.resolve_message_channel(guild, group["channel_id"])
        if destination is not None:
            found.append(destination)
    return found


async def emit(
    bot,
    guild: discord.Guild,
    event: str,
    view: discord.ui.LayoutView,
    *,
    members=(),
    channel=None,
    files: list[tuple[str, bytes]] | None = None,
) -> list[discord.Message]:
    """Post a log card to every group logging ``event``, through the "bloob logs" webhook."""
    sent = []
    for destination in await destinations(bot, guild, event, members=members, channel=channel):
        kwargs = {"view": view, "allowed_mentions": discord.AllowedMentions.none(), "wait": True}
        if files:
            kwargs["files"] = [discord.File(io.BytesIO(data), filename=name) for name, data in files]
        try:
            message = await bot.webhooks.send(destination, name=WEBHOOK_NAME, **kwargs)
        except (discord.HTTPException, ValueError, TypeError) as exc:
            log.debug("Log %s to %s failed: %s", event, destination.id, exc)
            continue
        if message is not None:
            sent.append(message)
    return sent


async def post(
    bot, guild: discord.Guild | None, event: str, title: str, text: str, *, user_id=None, members=(), channel=None
) -> None:
    """Log a plain card (title, text, footer) for a feature's event. Never raises."""
    if guild is None:
        return
    try:
        view = card(event, title, text, user_id=user_id)
        await emit(bot, guild, event, view, members=members, channel=channel)
    except Exception:
        log.exception("Log %s failed", event)


async def role_change(bot, member: discord.Member, event: str, roles, *, given: bool = True) -> None:
    """Log a Role Features event: ``roles`` given to (or taken from) ``member``."""
    roles = [role.mention for role in roles]
    if roles:
        text = f"{', '.join(roles)} {'given to' if given else 'taken from'} {member.mention}"
        await post(bot, member.guild, event, EVENT_LABELS[event], text, user_id=member.id, members=[member])


# ----------------------------------------------------------------------
# The log card: heading, line, body blocks, footer
# ----------------------------------------------------------------------


def now() -> int:
    return int(time.time())


def footer(user_id: int | None = None) -> str:
    stamp = f"<t:{now()}:f>"
    return f"-# User ID: {user_id} • {stamp}" if user_id else f"-# {stamp}"


def card(
    event: str,
    title: str,
    *blocks: str | discord.ui.Item | None,
    user_id: int | None = None,
    accent: int | None = None,
) -> discord.ui.LayoutView:
    """A log message like bleed's: ``### <icon> Title``, a line, the blocks, then the footer."""
    icon = EVENT_CATEGORY[event].emoji
    children: list[discord.ui.Item] = [
        discord.ui.TextDisplay(f"### {icon} {title}"),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
    ]
    for block in blocks:
        if not block:
            continue
        if isinstance(block, str):
            children.append(discord.ui.TextDisplay(block[:4000]))
        else:
            children.append(block)
    children.append(discord.ui.TextDisplay(footer(user_id)))
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(*children, accent_colour=accent))
    return view


def clip(text: str | None, limit: int = 1000) -> str:
    text = text or ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def stamp(dt, style: str = "f") -> str:
    return f"<t:{int(dt.timestamp())}:{style}>" if dt else "Unknown"


async def invite_line(bot, member: discord.Member, *, left: bool = False) -> str:
    """``\n**Invite**: ...`` for the join and leave cards, from the invite tracker. Empty when unknown."""
    info = await bot.usersdb.get_inviter(str(member.guild.id), str(member.id))
    if not info:
        return ""
    code = info.get("invite_code")
    inviter_id = str(info.get("inviter_id") or "")
    if code == "vanity":
        vanity = member.guild.vanity_url_code or "vanity"
        return f"\n**Invite**: [`{vanity}`](https://discord.gg/{vanity}) **server vanity**"
    if code == "bot":
        return "\n**Invite**: Bot left the server" if left else "\n**Invite**: Bot was added to the server"
    if not code:
        return ""
    line = f"\n**Invite**: [`{code}`](https://discord.gg/{code})"
    if inviter_id and inviter_id not in ("0", "1"):
        line += f" created by <@{inviter_id}>"
    return line


def full_stamp(dt) -> str:
    """``<t:F> (<t:R>)``, the way the join and leave cards show dates."""
    return f"{stamp(dt, 'F')} ({stamp(dt, 'R')})" if dt else "Unknown"
