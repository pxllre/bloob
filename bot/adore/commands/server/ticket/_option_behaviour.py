"""
Option behaviour sub-views for the ticket system.
Uses discord.py 2.6+ ui.Label for selects/role selects inside modals.

Option Behaviour layout, like bleed's: the option menu, then Button UX, Categories, Naming, Permissions,
Thread Mode, then Back. In Thread Mode, Categories and the settings a thread can't use are hidden (their
values are kept for when it's turned off).

Button UX opens a form per button: Claim, Close, Delete, Keep Open, Reopen
Categories form: Category, Claim Category, Close Category (ChannelSelect)
Naming form: Channel Name Format, Claim Rename Template, Close Rename Template
Permissions opens a screen with Member, Support, Trainees
"""

from typing import TYPE_CHECKING, Any

import discord

if TYPE_CHECKING:
    from discord.ext.commands import Bot

    from ._option_views import OptionSettingsView

from ._common import not_for_you, resolve_component_emoji, view_card
from ._constants import (
    DEFAULT_BUTTON_CLAIM,
    DEFAULT_BUTTON_CLOSE,
    DEFAULT_BUTTON_DELETE,
    DEFAULT_BUTTON_KEEP_OPEN,
    DEFAULT_BUTTON_REOPEN,
    TICKET_PERMISSIONS,
)


async def _edit_components(interaction: discord.Interaction, view: discord.ui.View):
    await interaction.response.edit_message(content=None, embed=None, view=view)


def _title(text: str, option: dict[str, Any]) -> str:
    """bleed's pop-up titles: "Categories • Report"."""
    return f"{text} • {option.get('label') or 'option'}"[:45]


def _option_select(view: discord.ui.View, option: dict[str, Any], panel: dict[str, Any] | None) -> None:
    """bleed keeps the option's name in a menu at the top of each option screen."""
    from ._option_views import OptionNameSelect

    view.add_item(OptionNameSelect(option, panel or {}, view))


def _roles_default(select: discord.ui.RoleSelect, role_ids) -> None:
    if role_ids:
        select.default_values = [
            discord.SelectDefaultValue(id=rid, type=discord.SelectDefaultValueType.role) for rid in role_ids
        ]


def _ticket_permissions_label(description: str, selected) -> discord.ui.Label:
    """bleed's Ticket Permissions: a multi-select of extra channel permissions for one group."""
    selected = set(selected or [])
    return discord.ui.Label(
        text="Ticket Permissions",
        description=description,
        component=discord.ui.Select(
            placeholder="Select Ticket Permissions...",
            options=[
                discord.SelectOption(label=label, value=key, default=key in selected)
                for key, label in TICKET_PERMISSIONS.items()
            ],
            min_values=0,
            max_values=len(TICKET_PERMISSIONS),
            required=False,
        ),
    )


def _checkbox(text: str, description: str, default: bool) -> discord.ui.Label:
    return discord.ui.Label(text=text, description=description, component=discord.ui.Checkbox(default=default))


# =============================================================================
# Button UX Modals (Claim, Close, Delete, Keep Open, Reopen)
# =============================================================================

# action: (name, defaults, reason pop-up column and its default, verb for the pop-up description)
BUTTONS = {
    "claim": ("Claim", DEFAULT_BUTTON_CLAIM, ("claim_reason_popup", True), "claiming"),
    "close": ("Close", DEFAULT_BUTTON_CLOSE, ("close_reason_popup", True), "closing"),
    "delete": ("Delete", DEFAULT_BUTTON_DELETE, ("delete_reason_popup", False), "deleting"),
    "keep_open": ("Keep Open", DEFAULT_BUTTON_KEEP_OPEN, None, None),
    "reopen": ("Reopen", DEFAULT_BUTTON_REOPEN, ("reopen_reason_popup", True), "reopening"),
}
BUTTON_COLORS = {"primary": "Blurple", "secondary": "Gray", "success": "Green", "danger": "Red"}


