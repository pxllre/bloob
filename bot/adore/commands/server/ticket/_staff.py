"""
bleed's staff tools: private notes on a ticket (/ticket notes) and claim profiles (/ticket profile, /ticket profiles).
"""

import discord
from commands.security.overview import ChannelCard, Editor, OverviewView, Panel, Setting, TextForm, warn
from utils.constants import emote

from ._actions import permission_flags
from ._logging import log_ticket_event

TIMEOUT = 300
NOTE_LIMIT = 50
NOTE_LENGTH = 1000
PAGE_CHARS = 3000
NONE = discord.AllowedMentions.none()


def can_view_notes(flags: dict) -> bool:
    """bleed: the claimer, admins, and the ticket's support, trainee and staff roles; never its creator."""
    if flags["creator"]:
        return False
    return flags["admin"] or flags["claimer"] or flags["support"] or flags["trainee"] or flags["staff"]


async def _flags(bot, guild, member, ticket) -> dict:
    db = bot.guildsdb
    option = await db.get_ticket_option(ticket["option_id"]) if ticket.get("option_id") else None
    config = await db.get_ticket_config(str(guild.id))
    return await permission_flags(bot, guild, member, ticket, option, config)


def _where(guild: discord.Guild, ticket: dict) -> str:
    channel = guild.get_channel_or_thread(ticket["channel_id"]) if ticket.get("channel_id") else None
    if channel is None and ticket.get("channel_id") and ticket.get("status") != "deleted":
        return f"<#{ticket['channel_id']}>"  # a closed thread ticket is archived, so not cached
    return channel.mention if channel else "channel deleted"


class NoteAddForm(discord.ui.Modal, title="Add note"):
    text = discord.ui.Label(
        text="Note",
        description="Only staff see it, never the ticket's creator",
        component=discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=NOTE_LENGTH),
    )

    def __init__(self, card: "NotesCard"):
        super().__init__(timeout=TIMEOUT)
        self.card = card

    async def on_submit(self, interaction: discord.Interaction):
        card = self.card
        added = await card.bot.guildsdb.add_ticket_note(
            card.ticket["id"], interaction.user.id, self.text.component.value.strip()
        )
        if added is None:
            return await warn(interaction, f"A ticket can have up to **{NOTE_LIMIT}** notes")
        await card.logged("note_added", interaction.user)
        await card.redraw(interaction, page=0)


class NoteRemoveForm(discord.ui.Modal, title="Remove note"):
    def __init__(self, card: "NotesCard", notes: list[dict]):
        super().__init__(timeout=TIMEOUT)
        self.card = card
        self.pick = discord.ui.Label(
            text="Note",
            description="Notes you wrote" if not card.admin else "Admins can remove anyone's",
            component=discord.ui.Select(
                options=[
                    discord.SelectOption(
                        label=note["content"].replace("\n", " ")[:100],
                        value=str(note["id"]),
                        description=f"{_name(card.guild, note['author_id'])} · {note['created_at']:%Y-%m-%d}"[:100],
                    )
                    for note in notes[:25]
                ],
            ),
        )
        self.add_item(self.pick)

    async def on_submit(self, interaction: discord.Interaction):
        card = self.card
        removed = await card.bot.guildsdb.remove_ticket_note(card.ticket["id"], int(self.pick.component.values[0]))
        if removed:
            await card.logged("note_removed", interaction.user)
        await card.redraw(interaction)


def _name(guild: discord.Guild, user_id: int) -> str:
    member = guild.get_member(user_id)
    return member.name if member else str(user_id)


