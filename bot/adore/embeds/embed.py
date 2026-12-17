import discord
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, text_card
from utils.setup import color, emote


def sender(ctx):
    """Get the appropriate send method"""
    if isinstance(ctx, discord.Message):
        return ctx.channel.send
    return ctx.send


def _build_embed(description: str, *, accent: int | None = None) -> discord.Embed:
    """A colourless status embed, used only where a reply carries its own buttons (a classic View)."""
    return discord.Embed(description=description)


async def _channel_send(ctx: commands.Context | discord.Message, **kwargs):
    """Last resort: post to the channel, ignoring a dead interaction token."""
    channel = getattr(ctx, "channel", None)
    if channel is None:
        raise RuntimeError("Cannot send a response without a channel")
    return await channel.send(**kwargs)


async def _send_response(
    ctx: commands.Context | discord.Message,
    text: str,
    *,
    message: discord.Message = None,
    content: str = None,
    delete_after: float = None,
    view: discord.ui.View | None = None,
):
    """Deliver a status reply as a colourless Components V2 card (no reply reference, no user mention).

    A reply that brings its own classic View (buttons) stays a colourless embed, since its
    buttons can't move into a layout without breaking their callbacks.
    """
    if isinstance(view, discord.ui.LayoutView) and hasattr(view, "prompt"):
        view.prompt(f"{text}\n-# {content}" if content else text)
    if view is not None and not isinstance(view, discord.ui.LayoutView):
        fields: dict = {"content": content, "embed": _build_embed(text), "view": view}
    else:
        if content:
            text = f"{text}\n-# {content}"
        fields = {"view": view or text_card(text)}

    if message:
        try:
            if "embed" in fields:
                return await message.edit(**fields, allowed_mentions=ALLOWED_MENTIONS)
            return await message.edit(content=None, embed=None, **fields, allowed_mentions=ALLOWED_MENTIONS)
        except (discord.NotFound, discord.HTTPException):
            pass

    kwargs: dict = {**fields, "delete_after": delete_after, "allowed_mentions": ALLOWED_MENTIONS}
    if kwargs.get("content") is None:
        kwargs.pop("content", None)

    interaction = getattr(ctx, "interaction", None) if isinstance(ctx, commands.Context) else None
    send = sender(ctx)

    try:
        return await send(**kwargs)
    except (discord.HTTPException, discord.NotFound):
        # 10062 Unknown interaction: the 3s ACK window closed, so retrying
        # ctx.send hits the same dead token. Follow up if Discord already took a
        # response, otherwise fall back to a plain channel post.
        if interaction is not None:
            try:
                if interaction.response.is_done():
                    # followup.send has no delete_after, so ctx.send handles it.
                    return await ctx.send(**kwargs)
            except (discord.HTTPException, discord.NotFound):
                pass
        return await _channel_send(ctx, **kwargs)


async def getcolor_for_guild(bot, guild_id: int | str | None = None) -> int:
    """Resolve guild accent color without requiring a command context."""
    if guild_id is not None and bot.guildsdb:
        return await bot.guildsdb.getcolor(str(guild_id))
    return color.default


async def getcolor(ctx: commands.Context) -> int:
    """Get the custom color for the guild, or default if not set."""
    guild_id = ctx.guild.id if getattr(ctx, "guild", None) else None
    return await getcolor_for_guild(ctx.bot, guild_id)


# ---------------------------------------------------------------------------
# Status levels
# ---------------------------------------------------------------------------


def _author_mention(ctx: commands.Context | discord.Message | discord.Interaction | None) -> str:
    """Extract author/user mention from a Context, Message, or Interaction."""
    if ctx is None:
        return ""
    author = getattr(ctx, "author", None)
    if author is not None:
        return author.mention
    user = getattr(ctx, "user", None)
    if user is not None:
        return user.mention
    return ""


def _format_description(
    ctx: commands.Context | discord.Message | discord.Interaction | None,
    emoji: str | None,
    description: str,
) -> str:
    """Format description as '{emoji} {description}' (the user is not mentioned)."""
    if not description:
        description = ""

    if emoji and description.startswith(emoji):
        description = description[len(emoji) :].lstrip()

    # Older call sites still start their text with the author's mention.
    mention = _author_mention(ctx)
    if mention and description.startswith(mention):
        description = description[len(mention) :].lstrip(" :")

    return f"{emoji} {description}" if emoji else description


async def default(
    ctx: commands.Context, description: str, message: discord.Message = None, view: discord.ui.View = None
):
    text = _format_description(ctx, None, description)
    return await _send_response(ctx, text, message=message, view=view)


async def success(
    ctx: commands.Context | discord.Message,
    description: str,
    delete_after: float = None,
    message: discord.Message = None,
    view: discord.ui.View = None,
    emoji: str = None,
):
    icon = emoji or emote.approve
    text = _format_description(ctx, icon, description)
    return await _send_response(ctx, text, message=message, delete_after=delete_after, view=view)


approve = success