class ButtonModal(discord.ui.Modal):
    """bleed's "Claim Button • Report": Label, Emoji, Color and (except Keep Open) Reason Popup.

    Blank Label and Emoji use the default; an emoji of ``none`` removes it.
    """

    def __init__(self, bot: "Bot", option: dict[str, Any], callback_view: "ButtonUXView", action: str):
        name, self.defaults, self.reason, verb = BUTTONS[action]
        super().__init__(title=_title(f"{name} Button", option))
        self.bot = bot
        self.option = option
        self.callback_view = callback_view
        self.action = action

        label = option.get(f"{action}_button_label")
        emoji = option.get(f"{action}_button_emoji")
        style = option.get(f"{action}_button_style") or self.defaults["style"]
        self.label = discord.ui.Label(
            text="Label",
            component=discord.ui.TextInput(
                placeholder=f"Leave blank to use default: {self.defaults['label']}",
                max_length=80,
                required=False,
                default=label if label and label != self.defaults["label"] else None,
            ),
        )
        self.emoji = discord.ui.Label(
            text="Emoji",
            component=discord.ui.TextInput(
                placeholder=f"Leave blank for default ({self.defaults['emoji']}), or type 'none' to remove it.",
                max_length=50,
                required=False,
                default=emoji if emoji and emoji != self.defaults["emoji"] else None,
            ),
        )
        self.color = discord.ui.Label(
            text="Color",
            description="Choose the button color.",
            component=discord.ui.Select(
                placeholder="Select a Color...",
                options=[
                    discord.SelectOption(label=text, value=value, default=value == style)
                    for value, text in BUTTON_COLORS.items()
                ],
                required=False,
            ),
        )
        self.add_item(self.label)
        self.add_item(self.emoji)
        self.add_item(self.color)
        if self.reason:
            column, default = self.reason
            self.popup = _checkbox(
                "Reason Popup",
                f"Show a reason popup before {verb} from the button.",
                bool(option.get(column, default)),
            )
            self.add_item(self.popup)

    async def on_submit(self, interaction: discord.Interaction):
        action = self.action
        emoji = self.emoji.component.value.strip()
        updates = {
            f"{action}_button_label": self.label.component.value.strip() or self.defaults["label"],
            f"{action}_button_emoji": "none" if emoji.lower() == "none" else (emoji or self.defaults["emoji"]),
            f"{action}_button_style": (self.color.component.values or [self.defaults["style"]])[0],
        }
        if self.reason:
            updates[self.reason[0]] = self.popup.component.value
        await self.bot.guildsdb.update_ticket_option(self.option["id"], **updates)
        await self.callback_view.refresh(interaction)
        await interaction.followup.send(
            view=view_card(interaction, f"{BUTTONS[action][0]} button updated"), ephemeral=True
        )


# =============================================================================
# Button UX View
# =============================================================================


def _component_emoji(value: str):
    try:
        return resolve_component_emoji(value)
    except Exception:
        return None


def _style(value: str | None, default: str) -> discord.ButtonStyle:
    return getattr(discord.ButtonStyle, value or default, None) or getattr(discord.ButtonStyle, default)


class ButtonUXView(discord.ui.View):
    """bleed's Button UX: Claim, Close, Delete, Keep Open, Reopen, each drawn in its own colour, then Back."""

    def __init__(self, bot: "Bot", option: dict[str, Any], parent_view: "OptionBehaviourView"):
        super().__init__(timeout=300)
        self.bot = bot
        self.option = option
        self.parent_view = parent_view
        self.message: discord.Message | None = None
        self.rebuild()

    def rebuild(self):
        self.clear_items()
        for action, (name, defaults, _, _) in BUTTONS.items():
            emoji = self.option.get(f"{action}_button_emoji") or defaults["emoji"]
            button = discord.ui.Button(
                label=name,
                emoji=None if emoji.lower() == "none" else _component_emoji(emoji),
                style=_style(self.option.get(f"{action}_button_style"), defaults["style"]),
                row=0,
            )
            button.callback = self._opener(action)
            self.add_item(button)
        self.add_item(self.back_button)

    def _opener(self, action: str):
        async def open_modal(interaction: discord.Interaction):
            await interaction.response.send_modal(ButtonModal(self.bot, self.option, self, action))

        return open_modal

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.parent_view.author_id:
            await not_for_you(interaction)
            return False
        return True

    async def refresh(self, interaction: discord.Interaction):
        self.option = await self.bot.guildsdb.get_ticket_option(self.option["id"])
        self.rebuild()
        await _edit_components(interaction, self)

    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary, row=1)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.parent_view.option = self.option
        self.parent_view.rebuild()
        await _edit_components(interaction, self.parent_view)


