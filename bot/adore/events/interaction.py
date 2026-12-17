import logging
from types import SimpleNamespace

import discord
import embeds.embed as embeds
from commands.server.ticket._form_views import parse_field_settings
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from handlers.permission import bot_missing
from services import logs
from utils.honeypot import HONEYPOT_BUTTON_ID
from utils.setup import emote

log = logging.getLogger(__name__)


def _success(interaction: discord.Interaction, message: str) -> discord.ui.LayoutView:
    """Success card for an interaction"""
    return embeds.interaction_card(interaction, message, level="success")


def _error(interaction: discord.Interaction, message: str) -> discord.ui.LayoutView:
    """Error card for an interaction"""
    return embeds.interaction_card(interaction, message, level="deny")


def _warn(interaction: discord.Interaction, message: str) -> discord.ui.LayoutView:
    """Warning card for an interaction"""
    return embeds.interaction_card(interaction, message, level="warn")


FIELD_ALIASES = {
    "short_text": "short",
    "long_text": "long",
    "text": "short",
    "paragraph": "long",
    "check_box": "checkbox",
    "channel": "channel_select",
    "role": "role_select",
    "user": "user_select",
}


class TicketFormModal(discord.ui.Modal):
    """An option's intake form (bleed's field types and settings), shown before the ticket opens."""

    def __init__(self, bot, form: dict, fields: list, option: dict, panel: dict):
        super().__init__(title=form["title"][:45])
        self.bot = bot
        self.form = form
        self.option = option
        self.panel = panel
        self.fields: list[tuple[dict, str, dict, discord.ui.Label]] = []

        for field in fields[:5]:
            kind = (field.get("field_type") or "short").lower().replace(" ", "_")
            kind = FIELD_ALIASES.get(kind, kind)
            required = bool(field.get("required", True))
            settings = parse_field_settings(field)
            placeholder = (settings.get("placeholder") or "")[:150] or None

            if kind in ("short", "long"):
                # Discord refuses the whole pop-up when min > max, so keep both in 0..4000 and min <= max
                most = max(1, min(_int_setting(settings.get("max_length"), 4000), 4000))
                least = _int_setting(settings.get("min_length"), None)
                component = discord.ui.TextInput(
                    style=discord.TextStyle.paragraph if kind == "long" else discord.TextStyle.short,
                    placeholder=placeholder and placeholder[:100],
                    required=required,
                    min_length=None if least is None else max(0, min(least, most)),
                    max_length=most,
                )
            elif kind == "checkbox":
                component = discord.ui.Checkbox(default=False)
            elif kind == "select":
                choices = [o for o in (settings.get("options") or []) if isinstance(o, dict) and o.get("label")]
                if not choices:
                    continue  # a select without options can't be shown
                most = max(1, min(_int_setting(settings.get("max_values"), 1), len(choices)))
                least = min(_int_setting(settings.get("min_values"), 1 if required else 0), most)
                component = discord.ui.Select(
                    placeholder=placeholder,
                    min_values=max(1, least) if required else 0,
                    max_values=most,
                    required=required,
                    options=[
                        discord.SelectOption(
                            label=o["label"][:100], value=o["label"][:100], description=o.get("description")
                        )
                        for o in choices[:25]
                    ],
                )
            elif kind in ("channel_select", "role_select", "user_select"):
                select = {
                    "channel_select": discord.ui.ChannelSelect,
                    "role_select": discord.ui.RoleSelect,
                    "user_select": discord.ui.UserSelect,
                }[kind]
                extra = {}
                if kind == "channel_select":
                    extra["channel_types"] = [
                        discord.ChannelType.text,
                        discord.ChannelType.voice,
                        discord.ChannelType.forum,
                        discord.ChannelType.stage_voice,
                    ]
                component = select(
                    placeholder=placeholder, min_values=1 if required else 0, max_values=1, required=required, **extra
                )
            else:
                continue
            item = discord.ui.Label(
                text=field["label"][:45], description=(settings.get("description") or None), component=component
            )
            self.fields.append((field, kind, settings, item))
            self.add_item(item)

    @staticmethod
    def _answer(kind: str, settings: dict, component) -> tuple[str, str]:
        """(what the answer shows as, its raw value: the text, yes/no, the picked labels or the ID)."""
        if kind in ("short", "long"):
            value = (component.value or "").strip()
            return value, value
        if kind == "checkbox":
            checked = bool(component.value)
            shown = (settings.get("checked_text") or "Yes") if checked else (settings.get("unchecked_text") or "No")
            return shown, "yes" if checked else "no"
        values = list(getattr(component, "values", None) or [])
        if kind == "select":
            return ", ".join(values) or "N/A", ",".join(values)
        if values:
            return values[0].mention, str(values[0].id)
        return "N/A", ""

    async def on_submit(self, interaction: discord.Interaction):
        from datetime import UTC, datetime

        form_data, snapshot = {}, {}
        for field, kind, settings, item in self.fields:
            if kind == "checkbox" and field.get("required", True) and not item.component.value:
                return await interaction.response.send_message(
                    view=_warn(interaction, f"Check **{field['label']}** to open this ticket"), ephemeral=True
                )
            shown, raw = self._answer(kind, settings, item.component)
            form_data[field["field_key"]] = shown
            snapshot[field["field_key"]] = {
                "label": field["label"],
                "type": kind,
                "required": bool(field.get("required", True)),
                "raw": raw,
            }

        # bleed's Filtering Enabled: AutoMod keyword rules check the text answers first
        if self.form.get("filtering_enabled"):
            from services.filter import automod_blocks

            texts = [form_data[f["field_key"]] for f, kind, _, _ in self.fields if kind in ("short", "long")]
            if await automod_blocks(interaction.guild, interaction.user, texts):
                return await interaction.response.send_message(
                    view=_warn(interaction, "Your answers contain something this server's filters block"),
                    ephemeral=True,
                )

        form_meta = {
            "id": self.form.get("id"),
            "name": self.form.get("name"),
            "title": self.form.get("title"),
            "submitted_at": datetime.now(UTC).isoformat(),
            "fields": snapshot,
        }
        await create_ticket(
            self.bot,
            interaction,
            self.option,
            self.panel,
            form_data,
            form_meta=form_meta,
            field_meta=snapshot,
        )


