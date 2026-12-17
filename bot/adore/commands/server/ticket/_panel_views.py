"""
Panel management views and modals for the ticket system.
Manager screens use select menus + buttons only (no embeds).
Forms use discord.py 2.6+ ui.Label and 2.7+ Checkbox.
"""

import re
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import discord
from utils.duration import format_duration, parse_duration

if TYPE_CHECKING:
    from discord.ext.commands import Bot

from ._common import TicketBaseView, not_for_you, view_card
from ._constants import DEFAULT_PANEL_MESSAGE


def panel_description(guild: discord.Guild | None, panel: dict[str, Any]) -> str:
    """bleed's panel list line: "Button panel in #support"."""
    kind = "Button" if panel.get("mode", "button") == "button" else "Dropdown"
    channel = guild.get_channel(panel["channel_id"]) if guild and panel.get("channel_id") else None
    return f"{kind} panel in #{channel.name}"[:100] if channel else f"{kind} panel"


async def _edit_components(interaction: discord.Interaction, view: discord.ui.View):
    """Edit the manager message with components only (no embed)."""
    await interaction.response.edit_message(content=None, embed=None, view=view)


# =============================================================================
# Panel Creation Modal
# =============================================================================


class PanelCreateModal(discord.ui.Modal):
    """Add panel form: name, channel, mode."""

    def __init__(self, bot: "Bot", guild_id: str, callback_view: "PanelManagerView"):
        super().__init__(title="Add Panel")
        self.bot = bot
        self.guild_id = guild_id
        self.callback_view = callback_view

    name = discord.ui.Label(
        text="Panel Name",
        component=discord.ui.TextInput(
            placeholder="Panel name...",
            max_length=100,
            required=True,
        ),
    )

    channel = discord.ui.Label(
        text="Channel",
        description="Where the ticket panel message should be posted",
        component=discord.ui.ChannelSelect(
            channel_types=[discord.ChannelType.text],
            placeholder="Select a Channel...",
            min_values=1,
            max_values=1,
            required=True,
        ),
    )

    mode = discord.ui.Label(
        text="Mode",
        description="How users should open tickets on this panel",
        component=discord.ui.Select(
            placeholder="Select a Mode...",
            options=[
                discord.SelectOption(label="Buttons", value="button", description="One button per option"),
                discord.SelectOption(label="Dropdown", value="dropdown", description="Single select menu"),
            ],
            required=True,
        ),
    )

    async def on_submit(self, interaction: discord.Interaction):
        panel_name = self.name.component.value.strip()
        selected_channel = self.channel.component.values[0] if self.channel.component.values else None
        selected_mode = self.mode.component.values[0] if self.mode.component.values else "button"

        existing = await self.bot.guildsdb.get_ticket_panel_by_name(self.guild_id, panel_name)
        if existing:
            return await interaction.response.send_message(
                view=view_card(interaction, f"A panel named **{panel_name}** already exists", False),
                ephemeral=True,
            )

        panel_id = await self.bot.guildsdb.create_ticket_panel(self.guild_id, panel_name, selected_mode)
        if panel_id is None:
            return await interaction.response.send_message(
                view=view_card(interaction, "Maximum of **15 panels** reached", False),
                ephemeral=True,
            )

        channel_msg = ""
        if selected_channel:
            await self.bot.guildsdb.update_ticket_panel(panel_id, channel_id=selected_channel.id)
            channel_msg = f" in {selected_channel.mention}"

        await interaction.response.send_message(
            view=view_card(interaction, f"Created panel **{panel_name}**{channel_msg}"),
            ephemeral=True,
        )
        await self.callback_view.refresh_message()


# =============================================================================
# Panel Settings Modals
# =============================================================================


