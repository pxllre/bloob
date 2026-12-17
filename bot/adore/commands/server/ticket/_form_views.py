"""
Ticket form management views - select + Add + Done interactive UI.
"""

import re
from typing import TYPE_CHECKING, Any

import discord

if TYPE_CHECKING:
    from discord.ext.commands import Bot

from database.models._sql import decode_json

from ._common import TicketBaseView, not_for_you, view_card

# bleed's field types (short/long are stored as "short"/"long")
FIELD_TYPES = [
    ("short", "Short Text"),
    ("long", "Long Text"),
    ("checkbox", "Checkbox"),
    ("select", "Static Select"),
    ("role_select", "Role Select"),
    ("user_select", "User Select"),
    ("channel_select", "Channel Select"),
]
MAX_SELECT_OPTIONS = 25

FIELD_TYPE_LABELS = {value: label for value, label in FIELD_TYPES}
FILTERING_HINT = "Apply the server word filter and AutoMod keyword rules to text answers before opening the ticket."


def _slugify(label: str) -> str:
    key = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")
    return (key or "field")[:50]


def select_options(settings: dict[str, Any]) -> list[dict[str, str]]:
    """A select field's static options: ``[{"label", "description"}]``."""
    options = settings.get("options")
    return [o for o in options if isinstance(o, dict) and o.get("label")] if isinstance(options, list) else []


def _number(text: str, low: int, high: int) -> int | None | bool:
    """``text`` as a whole number in ``low..high``; None when empty, False when it isn't one."""
    text = (text or "").strip()
    if not text:
        return None
    return int(text) if text.isdigit() and low <= int(text) <= high else False


def parse_field_settings(field: dict[str, Any]) -> dict[str, Any]:
    settings = decode_json(field.get("settings"), {})
    return settings if isinstance(settings, dict) else {}


async def _edit_components(interaction: discord.Interaction, view: discord.ui.View):
    await interaction.response.edit_message(content=None, embed=None, view=view)


# =============================================================================
# Create / Edit Form Modals
# =============================================================================


class FormCreateModal(discord.ui.Modal, title="Add Form"):
    def __init__(self, bot: "Bot", guild_id: str, callback_view: "FormManagerView"):
        super().__init__()
        self.bot = bot
        self.guild_id = guild_id
        self.callback_view = callback_view

    name = discord.ui.Label(
        text="Name (spaces -> _)",
        component=discord.ui.TextInput(
            placeholder="BugReport",
            max_length=50,
            required=True,
        ),
    )

    title_input = discord.ui.Label(
        text="Title",
        component=discord.ui.TextInput(
            placeholder="Bug Report",
            max_length=45,
            required=True,
        ),
    )

    filtering = discord.ui.Label(
        text="Filtering Enabled",
        description=FILTERING_HINT,
        component=discord.ui.Checkbox(default=False),
    )

    async def on_submit(self, interaction: discord.Interaction):
        name = re.sub(r"\s+", "_", self.name.component.value.strip())
        title = self.title_input.component.value.strip() or name

        existing = await self.bot.guildsdb.get_ticket_form_by_name(self.guild_id, name)
        if existing:
            return await interaction.response.send_message(
                view=view_card(interaction, f"A form named **{name}** already exists", False),
                ephemeral=True,
            )

        form_id = await self.bot.guildsdb.create_ticket_form(self.guild_id, name, title)
        if form_id is None:
            return await interaction.response.send_message(
                view=view_card(interaction, "Maximum of **25 forms** reached", False),
                ephemeral=True,
            )
        if self.filtering.component.value:
            await self.bot.guildsdb.update_ticket_form(form_id, filtering_enabled=True)

        await interaction.response.send_message(
            view=view_card(interaction, f"Created form **{name}**"),
            ephemeral=True,
        )
        await self.callback_view.refresh_message()