def _int_setting(value, fallback):
    try:
        return int(value) if value is not None else fallback
    except (TypeError, ValueError):
        return fallback


REASON_TITLES = {"claim": "Claim Ticket", "close": "Close Ticket", "reopen": "Reopen Ticket", "delete": "Delete Ticket"}
DONE_TEXT = {
    "claim": "You claimed this ticket",
    "close": "You closed this ticket",
    "reopen": "You reopened this ticket",
}


async def run_ticket_action(bot, interaction: discord.Interaction, action: str, ticket_id: int, reason: str = None):
    """Claim, close, reopen or delete a ticket from its buttons, then answer privately."""
    from commands.server.ticket._actions import perform_claim, perform_close, perform_delete, perform_reopen

    if not interaction.response.is_done():
        await interaction.response.defer(ephemeral=True)
    ticket = await bot.guildsdb.get_ticket(ticket_id)
    if not ticket or ticket.get("status") == "deleted":
        return await interaction.followup.send(view=_warn(interaction, "This ticket no longer exists"), ephemeral=True)

    guild = interaction.guild
    option = await bot.guildsdb.get_ticket_option(ticket["option_id"]) if ticket.get("option_id") else None
    panel = await bot.guildsdb.get_ticket_panel(ticket["panel_id"]) if ticket.get("panel_id") else None
    config = await bot.guildsdb.get_ticket_config(str(guild.id))
    channel = guild.get_channel_or_thread(ticket["channel_id"]) or interaction.channel
    member = interaction.user

    if action == "delete":
        ok, error, delete_at = await perform_delete(bot, guild, channel, member, ticket, option, panel, config, reason)
        text = error or f"Ticket deleted, the channel goes <t:{int(delete_at.timestamp())}:R>"
    elif action == "claim":
        ok, error = await perform_claim(bot, guild, channel, member, ticket, option, config, reason=reason, panel=panel)
    elif action == "reopen":
        ok, error = await perform_reopen(bot, guild, channel, member, ticket, option, panel, config, reason)
    else:
        ok, error = await perform_close(bot, guild, channel, member, ticket, option, panel, config, reason)
    if action != "delete":
        text = error or (DONE_TEXT[action] + (f" - **{reason}**" if reason else ""))
    card = _success(interaction, text) if ok else _error(interaction, text)
    try:
        await interaction.followup.send(view=card, ephemeral=True)
    except discord.HTTPException:
        pass


class TicketReasonModal(discord.ui.Modal):
    """The reason pop-up an option turns on for claim, close, reopen or delete (bleed's Reason Popup)."""

    reason = discord.ui.TextInput(
        label="Reason",
        placeholder="e.g. Issue resolved",
        style=discord.TextStyle.short,
        max_length=200,
        required=False,
    )

    def __init__(self, bot, action: str, ticket_id: int):
        super().__init__(title=REASON_TITLES.get(action, "Ticket Reason"))
        self.bot = bot
        self.action = action
        self.ticket_id = ticket_id

    async def on_submit(self, interaction: discord.Interaction):
        await run_ticket_action(self.bot, interaction, self.action, self.ticket_id, self.reason.value.strip() or None)


class TicketDeleteConfirmView(discord.ui.LayoutView):
    """Private Approve / Decline before the Delete button deletes a ticket without a reason pop-up."""

    def __init__(self, bot, ticket_id: int, author_id: int):
        super().__init__(timeout=60)
        self.bot = bot
        self.ticket_id = ticket_id
        self.author_id = author_id
        self.approve = discord.ui.Button(label="Approve", style=discord.ButtonStyle.green)
        self.decline = discord.ui.Button(label="Decline", style=discord.ButtonStyle.red)
        self.approve.callback = self.on_approve
        self.decline.callback = self.on_decline
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"{emote.warn} Are you sure you want to **delete** this ticket? This cannot be undone."
                ),
                discord.ui.Separator(),
                discord.ui.ActionRow(self.approve, self.decline),
            )
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                view=_error(interaction, "This confirmation is **not** for you"),
                ephemeral=True,
            )
            return False
        return True

    async def on_approve(self, interaction: discord.Interaction):
        self.approve.disabled = self.decline.disabled = True
        await interaction.response.edit_message(view=self)
        self.stop()
        await run_ticket_action(self.bot, interaction, "delete", self.ticket_id)

    async def on_decline(self, interaction: discord.Interaction):
        await interaction.response.edit_message(view=_warn(interaction, "Ticket deletion cancelled"))
        self.stop()


