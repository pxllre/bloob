import asyncio
import logging
import math

import discord
import embeds.embed as embeds
from commands.security.overview import LevelsPanel, MenuForm, open_panel
from discord import app_commands
from discord.ext import commands
from embeds.views import not_for_you
from services import logs
from utils.setup import emote, hybrid

log = logging.getLogger("bloob.levels")

DEFAULT_MESSAGE = "{user.mention} has reached level **{level}**!"
MAX_ROLES = 25
PAGE_SIZE = 10


# XP required for each level (cumulative)
def get_xp_for_level(level: int) -> int:
    """Calculate total XP needed to reach a level."""
    if level <= 0:
        return 0
    # Formula: level^2 * 10 (e.g., level 1=10, level 2=40, level 3=90, level 4=160...)
    return level * level * 10


def get_level_from_xp(xp: int) -> int:
    """Calculate level from total XP."""
    level = 0
    while get_xp_for_level(level + 1) <= xp:
        level += 1
    return level


async def create_rank_card(
    bot: commands.Bot,
    member: discord.Member,
    rank: int,
    level: int,
    xp_in_level: int,
    xp_needed: int,
    accent_color: tuple[int, int, int] = (88, 101, 242),
) -> discord.File:
    """Server level card: username, rank, level and EXP with a progress bar."""
    from utils.stat_card import Stat, stat_card_file

    rows = [
        [
            Stat("Rank", f"#{rank:,}"),
            Stat("Level", f"{level:,}"),
            Stat("Exp", f"{xp_in_level:,}", f"/ {xp_needed:,}", width=200),
        ]
    ]
    progress = xp_in_level / xp_needed if xp_needed > 0 else 0.0
    return await stat_card_file(bot, member, rows, progress, accent_color)


