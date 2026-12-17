"""
Option management views and modals for the ticket system.
Entry: /ticket options, select a panel, then manage that panel's options.
Manager screens use select menus + buttons only (no embeds).
"""

from typing import TYPE_CHECKING, Any, Optional

import discord

if TYPE_CHECKING:
    from discord.ext.commands import Bot

from ._common import TicketBaseView, normalize_option_emoji, not_for_you, resolve_component_emoji, view_card
from ._constants import MAX_ACTIVE_OPTIONS, MAX_STANDBY_OPTIONS

MODE_NAMES = {"button": "Button", "dropdown": "Dropdown"}


def _emoji_or_none(value: str | None):
    """An option's emoji for a select option, or None when it has none or Discord wouldn't take it."""
    try:
        return resolve_component_emoji(value) if value and value.lower() != "none" else None
    except Exception:
        return None


async def _edit_components(interaction: discord.Interaction, view: discord.ui.View):
    """Edit the manager message with components only (no embed)."""
    await interaction.response.edit_message(content=None, embed=None, view=view)


def option_mode(option: dict[str, Any], panel: dict[str, Any]) -> str:
    """``button`` or ``dropdown``: active options are in the panel's mode, the rest are saved for the other one."""
    mode = (panel or {}).get("mode", "button")
    if option.get("active", True):
        return mode
    return "dropdown" if mode == "button" else "button"


def _full_text(panel: dict[str, Any]) -> str:
    mode = MODE_NAMES.get(panel.get("mode", "button"), "Button").lower()
    return f"This panel already has **{MAX_ACTIVE_OPTIONS} {mode} options**, convert one to make room"


# =============================================================================
# Option Creation Modal
# =============================================================================


class OptionCreateModal(discord.ui.Modal, title="Add Option"):
    """Modal for creating a new ticket option."""

    def __init__(self, bot: "Bot", panel: dict[str, Any], callback_view: "OptionManagerView"):
        super().__init__()
        self.bot = bot
        self.panel = panel
        self.callback_view = callback_view

    label = discord.ui.TextInput(
        label="Label",
        placeholder="e.g., General Support, Bug Report",
        max_length=80,
        required=True,
    )

    emoji = discord.ui.TextInput(
        label="Emoji (optional)",
        placeholder="💸 or :money_with_wings: or <:custom:123>",
        max_length=50,
        required=False,
    )

    async def on_submit(self, interaction: discord.Interaction):
        label = self.label.value.strip()
        emoji = normalize_option_emoji(self.emoji.value.strip() or None)

        option_id = await self.bot.guildsdb.create_ticket_option(
            self.panel["id"],
            str(interaction.guild.id),
            label,
            emoji=emoji,
        )

        if option_id is None:
            return await interaction.response.send_message(
                view=view_card(interaction, _full_text(self.panel), False), ephemeral=True
            )

        await self.callback_view.refresh(interaction)
        await interaction.followup.send(
            view=view_card(interaction, f"Created option **{label}**"),
            ephemeral=True,
        )


# =============================================================================
# Option Style Modal
# =============================================================================


