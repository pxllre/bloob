"""
Shared ticket lifecycle actions (claim, unclaim, close, reopen, move, delete, rename, close requests).

The in-channel buttons (events/interaction.py) and the /ticket commands (ticket.py) both call these,
so a ticket behaves the same however it's handled. They follow bleed's lifecycle: who can see the
ticket comes from its state (open/closed, claimed) and its option's settings (``sync_ticket_permissions``),
and its messages are the option's templates (plain text, ``{embed}`` or ``{container}``).
"""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import discord
import embeds.embed as embeds
from embeds.components import ALLOWED_MENTIONS, layout_view
from handlers.permission import bot_missing

from ._common import format_channel_name, get_ticket_channel_name, normalize_ticket_for_template, render_message
from ._constants import (
    DEFAULT_AUTOCLOSE_MESSAGE,
    DEFAULT_AUTODELETE_MESSAGE,
    DEFAULT_BUTTON_CLAIM,
    DEFAULT_BUTTON_CLOSE,
    DEFAULT_BUTTON_DELETE,
    DEFAULT_BUTTON_KEEP_OPEN,
    DEFAULT_BUTTON_REOPEN,
    DEFAULT_CLAIM_MESSAGE,
    DEFAULT_CLOSE_MESSAGE,
    DEFAULT_CLOSE_REQUEST_MESSAGE,
    DEFAULT_GREETING_MESSAGE,
    DEFAULT_INACTIVITY_MESSAGE,
    DEFAULT_MOVE_MESSAGE,
    DEFAULT_REOPEN_MESSAGE,
    DEFAULT_UNCLAIM_MESSAGE,
    TICKET_PERMISSIONS,
)
from ._logging import log_ticket_event
from ._variables import process_template

log = logging.getLogger(__name__)

BUTTON_STYLE_MAP = {
    "primary": discord.ButtonStyle.primary,
    "secondary": discord.ButtonStyle.secondary,
    "success": discord.ButtonStyle.success,
    "danger": discord.ButtonStyle.danger,
}

# Option messages: kind -> (template column, enabled column, default template). Like bleed's, the
# ticket messages are always sent (the old *_enabled columns are no longer read).
MESSAGES = {
    "greeting": ("greeting_message", None, DEFAULT_GREETING_MESSAGE),
    "claim": ("claim_message", None, DEFAULT_CLAIM_MESSAGE),
    "move": ("move_message", None, DEFAULT_MOVE_MESSAGE),
    "close": ("close_message", None, DEFAULT_CLOSE_MESSAGE),
    "reopen": ("reopen_message", None, DEFAULT_REOPEN_MESSAGE),
    "unclaim": (None, None, DEFAULT_UNCLAIM_MESSAGE),
    "closerequest": ("close_request_message", None, DEFAULT_CLOSE_REQUEST_MESSAGE),
    # The timers: on/off is the timer itself
    "autoclose": ("auto_close_message", None, DEFAULT_AUTOCLOSE_MESSAGE),
    "autodelete": ("auto_delete_message", None, DEFAULT_AUTODELETE_MESSAGE),
    "inactivity": ("inactivity_message", None, DEFAULT_INACTIVITY_MESSAGE),
}

# Channels waiting out their panel's Delete Delay (kept so the tasks aren't garbage collected)
_pending_deletes: set[asyncio.Task] = set()


def _style(value: str | None, fallback: str) -> discord.ButtonStyle:
    return BUTTON_STYLE_MAP.get((value or fallback), discord.ButtonStyle.secondary)


def _claim_style(option: dict[str, Any]) -> discord.ButtonStyle:
    """Claim button defaults to gray; legacy rows may still store primary."""
    style = (option or {}).get("claim_button_style") or DEFAULT_BUTTON_CLAIM["style"]
    if style == "primary":
        style = DEFAULT_BUTTON_CLAIM["style"]
    return _style(style, DEFAULT_BUTTON_CLAIM["style"])


def _emoji(value: str | None):
    from ._common import resolve_component_emoji

    value = (value or "").strip()
    if not value or value.lower() == "none":
        return None
    try:
        return resolve_component_emoji(value)
    except Exception:
        # Fall back to raw unicode/custom emoji strings Discord already accepts
        if value.startswith("<") and value.endswith(">"):
            return value
        if len(value) <= 8:
            return value
        return None


# =============================================================================
# Buttons
# =============================================================================


def _action_button(option: dict[str, Any], action: str, defaults: dict, ticket_id: int, style=None, custom_id=None):
    emoji = option.get(f"{action}_button_emoji")
    return discord.ui.Button(
        style=style or _style(option.get(f"{action}_button_style"), defaults["style"]),
        label=option.get(f"{action}_button_label") or defaults["label"],
        # bleed: an emoji of "none" removes it, a blank one uses the default
        emoji=None if (emoji or "").strip().lower() == "none" else (_emoji(emoji) or defaults["emoji"]),
        custom_id=custom_id or f"ticket_{action}_{ticket_id}",
    )


def ticket_controls(option: dict[str, Any] | None, panel: dict[str, Any] | None, ticket_id: int) -> list:
    """The buttons on an OPEN ticket, like bleed's: Close, then Claim unless the panel turned claims off."""
    option = option or {}
    buttons = [_action_button(option, "close", DEFAULT_BUTTON_CLOSE, ticket_id)]
    if (panel or {}).get("claims_enabled", True):
        buttons.append(_action_button(option, "claim", DEFAULT_BUTTON_CLAIM, ticket_id, _claim_style(option)))
    return buttons


def closed_controls(option: dict[str, Any] | None, ticket_id: int) -> list:
    """The buttons on a CLOSED ticket: Reopen, Delete."""
    option = option or {}
    return [
        _action_button(option, "reopen", DEFAULT_BUTTON_REOPEN, ticket_id),
        _action_button(option, "delete", DEFAULT_BUTTON_DELETE, ticket_id),
    ]


def close_request_controls(option: dict[str, Any] | None, ticket_id: int) -> list:
    """The buttons on a close request: Close (the option's Close button) and Keep Open."""
    option = option or {}
    return [
        _action_button(option, "close", DEFAULT_BUTTON_CLOSE, ticket_id, custom_id=f"ticket_crclose_{ticket_id}"),
        _action_button(
            option, "keep_open", DEFAULT_BUTTON_KEEP_OPEN, ticket_id, custom_id=f"ticket_keepopen_{ticket_id}"
        ),
    ]