class PanelBehaviourModal(discord.ui.Modal):
    """Behavior • {panel name}"""

    def __init__(self, bot: "Bot", panel: dict[str, Any], callback_view: "PanelSettingsView"):
        super().__init__(title=f"Behavior • {panel.get('name', 'panel')}"[:45])
        self.bot = bot
        self.panel = panel
        self.callback_view = callback_view

        self.delete_delay.component.default = format_duration(timedelta(seconds=int(panel.get("delete_delay") or 0)))
        self.max_open.component.default = str(panel.get("maximum_open", 1))
        self.bypass.component.default = bool(panel.get("staff_bypass_limit", False))
        self.autopin.component.default = bool(panel.get("auto_pin_controls", True))
        self.claims.component.default = bool(panel.get("claims_enabled", True))

    delete_delay = discord.ui.Label(
        text="Delete Delay",
        component=discord.ui.TextInput(placeholder="10s", max_length=10, required=False),
    )

    max_open = discord.ui.Label(
        text="Max Open",
        component=discord.ui.TextInput(placeholder="1", max_length=2, required=False),
    )

    autopin = discord.ui.Label(
        text="Autopin",
        description="Automatically pin the ticket control message.",
        component=discord.ui.Checkbox(default=True),
    )

    claims = discord.ui.Label(
        text="Claims",
        description="Allow staff to claim tickets from this panel.",
        component=discord.ui.Checkbox(default=True),
    )

    bypass = discord.ui.Label(
        text="Support Ticket Limit Bypass",
        description="Let configured ticket staff roles bypass this panel's max open ticket limit.",
        component=discord.ui.Checkbox(default=False),
    )

    async def on_submit(self, interaction: discord.Interaction):
        updates = {
            "staff_bypass_limit": self.bypass.component.value,
            "auto_pin_controls": self.autopin.component.value,
            "claims_enabled": self.claims.component.value,
        }

        delay_raw = self.delete_delay.component.value.strip().lower()
        if delay_raw:
            if delay_raw.isdigit() or re.fullmatch(r"0+[smhdw]", delay_raw):
                delay = int(re.sub(r"\D", "", delay_raw))  # plain seconds, or a zero like 0s
            else:
                parsed = parse_duration(delay_raw)
                delay = int(parsed.total_seconds()) if parsed else None
            if delay is None or delay > 3600:
                return await interaction.response.send_message(
                    view=view_card(interaction, "Delete delay must be a duration from **0s** to **1h**", False),
                    ephemeral=True,
                )
            updates["delete_delay"] = delay

        max_raw = self.max_open.component.value.strip()
        if max_raw:
            try:
                max_open = int(max_raw)
            except ValueError:
                return await interaction.response.send_message(
                    view=view_card(interaction, "Maximum open tickets must be a **number**", False),
                    ephemeral=True,
                )
            if max_open < 1 or max_open > 25:
                return await interaction.response.send_message(
                    view=view_card(interaction, "Maximum open tickets must be **1-25**", False),
                    ephemeral=True,
                )
            updates["maximum_open"] = max_open

        await self.bot.guildsdb.update_ticket_panel(self.panel["id"], **updates)
        self.panel = await self.bot.guildsdb.get_ticket_panel(self.panel["id"])
        self.callback_view.panel = self.panel

        await interaction.response.send_message(
            view=view_card(interaction, "Behaviour settings updated"),
            ephemeral=True,
        )


