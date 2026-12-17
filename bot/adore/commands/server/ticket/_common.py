"""
Common utilities and helper functions for the ticket system.
"""

import logging
import re

import discord
import embeds.embed as embeds
from embeds.views import not_for_you as _shared_not_for_you

from ._emoji_shortcodes import shortcode_to_unicode

log = logging.getLogger(__name__)

# =============================================================================
# Helper Functions for Interactive Views
# =============================================================================


def view_card(interaction: discord.Interaction, message: str, success: bool = True) -> discord.ui.LayoutView:
    """The standard reply card for view responses."""
    return embeds.interaction_card(interaction, message, level="success" if success else "warn")


async def not_for_you(interaction: discord.Interaction, item: str = "menu"):
    """Standard response when interaction check fails."""
    await _shared_not_for_you(interaction, item)


async def ticket_channel(guild: discord.Guild | None, channel_id: int | None):
    """A ticket's channel, or its thread (Thread Mode) even when it's archived and not cached. None when gone."""
    if guild is None or not channel_id:
        return None
    channel = guild.get_channel_or_thread(int(channel_id))
    if channel is not None:
        return channel
    try:
        channel = await guild.fetch_channel(int(channel_id))
    except discord.HTTPException:
        return None
    return channel if isinstance(channel, discord.Thread) else None


# =============================================================================
# Base View Classes
# =============================================================================


class TicketBaseView(discord.ui.View):
    """Only the author can use it; buttons go grey on timeout. Subclasses set author_id and message."""

    author_id: int
    message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await not_for_you(interaction)
            return False
        return True

    async def on_timeout(self):
        if self.message:
            try:
                for item in self.children:
                    item.disabled = True
                await self.message.edit(view=self)
            except Exception:
                log.exception("on_timeout failed")


# =============================================================================
# Utility Functions
# =============================================================================


def normalize_ticket_for_template(ticket: dict | None) -> dict:
    """Pass through ticket rows for template variables.

    Keeps the full DB row so nested ``ticket.*`` variables can resolve, and
    adds convenience aliases used by older templates/channel naming.
    """
    if not ticket:
        return {}
    data = dict(ticket)
    case_id = data.get("case_id", data.get("id"))
    data.setdefault("case_id", case_id)
    # Channel naming templates historically used ticket.id as the public case #.
    data["id"] = case_id
    if ticket.get("id") is not None and ticket.get("case_id") is not None:
        data["internal_id"] = ticket.get("id")
    return data


def resolve_channel_name_template(format_value: str | None) -> str:
    """Resolve a panel/option channel_name_format preset or custom template."""
    from ._constants import NAMING_FORMATS

    if not format_value:
        return NAMING_FORMATS["case"]

    key = format_value.strip().lower()
    if key in NAMING_FORMATS:
        return NAMING_FORMATS[key]
    return format_value


def format_channel_name(template: str, user: discord.Member, ticket_id: int, padding: int = 0) -> str:
    """Format a channel name template with variables; ``padding`` zero-pads the case number (7 -> 0007)."""
    from ._variables import process_template

    result = process_template(
        template,
        user=user,
        ticket={"id": str(ticket_id).zfill(padding or 0)},
    )

    # Clean up the channel name for Discord
    import re

    result = re.sub(r"[^a-z0-9-]", "-", result.lower())
    result = re.sub(r"-+", "-", result)  # Remove consecutive dashes
    result = result.strip("-")[:100]  # Discord channel name limit

    return result or f"ticket-{ticket_id}"


def normalize_option_emoji(emoji_str: str | None) -> str | None:
    """Normalize emoji input for database storage (unicode or custom emoji string)."""
    resolved = resolve_component_emoji(emoji_str)
    if resolved is None:
        return None
    if isinstance(resolved, discord.PartialEmoji):
        return str(resolved)
    return resolved


def resolve_component_emoji(emoji_str: str | None):
    """Return a Discord-safe button/select emoji, or None if invalid."""
    if not emoji_str or not str(emoji_str).strip():
        return None

    emoji_str = str(emoji_str).strip()

    # Convert :money_with_wings: style shortcodes to real unicode
    if re.fullmatch(r":[A-Za-z0-9_+-]+:", emoji_str):
        converted = shortcode_to_unicode(emoji_str)
        if not converted:
            return None
        emoji_str = converted

    custom_match = re.match(r"<a?:([^:>]+):(\d+)>", emoji_str)
    if custom_match:
        return discord.PartialEmoji(
            name=custom_match.group(1),
            id=int(custom_match.group(2)),
            animated=emoji_str.startswith("<a:"),
        )

    try:
        partial = discord.PartialEmoji.from_str(emoji_str)
        if partial.id is not None:
            return partial
        if partial.name and any(ord(ch) > 127 for ch in partial.name):
            return partial.name
        return None
    except ValueError:
        pass

    if any(ord(ch) > 127 for ch in emoji_str) and len(emoji_str) <= 32:
        return emoji_str

    return None