def _drop_ticket_items(parent) -> None:
    """Take the ticket's own buttons out of a rebuilt message view (rows left empty go too)."""
    for child in list(parent.children):
        custom_id = getattr(child, "custom_id", None) or ""
        if custom_id.startswith("ticket_"):
            parent.remove_item(child)
        elif hasattr(child, "children"):
            _drop_ticket_items(child)
            if isinstance(child, discord.ui.ActionRow) and not child.children:
                parent.remove_item(child)


async def strip_controls(channel, message_id: int | None) -> None:
    """The message keeps everything but the ticket's buttons (bleed's Keep Greeting)."""
    if not message_id:
        return
    try:
        message = await channel.fetch_message(message_id)
        view = discord.ui.View.from_message(message, timeout=None)
        _drop_ticket_items(view)
        await message.edit(view=view)
    except (discord.HTTPException, ValueError, TypeError):
        pass


# =============================================================================
# Permissions
# =============================================================================


async def permission_flags(
    bot,
    guild: discord.Guild,
    member: discord.Member,
    ticket: dict[str, Any],
    option: dict[str, Any] | None,
    config: dict[str, Any] | None,
) -> dict[str, bool]:
    """Return a dict of permission flags for a member against a ticket."""
    option = option or {}
    config = config or {}

    try:
        is_fakeowner = await bot.perms.isfakeowner(guild.id, member.id)
    except Exception:
        is_fakeowner = False

    member_perms = getattr(member, "guild_permissions", None)
    has_member_admin = getattr(member_perms, "administrator", False) if member_perms else False
    member_roles = [r.id for r in member.roles] if hasattr(member, "roles") else []
    try:
        has_fake_admin = (
            await bot.guildsdb.has_fake_permission(str(guild.id), member_roles, "administrator")
            if member_roles
            else False
        )
    except Exception:
        has_fake_admin = False

    is_admin = has_member_admin or member.id == guild.owner_id or is_fakeowner or has_fake_admin

    is_support = any(member.get_role(rid) for rid in (option.get("support_roles") or []))
    is_trainee = any(member.get_role(rid) for rid in (option.get("trainee_roles") or []))

    is_staff = False
    if config.get("staff_role_id"):
        is_staff = member.get_role(config["staff_role_id"]) is not None

    # /ticket trainee grant: per-ticket speak/claim/close for a member or a role they have
    granted = {"speak": False, "claim": False, "close": False}
    if ticket.get("id"):
        try:
            overrides = await bot.guildsdb.get_ticket_trainee_overrides(ticket["id"])
        except Exception:
            overrides = []
        for entry in overrides:
            mine = (
                entry["target_id"] == member.id
                if entry["target_type"] == "user"
                else entry["target_id"] in member_roles
            )
            if mine:
                for perm in granted:
                    granted[perm] = granted[perm] or bool(entry.get(f"can_{perm}"))

    return {
        "admin": is_admin,
        "creator": ticket.get("creator_id") == member.id,
        "claimer": ticket.get("claimer_id") == member.id,
        "support": is_support,
        "trainee": is_trainee,
        "staff": is_staff,
        "grant_speak": granted["speak"],
        "grant_claim": granted["claim"],
        "grant_close": granted["close"],
    }


def _is_staffish(flags: dict[str, bool]) -> bool:
    return flags["admin"] or flags["support"] or flags["staff"]


def _extras(names) -> dict[str, bool]:
    """An option's Ticket Permissions as overwrite allows."""
    return {name: True for name in (names or []) if name in TICKET_PERMISSIONS}


def _member(guild: discord.Guild, user_id: int):
    return guild.get_member(user_id) or discord.Object(user_id, type=discord.Member)


def ticket_role_ids(option: dict[str, Any] | None, config: dict[str, Any] | None) -> tuple[list[int], list[int]]:
    """``(support, trainees)`` roles that see a ticket: the option's support roles, else the server's staff role."""
    option, config = option or {}, config or {}
    support = list(option.get("support_roles") or [])
    if not support and config.get("staff_role_id"):
        support = [config["staff_role_id"]]
    trainees = [rid for rid in (option.get("trainee_roles") or []) if rid not in support]
    return support, trainees


def _wanted_overwrites(guild, ticket, option, config, access=(), grants=()) -> dict:
    """``{target id: (target, overwrite or None)}`` for everyone the ticket's state decides about.

    bleed's rules: support (or staff) and trainee roles see an open ticket; claiming hides them unless
    the option keeps them visible; the creator loses the ticket on close unless Keep Creator Visible;
    manual allows are out while closed and back on reopen; each group gets its Ticket Permissions.
    """
    option = option or {}
    base = {"view_channel": True, "read_message_history": True}
    is_open = (ticket.get("status") or "open") == "open"
    claimer_id = ticket.get("claimer_id")
    creator_id = ticket.get("creator_id")
    support, trainees = ticket_role_ids(option, config)
    support_extra = _extras(option.get("support_permissions"))
    wanted: dict[int, tuple] = {}

    def put(target_id, target, perms):
        if target is not None:
            wanted[target_id] = (target, None if perms is None else discord.PermissionOverwrite(**perms))

    support_perms = {**base, "send_messages": True, **support_extra}
    trainee_perms = {
        **base,
        "send_messages": bool(option.get("trainees_can_speak", True)),
        **_extras(option.get("trainee_permissions")),
    }
    if claimer_id:
        support_perms = (
            {**support_perms, "send_messages": bool(option.get("staff_can_speak_claimed"))}
            if option.get("keep_staff_visible")
            else None
        )
        trainee_perms = {**trainee_perms, "send_messages": False} if option.get("keep_trainees_visible", True) else None
    for role_id in support:
        put(role_id, guild.get_role(role_id), support_perms)
    for role_id in trainees:
        put(role_id, guild.get_role(role_id), trainee_perms)

    for entry in grants:  # /ticket trainee grant
        target_id = entry["target_id"]
        target = guild.get_role(target_id) if entry["target_type"] == "role" else _member(guild, target_id)
        put(target_id, target, {**base, "send_messages": bool(entry.get("can_speak"))})

    for entry in access:  # /ticket allow add
        target_id = entry["target_id"]
        target = guild.get_role(target_id) if entry["target_type"] == "role" else _member(guild, target_id)
        if is_open:
            put(target_id, target, {**base, "send_messages": True})
        elif target_id not in wanted:
            put(target_id, target, None)

    if creator_id:
        if is_open:
            perms = {**base, "send_messages": True, **_extras(option.get("member_permissions"))}
        elif option.get("keep_creator_visible"):
            perms = {**base, "send_messages": False}
        else:
            perms = None
        put(creator_id, _member(guild, creator_id), perms)

    if claimer_id and claimer_id != creator_id:
        put(claimer_id, _member(guild, claimer_id), {**base, "send_messages": True, **support_extra})
    return wanted


