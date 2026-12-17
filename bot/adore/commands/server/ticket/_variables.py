"""
Ticket variable processing for message templates.
Handles variable replacement and conditionals in ticket messages.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any

import discord
from database.models._sql import decode_json
from utils.embed_vars import get_join_position, get_user_nick

log = logging.getLogger(__name__)

NA = "N/A"
# bleed's close request values when there is no reason or no time ({if} treats them as empty)
NO_REASON = "No Reason"
NOT_SCHEDULED = "Not Scheduled"
NO_NOTES = "No Notes"
# What {if} treats as empty
EMPTY_VALUES = {"", NA.lower(), NO_REASON.lower(), NOT_SCHEDULED.lower(), "no notes", "0", "no", "false", "none"}
_BRANCH = re.compile(r"\{elseif |\{else\}|\{/if\}")
UserLike = discord.Member | discord.User


def format_human_duration(seconds: int | None) -> str:
    """Format seconds as compact human duration (5m, 2h, 1d12h)."""
    if seconds is None:
        return NA
    try:
        total = int(seconds)
    except (TypeError, ValueError):
        return NA
    if total < 0:
        return NA
    if total == 0:
        return "0s"

    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if secs and not parts:
        parts.append(f"{secs}s")
    elif secs and not days and not hours:
        parts.append(f"{secs}s")
    return "".join(parts) or "0s"


def _as_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def format_words_duration(seconds: int | None) -> str:
    """bleed's {ticket.duration}: the two largest units in words, like ``1 hour, 55 minutes``."""
    if seconds is None:
        return NA
    total = max(int(seconds), 0)
    parts = []
    for name, size in (("day", 86400), ("hour", 3600), ("minute", 60), ("second", 1)):
        count, total = divmod(total, size)
        if count:
            parts.append(f"{count} {name}{'s' if count != 1 else ''}")
    return ", ".join(parts[:2]) or "0 seconds"


def _duration_seconds(ticket: dict) -> int | None:
    """How long the ticket was open: until it closed (or was deleted while open), else until now."""
    opened = _as_datetime(ticket.get("opened_at"))
    if not opened:
        return None
    end = _as_datetime(ticket.get("closed_at")) or _as_datetime(ticket.get("deleted_at")) or datetime.now(UTC)
    if opened.tzinfo is None:
        opened = opened.replace(tzinfo=UTC)
    if end.tzinfo is None:
        end = end.replace(tzinfo=UTC)
    return int((end - opened).total_seconds())