def panel_items(panel: dict, options: list[dict]) -> list[discord.ui.Item]:
    """The ticket buttons (one per option) or the dropdown a panel message carries."""
    if panel.get("mode", "button") == "dropdown":
        select_options = [
            discord.SelectOption(
                label=opt["label"][:100],
                value=str(opt["id"]),
                description=(opt.get("description") or "")[:100] or None,
                emoji=resolve_component_emoji(opt.get("emoji")),
            )
            for opt in options[:25]
            if not opt.get("disabled")
        ]
        if not select_options:
            select_options = [discord.SelectOption(label="No options available", value="none")]
        return [
            discord.ui.Select(
                placeholder=panel.get("dropdown_placeholder") or "Select a ticket type...",
                custom_id=f"ticket_panel_{panel['id']}",
                options=select_options,
                disabled=select_options[0].value == "none",
            )
        ]

    style_map = {
        "primary": discord.ButtonStyle.primary,
        "secondary": discord.ButtonStyle.secondary,
        "success": discord.ButtonStyle.success,
        "danger": discord.ButtonStyle.danger,
    }
    buttons = []
    for opt in options[:25]:
        button_kwargs = {
            "style": style_map.get(opt.get("style", "secondary"), discord.ButtonStyle.secondary),
            "label": (opt.get("label") or "Ticket")[:80],
            "custom_id": f"ticket_option_{opt['id']}",
            "disabled": bool(opt.get("disabled", False)),
        }
        resolved_emoji = resolve_component_emoji(opt.get("emoji"))
        if resolved_emoji:
            button_kwargs["emoji"] = resolved_emoji
        buttons.append(discord.ui.Button(**button_kwargs))
    return buttons


def build_ticket_panel_view(panel: dict, options: list[dict]) -> discord.ui.View:
    """The persistent ticket panel view (buttons or dropdown) for a classic message."""
    return items_view(panel_items(panel, options))


def items_view(items: list[discord.ui.Item]) -> discord.ui.View:
    """A classic message view holding ``items`` (Discord fits 5 buttons a row)."""
    view = discord.ui.View(timeout=None)
    for item in items:
        view.add_item(item)
    return view


# bleed's {controls}, {controls2}, {controls: 1 && side}: where a {container} message's buttons go
_CONTROLS = re.compile(r"(?:\$v)?\{controls(\d*)(?:\s*:\s*(\d+)\s*(?:&&\s*(side))?\s*)?\}", re.IGNORECASE)
_MARK = re.compile(r"\u2063ctl\|(\d*)\|(side)?\u2063")


def _control_rows(items: list) -> list:
    if items and isinstance(items[0], discord.ui.Select):
        return [discord.ui.ActionRow(items[0])]
    return [discord.ui.ActionRow(*items[start : start + 5]) for start in range(0, len(items), 5)]


def _place_controls(parent, items: list, placed: set) -> None:
    """Swap the ``{controls}`` marks in ``parent`` (the view or a container) for the buttons they name."""
    new, changed = [], False
    for child in list(parent.children):
        if isinstance(child, discord.ui.Container):
            _place_controls(child, items, placed)
        mark = _MARK.fullmatch(child.content.strip()) if isinstance(child, discord.ui.TextDisplay) else None
        if not mark:
            new.append(child)
            continue
        changed = True
        number, side = mark.groups()
        if number:
            index = int(number) - 1
            if not 0 <= index < len(items) or index in placed:
                continue
            chosen, placed_now = [items[index]], {index}
        else:
            placed_now = {k for k in range(len(items)) if k not in placed}
            chosen = [items[k] for k in sorted(placed_now)]
        placed |= placed_now
        if not chosen:
            continue
        above = new[-1] if new else None
        if (
            side
            and len(chosen) == 1
            and isinstance(chosen[0], discord.ui.Button)
            and isinstance(above, discord.ui.TextDisplay)
        ):
            # Beside the text block above it
            new[-1] = discord.ui.Section(discord.ui.TextDisplay(above.content), accessory=chosen[0])
        else:
            new.extend(_control_rows(chosen))
    if changed:
        parent.clear_items()
        for child in new:
            parent.add_item(child)