def opening_overwrites(guild: discord.Guild, option, config, creator, bot_perms: dict) -> dict:
    """The overwrites a new ticket channel is created with."""
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(**bot_perms),
    }
    ticket = {"creator_id": creator.id, "status": "open"}
    for target, overwrite in _wanted_overwrites(guild, ticket, option, config).values():
        if overwrite is not None:
            overwrites[creator if target.id == creator.id else target] = overwrite
    return overwrites


# =============================================================================
# Thread Mode (bleed): the ticket is a private thread, and who's in it takes the place of overwrites
# =============================================================================

# Support members added to a new thread ticket; the rest see it through Manage Threads
THREAD_SUPPORT_LIMIT = 100
THREAD_LIMIT_ERROR = 160006  # Discord: the server has 1,000 active threads


def thread_staff(guild: discord.Guild, option, config) -> list[discord.Member]:
    """Everyone with the option's trainee roles, then up to 100 with its support roles (or the staff role)."""
    support, trainees = ticket_role_ids(option, config)

    def members(role_ids):
        found = {}
        for role_id in role_ids:
            role = guild.get_role(role_id)
            for member in role.members if role else []:
                if not member.bot:
                    found[member.id] = member
        return found

    trainee_members = members(trainees)
    support_members = [m for m_id, m in members(support).items() if m_id not in trainee_members]
    return [*trainee_members.values(), *support_members[:THREAD_SUPPORT_LIMIT]]


async def add_to_thread(thread: discord.Thread, members) -> None:
    for member in members:
        try:
            await thread.add_user(member)
        except discord.HTTPException:
            pass


async def _remove_from_thread(thread: discord.Thread, user_ids) -> None:
    for user_id in user_ids:
        try:
            await thread.remove_user(discord.Object(user_id))
        except discord.HTTPException:
            pass


async def _edit_thread(thread: discord.Thread, reason: str | None = None, **changes) -> None:
    try:
        await thread.edit(**changes, reason=reason)
    except discord.HTTPException:
        log.warning("Couldn't edit ticket thread %s (%s)", thread.id, changes)


async def create_ticket_thread(guild: discord.Guild, option, config, creator, name: str, reason: str):
    """Open a ticket as a private thread in the option's thread channel. Members can't invite others; the
    creator, then the trainee and support roles' members are added. Raises ``ValueError`` (shown to the
    member) when the thread channel is gone, and ``discord.HTTPException`` from Discord."""
    parent = guild.get_channel((option or {}).get("thread_channel_id") or 0)
    if not isinstance(parent, discord.TextChannel):
        raise ValueError("This option's thread channel is gone, so tickets can't open. Ask staff to set a new one.")
    thread = await parent.create_thread(
        name=name[:100],
        type=discord.ChannelType.private_thread,
        invitable=False,
        auto_archive_duration=10080,
        reason=reason,
    )
    await add_to_thread(thread, [creator, *(m for m in thread_staff(guild, option, config) if m.id != creator.id)])
    return thread


async def _sync_thread_members(bot, guild, thread: discord.Thread, ticket, option) -> bool:
    """A thread takes its channel's permissions, so only membership changes: the creator and members added
    with /ticket allow (or trainee grant) are in it while it's open; closing removes the creator (unless
    Keep Creator Visible) and allowed members. Trainees and support stay."""
    access = await bot.guildsdb.get_ticket_access(ticket["id"]) if ticket.get("id") else []
    grants = await bot.guildsdb.get_ticket_trainee_overrides(ticket["id"]) if ticket.get("id") else []
    allowed = [e["target_id"] for e in access if e["target_type"] == "user"]
    granted = [e["target_id"] for e in grants if e["target_type"] == "user"]
    creator_id = ticket.get("creator_id")
    if (ticket.get("status") or "open") == "open":
        ids = dict.fromkeys(i for i in (creator_id, *allowed, *granted) if i)
        await add_to_thread(thread, [_member(guild, user_id) for user_id in ids])
    else:
        gone = [i for i in allowed if i not in granted]
        if creator_id and not (option or {}).get("keep_creator_visible"):
            gone.append(creator_id)
        await _remove_from_thread(thread, gone)
    return True


async def sync_ticket_permissions(
    bot, guild, channel, ticket, option, config, *, previous_option=None, released_id=None, reason=None
) -> bool:
    """Make the channel's overwrites match the ticket's state, in one edit. False when Discord refused.

    A thread ticket has no overwrites: its members follow the ticket's state instead."""
    if isinstance(channel, discord.Thread):
        return await _sync_thread_members(bot, guild, channel, ticket, option)
    config = config or {}
    access = await bot.guildsdb.get_ticket_access(ticket["id"]) if ticket.get("id") else []
    grants = await bot.guildsdb.get_ticket_trainee_overrides(ticket["id"]) if ticket.get("id") else []
    wanted = _wanted_overwrites(guild, ticket, option, config, access, grants)

    current = {target.id: (target, overwrite) for target, overwrite in channel.overwrites.items()}
    result = dict(current)
    # Roles an earlier option (or the staff role) put here, and an unclaimed claimer, go unless still wanted
    stale = {released_id} if released_id else set()
    for opt in (previous_option or {}, option or {}):
        stale.update(opt.get("support_roles") or [])
        stale.update(opt.get("trainee_roles") or [])
    if config.get("staff_role_id"):
        stale.add(config["staff_role_id"])
    for target_id in stale - set(wanted):
        result.pop(target_id, None)
    for target_id, (target, overwrite) in wanted.items():
        if overwrite is None:
            result.pop(target_id, None)
        else:
            result[target_id] = (current.get(target_id, (target,))[0], overwrite)

    if {k: v[1] for k, v in result.items()} == {k: v[1] for k, v in current.items()}:
        return True
    try:
        await channel.edit(overwrites={target: overwrite for target, overwrite in result.values()}, reason=reason)
        return True
    except discord.Forbidden:
        pass  # an overwrite staff added by hand may hold a permission the bot lacks: change only the ones that differ
    except discord.HTTPException:
        log.warning("Couldn't update ticket %s permissions in %s", ticket.get("id"), guild.id)
        return False

    ok = True
    for target_id in set(current) | set(result):
        before = current.get(target_id, (None, None))[1]
        target, after = result[target_id] if target_id in result else (current[target_id][0], None)
        if before == after or not isinstance(target, (discord.abc.User, discord.Role)):
            continue
        try:
            await channel.set_permissions(target, overwrite=after, reason=reason)
        except discord.HTTPException:
            ok = False
    return ok