def _tag_end(text: str, start: int) -> int:
    """Where the tag opened by the ``{`` at ``start`` closes (its braces may hold variables), or -1."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    return -1


def render_conditionals(text: str, value_of) -> str:
    """bleed's ``{if COND}…{elseif COND}…{else}…{/if}`` blocks (not nested).

    A condition is ``{var} == value``, ``{var} != value`` or ``{var}`` alone (truthy); ``value_of`` turns
    the condition's text into its value with the variables filled in.
    """
    out, i = [], 0
    while True:
        start = text.find("{if ", i)
        if start < 0:
            out.append(text[i:])
            return "".join(out)
        end = _tag_end(text, start)
        if end < 0:
            out.append(text[i:])
            return "".join(out)
        out.append(text[i:start])
        branches, condition, pos = [], text[start + 4 : end], end + 1
        body_start = pos
        while True:
            match = _BRANCH.search(text, pos)
            if not match:  # never closed: drop the rest of the block
                branches.append((condition, text[body_start:]))
                pos = len(text)
                break
            branches.append((condition, text[body_start : match.start()]))
            if match.group() == "{/if}":
                pos = match.end()
                break
            if match.group() == "{else}":
                condition, body_start = None, match.end()
            else:
                close = _tag_end(text, match.start())
                if close < 0:
                    pos = len(text)
                    break
                condition, body_start = text[match.start() + 8 : close], close + 1
            pos = body_start
        for condition, body in branches:
            if condition is None or _holds(value_of(condition)):
                out.append(body)
                break
        i = pos


def _holds(condition: str) -> bool:
    for op in ("!=", "=="):
        if op in condition:
            left, right = (side.strip().casefold() for side in condition.split(op, 1))
            return (left == right) == (op == "==")
    return condition.strip().casefold() not in EMPTY_VALUES


def format_datetime(value: Any, style: str = "default") -> str:
    """Format a datetime for ticket templates."""
    dt = _as_datetime(value)
    if not dt:
        return NA
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    if style == "raw":
        return str(int(dt.timestamp()))
    if style == "short":
        return dt.strftime("%Y-%m-%d %H:%M")
    # bleed: the plain variable is a Discord timestamp
    return f"<t:{int(dt.timestamp())}>"


def _user_tag(user: UserLike) -> str:
    discriminator = getattr(user, "discriminator", None)
    if discriminator and discriminator != "0":
        return str(discriminator)
    return "0"


def _user_full(user: UserLike) -> str:
    discriminator = getattr(user, "discriminator", None)
    if discriminator and discriminator != "0":
        return f"{user.name}#{discriminator}"
    return user.name


def build_user_vars(user: UserLike | None, guild: discord.Guild | None = None) -> dict[str, Any]:
    """Build the standard user suffix map used by ticket.* actors."""
    if user is None:
        return {
            key: NA
            for key in (
                "id",
                "name",
                "display_name",
                "tag",
                "full",
                "mention",
                "bot",
                "display_avatar",
                "avatar",
                "guild_avatar",
                "created_at",
                "created_at_timestamp",
                "joined_at",
                "joined_at_timestamp",
                "color",
                "role_list",
                "role_text_list",
                "top_role",
                "role_count",
                "join_position",
                "join_position_suffix",
                "boost",
                "boost_since",
                "boost_since_timestamp",
            )
        }

    member = user
    if guild and not isinstance(user, discord.Member):
        member = guild.get_member(user.id) or user

    roles = []
    if isinstance(member, discord.Member):
        roles = [r for r in member.roles if r.name != "@everyone"]

    join_position, join_position_suffix = get_join_position(member) if isinstance(member, discord.Member) else (NA, NA)

    joined_at = getattr(member, "joined_at", None)
    premium_since = getattr(member, "premium_since", None)
    color_value = getattr(member, "color", None)
    top_role = getattr(member, "top_role", None)
    guild_avatar = getattr(member, "guild_avatar", None)

    return {
        "id": str(user.id),
        "name": user.name,
        "display_name": getattr(member, "display_name", user.name),
        "tag": _user_tag(user),
        "full": _user_full(user),
        "mention": user.mention,
        "bot": "yes" if user.bot else "no",
        "display_avatar": str(user.display_avatar.url),
        "avatar": str(user.avatar.url) if user.avatar else str(user.default_avatar.url),
        "guild_avatar": str(guild_avatar.url) if guild_avatar else NA,
        "created_at": format_datetime(user.created_at),
        "created_at_timestamp": str(int(user.created_at.timestamp())),
        "joined_at": format_datetime(joined_at) if joined_at else NA,
        "joined_at_timestamp": str(int(joined_at.timestamp())) if joined_at else NA,
        "color": f"#{color_value.value:06x}" if color_value is not None else "#000000",
        "role_list": " ".join(r.mention for r in roles[:20]) if roles else NA,
        "role_text_list": ", ".join(r.name for r in roles[:20]) if roles else NA,
        "top_role": (top_role.name if top_role and getattr(top_role, "name", None) not in (None, "@everyone") else NA),
        "role_count": str(len(roles)),
        "join_position": join_position,
        "join_position_suffix": join_position_suffix,
        "boost": "yes" if premium_since else "no",
        "boost_since": format_datetime(premium_since) if premium_since else NA,
        "boost_since_timestamp": str(int(premium_since.timestamp())) if premium_since else NA,
        "nick": get_user_nick(member),
        "nickname": get_user_nick(member),
    }


def _channel_vars(channel: discord.abc.GuildChannel | None) -> dict[str, Any]:
    if channel is None:
        return {"id": NA, "name": NA, "mention": NA, "jump_url": NA}
    mention = getattr(channel, "mention", None) or f"<#{channel.id}>"
    jump_url = getattr(channel, "jump_url", None) or NA
    return {
        "id": str(channel.id),
        "name": getattr(channel, "name", NA) or NA,
        "mention": mention,
        "jump_url": jump_url,
    }


def _category_vars(guild: discord.Guild | None, category_id: int | None) -> dict[str, Any]:
    if not guild or not category_id:
        return {"id": NA, "name": NA, "mention": NA}
    category = guild.get_channel(category_id)
    return _channel_vars(category)


def _role_list_vars(guild: discord.Guild | None, role_ids: list | None, match_all: bool = False) -> dict[str, Any]:
    role_ids = list(role_ids or [])
    roles = []
    if guild:
        for rid in role_ids:
            role = guild.get_role(int(rid))
            if role:
                roles.append(role)

    return {
        "": ", ".join(r.name for r in roles) if roles else NA,
        "names": ", ".join(r.name for r in roles) if roles else NA,
        "mentions": " ".join(r.mention for r in roles) if roles else NA,
        "count": str(len(role_ids)),
        "mode": "All" if match_all else "Any",
        "match_all": "yes" if match_all else "no",
    }


def _duration_vars(seconds: int | None) -> dict[str, Any]:
    return {
        "": str(seconds) if seconds is not None else NA,
        "human": format_human_duration(seconds),
    }


def _datetime_vars(value: Any) -> dict[str, Any]:
    return {
        "": format_datetime(value),
        "raw": format_datetime(value, "raw"),
        "short": format_datetime(value, "short"),
    }


def _resolve_member(
    guild: discord.Guild | None,
    user_id: int | None,
    fallback: UserLike | None = None,
) -> UserLike | None:
    if guild and user_id:
        member = guild.get_member(int(user_id))
        if member is not None:
            return member
    return fallback


def build_panel_vars(guild: discord.Guild | None, panel: dict | None) -> dict[str, Any]:
    panel = panel or {}
    channel = guild.get_channel(panel["channel_id"]) if guild and panel.get("channel_id") else None
    auto_delete = panel.get("auto_delete_after_close")
    return {
        "name": panel.get("name") or NA,
        "mode": panel.get("mode") or NA,
        "message": {"id": str(panel["message_id"]) if panel.get("message_id") else NA},
        "next_case_id": str(panel.get("next_case_id") or NA),
        "dropdown_placeholder": panel.get("dropdown_placeholder") or NA,
        "maximum": str(panel.get("maximum_open") if panel.get("maximum_open") is not None else NA),
        "auto_delete_after_close": _duration_vars(auto_delete),
        "channel": _channel_vars(channel),
        "category": {
            "default": _category_vars(guild, panel.get("default_category_id")),
            "overflow": _category_vars(guild, panel.get("overflow_category_id")),
        },
    }


def build_option_vars(guild: discord.Guild | None, option: dict | None) -> dict[str, Any]:
    option = option or {}
    required_roles = _role_list_vars(
        guild,
        option.get("required_roles"),
        bool(option.get("require_all_roles")),
    )
    return {
        "label": option.get("label") or NA,
        "emoji": option.get("emoji") or NA,
        "description": option.get("description") or NA,
        "style": option.get("style") or NA,
        "disabled": "yes" if option.get("disabled") else "no",
        "auto_close_after": _duration_vars(option.get("auto_close_after")),
        "auto_delete_after_close": _duration_vars(option.get("auto_delete_after_close")),
        "inactivity_time": _duration_vars(option.get("inactivity_time")),
        "category": _category_vars(guild, option.get("category_id")),
        "required_roles": required_roles,
    }


# Stored field types -> bleed's names ({ticket.form.field.<key>.type})
FIELD_TYPE_NAMES = {"short": "short_text", "long": "long_text"}


def build_form_vars(
    guild: discord.Guild | None,
    form_data: dict | None,
    form_meta: dict | None = None,
) -> dict[str, Any]:
    """``{ticket.form.*}``: the answers (``form_data``, as shown) and the form's snapshot (``form_meta``)."""
    form_data = decode_json(form_data, {}) or {}
    form_meta = decode_json(form_meta, {}) or {}
    if not isinstance(form_data, dict):
        form_data = {}
    if not isinstance(form_meta, dict):
        form_meta = {}
    snapshot = form_meta.get("fields") if isinstance(form_meta.get("fields"), dict) else {}
    fields: dict[str, Any] = {}

    for key, value in form_data.items():
        meta = snapshot.get(key) or {}
        raw = meta.get("raw", value)
        kind = meta.get("type")
        field: dict[str, Any] = {
            "": str(value) if value not in (None, "") else NA,
            "raw": str(raw) if raw not in (None, "") else NA,
            "label": meta.get("label") or key,
            "required": ("yes" if meta["required"] else "no") if "required" in meta else NA,
            "type": FIELD_TYPE_NAMES.get(kind, kind) or NA,
        }

        # A user, role or channel answer gets that entity's suffixes (.mention, .name ...)
        entity_id = int(raw) if str(raw).isdigit() else None
        if guild and entity_id:
            member = guild.get_member(entity_id) if kind in (None, "user_select") else None
            role = guild.get_role(entity_id) if kind in (None, "role_select") and not member else None
            channel = (
                guild.get_channel(entity_id) if kind in (None, "channel_select") and not (member or role) else None
            )
            if member:
                field.update(build_user_vars(member, guild))
            elif role:
                field.update({"id": str(role.id), "name": role.name, "mention": role.mention})
            elif channel:
                field.update(_channel_vars(channel))
            else:
                field["id"] = str(entity_id)
        fields[str(key)] = field

    return {
        "id": str(form_meta.get("id") or NA),
        "name": form_meta.get("name") or NA,
        "title": form_meta.get("title") or form_meta.get("name") or NA,
        "submitted_at": _datetime_vars(form_meta.get("submitted_at")),
        "field": fields,
    }