# =============================================================================
# Categories Modal
# =============================================================================


def _category_select(placeholder: str, category_id) -> discord.ui.ChannelSelect:
    select = discord.ui.ChannelSelect(
        channel_types=[discord.ChannelType.category],
        placeholder=placeholder,
        min_values=0,
        max_values=1,
        required=False,
    )
    if category_id:
        select.default_values = [
            discord.SelectDefaultValue(id=category_id, type=discord.SelectDefaultValueType.channel)
        ]
    return select


class OptionCategoriesModal(discord.ui.Modal):
    """Categories • {option}: Category, Claim Category, Close Category."""

    def __init__(self, bot: "Bot", option: dict[str, Any], guild: discord.Guild, callback_view: "OptionBehaviourView"):
        super().__init__(title=_title("Categories", option))
        self.bot = bot
        self.option = option
        self.guild = guild
        self.callback_view = callback_view
        self.category = discord.ui.Label(
            text="Category",
            description="Where tickets from this option should be created.",
            component=_category_select("Select a Category...", option.get("category_id")),
        )
        self.claim_category = discord.ui.Label(
            text="Claim Category",
            description="Move the ticket into this category when it is claimed.",
            component=_category_select("Select a Claim Category...", option.get("claim_category_id")),
        )
        self.close_category = discord.ui.Label(
            text="Close Category",
            description="Move the ticket into this category when it is closed.",
            component=_category_select("Select a Close Category...", option.get("close_category_id")),
        )
        self.add_item(self.category)
        self.add_item(self.claim_category)
        self.add_item(self.close_category)

    async def on_submit(self, interaction: discord.Interaction):
        def picked(label):
            return label.component.values[0].id if label.component.values else None

        await self.bot.guildsdb.update_ticket_option(
            self.option["id"],
            category_id=picked(self.category),
            claim_category_id=picked(self.claim_category),
            close_category_id=picked(self.close_category),
        )
        self.callback_view.option = await self.bot.guildsdb.get_ticket_option(self.option["id"])
        await interaction.response.send_message(view=view_card(interaction, "Categories updated"), ephemeral=True)


# =============================================================================
# Naming Modal
# =============================================================================


class OptionNamingModal(discord.ui.Modal):
    """Naming • {option}: Channel Name Format, Claim Rename Template, Close Rename Template."""

    def __init__(self, bot: "Bot", option: dict[str, Any], callback_view: "OptionBehaviourView"):
        super().__init__(title=_title("Naming", option))
        self.bot = bot
        self.option = option
        self.callback_view = callback_view

        def field(label, placeholder, value):
            return discord.ui.TextInput(
                label=label, placeholder=placeholder, max_length=100, required=False, default=value or None
            )

        self.channel_format = field(
            "Channel Name Format",
            "Leave blank to inherit the panel channel name format.",
            option.get("channel_name_format"),
        )
        self.claim_rename = field(
            "Claim Rename Template",
            "Leave blank to clear the claim rename template.",
            option.get("claim_rename_template"),
        )
        self.close_rename = field(
            "Close Rename Template",
            "Leave blank to clear the close rename template.",
            option.get("close_rename_template"),
        )
        self.add_item(self.channel_format)
        self.add_item(self.claim_rename)
        self.add_item(self.close_rename)

    async def on_submit(self, interaction: discord.Interaction):
        await self.bot.guildsdb.update_ticket_option(
            self.option["id"],
            channel_name_format=self.channel_format.value.strip() or None,
            claim_rename_template=self.claim_rename.value.strip() or None,
            close_rename_template=self.close_rename.value.strip() or None,
        )
        self.callback_view.option = await self.bot.guildsdb.get_ticket_option(self.option["id"])
        await interaction.response.send_message(view=view_card(interaction, "Naming updated"), ephemeral=True)


# =============================================================================
# Permission Modals (Member, Support, Trainees)
# =============================================================================