class NotesCard(discord.ui.LayoutView):
    """Private card with a ticket's notes, newest first, and Add / Remove buttons."""

    def __init__(self, bot, guild: discord.Guild, viewer: discord.Member, ticket: dict, admin: bool):
        super().__init__(timeout=TIMEOUT)
        self.bot = bot
        self.guild = guild
        self.viewer = viewer
        self.ticket = ticket
        self.admin = admin
        self.notes: list[dict] = []
        self.page = 0

    @classmethod
    async def build(cls, bot, guild, viewer, ticket) -> "NotesCard | None":
        """The card, or None when ``viewer`` may not see this ticket's notes."""
        flags = await _flags(bot, guild, viewer, ticket)
        if not can_view_notes(flags):
            return None
        card = cls(bot, guild, viewer, ticket, flags["admin"])
        await card.load()
        return card

    async def load(self) -> None:
        self.notes = await self.bot.guildsdb.get_ticket_notes(self.ticket["id"])
        self.pages = [[]]
        used = 0
        for note in self.notes:
            size = len(note["content"]) + 80
            if self.pages[-1] and used + size > PAGE_CHARS:
                self.pages.append([])
                used = 0
            self.pages[-1].append(note)
            used += size
        self.page = min(self.page, len(self.pages) - 1)
        self.draw()

    def removable(self) -> list[dict]:
        return [n for n in self.notes if self.admin or n["author_id"] == self.viewer.id]

    def draw(self) -> None:
        self.clear_items()
        heading = f"### {emote.bloob} Notes · Ticket #{self.ticket['case_id']}\n-# {_where(self.guild, self.ticket)}"
        children: list[discord.ui.Item] = [discord.ui.TextDisplay(heading)]
        if self.notes:
            lines = [
                f"**{_name(self.guild, n['author_id'])}** · <t:{int(n['created_at'].timestamp())}:R>\n{n['content']}"
                for n in self.pages[self.page]
            ]
            children.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
            children.append(discord.ui.TextDisplay("\n\n".join(lines)))

        buttons = []
        add = discord.ui.Button(
            label="Add", style=discord.ButtonStyle.secondary, disabled=len(self.notes) >= NOTE_LIMIT
        )
        add.callback = self._add
        buttons.append(add)
        if self.removable():
            remove = discord.ui.Button(label="Remove", style=discord.ButtonStyle.secondary)
            remove.callback = self._remove
            buttons.append(remove)
        if len(self.pages) > 1:
            for emoji, step in ((emote.nav_left, -1), (emote.nav_right, 1)):
                button = discord.ui.Button(emoji=emoji, style=discord.ButtonStyle.secondary)
                button.disabled = not 0 <= self.page + step < len(self.pages)
                button.callback = self._turn(step)
                buttons.append(button)
        children.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        children.append(discord.ui.ActionRow(*buttons))
        self.add_item(discord.ui.Container(*children))

    def _turn(self, step: int):
        async def callback(interaction: discord.Interaction):
            await self.redraw(interaction, page=self.page + step)

        return callback

    async def redraw(self, interaction: discord.Interaction, page: int | None = None) -> None:
        if page is not None:
            self.page = page
        await self.load()
        await interaction.response.edit_message(view=self, allowed_mentions=NONE)

    async def _add(self, interaction: discord.Interaction):
        await interaction.response.send_modal(NoteAddForm(self))

    async def _remove(self, interaction: discord.Interaction):
        notes = self.removable()
        if not notes:
            return await warn(interaction, "There's no note you can remove")
        await interaction.response.send_modal(NoteRemoveForm(self, notes))

    async def logged(self, action: str, actor) -> None:
        db = self.bot.guildsdb
        ticket = self.ticket
        channel = self.guild.get_channel_or_thread(ticket["channel_id"]) if ticket.get("channel_id") else None
        panel = await db.get_ticket_panel(ticket["panel_id"]) if ticket.get("panel_id") else None
        config = await db.get_ticket_config(str(self.guild.id))
        await log_ticket_event(self.bot, self.guild, channel, ticket, action, actor=actor, config=config, panel=panel)


class MemberNotesCard(discord.ui.LayoutView):
    """The tickets a member opened that have notes the viewer may see, with a menu to open one."""

    def __init__(self, bot, guild, viewer, member, tickets: list[dict]):
        super().__init__(timeout=TIMEOUT)
        self.bot = bot
        self.guild = guild
        self.viewer = viewer
        self.tickets = {t["id"]: t for t in tickets}
        lines = []
        for t in tickets:
            label = f" · {t['option_label']}" if t.get("option_label") else ""
            count = f"{t['note_count']} note{'s' if t['note_count'] != 1 else ''}"
            lines.append(f"**#{t['case_id']}**{label} · {count} · {_where(guild, t)}")
        picker = discord.ui.Select(
            placeholder="Open a ticket's notes",
            options=[discord.SelectOption(label=f"Ticket #{t['case_id']}", value=str(t["id"])) for t in tickets],
        )
        picker.callback = self._picked
        self.picker = picker
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {emote.bloob} Notes · {member.name}"),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay("\n".join(lines)),
                discord.ui.ActionRow(picker),
            )
        )

    @classmethod
    async def build(cls, bot, guild, viewer, member) -> "MemberNotesCard | None":
        """bleed: of the 25 tickets with the newest notes, the ones the viewer is staff on."""
        db = bot.guildsdb
        shown = []
        for ticket in await db.get_noted_tickets(str(guild.id), member.id):
            if can_view_notes(await _flags(bot, guild, viewer, ticket)):
                option = await db.get_ticket_option(ticket["option_id"]) if ticket.get("option_id") else None
                shown.append({**ticket, "option_label": (option or {}).get("label")})
        return cls(bot, guild, viewer, member, shown) if shown else None

    async def _picked(self, interaction: discord.Interaction):
        ticket = self.tickets[int(self.picker.values[0])]
        card = await NotesCard.build(self.bot, self.guild, interaction.user, ticket)
        if card is None:
            return await warn(interaction, "You can't see the notes on that ticket anymore")
        await interaction.response.edit_message(view=card, allowed_mentions=NONE)


async def is_ticket_staff(bot, guild: discord.Guild, member: discord.Member) -> bool:
    """bleed's profile access: admins, the staff role, or any option's support or trainee roles."""
    db = bot.guildsdb
    config = await db.get_ticket_config(str(guild.id))
    flags = await permission_flags(bot, guild, member, {}, None, config)
    if flags["admin"] or flags["staff"]:
        return True
    for panel in await db.get_ticket_panels(str(guild.id)):
        for option in await db.get_ticket_options(panel["id"]):
            roles = (option.get("support_roles") or []) + (option.get("trainee_roles") or [])
            if any(member.get_role(role_id) for role_id in roles):
                return True
    return False