class PanelDisplayModal(discord.ui.Modal):
    """Display • {panel name}"""

    def __init__(self, bot: "Bot", panel: dict[str, Any], callback_view: "PanelSettingsView"):
        super().__init__(title=f"Display • {panel.get('name', 'panel')}"[:45])
        self.bot = bot
        self.panel = panel
        self.callback_view = callback_view

        self.panel_name.component.default = panel.get("name", "")
        self.channel_format.component.default = panel.get("channel_name_format", "case")
        self.padding.component.default = str(panel.get("case_padding", 0))
        self.placeholder.component.default = panel.get("dropdown_placeholder") or ""

        current_mode = panel.get("mode", "button")
        for opt in self.tickets_mode.component.options:
            opt.default = opt.value == current_mode

    panel_name = discord.ui.Label(
        text="Panel Name",
        component=discord.ui.TextInput(
            placeholder="Panel name",
            max_length=100,
            required=True,
        ),
    )

    channel_format = discord.ui.Label(
        text="Default Channel Name Format",
        component=discord.ui.TextInput(
            placeholder="case",
            max_length=100,
            required=False,
        ),
    )

    padding = discord.ui.Label(
        text="Padding",
        component=discord.ui.TextInput(
            placeholder="0",
            max_length=2,
            required=False,
        ),
    )

    tickets_mode = discord.ui.Label(
        text="Tickets Mode",
        description="Choose whether this panel should use buttons or a dropdown.",
        component=discord.ui.Select(
            placeholder="Select mode",
            options=[
                discord.SelectOption(label="Buttons", value="button"),
                discord.SelectOption(label="Dropdowns", value="dropdown"),
            ],
            required=True,
        ),
    )

    placeholder = discord.ui.Label(
        text="Dropdown Placeholder",
        component=discord.ui.TextInput(placeholder="Select a ticket type...", max_length=150, required=False),
    )

    async def on_submit(self, interaction: discord.Interaction):
        updates = {}

        new_name = self.panel_name.component.value.strip()
        if new_name and new_name != self.panel.get("name"):
            existing = await self.bot.guildsdb.get_ticket_panel_by_name(str(interaction.guild.id), new_name)
            if existing and existing["id"] != self.panel["id"]:
                return await interaction.response.send_message(
                    view=view_card(interaction, f"A panel named **{new_name}** already exists", False),
                    ephemeral=True,
                )
            updates["name"] = new_name

        channel_format = self.channel_format.component.value.strip() or "case"
        updates["channel_name_format"] = channel_format

        padding_raw = self.padding.component.value.strip()
        if padding_raw:
            try:
                padding = int(padding_raw)
            except ValueError:
                return await interaction.response.send_message(
                    view=view_card(interaction, "Padding must be a **number**", False),
                    ephemeral=True,
                )
            if padding < 0 or padding > 10:
                return await interaction.response.send_message(
                    view=view_card(interaction, "Padding must be **0-10**", False),
                    ephemeral=True,
                )
            updates["case_padding"] = padding

        updates["dropdown_placeholder"] = self.placeholder.component.value.strip() or None

        selected_mode = self.tickets_mode.component.values[0] if self.tickets_mode.component.values else None
        switched = bool(selected_mode) and selected_mode != self.panel.get("mode", "button")
        if selected_mode:
            updates["mode"] = selected_mode

        await self.bot.guildsdb.update_ticket_panel(self.panel["id"], **updates)
        if switched:
            # bleed keeps saved options for both modes: the other mode's options become the active ones
            await self.bot.guildsdb.swap_ticket_option_modes(self.panel["id"])
        self.panel = await self.bot.guildsdb.get_ticket_panel(self.panel["id"])
        self.callback_view.panel = self.panel
        self.callback_view.rebuild()

        await interaction.response.send_message(
            view=view_card(interaction, "Display settings updated"),
            ephemeral=True,
        )
        if self.callback_view.message:
            await self.callback_view.message.edit(content=None, embed=None, view=self.callback_view)


def _panel_title(text: str, panel: dict[str, Any]) -> str:
    return f"{text} • {panel.get('name', 'panel')}"[:45]


class PanelLogModal(discord.ui.Modal):
    """Edit Log Message • {panel name}: this panel's log channel, Log Message and role pings."""

    def __init__(self, bot: "Bot", panel: dict[str, Any], callback_view: "PanelMessagesView"):
        super().__init__(title=_panel_title("Edit Log Message", panel))
        self.bot = bot
        self.panel = panel
        self.callback_view = callback_view
        if panel.get("log_channel_id"):
            self.channel.component.default_values = [
                discord.SelectDefaultValue(id=panel["log_channel_id"], type=discord.SelectDefaultValueType.channel)
            ]
        self.message.component.default = (panel.get("log_message") or "")[:4000] or None
        self.mentions.component.options[0].default = bool(panel.get("log_ping_roles"))

    channel = discord.ui.Label(
        text="Log Channel",
        description="Where ticket logs go. To use a forum post, type its title to find it.",
        component=discord.ui.ChannelSelect(
            channel_types=[
                discord.ChannelType.text,
                discord.ChannelType.news,
                discord.ChannelType.public_thread,
                discord.ChannelType.news_thread,
            ],
            placeholder="Select a Channel...",
            min_values=0,
            max_values=1,
            required=False,
        ),
    )

    message = discord.ui.Label(
        text="Log Message",
        component=discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=4000, required=False),
    )

    mentions = discord.ui.Label(
        text="Allowed Mentions",
        component=discord.ui.CheckboxGroup(
            options=[discord.CheckboxGroupOption(label="Roles", value="roles")],
            min_values=0,
            max_values=1,
            required=False,
        ),
    )

    async def on_submit(self, interaction: discord.Interaction):
        picked = self.channel.component.values
        await self.bot.guildsdb.update_ticket_panel(
            self.panel["id"],
            log_channel_id=picked[0].id if picked else None,
            log_message=self.message.component.value.strip() or None,
            log_ping_roles=bool(self.mentions.component.values),
        )
        await self.callback_view.saved(interaction, "Log message updated")


