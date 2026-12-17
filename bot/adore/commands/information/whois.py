from __future__ import annotations

import discord
import embeds.embed as embeds
from commands.server.levels import get_level_from_xp, get_xp_for_level
from discord import app_commands
from discord.ext import commands
from utils.setup import hybrid


def _format_ts(dt) -> str:
    ts = int(dt.timestamp())
    return f"<t:{ts}:D> (<t:{ts}:R>)"


def _join_position(guild: discord.Guild | None, user: discord.abc.User) -> int | None:
    if not guild or not isinstance(user, discord.Member) or not user.joined_at:
        return None
    members = [m for m in guild.members if m.joined_at is not None]
    members.sort(key=lambda m: m.joined_at)
    for idx, m in enumerate(members, start=1):
        if m.id == user.id:
            return idx
    return None


class MenuItem(discord.ui.Item):
    """A Menu Action Item (component 26) in an OverflowMenu. Clicking it sends an interaction like a button."""

    def __init__(self, label: str, custom_id: str, callback, *, disabled: bool = False) -> None:
        super().__init__()
        self.label = label
        self.custom_id = custom_id
        self.disabled = disabled
        self.callback = callback

    @property
    def type(self) -> discord.ComponentType:
        return discord.enums.try_enum(discord.ComponentType, 26)

    @property
    def view(self):
        return self._parent.view

    def is_dispatchable(self) -> bool:
        return True

    def to_component_dict(self) -> dict:
        return {"type": 26, "custom_id": self.custom_id, "label": self.label, "disabled": self.disabled}


class OverflowMenu(discord.ui.Item):
    """Discord's Overflow Menu (component 25): a ⋯ button that opens a menu of MenuItems.
    Goes in an action row or a section accessory. discord.py doesn't have it yet."""

    def __init__(self, items: list[MenuItem]) -> None:
        super().__init__()
        self.items = items
        for item in items:
            item._parent = self

    @property
    def type(self) -> discord.ComponentType:
        return discord.enums.try_enum(discord.ComponentType, 25)

    @property
    def _total_count(self) -> int:
        return 1 + len(self.items)

    def _has_children(self) -> bool:
        return True

    def walk_children(self):
        yield from self.items

    def to_component_dict(self) -> dict:
        return {"type": 25, "groups": [{"components": [i.to_component_dict() for i in self.items]}]}


class MenuRow(discord.ui.ActionRow):
    """An action row that also hands its OverflowMenu's items to the view (discord.py's row doesn't look inside)."""

    def walk_children(self):
        for child in self.children:
            yield child
            if child._has_children():
                yield from child.walk_children()