class FormEditModal(discord.ui.Modal):
    def __init__(self, bot: "Bot", form: dict[str, Any], callback_view: "FormSettingsView"):
        super().__init__(title=f"Edit Form • {form.get('title') or form.get('name', 'form')}"[:45])
        self.bot = bot
        self.form = form
        self.callback_view = callback_view
        self.name.component.default = form.get("name", "")
        self.title_input.component.default = form.get("title", "")
        self.filtering.component.default = bool(form.get("filtering_enabled"))

    name = discord.ui.Label(
        text="Name (spaces -> _)",
        component=discord.ui.TextInput(max_length=50, required=True),
    )

    title_input = discord.ui.Label(
        text="Title",
        component=discord.ui.TextInput(max_length=45, required=True),
    )

    filtering = discord.ui.Label(
        text="Filtering Enabled",
        description=FILTERING_HINT,
        component=discord.ui.Checkbox(default=False),
    )

    async def on_submit(self, interaction: discord.Interaction):
        name = re.sub(r"\s+", "_", self.name.component.value.strip())
        title = self.title_input.component.value.strip() or name

        other = await self.bot.guildsdb.get_ticket_form_by_name(str(self.form["guild_id"]), name)
        if other and other["id"] != self.form["id"]:
            return await interaction.response.send_message(
                view=view_card(interaction, f"A form named **{name}** already exists", False),
                ephemeral=True,
            )

        await self.bot.guildsdb.update_ticket_form(
            self.form["id"], name=name, title=title, filtering_enabled=self.filtering.component.value
        )
        await interaction.response.send_message(
            view=view_card(interaction, f"Updated form **{name}**"),
            ephemeral=True,
        )
        await self.callback_view.refresh_message()


class FormFieldModal(discord.ui.Modal):
    """Add or edit a field: Label, Key, Type, Required, Description (bleed's shared field settings)."""

    def __init__(
        self, bot: "Bot", form: dict[str, Any], callback_view: "FormFieldsView", field: dict[str, Any] | None = None
    ):
        super().__init__(title=f"Edit Field • {field.get('label', 'field')}"[:45] if field else "Add Field")
        self.bot = bot
        self.form = form
        self.field = field
        self.callback_view = callback_view
        settings = parse_field_settings(field) if field else {}
        current_type = (field or {}).get("field_type")

        self.label = discord.ui.Label(
            text="Label",
            component=discord.ui.TextInput(max_length=45, default=(field or {}).get("label")),
        )
        self.key = discord.ui.Label(
            text="Key (spaces -> _)",
            component=discord.ui.TextInput(
                placeholder="order_number", max_length=50, default=(field or {}).get("field_key")
            ),
        )
        self.field_type = discord.ui.Label(
            text="Field Type",
            description="Choose the kind of input this field collects.",
            component=discord.ui.Select(
                placeholder="Select a Field Type...",
                options=[
                    discord.SelectOption(label=label, value=value, default=value == current_type)
                    for value, label in FIELD_TYPES
                ],
            ),
        )
        self.required = discord.ui.Label(
            text="Required",
            description="Require users to complete this field before opening a ticket.",
            component=discord.ui.Checkbox(default=bool((field or {}).get("required", True))),
        )
        # bleed's Add Field has no description; it stays editable on an existing field
        self.description = discord.ui.Label(
            text="Description",
            component=discord.ui.TextInput(max_length=100, required=False, default=settings.get("description")),
        )
        for item in (self.label, self.key, self.field_type, self.required):
            self.add_item(item)
        if field:
            self.add_item(self.description)

    async def on_submit(self, interaction: discord.Interaction):
        label = self.label.component.value.strip()
        field_type = self.field_type.component.values[0] if self.field_type.component.values else "short"
        key = re.sub(r"\s+", "_", self.key.component.value.strip().lower())
        if key and not re.fullmatch(r"[a-z0-9_]+", key):
            return await interaction.response.send_message(
                view=view_card(interaction, "A key can only have letters, numbers and `_`", False), ephemeral=True
            )

        existing = await self.bot.guildsdb.get_form_fields(self.form["id"])
        others = [f for f in existing if not self.field or f["id"] != self.field["id"]]
        if not self.field and len(existing) >= 5:
            return await interaction.response.send_message(
                view=view_card(interaction, "Maximum of **5 fields** per form", False), ephemeral=True
            )
        taken = {f["field_key"] for f in others}
        if key in taken:
            return await interaction.response.send_message(
                view=view_card(interaction, f"Another field already uses the key `{key}`", False), ephemeral=True
            )
        if not key:
            base = key = _slugify(label)
            i = 2
            while key in taken:
                key = f"{base}_{i}"[:50]
                i += 1

        settings = parse_field_settings(self.field) if self.field else {}
        description = self.description.component.value.strip() if self.field else settings.get("description")
        if description:
            settings["description"] = description
        else:
            settings.pop("description", None)
        values = dict(label=label, field_type=field_type, required=self.required.component.value, settings=settings)

        if self.field:
            ok = await self.bot.guildsdb.update_form_field(self.field["id"], field_key=key, **values)
        else:
            ok = await self.bot.guildsdb.create_form_field(self.form["id"], key, label, field_type, settings=settings)
            if ok is not None and not values["required"]:
                await self.bot.guildsdb.update_form_field(ok, required=False)
        if not ok:
            return await interaction.response.send_message(
                view=view_card(interaction, "Could not save the field", False), ephemeral=True
            )
        hint = " Add its options with **Settings**." if field_type == "select" and not select_options(settings) else ""
        await interaction.response.send_message(
            view=view_card(
                interaction,
                f"{'Updated' if self.field else 'Added'} **{label}** (`{FIELD_TYPE_LABELS.get(field_type, field_type)}`).{hint}",
            ),
            ephemeral=True,
        )
        await self.callback_view.refresh_message()