class TicketRenameModal(discord.ui.Modal, title="Rename Ticket"):
    """Modal for renaming a ticket channel."""

    new_name = discord.ui.TextInput(
        label="New Channel Name",
        placeholder="e.g. ticket-billing-issue",
        max_length=100,
        required=True,
    )

    def __init__(self, bot, ticket_id: int, current_name: str = ""):
        super().__init__()
        self.bot = bot
        self.ticket_id = ticket_id
        self.new_name.default = current_name

    async def on_submit(self, interaction: discord.Interaction):
        from commands.server.ticket._actions import perform_rename

        ticket = await self.bot.guildsdb.get_ticket(self.ticket_id)
        if not ticket:
            return await interaction.response.send_message(
                view=_warn(interaction, "This ticket no longer exists"), ephemeral=True
            )

        option = await self.bot.guildsdb.get_ticket_option(ticket["option_id"])
        config = await self.bot.guildsdb.get_ticket_config(str(interaction.guild.id))

        await interaction.response.defer(ephemeral=True)
        ok, error = await perform_rename(
            self.bot,
            interaction.guild,
            interaction.channel,
            interaction.user,
            ticket,
            option,
            config,
            self.new_name.value,
        )
        if not ok:
            return await interaction.followup.send(view=_error(interaction, error), ephemeral=True)
        await interaction.followup.send(
            view=_success(interaction, f"Ticket renamed to **{self.new_name.value.strip()[:100]}**"), ephemeral=True
        )