async def custom(
    ctx: commands.Context | discord.Message,
    emoji: str,
    description: str,
    accent: int = None,
    delete_after: float = None,
    message: discord.Message = None,
    view: discord.ui.View = None,
):
    """Send a status card with a specific emoji (``accent`` is kept for old callers; cards are colourless)."""
    text = _format_description(ctx, emoji, description)
    return await _send_response(ctx, text, message=message, delete_after=delete_after, view=view)


async def deny(
    ctx: commands.Context | discord.Message,
    description: str,
    message: discord.Message = None,
    view: discord.ui.View = None,
):
    text = _format_description(ctx, emote.deny, description)
    return await _send_response(ctx, text, message=message, view=view)


async def warn(
    ctx: commands.Context | discord.Message,
    description: str,
    errorcode: str = None,
    message: discord.Message = None,
    view: discord.ui.View = None,
):
    text = _format_description(ctx, emote.warn, description)
    content = f"`{errorcode}`" if errorcode else None
    return await _send_response(ctx, text, message=message, content=content, view=view)


async def info(
    ctx: commands.Context | discord.Message,
    description: str,
    message: discord.Message = None,
    view: discord.ui.View = None,
):
    text = _format_description(ctx, emote.info, description)
    return await _send_response(ctx, text, message=message, view=view)


async def wait(
    ctx: commands.Context | discord.Message,
    description: str,
    message: discord.Message = None,
    view: discord.ui.View = None,
):
    text = _format_description(ctx, emote.wait, description)
    return await _send_response(ctx, text, message=message, view=view)


async def cooldown(
    ctx: commands.Context | discord.Message,
    description: str,
    message: discord.Message = None,
    view: discord.ui.View = None,
):
    text = _format_description(ctx, emote.cooldown, description)
    return await _send_response(ctx, text, message=message, view=view)


# ---------------------------------------------------------------------------
# Interaction (slash / component / modal) response helpers
# ---------------------------------------------------------------------------

_INTERACTION_LEVELS = {
    "success": (emote.approve, color.success),
    "deny": (emote.deny, color.deny),
    "warn": (emote.warn, color.warn),
    "info": (emote.info, color.info),
    "wait": (emote.wait, color.wait),
    "loading": (emote.wait, color.wait),
    "cooldown": (emote.cooldown, color.cooldown),
    "default": (None, color.default),
}


def interaction_embed(
    interaction=None,
    description=None,
    *,
    level: str = "default",
) -> discord.Embed:
    """Build a standardized response embed for an interaction.

    Mirrors the ctx-based ``success``/``deny``/``warn``/``wait`` helpers so
    slash, component and modal handlers share the exact same styling.

    Accepts both call styles for cross-codebase compatibility:
      * Bloob:  ``interaction_embed(interaction, text, level=...)``
      * Cupi:   ``interaction_embed(text, level=...)``
    When the first positional argument is not a ``discord.Interaction`` it is
    treated as the description text.
    """
    if not isinstance(interaction, discord.Interaction):
        # Cupi-style call: first positional arg is the description text.
        description = interaction if interaction is not None else description
        interaction = None
    emoji, accent = _INTERACTION_LEVELS.get(level, (None, color.default))
    return _build_embed(
        _format_description(interaction, emoji, description if description is not None else ""),
        accent=accent,
    )


def interaction_card(
    interaction=None,
    description=None,
    *,
    level: str = "default",
) -> discord.ui.LayoutView:
    """``interaction_embed`` as a colourless Components V2 card: send it with ``view=``."""
    if not isinstance(interaction, discord.Interaction):
        description = interaction if interaction is not None else description
        interaction = None
    emoji, _ = _INTERACTION_LEVELS.get(level, (None, None))
    return text_card(_format_description(interaction, emoji, description if description is not None else ""))


async def interaction_respond(
    interaction: discord.Interaction,
    description: str,
    *,
    level: str = "default",
    ephemeral: bool = True,
    edit: bool = False,
) -> None:
    """Send (or edit) a standardized response embed for an interaction.

    Automatically routes to ``followup`` once the interaction has already been
    responded to or deferred, and suppresses @mention pings.
    """
    card = interaction_card(interaction, description or "", level=level)
    if edit:
        return await interaction.response.edit_message(
            content=None, embed=None, view=card, allowed_mentions=ALLOWED_MENTIONS
        )
    if interaction.response.is_done():
        return await interaction.followup.send(view=card, ephemeral=ephemeral, allowed_mentions=ALLOWED_MENTIONS)
    return await interaction.response.send_message(view=card, ephemeral=ephemeral, allowed_mentions=ALLOWED_MENTIONS)