# bleed's Member > Close Behavior: column -> (label, default)
CLOSE_BEHAVIOR = {
    "auto_delete_on_auto_close": ("Auto-Delete On Auto-Close", False),
    "close_on_leave": ("Close On Leave", True),
    "creator_can_close": ("Creator Can Close", True),
    "keep_creator_visible": ("Keep Creator Visible", False),
    "keep_greeting": ("Keep Greeting", False),
}


class MemberPermissionsModal(discord.ui.Modal):
    """Member • {option}: Required Roles, Require All Roles, Ticket Permissions, Close Behavior."""

    def __init__(self, bot: "Bot", option: dict[str, Any], callback_view: "PermissionsView"):
        super().__init__(title=_title("Member", option))
        self.bot = bot
        self.option = option
        self.callback_view = callback_view

        self.required_roles = discord.ui.Label(
            text="Required Roles",
            description="Only members with these roles can open tickets from this option.",
            component=discord.ui.RoleSelect(
                placeholder="Select Required Roles...", min_values=0, max_values=10, required=False
            ),
        )
        _roles_default(self.required_roles.component, option.get("required_roles"))
        self.require_all = _checkbox(
            "Require All Roles",
            "Require every selected role instead of allowing any selected role.",
            bool(option.get("require_all_roles", False)),
        )
        self.permissions = _ticket_permissions_label(
            "Allow these extra permissions for the ticket creator in tickets from this option.",
            option.get("member_permissions"),
        )
        self.close_behavior = discord.ui.Label(
            text="Close Behavior",
            description="Choose which close-related member rules apply to this option.",
            component=discord.ui.Select(
                placeholder="Select Close Behavior...",
                options=[
                    discord.SelectOption(label=label, value=column, default=bool(option.get(column, default)))
                    for column, (label, default) in CLOSE_BEHAVIOR.items()
                ],
                min_values=0,
                max_values=len(CLOSE_BEHAVIOR),
                required=False,
            ),
        )
        # bleed: a thread takes its channel's permissions, so Thread Mode hides Ticket Permissions
        self.thread = bool(option.get("thread_mode"))
        for item in (self.required_roles, self.require_all, self.permissions, self.close_behavior):
            if not (self.thread and item is self.permissions):
                self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        from ._thread_mode import saved_reply

        role_ids = [r.id for r in (self.required_roles.component.values or [])]
        chosen = set(self.close_behavior.component.values)
        updates = {
            "required_roles": role_ids or None,
            "require_all_roles": self.require_all.component.value,
            **{column: column in chosen for column in CLOSE_BEHAVIOR},
        }
        if not self.thread:
            updates["member_permissions"] = list(self.permissions.component.values)
        await self.bot.guildsdb.update_ticket_option(self.option["id"], **updates)
        await self.callback_view.refresh(interaction)
        await saved_reply(interaction, self.bot, self.callback_view.option, "Member settings updated")


class SupportPermissionsModal(discord.ui.Modal):
    """Support • {option}: Support Roles, Ticket Permissions and the three claim rules."""

    def __init__(self, bot: "Bot", option: dict[str, Any], callback_view: "PermissionsView"):
        super().__init__(title=_title("Support", option))
        self.bot = bot
        self.option = option
        self.callback_view = callback_view

        self.support_roles = discord.ui.Label(
            text="Support Roles",
            description="Only these roles can see tickets opened from this option",
            component=discord.ui.RoleSelect(
                placeholder="Select Support Roles...", min_values=0, max_values=10, required=False
            ),
        )
        _roles_default(self.support_roles.component, option.get("support_roles"))
        self.permissions = _ticket_permissions_label(
            "Allow these extra permissions for visible support roles in tickets from this option.",
            option.get("support_permissions"),
        )
        self.staff_visible = _checkbox(
            "Keep Staff Visible On Claim",
            "Keep support roles visible. Falls back to global staff roles.",
            bool(option.get("keep_staff_visible", False)),
        )
        self.staff_speak = _checkbox(
            "Staff Can Speak On Claim",
            "Let visible support roles reply in claimed tickets.",
            bool(option.get("staff_can_speak_claimed", True)),
        )
        self.allow_takeover = _checkbox(
            "Allow Claim Takeovers",
            "Let support roles reclaim tickets from trainee claimers. Falls back to global staff roles.",
            bool(option.get("allow_claim_takeover", False)),
        )
        # bleed: Thread Mode hides Ticket Permissions and the two claim visibility rules
        self.thread = bool(option.get("thread_mode"))
        if self.thread:
            self.support_roles.description = (
                "Added to each ticket. Anyone with Manage Threads in the thread channel sees them too."
            )
        for item in (self.support_roles, self.permissions, self.staff_visible, self.staff_speak, self.allow_takeover):
            if not (self.thread and item in (self.permissions, self.staff_visible, self.staff_speak)):
                self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        from ._thread_mode import saved_reply

        updates = {
            "support_roles": [r.id for r in (self.support_roles.component.values or [])],
            "allow_claim_takeover": self.allow_takeover.component.value,
        }
        if not self.thread:
            updates.update(
                support_permissions=list(self.permissions.component.values),
                keep_staff_visible=self.staff_visible.component.value,
                staff_can_speak_claimed=self.staff_speak.component.value,
            )
        await self.bot.guildsdb.update_ticket_option(self.option["id"], **updates)
        await self.callback_view.refresh(interaction)
        await saved_reply(interaction, self.bot, self.callback_view.option, "Support settings updated")