class PanelMessageModal(discord.ui.Modal):
    """Edit Panel Message • {panel name}"""

    def __init__(self, bot: "Bot", panel: dict[str, Any], callback_view: "PanelMessagesView"):
        super().__init__(title=_panel_title("Edit Panel Message", panel))
        self.bot = bot
        self.panel = panel
        self.callback_view = callback_view
        self.message.component.default = (panel.get("panel_message") or DEFAULT_PANEL_MESSAGE)[:4000]

    message = discord.ui.Label(
        text="Panel Message",
        component=discord.ui.TextInput(
            placeholder="{embed}$v{title: Create a Ticket}...",
            style=discord.TextStyle.paragraph,
            max_length=4000,
            required=False,
        ),
    )

    async def on_submit(self, interaction: discord.Interaction):
        await self.bot.guildsdb.update_ticket_panel(
            self.panel["id"], panel_message=self.message.component.value.strip() or None
        )
        await self.callback_view.saved(interaction, "Panel message updated")


class PanelAutoDeleteModal(discord.ui.Modal):
    """Edit Auto-Delete Message • {panel name}: for options without their own."""

    def __init__(self, bot: "Bot", panel: dict[str, Any], callback_view: "PanelMessagesView"):
        super().__init__(title=_panel_title("Edit Auto-Delete Message", panel))
        self.bot = bot
        self.panel = panel
        self.callback_view = callback_view
        self.message.component.default = (panel.get("auto_delete_message") or "")[:4000] or None

    message = discord.ui.Label(
        text="Auto-Delete Message",
        description="Sent when a closed ticket's Auto-Delete timer starts, for options without their own",
        component=discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=4000, required=False),
    )

    async def on_submit(self, interaction: discord.Interaction):
        await self.bot.guildsdb.update_ticket_panel(
            self.panel["id"], auto_delete_message=self.message.component.value.strip() or None
        )
        await self.callback_view.saved(interaction, "Auto-Delete message updated")


# value: (label, description, modal)
PANEL_MESSAGE_EDITORS = {
    "log": ("Log", "Edit the transcript log message", PanelLogModal),
    "panel": ("Panel", "Edit the public panel message", PanelMessageModal),
    "autodelete": ("Auto-Delete", "Edit the auto-delete message", PanelAutoDeleteModal),
}


class PanelMessagesView(TicketBaseView):
    """bleed's panel Messages: a "Select a Message Editor..." menu and Back."""

    def __init__(self, bot: "Bot", panel: dict[str, Any], author_id: int, parent_view: "PanelSettingsView"):
        super().__init__(timeout=300)
        self.bot = bot
        self.panel = panel
        self.author_id = author_id
        self.parent_view = parent_view
        self.message: discord.Message | None = None

        menu = discord.ui.Select(
            placeholder="Select a Message Editor...",
            options=[
                discord.SelectOption(label=label, value=value, description=description)
                for value, (label, description, _) in PANEL_MESSAGE_EDITORS.items()
            ],
            row=0,
        )

        async def picked(interaction: discord.Interaction) -> None:
            modal = PANEL_MESSAGE_EDITORS[menu.values[0]][2]
            await interaction.response.send_modal(modal(self.bot, self.panel, self))

        menu.callback = picked
        self.add_item(menu)
        self.add_item(self.back_button)

    async def saved(self, interaction: discord.Interaction, text: str):
        self.panel = await self.bot.guildsdb.get_ticket_panel(self.panel["id"])
        self.parent_view.panel = self.panel
        await interaction.response.send_message(view=view_card(interaction, text), ephemeral=True)

    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary, row=1)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.parent_view.refresh(interaction)