def build_transcript_vars(transcript: dict | None) -> dict[str, Any]:
    transcript = transcript or {}
    return {
        "url": transcript.get("url") or NA,
        "created_at": _datetime_vars(transcript.get("created_at")),
        # Transcripts don't expire (bleed keeps the variable)
        "expires_at": dict.fromkeys(("", "raw", "short"), "Indefinite"),
    }


def build_notes_vars(notes: list | None) -> dict[str, Any]:
    """Staff notes, newest first. Only a panel's log message passes them (bleed), so a ticket's creator never
    sees them; everywhere else they're No Notes and 0."""
    if not notes:
        return {"": NO_NOTES, "count": "0", "latest": NO_NOTES}
    text = "\n".join(f"<@{note['author_id']}>: {note['content']}" for note in notes)
    return {
        "": text if len(text) <= 1000 else text[:999] + "…",
        "count": str(len(notes)),
        "latest": notes[0]["content"],
    }


def build_ticket_vars(
    *,
    guild: discord.Guild | None,
    ticket: dict | None = None,
    option: dict | None = None,
    panel: dict | None = None,
    channel: discord.abc.GuildChannel | None = None,
    author: UserLike | None = None,
    claimer: UserLike | None = None,
    closer: UserLike | None = None,
    reopener: UserLike | None = None,
    deleter: UserLike | None = None,
    form_data: dict | None = None,
    form_meta: dict | None = None,
    transcript: dict | None = None,
    notes: list | None = None,
    reason: str | None = None,
    reason_claimed: str | None = None,
    reason_migrated: str | None = None,
    reason_closed: str | None = None,
    reason_reopened: str | None = None,
    reason_deleted: str | None = None,
) -> dict[str, Any]:
    """Assemble the nested `ticket.*` variable tree."""
    ticket = ticket or {}
    option = option or {}
    panel = panel or {}

    case_id = ticket.get("case_id")
    if case_id is None:
        case_id = ticket.get("id")
    auto_delete_after = (
        ticket.get("auto_delete_after_close")
        if ticket.get("auto_delete_after_close") is not None
        else option.get("auto_delete_after_close")
    )

    author = _resolve_member(guild, ticket.get("creator_id"), author)
    claimer = _resolve_member(guild, ticket.get("claimer_id"), claimer)
    closer = _resolve_member(guild, ticket.get("closer_id"), closer)
    reopener = _resolve_member(guild, ticket.get("reopener_id"), reopener)
    deleter = _resolve_member(guild, ticket.get("deleter_id"), deleter)
    requester = _resolve_member(guild, ticket.get("reminder_staff_id"))

    if channel is None and guild and ticket.get("channel_id"):
        channel = guild.get_channel_or_thread(ticket["channel_id"])

    panel_vars = build_panel_vars(guild, panel)
    option_vars = build_option_vars(guild, option)

    # The panel's Case Padding: 7 -> 0007 with padding 4
    case_text = NA if case_id is None else str(case_id).zfill(int(panel.get("case_padding") or 0))
    duration = _duration_seconds(ticket)

    return {
        "case": case_text,
        "id": case_text,
        "open": "yes" if ticket.get("status", "open") == "open" else "no",
        "deleted": "yes" if ticket.get("status") == "deleted" or ticket.get("deleted_at") else "no",
        "opened_label": option.get("label") or ticket.get("opened_label") or NA,
        "opened_at": _datetime_vars(ticket.get("opened_at")),
        "claimed_at": _datetime_vars(ticket.get("claimed_at")),
        "migrated_at": _datetime_vars(ticket.get("migrated_at")),
        "closed_at": _datetime_vars(ticket.get("closed_at")),
        "reopened_at": _datetime_vars(ticket.get("reopened_at")),
        "deleted_at": _datetime_vars(ticket.get("deleted_at")),
        "auto_delete_after_close": _duration_vars(auto_delete_after),
        "auto_delete_at": _datetime_vars(ticket.get("auto_delete_at")),
        "last_author_message_at": _datetime_vars(ticket.get("last_author_message_at")),
        "last_inactivity_notice_at": _datetime_vars(ticket.get("last_inactivity_notice_at")),
        "closed_automatically": "yes" if ticket.get("closed_automatically") else "no",
        "duration": {"": format_words_duration(duration), "raw": str(duration) if duration is not None else NA},
        # The open close request: when it closes the ticket, if it has a time
        "closes_at": _datetime_vars(ticket["remind_close_at"])
        if ticket.get("remind_close_at")
        else dict.fromkeys(("", "raw", "short"), NOT_SCHEDULED),
        "reason": {
            "claimed": reason_claimed if reason_claimed is not None else (ticket.get("claim_reason") or reason or NA),
            "migrated": reason_migrated if reason_migrated is not None else (ticket.get("migrate_reason") or NA),
            "closed": reason_closed if reason_closed is not None else (ticket.get("close_reason") or reason or NA),
            "reopened": reason_reopened
            if reason_reopened is not None
            else (ticket.get("reopen_reason") or reason or NA),
            "deleted": reason_deleted if reason_deleted is not None else (ticket.get("delete_reason") or reason or NA),
            "requested": ticket.get("close_request_reason") or NO_REASON,
        },
        "author": build_user_vars(author, guild),
        "creator": build_user_vars(author, guild),
        "claimer": build_user_vars(claimer, guild),
        "closer": build_user_vars(closer, guild),
        "reopener": build_user_vars(reopener, guild),
        "deleter": build_user_vars(deleter, guild),
        "requester": build_user_vars(requester, guild),
        "channel": _channel_vars(channel),
        "panel": panel_vars,
        "controller": panel_vars,
        "option": option_vars,
        # The answers stored on the ticket, unless the caller passes them (the greeting, before it's saved)
        "form": build_form_vars(guild, form_data or ticket.get("form_data"), form_meta or ticket.get("form_meta")),
        "transcript": build_transcript_vars(transcript),
        "notes": build_notes_vars(notes),
    }