async def confirm(
    ctx: commands.Context, action: str, timeout: float = 60.0, *, question: str | None = None
) -> tuple[bool, discord.Message]:
    """
    Show a confirmation prompt with Approve/Decline buttons.
    ``question`` replaces "Are you sure you want to remove every <action>?", e.g. for one item.
    Returns (True, message) if approved, (False, message) if declined or timed out.
    """
    from embeds.views import ConfirmView

    view = ConfirmView(author_id=ctx.author.id, timeout=timeout)
    description = _format_description(
        ctx,
        emote.warn,
        question or f"Are you sure you want to remove **every {action.replace('**', '')}**?",
    )
    message = await _send_response(ctx, description, view=view)

    if not message:
        return False, None

    await view.wait()

    if view.value is not True:
        try:
            await message.delete()
        except discord.NotFound:
            pass
        return False, message

    return True, message


async def list_paginated(
    ctx: commands.Context,
    items: list,
    title: str,
    formatter: callable,
    empty_message: str = "No items found",
    per_page: int = 10,
    entry_noun: tuple[str, str] = ("entry", "entries"),
    separator: str = "\n",
    footer_text: str = None,
):
    """
    Create a paginated list embed with standardized formatting.

    Args:
        ctx: Command context
        items: List of items to display
        title: Title for the embed
        formatter: Function that takes (index, item) and returns formatted string
        empty_message: Message to show when no items exist
        per_page: Items per page (default: 10, maximum enforced)
        entry_noun: (singular, plural) nouns used in the footer count
        separator: String joining each formatted item on a page
        footer_text: Extra text appended to the standard page footer

    Returns:
        Message object with pagination
    """
    if not items:
        return await warn(ctx, empty_message)

    from embeds.views import PagedCard

    # Enforce maximum 10 items per page
    per_page = max(1, min(per_page, 10))
    total = (len(items) + per_page - 1) // per_page
    singular, plural = entry_noun
    count = f"{len(items)} {singular if len(items) == 1 else plural}"

    def render(page: int) -> list[discord.ui.Item]:
        start = page * per_page
        lines = [formatter(idx, item) for idx, item in enumerate(items[start : start + per_page], start=start + 1)]
        children = [discord.ui.TextDisplay(f"**{title}**\n{separator.join(lines)}"[:3800])]
        if total > 1:
            footer = f"-# Page {page + 1}/{total} ({count})"
            if footer_text:
                footer += f" • {footer_text}"
            children.append(discord.ui.TextDisplay(footer))
        elif footer_text:
            children.append(discord.ui.TextDisplay(f"-# {footer_text}"))
        return children

    view = PagedCard(ctx.author.id, total, render)
    view.message = await ctx.send(view=view, allowed_mentions=ALLOWED_MENTIONS)
    return view.message


async def leaderboard(
    ctx: commands.Context,
    items: list,
    title: str,
    formatter: callable,
    empty_message: str = "No entries yet",
    per_page: int = 10,
    entry_noun: tuple[str, str] = ("entry", "entries"),
    footer_text: str | None = None,
):
    """A ranked list as a Components V2 card with snipe's page controls.

    ``formatter(rank, item)`` returns one line. The card is headed
    ``### <leaderboard emote> title`` and footed ``-# 1/15 (150 entries)``.
    """
    from embeds.views import PagedCard

    if not items:
        return await warn(ctx, empty_message)

    per_page = max(1, min(per_page, 10))
    total = (len(items) + per_page - 1) // per_page
    singular, plural = entry_noun
    count = f"{len(items)} {singular if len(items) == 1 else plural}"
    heading = f"### {emote.leaderboard} {title[:200]}"

    def render(page: int) -> list[discord.ui.Item]:
        start = page * per_page
        lines = [formatter(rank, item) for rank, item in enumerate(items[start : start + per_page], start=start + 1)]
        footer = f"-# {page + 1}/{total} ({count})"
        if footer_text:
            footer += f" • {footer_text}"
        return [
            discord.ui.TextDisplay("\n".join([heading, *lines])[:3800]),
            discord.ui.TextDisplay(footer),
        ]

    view = PagedCard(ctx.author.id, total, render)
    view.message = await ctx.send(view=view, allowed_mentions=ALLOWED_MENTIONS)
    return view.message


async def safe_edit(message: discord.Message, **kwargs) -> bool:
    """
    Safely edit a message with error handling for deleted messages.
    Returns True if successful, False if message was not found.
    """
    try:
        await message.edit(**kwargs)
        return True
    except discord.NotFound:
        return False


async def index(ctx: commands.Context, embeds: list[discord.Embed], timeout: float = 120.0):
    """
    Send classic embeds as paged Components V2 cards.
    """
    from embeds.views import PagedCard

    if not embeds:
        return await warn(ctx, "No data to display")

    view = PagedCard(ctx.author.id, len(embeds), lambda i: embed_items(embeds[i]), timeout=timeout)
    view.message = await ctx.send(view=view, allowed_mentions=ALLOWED_MENTIONS)
    return view.message


async def api_error(ctx: commands.Context, service_name: str):
    """
    Send standardized API error message

    Args:
        ctx: Discord context
        service_name: Name of the API service (e.g., "GitHub", "Google", "Genius")
    """
    message = f"The **{service_name} API** is currently down, it's not an **bloob** issue!"
    return await deny(ctx, message)