# bleed's Trainee Access: column -> (label, description, default)
TRAINEE_ACCESS = {
    "trainees_can_claim": ("Trainees Can Claim", "Claim tickets from this option.", False),
    "trainees_can_close": ("Trainees Can Close", "Close tickets from this option.", False),
    "trainees_can_speak": ("Trainees Can Speak", "Reply in tickets from this option by default.", True),
    "keep_trainees_visible": (
        "Keep Trainees Visible On Claim",
        "Keep trainee roles in a ticket once it's claimed.",
        True,
    ),
}
THREAD_HIDDEN_ACCESS = ("trainees_can_speak", "keep_trainees_visible")


class TraineePermissionsModal(discord.ui.Modal):
    """Trainees • {option}: Trainee Roles, Ticket Permissions, Trainee Access."""

    def __init__(self, bot: "Bot", option: dict[str, Any], callback_view: "PermissionsView"):
        super().__init__(title=_title("Trainees", option))
        self.bot = bot
        self.option = option
        self.callback_view = callback_view

        self.trainee_roles = discord.ui.Label(
            text="Trainee Roles",
            description="Trainees can see tickets from this option.",
            component=discord.ui.RoleSelect(
                placeholder="Select Trainee Roles...", min_values=0, max_values=10, required=False
            ),
        )
        _roles_default(self.trainee_roles.component, option.get("trainee_roles"))
        self.permissions = _ticket_permissions_label(
            "Allow these extra permissions for trainee roles in tickets from this option.",
            option.get("trainee_permissions"),
        )
        # bleed: in Thread Mode trainees can always speak and stay in claimed tickets, and Ticket Permissions
        # come from the thread channel, so those are hidden
        self.thread = bool(option.get("thread_mode"))
        self.shown_access = {
            column: entry
            for column, entry in TRAINEE_ACCESS.items()
            if not (self.thread and column in THREAD_HIDDEN_ACCESS)
        }
        self.access = discord.ui.Label(
            text="Trainee Access",
            description="What configured trainees can do in tickets from this option.",
            component=discord.ui.CheckboxGroup(
                options=[
                    discord.CheckboxGroupOption(
                        label=label, value=column, description=description, default=bool(option.get(column, default))
                    )
                    for column, (label, description, default) in self.shown_access.items()
                ],
                min_values=0,
                max_values=len(self.shown_access),
                required=False,
            ),
        )
        for item in (self.trainee_roles, self.permissions, self.access):
            if not (self.thread and item is self.permissions):
                self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        chosen = set(self.access.component.values)
        updates = {
            "trainee_roles": [r.id for r in (self.trainee_roles.component.values or [])],
            **{column: column in chosen for column in self.shown_access},
        }
        if not self.thread:
            updates["trainee_permissions"] = list(self.permissions.component.values)
        await self.bot.guildsdb.update_ticket_option(self.option["id"], **updates)
        await self.callback_view.refresh(interaction)
        await interaction.followup.send(view=view_card(interaction, "Trainee settings updated"), ephemeral=True)