async def create_ticket(
    bot,
    interaction: discord.Interaction,
    option: dict,
    panel: dict,
    form_data: dict = None,
    form_meta: dict = None,
    field_meta: dict = None,
):
    """Create a ticket channel from an option selection"""
    import traceback

    try:
        guild = interaction.guild
        user = interaction.user

        # Check blacklist
        role_ids = [r.id for r in user.roles] if hasattr(user, "roles") else []
        is_blacklisted = await bot.guildsdb.is_ticket_blacklisted(str(guild.id), user.id, role_ids)
        if is_blacklisted:
            return await interaction.response.send_message(
                view=_error(interaction, "You are blacklisted from creating tickets"), ephemeral=True
            )

        # Check required roles if configured
        required_roles = option.get("required_roles") or []
        if required_roles:
            member_role_ids = {r.id for r in user.roles} if hasattr(user, "roles") else set()
            require_all = option.get("require_all_roles", False)
            if require_all:
                has_access = all(rid in member_role_ids for rid in required_roles)
            else:
                has_access = any(rid in member_role_ids for rid in required_roles)
            if not has_access:
                from commands.server.ticket._constants import DEFAULT_REQUIRE_ROLES_MESSAGE
                from commands.server.ticket._variables import process_template

                custom = option.get("required_roles_message") if option.get("reqroles_enabled") else None
                template = custom or DEFAULT_REQUIRE_ROLES_MESSAGE
                processed = process_template(
                    template,
                    guild=guild,
                    user=user,
                    channel=interaction.channel,
                    ticket={
                        "case_id": 0,
                        "creator_id": user.id,
                        "status": "open",
                    },
                    option=option,
                    panel=panel,
                )
                if processed.strip().startswith(("{embed}", "{container}")):
                    try:

                        class FakeCtx:
                            def __init__(self, guild, author, ch):
                                self.guild = guild
                                self.author = author
                                self.channel = ch

                        fake_ctx = FakeCtx(guild, user, interaction.channel)
                        first, _, content, _ = bot.embedparser.parse(processed, fake_ctx)
                        if isinstance(first, discord.Embed):
                            return await interaction.response.send_message(embed=first, content=content, ephemeral=True)
                    except Exception:
                        log.exception("create_ticket failed")

                role_names = (
                    ", ".join(f"**{r.name}**" for r in (guild.get_role(rid) for rid in required_roles) if r)
                    or "the required role(s)"
                )
                joiner = "all of" if require_all else "one of"
                deny_text = (
                    processed
                    if custom and not custom.strip().startswith("{embed}")
                    else (f"You need {joiner} {role_names} to use this option")
                )
                return await interaction.response.send_message(view=_warn(interaction, deny_text), ephemeral=True)

        # Check user's open ticket count for this panel (bleed's Support Ticket Limit Bypass lets staff past it)
        config = await bot.guildsdb.get_ticket_config(str(guild.id)) or {}
        max_tickets = panel.get("maximum_open", 1)
        user_tickets = await bot.guildsdb.get_user_open_tickets(str(guild.id), str(user.id), panel["id"])
        staff_role_id = config.get("staff_role_id")
        bypass = bool(panel.get("staff_bypass_limit") and staff_role_id and user.get_role(staff_role_id))

        if len(user_tickets) >= max_tickets and not bypass:
            return await interaction.response.send_message(
                view=_warn(
                    interaction,
                    f"You already have **{len(user_tickets)}** open ticket(s) from this panel. Maximum is **{max_tickets}**",
                ),
                ephemeral=True,
            )

        # Defer as channel creation takes time
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)

        # Get next case ID (guild-wide - unique per server, not per panel)
        case_id = await bot.guildsdb.increment_guild_ticket_case_id(str(guild.id))

        # Determine category: option override → panel default → panel overflow.
        # Discord hard-caps a category at 50 channels, so skip any that are full.
        candidate_categories = []
        for cat_id in (
            option.get("category_id"),
            panel.get("default_category_id"),
            panel.get("overflow_category_id"),
        ):
            if not cat_id:
                continue
            cat = guild.get_channel(cat_id)
            if isinstance(cat, discord.CategoryChannel) and cat not in candidate_categories:
                candidate_categories.append(cat)

        category = next((c for c in candidate_categories if len(c.channels) < 50), None)

        # Fall back to creating the ticket outside any category rather than failing
        # outright when every configured category is full (or the cache is stale).
        attempt_categories = [category] if category is not None else []
        attempt_categories.append(None)

        # Build channel name
        from commands.server.ticket._common import get_ticket_channel_name

        channel_name = get_ticket_channel_name(panel, option, user, case_id)

        reason = f"Ticket created by {user} (Case #{case_id})"
        if option.get("thread_mode"):
            # bleed's Thread Mode: a private thread in the option's thread channel
            from commands.server.ticket._actions import THREAD_LIMIT_ERROR, create_ticket_thread

            parent = guild.get_channel(option.get("thread_channel_id") or 0)
            problem = None
            try:
                ticket_channel = await create_ticket_thread(guild, option, config, user, channel_name, reason)
            except ValueError as e:
                problem = str(e)
            except discord.Forbidden:
                problem = bot_missing(
                    "create_private_threads",
                    "send_messages_in_threads",
                    "manage_threads",
                    guild=guild,
                    channel=parent,
                    action="open ticket threads",
                )
            except discord.HTTPException as e:
                if e.code != THREAD_LIMIT_ERROR:
                    raise
                problem = "This server has 1,000 active threads, the most Discord allows, so new tickets can't open"
            if problem:
                return await interaction.followup.send(view=_error(interaction, problem), ephemeral=True)
        else:
            # Build permissions
            bot_perms = {
                "view_channel": True,
                "send_messages": True,
                "read_message_history": True,
                "manage_channels": True,
                "manage_permissions": True,
                "attach_files": True,
                "embed_links": True,
            }
            if guild.me.guild_permissions.mention_everyone:
                bot_perms["mention_everyone"] = True

            from commands.server.ticket._actions import opening_overwrites

            overwrites = opening_overwrites(guild, option, config, user, bot_perms)

            # Create channel (retrying without a category if the category is full)
            ticket_channel = None
            for attempt_category in attempt_categories:
                try:
                    ticket_channel = await guild.create_text_channel(
                        name=channel_name,
                        category=attempt_category,
                        overwrites=overwrites,
                        reason=reason,
                    )
                    break
                except discord.HTTPException as e:
                    category_full = e.code == 50035 and "parent_id" in str(e)
                    if category_full and attempt_category is not None:
                        print(
                            f"Ticket category {attempt_category.id} is full in guild {guild.id} - "
                            "creating the ticket outside of it"
                        )
                        continue
                    raise

        # Save ticket to database
        try:
            ticket_id = await bot.guildsdb.create_ticket(
                str(guild.id), panel["id"], option["id"], case_id, ticket_channel.id, user.id, form_data, form_meta
            )
            if not ticket_id:
                raise RuntimeError("Failed to save ticket to database")
        except Exception:
            try:
                await ticket_channel.delete(reason="Ticket create failed - cleaning up channel")
            except Exception:
                log.exception("create_ticket failed")
            raise

        # Send greeting + form summary (isolated so a template error doesn't lose the ticket)
        try:
            await send_greeting(
                bot,
                ticket_channel,
                user,
                option,
                panel,
                case_id,
                form_data,
                ticket_id,
                form_meta=form_meta,
                field_meta=field_meta,
                config=config,
            )
        except Exception as greet_err:
            print(f"Error sending ticket greeting: {greet_err}")
            traceback.print_exc()
            try:
                await ticket_channel.send(f"Ticket opened by {user.mention} (Case #{case_id}).")
            except Exception:
                log.exception("create_ticket failed")

        # The option's Greeting DM (Send DM; a blank DM reuses the greeting)
        from commands.server.ticket._actions import dm_template

        if greeting_dm := dm_template(option, "greeting"):
            try:
                from commands.server.ticket._actions import _template_context, send_template_dm

                ticket = await bot.guildsdb.get_ticket(ticket_id) or {"id": ticket_id, "case_id": case_id}
                context = _template_context(
                    guild, user, ticket_channel, ticket, option, panel, form_data=form_data or {}
                )
                await send_template_dm(bot, guild, user, greeting_dm, context)
            except Exception:
                log.exception("create_ticket failed")

        # Mirror the open into the ticket log channel
        try:
            from commands.server.ticket._logging import log_ticket_event

            await log_ticket_event(
                bot,
                guild,
                ticket_channel,
                {
                    "id": ticket_id,
                    "case_id": case_id,
                    "creator_id": user.id,
                    "panel_id": panel["id"],
                },
                "created",
                actor=user,
                config=config,
                panel=panel,
                extra={"Option": option.get("label") or "N/A", "Panel": panel.get("name") or "N/A"},
            )
        except Exception:
            log.exception("create_ticket failed")

        await interaction.followup.send(
            view=_success(
                interaction,
                f"Your ticket is **successfully created** [`here`]({ticket_channel.jump_url})",
            ),
            ephemeral=True,
        )

    except discord.Forbidden:
        try:
            await interaction.followup.send(
                view=_error(
                    interaction,
                    bot_missing(
                        "manage_channels",
                        guild=interaction.guild,
                        channel=interaction.channel,
                        action="create ticket channels",
                    ),
                ),
                ephemeral=True,
            )
        except Exception:
            log.exception("create_ticket failed")
    except Exception as e:
        print(f"Error creating ticket: {e}")
        traceback.print_exc()
        try:
            if interaction.response.is_done():
                await interaction.followup.send(
                    view=_error(interaction, "An error occurred while creating your ticket"), ephemeral=True
                )
            else:
                await interaction.response.send_message(
                    view=_error(interaction, "An error occurred while creating your ticket"), ephemeral=True
                )
        except Exception:
            log.exception("create_ticket failed")