# =============================================================================
# Messages
# =============================================================================


def _template_context(guild, member, channel, ticket, option, panel, **extra):
    creator = None
    if guild and ticket and ticket.get("creator_id"):
        creator = guild.get_member(ticket["creator_id"])
    ctx = {
        "guild": guild,
        "user": creator or member,
        "author": creator or member,
        "creator": creator or member,
        "channel": channel,
        "ticket": normalize_ticket_for_template(ticket),
        "option": option or {},
        "panel": panel or {},
        "staff": member,
    }
    ctx.update(extra)
    return ctx


def _send_kwargs(kwargs: dict) -> dict:
    return {key: value for key, value in kwargs.items() if value is not None}


def _pings(kwargs: dict, user_id: int) -> bool:
    """Whether the rendered message mentions the user where Discord pings (content or text blocks, not embeds)."""
    view = kwargs.get("view")
    text = json.dumps(view.to_components()) if isinstance(view, discord.ui.LayoutView) else kwargs.get("content") or ""
    return f"<@{user_id}>" in text or f"<@!{user_id}>" in text


def _with_mention(kwargs: dict, mention: str) -> dict:
    """Put a mention above the message."""
    view = kwargs.get("view")
    if isinstance(view, discord.ui.LayoutView):
        top = discord.ui.LayoutView(timeout=None)
        top.add_item(discord.ui.TextDisplay(mention))
        for item in list(view.children):
            view.remove_item(item)
            top.add_item(item)
        return {**kwargs, "view": top}
    content = kwargs.get("content")
    return {**kwargs, "content": f"{mention}\n{content}" if content else mention}


async def post_ticket_message(
    bot, guild, channel, member, ticket, option, panel, kind, *, controls=(), replace_id=None, mention=None, **extra
) -> discord.Message | None:
    """Send one of the option's messages (``MESSAGES``) with ``controls`` under it.

    With ``replace_id`` that message is deleted and this one is sent fresh at the bottom (bleed: the close
    message replaces the greeting). A turned-off message still posts its buttons, alone. ``mention`` (close
    requests) is always pinged, added above the message when it doesn't mention them, and nobody else is.
    Never raises.
    """
    option = option or {}
    template_col, enabled_col, default = MESSAGES[kind]
    enabled = option.get(enabled_col, True) if enabled_col else True
    if not enabled and not controls:
        return None
    context = _template_context(guild, member, channel, ticket, option, panel, **extra)
    text = process_template((option.get(template_col) if template_col else None) or default, **context)
    kwargs, error = render_message(bot, guild, member, channel, text if enabled else "", controls)
    if error:
        log.warning("Ticket %s message in %s: %s", kind, guild.id, error)
        kwargs, _ = render_message(bot, guild, member, channel, process_template(default, **context), controls)
        if kwargs is None:
            return None
    allowed = discord.AllowedMentions(everyone=False, users=True, roles=kind in (option.get("ping_roles") or []))
    if mention is not None:
        allowed.users = [mention]
        if not _pings(kwargs, mention.id):
            kwargs = _with_mention(kwargs, mention.mention)

    try:
        if replace_id:
            try:
                await channel.get_partial_message(replace_id).delete()
            except discord.HTTPException:
                pass
        message = await channel.send(**_send_kwargs(kwargs), allowed_mentions=allowed)
    except discord.HTTPException:
        log.warning("Couldn't send the ticket %s message in %s", kind, guild.id)
        return None
    if controls and kind != "closerequest" and (panel or {}).get("auto_pin_controls", True):
        try:
            await message.pin(reason="Ticket controls")
        except discord.HTTPException:
            pass
    return message


async def _set_controls(bot, ticket, message: discord.Message | None) -> None:
    if message is not None and ticket.get("id"):
        await bot.guildsdb.update_ticket(ticket["id"], controls_message_id=message.id)


def dm_template(option: dict[str, Any], kind: str) -> str | None:
    """bleed's Send DM for greeting, close and reopen: the DM text, or the channel message when it's blank.

    None when no DM goes out. Options saved before the checkbox (NULL) send only a written DM.
    """
    text = option.get(f"{kind}_dm")
    send = option.get(f"{kind}_dm_send")
    if not (bool(text) if send is None else send):
        return None
    return text or option.get(MESSAGES[kind][0]) or MESSAGES[kind][2]


async def send_template_dm(bot, guild, user, template: str | None, context: dict) -> bool:
    """DM the creator one of the option's DM templates (Greeting, Close or Reopen DM). True when delivered."""
    if not template or not user or getattr(user, "bot", False) or isinstance(user, discord.Object):
        return False
    text = process_template(template, **context)
    kwargs, error = render_message(bot, guild, user, context.get("channel"), text)
    if error:
        return False
    try:
        await user.send(**_send_kwargs(kwargs), allowed_mentions=discord.AllowedMentions.none())
        return True
    except discord.HTTPException:
        return False


async def _rename_channel_from_template(channel, template: str, guild, ticket, user: discord.Member, panel=None):
    """Apply a channel naming template (claim/close rename)."""
    if not template:
        return
    new_name = format_channel_name(template, user, ticket.get("case_id", 0), (panel or {}).get("case_padding") or 0)
    try:
        await channel.edit(name=new_name[:100])
    except (discord.Forbidden, discord.HTTPException):
        pass


def _naming_user(guild, ticket, fallback: discord.Member) -> discord.Member:
    """Prefer the ticket creator for user.* naming variables."""
    creator = guild.get_member(ticket["creator_id"]) if ticket.get("creator_id") else None
    return creator or fallback


async def _fresh(bot, ticket: dict) -> dict:
    return await bot.guildsdb.get_ticket(ticket["id"]) or ticket


async def _panel_of(bot, ticket, panel):
    if panel is None and ticket.get("panel_id"):
        panel = await bot.guildsdb.get_ticket_panel(ticket["panel_id"])
    return panel or {}


# =============================================================================
# Actions
# =============================================================================