class UserInfoView(discord.ui.LayoutView):
    def __init__(
        self,
        bot: commands.Bot,
        author_id: int,
        user: discord.abc.User,
        guild: discord.Guild | None,
        accent_colour: int | None = None,
        show_history: bool = False,
    ):
        super().__init__(timeout=180.0)
        self.bot = bot
        self.author_id = author_id
        self.target = user
        self.guild = guild
        self.accent_colour = accent_colour
        self.show_history = show_history
        self.active_tab = "info"
        self.body_text = self._build_info_body()
        self._render()

    def _header_text(self) -> str:
        name = self.target.name
        return f"### {name} (`{self.target.id}`)"

    def _footer_text(self) -> str:
        mutuals = len(self.target.mutual_guilds) if hasattr(self.target, "mutual_guilds") else 0
        parts = []
        pos = _join_position(self.guild, self.target)
        if pos is not None:
            parts.append(f"Join position {pos}")
        parts.append(f"{mutuals} mutual server{'s' if mutuals != 1 else ''}")
        return "-# " + " • ".join(parts)

    def _build_info_body(self) -> str:
        lines = [f"**Created**: {_format_ts(self.target.created_at)}"]
        if isinstance(self.target, discord.Member):
            if self.target.joined_at:
                lines.append(f"**Joined**: {_format_ts(self.target.joined_at)}")
            if self.target.premium_since:
                lines.append(f"**Boosted**: {_format_ts(self.target.premium_since)}")

            roles = [r for r in reversed(self.target.roles) if r.name != "@everyone"]
            if roles:
                shown = roles[:12]
                roles_str = " ".join(r.mention for r in shown)
                if len(roles) > len(shown):
                    roles_str += "..."
                lines.append("")
                lines.append(f"**Roles ({len(roles)})**")
                lines.append(roles_str)
        return "\n".join(lines)

    async def _build_level_body(self) -> str:
        if not self.guild:
            return "Server levels are only available inside a server."
        if self.target.bot:
            return "Bots do not earn levels."

        xp = 0
        try:
            xp = await self.bot.usersdb.get_xp(str(self.target.id), str(self.guild.id))
        except Exception:
            xp = 0

        level = get_level_from_xp(xp)
        current_xp = get_xp_for_level(level)
        next_xp = get_xp_for_level(level + 1)
        progress = max(0, xp - current_xp)
        needed = max(1, next_xp - current_xp)

        lines = [
            f"**Level**: {level}",
            f"**Total XP**: `{xp:,}`",
            f"**Progress**: `{progress:,} / {needed:,}` XP to Level {level + 1}",
        ]
        return "\n".join(lines)

    async def _build_names_body(self) -> str:
        history = []
        try:
            history = await self.bot.usersdb.get_name_history(str(self.target.id))
        except Exception:
            history = []

        if not history:
            return f"**{self.target.name}** has no recorded name history."

        lines = []
        for idx, entry in enumerate(history[:12], start=1):
            old_name = entry.get("old_name", "Unknown")
            changed_at = entry.get("changed_at")
            ts = f"<t:{int(changed_at.timestamp())}:R>" if changed_at else "Unknown"
            lines.append(f"`{idx}.` **{old_name}** — {ts}")
        if len(history) > 12:
            lines.append(f"-# +{len(history) - 12} more")
        return "\n".join(lines)

    async def _build_history_body(self) -> str:
        if not self.guild:
            return "Moderation history is only available inside a server."
        try:
            cases = await self.bot.guildsdb.get_cases(str(self.guild.id))
        except Exception:
            cases = []

        target_cases = [c for c in cases if str(c.get("target_id")) == str(self.target.id)]
        if not target_cases:
            return f"**{self.target.name}** has no moderation history in this server."

        lines = []
        for case in target_cases[:8]:
            cid = case.get("case_id", "?")
            action = str(case.get("action", "case")).title()
            reason = (case.get("reason") or "No reason provided")[:60]
            created = case.get("created_at")
            ts = f"<t:{int(created.timestamp())}:R>" if created else ""
            lines.append(f"`#{cid}` **{action}** {ts}\n-# {reason}")
        if len(target_cases) > 8:
            lines.append(f"-# +{len(target_cases) - 8} more cases")
        return "\n".join(lines)

    def _make_tab_item(self, tab_key: str, label: str) -> MenuItem:
        async def _callback(interaction: discord.Interaction):
            if interaction.user.id != self.author_id:
                return await interaction.response.send_message(
                    view=embeds.interaction_card("This panel isn't for you.", level="warn"),
                    ephemeral=True,
                )
            self.active_tab = tab_key
            if tab_key == "info":
                self.body_text = self._build_info_body()
            elif tab_key == "level":
                self.body_text = await self._build_level_body()
            elif tab_key == "names":
                self.body_text = await self._build_names_body()
            elif tab_key == "history":
                self.body_text = await self._build_history_body()
            self._render()
            await interaction.response.edit_message(view=self)

        return MenuItem(label, f"userinfo:{tab_key}", _callback, disabled=self.active_tab == tab_key)

    def _render(self) -> None:
        self.clear_items()
        container = discord.ui.Container(accent_colour=self.accent_colour)

        section = discord.ui.Section(
            discord.ui.TextDisplay(self._header_text()),
            accessory=discord.ui.Thumbnail(self.target.display_avatar.url),
        )
        container.add_item(section)
        container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.TextDisplay(self.body_text))
        container.add_item(discord.ui.TextDisplay(self._footer_text()))

        items = [
            self._make_tab_item("info", "Info"),
            self._make_tab_item("level", "Level"),
            self._make_tab_item("names", "Names"),
        ]
        if self.show_history:
            items.append(self._make_tab_item("history", "History"))
        container.add_item(MenuRow(OverflowMenu(items)))

        self.add_item(container)


class Whois(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="userinfo",
        aliases=["whois", "ui"],
        description="View information about a member or yourself",
        syntax="/userinfo (user)",
        example="/userinfo bob",
        permission="none",
        bot="none",
    )
    @app_commands.describe(user="The user to look up (defaults to you)")
    async def whois(self, ctx: commands.Context, user: discord.User = None):
        if not user:
            target = ctx.author
        else:
            result = await self.bot.find.user(ctx, user)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            target = result.result

        accent = await embeds.getcolor(ctx)
        # Moderation cases are for the people who can read them with /case list (Manage Messages)
        show_history = bool(ctx.guild) and (await self.bot.perms.resolve(ctx.guild, ctx.author, "manage_messages"))[0]
        view = UserInfoView(self.bot, ctx.author.id, target, ctx.guild, accent_colour=accent, show_history=show_history)
        await ctx.send(view=view, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot: commands.Bot):
    cog = Whois(bot)
    await bot.add_cog(cog)