def render_message(bot, guild: discord.Guild, author, channel, text: str, items: list[discord.ui.Item] = ()) -> tuple:
    """A bloob message as ``send``/``edit`` keyword arguments, or ``(None, reason)``.

    ``text`` is plain text, ``{embed}`` or ``{container}`` script like every bloob message; ``items``
    (ticket buttons or a dropdown) go where ``{controls}`` puts them in a ``{container}`` message, the rest
    at the end of its last container.
    """
    from types import SimpleNamespace

    text = (text or "").strip()
    items = list(items)
    ctx = SimpleNamespace(guild=guild, author=author, channel=channel)
    parser = bot.embedparser
    try:
        if text.startswith("{container}"):
            marked = _CONTROLS.sub(
                lambda m: f"$v{{text: \u2063ctl|{m.group(1) or m.group(2) or ''}|{m.group(3) or ''}\u2063}}", text
            )
            view, _, _, _ = parser.parse(marked, ctx)
            placed: set = set()
            _place_controls(view, items, placed)
            rest = [item for k, item in enumerate(items) if k not in placed]
            containers = [child for child in view.children if isinstance(child, discord.ui.Container)]
            target = containers[-1] if containers else view
            for row in _control_rows(rest):
                target.add_item(row)
            return {"content": None, "embed": None, "view": view}, None
        text = _CONTROLS.sub("", text).strip()
        if text.startswith("{embed}"):
            embed, script_view, content, _ = parser.parse(text, ctx)
            if not isinstance(embed, discord.Embed) or not parser.hasembed(embed):
                return None, "The message's embed is empty, give it a title, description or field"
            view = items_view(items)
            for item in (script_view.children if script_view else [])[: 25 - len(view.children)]:
                view.add_item(item)
            return {"content": content or None, "embed": embed, "view": view}, None
        content = parser.replacevariables(text, ctx) if text else ""
        if not content.strip() and not items:
            return None, "The message is empty"
        return {"content": content[:2000] or None, "embed": None, "view": items_view(items)}, None
    except Exception as exc:
        return None, f"Couldn't read the message: {exc}"


def render_panel(bot, guild: discord.Guild, author, channel, panel: dict, options: list[dict]) -> tuple:
    """The panel message as ``channel.send`` keyword arguments, or ``(None, reason)``."""
    from ._constants import DEFAULT_PANEL_MESSAGE

    kwargs, error = render_message(
        bot, guild, author, channel, panel.get("panel_message") or DEFAULT_PANEL_MESSAGE, panel_items(panel, options)
    )
    if error:
        return None, error.replace("The message", "The panel message")
    return {key: value for key, value in kwargs.items() if value is not None}, None


async def send_panel(bot, guild: discord.Guild, author, panel: dict, channel) -> tuple:
    """Post (or post again) a panel's message in ``channel``. Returns ``(message, None)`` or ``(None, reason)``."""
    from handlers.permission import bot_missing

    options = await bot.guildsdb.get_ticket_options(panel["id"], active_only=True)
    if not options:
        return None, f"**{panel['name']}** has no options yet, add one with `/ticket options`"
    kwargs, error = render_panel(bot, guild, author, channel, panel, options)
    if error:
        return None, error

    if panel.get("message_id") and panel.get("channel_id"):
        old_channel = guild.get_channel(panel["channel_id"])
        if old_channel:
            try:
                await old_channel.get_partial_message(panel["message_id"]).delete()
            except discord.HTTPException:
                pass

    try:
        message = await channel.send(**kwargs, allowed_mentions=discord.AllowedMentions(everyone=False, roles=False))
    except discord.Forbidden:
        return None, bot_missing("send_messages", "embed_links", guild=guild, channel=channel, action="post the panel")
    except discord.HTTPException as exc:
        return None, f"Discord refused the panel message: `{exc.text or exc}`"

    await bot.guildsdb.update_ticket_panel(panel["id"], message_id=message.id, channel_id=channel.id)
    return message, None


def get_ticket_channel_name(
    panel: dict,
    option: dict | None,
    user: discord.Member,
    ticket_id: int,
) -> str:
    """Build the channel name for a new ticket from panel/option naming settings."""
    format_value = (option or {}).get("channel_name_format") or (panel or {}).get("channel_name_format", "case")
    template = resolve_channel_name_template(format_value)
    return format_channel_name(template, user, ticket_id, (panel or {}).get("case_padding") or 0)