async def perform_claim(
    bot, guild, channel, member, ticket, option, config, reason: str | None = None, panel=None
) -> tuple[bool, str | None]:
    """Claim a ticket. Returns (ok, error_message)."""
    option = option or {}
    panel = await _panel_of(bot, ticket, panel)
    if not panel.get("claims_enabled", True):
        return False, "Claiming is turned off for this panel."

    flags = await permission_flags(bot, guild, member, ticket, option, config)
    can_claim = _is_staffish(flags)
    if (flags["trainee"] and option.get("trainees_can_claim")) or flags["grant_claim"]:
        can_claim = True
    if not can_claim:
        return False, "You don't have permission to claim tickets."

    existing = ticket.get("claimer_id")
    if existing == member.id:
        return False, "You already claimed this ticket."
    if existing and not flags["admin"]:
        claimer = guild.get_member(existing)
        name = claimer.mention if claimer else f"<@{existing}>"
        # bleed's Allow Claim Takeovers: support roles may take a ticket over from a trainee
        trainee_claimer = claimer is not None and any(
            claimer.get_role(rid) for rid in option.get("trainee_roles") or []
        )
        if not (option.get("allow_claim_takeover") and trainee_claimer and (flags["support"] or flags["staff"])):
            return False, f"This ticket is already claimed by {name}."

    await bot.guildsdb.claim_ticket(ticket["id"], member.id, reason)

    # bleed's claim profiles: the claimer's own category, rename and message, where they set one
    claim_option = option
    if (config or {}).get("profiles_enabled", True):
        profile = await bot.guildsdb.get_ticket_profile(str(guild.id), member.id) or {}
        mine = {
            k: profile[k] for k in ("claim_category_id", "claim_rename_template", "claim_message") if profile.get(k)
        }
        claim_option = {**option, **mine}

    thread = isinstance(channel, discord.Thread)
    claim_cat = guild.get_channel(claim_option.get("claim_category_id") or 0)
    if not thread and isinstance(claim_cat, discord.CategoryChannel) and channel.category_id != claim_cat.id:
        try:
            await channel.edit(category=claim_cat, sync_permissions=False, reason=f"Ticket claimed by {member}")
        except discord.HTTPException:
            pass
    if claim_option.get("claim_rename_template"):
        await _rename_channel_from_template(
            channel, claim_option["claim_rename_template"], guild, ticket, _naming_user(guild, ticket, member), panel
        )

    ticket = await _fresh(bot, ticket)
    if not thread:  # bleed: claiming a thread ticket doesn't change who can see it
        await sync_ticket_permissions(
            bot, guild, channel, ticket, option, config, released_id=existing, reason=f"Ticket claimed by {member}"
        )
    await post_ticket_message(bot, guild, channel, member, ticket, claim_option, panel, "claim")
    await log_ticket_event(bot, guild, channel, ticket, "claimed", actor=member, reason=reason, config=config)
    return True, None


async def perform_unclaim(bot, guild, channel, member, ticket, option, config) -> tuple[bool, str | None]:
    """Release a claim; everyone the option lets see the ticket sees it again."""
    flags = await permission_flags(bot, guild, member, ticket, option, config)

    if not ticket.get("claimer_id"):
        return False, "This ticket is not claimed."
    if not (flags["claimer"] or flags["admin"] or flags["staff"]):
        return False, "Only the claimer or staff can unclaim this ticket."

    released = ticket["claimer_id"]
    await bot.guildsdb.unclaim_ticket(ticket["id"])
    ticket = await _fresh(bot, ticket)
    if not isinstance(channel, discord.Thread):
        await sync_ticket_permissions(
            bot, guild, channel, ticket, option, config, released_id=released, reason=f"Ticket unclaimed by {member}"
        )
    await post_ticket_message(bot, guild, channel, member, ticket, option, None, "unclaim")
    await log_ticket_event(bot, guild, channel, ticket, "unclaimed", actor=member, config=config)
    return True, None


def can_close(flags: dict, option: dict | None) -> bool:
    option = option or {}
    if _is_staffish(flags) or flags["grant_close"]:
        return True
    if flags["creator"] and option.get("creator_can_close", True):
        return True
    return bool(flags["trainee"] and option.get("trainees_can_close"))


async def perform_close(
    bot, guild, channel, member, ticket, option, panel, config, reason: str | None = None
) -> tuple[bool, str | None]:
    """Close a ticket."""
    if ticket.get("status") == "closed":
        return False, "This ticket is already closed."

    flags = await permission_flags(bot, guild, member, ticket, option, config)
    if not can_close(flags, option):
        return False, "You don't have permission to close this ticket."

    return await _apply_close(bot, guild, channel, member, ticket, option, panel, config, reason, auto=False)


async def perform_auto_close(
    bot, guild, channel, ticket, option, panel, config, reason: str | None = None, auto: bool = True, kind="close"
) -> tuple[bool, str | None]:
    """Close a ticket on the bot's behalf (timers, creator left). No permission checks.

    ``auto`` marks it closed automatically (``{ticket.closed_automatically}``, Auto-Delete On Auto-Close);
    ``kind`` "autoclose" posts the Auto-Close message in place of the close message.
    """
    if ticket.get("status") == "closed":
        return False, "This ticket is already closed."

    return await _apply_close(
        bot, guild, channel, guild.me, ticket, option, panel, config, reason, auto=auto, kind=kind
    )