class FieldSettingsModal(discord.ui.Modal):
    """The settings of one field type (bleed's per-type options)."""

    def __init__(self, bot: "Bot", field: dict[str, Any], callback_view: "FormFieldsView"):
        super().__init__(title=f"Settings • {field.get('label', 'field')}"[:45])
        self.bot = bot
        self.field = field
        self.callback_view = callback_view
        self.kind = field.get("field_type", "short")
        settings = parse_field_settings(field)

        def text(name, description, value=None, *, length=100, paragraph=False):
            return discord.ui.Label(
                text=name,
                description=description,
                component=discord.ui.TextInput(
                    style=discord.TextStyle.paragraph if paragraph else discord.TextStyle.short,
                    max_length=length,
                    required=False,
                    default=None if value in (None, "") else str(value),
                ),
            )

        self.inputs: dict[str, discord.ui.Label] = {}
        if self.kind != "checkbox":
            self.inputs["placeholder"] = text("Placeholder", "Hint text inside the field", settings.get("placeholder"))
        if self.kind in ("short", "long"):
            self.inputs["min_length"] = text(
                "Min Length", "Fewest characters (0 to 4000)", settings.get("min_length"), length=4
            )
            self.inputs["max_length"] = text(
                "Max Length", "Most characters (1 to 4000)", settings.get("max_length"), length=4
            )
        elif self.kind == "checkbox":
            self.inputs["checked_text"] = text(
                "Checked Text", "The answer when it's checked (default Yes)", settings.get("checked_text")
            )
            self.inputs["unchecked_text"] = text(
                "Unchecked Text", "The answer when it isn't (default No)", settings.get("unchecked_text")
            )
        elif self.kind == "select":
            self.inputs["min_values"] = text(
                "Min Values", "Fewest options to pick (0 to 25)", settings.get("min_values"), length=2
            )
            self.inputs["max_values"] = text(
                "Max Values", "Most options to pick (1 to 25)", settings.get("max_values"), length=2
            )
            lines = [
                f"{o['label']} | {o['description']}" if o.get("description") else o["label"]
                for o in select_options(settings)
            ]
            self.inputs["options"] = text(
                "Options",
                "One per line, up to 25: Label, or Label | description",
                "\n".join(lines),
                length=4000,
                paragraph=True,
            )
        for item in self.inputs.values():
            self.add_item(item)

    def _value(self, name: str) -> str:
        return self.inputs[name].component.value.strip() if name in self.inputs else ""

    def _read(self) -> tuple[dict, str | None]:
        settings = parse_field_settings(self.field)
        for name in ("placeholder", "checked_text", "unchecked_text"):
            if name in self.inputs:
                settings[name] = self._value(name) or None
        if self.kind in ("short", "long"):
            low, high = _number(self._value("min_length"), 0, 4000), _number(self._value("max_length"), 1, 4000)
            if low is False or high is False:
                return settings, "Min Length is 0 to 4000 and Max Length 1 to 4000"
            if low is not None and high is not None and low > high:
                return settings, "Min Length can't be more than Max Length"
            settings.update(min_length=low, max_length=high)
        if self.kind == "select":
            options, seen = [], set()
            for line in self._value("options").splitlines():
                label, _, description = (part.strip() for part in line.partition("|"))
                if label and label.lower() not in seen:
                    seen.add(label.lower())
                    options.append({"label": label[:100], "description": description[:100] or None})
            if len(options) > MAX_SELECT_OPTIONS:
                return settings, f"A select can have up to **{MAX_SELECT_OPTIONS}** options"
            low, high = _number(self._value("min_values"), 0, 25), _number(self._value("max_values"), 1, 25)
            if low is False or high is False:
                return settings, "Min Values is 0 to 25 and Max Values 1 to 25"
            if options and ((high or 1) > len(options) or (low or 0) > (high or 1)):
                return settings, "Min Values can't be more than Max Values, nor Max Values more than the options"
            settings.update(options=options, min_values=low, max_values=high)
        return {k: v for k, v in settings.items() if v is not None}, None

    async def on_submit(self, interaction: discord.Interaction):
        settings, error = self._read()
        if error:
            return await interaction.response.send_message(view=view_card(interaction, error, False), ephemeral=True)
        await self.bot.guildsdb.update_form_field(self.field["id"], settings=settings)
        await interaction.response.send_message(
            view=view_card(interaction, f"Updated the settings of **{self.field['label']}**"), ephemeral=True
        )
        await self.callback_view.refresh_message()