# =============================================================================
# Permissions View
# =============================================================================


class PermissionsView(discord.ui.View):
    """bleed's Permissions: the option menu, Member / Support / Trainees, then Back. No embed."""

    def __init__(
        self,
        bot: "Bot",
        option: dict[str, Any],
        guild: discord.Guild,
        author_id: int,
        parent_view: "OptionBehaviourView",
    ):
        super().__init__(timeout=300)
        self.bot = bot
        self.option = option
        self.guild = guild
        self.author_id = author_id
        self.parent_view = parent_view
        self.message: discord.Message | None = None
        self.rebuild()

    def rebuild(self):
        self.clear_items()
        _option_select(self, self.option, self.parent_view.panel)
        self.add_item(self.member_button)
        self.add_item(self.support_button)
        self.add_item(self.trainee_button)
        self.add_item(self.back_button)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await not_for_you(interaction)
            return False
        return True

    async def refresh(self, interaction: discord.Interaction):
        self.option = await self.bot.guildsdb.get_ticket_option(self.option["id"])
        self.rebuild()
        await _edit_components(interaction, self)

    @discord.ui.button(label="Member", style=discord.ButtonStyle.primary, row=1)
    async def member_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(MemberPermissionsModal(self.bot, self.option, self))

    @discord.ui.button(label="Support", style=discord.ButtonStyle.primary, row=1)
    async def support_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(SupportPermissionsModal(self.bot, self.option, self))

    @discord.ui.button(label="Trainees", style=discord.ButtonStyle.primary, row=1)
    async def trainee_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(TraineePermissionsModal(self.bot, self.option, self))

    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary, row=2)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.parent_view.option = self.option
        self.parent_view.rebuild()
        await _edit_components(interaction, self.parent_view)


# =============================================================================
# Main Option Behaviour View
# =============================================================================


class OptionBehaviourView(discord.ui.View):
    """
    Behavior for a ticket option, no embed.
    Row 0: the option menu; row 1: Button UX, Categories (not in Thread Mode), Naming, Permissions, Thread Mode;
    row 2: Back
    """

    def __init__(
        self,
        bot: "Bot",
        option: dict[str, Any],
        panel: dict[str, Any],
        guild: discord.Guild,
        author_id: int,
        parent_view: "OptionSettingsView",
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
        _option_select(self, self.option, self.panel)
        for item in (
            self.button_ux_button,
            self.categories_button,
            self.naming_button,
            self.permissions_button,
            self.thread_mode_button,
            self.back_button,
        ):
            if not (item is self.categories_button and self.option.get("thread_mode")):
                self.add_item(item)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await not_for_you(interaction)
            return False
        return True

    async def refresh(self, interaction: discord.Interaction):
        self.option = await self.bot.guildsdb.get_ticket_option(self.option["id"])
        self.rebuild()
        await _edit_components(interaction, self)

    @discord.ui.button(label="Button UX", style=discord.ButtonStyle.primary, row=1)
    async def button_ux_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = ButtonUXView(self.bot, self.option, self)
        view.message = self.message
        await _edit_components(interaction, view)

    @discord.ui.button(label="Categories", style=discord.ButtonStyle.primary, row=1)
    async def categories_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(OptionCategoriesModal(self.bot, self.option, self.guild, self))

    @discord.ui.button(label="Naming", style=discord.ButtonStyle.primary, row=1)
    async def naming_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(OptionNamingModal(self.bot, self.option, self))

    @discord.ui.button(label="Permissions", style=discord.ButtonStyle.primary, row=1)
    async def permissions_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = PermissionsView(self.bot, self.option, self.guild, self.author_id, self)
        view.message = self.message
        await _edit_components(interaction, view)

    @discord.ui.button(label="Thread Mode", style=discord.ButtonStyle.primary, row=1)
    async def thread_mode_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        from ._thread_mode import ThreadModeModal

        await interaction.response.send_modal(ThreadModeModal(self.bot, self.option, self))

    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary, row=2)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.parent_view.option = self.option
        self.parent_view.rebuild()
        self.parent_view.message = self.message
        await _edit_components(interaction, self.parent_view)