async def _apply_close(
    bot, guild, channel, member, ticket, option, panel, config, reason: str | None, auto: bool, kind="close"
) -> tuple[bool, str | None]:
    """Shared close path used by manual and automatic closes."""
    option = option or {}
    panel = await _panel_of(bot, ticket, panel)
    request_message = ticket.get("close_request_message_id")
    # bleed's Auto-Delete timer starts on close; tickets closed automatically only with Auto-Delete On Auto-Close
    auto_delete_at = None
    after = option.get("auto_delete_after_close")
    if option.get("autodelete_enabled") and after is not None and (not auto or option.get("auto_delete_on_auto_close")):
        auto_delete_at = datetime.now(UTC) + timedelta(seconds=int(after))
    closed = await bot.guildsdb.close_ticket(ticket["id"], member.id, reason, auto=auto, auto_delete_at=auto_delete_at)
    if not closed:
        return False, "Failed to close this ticket in the database. Please try again."

    ticket = await _fresh(bot, ticket)
    thread = isinstance(channel, discord.Thread)
    if thread:
        # bleed: a thread ticket is locked now; its creator and allowed members go once the transcript is saved
        await _edit_thread(channel, locked=True, reason=f"Ticket closed by {member}")
    else:
        await sync_ticket_permissions(bot, guild, channel, ticket, option, config, reason=f"Ticket closed by {member}")

    close_cat = guild.get_channel(option.get("close_category_id") or 0)
    if not thread and isinstance(close_cat, discord.CategoryChannel) and channel.category_id != close_cat.id:
        previous = channel.category_id
        try:
            await channel.edit(category=close_cat, sync_permissions=False, reason=f"Ticket closed by {member}")
            await bot.guildsdb.update_ticket(ticket["id"], reopen_category_id=previous)
        except discord.HTTPException:
            pass

    if option.get("close_rename_template"):
        await _rename_channel_from_template(
            channel, option["close_rename_template"], guild, ticket, _naming_user(guild, ticket, member), panel
        )

    # Closing ends an open close request
    await strip_controls(channel, request_message)
    # bleed: the close message replaces the greeting, unless Keep Greeting posts it underneath
    controls_id = ticket.get("controls_message_id")
    if option.get("keep_greeting"):
        await strip_controls(channel, controls_id)
        controls_id = None
    message = await post_ticket_message(
        bot,
        guild,
        channel,
        member,
        ticket,
        option,
        panel,
        kind,
        controls=closed_controls(option, ticket["id"]),
        replace_id=controls_id,
        reason=reason,
    )
    await _set_controls(bot, ticket, message)
    if auto_delete_at:
        # The option's Auto-Delete message, else the panel's
        texts = {**option, "auto_delete_message": option.get("auto_delete_message") or panel.get("auto_delete_message")}
        await post_ticket_message(bot, guild, channel, member, ticket, texts, panel, "autodelete")

    if dm := dm_template(option, "close"):
        creator = guild.get_member(ticket["creator_id"])
        context = _template_context(guild, member, channel, ticket, option, panel, reason=reason)
        await send_template_dm(bot, guild, creator, dm, context)

    reason_text = (reason or "").strip() or None
    await log_ticket_event(
        bot,
        guild,
        channel,
        ticket,
        "auto_closed" if auto else "closed",
        actor=member,
        reason=reason_text,
        config=config,
        panel=panel,
        with_transcript=True,
        cleanup_messages=False,
    )
    if thread:
        await sync_ticket_permissions(bot, guild, channel, ticket, option, config)
        await _edit_thread(channel, archived=True, reason=f"Ticket closed by {member}")
    return True, None


async def perform_reopen(
    bot, guild, channel, member, ticket, option, panel, config, reason: str | None = None
) -> tuple[bool, str | None]:
    """Reopen a closed ticket: the creator and manual allows are back, and so is the category it was in."""
    option = option or {}
    if ticket.get("status") != "closed":
        return False, "This ticket is not closed."

    flags = await permission_flags(bot, guild, member, ticket, option, config)
    if not (_is_staffish(flags) or flags["claimer"] or flags["creator"]):
        return False, "You don't have permission to reopen this ticket."

    panel = await _panel_of(bot, ticket, panel)
    previous_category = ticket.get("reopen_category_id")
    await bot.guildsdb.reopen_ticket(ticket["id"], member.id, reason)
    ticket = await _fresh(bot, ticket)
    thread = isinstance(channel, discord.Thread)
    if thread:
        await _edit_thread(channel, archived=False, locked=False, reason=f"Ticket reopened by {member}")
    await sync_ticket_permissions(bot, guild, channel, ticket, option, config, reason=f"Ticket reopened by {member}")

    back = guild.get_channel(previous_category or 0)
    if (
        not thread
        and isinstance(back, discord.CategoryChannel)
        and len(back.channels) < 50
        and channel.category_id != back.id
    ):
        try:
            await channel.edit(category=back, sync_permissions=False, reason=f"Ticket reopened by {member}")
        except discord.HTTPException:
            pass
    if previous_category:
        await bot.guildsdb.update_ticket(ticket["id"], reopen_category_id=None)

    if channel.name.startswith("closed-"):
        naming_user = _naming_user(guild, ticket, member)
        new_name = get_ticket_channel_name(panel, option, naming_user, ticket.get("case_id", 0))
        try:
            await channel.edit(name=new_name[:100])
        except discord.HTTPException:
            pass

    await strip_controls(channel, ticket.get("controls_message_id"))
    message = await post_ticket_message(
        bot,
        guild,
        channel,
        member,
        ticket,
        option,
        panel,
        "reopen",
        controls=ticket_controls(option, panel, ticket["id"]),
        reason=reason,
    )
    await _set_controls(bot, ticket, message)

    if dm := dm_template(option, "reopen"):
        creator = guild.get_member(ticket["creator_id"])
        context = _template_context(guild, member, channel, ticket, option, panel, reason=reason)
        await send_template_dm(bot, guild, creator, dm, context)

    reason_text = (reason or "").strip() or None
    await log_ticket_event(
        bot, guild, channel, ticket, "reopened", actor=member, reason=reason_text, config=config, panel=panel
    )
    return True, None


def _manage_permission(channel) -> str:
    """What deleting or renaming the ticket takes: Manage Threads for a thread ticket, else Manage Channels."""
    return "manage_threads" if isinstance(channel, discord.Thread) else "manage_channels"


def can_delete(flags: dict) -> tuple[bool, str | None]:
    if flags["trainee"] and not _is_staffish(flags):
        return False, "Trainees can't delete tickets."
    if not (_is_staffish(flags) or flags["claimer"]):
        return False, "You don't have permission to delete this ticket."
    return True, None


async def _delete_channel_later(channel, delay: float, reason: str) -> None:
    await asyncio.sleep(delay)
    try:
        await channel.delete(reason=reason)
    except discord.HTTPException:
        log.warning("Couldn't delete ticket channel %s", channel.id)


async def perform_delete(
    bot, guild, channel, member, ticket, option, panel, config, reason: str | None = None
) -> tuple[bool, str | None, datetime | None]:
    """Delete a ticket: transcript and log now, the channel after the panel's Delete Delay.

    Returns ``(ok, error, when the channel goes)``. The channel goes a second later at the earliest, so the
    caller's reply lands first.
    """
    flags = await permission_flags(bot, guild, member, ticket, option, config)
    allowed, error = can_delete(flags)
    if not allowed:
        return False, error, None
    needed = _manage_permission(channel)
    if channel is not None and not getattr(channel.permissions_for(guild.me), needed):
        return False, bot_missing(needed, guild=guild, channel=channel, action="delete it"), None

    panel = await _panel_of(bot, ticket, panel)
    delete_at = await _apply_delete(
        bot, guild, channel, member, ticket, panel, config, reason, int(panel.get("delete_delay") or 0)
    )
    return True, None, delete_at