# =============================================================================
# Field manager
# =============================================================================


class FormFieldSelect(discord.ui.Select):
    def __init__(
        self,
        fields: list[dict[str, Any]],
        parent_view: "FormFieldsView",
        selected_id: int | None = None,
    ):
        self.parent_view = parent_view
        options = []
        for field in fields[:25]:
            ftype = FIELD_TYPE_LABELS.get(field.get("field_type"), field.get("field_type", "short"))
            options.append(
                discord.SelectOption(
                    label=ftype[:100],
                    value=str(field["id"]),
                    description=(field.get("label") or field.get("field_key") or "")[:100],
                    default=selected_id is not None and field["id"] == selected_id,
                )
            )
        if not options:
            options = [discord.SelectOption(label="No fields", value="none")]

        super().__init__(
            placeholder="Select a Form Field...",
            options=options,
            disabled=len(fields) == 0,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        if self.values[0] == "none":
            return await interaction.response.defer()

        field = await self.parent_view.bot.guildsdb.get_form_field(int(self.values[0]))
        if not field:
            return await interaction.response.send_message(
                view=view_card(interaction, "Field not found", False),
                ephemeral=True,
            )

        self.parent_view.selected_field = field
        self.parent_view.rebuild()
        await _edit_components(interaction, self.parent_view)


class FormFieldsView(discord.ui.View):
    def __init__(
        self,
        bot: "Bot",
        form: dict[str, Any],
        author_id: int,
        parent_view: "FormSettingsView",
        fields: list[dict[str, Any]],
    ):
        super().__init__(timeout=300)
        self.bot = bot
        self.form = form
        self.author_id = author_id
        self.parent_view = parent_view
        self.fields = fields
        self.selected_field: dict[str, Any] | None = None
        self.message: discord.Message | None = None
        self.rebuild()

    def rebuild(self):
        self.clear_items()
        selected_id = self.selected_field["id"] if self.selected_field else None
        self.add_item(FormFieldSelect(self.fields, self, selected_id=selected_id))
        self.add_item(self.add_button)
        if self.selected_field:
            self.add_item(self.edit_field_button)
            self.add_item(self.settings_button)
            self.add_item(self.delete_field_button)
        self.add_item(self.back_button)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await not_for_you(interaction)
            return False
        return True

    async def refresh(self, interaction: discord.Interaction):
        self.fields = await self.bot.guildsdb.get_form_fields(self.form["id"])
        if self.selected_field:
            still = next(
                (f for f in self.fields if f["id"] == self.selected_field["id"]),
                None,
            )
            self.selected_field = still
        self.rebuild()
        await _edit_components(interaction, self)

    async def refresh_message(self):
        self.fields = await self.bot.guildsdb.get_form_fields(self.form["id"])
        if self.selected_field:
            still = next(
                (f for f in self.fields if f["id"] == self.selected_field["id"]),
                None,
            )
            self.selected_field = still
        self.rebuild()
        if self.message:
            await self.message.edit(content=None, embed=None, view=self)

    @discord.ui.button(label="Add", style=discord.ButtonStyle.success, row=1)
    async def add_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if len(self.fields) >= 5:
            return await interaction.response.send_message(
                view=view_card(interaction, "Maximum of **5 fields** per form", False),
                ephemeral=True,
            )
        await interaction.response.send_modal(FormFieldModal(self.bot, self.form, self))

    @discord.ui.button(label="Edit", style=discord.ButtonStyle.primary, row=1)
    async def edit_field_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.selected_field:
            return await interaction.response.send_message(
                view=view_card(interaction, "Select a field first", False),
                ephemeral=True,
            )
        await interaction.response.send_modal(FormFieldModal(self.bot, self.form, self, self.selected_field))

    @discord.ui.button(label="Settings", style=discord.ButtonStyle.primary, row=1)
    async def settings_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.selected_field:
            return await interaction.response.send_message(
                view=view_card(interaction, "Select a field first", False),
                ephemeral=True,
            )
        await interaction.response.send_modal(FieldSettingsModal(self.bot, self.selected_field, self))

    @discord.ui.button(label="Delete Field", style=discord.ButtonStyle.danger, row=1)
    async def delete_field_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.selected_field:
            return await interaction.response.send_message(
                view=view_card(interaction, "Select a field first", False),
                ephemeral=True,
            )
        field = self.selected_field
        await self.bot.guildsdb.delete_form_field(field["id"])
        self.selected_field = None
        await self.refresh(interaction)
        await interaction.followup.send(
            view=view_card(interaction, f"Deleted field **{field['label']}**"),
            ephemeral=True,
        )

    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary, row=2)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.parent_view.refresh(interaction)