class TicketProfilePanel(Panel):
    """A staff member's claim profile: their own claim category, rename and message (blank = the option's)."""

    title = "Ticket Profile"
    emoji = emote.bloob
    personal = True  # the commands check who may open it; not a server setting to log

    member: discord.abc.User = None  # whose profile; the viewer's own by default
    profile: dict = None

    async def load(self) -> None:
        self.member = self.member or self.viewer
        guild_id = str(self.guild.id)
        profile = self.profile = await self.bot.guildsdb.get_ticket_profile(guild_id, self.member.id) or {}
        config = await self.bot.guildsdb.get_ticket_config(guild_id) or {}
        if self.member.id != self.viewer.id:
            self.title = f"Ticket Profile · {self.member.name}"
        category = profile.get("claim_category_id")
        rename = profile.get("claim_rename_template")
        self.groups = [
            [
                Setting("Claim Category", f"<#{category}>" if category else "Not set", edit=self.edit_category),
                Setting("Claim Rename", f"`{rename}`" if rename else "Not set", edit=self.edit_rename),
                Setting(
                    "Claim Message", "Custom" if profile.get("claim_message") else "Not set", edit=self.edit_message
                ),
            ]
        ]
        self.footer = None
        if not config.get("profiles_enabled", True):
            self.footer = "Profiles are off in this server: this one is kept, but not used"

    async def _save(self, **values) -> None:
        await self.bot.guildsdb.set_ticket_profile(str(self.guild.id), self.member.id, **values)

    async def edit_category(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(category):
            await self._save(claim_category_id=category.id if category else None)

        card = ChannelCard(
            view,
            "Claim Category",
            "Where tickets move when you claim them",
            self.profile.get("claim_category_id"),
            apply,
            channel_types=(discord.ChannelType.category,),
        )
        await interaction.response.send_message(view=card, ephemeral=True)

    async def edit_rename(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(text):
            await self._save(claim_rename_template=text.strip() or None)

        form = TextForm(
            view,
            "Claim Rename",
            "Channel name",
            apply,
            default=self.profile.get("claim_rename_template") or "",
            placeholder="claimed-{ticket.case}",
            max_length=100,
        )
        await interaction.response.send_modal(form)

    async def edit_message(self, interaction: discord.Interaction, view: OverviewView) -> None:
        async def apply(text):
            await self._save(claim_message=text.strip() or None)

        form = TextForm(
            view,
            "Claim Message",
            "Message",
            apply,
            default=self.profile.get("claim_message") or "",
            placeholder="{embed}$v{description: {ticket.claimer.mention} will help you}",
            long=True,
            max_length=4000,
        )
        await interaction.response.send_modal(form)


class TicketProfilesPanel(Panel):
    """Admins: claim profiles on or off for the server, and anyone's profile to edit."""

    title = "Ticket Profiles"
    emoji = emote.bloob
    personal = True
    shown_rows = 8

    async def load(self) -> None:
        guild_id = str(self.guild.id)
        config = await self.bot.guildsdb.get_ticket_config(guild_id) or {}
        self.enabled = config.get("profiles_enabled", True)
        profiles = await self.bot.guildsdb.get_ticket_profiles(guild_id)
        rows = []
        for profile in profiles[: self.shown_rows]:
            fields = [
                name
                for column, name in (
                    ("claim_category_id", "Category"),
                    ("claim_rename_template", "Rename"),
                    ("claim_message", "Message"),
                )
                if profile.get(column)
            ]
            rows.append(Setting(f"<@{profile['user_id']}>", ", ".join(fields), edit=self._open(profile["user_id"])))
        self.groups = [rows] if rows else []
        hidden = len(profiles) - self.shown_rows
        self.footer = f"{hidden} more: pick them in the menu" if hidden > 0 else None

    async def set_enabled(self, value: bool) -> str | None:
        await self.bot.guildsdb.update_ticket_config(str(self.guild.id), profiles_enabled=value)
        return None

    def top_items(self, view: OverviewView) -> list[discord.ui.Item]:
        picker = discord.ui.UserSelect(placeholder="Edit a member's profile")

        async def picked(interaction: discord.Interaction) -> None:
            await self._open(picker.values[0].id)(interaction, view)

        picker.callback = picked
        return [discord.ui.ActionRow(picker)]

    def _open(self, user_id: int) -> Editor:
        async def editor(interaction: discord.Interaction, view: OverviewView) -> None:
            member = self.guild.get_member(user_id) or await self.bot.fetch_user(user_id)
            panel = TicketProfilePanel(bot=self.bot, guild=self.guild, viewer=interaction.user)
            panel.member = member
            await panel.load()
            screen = OverviewView(panel, interaction.user.id, view.accent)
            await interaction.response.send_message(view=screen, ephemeral=True, allowed_mentions=NONE)
            screen.message = await interaction.original_response()

        return editor