async def send_greeting(
    bot,
    channel: discord.TextChannel,
    user: discord.Member,
    option: dict,
    panel: dict,
    case_id: int,
    form_data: dict = None,
    ticket_id: int = None,
    form_meta: dict = None,
    field_meta: dict = None,
    config: dict = None,
):
    """Send the greeting message in a new ticket, with the control panel attached."""
    from commands.server.ticket._actions import post_ticket_message, ticket_controls

    guild = channel.guild

    # bleed posts no ping line above the greeting: mentions in the greeting itself ping
    ticket = (await bot.guildsdb.get_ticket(ticket_id) if ticket_id else None) or {
        "id": ticket_id,
        "case_id": case_id,
        "creator_id": user.id,
        "channel_id": channel.id,
        "status": "open",
    }
    message = await post_ticket_message(
        bot,
        guild,
        channel,
        user,
        ticket,
        option,
        panel,
        "greeting",
        controls=ticket_controls(option, panel, ticket_id) if ticket_id else [],
        form_data=form_data or {},
        form_meta=form_meta or {},
    )
    if message is not None and ticket_id:
        await bot.guildsdb.update_ticket(ticket_id, controls_message_id=message.id)

    if form_data:
        embed_color = await embeds.getcolor_for_guild(bot, guild.id)
        await send_form_summary(
            channel,
            form_data,
            embed_color,
            field_meta=field_meta,
            form_meta=form_meta,
            author=user,
            bot=bot,
        )


async def send_form_summary(
    channel: discord.TextChannel,
    form_data: dict,
    embed_color: int,
    field_meta: dict = None,
    form_meta: dict = None,
    author: discord.abc.User = None,
    bot=None,
):
    """Send a summary of form responses using the container template style."""
    if not form_data:
        return

    field_meta = field_meta or {}
    form_meta = form_meta or {}
    form_name = form_meta.get("name") or form_meta.get("title") or "Ticket"
    author_name = "Unknown"
    author_id = 0
    author_avatar = ""
    if author is not None:
        author_name = getattr(author, "name", None) or "Unknown"
        author_id = getattr(author, "id", 0) or 0
        if hasattr(author, "display_avatar") and author.display_avatar:
            author_avatar = str(author.display_avatar.url)
        elif hasattr(author, "avatar") and author.avatar:
            author_avatar = str(author.avatar.url)

    # Escape braces so user answers can't break the template parser
    def _clean(text: str) -> str:
        return str(text).replace("{", "(").replace("}", ")").replace("$v", "").strip()

    parts = ["{container}"]
    header = f"**{_clean(form_name)} ticket**\n# {_clean(author_name)}'s form"
    if author_avatar:
        parts.append(f"$v{{section: {header} && {author_avatar}}}")
    else:
        parts.append(f"$v{{section: {header}}}")

    parts.append("$v{separator:large}")

    field_parts = []
    for key, value in form_data.items():
        meta = field_meta.get(key) or {}
        label = _clean(meta.get("label") or key.replace("_", " ").title()) or "Field"
        answer = _clean(value if value is not None else "") or "No response"
        if len(answer) > 1000:
            answer = answer[:997] + "..."
        field_parts.append(f"$v{{text: -# **{label}**\n{answer}}}")

    parts.append("$v{separator}".join(field_parts))

    template = "".join(parts)

    parser = getattr(bot, "embedparser", None) if bot is not None else None
    if parser is None:
        # Fallback plain embed if parser is unavailable
        embed = discord.Embed(title=f"{form_name} form response", color=embed_color)
        if author is not None:
            embed.set_author(name=author_name)
        for key, value in form_data.items():
            meta = field_meta.get(key) or {}
            name = (meta.get("label") or key.replace("_", " ").title())[:256]
            text = str(value) if value is not None else ""
            embed.add_field(
                name=name or "Field",
                value=f"> {text[:1020]}" if text else "> *No response*",
                inline=False,
            )
        embed.timestamp = discord.utils.utcnow()
        if author_id:
            embed.set_footer(text=f"respond by {author_id}")
        await channel.send(
            view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
            allowed_mentions=ALLOWED_MENTIONS,
        )
        return

    class _FakeCtx:
        def __init__(self):
            self.guild = channel.guild
            self.author = author or channel.guild.me
            self.channel = channel

    fake_ctx = _FakeCtx()
    content = parser.replacevariables(template, fake_ctx)
    first, second, msg_content, _ = parser.parse(content, fake_ctx)
    kwargs = {}
    if isinstance(first, discord.Embed):
        if first.color is None:
            first.color = embed_color
        kwargs["embed"] = first
        if second:
            kwargs["view"] = second
    elif first is not None:
        kwargs["view"] = first
        if second and isinstance(second, discord.Embed):
            if second.color is None:
                second.color = embed_color
            kwargs["embed"] = second

    if msg_content:
        kwargs["content"] = msg_content

    await channel.send(**kwargs)