# =============================================================================
# Form settings
# =============================================================================


class FormNameSelect(discord.ui.Select):
    def __init__(self, form: dict[str, Any]):
        enabled = form.get("enabled", True)
        super().__init__(
            placeholder=form.get("name", "Form"),
            options=[
                discord.SelectOption(
                    label=form.get("name", "Form")[:100],
                    value=str(form["id"]),
                    description=("enabled" if enabled else "disabled"),
                    default=True,
                )
            ],
            disabled=True,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()


class FormSettingsView(discord.ui.View):
    """
    Edit / Fields / Preview / Usage
    Back / Disable / Delete
    """

    def __init__(
        self,
        bot: "Bot",
        form: dict[str, Any],
        guild: discord.Guild,
        author_id: int,
        parent_view: "FormManagerView",
    ):
        super().__init__(timeout=300)
        self.bot = bot
        self.form = form
        self.guild = guild
        self.author_id = author_id
        self.parent_view = parent_view
        self.message: discord.Message | None = None
        self.rebuild()

    def rebuild(self):
        self.clear_items()
        self.add_item(FormNameSelect(self.form))
        self.add_item(self.edit_button)
        self.add_item(self.fields_button)
        self.add_item(self.preview_button)
        self.add_item(self.usage_button)
        enabled = self.form.get("enabled", True)
        self.disable_button.label = "Disable" if enabled else "Enable"
        self.disable_button.style = discord.ButtonStyle.secondary if enabled else discord.ButtonStyle.success
        self.add_item(self.disable_button)
        self.add_item(self.delete_button)
        self.add_item(self.back_button)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await not_for_you(interaction)
            return False
        return True

    async def refresh(self, interaction: discord.Interaction):
        self.form = await self.bot.guildsdb.get_ticket_form(self.form["id"])
        self.rebuild()
        await _edit_components(interaction, self)

    async def refresh_message(self):
        self.form = await self.bot.guildsdb.get_ticket_form(self.form["id"])
        self.rebuild()
        if self.message:
            await self.message.edit(content=None, embed=None, view=self)

    @discord.ui.button(label="Edit", style=discord.ButtonStyle.primary, row=1)
    async def edit_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(FormEditModal(self.bot, self.form, self))

    @discord.ui.button(label="Fields", style=discord.ButtonStyle.primary, row=1)
    async def fields_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        fields = await self.bot.guildsdb.get_form_fields(self.form["id"])
        view = FormFieldsView(self.bot, self.form, self.author_id, self, fields)
        view.message = self.message
        await _edit_components(interaction, view)

    @discord.ui.button(label="Preview", style=discord.ButtonStyle.primary, row=1)
    async def preview_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        fields = await self.bot.guildsdb.get_form_fields(self.form["id"])
        if not fields:
            return await interaction.response.send_message(
                view=view_card(interaction, "This form has **no fields** yet", False),
                ephemeral=True,
            )
        from events.interaction import TicketFormModal

        # Preview only - option/panel unused on submit path if we intercept
        modal = TicketFormModal(self.bot, self.form, fields, {}, {})
        if not modal.fields:
            return await interaction.response.send_message(
                view=view_card(interaction, "Nothing to show yet: give its **Static Select** fields options", False),
                ephemeral=True,
            )

        # Replace on_submit so preview doesn't open a ticket
        async def preview_submit(interaction2: discord.Interaction):
            await interaction2.response.send_message(
                view=view_card(interaction2, "Preview only - ticket was **not** created"),
                ephemeral=True,
            )

        modal.on_submit = preview_submit
        await interaction.response.send_modal(modal)

    @discord.ui.button(label="Usage", style=discord.ButtonStyle.primary, row=1)
    async def usage_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        options = await self.bot.guildsdb.get_options_using_form(self.form["id"])
        if not options:
            return await interaction.response.send_message(
                view=view_card(
                    interaction,
                    "This form is **not linked** to any ticket option.\nAttach it from `/ticket options` → Form.",
                ),
                ephemeral=True,
            )
        lines = []
        for opt in options[:15]:
            panel_name = opt.get("panel_name") or "Unknown panel"
            lines.append(f"• **{opt['label']}** on `{panel_name}`")
        await interaction.response.send_message(
            view=view_card(
                interaction,
                "**Linked options**\n" + "\n".join(lines),
            ),
            ephemeral=True,
        )

    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary, row=2)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.parent_view.refresh(interaction)

    @discord.ui.button(label="Disable", style=discord.ButtonStyle.secondary, row=2)
    async def disable_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        enabled = not self.form.get("enabled", True)
        await self.bot.guildsdb.update_ticket_form(self.form["id"], enabled=enabled)
        self.form["enabled"] = enabled
        self.rebuild()
        await _edit_components(interaction, self)
        state = "enabled" if enabled else "disabled"
        await interaction.followup.send(
            view=view_card(interaction, f"Form **{self.form['name']}** {state}"),
            ephemeral=True,
        )

    @discord.ui.button(label="Delete", style=discord.ButtonStyle.danger, row=2)
    async def delete_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = FormDeleteConfirmView(self.bot, self.form, self.author_id, self.parent_view)
        view.message = self.message
        await _edit_components(interaction, view)