class OptionStyleModal(discord.ui.Modal):
    """
    Button mode: label, emoji, color, disable checkbox.
    Dropdown mode: dropdown label, description, emoji, disable checkbox.
    """

    def __init__(self, bot: "Bot", option: dict[str, Any], panel: dict[str, Any], callback_view: "OptionSettingsView"):
        mode = option_mode(option, panel)
        super().__init__(title=f"Edit Option • {option.get('label') or 'option'}"[:45])
        self.bot = bot
        self.option = option
        self.panel = panel
        self.callback_view = callback_view
        self.is_dropdown = mode == "dropdown"

        self.clear_items()

        if self.is_dropdown:
            self.label_input = discord.ui.Label(
                text="Dropdown Label",
                component=discord.ui.TextInput(
                    placeholder="Text shown in the dropdown",
                    max_length=80,
                    required=True,
                    default=option.get("label", ""),
                ),
            )
            self.description_input = discord.ui.Label(
                text="Dropdown Description",
                component=discord.ui.TextInput(
                    placeholder="Shown under the option in the dropdown",
                    max_length=100,
                    required=False,
                    default=option.get("description") or "",
                ),
            )
            self.emoji_input = discord.ui.Label(
                text="Dropdown Emoji",
                component=discord.ui.TextInput(
                    placeholder="Leave blank for none, or type none to remove",
                    max_length=50,
                    required=False,
                    default=option.get("emoji") or "",
                ),
            )
            self.add_item(self.label_input)
            self.add_item(self.description_input)
            self.add_item(self.emoji_input)
            self.add_item(
                discord.ui.Label(
                    text="Disable Dropdown Option",
                    description="Show this option as disabled in the menu",
                    component=discord.ui.Checkbox(default=bool(option.get("disabled", False))),
                )
            )
            # Keep reference for submit
            self.disable_box = self.children[-1]
        else:
            self.label_input = discord.ui.Label(
                text="Button Label",
                component=discord.ui.TextInput(
                    placeholder="Text shown on the button",
                    max_length=80,
                    required=True,
                    default=option.get("label", ""),
                ),
            )
            self.emoji_input = discord.ui.Label(
                text="Button Emoji",
                component=discord.ui.TextInput(
                    placeholder="Leave blank for none, or type none to remove",
                    max_length=50,
                    required=False,
                    default=option.get("emoji") or "",
                ),
            )
            current_style = option.get("style", "secondary")
            style_options = [
                discord.SelectOption(label="Blurple", value="primary", default=current_style == "primary"),
                discord.SelectOption(label="Gray", value="secondary", default=current_style == "secondary"),
                discord.SelectOption(label="Green", value="success", default=current_style == "success"),
                discord.SelectOption(label="Red", value="danger", default=current_style == "danger"),
            ]
            self.style_input = discord.ui.Label(
                text="Button Color",
                description="Choose the button color.",
                component=discord.ui.Select(
                    placeholder="Select a Color...",
                    options=style_options,
                    required=False,
                ),
            )
            self.add_item(self.label_input)
            self.add_item(self.emoji_input)
            self.add_item(self.style_input)
            self.add_item(
                discord.ui.Label(
                    text="Disable Button Option",
                    description="Show this option as disabled on the panel",
                    component=discord.ui.Checkbox(default=bool(option.get("disabled", False))),
                )
            )
            self.disable_box = self.children[-1]

    async def on_submit(self, interaction: discord.Interaction):
        emoji_raw = self.emoji_input.component.value.strip()
        if emoji_raw.lower() == "none":
            emoji = None
        else:
            emoji = normalize_option_emoji(emoji_raw or None)

        updates = {
            "label": self.label_input.component.value.strip(),
            "emoji": emoji,
            "disabled": self.disable_box.component.value,
        }

        if self.is_dropdown:
            updates["description"] = self.description_input.component.value.strip() or None
        else:
            updates["description"] = None
            updates["style"] = (
                self.style_input.component.values[0] if self.style_input.component.values else "secondary"
            )

        await self.bot.guildsdb.update_ticket_option(self.option["id"], **updates)
        await self.callback_view.refresh(interaction)
        await interaction.followup.send(
            view=view_card(interaction, "Style settings updated"),
            ephemeral=True,
        )


# =============================================================================
# Option Form Selection Modal
# =============================================================================


class OptionFormModal(discord.ui.Modal):
    """bleed's "Option Form • Report": attach a form, or Detach Current Form."""

    def __init__(
        self,
        bot: "Bot",
        option: dict[str, Any],
        guild_id: str,
        forms: list[dict[str, Any]],
        callback_view: "OptionSettingsView",
    ):
        super().__init__(title=f"Option Form • {option.get('label') or 'option'}"[:45])
        self.bot = bot
        self.option = option
        self.guild_id = guild_id
        self.callback_view = callback_view

        current = str(option.get("form_id") or "")
        self.form_select = discord.ui.Label(
            text="Form",
            description="Attach a reusable form to this option.",
            component=discord.ui.Select(
                placeholder="Select a Form...",
                options=[
                    discord.SelectOption(
                        label=form["name"][:100],
                        value=str(form["id"]),
                        description=(form.get("title") or "")[:100] or None,
                        default=str(form["id"]) == current,
                    )
                    for form in forms[:25]
                ],
                required=False,
            ),
        )
        self.detach = discord.ui.Label(
            text="Detach Current Form",
            description="Remove the current form attachment instead of selecting another form.",
            component=discord.ui.Checkbox(default=False),
        )
        self.add_item(self.form_select)
        self.add_item(self.detach)

    async def on_submit(self, interaction: discord.Interaction):
        picked = self.form_select.component.values
        if self.detach.component.value or not picked:
            form_id = None if self.detach.component.value else self.option.get("form_id")
        else:
            form_id = int(picked[0])
        await self.bot.guildsdb.update_ticket_option(self.option["id"], form_id=form_id)
        await self.callback_view.refresh(interaction)
        form = await self.bot.guildsdb.get_ticket_form(form_id) if form_id else None
        text = f"Attached form **{form['name']}**" if form else "No form attached"
        await interaction.followup.send(view=view_card(interaction, text), ephemeral=True)


