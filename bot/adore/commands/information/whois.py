from __future__ import annotations

import copy

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from discord.ext.commands.view import StringView
from utils import slash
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


class PrivateContext(commands.Context):
    """A context for a menu click: every reply goes only to the person who clicked."""

    async def send(self, *args, **kwargs):
        kwargs["ephemeral"] = True
        return await super().send(*args, **kwargs)


class MenuItem(discord.ui.Item):
    """A Menu Action Item (component 26) in an OverflowMenu. Clicking it sends an interaction like a button."""

    def __init__(self, label: str, custom_id: str, callback) -> None:
        super().__init__()
        self.label = label
        self.custom_id = custom_id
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
        return {"type": 26, "custom_id": self.custom_id, "label": self.label}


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

    def _make_tab_item(self, tab_key: str, label: str, command: str) -> MenuItem:
        async def _callback(interaction: discord.Interaction):
            if interaction.user.id != self.author_id:
                return await interaction.response.send_message(
                    view=embeds.interaction_card("This panel isn't for you.", level="warn"),
                    ephemeral=True,
                )
            await interaction.response.defer(ephemeral=True, thinking=True)
            cmd = slash.resolve(self.bot, command)
            message = copy.copy(interaction.message)
            message.author = interaction.user
            ctx = PrivateContext(
                message=message,
                bot=self.bot,
                view=StringView(""),
                prefix="/",
                interaction=interaction,
                command=cmd,
                invoked_with=cmd.name,
            )
            await ctx.invoke(cmd, self.target)

        return MenuItem(label, f"userinfo:{tab_key}", _callback)

    def _render(self) -> None:
        items = [self._make_tab_item("names", "Names", "names history")]
        if isinstance(self.target, discord.Member):
            items.insert(0, self._make_tab_item("level", "Level", "level"))
        if self.show_history:
            items.append(self._make_tab_item("history", "History", "case"))

        container = discord.ui.Container(accent_colour=self.accent_colour)
        container.add_item(MenuRow(OverflowMenu(items)))
        container.add_item(
            discord.ui.Section(
                discord.ui.TextDisplay(self._header_text()),
                accessory=discord.ui.Thumbnail(self.target.display_avatar.url),
            )
        )
        container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.TextDisplay(self._build_info_body()))
        container.add_item(discord.ui.TextDisplay(self._footer_text()))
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