class FormDeleteConfirmView(discord.ui.View):
    def __init__(
        self,
        bot: "Bot",
        form: dict[str, Any],
        author_id: int,
        parent_view: "FormManagerView",
    ):
        super().__init__(timeout=60)
        self.bot = bot
        self.form = form
        self.author_id = author_id
        self.parent_view = parent_view
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await not_for_you(interaction)
            return False
        return True

    @discord.ui.button(label="Yes, Delete", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.bot.guildsdb.delete_ticket_form(self.form["id"])
        await self.parent_view.refresh(interaction)
        await interaction.followup.send(
            view=view_card(interaction, f"Form **{self.form['name']}** deleted"),
            ephemeral=True,
        )

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.parent_view.refresh(interaction)


# =============================================================================
# Form manager
# =============================================================================


class FormSelectMenu(discord.ui.Select):
    def __init__(self, forms: list[dict[str, Any]], parent_view: "FormManagerView"):
        self.parent_view = parent_view
        options = []
        for form in forms[:25]:
            options.append(
                discord.SelectOption(
                    label=form["name"][:100],
                    value=str(form["id"]),
                    description=(form.get("title") or "")[:100] or None,
                )
            )
        if not options:
            options = [
                discord.SelectOption(
                    label="No forms",
                    value="none",
                    description="Create a form first",
                )
            ]
        super().__init__(
            placeholder="Select a Ticket Form...",
            options=options,
            disabled=len(forms) == 0,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        if self.values[0] == "none":
            return await interaction.response.defer()

        form = await self.parent_view.bot.guildsdb.get_ticket_form(int(self.values[0]))
        if not form:
            return await interaction.response.send_message(
                view=view_card(interaction, "Form not found", False),
                ephemeral=True,
            )

        view = FormSettingsView(
            self.parent_view.bot,
            form,
            interaction.guild,
            self.parent_view.author_id,
            self.parent_view,
        )
        view.message = self.parent_view.message
        await _edit_components(interaction, view)


class FormManagerView(TicketBaseView):
    """Main form manager: select + Add + Done."""

    def __init__(self, bot: "Bot", guild_id: str, author_id: int, forms: list[dict[str, Any]]):
        super().__init__(timeout=300)
        self.bot = bot
        self.guild_id = guild_id
        self.author_id = author_id
        self.forms = forms
        self.message: discord.Message | None = None
        self.rebuild()

    def rebuild(self):
        self.clear_items()
        self.add_item(FormSelectMenu(self.forms, self))
        self.add_item(self.add_button)
        self.add_item(self.done_button)

    async def refresh(self, interaction: discord.Interaction):
        self.forms = await self.bot.guildsdb.get_ticket_forms(self.guild_id)
        self.rebuild()
        await _edit_components(interaction, self)

    async def refresh_message(self):
        self.forms = await self.bot.guildsdb.get_ticket_forms(self.guild_id)
        self.rebuild()
        if self.message:
            await self.message.edit(content=None, embed=None, view=self)

    @discord.ui.button(label="Add", style=discord.ButtonStyle.success, row=1)
    async def add_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if len(self.forms) >= 25:
            return await interaction.response.send_message(
                view=view_card(interaction, "Maximum of **25 forms** reached", False),
                ephemeral=True,
            )
        await interaction.response.send_modal(FormCreateModal(self.bot, self.guild_id, self))

    @discord.ui.button(label="Done", style=discord.ButtonStyle.secondary, row=1)
    async def done_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        for item in self.children:
            item.disabled = True
        await _edit_components(interaction, self)
        self.stop()