async def perform_auto_delete(bot, guild, channel, ticket, panel, config) -> bool:
    """The Auto-Delete timer ran out: delete the closed ticket now. No permission checks."""
    if channel is None or not getattr(channel.permissions_for(guild.me), _manage_permission(channel)):
        return False
    panel = await _panel_of(bot, ticket, panel)
    await _apply_delete(
        bot, guild, channel, guild.me, ticket, panel, config, "Deleted automatically after close.", 0, "auto_deleted"
    )
    return True


async def _apply_delete(bot, guild, channel, member, ticket, panel, config, reason, delay: int, event="deleted"):
    """Transcript and log now, the channel after ``delay`` seconds (a second at least). Returns when it goes."""
    await log_ticket_event(
        bot,
        guild,
        channel,
        ticket,
        event,
        actor=member,
        reason=reason,
        config=config,
        panel=panel,
        with_transcript=True,
        cleanup_messages=False,
    )
    await bot.guildsdb.delete_ticket(ticket["id"], member.id, reason)
    await bot.guildsdb.delete_ticket_messages(ticket["id"])

    delete_at = datetime.now(UTC) + timedelta(seconds=max(delay, 1))
    if isinstance(channel, discord.Thread) and channel.archived:
        # A closed thread ticket is archived, and an archived thread takes no edits or messages
        await _edit_thread(channel, archived=False, reason=f"Ticket deleted by {member}")
    if channel is not None:
        await strip_controls(channel, ticket.get("controls_message_id"))
        if delay > 0:
            try:
                color = await embeds.getcolor_for_guild(bot, guild.id)
                await channel.send(
                    view=layout_view(
                        discord.ui.TextDisplay(f"This ticket will be deleted <t:{int(delete_at.timestamp())}:R>"),
                        accent=color,
                    ),
                    allowed_mentions=ALLOWED_MENTIONS,
                )
            except discord.HTTPException:
                pass
        task = asyncio.create_task(_delete_channel_later(channel, max(delay, 1), f"Ticket deleted by {member}"))
        _pending_deletes.add(task)
        task.add_done_callback(_pending_deletes.discard)
    return delete_at


async def perform_rename(bot, guild, channel, member, ticket, option, config, new_name: str) -> tuple[bool, str | None]:
    """Rename a ticket channel."""
    flags = await permission_flags(bot, guild, member, ticket, option, config)
    if not (_is_staffish(flags) or flags["claimer"]):
        return False, "You don't have permission to rename this ticket."

    new_name = (new_name or "").strip()
    if not new_name:
        return False, "Please provide a new name."

    old_name = channel.name
    try:
        await channel.edit(name=new_name[:100], reason=f"Ticket renamed by {member}")
    except discord.Forbidden:
        return False, bot_missing(_manage_permission(channel), guild=guild, channel=channel, action="rename")
    except discord.HTTPException:
        return False, "Failed to rename the channel (you may be renaming too fast)."

    await log_ticket_event(
        bot,
        guild,
        channel,
        ticket,
        "renamed",
        actor=member,
        config=config,
        extra={"Before": f"#{old_name}", "After": f"#{new_name[:100]}"},
    )
    return True, None


async def perform_close_request(
    bot, guild, channel, member, ticket, option, panel, config, seconds: int | None = None, reason: str | None = None
) -> tuple[bool, str | None, datetime | None]:
    """bleed's close request: ask the creator if the ticket can be closed, with Close and Keep Open.

    Without ``seconds`` it waits for an answer. A new request replaces the old one. Returns
    ``(ok, error, when it closes)``.
    """
    option = option or {}
    if ticket.get("status") != "open":
        return False, "This ticket is not open.", None
    flags = await permission_flags(bot, guild, member, ticket, option, config)
    if flags["creator"]:
        return False, "You can't send a close request in your own ticket.", None
    if not can_close(flags, option):
        return False, "You don't have permission to close this ticket.", None
    creator = guild.get_member(ticket["creator_id"])
    if creator is None:
        return False, "The ticket's creator isn't in this server anymore.", None

    panel = await _panel_of(bot, ticket, panel)
    closes_at = datetime.now(UTC) + timedelta(seconds=seconds) if seconds else None
    previous = ticket.get("close_request_message_id")
    await bot.guildsdb.set_close_request(ticket["id"], member.id, closes_at, reason)
    ticket = await _fresh(bot, ticket)
    await strip_controls(channel, previous)
    message = await post_ticket_message(
        bot,
        guild,
        channel,
        member,
        ticket,
        option,
        panel,
        "closerequest",
        controls=close_request_controls(option, ticket["id"]),
        mention=creator,
    )
    if message is None:
        await bot.guildsdb.end_close_request(ticket["id"])
        return False, "Couldn't send the close request in that channel.", None
    await bot.guildsdb.update_ticket(ticket["id"], close_request_message_id=message.id)

    await log_ticket_event(
        bot,
        guild,
        channel,
        ticket,
        "close_requested",
        actor=member,
        reason=reason,
        config=config,
        panel=panel,
        extra={"Closes": f"<t:{int(closes_at.timestamp())}:R>" if closes_at else "When the creator answers"},
    )
    return True, None, closes_at


async def _answerable(bot, guild, channel, member, ticket, option, config, message_id: int) -> str | None:
    """Why ``member`` can't answer the close request on ``message_id``, or None."""
    if ticket.get("status") != "open" or ticket.get("close_request_message_id") != message_id:
        await strip_controls(channel, message_id)
        return "This close request has ended."
    flags = await permission_flags(bot, guild, member, ticket, option, config)
    if not (flags["creator"] or can_close(flags, option)):
        return "Only the ticket's creator or its staff can answer this close request."
    return None


async def perform_request_close(
    bot, guild, channel, member, ticket, option, panel, config, message_id: int
) -> tuple[bool, str | None]:
    """Close on a close request: closes with the request's reason, even when Creator Can Close is off."""
    error = await _answerable(bot, guild, channel, member, ticket, option, config, message_id)
    if error:
        return False, error
    return await _apply_close(
        bot, guild, channel, member, ticket, option, panel, config, ticket.get("close_request_reason"), auto=False
    )