class LevelRolesMenu(discord.ui.LayoutView):
    """bleed's Level Roles list: the roles by level, ten to a page, with Add and Remove for admins."""

    def __init__(self, bot: commands.Bot, guild: discord.Guild, author_id: int, *, editable: bool) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.guild = guild
        self.author_id = author_id
        self.editable = editable
        self.page = 0
        self.rewards: list[dict] = []
        # Called after Add or Remove, e.g. to redraw the Levels panel the list was opened from.
        self.on_change = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await not_for_you(interaction, "menu")
            return False
        return True

    async def load(self) -> "LevelRolesMenu":
        self.rewards = await self.bot.guildsdb.get_level_rewards(str(self.guild.id))
        self.render()
        return self

    def render(self) -> None:
        pages = max(1, math.ceil(len(self.rewards) / PAGE_SIZE))
        self.page = min(self.page, pages - 1)
        page = f" • Page {self.page + 1}/{pages}" if pages > 1 else ""
        heading = f"### {emote.bloob} Level Roles\n-# {len(self.rewards)}/{MAX_ROLES} roles{page}"
        start = self.page * PAGE_SIZE
        lines = [
            f"`{n}` Level **{r['level']}** · <@&{r['role_id']}>"
            for n, r in enumerate(self.rewards[start : start + PAGE_SIZE], start + 1)
        ]

        def button(callback, *, label=None, emoji=None, disabled=False):
            item = discord.ui.Button(label=label, emoji=emoji, style=discord.ButtonStyle.secondary, disabled=disabled)
            item.callback = callback
            return item

        row = [button(self.prev, emoji=emote.nav_left, disabled=pages <= 1)]
        if self.editable:
            row += [button(self.add, label="Add"), button(self.remove, label="Remove", disabled=not self.rewards)]
        row.append(button(self.next, emoji=emote.nav_right, disabled=pages <= 1))

        children = [discord.ui.TextDisplay(heading)]
        if lines:
            children += [discord.ui.Separator(), discord.ui.TextDisplay("\n".join(lines))]
        if self.editable or pages > 1:
            children += [discord.ui.Separator(), discord.ui.ActionRow(*row)]
        self.clear_items()
        self.add_item(discord.ui.Container(*children))

    async def turn(self, interaction: discord.Interaction, step: int) -> None:
        pages = max(1, math.ceil(len(self.rewards) / PAGE_SIZE))
        self.page = (self.page + step) % pages
        self.render()
        await interaction.response.edit_message(view=self)

    async def prev(self, interaction: discord.Interaction) -> None:
        await self.turn(interaction, -1)

    async def next(self, interaction: discord.Interaction) -> None:
        await self.turn(interaction, 1)

    async def add(self, interaction: discord.Interaction) -> None:
        picker = discord.ui.RoleSelect()
        box = discord.ui.TextInput(max_length=3)

        async def apply() -> str | None:
            role = picker.values[0]
            raw = (box.value or "").strip()
            if not raw.isdigit() or not 1 <= int(raw) <= 100:
                return "**Level** has to be a number from 1 to 100"
            level = int(raw)
            if role.is_default() or role.managed:
                return f"{role.mention} can't be given out"
            if role >= self.guild.me.top_role:
                return f"I can't give {role.mention}, it's above my highest role"
            dangerous = self.bot.perms.has_dangerous_perms(role)
            if dangerous:
                names = ", ".join(f"`{p.replace('_', ' ')}`" for p in dangerous)
                return f"{role.mention} has **dangerous permissions**: {names}"
            rewards = await self.bot.guildsdb.get_level_rewards(str(self.guild.id))
            if any(r["level"] == level for r in rewards):
                return f"Level **{level}** already has a role. Remove it first"
            same = next((r for r in rewards if r["role_id"] == str(role.id)), None)
            if same:
                return f"{role.mention} is already the role for level **{same['level']}**"
            if len(rewards) >= MAX_ROLES:
                return f"You can have up to **{MAX_ROLES}** level roles"
            await self.bot.guildsdb.add_level_reward(str(self.guild.id), str(role.id), level)
            return None

        items = [
            discord.ui.Label(text="Role", description="Members get it when they reach the level", component=picker),
            discord.ui.Label(text="Level", description="From 1 to 100", component=box),
        ]
        await interaction.response.send_modal(MenuForm(self, "Add a Level Role", items, apply))

    async def remove(self, interaction: discord.Interaction) -> None:
        shown = self.rewards[self.page * PAGE_SIZE :][:PAGE_SIZE]
        options = []
        for r in shown:
            role = self.guild.get_role(int(r["role_id"]))
            name = role.name if role else "Deleted role"
            options.append(discord.SelectOption(label=f"Level {r['level']} · {name}"[:100], value=str(r["level"])))
        menu = discord.ui.Select(placeholder="Select a Level Role...", options=options)

        async def apply() -> str | None:
            await self.bot.guildsdb.remove_level_reward(str(self.guild.id), int(menu.values[0]))
            return None

        items = [discord.ui.Label(text="Level Role", description="No longer given for the level", component=menu)]
        await interaction.response.send_modal(MenuForm(self, "Remove a Level Role", items, apply))