class PanelCategoryModal(discord.ui.Modal):
    """Categories • {panel name}"""

    def __init__(self, bot: "Bot", panel: dict[str, Any], guild: discord.Guild, callback_view: "PanelSettingsView"):
        super().__init__(title=f"Categories • {panel.get('name', 'panel')}"[:45])
        self.bot = bot
        self.panel = panel
        self.guild = guild
        self.callback_view = callback_view

    default_category = discord.ui.Label(
        text="Default Category",
        description="Where new tickets from this panel should be created.",
        component=discord.ui.ChannelSelect(
            channel_types=[discord.ChannelType.category],
            placeholder="Select a default category...",
            min_values=0,
            max_values=1,
            required=False,
        ),
    )

    overflow_category = discord.ui.Label(
        text="Overflow Category",
        description="Fallback category when the default category can't be used.",
        component=discord.ui.ChannelSelect(
            channel_types=[discord.ChannelType.category],
            placeholder="Select a overflow category...",
            min_values=0,
            max_values=1,
            required=False,
        ),
    )

    async def on_submit(self, interaction: discord.Interaction):
        selected_default = self.default_category.component.values[0] if self.default_category.component.values else None
        selected_overflow = (
            self.overflow_category.component.values[0] if self.overflow_category.component.values else None
        )

        await self.bot.guildsdb.update_ticket_panel(
            self.panel["id"],
            default_category_id=selected_default.id if selected_default else None,
            overflow_category_id=selected_overflow.id if selected_overflow else None,
        )
        self.panel = await self.bot.guildsdb.get_ticket_panel(self.panel["id"])
        self.callback_view.panel = self.panel

        parts = []
        parts.append(f"Default: **{selected_default.name}**" if selected_default else "Default: *cleared*")
        parts.append(f"Overflow: **{selected_overflow.name}**" if selected_overflow else "Overflow: *cleared*")

        await interaction.response.send_message(
            view=view_card(interaction, f"Categories updated\n{' | '.join(parts)}"),
            ephemeral=True,
        )


# =============================================================================
# Panel Settings View
# =============================================================================


class PanelSettingsView(TicketBaseView):
    """
    No embed, select shows panel name; buttons:
    Row 0: Behaviour, Categories, Display, Messages (all blue)
    Row 1: Remove (red), Back (grey)
    """

    def __init__(
        self,
        bot: "Bot",
        panel: dict[str, Any],
        guild: discord.Guild,
        author_id: int,
        parent_view: "PanelManagerView",
    ):
        super().__init__(timeout=300)
        self.bot = bot
        self.panel = panel
        self.guild = guild
        self.author_id = author_id
        self.parent_view = parent_view
        self.message: discord.Message | None = None
        self.rebuild()

    def rebuild(self):
        self.clear_items()
        self.add_item(PanelNameSelect(self.panel, self))
        self.add_item(self.behaviour_button)
        self.add_item(self.categories_button)
        self.add_item(self.display_button)
        self.add_item(self.message_button)
        self.add_item(self.remove_button)
        self.add_item(self.back_button)

    async def refresh(self, interaction: discord.Interaction):
        self.panel = await self.bot.guildsdb.get_ticket_panel(self.panel["id"])
        self.rebuild()
        await _edit_components(interaction, self)

    @discord.ui.button(label="Behavior", style=discord.ButtonStyle.primary, row=1)
    async def behaviour_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(PanelBehaviourModal(self.bot, self.panel, self))

    @discord.ui.button(label="Categories", style=discord.ButtonStyle.primary, row=1)
    async def categories_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(PanelCategoryModal(self.bot, self.panel, self.guild, self))

    @discord.ui.button(label="Display", style=discord.ButtonStyle.primary, row=1)
    async def display_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(PanelDisplayModal(self.bot, self.panel, self))

    @discord.ui.button(label="Messages", style=discord.ButtonStyle.primary, row=1)
    async def message_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = PanelMessagesView(self.bot, self.panel, self.author_id, self)
        view.message = self.message
        await _edit_components(interaction, view)

    @discord.ui.button(label="Remove", style=discord.ButtonStyle.danger, row=2)
    async def remove_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = PanelDeleteConfirmView(self.bot, self.panel, self.author_id, self.parent_view)
        view.message = self.message
        await _edit_components(interaction, view)

    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary, row=2)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.parent_view.refresh(interaction)