class OnInteraction(commands.Cog):
    """Handles button interactions for buttonrole, buttonresponder, and tickets"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        if not interaction.user:
            return

        if await self.bot.system.isblacklisteduser(str(interaction.user.id)):
            return

        if interaction.type != discord.InteractionType.component:
            return

        if not interaction.data:
            return

        custom_id = interaction.data.get("custom_id", "")

        # Handle button roles
        if custom_id.startswith("buttonrole_"):
            await self.handle_buttonrole(interaction, custom_id)

        # Handle dropdown roles
        elif custom_id.startswith("dropdownrole_"):
            await self.handle_dropdownrole(interaction, custom_id)

        # Handle button responses
        elif custom_id.startswith("buttonresp_"):
            await self.handle_buttonresponder(interaction, custom_id)

        # Handle ticket panel dropdown selection
        elif custom_id.startswith("ticket_panel_"):
            await self.handle_ticket_panel_dropdown(interaction, custom_id)

        # Handle ticket option button click
        elif custom_id.startswith("ticket_option_"):
            await self.handle_ticket_option_button(interaction, custom_id)

        # Handle honeypot kick-counter button
        elif custom_id == HONEYPOT_BUTTON_ID:
            await interaction.response.send_message("🍯", ephemeral=True)

        # Handle ticket claim
        elif custom_id.startswith("ticket_claim_"):
            await self.handle_ticket_claim(interaction, custom_id)

        # Handle ticket close
        elif custom_id.startswith("ticket_close_"):
            await self.handle_ticket_close(interaction, custom_id)

        # Handle ticket rename
        elif custom_id.startswith("ticket_rename_"):
            await self.handle_ticket_rename(interaction, custom_id)

        # Handle ticket reopen
        elif custom_id.startswith("ticket_reopen_"):
            await self.handle_ticket_reopen(interaction, custom_id)

        # Handle ticket delete
        elif custom_id.startswith("ticket_delete_"):
            await self.handle_ticket_delete(interaction, custom_id)

        # Close request: Close / Keep Open
        elif custom_id.startswith(("ticket_crclose_", "ticket_keepopen_")):
            await self.handle_close_request(interaction, custom_id)

    async def handle_buttonrole(self, interaction: discord.Interaction, custom_id: str):
        """Handle button role interactions - toggle role on user"""
        try:
            # Get all button roles for this guild and find matching one
            buttonroles = await self.bot.guildsdb.get_button_roles(str(interaction.guild.id))

            button_config = next((br for br in buttonroles if br["button_id"] == custom_id), None)
            if not button_config:
                return await interaction.response.send_message(
                    view=_warn(interaction, "This button is no longer configured"), ephemeral=True
                )

            role = interaction.guild.get_role(button_config["role_id"])
            if not role:
                return await interaction.response.send_message(
                    view=_warn(interaction, "The role for this button no longer exists"), ephemeral=True
                )

            member = interaction.user
            if isinstance(member, discord.User):
                member = interaction.guild.get_member(member.id)

            if not member:
                return await interaction.response.send_message(
                    view=_warn(interaction, "Could not find you in this server"), ephemeral=True
                )

            # Toggle role
            if role in member.roles:
                await member.remove_roles(role, reason="Button role")
                await interaction.response.send_message(
                    view=_success(interaction, f"Removed button role for {role.mention}"), ephemeral=True
                )
                await logs.role_change(self.bot, member, "button_role", [role], given=False)
            else:
                if role.managed:
                    return await interaction.response.send_message(
                        view=_warn(interaction, "Managed/integrated roles cannot be assigned via button roles"),
                        ephemeral=True,
                    )
                if not interaction.guild.me or role >= interaction.guild.me.top_role:
                    return await interaction.response.send_message(
                        view=_warn(interaction, "This role is higher than or equal to my top role"), ephemeral=True
                    )
                if self.bot.perms.has_dangerous_perms(role):
                    return await interaction.response.send_message(
                        view=_warn(
                            interaction, "This role has dangerous permissions and cannot be assigned via button roles"
                        ),
                        ephemeral=True,
                    )
                await member.add_roles(role, reason="Button role")
                await interaction.response.send_message(
                    view=_success(interaction, f"Added button role for {role.mention}"), ephemeral=True
                )
                await logs.role_change(self.bot, member, "button_role", [role])

        except discord.Forbidden:
            await interaction.response.send_message(
                view=_error(
                    interaction,
                    bot_missing("manage_roles", guild=interaction.guild, action="manage that role"),
                ),
                ephemeral=True,
            )
        except Exception:
            await interaction.response.send_message(view=_error(interaction, "An error occurred"), ephemeral=True)

    async def handle_dropdownrole(self, interaction: discord.Interaction, custom_id: str):
        """Handle dropdown role interactions - toggle/sync selected roles on user"""
        try:
            message_id_str = custom_id.replace("dropdownrole_", "")
            try:
                message_id = int(message_id_str)
            except ValueError:
                return await interaction.response.send_message(
                    view=_warn(interaction, "Invalid dropdown configuration"), ephemeral=True
                )

            dropdown_roles = await self.bot.guildsdb.get_dropdown_roles(str(interaction.guild.id), message_id)
            if not dropdown_roles:
                return await interaction.response.send_message(
                    view=_warn(interaction, "This dropdown is no longer configured"), ephemeral=True
                )

            member = interaction.user
            if isinstance(member, discord.User):
                member = interaction.guild.get_member(member.id)

            if not member:
                return await interaction.response.send_message(
                    view=_warn(interaction, "Could not find you in this server"), ephemeral=True
                )

            selected_values = set(interaction.data.get("values", []))
            selected_role_ids = set()
            for val in selected_values:
                try:
                    selected_role_ids.add(int(val))
                except ValueError:
                    pass

            available_role_ids = {dr["role_id"] for dr in dropdown_roles}
            member_role_ids = {r.id for r in member.roles}

            # Roles to add: selected roles the member does not currently have
            to_add_ids = [rid for rid in selected_role_ids if rid in available_role_ids and rid not in member_role_ids]
            # Roles to remove: options in this dropdown that the user currently has but were not selected
            to_remove_ids = [
                rid for rid in available_role_ids if rid in member_role_ids and rid not in selected_role_ids
            ]

            roles_to_add = [r for r in [interaction.guild.get_role(rid) for rid in to_add_ids] if r]
            roles_to_remove = [r for r in [interaction.guild.get_role(rid) for rid in to_remove_ids] if r]

            # Filter out any roles that are managed, higher than bot top role, or have dangerous permissions
            safe_roles_to_add = []
            for r in roles_to_add:
                if r.managed:
                    continue
                if not interaction.guild.me or r >= interaction.guild.me.top_role:
                    continue
                if self.bot.perms.has_dangerous_perms(r):
                    continue
                safe_roles_to_add.append(r)
            roles_to_add = safe_roles_to_add

            if not roles_to_add and not roles_to_remove:
                return await interaction.response.send_message(
                    view=_warn(interaction, "No role changes were made"), ephemeral=True
                )

            if roles_to_add:
                await member.add_roles(*roles_to_add, reason="Dropdown role selection")
            if roles_to_remove:
                await member.remove_roles(*roles_to_remove, reason="Dropdown role deselection")

            messages = []
            if roles_to_add:
                messages.append(f"**Added:** {', '.join(r.mention for r in roles_to_add)}")
            if roles_to_remove:
                messages.append(f"**Removed:** {', '.join(r.mention for r in roles_to_remove)}")

            feedback = " • ".join(messages)
            await interaction.response.send_message(view=_success(interaction, feedback), ephemeral=True)
            await logs.role_change(self.bot, member, "dropdown_role", roles_to_add)
            await logs.role_change(self.bot, member, "dropdown_role", roles_to_remove, given=False)
            return

        except discord.Forbidden:
            await interaction.response.send_message(
                view=_error(
                    interaction,
                    bot_missing("manage_roles", guild=interaction.guild, action="manage those roles"),
                ),
                ephemeral=True,
            )
        except Exception as e:
            print(f"[DropdownRole] Error handling interaction: {e}")
            await interaction.response.send_message(
                view=_error(interaction, "An error occurred while updating your roles"), ephemeral=True
            )

    async def handle_buttonresponder(self, interaction: discord.Interaction, custom_id: str):
        """Handle button responder interactions - send response to user"""
        try:
            buttonresponders = await self.bot.guildsdb.get_button_responders(str(interaction.guild.id))

            button_config = next((br for br in buttonresponders if br["button_id"] == custom_id), None)
            if not button_config:
                return await interaction.response.send_message(
                    view=_warn(interaction, "This button is no longer configured"), ephemeral=True
                )

            response = button_config["response"]

            # If it's plain text (not embed/container code), just send it
            if not response.startswith("{embed}") and not response.startswith("{container}"):
                return await interaction.response.send_message(response, ephemeral=True)

            # Try to parse with embed parser
            try:
                # The parser reads ctx.author for {user} variables; an Interaction only has .user.
                ctx = SimpleNamespace(guild=interaction.guild, author=interaction.user, channel=interaction.channel)
                first, second, content, _ = self.bot.embedparser.parse(response, ctx)

                if isinstance(first, discord.ui.LayoutView):
                    await interaction.response.send_message(view=first, ephemeral=True)
                elif isinstance(first, discord.Embed):
                    if second:
                        await interaction.response.send_message(
                            content=content, embed=first, view=second, ephemeral=True
                        )
                    else:
                        await interaction.response.send_message(content=content, embed=first, ephemeral=True)
                else:
                    await interaction.response.send_message(response, ephemeral=True)
            except Exception:
                # Fallback to plain text
                await interaction.response.send_message(response, ephemeral=True)

        except Exception:
            await interaction.response.send_message(view=_error(interaction, "An error occurred"), ephemeral=True)

    async def handle_ticket_panel_dropdown(self, interaction: discord.Interaction, custom_id: str):
        """Handle ticket panel dropdown selection"""
        try:
            # Extract panel ID
            panel_id = int(custom_id.replace("ticket_panel_", ""))

            # Get selected option ID from values
            if not interaction.data.get("values"):
                return

            option_id = int(interaction.data["values"][0])

            # Get panel and option
            panel = await self.bot.guildsdb.get_ticket_panel(panel_id)
            option = await self.bot.guildsdb.get_ticket_option(option_id)

            if not panel or not option:
                return await interaction.response.send_message(
                    view=_warn(interaction, "This ticket panel is no longer configured"), ephemeral=True
                )

            # Check if option has a form
            if option.get("form_id"):
                form = await self.bot.guildsdb.get_ticket_form(option["form_id"])
                if form and form.get("enabled", True):
                    fields = await self.bot.guildsdb.get_form_fields(form["id"])
                    modal = TicketFormModal(self.bot, form, fields, option, panel)
                    if modal.fields:  # a form whose only fields are selects without options has nothing to show
                        return await interaction.response.send_modal(modal)

            # No form, create ticket directly
            await create_ticket(self.bot, interaction, option, panel)

        except Exception as e:
            print(f"Error handling ticket dropdown: {e}")
            try:
                await interaction.response.send_message(view=_error(interaction, "An error occurred"), ephemeral=True)
            except Exception:
                log.exception("handle_ticket_panel_dropdown failed")

    async def handle_ticket_option_button(self, interaction: discord.Interaction, custom_id: str):
        """Handle ticket option button click"""
        try:
            # Extract option ID
            option_id = int(custom_id.replace("ticket_option_", ""))

            # Get option
            option = await self.bot.guildsdb.get_ticket_option(option_id)
            if not option:
                return await interaction.response.send_message(
                    view=_warn(interaction, "This ticket option is no longer available"), ephemeral=True
                )

            # Get panel
            panel = await self.bot.guildsdb.get_ticket_panel(option["panel_id"])
            if not panel:
                return await interaction.response.send_message(
                    view=_warn(interaction, "This ticket panel is no longer configured"), ephemeral=True
                )

            # Check if option has a form
            if option.get("form_id"):
                form = await self.bot.guildsdb.get_ticket_form(option["form_id"])
                if form and form.get("enabled", True):
                    fields = await self.bot.guildsdb.get_form_fields(form["id"])
                    modal = TicketFormModal(self.bot, form, fields, option, panel)
                    if modal.fields:  # a form whose only fields are selects without options has nothing to show
                        return await interaction.response.send_modal(modal)

            # No form, create ticket directly
            await create_ticket(self.bot, interaction, option, panel)

        except Exception as e:
            print(f"Error handling ticket button: {e}")
            try:
                await interaction.response.send_message(view=_error(interaction, "An error occurred"), ephemeral=True)
            except Exception:
                log.exception("handle_ticket_option_button failed")

    async def _ticket_button(self, interaction: discord.Interaction, action: str, custom_id: str):
        """Claim, Close, Reopen or Delete: a reason pop-up when the option asks for one, else straight away.

        Delete without a pop-up still asks to confirm (bleed keeps that step).
        """
        from commands.server.ticket._actions import can_delete, permission_flags

        try:
            ticket_id = int(custom_id.removeprefix(f"ticket_{action}_"))
            ticket = await self.bot.guildsdb.get_ticket(ticket_id)
            if not ticket or ticket.get("status") == "deleted":
                return await interaction.response.send_message(
                    view=_warn(interaction, "This ticket no longer exists"), ephemeral=True
                )
            option = await self.bot.guildsdb.get_ticket_option(ticket["option_id"]) if ticket.get("option_id") else None
            option = option or {}

            if action == "delete":
                config = await self.bot.guildsdb.get_ticket_config(str(interaction.guild.id))
                flags = await permission_flags(self.bot, interaction.guild, interaction.user, ticket, option, config)
                allowed, error = can_delete(flags)
                if not allowed:
                    return await interaction.response.send_message(view=_error(interaction, error), ephemeral=True)

            popup = option.get(f"{action}_reason_popup", action in ("close", "reopen"))
            if popup:
                return await interaction.response.send_modal(TicketReasonModal(self.bot, action, ticket_id))
            if action == "delete":
                return await interaction.response.send_message(
                    view=TicketDeleteConfirmView(self.bot, ticket_id, interaction.user.id),
                    ephemeral=True,
                )
            await run_ticket_action(self.bot, interaction, action, ticket_id)
        except Exception:
            log.exception("ticket %s button failed", action)
            try:
                send = (
                    interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
                )
                await send(view=_error(interaction, f"Something went wrong with that {action}"), ephemeral=True)
            except discord.HTTPException:
                pass

    async def handle_ticket_claim(self, interaction: discord.Interaction, custom_id: str):
        await self._ticket_button(interaction, "claim", custom_id)

    async def handle_ticket_close(self, interaction: discord.Interaction, custom_id: str):
        await self._ticket_button(interaction, "close", custom_id)

    async def handle_ticket_reopen(self, interaction: discord.Interaction, custom_id: str):
        await self._ticket_button(interaction, "reopen", custom_id)

    async def handle_ticket_delete(self, interaction: discord.Interaction, custom_id: str):
        await self._ticket_button(interaction, "delete", custom_id)

    async def handle_close_request(self, interaction: discord.Interaction, custom_id: str):
        """A close request's Close or Keep Open button."""
        from commands.server.ticket._actions import perform_keep_open, perform_request_close

        keep_open = custom_id.startswith("ticket_keepopen_")
        try:
            await interaction.response.defer(ephemeral=True)
            ticket = await self.bot.guildsdb.get_ticket(int(custom_id.rsplit("_", 1)[1]))
            if not ticket or ticket.get("status") == "deleted":
                return await interaction.followup.send(
                    view=_warn(interaction, "This ticket no longer exists"), ephemeral=True
                )
            guild = interaction.guild
            option = await self.bot.guildsdb.get_ticket_option(ticket["option_id"]) if ticket.get("option_id") else None
            config = await self.bot.guildsdb.get_ticket_config(str(guild.id))
            channel = guild.get_channel_or_thread(ticket["channel_id"]) or interaction.channel
            if keep_open:
                ok, error = await perform_keep_open(
                    self.bot, guild, channel, interaction.user, ticket, option, config, interaction.message.id
                )
                text = error or "You kept this ticket open"
            else:
                panel = await self.bot.guildsdb.get_ticket_panel(ticket["panel_id"]) if ticket.get("panel_id") else None
                ok, error = await perform_request_close(
                    self.bot, guild, channel, interaction.user, ticket, option, panel, config, interaction.message.id
                )
                text = error or "You closed this ticket"
            card = _success(interaction, text) if ok else _error(interaction, text)
            await interaction.followup.send(view=card, ephemeral=True)
        except Exception:
            log.exception("close request button failed")
            try:
                await interaction.followup.send(
                    view=_error(interaction, "Something went wrong with that close request"), ephemeral=True
                )
            except discord.HTTPException:
                pass

    async def handle_ticket_rename(self, interaction: discord.Interaction, custom_id: str):
        """Handle ticket rename button - opens a modal"""
        try:
            ticket_id = int(custom_id.replace("ticket_rename_", ""))
            ticket = await self.bot.guildsdb.get_ticket(ticket_id)
            if not ticket:
                return await interaction.response.send_message(
                    view=_warn(interaction, "This ticket no longer exists"), ephemeral=True
                )
            modal = TicketRenameModal(self.bot, ticket_id, interaction.channel.name)
            await interaction.response.send_modal(modal)
        except Exception as e:
            print(f"Error opening rename modal: {e}")


async def setup(bot: commands.Bot):
    await bot.add_cog(OnInteraction(bot))