def resolve_path(data: Any, parts: list[str]) -> Any:
    """Walk a nested dict/list using dotted path parts."""
    current = data
    for part in parts:
        if current is None:
            return None
        if isinstance(current, dict):
            if part in current:
                current = current[part]
                continue
            # Allow bare duration/datetime nodes to resolve to their default "".
            if "" in current and part not in current:
                return None
            return None
        if hasattr(current, part):
            current = getattr(current, part)
            continue
        return None

    if isinstance(current, dict) and "" in current:
        return current[""]
    return current


class TicketVariables:
    """Process ticket message templates with variables and conditionals."""

    @staticmethod
    def process(template: str, **context) -> str:
        if not template:
            return template

        result = template

        def fill(text):
            return re.sub(
                r"\{([a-z_][a-z0-9_.]*)\}",
                lambda m: str(v) if (v := TicketVariables._get_variable(m.group(1), context)) is not None else "",
                text,
                flags=re.IGNORECASE,
            )

        result = render_conditionals(result, fill)

        def replace_conditional(match):
            var_name = match.group(1)
            content = match.group(2)
            value = TicketVariables._get_variable(var_name, context)
            if value and str(value) not in ("", NA, "no", "false", "0", "None"):
                return content
            return ""

        result = re.sub(r"\{if:([^}]+)\}(.*?)\{/if\}", replace_conditional, result, flags=re.DOTALL)

        def replace_variable(match):
            var_path = match.group(1)
            value = TicketVariables._get_variable(var_path, context)
            return str(value) if value is not None else match.group(0)

        result = re.sub(r"\{([a-z_][a-z0-9_.]*)\}", replace_variable, result, flags=re.IGNORECASE)
        return result

    @staticmethod
    def _get_variable(path: str, context: dict) -> Any | None:
        parts = path.lower().split(".")
        root = parts[0]

        # Plain string extras
        if root in ("reason", "category", "time", "roles", "status", "message_count"):
            if len(parts) == 1:
                return context.get(root)
            return None

        # Nested ticket tree (preferred)
        if root == "ticket":
            ticket_tree = context.get("ticket_vars")
            if ticket_tree is None and isinstance(context.get("ticket"), dict):
                # Backward-compatible shallow ticket dict
                ticket_tree = context.get("ticket")
            if ticket_tree is None:
                return None
            if len(parts) == 1:
                return resolve_path(ticket_tree, ["case"]) or resolve_path(ticket_tree, ["id"])
            return resolve_path(ticket_tree, parts[1:])

        # Top-level aliases used by older templates
        aliases = {
            "server": "guild",
            "guild": "guild",
            "user": "user",
            "member": "user",
            "creator": "user",
            "channel": "channel",
            "option": "option",
            "panel": "panel",
            "controller": "panel",
            "claimer": "claimer",
            "closer": "closer",
            "reopener": "reopener",
            "deleter": "deleter",
            "staff": "staff",
            "form": "form_data",
        }

        context_key = aliases.get(root)
        if not context_key:
            return None

        # Rich prebuilt maps for option/panel when present
        if root in ("option", "panel", "controller") and context.get(f"{context_key}_vars"):
            return resolve_path(context[f"{context_key}_vars"], parts[1:])

        obj = context.get(context_key)
        if obj is None:
            return None

        if root in ("user", "member", "creator", "claimer", "closer", "reopener", "deleter", "staff"):
            if isinstance(obj, (discord.Member, discord.User)):
                user_map = build_user_vars(obj, context.get("guild"))
                if len(parts) == 1:
                    return user_map["full"]
                return resolve_path(user_map, parts[1:])

        if root in ("channel",) and (isinstance(obj, discord.abc.GuildChannel) or hasattr(obj, "id")):
            channel_map = _channel_vars(obj if hasattr(obj, "id") else None)
            if len(parts) == 1:
                return channel_map["mention"]
            # Prefer live channel attrs for jump_url etc.
            if len(parts) > 1 and hasattr(obj, parts[1]):
                value = getattr(obj, parts[1])
                return value if value is not None else channel_map.get(parts[1])
            return resolve_path(channel_map, parts[1:])

        if root == "guild" and (isinstance(obj, discord.Guild) or hasattr(obj, "id") and hasattr(obj, "name")):
            if len(parts) == 1:
                return getattr(obj, "name", None)
            prop = parts[1]
            if prop == "icon":
                icon = getattr(obj, "icon", None)
                return str(icon.url) if icon and getattr(icon, "url", None) else NA
            if prop == "id":
                return str(obj.id)
            if prop == "name":
                return obj.name
            if prop == "membercount" or prop == "count":
                return str(getattr(obj, "member_count", NA))
            current = obj
            for part in parts[1:]:
                if hasattr(current, part):
                    current = getattr(current, part)
                else:
                    return None
                if current is None:
                    return NA
            if hasattr(current, "url") and not isinstance(current, (str, int, float, bool)):
                try:
                    return str(current.url)
                except Exception:
                    log.exception("_get_variable failed")
            return current

        if root == "form":
            form_data = context.get("form_data") or {}
            if len(parts) == 1:
                return None
            return form_data.get(parts[1])

        # Dict / attribute walk for option/panel leftovers
        current = obj
        for part in parts[1:]:
            if isinstance(current, dict):
                current = current.get(part)
            elif hasattr(current, part):
                current = getattr(current, part)
            else:
                if part == "mention" and hasattr(current, "id"):
                    if isinstance(current, (discord.Member, discord.User)):
                        return f"<@{current.id}>"
                    if isinstance(current, discord.Role):
                        return f"<@&{current.id}>"
                    if isinstance(current, discord.abc.GuildChannel):
                        return f"<#{current.id}>"
                if part == "avatar" and hasattr(current, "display_avatar"):
                    return str(current.display_avatar.url)
                return None
            if current is None:
                return None
        return current

    @staticmethod
    def format_time(hours: int) -> str:
        return format_human_duration(int(hours) * 3600)


