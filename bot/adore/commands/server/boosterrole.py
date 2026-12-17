import asyncio
import ipaddress
import logging
import math
import random
import re
from io import BytesIO
from typing import Literal
from urllib.parse import urlparse

import aiohttp
import discord
import embeds.embed as embeds
from commands.security.overview import warn
from database.models._sql import decode_json
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items
from embeds.views import not_for_you
from handlers.permission import bot_missing
from PIL import Image
from utils.constants import emote
from utils.emoji_assets import fetch_custom_emoji_bytes
from utils.role_colors import (
    apply_role_color,
    has_gradient_colors,
    parse_role_colors,
    pick_role_color,
)
from utils.setup import hybrid

log = logging.getLogger(__name__)

RANDOM_ROLE_NAMES = [
    "Starlight",
    "Ethereal",
    "Velvet",
    "Midnight",
    "Moonlight",
    "Cosmic",
    "Eclipse",
    "Celestial",
    "Seraphic",
    "Obsidian",
    "Nebula",
    "Solace",
    "Phantom",
    "Aurora",
    "Enigma",
    "Zenith",
    "Mirage",
    "Aura",
    "Radiance",
    "Twilight",
    "Crimson",
    "Sapphire",
    "Opal",
    "Amethyst",
    "Elysian",
    "Astral",
    "Vortex",
    "Symphony",
    "Whisper",
    "Cascade",
    "Solitude",
    "Halcyon",
    "Reverie",
    "Zephyr",
    "Luminescence",
    "Solarium",
    "Vesper",
    "Arcane",
    "Chronos",
    "Chroma",
]