# =============================================================================
# Option Settings View
# =============================================================================


class OptionSettingsView(TicketBaseView):
    """
    No embed, like bleed's.
    Row 1: Behavior, Form, Messages, Style (blue)
    Row 2: Convert (blue), Remove (red), Move Up, Move Down, Back (grey)
    """

    def __init__(
        self,
        bot: "Bot",
        option: dict[str, Any],
        panel: dict[str, Any],
        guild: discord.Guild,
        author_id: int,
        parent_view: "OptionManagerView",
    ):
        super().__init__(timeout=300)
        self.bot = bot
        self.option = option
        self.panel = panel
        self.guild = guild
        self.author_id = author_id
        self.parent_view = parent_view
        self.message: discord.Message | None = None
        self.rebuild()

    def rebuild(self):
        self.clear_items()
        self.add_item(OptionNameSelect(self.option, self.panel, self))
        self.add_item(self.behaviour_button)
        self.add_item(self.form_button)
        self.add_item(self.message_button)
        self.add_item(self.style_button)
        self.add_item(self.convert_button)
        self.add_item(self.remove_button)
        self.add_item(self.up_button)
        self.add_item(self.down_button)
        self.add_item(self.back_button)

    async def refresh(self, interaction: discord.Interaction):
        self.option = await self.bot.guildsdb.get_ticket_option(self.option["id"])
        if not self.option:
            return await self.parent_view.refresh(interaction)
        self.rebuild()
        await _edit_components(interaction, self)

    @discord.ui.button(label="Behavior", style=discord.ButtonStyle.primary, row=1)
    async def behaviour_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        from ._option_behaviour import OptionBehaviourView

        view = OptionBehaviourView(self.bot, self.option, self.panel, self.guild, self.author_id, self)
        view.message = self.message
        await _edit_components(interaction, view)

    @discord.ui.button(label="Form", style=discord.ButtonStyle.primary, row=1)
    async def form_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        forms = await self.bot.guildsdb.get_ticket_forms(str(self.guild.id))
        if not forms:
            return await interaction.response.send_message(
                view=view_card(interaction, "No forms yet, make one with `/ticket forms`", False),
                ephemeral=True,
            )
        await interaction.response.send_modal(OptionFormModal(self.bot, self.option, str(self.guild.id), forms, self))

    @discord.ui.button(label="Messages", style=discord.ButtonStyle.primary, row=1)
    async def message_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        from ._option_messages import OptionMessagesView

        view = OptionMessagesView(self.bot, self.option, self.panel, self.guild, self.author_id, self)
        view.message = self.message
        await _edit_components(interaction, view)

    @discord.ui.button(label="Style", style=discord.ButtonStyle.primary, row=1)
    async def style_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(OptionStyleModal(self.bot, self.option, self.panel, self))

    @discord.ui.button(label="Convert", style=discord.ButtonStyle.primary, row=2)
    async def convert_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        """bleed's Convert: a button option becomes a dropdown option, or the reverse."""
        options = await self.bot.guildsdb.get_ticket_options(self.panel["id"])
        to_active = not self.option.get("active", True)
        same_side = [o for o in options if bool(o.get("active", True)) == to_active and o["id"] != self.option["id"]]
        limit = MAX_ACTIVE_OPTIONS if to_active else MAX_STANDBY_OPTIONS
        target = "dropdown" if option_mode(self.option, self.panel) == "button" else "button"
        if len(same_side) >= limit:
            return await interaction.response.send_message(
                view=view_card(interaction, f"This panel already has **{limit} {target} options**", False),
                ephemeral=True,
            )
        await self.bot.guildsdb.update_ticket_option(self.option["id"], active=to_active)
        await self.refresh(interaction)
        shown = "it's on the panel now" if to_active else "it shows when the panel is in that mode"
        await interaction.followup.send(
            view=view_card(interaction, f"**{self.option['label']}** is a {target} option, {shown}"),
            ephemeral=True,
        )

    @discord.ui.button(label="Remove", style=discord.ButtonStyle.danger, row=2)
    async def remove_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.bot.guildsdb.delete_ticket_option(self.option["id"])
        await interaction.response.send_message(
            view=view_card(interaction, f"Option **{self.option['label']}** deleted"),
            ephemeral=True,
        )
        self.parent_view.message = self.message
        await self.parent_view.refresh_message()

    async def _move(self, interaction: discord.Interaction, step: int):
        """bleed's Move Up / Move Down: swap with the neighbour in the same mode, then number them in order."""
        options = await self.bot.guildsdb.get_ticket_options(self.panel["id"])
        active = bool(self.option.get("active", True))
        side = [o for o in options if bool(o.get("active", True)) == active]
        index = next(i for i, o in enumerate(side) if o["id"] == self.option["id"])
        other = index + step
        if 0 <= other < len(side):
            side[index], side[other] = side[other], side[index]
            for position, option in enumerate(side):
                if option.get("position") != position:
                    await self.bot.guildsdb.update_ticket_option(option["id"], position=position)
        await self.refresh(interaction)

    @discord.ui.button(label="Move Up", style=discord.ButtonStyle.secondary, row=2)
    async def up_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._move(interaction, -1)

    @discord.ui.button(label="Move Down", style=discord.ButtonStyle.secondary, row=2)
    async def down_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._move(interaction, 1)

    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary, row=2)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.parent_view.message = self.message
        await self.parent_view.refresh(interaction)