def process_template(template: str, **context) -> str:
    """Process a ticket message template with the given context."""
    # Auto-build rich ticket vars when callers pass raw objects.
    if "ticket_vars" not in context:
        context["ticket_vars"] = build_ticket_vars(
            guild=context.get("guild"),
            ticket=context.get("ticket") if isinstance(context.get("ticket"), dict) else None,
            option=context.get("option") if isinstance(context.get("option"), dict) else None,
            panel=context.get("panel") if isinstance(context.get("panel"), dict) else None,
            channel=context.get("channel") if isinstance(context.get("channel"), discord.abc.GuildChannel) else None,
            author=context.get("user") or context.get("author") or context.get("creator"),
            claimer=context.get("claimer"),
            closer=context.get("closer"),
            reopener=context.get("reopener"),
            deleter=context.get("deleter"),
            form_data=context.get("form_data"),
            form_meta=context.get("form_meta"),
            transcript=context.get("transcript"),
            notes=context.get("notes"),
            reason=context.get("reason"),
        )
    if "option_vars" not in context and isinstance(context.get("option"), dict):
        context["option_vars"] = build_option_vars(context.get("guild"), context.get("option"))
    if "panel_vars" not in context and isinstance(context.get("panel"), dict):
        context["panel_vars"] = build_panel_vars(context.get("guild"), context.get("panel"))

    return TicketVariables.process(template, **context)