async def perform_keep_open(
    bot, guild, channel, member, ticket, option, config, message_id: int
) -> tuple[bool, str | None]:
    """Keep Open on a close request: the request ends and the ticket stays open."""
    error = await _answerable(bot, guild, channel, member, ticket, option, config, message_id)
    if error:
        return False, error
    await bot.guildsdb.end_close_request(ticket["id"])
    await strip_controls(channel, message_id)
    await log_ticket_event(bot, guild, channel, ticket, "kept_open", actor=member, config=config)
    return True, None


async def send_inactivity_notice(bot, guild, channel, ticket, option, panel) -> None:
    """The Inactivity timer ran out: remind the creator, once per quiet spell."""
    await bot.guildsdb.update_ticket(ticket["id"], last_inactivity_notice_at=datetime.now(UTC))
    await post_ticket_message(bot, guild, channel, guild.me, ticket, option, panel, "inactivity")


async def perform_move(
    bot,
    guild,
    channel,
    member,
    ticket,
    old_option,
    new_option,
    panel,
    config,
    reason: str | None = None,
    dragged: bool = False,
) -> tuple[bool, str | None]:
    """Move a ticket to another option: its category, roles and buttons follow; a claim is kept.

    ``dragged``: the channel was dragged into the new option's category (bleed's drag-and-drop moves),
    so it stays in the category it was dragged to.
    """
    if not dragged:
        flags = await permission_flags(bot, guild, member, ticket, old_option, config)
        if not (_is_staffish(flags) or flags["claimer"]):
            return False, "You don't have permission to move this ticket."
    if old_option and old_option.get("id") == new_option["id"]:
        return False, f"This ticket is already a **{new_option['label']}** ticket."
    thread = isinstance(channel, discord.Thread)
    if thread and not thread_move_target(new_option, channel):
        return False, "A thread ticket can only move to another Thread Mode option with the same thread channel."
    archived = thread and channel.archived  # a closed thread ticket: open it up for the move, then archive it again
    if archived:
        await _edit_thread(channel, archived=False, reason=reason or f"Ticket moved by {member}")

    if not await bot.guildsdb.move_ticket(ticket["id"], new_option["id"], reason):
        return False, "Failed to move this ticket."

    new_panel = await bot.guildsdb.get_ticket_panel(new_option["panel_id"]) or panel or {}
    category = guild.get_channel(new_option.get("category_id") or new_panel.get("default_category_id") or 0)
    if thread:
        # bleed: a moved thread ticket is renamed and the new option's staff are added
        naming_user = _naming_user(guild, ticket, member)
        name = get_ticket_channel_name(new_panel, new_option, naming_user, ticket.get("case_id", 0))
        await _edit_thread(channel, name=name[:100], reason=reason or f"Ticket moved by {member}")
        await add_to_thread(channel, thread_staff(guild, new_option, config))
    elif not dragged and isinstance(category, discord.CategoryChannel) and channel.category_id != category.id:
        try:
            await channel.edit(category=category, sync_permissions=False, reason=reason or f"Ticket moved by {member}")
        except discord.HTTPException:
            pass

    ticket = await _fresh(bot, ticket)
    if not thread:
        await sync_ticket_permissions(
            bot,
            guild,
            channel,
            ticket,
            new_option,
            config,
            previous_option=old_option,
            reason=f"Ticket moved by {member}",
        )
    if ticket.get("status") == "closed":
        controls = closed_controls(new_option, ticket["id"])
    else:
        controls = ticket_controls(new_option, new_panel, ticket["id"])
    # bleed: moving replaces the greeting, Keep Greeting or not
    message = await post_ticket_message(
        bot,
        guild,
        channel,
        member,
        ticket,
        new_option,
        new_panel,
        "move",
        controls=controls,
        replace_id=ticket.get("controls_message_id"),
        reason=reason,
    )
    await _set_controls(bot, ticket, message)

    await log_ticket_event(
        bot,
        guild,
        channel,
        ticket,
        "moved",
        actor=member,
        reason=reason,
        config=config,
        panel=new_panel,
        extra={"From": (old_option or {}).get("label") or "N/A", "To": new_option["label"]},
    )
    if archived:
        await _edit_thread(channel, archived=True, reason=reason or f"Ticket moved by {member}")
    return True, None


def thread_move_target(option: dict, channel) -> bool:
    """Whether a ticket in ``channel`` may move to ``option``: a thread ticket only to a Thread Mode option
    with the same thread channel; a channel ticket anywhere (a ticket keeps the mode it opened with)."""
    if not isinstance(channel, discord.Thread):
        return True
    return bool(option.get("thread_mode")) and option.get("thread_channel_id") == channel.parent_id


async def drag_move(bot, guild: discord.Guild, channel: discord.TextChannel) -> bool:
    """bleed's drag-and-drop moves: an open ticket dragged into a category that belongs to exactly one
    other option (its category, or its panel's default or overflow category) moves to that option.

    Anything else (Uncategorized, a shared category, the claim category) changes nothing. True when moved.
    """
    db = bot.guildsdb
    ticket = await db.get_ticket_by_channel(channel.id)
    if not ticket or ticket.get("status") != "open" or channel.category_id is None:
        return False
    option = await db.get_ticket_option(ticket["option_id"]) if ticket.get("option_id") else None
    # The bot's own claim moves aren't drags
    claim_categories = {(option or {}).get("claim_category_id")}
    if ticket.get("claimer_id"):
        profile = await db.get_ticket_profile(str(guild.id), ticket["claimer_id"]) or {}
        claim_categories.add(profile.get("claim_category_id"))
    if channel.category_id in claim_categories:
        return False

    targets = {}
    for panel in await db.get_ticket_panels(str(guild.id)):
        for candidate in await db.get_ticket_options(panel["id"], active_only=True):
            homes = (
                candidate.get("category_id") or panel.get("default_category_id"),
                panel.get("overflow_category_id"),
            )
            if channel.category_id in homes:
                targets[candidate["id"]] = candidate
    if len(targets) != 1 or ticket.get("option_id") in targets:
        return False
    target = next(iter(targets.values()))
    panel = await db.get_ticket_panel(ticket["panel_id"]) if ticket.get("panel_id") else None
    config = await db.get_ticket_config(str(guild.id))
    ok, _ = await perform_move(
        bot,
        guild,
        channel,
        guild.me,
        ticket,
        option,
        target,
        panel,
        config,
        reason=f"Dragged into {channel.category.name}",
        dragged=True,
    )
    return ok