class Levels(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _get_leaderboard(self, guild):
        """Get sorted leaderboard for a guild as list of (user_id, xp) tuples."""
        # Get from model (handles Redis/PostgreSQL automatically)
        leaderboard = await self.bot.usersdb.get_leaderboard(str(guild.id), limit=10000)

        if not leaderboard:
            return []

        # Convert to list of tuples for compatibility
        return [(entry["user_id"], entry["xp"]) for entry in leaderboard]

    def _leaderboard_title(self, guild: discord.Guild, leveling: dict | None) -> str:
        custom = leveling.get("leaderboard_title") if leveling else None
        if custom:
            return custom
        return "Level leaderboard"

    async def _send_leaderboard(self, ctx: commands.Context):
        leveling = await self.bot.guildsdb.get_leveling(str(ctx.guild.id))

        if not leveling or not leveling.get("enabled", False):
            return await embeds.warn(ctx, "Leveling is **not enabled** in this server")

        if not ctx.guild.chunked:
            try:
                await asyncio.wait_for(ctx.guild.chunk(), timeout=1.5)
            except Exception:
                log.exception("_send_leaderboard failed")

        leaderboard = await self.bot.usersdb.get_leaderboard(str(ctx.guild.id), limit=250)

        if not leaderboard:
            return await embeds.warn(ctx, "No one has **earned** any XP yet")

        user_data = []
        for entry in leaderboard:
            user_id = entry["user_id"]
            xp = entry["xp"]

            member = ctx.guild.get_member(int(user_id))
            if member:
                user_data.append((discord.utils.escape_markdown(member.name), xp))
            if len(user_data) >= 100:
                break

        if not user_data:
            return await embeds.warn(ctx, "No valid **users** found in the leaderboard")

        def format_entry(idx: int, item: tuple) -> str:
            name, xp = item
            level = get_level_from_xp(xp)
            return f"`{idx}` **{name}** is **Level {level}** (`{xp} XP`)"

        return await embeds.leaderboard(
            ctx=ctx,
            items=user_data,
            title=self._leaderboard_title(ctx.guild, leveling),
            formatter=format_entry,
            empty_message="No one has earned any XP yet",
        )

    @hybrid.command(
        name="level",
        aliases=["lvl", "rank"],
        description="View a member's level and experience",
        syntax="/level [member]",
        example="/level @bob",
        permission="none",
        bot="attach_files",
    )
    @app_commands.describe(member="Whose level to show, leave empty for your own")
    @commands.guild_only()
    async def level(self, ctx: commands.Context, member: discord.Member = None):
        return await self._show_rank(ctx, member)

    @hybrid.group(
        name="levels",
        description="Manage the leveling system",
        syntax="/levels (subcommand)",
        example="/levels leaderboard",
        permission="none",
        bot="attach_files",
        invoke_without_command=True,
    )
    async def levels(self, ctx: commands.Context):
        """Prefix `levels` alone shows your own level, like /level."""
        return await self._show_rank(ctx, None)

    async def _show_rank(self, ctx: commands.Context, member: discord.Member | None = None):
        # Check if leveling is enabled
        leveling = await self.bot.guildsdb.get_leveling(str(ctx.guild.id))

        if not leveling or not leveling.get("enabled", False):
            return await embeds.warn(
                ctx, "Leveling is **not enabled** in this server. An admin can turn it on with `/levels menu`"
            )

        target = member or ctx.author

        if target.bot:
            return await embeds.warn(ctx, "Bots **cannot** have levels")

        # Get user level data for this guild
        xp = await self.bot.usersdb.get_xp(str(target.id), str(ctx.guild.id))
        level_data = {"xp": xp}
        xp = level_data.get("xp", 0)
        level = get_level_from_xp(xp)

        # Calculate progress
        current_level_xp = get_xp_for_level(level)
        next_level_xp = get_xp_for_level(level + 1)
        xp_in_level = xp - current_level_xp
        xp_needed = next_level_xp - current_level_xp

        # Get rank in server
        all_users = await self._get_leaderboard(ctx.guild)
        rank = next((i + 1 for i, (uid, _) in enumerate(all_users) if uid == str(target.id)), len(all_users) + 1)

        # Accent color from top role or default Discord color
        roles = [r for r in target.roles if r.color.to_rgb() != (0, 0, 0)]
        accent_color = roles[-1].color.to_rgb() if roles else (88, 101, 242)

        card_file = await create_rank_card(
            self.bot,
            target,
            rank=rank,
            level=level,
            xp_in_level=xp_in_level,
            xp_needed=xp_needed,
            accent_color=accent_color,
        )
        return await ctx.reply(file=card_file, mention_author=False)

    @levels.group(
        name="leaderboard",
        aliases=["lb", "top"],
        description="View the highest ranking members",
        syntax="{prefix}levels leaderboard",
        example="{prefix}levels leaderboard",
        permission="none",
        bot="none",
        invoke_without_command=True,
    )
    async def levels_leaderboard(self, ctx: commands.Context):
        return await self._send_leaderboard(ctx)

    @levels_leaderboard.command(
        name="view",
        description="View the highest ranking members",
        syntax="/levels leaderboard view",
        example="/levels leaderboard view",
        permission="none",
        bot="none",
    )
    async def levels_leaderboard_view(self, ctx: commands.Context):
        return await self._send_leaderboard(ctx)

    @levels.command(
        name="roles",
        description="View all Level Roles",
        syntax="/levels roles",
        example="/levels roles",
        permission="none",
        bot="none",
        extras={"legacy_name": "levels list"},
    )
    async def levels_roles(self, ctx: commands.Context):
        editable, _ = await self.bot.perms.resolve(ctx.guild, ctx.author, LevelsPanel.permission)
        menu = await LevelRolesMenu(self.bot, ctx.guild, ctx.author.id, editable=editable).load()
        if not menu.rewards and not editable:
            return await embeds.warn(ctx, "No **level roles** have been set up")
        await ctx.send(view=menu, allowed_mentions=discord.AllowedMentions.none())

    @levels.command(
        name="menu",
        description="View the Levels configuration",
        syntax="/levels menu",
        example="/levels menu",
        permission="administrator",
        bot="none",
        extras={"legacy_name": "levels overview"},
    )
    async def levels_overview(self, ctx: commands.Context):
        await open_panel(ctx, LevelsPanel)

    @levels.command(
        name="sync",
        description="Update your members' level roles",
        syntax="{prefix}levels sync",
        example="{prefix}levels sync",
        permission="administrator",
        bot="manage_roles",
    )
    @commands.cooldown(1, 1800, commands.BucketType.guild)
    async def levels_sync(self, ctx: commands.Context):
        leveling = await self.bot.guildsdb.get_leveling(str(ctx.guild.id))

        if not leveling or not leveling.get("enabled", False):
            return await embeds.warn(ctx, "Leveling is **not enabled** in this server")

        rewards = await self.bot.guildsdb.get_level_rewards(str(ctx.guild.id))
        if not rewards:
            return await embeds.warn(ctx, "No **level roles** have been set up")

        msg = await embeds.wait(ctx, "Syncing level roles for all members...")

        synced = 0
        for member in ctx.guild.members:
            if member.bot:
                continue

            xp = await self.bot.usersdb.get_xp(str(member.id), str(ctx.guild.id))
            level = get_level_from_xp(xp)

            roles_to_add = []
            for r in rewards:
                if r["level"] <= level:
                    role = ctx.guild.get_role(int(r["role_id"]))
                    if role and role not in member.roles:
                        if role.managed or role >= ctx.guild.me.top_role or self.bot.perms.has_dangerous_perms(role):
                            continue
                        roles_to_add.append(role)

            if roles_to_add:
                try:
                    await member.add_roles(*roles_to_add, reason="Level sync")
                    synced += 1
                except discord.HTTPException:
                    pass

        return await embeds.success(
            ctx,
            f"Added to **{synced}** members",
            message=msg,
        )

    @levels.command(
        name="reset",
        description="Reset all members' level and XP",
        syntax="{prefix}levels reset",
        example="{prefix}levels reset",
        permission="administrator",
        bot="none",
    )
    async def levels_reset(self, ctx: commands.Context):
        leveling = await self.bot.guildsdb.get_leveling(str(ctx.guild.id))

        if not leveling or not leveling.get("enabled", False):
            return await embeds.warn(ctx, "Leveling is **not enabled** in this server")

        confirmed, message = await embeds.confirm(ctx, "leveling data")
        if not confirmed:
            return

        # Reset all user level data for this guild using dedicated method
        count = await self.bot.usersdb.reset_guild_xp(str(ctx.guild.id))

        # Redis automatically handles leaderboard cache invalidation

        return await embeds.success(
            ctx,
            f"Reset all **leveling data** for this server ({count} entries)",
            message=message,
        )

    @levels.command(
        name="cleanup",
        aliases=["prune"],
        description="Reset level & XP for absent members",
        syntax="{prefix}levels cleanup",
        example="{prefix}levels cleanup",
        permission="administrator",
        bot="none",
    )
    async def levels_cleanup(self, ctx: commands.Context):
        leveling = await self.bot.guildsdb.get_leveling(str(ctx.guild.id))

        if not leveling or not leveling.get("enabled", False):
            return await embeds.warn(ctx, "Leveling is **not enabled** in this server")

        msg = await embeds.wait(ctx, "Cleaning up level data for members who left...")

        # Get all users with XP in this guild
        leaderboard = await self.bot.usersdb.get_leaderboard(str(ctx.guild.id), limit=10000)
        current_members = {str(m.id) for m in ctx.guild.members}

        removed = 0
        for entry in leaderboard:
            user_id = entry["user_id"]
            if user_id not in current_members:
                # User left, remove their XP
                await self.bot.usersdb.set_xp(user_id, str(ctx.guild.id), 0)
                removed += 1

        return await embeds.success(
            ctx,
            f"Cleaned up level data for **{removed}** member(s) who left",
            message=msg,
        )

    @levels.command(
        name="setlevel",
        description="Set a member's level",
        syntax="/levels setlevel (member) (level)",
        example="/levels setlevel @bob 10",
        permission="administrator",
        bot="manage_roles",
    )
    async def setlevel(self, ctx: commands.Context, member: discord.Member = None, level: int = None):
        if not member or level is None:
            return await ctx.invoke(self.bot.get_command("help"), command=ctx.command.qualified_name)

        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        target = result.result

        if target.bot:
            return await embeds.warn(ctx, "You **cannot** set levels for bots")

        if level < 0 or level > 100:
            return await embeds.warn(ctx, "Level must be between **0** and **100**")

        # Check if leveling is enabled
        leveling = await self.bot.guildsdb.get_leveling(str(ctx.guild.id))

        if not leveling or not leveling.get("enabled", False):
            return await embeds.warn(ctx, "Leveling is **not enabled** in this server")

        xp = get_xp_for_level(level)
        await self.bot.usersdb.set_xp(str(target.id), str(ctx.guild.id), xp)

        # Redis automatically handles leaderboard cache invalidation

        # Award roles
        await self._award_level_roles(ctx.guild, target, level)

        return await embeds.success(ctx, f"Set **{target.name}**'s level to **{level}**")

    @levels.command(
        name="setxp",
        description="Set a member's experience",
        syntax="/levels setxp (member) (xp)",
        example="/levels setxp @bob 1000",
        permission="administrator",
        bot="manage_roles",
    )
    async def setxp(self, ctx: commands.Context, member: discord.Member = None, xp: int = None):
        if not member or xp is None:
            return await ctx.invoke(self.bot.get_command("help"), command=ctx.command.qualified_name)

        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        target = result.result

        if target.bot:
            return await embeds.warn(ctx, "You **cannot** set XP for bots")

        if xp < 0:
            return await embeds.warn(ctx, "XP must be **0 or greater**")

        # Check if leveling is enabled
        leveling = await self.bot.guildsdb.get_leveling(str(ctx.guild.id))

        if not leveling or not leveling.get("enabled", False):
            return await embeds.warn(ctx, "Leveling is **not enabled** in this server")

        await self.bot.usersdb.set_xp(str(target.id), str(ctx.guild.id), xp)

        # Redis automatically handles leaderboard cache invalidation

        level = get_level_from_xp(xp)
        await self._award_level_roles(ctx.guild, target, level)

        return await embeds.success(ctx, f"Set **{target.name}**'s XP to **{xp:,}** (Level **{level}**)")

    async def _award_level_roles(self, guild: discord.Guild, member: discord.Member, level: int):
        """Award level roles to a member."""
        leveling = await self.bot.guildsdb.get_leveling(str(guild.id))
        rewards = await self.bot.guildsdb.get_level_rewards(str(guild.id))
        stack_roles = leveling.get("stack_roles", True) if leveling else True

        if stack_roles:
            # Add all roles up to current level
            roles_to_add = []
            for r in rewards:
                if r["level"] <= level:
                    role = guild.get_role(int(r["role_id"]))
                    if role and role not in member.roles:
                        if role.managed or role >= guild.me.top_role or self.bot.perms.has_dangerous_perms(role):
                            continue
                        roles_to_add.append(role)

            if roles_to_add:
                try:
                    await member.add_roles(*roles_to_add, reason=f"Reached level {level}")
                except discord.HTTPException:
                    return
                await logs.role_change(self.bot, member, "level_role", roles_to_add)
        else:
            # Only keep the highest level role
            roles_to_add = []
            roles_to_remove = []
            highest_reward = None

            for r in sorted(rewards, key=lambda x: x["level"], reverse=True):
                role = guild.get_role(int(r["role_id"]))
                if not role:
                    continue

                if r["level"] <= level:
                    if highest_reward is None:
                        highest_reward = role
                        if role not in member.roles:
                            if not (
                                role.managed or role >= guild.me.top_role or self.bot.perms.has_dangerous_perms(role)
                            ):
                                roles_to_add.append(role)
                    else:
                        if role in member.roles:
                            roles_to_remove.append(role)

            try:
                if roles_to_add:
                    await member.add_roles(*roles_to_add, reason=f"Reached level {level}")
                if roles_to_remove:
                    await member.remove_roles(*roles_to_remove, reason="Level role cleanup (stack disabled)")
            except discord.HTTPException:
                return
            await logs.role_change(self.bot, member, "level_role", roles_to_add)
            await logs.role_change(self.bot, member, "level_role", roles_to_remove, given=False)


async def setup(bot: commands.Bot):
    await bot.add_cog(Levels(bot))