class ProposalView(discord.ui.LayoutView):
    """Interactive Accept/Decline card for booster role share requests."""

    def __init__(self, target: discord.Member, embed: discord.Embed, timeout: float = 60.0):
        super().__init__(timeout=timeout)
        self.target = target
        self.value: bool | None = None
        self.message: discord.Message | None = None
        self.accept = discord.ui.Button(label="Accept", style=discord.ButtonStyle.green)
        self.decline = discord.ui.Button(label="Decline", style=discord.ButtonStyle.red)
        self.accept.callback = lambda i: self._answer(i, True)
        self.decline.callback = lambda i: self._answer(i, False)
        self.add_item(
            discord.ui.Container(
                *embed_items(embed),
                discord.ui.Separator(),
                discord.ui.ActionRow(self.accept, self.decline),
                accent_colour=embed.colour,
            )
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.target.id:
            await not_for_you(interaction, "share request")
            return False
        return True

    async def _answer(self, interaction: discord.Interaction, value: bool):
        self.value = value
        self.accept.disabled = self.decline.disabled = True
        await interaction.response.edit_message(view=self, allowed_mentions=ALLOWED_MENTIONS)
        self.stop()

    async def on_timeout(self):
        self.accept.disabled = self.decline.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except (discord.HTTPException, discord.Forbidden):
                pass


FILTER_MAX = 100
PAGE_SIZE = 10


def dominant_color(data: bytes) -> int:
    """The most common colour of a picture, after reducing it to 8 colours."""
    image = Image.open(BytesIO(data)).convert("RGB").resize((64, 64)).quantize(colors=8).convert("RGB")
    _, (r, g, b) = max(image.getcolors(64 * 64))
    return (r << 16) | (g << 8) | b


async def fetch_icon(url: str) -> bytes | None:
    """An image from a public https link, at most 256 KB (Discord's role icon limit)."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(parsed.hostname, 443)
    except OSError:
        return None
    # Never let a link reach the server's own network.
    if not infos or any(not ipaddress.ip_address(info[4][0]).is_global for info in infos):
        return None
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.get(url, allow_redirects=False) as resp:
                if resp.status != 200 or not resp.content_type.startswith("image/"):
                    return None
                data = b""
                async for chunk in resp.content.iter_chunked(64 * 1024):
                    data += chunk
                    if len(data) > 256 * 1024:
                        return None
    except (aiohttp.ClientError, TimeoutError):
        return None
    return data


class BoosterRoleMenu(discord.ui.LayoutView):
    """bleed's booster role menu: the booster roles, or the filtered words, ten to a page."""

    def __init__(self, cog: "BoosterRole", guild: discord.Guild, author_id: int) -> None:
        super().__init__(timeout=300)
        self.cog = cog
        self.guild = guild
        self.author_id = author_id
        self.filter = False
        self.page = 0
        self.rows: list[tuple[int, discord.Role]] = []
        self.words: list[str] = []
        self.limit = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await not_for_you(interaction, "menu")
            return False
        return True

    async def load(self) -> "BoosterRoleMenu":
        data = await self.cog.bot.guildsdb.get(str(self.guild.id))
        self.limit = data.get("boosterrole_limit")
        self.words = decode_json(data.get("boosterrole_filter"), []) or []
        rows = await self.cog.bot.guildsdb.get_all_booster_roles(str(self.guild.id))
        self.rows = [(r["user_id"], role) for r in rows if (role := self.guild.get_role(r["role_id"]))]
        self.render()
        return self

    async def redraw(self, interaction: discord.Interaction) -> None:
        await self.load()
        await interaction.response.edit_message(view=self)

    def render(self) -> None:
        items = self.words if self.filter else self.rows
        pages = max(1, math.ceil(len(items) / PAGE_SIZE))
        self.page = min(self.page, pages - 1)
        page = f" • Page {self.page + 1}/{pages}" if pages > 1 else ""

        if self.filter:
            heading = f"### {emote.bloob} Filtered Words for Booster Roles\n-# {len(items)}/{FILTER_MAX} words{page}"
        else:
            count = f"{len(items)}/{self.limit}" if self.limit else str(len(items))
            heading = f"### {emote.bloob} Booster Roles\n-# {count} roles{page}"

        lines = []
        for number, item in enumerate(items[self.page * PAGE_SIZE :][:PAGE_SIZE], self.page * PAGE_SIZE + 1):
            if self.filter:
                lines.append(f"`{number}` {item}")
            else:
                owner_id, role = item
                owner = f"<@{owner_id}>" if self.guild.get_member(owner_id) else f"`{owner_id}`"
                lines.append(f"`{number}` {owner} - {role.mention}")

        def button(callback, *, label=None, emoji=None, style=discord.ButtonStyle.secondary, disabled=False):
            item = discord.ui.Button(label=label, emoji=emoji, style=style, disabled=disabled)
            item.callback = callback
            return item

        middle = (
            button(self.back, label="Back", style=discord.ButtonStyle.danger)
            if self.filter
            else button(self.open_filter, label="Filter")
        )
        children = [discord.ui.TextDisplay(heading), discord.ui.Separator()]
        if lines:
            children += [discord.ui.TextDisplay("\n".join(lines)), discord.ui.Separator()]
        children.append(
            discord.ui.ActionRow(
                button(self.prev, emoji=emote.nav_left, disabled=pages <= 1),
                button(self.add, label="Add"),
                middle,
                button(self.remove, label="Remove", disabled=not items),
                button(self.next, emoji=emote.nav_right, disabled=pages <= 1),
            )
        )
        self.clear_items()
        self.add_item(discord.ui.Container(*children))

    async def prev(self, interaction: discord.Interaction) -> None:
        pages = max(1, math.ceil(len(self.words if self.filter else self.rows) / PAGE_SIZE))
        self.page = (self.page - 1) % pages
        self.render()
        await interaction.response.edit_message(view=self)

    async def next(self, interaction: discord.Interaction) -> None:
        pages = max(1, math.ceil(len(self.words if self.filter else self.rows) / PAGE_SIZE))
        self.page = (self.page + 1) % pages
        self.render()
        await interaction.response.edit_message(view=self)

    async def open_filter(self, interaction: discord.Interaction) -> None:
        self.filter, self.page = True, 0
        self.render()
        await interaction.response.edit_message(view=self)

    async def back(self, interaction: discord.Interaction) -> None:
        self.filter, self.page = False, 0
        self.render()
        await interaction.response.edit_message(view=self)

    async def add(self, interaction: discord.Interaction) -> None:
        if self.filter:
            box = discord.ui.TextInput(max_length=100)

            async def apply(submit: discord.Interaction) -> str | None:
                return await self.cog.add_word(self.guild, box.value)

            items = [discord.ui.Label(text="Word", description="Booster role names can't contain it", component=box)]
            await interaction.response.send_modal(MenuForm(self, "Filter a Word", items, apply))
            return

        member = discord.ui.UserSelect(placeholder="Select a Member...")
        role = discord.ui.RoleSelect(placeholder="Select a Role...")

        async def apply(submit: discord.Interaction) -> str | None:
            target = self.guild.get_member(member.values[0].id)
            if target is None:
                return "That member isn't in this server"
            return await self.cog.link(self.guild, submit.user, target, role.values[0])

        items = [
            discord.ui.Label(text="Member", description="Booster to give the role", component=member),
            discord.ui.Label(text="Role", description="Role to link", component=role),
        ]
        await interaction.response.send_modal(MenuForm(self, "New Booster Role", items, apply))

    async def remove(self, interaction: discord.Interaction) -> None:
        if self.filter:
            shown = self.words[self.page * PAGE_SIZE :][:PAGE_SIZE]
            menu = discord.ui.Select(
                placeholder="Select a Word...", options=[discord.SelectOption(label=w[:100], value=w) for w in shown]
            )

            async def apply(submit: discord.Interaction) -> str | None:
                return await self.cog.remove_word(self.guild, menu.values[0])

            items = [discord.ui.Label(text="Word", description="Word to allow again", component=menu)]
            await interaction.response.send_modal(MenuForm(self, "Remove a Filtered Word", items, apply))
            return

        role = discord.ui.RoleSelect(placeholder="Select a Role...")

        async def apply(submit: discord.Interaction) -> str | None:
            return await self.cog.unlink(self.guild, role.values[0])

        items = [discord.ui.Label(text="Role", description="Booster role to unlink", component=role)]
        await interaction.response.send_modal(MenuForm(self, "Remove Booster Role", items, apply))


class MenuForm(discord.ui.Modal):
    """Pop-up form for the menu's Add and Remove; ``apply`` returns a reason when it can't be done."""

    def __init__(self, menu: BoosterRoleMenu, title: str, items: list[discord.ui.Item], apply) -> None:
        super().__init__(title=title, timeout=300)
        self.menu = menu
        self.apply = apply
        for item in items:
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        error = await self.apply(interaction)
        if error:
            await warn(interaction, error)
            return
        await self.menu.redraw(interaction)


class BoosterRole(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_check(self, ctx: commands.Context) -> bool:
        if not ctx.guild:
            await embeds.warn(ctx, "Booster role commands can only be used in a **server**")
            return False
        if not isinstance(ctx.author, discord.Member):
            member = ctx.guild.get_member(ctx.author.id)
            if not member:
                try:
                    member = await ctx.guild.fetch_member(ctx.author.id)
                except discord.HTTPException:
                    member = None
            if member:
                ctx.author = member
            else:
                await embeds.warn(ctx, "Could not resolve you as a server member")
                return False
        return True

    async def get_baserole(self, guild: discord.Guild | None) -> discord.Role | None:
        """Get the baserole for positioning booster roles."""
        if not guild:
            return None
        data = await self.bot.guildsdb.get(str(guild.id))
        baserole_id = data.get("boosterrole_baserole")
        if baserole_id:
            return guild.get_role(int(baserole_id))
        return None

    async def is_booster(self, member: discord.Member) -> bool:
        """Check if member is a server booster, guild owner, or has the premium bypass role."""
        if not member or not isinstance(member, discord.Member) or not member.guild:
            return False
        if member.guild.owner_id == member.id:
            return True
        if member.premium_since is not None:
            return True
        data = await self.bot.guildsdb.get(str(member.guild.id))
        if data:
            prem_role_id = data.get("boosterrole_premium")
            if prem_role_id:
                prem_role = member.guild.get_role(int(prem_role_id))
                if prem_role and prem_role in getattr(member, "roles", []):
                    return True
        return False

    async def get_member_booster_role(self, member: discord.Member) -> discord.Role | None:
        """Get the member's custom booster role."""
        guild = getattr(member, "guild", None)
        if not guild:
            return None
        data = await self.bot.guildsdb.get_booster_role(str(guild.id), str(member.id))
        if data:
            return guild.get_role(data["role_id"])
        return None

    @hybrid.group(
        name="boosterrole",
        aliases=["br"],
        description="Manage your custom booster role",
        syntax="{prefix}boosterrole (subcommand)",
        example="{prefix}boosterrole create iPhone",
        permission="none",
        bot="none",
        invoke_without_command=True,
    )
    async def boosterrole(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="boosterrole")

    @boosterrole.command(
        name="base",
        aliases=["baserole"],
        description="Set the base role for booster role positioning",
        syntax="{prefix}boosterrole base (role)",
        example="{prefix}boosterrole base @Booster Base",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(role="The base role under which booster roles will be placed")
    async def boosterrole_base(self, ctx: commands.Context, *, role: discord.Role = None):
        if not role:
            data = await self.bot.guildsdb.get(str(ctx.guild.id))
            baserole_id = data.get("boosterrole_baserole")
            if baserole_id:
                baserole = ctx.guild.get_role(int(baserole_id))
                if baserole:
                    return await embeds.success(ctx, f"The current **baserole** is set to {baserole.mention}")
            return await embeds.warn(ctx, "This server doesn't have a **baserole** configured for booster roles")

        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role_obj = result.result

        if role_obj >= ctx.guild.me.top_role:
            return await embeds.warn(ctx, f"The role {role_obj.mention} is **higher than or equal** to my top role")

        await self.bot.guildsdb.update(str(ctx.guild.id), boosterrole_baserole=role_obj.id)
        return await embeds.success(
            ctx, f"Successfully set the **baserole** to {role_obj.mention} for booster roles in this server"
        )

    @boosterrole.command(
        name="premium",
        description="Set a role whose members can create booster roles without boosting",
        syntax="{prefix}boosterrole premium (role)",
        example="{prefix}boosterrole premium @nitro",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(role="The role that grants booster role perks, or 'reset' to clear")
    async def boosterrole_premium(self, ctx: commands.Context, *, role: str = None):
        if not role:
            data = await self.bot.guildsdb.get(str(ctx.guild.id))
            prem_id = data.get("boosterrole_premium")
            if prem_id:
                prem_role = ctx.guild.get_role(int(prem_id))
                if prem_role:
                    return await embeds.success(ctx, f"The current **premium role** is set to {prem_role.mention}")
            return await embeds.warn(ctx, "This server doesn't have a **premium role** configured for booster roles")

        if role.lower() in ("reset", "clear", "none", "0", "off", "disable"):
            await self.bot.guildsdb.update(str(ctx.guild.id), boosterrole_premium=None)
            return await embeds.success(ctx, "Cleared the **premium role** for booster roles in this server")

        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role_obj = result.result
        await self.bot.guildsdb.update(str(ctx.guild.id), boosterrole_premium=role_obj.id)
        return await embeds.success(
            ctx,
            f"Successfully set the **premium role** to {role_obj.mention}. Members with this role can create booster roles even without boosting.",
        )

    @boosterrole.command(
        name="limit",
        description="Set the maximum number of booster roles allowed in the server",
        syntax="{prefix}boosterrole limit (number)",
        example="{prefix}boosterrole limit 50",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(limit="The maximum number of booster roles, or 'reset' to clear")
    async def boosterrole_limit(self, ctx: commands.Context, limit: str = None):
        if not limit:
            data = await self.bot.guildsdb.get(str(ctx.guild.id))
            current_limit = data.get("boosterrole_limit")
            if current_limit:
                return await embeds.success(
                    ctx, f"The current **booster role limit** is set to **{current_limit} roles**"
                )
            return await embeds.warn(ctx, "There is currently **no booster role limit** configured for this server")

        if limit.lower() in ("reset", "clear", "none", "0", "off", "disable", "unlimited"):
            await self.bot.guildsdb.update(str(ctx.guild.id), boosterrole_limit=None)
            return await embeds.success(ctx, "Cleared the **booster role limit** for this server")

        try:
            limit_val = int(limit)
        except ValueError:
            return await embeds.warn(
                ctx, "Please provide a valid **number** for the booster role limit, or `reset` to clear"
            )

        if limit_val <= 0:
            await self.bot.guildsdb.update(str(ctx.guild.id), boosterrole_limit=None)
            return await embeds.success(ctx, "Cleared the **booster role limit** for this server")

        if limit_val > 250:
            return await embeds.warn(ctx, "Booster role limit cannot exceed **250 roles**")

        await self.bot.guildsdb.update(str(ctx.guild.id), boosterrole_limit=limit_val)
        return await embeds.success(ctx, f"Successfully set the **booster role limit** to **{limit_val} roles**")

    def blocked_word(self, data: dict, name: str) -> str | None:
        """The filtered word ``name`` contains, if any."""
        lowered = name.lower()
        return next((word for word in decode_json(data.get("boosterrole_filter"), []) or [] if word in lowered), None)

    async def own_role(self, ctx: commands.Context, name: str) -> tuple[discord.Role | None, str | None]:
        """The author's booster role, made (named ``name``) when they don't have one yet."""
        role = await self.get_member_booster_role(ctx.author)
        if role:
            return role, None

        baserole = await self.get_baserole(ctx.guild)
        if not baserole:
            return None, "Booster roles are **not configured**. Ask an admin to set a baserole"

        guild_data = await self.bot.guildsdb.get(str(ctx.guild.id))
        br_limit = guild_data.get("boosterrole_limit")
        if br_limit:
            current_count = await self.bot.guildsdb.get_guild_booster_roles_count(str(ctx.guild.id))
            if current_count >= br_limit:
                return None, f"This server has reached the **maximum booster role limit** of **{br_limit} roles**"
        if len(name) > 100:
            return None, "Role name must be **100 characters or less**"
        if word := self.blocked_word(guild_data, name):
            return None, f"Booster role names can't contain **{word}**"

        # If previous role was deleted in Discord, clean up stale shares before creating new role
        if await self.bot.guildsdb.get_booster_role(str(ctx.guild.id), str(ctx.author.id)):
            await self.bot.guildsdb.clear_booster_role_shares(str(ctx.guild.id), ctx.author.id)

        try:
            role = await ctx.guild.create_role(name=name, reason=f"Booster role for {ctx.author}")
            await ctx.guild.edit_role_positions(
                positions={role: max(1, baserole.position)}, reason=f"Positioning booster role for {ctx.author}"
            )
            await ctx.author.add_roles(role, reason="Booster role created")
        except discord.Forbidden:
            return None, bot_missing(ctx, "manage_roles")

        await self.bot.guildsdb.set_booster_role(str(ctx.guild.id), ctx.author.id, role.id)
        return role, None

    @boosterrole.command(
        name="create",
        description="Create your custom booster role",
        syntax="{prefix}boosterrole create [name]",
        example="{prefix}boosterrole create Cool Role",
        permission="none",
        bot="manage_roles",
    )
    @app_commands.describe(name="The name for your role (defaults to your name)")
    async def boosterrole_create(self, ctx: commands.Context, *, name: str = None):
        if not await self.is_booster(ctx.author):
            return await embeds.warn(ctx, "You must be a **server booster** to use this command")

        existing = await self.get_member_booster_role(ctx.author)
        if existing:
            return await embeds.warn(ctx, f"You **already have a booster role**: {existing.mention}")

        role, error = await self.own_role(ctx, name or ctx.author.name)
        if error:
            return await embeds.warn(ctx, error)
        return await embeds.success(ctx, f"Created your **booster role** {role.mention}")

    @boosterrole.command(
        name="color",
        description="Get your own custom booster color role",
        syntax="{prefix}boosterrole color [name]",
        example="/boosterrole color Cool Role",
        permission="none",
        bot="manage_roles",
    )
    @app_commands.describe(name="Name for your role (a new role defaults to your name)")
    async def boosterrole_color(self, ctx: commands.Context, *, name: str = None):
        if not await self.is_booster(ctx.author):
            return await embeds.warn(ctx, "You must be a **server booster** to use this command")
        if not ctx.interaction:
            return await embeds.warn(ctx, "Use **/boosterrole color**: colors are picked in Discord's color picker")

        color = await pick_role_color(ctx, await self.get_member_booster_role(ctx.author))
        if not color:
            if ctx.interaction.response.is_done():
                return
            return await embeds.warn(ctx, "Discord's **color picker** couldn't open, try again later")

        colors, error = await parse_role_colors(self.bot.find, color)
        if error:
            return await embeds.warn(ctx, error)
        primary, secondary = colors
        if secondary and not has_gradient_colors(ctx.guild):
            return await embeds.warn(
                ctx,
                "This server doesn't have **gradient role colors** unlocked (requires the Enhanced Role Styles perk)",
            )
        if name:
            if len(name) > 100:
                return await embeds.warn(ctx, "Role name must be **100 characters or less**")
            if word := self.blocked_word(await self.bot.guildsdb.get(str(ctx.guild.id)), name):
                return await embeds.warn(ctx, f"Booster role names can't contain **{word}**")

        role, error = await self.own_role(ctx, name or ctx.author.name)
        if error:
            return await embeds.warn(ctx, error)

        try:
            if name and role.name != name:
                await role.edit(name=name, reason=f"Booster role renamed by {ctx.author}")
            await apply_role_color(
                role,
                primary.value,
                secondary.value if secondary else None,
                reason=f"Booster role color changed by {ctx.author}",
            )
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx, "manage_roles"))

        if secondary:
            return await embeds.success(
                ctx, f"Set {role.mention} to a gradient (`#{primary.hex}` & `#{secondary.hex}`)"
            )
        return await embeds.success(ctx, f"Set {role.mention} color to `#{primary.hex}`")

    @boosterrole.command(
        name="dominant",
        description="Set your booster role's color to the most dominant color in your avatar",
        syntax="{prefix}boosterrole dominant",
        example="{prefix}boosterrole dominant",
        permission="none",
        bot="manage_roles",
    )
    async def boosterrole_dominant(self, ctx: commands.Context):
        if not await self.is_booster(ctx.author):
            return await embeds.warn(ctx, "You must be a **server booster** to use this command")

        avatar = await ctx.author.display_avatar.replace(size=128, format="png").read()
        value = await asyncio.to_thread(dominant_color, avatar)

        role, error = await self.own_role(ctx, ctx.author.name)
        if error:
            return await embeds.warn(ctx, error)
        try:
            await apply_role_color(role, value, reason=f"Booster role color changed by {ctx.author}")
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx, "manage_roles"))
        return await embeds.success(ctx, f"Set {role.mention} color to `#{value:06x}`")

    @boosterrole.command(
        name="random",
        aliases=["randomcolor", "rand"],
        description="Set a booster role with a random hex code",
        syntax="{prefix}boosterrole random",
        example="{prefix}boosterrole random",
        permission="none",
        bot="manage_roles",
    )
    async def boosterrole_random(self, ctx: commands.Context):
        if not await self.is_booster(ctx.author):
            return await embeds.warn(ctx, "You must be a **server booster** to use this command")

        rand_int = random.randint(1, 0xFFFFFF)
        random_name = random.choice(RANDOM_ROLE_NAMES)

        role, error = await self.own_role(ctx, random_name)
        if error:
            return await embeds.warn(ctx, error)
        try:
            if role.name != random_name:
                await role.edit(name=random_name, reason=f"Booster role randomized by {ctx.author}")
            await apply_role_color(role, rand_int, reason=f"Booster role randomized by {ctx.author}")
            if role not in ctx.author.roles:
                await ctx.author.add_roles(role, reason="Re-equipping booster role")
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx, "manage_roles"))

        return await embeds.success(ctx, f"Set {role.mention} to **{random_name}** with color `#{rand_int:06X}`")

    @boosterrole.command(
        name="icon",
        description="Set an icon for your booster role",
        syntax="{prefix}boosterrole icon (emoji or image link)",
        example="{prefix}boosterrole icon 🔥",
        permission="none",
        bot="manage_roles",
    )
    @app_commands.describe(icon="An emoji or an image link")
    async def boosterrole_icon(self, ctx: commands.Context, icon: str = None):
        if not await self.is_booster(ctx.author):
            return await embeds.warn(ctx, "You must be a **server booster** to use this command")

        if not icon:
            return await ctx.invoke(self.bot.get_command("help"), command="boosterrole icon")

        role = await self.get_member_booster_role(ctx.author)
        if not role:
            return await embeds.warn(ctx, "You don't have a **booster role**. Get one first with `boosterrole create`")

        if "ROLE_ICONS" not in ctx.guild.features:
            return await embeds.warn(ctx, "This server doesn't have **role icons** unlocked (requires boost level 2)")

        # Handle removing the icon
        if icon.lower() in ("none", "remove", "reset", "clear", "off"):
            try:
                await role.edit(display_icon=None, reason=f"Booster role icon removed by {ctx.author}")
            except discord.Forbidden:
                return await embeds.warn(ctx, bot_missing(ctx, "manage_roles"))
            return await embeds.success(ctx, "Removed your **booster role** icon")

        if icon.startswith("http"):
            icon_bytes = await fetch_icon(icon)
            if icon_bytes is None:
                return await embeds.warn(ctx, "Provide a link to an **image** of 256 KB or less")
        else:
            icon_bytes = await fetch_custom_emoji_bytes(icon, bot=self.bot, guild=ctx.guild)
        if icon_bytes is not None:
            try:
                await role.edit(display_icon=icon_bytes, reason=f"Booster role icon changed by {ctx.author}")
            except discord.Forbidden:
                return await embeds.warn(ctx, bot_missing(ctx, "manage_roles"))
            except discord.HTTPException as e:
                return await embeds.warn(ctx, f"Failed to update role icon: {e.text or e}")
            shown = "" if icon.startswith("http") else f" to {icon}"
            return await embeds.success(ctx, f"Updated your **booster role** icon{shown}")

        if re.match(r"<(a?):(\w+):(\d+)>", icon) or icon.strip(":") != icon:
            return await embeds.warn(ctx, "Failed to fetch custom icon image")

        # Unicode icon - pass directly
        try:
            await role.edit(display_icon=icon, reason=f"Booster role icon changed by {ctx.author}")
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx, "manage_roles"))
        except discord.HTTPException as e:
            if e.code == 10014:
                return await embeds.warn(ctx, "That icon is **unknown or invalid** for a role icon")
            return await embeds.warn(ctx, f"Failed to set role icon: {e.text or e}")

        return await embeds.success(ctx, f"Updated your **booster role** icon to {icon}")

    @boosterrole.command(
        name="rename",
        aliases=["name"],
        description="Edit your booster role's name",
        syntax="{prefix}boosterrole rename (new name)",
        example="{prefix}boosterrole rename Cool Role",
        permission="none",
        bot="manage_roles",
    )
    @app_commands.describe(name="The new name for your role")
    async def boosterrole_rename(self, ctx: commands.Context, *, name: str = None):
        if not await self.is_booster(ctx.author):
            return await embeds.warn(ctx, "You must be a **server booster** to use this command")

        if not name:
            return await ctx.invoke(self.bot.get_command("help"), command="boosterrole rename")

        if len(name) > 100:
            return await embeds.warn(ctx, "Role name must be **100 characters or less**")
        if word := self.blocked_word(await self.bot.guildsdb.get(str(ctx.guild.id)), name):
            return await embeds.warn(ctx, f"Booster role names can't contain **{word}**")

        role = await self.get_member_booster_role(ctx.author)
        if not role:
            return await embeds.warn(ctx, "You don't have a **booster role**. Get one first with `boosterrole create`")

        try:
            await role.edit(name=name, reason=f"Booster role renamed by {ctx.author}")
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx, "manage_roles"))

        return await embeds.success(ctx, f"Renamed your booster role to **{name}**")

    @boosterrole.command(
        name="remove",
        aliases=["delete"],
        description="Remove your custom color booster role",
        syntax="{prefix}boosterrole remove",
        example="{prefix}boosterrole remove",
        permission="none",
        bot="manage_roles",
    )
    async def boosterrole_remove(self, ctx: commands.Context):
        if not await self.is_booster(ctx.author):
            return await embeds.warn(ctx, "You must be a **server booster** to use this command")

        role = await self.get_member_booster_role(ctx.author)
        if not role:
            # Check if there is a stale record in DB
            data = await self.bot.guildsdb.get_booster_role(str(ctx.guild.id), str(ctx.author.id))
            if data:
                await self.bot.guildsdb.remove_booster_role(str(ctx.guild.id), ctx.author.id)
                await self.bot.guildsdb.clear_booster_role_shares(str(ctx.guild.id), ctx.author.id)
                return await embeds.success(ctx, "Cleaned up your **booster role** data")
            return await embeds.warn(ctx, "You don't have a **booster role**")

        try:
            await role.delete(reason=f"Booster role deleted by {ctx.author}")
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx, "manage_roles"))
        except discord.HTTPException:
            pass

        # Update database - remove role and all shares
        await self.bot.guildsdb.remove_booster_role(str(ctx.guild.id), ctx.author.id)
        await self.bot.guildsdb.clear_booster_role_shares(str(ctx.guild.id), ctx.author.id)

        return await embeds.success(ctx, "Deleted your **booster role**")

    async def add_word(self, guild: discord.Guild, word: str) -> str | None:
        word = word.strip().lower()
        if not word:
            return "Provide a **word** to filter"
        data = await self.bot.guildsdb.get(str(guild.id))
        words = decode_json(data.get("boosterrole_filter"), []) or []
        if word in words:
            return f"**{word}** is already filtered"
        if len(words) >= FILTER_MAX:
            return f"You can filter up to **{FILTER_MAX} words**"
        await self.bot.guildsdb.update(str(guild.id), boosterrole_filter=[*words, word])
        return None

    async def remove_word(self, guild: discord.Guild, word: str) -> str | None:
        word = word.strip().lower()
        data = await self.bot.guildsdb.get(str(guild.id))
        words = decode_json(data.get("boosterrole_filter"), []) or []
        if word not in words:
            return f"**{word}** isn't filtered"
        await self.bot.guildsdb.update(str(guild.id), boosterrole_filter=[w for w in words if w != word])
        return None

    async def link(
        self, guild: discord.Guild, actor: discord.Member, member: discord.Member, role: discord.Role
    ) -> str | None:
        """Make an existing role ``member``'s booster role and give it to them."""
        if role.is_default() or role.managed:
            return f"{role.mention} can't be a booster role"
        if role >= guild.me.top_role:
            return f"{role.mention} is **higher than or equal** to my top role"
        if actor.id != guild.owner_id and role >= actor.top_role:
            return f"{role.mention} is **higher than or equal** to your top role"
        if member.bot:
            return "A **bot** can't have a booster role"
        if not await self.is_booster(member):
            return f"{member.mention} isn't a **server booster**"

        rows = await self.bot.guildsdb.get_all_booster_roles(str(guild.id))
        taken = next((r for r in rows if r["role_id"] == role.id), None)
        if taken and taken["user_id"] != member.id:
            return f"{role.mention} is already <@{taken['user_id']}>'s booster role"
        if taken:
            return f"{role.mention} is already {member.mention}'s booster role"
        current = next((r for r in rows if r["user_id"] == member.id), None)
        data = await self.bot.guildsdb.get(str(guild.id))
        if not current and data.get("boosterrole_limit") and len(rows) >= data["boosterrole_limit"]:
            return (
                f"This server has reached the **maximum booster role limit** of **{data['boosterrole_limit']} roles**"
            )

        try:
            await member.add_roles(role, reason=f"Booster role linked by {actor}")
        except discord.Forbidden:
            return "I need the **Manage Roles** permission"
        if current:
            await self.bot.guildsdb.clear_booster_role_shares(str(guild.id), member.id)
        await self.bot.guildsdb.set_booster_role(str(guild.id), member.id, role.id)
        return None

    async def unlink(self, guild: discord.Guild, role: discord.Role) -> str | None:
        """Stop treating ``role`` as a booster role. The role itself stays."""
        rows = await self.bot.guildsdb.get_all_booster_roles(str(guild.id))
        row = next((r for r in rows if r["role_id"] == role.id), None)
        if row is None:
            return f"{role.mention} isn't a booster role"
        await self.bot.guildsdb.remove_booster_role(str(guild.id), row["user_id"])
        await self.bot.guildsdb.clear_booster_role_shares(str(guild.id), row["user_id"])
        return None

    @boosterrole.command(
        name="menu",
        aliases=["list"],
        description="Manage booster roles",
        syntax="{prefix}boosterrole menu",
        example="{prefix}boosterrole menu",
        permission="manage_guild",
        bot="manage_roles",
    )
    async def boosterrole_menu(self, ctx: commands.Context):
        menu = await BoosterRoleMenu(self, ctx.guild, ctx.author.id).load()
        await ctx.send(view=menu, allowed_mentions=discord.AllowedMentions.none())

    @boosterrole.command(
        name="link",
        description="Link an existing role to be a booster role",
        syntax="{prefix}boosterrole link (member) (role)",
        example="{prefix}boosterrole link bob @bob's role",
        permission="manage_guild",
        bot="manage_roles",
    )
    @app_commands.describe(member="Booster to give the role", role="Role to link")
    async def boosterrole_link(self, ctx: commands.Context, member: discord.Member, *, role: discord.Role):
        error = await self.link(ctx.guild, ctx.author, member, role)
        if error:
            return await embeds.warn(ctx, error)
        return await embeds.success(ctx, f"Linked {role.mention} as {member.mention}'s **booster role**")

    @boosterrole.command(
        name="clear",
        description="Remove the base role or your booster role's icon",
        syntax="{prefix}boosterrole clear (base or icon)",
        example="{prefix}boosterrole clear icon",
        permission="none",
        bot="manage_roles",
    )
    @app_commands.describe(setting="base: the base role (needs Manage Server), icon: your booster role's icon")
    async def boosterrole_clear(self, ctx: commands.Context, setting: Literal["base", "icon"]):
        if setting == "icon":
            return await ctx.invoke(self.boosterrole_icon, icon="none")
        allowed, _ = await self.bot.perms.resolve(ctx.guild, ctx.author, "manage_guild")
        if not allowed:
            return await embeds.warn(ctx, "You need the **Manage Server** permission to clear the **base role**")
        await self.bot.guildsdb.update(str(ctx.guild.id), boosterrole_baserole=None)
        return await embeds.success(ctx, "Cleared the **base role** for booster roles")

    @boosterrole.group(
        name="filter",
        description="Blacklist words for booster role names",
        syntax="{prefix}boosterrole filter (subcommand)",
        example="{prefix}boosterrole filter add owner",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
    )
    async def boosterrole_filter(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="boosterrole filter")

    @boosterrole_filter.command(
        name="add",
        description="Blacklist a word for booster role names",
        syntax="{prefix}boosterrole filter add (word)",
        example="{prefix}boosterrole filter add owner",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(word="Word booster role names can't contain")
    async def boosterrole_filter_add(self, ctx: commands.Context, *, word: str):
        error = await self.add_word(ctx.guild, word)
        if error:
            return await embeds.warn(ctx, error)
        return await embeds.success(ctx, f"Booster role names can no longer contain **{word.strip().lower()}**")

    @boosterrole_filter.command(
        name="remove",
        description="Unblacklist a word for booster role names",
        syntax="{prefix}boosterrole filter remove (word)",
        example="{prefix}boosterrole filter remove owner",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(word="Filtered word to allow again")
    async def boosterrole_filter_remove(self, ctx: commands.Context, *, word: str):
        error = await self.remove_word(ctx.guild, word)
        if error:
            return await embeds.warn(ctx, error)
        return await embeds.success(ctx, f"Booster role names can contain **{word.strip().lower()}** again")

    @boosterrole_filter_remove.autocomplete("word")
    async def filter_word_autocomplete(self, interaction: discord.Interaction, current: str):
        data = await self.bot.guildsdb.get(str(interaction.guild_id))
        words = decode_json(data.get("boosterrole_filter"), []) or []
        return [app_commands.Choice(name=w[:100], value=w[:100]) for w in words if current.lower() in w][:25]

    @boosterrole.command(
        name="cleanup",
        description="Clean up unused booster roles",
        syntax="{prefix}boosterrole cleanup",
        example="{prefix}boosterrole cleanup",
        permission="manage_roles",
        bot="manage_roles",
    )
    async def boosterrole_cleanup(self, ctx: commands.Context):
        booster_roles = await self.bot.guildsdb.get_all_booster_roles(str(ctx.guild.id))

        if not booster_roles:
            return await embeds.warn(ctx, "No **booster roles** to clean up")

        cleaned = 0
        for br in booster_roles:
            user_id = br["user_id"]
            role_id = br["role_id"]
            role = ctx.guild.get_role(role_id)

            member = ctx.guild.get_member(user_id)
            if member is None:
                try:
                    member = await ctx.guild.fetch_member(user_id)
                except (discord.NotFound, discord.HTTPException):
                    member = None

            should_clean = False
            if member is None or not await self.is_booster(member):
                should_clean = True

            if should_clean:
                if role:
                    try:
                        await role.delete(reason="Booster role cleanup - user no longer boosting or left")
                        cleaned += 1
                    except discord.HTTPException:
                        pass
                await self.bot.guildsdb.remove_booster_role(str(ctx.guild.id), user_id)
                await self.bot.guildsdb.clear_booster_role_shares(str(ctx.guild.id), user_id)
            elif not role:
                # Stale entry where role was deleted in Discord
                await self.bot.guildsdb.remove_booster_role(str(ctx.guild.id), user_id)
                await self.bot.guildsdb.clear_booster_role_shares(str(ctx.guild.id), user_id)
                cleaned += 1

        if cleaned == 0:
            return await embeds.warn(ctx, "No booster roles needed cleanup")

        return await embeds.success(ctx, f"Cleaned up **{cleaned}** unused booster role(s)")

    # -------------------------------------------------------------------------
    # Booster Role Sharing
    # -------------------------------------------------------------------------

    @boosterrole.group(
        name="share",
        description="Share your booster role with another user or manage shares",
        syntax="{prefix}boosterrole share (subcommand)",
        example="{prefix}boosterrole share set bob",
        permission="none",
        bot="manage_roles",
        invoke_without_command=True,
    )
    async def boosterrole_share(self, ctx: commands.Context, *, user: str = None):
        if ctx.invoked_subcommand is not None:
            return
        return await self._share_toggle(ctx, user)

    @boosterrole_share.command(
        name="set",
        aliases=["add"],
        description="Share your booster role with a member",
        syntax="{prefix}boosterrole share set (member)",
        example="{prefix}boosterrole share set bob",
        permission="none",
        bot="manage_roles",
    )
    @app_commands.describe(user="The user to share your role with")
    async def boosterrole_share_set(self, ctx: commands.Context, *, user: discord.Member = None):
        return await self._share_toggle(ctx, user)

    async def _share_toggle(self, ctx: commands.Context, user: str | None):

        if not user:
            return await ctx.invoke(self.bot.get_command("help"), command="boosterrole share")

        if not await self.is_booster(ctx.author):
            return await embeds.warn(ctx, "You must be a **server booster** to use this command")

        role = await self.get_member_booster_role(ctx.author)
        if not role:
            return await embeds.warn(ctx, "You don't have a **booster role**. Get one first with `boosterrole create`")

        if role >= ctx.guild.me.top_role:
            return await embeds.warn(ctx, f"{role.mention} is **higher than or equal** to my top role")

        # Find the target user
        result = await self.bot.find.member(ctx.guild, user)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        target_user = result.result

        if target_user.id == ctx.guild.me.id or (self.bot.user and target_user.id == self.bot.user.id):
            return await ctx.send(
                random.choice(
                    [
                        "leave me alone weirdo",
                        "go away creep",
                        "eww byee",
                        "get away from me creep",
                        "leave me alone",
                        "eww no",
                    ]
                )
            )

        if target_user.bot:
            return await embeds.warn(ctx, "You can't share your role with a **bot**")

        shared_with = await self.bot.guildsdb.get_booster_role_shares(str(ctx.guild.id), ctx.author.id)

        # TOGGLE: If already shared, running command again removes the shared role
        if target_user.id in shared_with:
            try:
                await target_user.remove_roles(role, reason=f"Booster role unshared by {ctx.author}")
            except (discord.HTTPException, discord.Forbidden):
                pass

            await self.bot.guildsdb.remove_booster_role_share(str(ctx.guild.id), ctx.author.id, target_user.id)
            return await embeds.success(ctx, f"Removed {target_user.mention} from your booster role {role.mention}")

        # Enforce maximum of 67 members per booster role
        if len(shared_with) >= 67:
            return await embeds.warn(
                ctx, "Your booster role has reached the **maximum limit** of **67 shared members**"
            )

        guild_data = await self.bot.guildsdb.get(str(ctx.guild.id))
        share_max = guild_data.get("boosterrole_share_max")
        if share_max is not None and len(shared_with) >= min(67, share_max):
            return await embeds.warn(
                ctx, f"Your booster role has reached the **server limit** of **{min(67, share_max)} shared members**"
            )

        share_limit = guild_data.get("boosterrole_share_limit")
        if share_limit is not None:
            user_shares_count = await self.bot.guildsdb.get_user_shared_roles_count(str(ctx.guild.id), target_user.id)
            if user_shares_count >= share_limit:
                return await embeds.warn(
                    ctx,
                    f"{target_user.mention} has reached the **maximum limit** of **{share_limit} shared booster roles**",
                )

        # Adopt-style question message with Accept / Decline buttons
        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(
            description=f"{target_user.mention}, **{ctx.author.name}** wants to share their booster role {role.mention} with you",
            color=embed_color,
        )

        view = ProposalView(target_user, embed)
        msg = await ctx.send(view=view, allowed_mentions=discord.AllowedMentions(users=[target_user]))
        view.message = msg
        await view.wait()

        if view.value is True:
            # Add role to user
            try:
                await target_user.add_roles(role, reason=f"Booster role shared by {ctx.author}")
            except discord.Forbidden:
                return await embeds.warn(ctx, bot_missing(ctx, "manage_roles"), message=msg)
            except discord.HTTPException as e:
                return await embeds.warn(ctx, f"Failed to give role to {target_user.mention}: {e}", message=msg)

            await self.bot.guildsdb.add_booster_role_share(str(ctx.guild.id), ctx.author.id, target_user.id)
            return await embeds.success(ctx, f"Shared {role.mention} with {target_user.mention}", message=msg)

        elif view.value is False:
            return await embeds.warn(
                ctx, f"{target_user.mention} declined your booster role share request", message=msg
            )

    @boosterrole_share.command(
        name="list",
        aliases=["show"],
        description="List all members in your booster role",
        syntax="{prefix}boosterrole share list",
        example="{prefix}boosterrole share list",
        permission="none",
        bot="none",
    )
    async def boosterrole_share_list(self, ctx: commands.Context):
        if not await self.is_booster(ctx.author):
            return await embeds.warn(ctx, "You must be a **server booster** to use this command")

        role = await self.get_member_booster_role(ctx.author)
        if not role:
            return await embeds.warn(ctx, "You don't have a **booster role**. Get one first with `boosterrole create`")

        shared_with_ids = await self.bot.guildsdb.get_booster_role_shares(str(ctx.guild.id), ctx.author.id)

        valid_items = []
        stale_ids = []
        for uid in shared_with_ids:
            member = ctx.guild.get_member(uid)
            if member:
                # Check if they still have the role (could have been manually removed)
                if role in member.roles:
                    valid_items.append(member)
                else:
                    stale_ids.append(uid)
            else:
                # User left the server
                stale_ids.append(uid)

        # Auto-clean stale shares
        for uid in stale_ids:
            await self.bot.guildsdb.remove_booster_role_share(str(ctx.guild.id), ctx.author.id, uid)

        def format_shared_user(idx: int, item) -> str:
            if isinstance(item, (discord.Member, discord.User)):
                return f"{idx}. {item.mention} (`{item.id}`)"
            return f"{idx}. <@{item}> (`{item}`)"

        return await embeds.list_paginated(
            ctx=ctx,
            items=valid_items,
            title=f"Shared Users for {role.name}",
            formatter=format_shared_user,
            empty_message=f"You haven't shared {role.mention} with anyone",
            entry_noun=("user", "users"),
        )

    @boosterrole_share.command(
        name="remove",
        aliases=["leave"],
        description="Remove yourself from a shared booster role",
        syntax="{prefix}boosterrole share remove [role]",
        example="{prefix}boosterrole share remove @bob's role",
        permission="none",
        bot="manage_roles",
    )
    @app_commands.describe(role="The shared booster role to leave")
    async def boosterrole_share_remove(self, ctx: commands.Context, *, role: discord.Role = None):
        """Remove yourself from a shared booster role."""
        shared_records = await self.bot.guildsdb.get_shared_roles_for_user(str(ctx.guild.id), ctx.author.id)

        if not shared_records:
            return await embeds.warn(ctx, "You don't have any **shared booster roles**")

        if role:
            target_record = next((rec for rec in shared_records if rec["role_id"] == role.id), None)
            if not target_record:
                return await embeds.warn(ctx, f"{role.mention} isn't a booster role shared with you")
        elif len(shared_records) == 1:
            target_record = shared_records[0]
        else:
            roles = ", ".join(f"<@&{rec['role_id']}>" for rec in shared_records)
            return await embeds.warn(
                ctx,
                f"You have multiple shared roles: {roles}. Please specify which one: `/boosterrole share remove (role)`",
            )

        role_to_remove = ctx.guild.get_role(target_record["role_id"])
        owner_id = target_record["owner_id"]

        if role_to_remove and role_to_remove in ctx.author.roles:
            try:
                await ctx.author.remove_roles(role_to_remove, reason="User removed shared booster role from self")
            except (discord.HTTPException, discord.Forbidden):
                pass

        await self.bot.guildsdb.remove_booster_role_share(str(ctx.guild.id), owner_id, ctx.author.id)

        owner = ctx.guild.get_member(owner_id)
        owner_display = owner.mention if owner else f"<@{owner_id}>"
        return await embeds.success(ctx, f"Removed yourself from {owner_display}'s shared booster role")

    @boosterrole.command(
        name="request",
        description="Ask a booster to share their booster role with you",
        syntax="{prefix}boosterrole request (member)",
        example="{prefix}boosterrole request jas",
        permission="none",
        bot="manage_roles",
        cooldown_after_parsing=True,
    )
    @commands.cooldown(1, 600, commands.BucketType.member)
    @app_commands.describe(user="The booster whose role you want")
    async def boosterrole_request(self, ctx: commands.Context, *, user: discord.Member):
        # Only a request that was actually sent uses up the 10 minute cooldown.
        if not await self._share_request(ctx, user):
            ctx.command.reset_cooldown(ctx)

    async def _share_request(self, ctx: commands.Context, owner: discord.Member) -> bool:
        if owner.bot or owner.id == ctx.author.id:
            await embeds.warn(ctx, "Pick another **member** to ask")
            return False

        role = await self.get_member_booster_role(owner)
        if not role or not await self.is_booster(owner):
            await embeds.warn(ctx, f"{owner.mention} doesn't have a **booster role**")
            return False

        if role in ctx.author.roles:
            await embeds.warn(ctx, f"You already have {role.mention}")
            return False

        if role >= ctx.guild.me.top_role:
            await embeds.warn(ctx, f"{role.mention} is **higher than or equal** to my top role")
            return False

        shared_with = await self.bot.guildsdb.get_booster_role_shares(str(ctx.guild.id), owner.id)
        guild_data = await self.bot.guildsdb.get(str(ctx.guild.id))
        share_max = min(67, guild_data.get("boosterrole_share_max") or 67)
        if len(shared_with) >= share_max:
            await embeds.warn(ctx, f"{role.mention} has reached the **limit** of **{share_max} shared members**")
            return False

        share_limit = guild_data.get("boosterrole_share_limit")
        if share_limit is not None:
            count = await self.bot.guildsdb.get_user_shared_roles_count(str(ctx.guild.id), ctx.author.id)
            if count >= share_limit:
                await embeds.warn(
                    ctx, f"You've reached the **maximum limit** of **{share_limit} shared booster roles**"
                )
                return False

        embed = discord.Embed(
            description=f"{owner.mention}, **{ctx.author.name}** would like to have your booster role {role.mention}",
            color=await embeds.getcolor(ctx),
        )
        view = ProposalView(owner, embed)
        msg = await ctx.send(view=view, allowed_mentions=discord.AllowedMentions(users=[owner]))
        view.message = msg
        await view.wait()

        if view.value is True:
            try:
                await ctx.author.add_roles(role, reason=f"Booster role shared by {owner}")
            except discord.Forbidden:
                await embeds.warn(ctx, bot_missing(ctx, "manage_roles"), message=msg)
                return True
            except discord.HTTPException as e:
                await embeds.warn(ctx, f"Failed to give you {role.mention}: {e}", message=msg)
                return True
            await self.bot.guildsdb.add_booster_role_share(str(ctx.guild.id), owner.id, ctx.author.id)
            await embeds.success(ctx, f"{owner.mention} shared {role.mention} with {ctx.author.mention}", message=msg)
        elif view.value is False:
            await embeds.warn(ctx, f"{owner.mention} declined your booster role request", message=msg)
        return True

    async def cleanup_member_booster_role(
        self, guild: discord.Guild, user_id: int, reason: str = "Booster role cleanup"
    ) -> bool:
        """Delete custom booster role and clear database/shares for a member."""
        try:
            data = await self.bot.guildsdb.get_booster_role(str(guild.id), str(user_id))
            if not data:
                return False

            role_id = data["role_id"]
            role = guild.get_role(role_id)
            if role:
                try:
                    await role.delete(reason=reason)
                except (discord.Forbidden, discord.HTTPException):
                    pass

            await self.bot.guildsdb.remove_booster_role(str(guild.id), str(user_id))
            await self.bot.guildsdb.clear_booster_role_shares(str(guild.id), user_id)
            return True
        except Exception:
            return False

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        """When a member leaves the server, delete their booster role and clear shares."""
        await self.cleanup_member_booster_role(
            member.guild, member.id, reason=f"Booster role deleted: {member} left the server"
        )

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        """When a member stops boosting or loses premium, delete their booster role."""
        # 1. Stopped boosting
        if before.premium_since is not None and after.premium_since is None:
            if not await self.is_booster(after):
                await self.cleanup_member_booster_role(
                    after.guild, after.id, reason=f"Booster role deleted: {after} stopped boosting"
                )
            return

        # 2. Lost premium bypass role
        data = await self.bot.guildsdb.get(str(after.guild.id))
        premium_role_id = data.get("boosterrole_premium")
        if premium_role_id and before.get_role(premium_role_id) and not after.get_role(premium_role_id):
            if not await self.is_booster(after):
                await self.cleanup_member_booster_role(
                    after.guild, after.id, reason=f"Booster role deleted: {after} lost premium bypass role"
                )

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role):
        """Automatically clean up booster role and shares if the role is deleted in Discord."""
        try:
            all_roles = await self.bot.guildsdb.get_all_booster_roles(str(role.guild.id))
            for br in all_roles:
                if br["role_id"] == role.id:
                    await self.bot.guildsdb.remove_booster_role(str(role.guild.id), str(br["user_id"]))
                    await self.bot.guildsdb.clear_booster_role_shares(str(role.guild.id), br["user_id"])
                    break
        except Exception:
            log.exception("on_guild_role_delete failed")


async def setup(bot: commands.Bot):
    await bot.add_cog(BoosterRole(bot))