class OptionNameSelect(discord.ui.Select):
    """Shows the currently selected option name."""

    def __init__(self, option: dict[str, Any], panel: dict[str, Any], parent_view: discord.ui.View):
        self.parent_view = parent_view
        super().__init__(
            placeholder=option["label"][:100],
            options=[
                discord.SelectOption(
                    label=option["label"][:100],
                    value=str(option["id"]),
                    description=(option.get("description") or "")[:100] or None,
                    emoji=_emoji_or_none(option.get("emoji")),
                    default=True,
                )
            ],
            disabled=True,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()


# =============================================================================
# Option Manager (for a selected panel)
# =============================================================================


class OptionSelectMenu(discord.ui.Select):
    """Select an option to manage."""

    def __init__(self, options: list[dict[str, Any]], parent_view: "OptionManagerView"):
        self.parent_view = parent_view

        select_options = []
        for opt in options[:25]:
            # bleed: the option's emoji and its dropdown description
            select_options.append(
                discord.SelectOption(
                    label=opt["label"][:100],
                    value=str(opt["id"]),
                    description=(opt.get("description") or "")[:100] or None,
                    emoji=_emoji_or_none(opt.get("emoji")),
                )
            )

        if not select_options:
            select_options = [
                discord.SelectOption(
                    label="No options",
                    value="none",
                    description="Create an option first",
                )
            ]

        super().__init__(
            placeholder="Select an Option...",
            options=select_options,
            disabled=len(options) == 0,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        if self.values[0] == "none":
            return await interaction.response.defer()

        option = await self.parent_view.bot.guildsdb.get_ticket_option(int(self.values[0]))
        if not option:
            return await interaction.response.send_message(
                view=view_card(interaction, "Option not found", False),
                ephemeral=True,
            )

        view = OptionSettingsView(
            self.parent_view.bot,
            option,
            self.parent_view.panel,
            interaction.guild,
            self.parent_view.author_id,
            self.parent_view,
        )
        view.message = self.parent_view.message
        await _edit_components(interaction, view)


class OptionManagerView(discord.ui.View):
    """Manage options for one panel, select + Add + Back, no embed."""

    def __init__(
        self,
        bot: "Bot",
        panel: dict[str, Any],
        guild: discord.Guild,
        author_id: int,
        parent_view: Optional["OptionPanelPickerView"] = None,
    ):
        super().__init__(timeout=300)
        self.bot = bot
        self.panel = panel
        self.guild = guild
        self.author_id = author_id
        self.parent_view = parent_view
        self.message: discord.Message | None = None
        self.options: list[dict[str, Any]] = []

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await not_for_you(interaction)
            return False
        return True

    async def _load(self):
        self.options = await self.bot.guildsdb.get_ticket_options(self.panel["id"])
        self.clear_items()
        self.add_item(OptionSelectMenu(self.options, self))
        self.add_item(self.add_button)
        if self.parent_view:
            self.add_item(self.back_button)
        else:
            self.add_item(self.done_button)

    async def refresh(self, interaction: discord.Interaction):
        await self._load()
        await _edit_components(interaction, self)

    async def refresh_message(self):
        await self._load()
        if self.message:
            await self.message.edit(content=None, embed=None, view=self)

    @discord.ui.button(label="Add", style=discord.ButtonStyle.success, row=1)
    async def add_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        active = len([o for o in self.options if o.get("active", True)])
        if active >= MAX_ACTIVE_OPTIONS:
            return await interaction.response.send_message(
                view=view_card(interaction, _full_text(self.panel), False), ephemeral=True
            )
        await interaction.response.send_modal(OptionCreateModal(self.bot, self.panel, self))

    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary, row=1)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.parent_view:
            self.parent_view.message = self.message
            await self.parent_view.refresh(interaction)

    @discord.ui.button(label="Done", style=discord.ButtonStyle.secondary, row=1)
    async def done_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        for item in self.children:
            item.disabled = True
        await _edit_components(interaction, self)
        self.stop()


# =============================================================================
# Option Panel Picker (/ticket options entry)
# =============================================================================


class OptionPanelSelect(discord.ui.Select):
    """Select a ticket panel whose options to manage."""

    def __init__(self, panels: list[dict[str, Any]], parent_view: "OptionPanelPickerView"):
        self.parent_view = parent_view

        options = []
        for panel in panels[:25]:
            mode = panel.get("mode", "button")
            options.append(
                discord.SelectOption(
                    label=panel["name"][:100],
                    value=str(panel["id"]),
                    description="button" if mode == "button" else "dropdown",
                )
            )

        if not options:
            options = [
                discord.SelectOption(
                    label="No panels",
                    value="none",
                    description="Make one with /ticket panels",
                )
            ]

        super().__init__(
            placeholder="Select a ticket panel...",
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

        view = OptionManagerView(
            self.parent_view.bot,
            panel,
            interaction.guild,
            self.parent_view.author_id,
            self.parent_view,
        )
        view.message = self.parent_view.message
        await view._load()
        await _edit_components(interaction, view)


class OptionPanelPickerView(TicketBaseView):
    """
    /ticket options entry point.
    Select a ticket panel... + Add + Done
    """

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
        self.add_item(OptionPanelSelect(self.panels, self))
        self.add_item(self.add_button)
        self.add_item(self.done_button)

    async def refresh(self, interaction: discord.Interaction):
        self.panels = await self.bot.guildsdb.get_ticket_panels(self.guild_id)
        self.rebuild()
        await _edit_components(interaction, self)

    @discord.ui.button(label="Add", style=discord.ButtonStyle.success, row=1)
    async def add_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.panels:
            return await interaction.response.send_message(
                view=view_card(
                    interaction,
                    "There are no **ticket panels** yet, make one with `/ticket panels`",
                    False,
                ),
                ephemeral=True,
            )
        # Add option requires knowing which panel, open a small panel picker modal
        await interaction.response.send_modal(AddOptionPickPanelModal(self.bot, self.guild_id, self.panels, self))

    @discord.ui.button(label="Done", style=discord.ButtonStyle.secondary, row=1)
    async def done_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        for item in self.children:
            item.disabled = True
        await _edit_components(interaction, self)
        self.stop()


class AddOptionPickPanelModal(discord.ui.Modal, title="Add Option"):
    """Pick a panel, then create an option on it."""

    def __init__(
        self,
        bot: "Bot",
        guild_id: str,
        panels: list[dict[str, Any]],
        callback_view: OptionPanelPickerView,
    ):
        super().__init__()
        self.bot = bot
        self.guild_id = guild_id
        self.callback_view = callback_view

        panel_options = [discord.SelectOption(label=p["name"][:100], value=str(p["id"])) for p in panels[:25]]
        self.panel_select = discord.ui.Label(
            text="Panel",
            description="Which panel this option belongs to",
            component=discord.ui.Select(
                placeholder="Select a ticket panel...",
                options=panel_options,
                required=True,
            ),
        )
        self.label_input = discord.ui.Label(
            text="Label",
            component=discord.ui.TextInput(
                placeholder="e.g., General Support, Bug Report",
                max_length=80,
                required=True,
            ),
        )
        self.emoji_input = discord.ui.Label(
            text="Emoji (optional)",
            component=discord.ui.TextInput(
                placeholder="💸 or :money_with_wings:",
                max_length=50,
                required=False,
            ),
        )
        self.add_item(self.panel_select)
        self.add_item(self.label_input)
        self.add_item(self.emoji_input)

    async def on_submit(self, interaction: discord.Interaction):
        panel_id = int(self.panel_select.component.values[0])
        label = self.label_input.component.value.strip()
        emoji = normalize_option_emoji(self.emoji_input.component.value.strip() or None)

        option_id = await self.bot.guildsdb.create_ticket_option(panel_id, self.guild_id, label, emoji=emoji)
        if option_id is None:
            panel = await self.bot.guildsdb.get_ticket_panel(panel_id) or {}
            return await interaction.response.send_message(
                view=view_card(interaction, _full_text(panel), False), ephemeral=True
            )

        await interaction.response.send_message(
            view=view_card(interaction, f"Created option **{label}**"),
            ephemeral=True,
        )