class PanelNameSelect(discord.ui.Select):
    """Shows the currently selected panel name (informational)."""

    def __init__(self, panel: dict[str, Any], parent_view: PanelSettingsView):
        self.parent_view = parent_view
        super().__init__(
            placeholder=panel.get("name", "Panel"),
            options=[
                discord.SelectOption(
                    label=panel.get("name", "Panel")[:100],
                    value=str(panel["id"]),
                    description=panel_description(parent_view.guild, panel),
                    default=True,
                )
            ],
            disabled=True,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()


class PanelDeleteConfirmView(discord.ui.View):
    """Confirm panel deletion, buttons only."""

    def __init__(self, bot: "Bot", panel: dict[str, Any], author_id: int, parent_view: "PanelManagerView"):
        super().__init__(timeout=60)
        self.bot = bot
        self.panel = panel
        self.author_id = author_id
        self.parent_view = parent_view
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await not_for_you(interaction)
            return False
        return True

    @discord.ui.button(label="Yes, Delete", style=discord.ButtonStyle.danger)
    async def confirm_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.bot.guildsdb.delete_ticket_panel(self.panel["id"])
        await self.parent_view.refresh(interaction)
        await interaction.followup.send(
            view=view_card(interaction, f"Panel **{self.panel['name']}** deleted"),
            ephemeral=True,
        )

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.parent_view.refresh(interaction)


# =============================================================================
# Panel Manager View
# =============================================================================


class PanelSelectMenu(discord.ui.Select):
    """Select a ticket panel..., title = name, description = button/dropdown."""

    def __init__(self, panels: list[dict[str, Any]], parent_view: "PanelManagerView"):
        self.parent_view = parent_view

        options = []
        for panel in panels[:25]:
            options.append(
                discord.SelectOption(
                    label=panel["name"][:100],
                    value=str(panel["id"]),
                    description=panel_description(parent_view.bot.get_guild(int(parent_view.guild_id)), panel),
                )
            )

        if not options:
            options = [
                discord.SelectOption(
                    label="No panels",
                    value="none",
                    description="Create a panel first",
                )
            ]

        super().__init__(
            placeholder="Select a Ticket Panel...",
            options=options,
            disabled=len(panels) == 0,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        if self.values[0] == "none":
            return await interaction.response.defer()

        panel = await self.parent_view.bot.guildsdb.get_ticket_panel(int(self.values[0]))
        if not panel:
            return await interaction.response.send_message(
                view=view_card(interaction, "Panel not found", False),
                ephemeral=True,
            )

        view = PanelSettingsView(
            self.parent_view.bot,
            panel,
            interaction.guild,
            self.parent_view.author_id,
            self.parent_view,
        )
        view.message = self.parent_view.message
        await _edit_components(interaction, view)


class PanelManagerView(TicketBaseView):
    """Main panel manager, select + Add + Done, no embed."""

    def __init__(self, bot: "Bot", guild_id: str, author_id: int, panels: list[dict[str, Any]]):
        super().__init__(timeout=300)
        self.bot = bot
        self.guild_id = guild_id
        self.author_id = author_id
        self.panels = panels
        self.message: discord.Message | None = None
        self.rebuild()

    def rebuild(self):
        self.clear_items()
        self.add_item(PanelSelectMenu(self.panels, self))
        self.add_item(self.add_button)
        self.add_item(self.done_button)

    async def refresh(self, interaction: discord.Interaction):
        self.panels = await self.bot.guildsdb.get_ticket_panels(self.guild_id)
        self.rebuild()
        await _edit_components(interaction, self)

    async def refresh_message(self):
        self.panels = await self.bot.guildsdb.get_ticket_panels(self.guild_id)
        self.rebuild()
        if self.message:
            await self.message.edit(content=None, embed=None, view=self)

    @discord.ui.button(label="Add", style=discord.ButtonStyle.success, row=1)
    async def add_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if len(self.panels) >= 15:
            return await interaction.response.send_message(
                view=view_card(interaction, "Maximum of **15 panels** reached", False),
                ephemeral=True,
            )
        await interaction.response.send_modal(PanelCreateModal(self.bot, self.guild_id, self))

    @discord.ui.button(label="Done", style=discord.ButtonStyle.secondary, row=1)
    async def done_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        for item in self.children:
            item.disabled = True
        await _edit_components(interaction, self)
        self.stop()
