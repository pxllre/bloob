import logging

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from handlers.parser import parse_message_flags
from utils import slash
from utils.constants import emote
from utils.setup import hybrid

log = logging.getLogger(__name__)


def _award_role(guild: discord.Guild, data: dict | None) -> discord.Role | None:
    try:
        return guild.get_role(int(data["boost_award"])) if data and data.get("boost_award") else None
    except (ValueError, TypeError):
        return None


def boost_award_problem(guild: discord.Guild, role: discord.Role, member: discord.Member) -> str | None:
    """Why `member` can't make `role` the boost award role (/boosts award and the dashboard's Boosts page)."""
    if role.is_default():
        return "You cannot use the **@everyone** role"
    if role.managed:
        return f"{role.mention} is **managed by an integration** and cannot be assigned"
    if role >= guild.me.top_role:
        return f"{role.mention} is **higher than or equal** to my top role"
    if role >= member.top_role and member.id != guild.owner_id:
        return f"{role.mention} is **higher than or equal** to your top role"
    return None


async def set_boost_award(bot, guild: discord.Guild, role: discord.Role | None) -> dict:
    """Save the boost award role (None clears it), give it to every booster, take it from everyone else, and take the
    previous award role back. Returns the previous role and how many members each step changed."""
    if not guild.chunked:
        try:
            await guild.chunk()
        except Exception:
            log.exception("set_boost_award: chunk failed")
    old_role = _award_role(guild, await bot.guildsdb.get(str(guild.id)))
    await bot.guildsdb.update(str(guild.id), boost_award=str(role.id) if role else None)
    done = {"old": old_role, "awarded": 0, "removed": 0, "old_removed": 0}

    async def change(member: discord.Member, add: bool, target: discord.Role, reason: str, key: str):
        try:
            await (member.add_roles if add else member.remove_roles)(target, reason=reason)
            done[key] += 1
        except discord.HTTPException:
            pass

    if role:
        # Retroactively award role to existing boosters in the server
        for member in [m for m in guild.members if m.premium_since is not None and role not in m.roles]:
            await change(member, True, role, "Boost award role configured", "awarded")
    # Remove the previous award role (all of it when the award is cleared)
    if old_role and old_role != role and old_role < guild.me.top_role:
        reason = "Boost award role changed" if role else "Boost award role removed"
        for member in list(old_role.members):
            await change(member, False, old_role, reason, "old_removed")
    if role:
        # Remove award role from non-boosters who currently have it
        for member in [m for m in role.members if m.premium_since is None]:
            await change(member, False, role, "Boost award: Member is not boosting", "removed")
    return done


class GreetForm(discord.ui.Modal):
    """Add a message, or edit `entry`. Picking another channel moves it."""

    def __init__(self, view: "GreetMenuView", entry: dict | None = None):
        super().__init__(title=f"{'Edit' if entry else 'Add'} {view.singular} Message")
        entry = entry or {}
        self.menu_view = view
        self.old_channel_id = entry.get("channel_id")

        self.channel = discord.ui.ChannelSelect(
            channel_types=[discord.ChannelType.text, discord.ChannelType.news, discord.ChannelType.public_thread],
            default_values=[discord.Object(self.old_channel_id)] if self.old_channel_id else [],
            required=True,
        )
        self.add_item(discord.ui.Label(text="Channel", component=self.channel))
        self.add_item(
            discord.ui.TextDisplay(
                "**Variable**\n-# `{user.mention}` `{user.name}` `{user.nick}` `{guild.name}` `{guild.count}` "
                "`{guild.icon}` and [more here](https://docs.bloob.lol/resources/scripting/variables)"
            )
        )
        self.message = discord.ui.TextInput(
            style=discord.TextStyle.paragraph,
            default=entry.get("message"),
            placeholder=f"{view.singular} {{user.mention}}",
            max_length=2000,
        )
        self.add_item(discord.ui.Label(text="Message", component=self.message))
        sd = entry.get("self_destruct")
        self.destruct = discord.ui.TextInput(default=str(sd) if sd else None, max_length=2, required=False)
        self.add_item(
            discord.ui.Label(
                text="Self Destruct",
                description="Seconds until each message deletes itself (max 60, min 3)",
                component=self.destruct,
            )
        )
        self.pingable = discord.ui.Checkbox(default=bool(entry.get("allow_mentions")))
        self.add_item(
            discord.ui.Label(text="Pingable", description="Allow the message to ping roles", component=self.pingable)
        )

    async def on_submit(self, interaction: discord.Interaction):
        raw_sd = self.destruct.value.strip()
        if raw_sd and not raw_sd.isdigit():
            return await interaction.response.send_message(
                view=embeds.interaction_card("Self Destruct must be a number from 3 to 60", level="warn"),
                ephemeral=True,
            )
        sd_val = max(3, min(int(raw_sd), 60)) if raw_sd else None
        channel_id = self.channel.values[0].id
        if self.old_channel_id and self.old_channel_id != channel_id:
            await self.menu_view.delete_entry(self.old_channel_id)
        await self.menu_view.save_entry(channel_id, self.message.value.strip(), sd_val, self.pingable.value)
        await self.menu_view.reload_and_edit(interaction, select_channel_id=channel_id)


class GreetMenuView(discord.ui.LayoutView):
    """Interactive Components v2 menu for Welcome, Goodbye, and Boost messages."""

    def __init__(
        self,
        bot: commands.Bot,
        guild: discord.Guild,
        author_id: int,
        kind: str,
        entries: list[dict],
        accent_colour: int | None = None,
    ):
        super().__init__(timeout=180.0)
        self.bot = bot
        self.guild = guild
        self.author_id = author_id
        self.kind = kind  # "welcome" | "goodbye" | "boosts"
        self.entries = entries
        self.index = 0
        self.accent_colour = accent_colour
        self.title = {"welcome": "Welcome Messages", "goodbye": "Goodbye Messages", "boosts": "Boost Messages"}[kind]
        self.singular = {"welcome": "Welcome", "goodbye": "Goodbye", "boosts": "Boost"}[kind]
        self._render()

    async def _fetch_entries(self) -> list[dict]:
        gid = str(self.guild.id)
        if self.kind == "welcome":
            return await self.bot.guildsdb.get_welcomes(gid)
        if self.kind == "goodbye":
            return await self.bot.guildsdb.get_leaves(gid)
        return await self.bot.guildsdb.get_boosts(gid)

    async def save_entry(
        self, channel_id: int, message: str, self_destruct: int | None, allow_mentions: bool = False
    ) -> None:
        gid = str(self.guild.id)
        if self.kind == "welcome":
            await self.bot.guildsdb.remove_welcome(gid, channel_id)
            await self.bot.guildsdb.add_welcome(
                gid, channel_id, message, allow_mentions=allow_mentions, self_destruct=self_destruct
            )
        elif self.kind == "goodbye":
            await self.bot.guildsdb.remove_leave(gid, channel_id)
            await self.bot.guildsdb.add_leave(
                gid, channel_id, message, allow_mentions=allow_mentions, self_destruct=self_destruct
            )
        else:
            await self.bot.guildsdb.remove_boost(gid, channel_id)
            await self.bot.guildsdb.add_boost(
                gid, channel_id, message, allow_mentions=allow_mentions, self_destruct=self_destruct
            )

    async def delete_entry(self, channel_id: int) -> None:
        gid = str(self.guild.id)
        if self.kind == "welcome":
            await self.bot.guildsdb.remove_welcome(gid, channel_id)
        elif self.kind == "goodbye":
            await self.bot.guildsdb.remove_leave(gid, channel_id)
        else:
            await self.bot.guildsdb.remove_boost(gid, channel_id)

    async def reload_and_edit(self, interaction: discord.Interaction, select_channel_id: int | None = None) -> None:
        self.entries = await self._fetch_entries()
        if select_channel_id is not None:
            for idx, e in enumerate(self.entries):
                if e["channel_id"] == select_channel_id:
                    self.index = idx
                    break
        if self.entries:
            self.index = max(0, min(self.index, len(self.entries) - 1))
        else:
            self.index = 0
        self._render()
        await interaction.response.edit_message(view=self)

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                view=embeds.interaction_card("Only the person who opened this menu can use it.", level="warn"),
                ephemeral=True,
            )
            return False
        return True

    def _render(self) -> None:
        self.clear_items()
        container = discord.ui.Container(accent_colour=self.accent_colour)

        total = len(self.entries)
        counter = f"{self.index + 1}/{total} messages" if total else "0 messages"
        container.add_item(discord.ui.TextDisplay(f"### {emote.bloob} {self.title}\n-# {counter}"))
        container.add_item(discord.ui.Separator())

        if total:
            entry = self.entries[self.index]
            ch_id = entry["channel_id"]
            raw = entry.get("message") or ""
            msg_type = "Embed" if ("{embed}" in raw or "{container}" in raw) else "Text"
            sd = entry.get("self_destruct")
            sd_str = f"{sd}s" if sd else "Never"

            edit_btn = discord.ui.Button(emoji=emote.pencil, style=discord.ButtonStyle.secondary)

            async def _on_edit(interaction: discord.Interaction):
                if not await self._guard(interaction):
                    return
                await interaction.response.send_modal(GreetForm(self, entry))

            edit_btn.callback = _on_edit

            container.add_item(
                discord.ui.Section(
                    discord.ui.TextDisplay(f"<#{ch_id}>\n**Message**: {msg_type}\n**Self Destruct**: {sd_str}"),
                    accessory=edit_btn,
                )
            )
        else:
            container.add_item(discord.ui.TextDisplay("No messages configured yet. Click **Add** below to create one."))

        container.add_item(discord.ui.Separator())

        prev_btn = discord.ui.Button(emoji=emote.nav_left, style=discord.ButtonStyle.secondary, disabled=total <= 1)
        add_btn = discord.ui.Button(label="Add", style=discord.ButtonStyle.secondary, disabled=total >= 10)
        preview_btn = discord.ui.Button(label="Messages", style=discord.ButtonStyle.secondary, disabled=total == 0)
        remove_btn = discord.ui.Button(label="Remove", style=discord.ButtonStyle.secondary, disabled=total == 0)
        next_btn = discord.ui.Button(emoji=emote.nav_right, style=discord.ButtonStyle.secondary, disabled=total <= 1)

        async def _prev(interaction: discord.Interaction):
            if not await self._guard(interaction):
                return
            self.index = (self.index - 1) % len(self.entries)
            self._render()
            await interaction.response.edit_message(view=self)

        async def _next(interaction: discord.Interaction):
            if not await self._guard(interaction):
                return
            self.index = (self.index + 1) % len(self.entries)
            self._render()
            await interaction.response.edit_message(view=self)

        async def _add(interaction: discord.Interaction):
            if not await self._guard(interaction):
                return
            await interaction.response.send_modal(GreetForm(self))

        async def _preview(interaction: discord.Interaction):
            if not await self._guard(interaction):
                return
            entry = self.entries[self.index]
            raw = entry.get("message") or ""
            await interaction.response.send_message(
                f"**Channel:** <#{entry['channel_id']}>\n```\n{raw[:1900]}\n```",
                ephemeral=True,
            )

        async def _remove(interaction: discord.Interaction):
            if not await self._guard(interaction):
                return
            entry = self.entries[self.index]
            await self.delete_entry(entry["channel_id"])
            await self.reload_and_edit(interaction)

        prev_btn.callback = _prev
        add_btn.callback = _add
        preview_btn.callback = _preview
        remove_btn.callback = _remove
        next_btn.callback = _next

        container.add_item(discord.ui.ActionRow(prev_btn, add_btn, preview_btn, remove_btn, next_btn))
        self.add_item(container)


class Greet(commands.Cog):
    """Welcome, leave, boost, and ping-on-join configuration."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.group(
        name="welcome",
        description="Manage welcome messages for new members",
        syntax="{prefix}welcome (subcommand)",
        example="{prefix}welcome add #channel {user} joined!",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
    )
    async def welcome(self, ctx: commands.Context):
        return await ctx.invoke(self.welcome_list)

    @welcome.command(
        name="add",
        description="Add a welcome message for a channel",
        syntax="{prefix}welcome add (channel) (message) (para)",
        example="{prefix}welcome add #welcome Welcome {user}! --mention",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(channel="The channel to send welcome messages", message="The welcome message")
    async def welcome_add(
        self, ctx: commands.Context, channel: discord.TextChannel | discord.Thread = None, *, message: str = None
    ):
        if not channel or not message:
            return await ctx.invoke(self.bot.get_command("help"), command=ctx.command.qualified_name)

        # Find the channel
        result = await self.bot.find.messagechannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        channel = result.result

        flags = parse_message_flags(message)
        clean_message = flags["message"]

        if len(clean_message) > 2000:
            return await embeds.warn(ctx, "Message must be **2000 characters or less**")

        welcomes = await self.bot.guildsdb.get_welcomes(str(ctx.guild.id))

        # Check if channel already has a welcome
        existing = next((w for w in welcomes if w["channel_id"] == channel.id), None)
        if existing:
            return await embeds.warn(ctx, f"{channel.mention} already has a **welcome message**. Remove it first")

        if len(welcomes) >= 10:
            return await embeds.warn(ctx, "You have reached the **maximum** of **10 welcome messages**")

        await self.bot.guildsdb.add_welcome(
            str(ctx.guild.id),
            channel.id,
            clean_message,
            allow_mentions=flags["mention"],
            self_destruct=flags["self_destruct"],
        )

        return await embeds.success(ctx, f"Added welcome message to {channel.mention}")

    @welcome.command(
        name="remove",
        description="Remove a welcome message from a channel",
        syntax="{prefix}welcome remove (channel)",
        example="{prefix}welcome remove #welcome",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(channel="The channel to remove welcome message from")
    async def welcome_remove(self, ctx: commands.Context, channel: discord.TextChannel | discord.Thread = None):
        if not channel:
            return await ctx.invoke(self.bot.get_command("help"), command=ctx.command.qualified_name)

        # Find the channel
        result = await self.bot.find.messagechannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        channel = result.result

        removed = await self.bot.guildsdb.remove_welcome(str(ctx.guild.id), channel.id)
        if not removed:
            return await embeds.warn(ctx, f"{channel.mention} doesn't have a **welcome message**")

        return await embeds.success(ctx, f"Removed welcome message from {channel.mention}")

    @welcome.command(
        name="list",
        description="List all welcome messages",
        syntax="{prefix}welcome list",
        example="{prefix}welcome list",
        permission="manage_guild",
        bot="none",
    )
    async def welcome_list(self, ctx: commands.Context):
        welcomes = await self.bot.guildsdb.get_welcomes(str(ctx.guild.id))

        # Filter out deleted channels and clean up stale entries
        valid_channels = []
        for w in welcomes:
            channel = await self.bot.find.resolve_message_channel(ctx.guild, w["channel_id"])
            if channel:
                valid_channels.append(channel)
            else:
                # Remove stale entry
                await self.bot.guildsdb.remove_welcome(str(ctx.guild.id), w["channel_id"])

        def format_welcome(idx: int, channel) -> str:
            return f"{idx}. {channel.mention}"

        return await embeds.list_paginated(
            ctx=ctx,
            items=valid_channels,
            title=f"Welcome Messages in {ctx.guild.name}",
            formatter=format_welcome,
            empty_message="This server doesn't have any **welcome messages** set",
        )

    @welcome.command(
        name="view",
        description="View a welcome message for a channel",
        syntax="{prefix}welcome view (channel)",
        example="{prefix}welcome view #welcome",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(channel="The channel to view welcome message for")
    async def welcome_view(self, ctx: commands.Context, channel: discord.TextChannel | discord.Thread = None):
        if not channel:
            return await ctx.invoke(self.bot.get_command("help"), command=ctx.command.qualified_name)

        # Find the channel
        result = await self.bot.find.messagechannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        channel = result.result

        welcomes = await self.bot.guildsdb.get_welcomes(str(ctx.guild.id))

        existing = next((w for w in welcomes if w["channel_id"] == channel.id), None)
        if not existing:
            return await embeds.warn(ctx, f"{channel.mention} doesn't have a **welcome message**")

        # Send the actual message/embed using embedparser.send (simulates member join)
        try:
            await self.bot.embedparser.send(ctx.channel, existing["message"], ctx.author)
            if ctx.interaction is not None and not ctx.interaction.response.is_done():
                await ctx.send(view=embeds.interaction_card("Preview sent above.", level="success"), ephemeral=True)
        except (discord.HTTPException, AttributeError):
            await ctx.send(existing["message"])

    @welcome.command(
        name="menu",
        description="Manage welcome messages",
        syntax="/setup welcome menu",
        example="/setup welcome menu",
        permission="manage_guild",
        bot="none",
    )
    async def welcome_menu(self, ctx: commands.Context):
        entries = await self.bot.guildsdb.get_welcomes(str(ctx.guild.id))
        accent = await embeds.getcolor(ctx)
        view = GreetMenuView(self.bot, ctx.guild, ctx.author.id, "welcome", entries, accent_colour=accent)
        await ctx.send(view=view)

    @hybrid.group(
        name="leave",
        description="Manage leave messages for departing members",
        syntax="{prefix}leave (subcommand)",
        example="{prefix}leave add #channel {user} left!",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
    )
    async def leave(self, ctx: commands.Context):
        return await ctx.invoke(self.leave_list)

    @leave.command(
        name="add",
        description="Add a goodbye message for a channel",
        syntax="{prefix}leave add (channel) (message) (para)",
        example="{prefix}leave add #goodbye Goodbye {user}! --mention",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(channel="The channel to send leave messages", message="The leave message")
    async def leave_add(
        self, ctx: commands.Context, channel: discord.TextChannel | discord.Thread = None, *, message: str = None
    ):
        if not channel or not message:
            return await ctx.invoke(self.bot.get_command("help"), command=ctx.command.qualified_name)

        # Find the channel
        result = await self.bot.find.messagechannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        channel = result.result

        flags = parse_message_flags(message)
        clean_message = flags["message"]

        if len(clean_message) > 2000:
            return await embeds.warn(ctx, "Message must be **2000 characters or less**")

        leaves = await self.bot.guildsdb.get_leaves(str(ctx.guild.id))

        existing = next((l for l in leaves if l["channel_id"] == channel.id), None)
        if existing:
            return await embeds.warn(ctx, f"{channel.mention} already has a **leave message**. Remove it first")

        if len(leaves) >= 10:
            return await embeds.warn(ctx, "You have reached the **maximum** of **10 leave messages**")

        await self.bot.guildsdb.add_leave(
            str(ctx.guild.id),
            channel.id,
            clean_message,
            allow_mentions=flags["mention"],
            self_destruct=flags["self_destruct"],
        )

        return await embeds.success(ctx, f"Added leave message to {channel.mention}")

    @leave.command(
        name="remove",
        description="Remove a goodbye message from a channel",
        syntax="{prefix}leave remove (channel)",
        example="{prefix}leave remove #goodbye",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(channel="The channel to remove leave message from")
    async def leave_remove(self, ctx: commands.Context, channel: discord.TextChannel | discord.Thread = None):
        if not channel:
            return await ctx.invoke(self.bot.get_command("help"), command=ctx.command.qualified_name)

        # Find the channel
        result = await self.bot.find.messagechannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        channel = result.result

        removed = await self.bot.guildsdb.remove_leave(str(ctx.guild.id), channel.id)
        if not removed:
            return await embeds.warn(ctx, f"{channel.mention} doesn't have a **leave message**")

        return await embeds.success(ctx, f"Removed leave message from {channel.mention}")

    @leave.command(
        name="list",
        description="List all leave messages",
        syntax="{prefix}leave list",
        example="{prefix}leave list",
        permission="manage_guild",
        bot="none",
    )
    async def leave_list(self, ctx: commands.Context):
        leaves = await self.bot.guildsdb.get_leaves(str(ctx.guild.id))

        # Filter out deleted channels and clean up stale entries
        valid_channels = []
        for l in leaves:
            channel = await self.bot.find.resolve_message_channel(ctx.guild, l["channel_id"])
            if channel:
                valid_channels.append(channel)
            else:
                await self.bot.guildsdb.remove_leave(str(ctx.guild.id), l["channel_id"])

        def format_leave(idx: int, channel) -> str:
            return f"{idx}. {channel.mention}"

        return await embeds.list_paginated(
            ctx=ctx,
            items=valid_channels,
            title=f"Leave Messages in {ctx.guild.name}",
            formatter=format_leave,
            empty_message="This server doesn't have any **leave messages** set",
        )

    @leave.command(
        name="view",
        description="View a leave message for a channel",
        syntax="{prefix}leave view (channel)",
        example="{prefix}leave view #goodbye",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(channel="The channel to view leave message for")
    async def leave_view(self, ctx: commands.Context, channel: discord.TextChannel | discord.Thread = None):
        if not channel:
            return await ctx.invoke(self.bot.get_command("help"), command=ctx.command.qualified_name)

        # Find the channel
        result = await self.bot.find.messagechannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        channel = result.result

        leaves = await self.bot.guildsdb.get_leaves(str(ctx.guild.id))

        existing = next((l for l in leaves if l["channel_id"] == channel.id), None)
        if not existing:
            return await embeds.warn(ctx, f"{channel.mention} doesn't have a **leave message**")

        # Send the actual message/embed using embedparser.send (simulates member leave)
        try:
            await self.bot.embedparser.send(ctx.channel, existing["message"], ctx.author)
            if ctx.interaction is not None and not ctx.interaction.response.is_done():
                await ctx.send(view=embeds.interaction_card("Preview sent above.", level="success"), ephemeral=True)
        except Exception:
            await ctx.send(existing["message"])

    @leave.command(
        name="menu",
        description="Manage goodbye messages",
        syntax="/setup goodbye menu",
        example="/setup goodbye menu",
        permission="manage_guild",
        bot="none",
    )
    async def leave_menu(self, ctx: commands.Context):
        entries = await self.bot.guildsdb.get_leaves(str(ctx.guild.id))
        accent = await embeds.getcolor(ctx)
        view = GreetMenuView(self.bot, ctx.guild, ctx.author.id, "goodbye", entries, accent_colour=accent)
        await ctx.send(view=view)

    @hybrid.group(
        name="boost",
        description="Manage boost messages for server boosters",
        syntax="{prefix}boost (subcommand)",
        example="{prefix}boost add #channel Thanks for boosting {user}!",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
    )
    async def boost(self, ctx: commands.Context):
        return await ctx.invoke(self.boost_list)

    @boost.command(
        name="add",
        description="Add a boost message to a channel",
        syntax="{prefix}boost add (channel) (message) (para)",
        example="{prefix}boost add #boosts Thanks {user} for boosting! --mention",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(channel="The channel to send boost messages", message="The boost message")
    async def boost_add(
        self, ctx: commands.Context, channel: discord.TextChannel | discord.Thread = None, *, message: str = None
    ):
        if not channel or not message:
            return await ctx.invoke(self.bot.get_command("help"), command=ctx.command.qualified_name)

        # Find the channel
        result = await self.bot.find.messagechannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        channel = result.result

        flags = parse_message_flags(message)
        clean_message = flags["message"]

        if len(clean_message) > 2000:
            return await embeds.warn(ctx, "Message must be **2000 characters or less**")

        boosts = await self.bot.guildsdb.get_boosts(str(ctx.guild.id))

        existing = next((b for b in boosts if b["channel_id"] == channel.id), None)
        if existing:
            return await embeds.warn(ctx, f"{channel.mention} already has a **boost message**. Remove it first")

        if len(boosts) >= 10:
            return await embeds.warn(ctx, "You have reached the **maximum** of **10 boost messages**")

        await self.bot.guildsdb.add_boost(
            str(ctx.guild.id),
            channel.id,
            clean_message,
            allow_mentions=flags["mention"],
            self_destruct=flags["self_destruct"],
        )

        return await embeds.success(ctx, f"Added boost message to {channel.mention}")

    @boost.command(
        name="remove",
        description="Remove a boost message from a channel",
        syntax="{prefix}boost remove (channel)",
        example="{prefix}boost remove #boosts",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(channel="The channel to remove boost message from")
    async def boost_remove(self, ctx: commands.Context, channel: discord.TextChannel | discord.Thread = None):
        if not channel:
            return await ctx.invoke(self.bot.get_command("help"), command=ctx.command.qualified_name)

        # Find the channel
        result = await self.bot.find.messagechannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        channel = result.result

        removed = await self.bot.guildsdb.remove_boost(str(ctx.guild.id), channel.id)
        if not removed:
            return await embeds.warn(ctx, f"{channel.mention} doesn't have a **boost message**")

        return await embeds.success(ctx, f"Removed boost message from {channel.mention}")

    @boost.command(
        name="list",
        description="List all boost messages",
        syntax="{prefix}boost list",
        example="{prefix}boost list",
        permission="manage_guild",
        bot="none",
    )
    async def boost_list(self, ctx: commands.Context):
        boosts = await self.bot.guildsdb.get_boosts(str(ctx.guild.id))

        # Filter out deleted channels and clean up stale entries
        valid_channels = []
        for b in boosts:
            channel = await self.bot.find.resolve_message_channel(ctx.guild, b["channel_id"])
            if channel:
                valid_channels.append(channel)
            else:
                await self.bot.guildsdb.remove_boost(str(ctx.guild.id), b["channel_id"])

        def format_boost(idx: int, channel) -> str:
            return f"{idx}. {channel.mention}"

        return await embeds.list_paginated(
            ctx=ctx,
            items=valid_channels,
            title=f"Boost Messages in {ctx.guild.name}",
            formatter=format_boost,
            empty_message="This server doesn't have any **boost messages** set",
        )

    @boost.command(
        name="view",
        description="View a boost message for a channel",
        syntax="{prefix}boost view (channel)",
        example="{prefix}boost view #boosts",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(channel="The channel to view boost message for")
    async def boost_view(self, ctx: commands.Context, channel: discord.TextChannel | discord.Thread = None):
        if not channel:
            return await ctx.invoke(self.bot.get_command("help"), command=ctx.command.qualified_name)

        # Find the channel
        result = await self.bot.find.messagechannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        channel = result.result

        boosts = await self.bot.guildsdb.get_boosts(str(ctx.guild.id))

        existing = next((b for b in boosts if b["channel_id"] == channel.id), None)
        if not existing:
            return await embeds.warn(ctx, f"{channel.mention} doesn't have a **boost message**")

        # Send the actual message/embed using embedparser.send (simulates member boost)
        try:
            raw_msg = existing["message"]
            user_boosts = await self.bot.usersdb.get_user_boost_count(str(ctx.guild.id), str(ctx.author.id))
            preview_count = max(1, user_boosts)
            preview_msg = raw_msg.replace("{boost.count}", str(preview_count)).replace(
                "{user.boost_count}", str(preview_count)
            )
            preview_msg = preview_msg.replace("{guild.boost_count}", str(ctx.guild.premium_subscription_count or 0))
            await self.bot.embedparser.send(ctx.channel, preview_msg, ctx.author)
            if ctx.interaction is not None and not ctx.interaction.response.is_done():
                await ctx.send(view=embeds.interaction_card("Preview sent above.", level="success"), ephemeral=True)
        except (discord.HTTPException, AttributeError):
            await ctx.send(existing["message"])

    @boost.command(
        name="menu",
        description="Manage boost messages",
        syntax="/setup boosts menu",
        example="/setup boosts menu",
        permission="manage_guild",
        bot="none",
    )
    async def boost_menu(self, ctx: commands.Context):
        entries = await self.bot.guildsdb.get_boosts(str(ctx.guild.id))
        accent = await embeds.getcolor(ctx)
        view = GreetMenuView(self.bot, ctx.guild, ctx.author.id, "boosts", entries, accent_colour=accent)
        await ctx.send(view=view)

    @boost.command(
        name="award",
        description="Manage the boost award role",
        syntax="{prefix}boost award (role)",
        example="{prefix}boost award premium",
        permission="manage_guild",
        bot="manage_roles",
    )
    @app_commands.describe(role="The role to award to boosters, or 'remove' to clear")
    async def boost_award(self, ctx: commands.Context, *, role: str = None):
        if not role:
            # Show current award role
            data = await self.bot.guildsdb.get(str(ctx.guild.id))
            award_id = data.get("boost_award") if data else None

            if not award_id:
                return await embeds.warn(ctx, "No **boost award role** has been set")

            role_obj = None
            try:
                role_obj = ctx.guild.get_role(int(award_id))
            except (ValueError, TypeError):
                pass

            if not role_obj:
                return await embeds.warn(ctx, "The configured award role **no longer exists**")

            return await embeds.success(ctx, f"Boosters receive {role_obj.mention}")

        if not ctx.guild.chunked:
            try:
                await ctx.guild.chunk()
            except Exception:
                log.exception("boost_award failed")

        if role.lower() == "remove":
            data = await self.bot.guildsdb.get(str(ctx.guild.id))
            old_role = _award_role(ctx.guild, data)
            if not (data and data.get("boost_award")):
                return await embeds.warn(ctx, "No **boost award role** has been set")

            members_with_role = len(old_role.members) if old_role else 0
            count_str = (
                f" (removing from **{members_with_role}** member{'s' if members_with_role != 1 else ''})"
                if members_with_role
                else ""
            )
            loading_msg = await embeds.wait(ctx, f"Removing the **boost award role**{count_str}...")
            done = await set_boost_award(self.bot, ctx.guild, None)
            removed_count = done["old_removed"]
            if removed_count > 0 and old_role:
                return await embeds.success(
                    ctx,
                    f"Removed the **boost award role** (removed {old_role.mention} from **{removed_count}** member{'s' if removed_count != 1 else ''})",
                    message=loading_msg,
                )
            return await embeds.success(ctx, "Removed the **boost award role**", message=loading_msg)

        # Set award role
        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role_obj = result.result
        problem = boost_award_problem(ctx.guild, role_obj, ctx.author)
        if problem:
            return await embeds.warn(ctx, problem)

        boosters = len([m for m in ctx.guild.members if m.premium_since is not None])
        booster_count_str = f" (syncing **{boosters}** booster{'s' if boosters != 1 else ''})" if boosters else ""
        loading_msg = await embeds.wait(
            ctx, f"Configuring boost award role for {role_obj.mention}{booster_count_str}..."
        )
        done = await set_boost_award(self.bot, ctx.guild, role_obj)
        awarded_count, removed_non_booster_count = done["awarded"], done["removed"]
        removed_old_count, old_role = done["old_removed"], done["old"]

        details = []
        if awarded_count > 0:
            details.append(f"awarded to **{awarded_count}** current booster{'s' if awarded_count != 1 else ''}")
        if removed_non_booster_count > 0:
            details.append(
                f"removed from **{removed_non_booster_count}** non-booster{'s' if removed_non_booster_count != 1 else ''}"
            )
        if removed_old_count > 0 and old_role:
            details.append(
                f"removed {old_role.mention} from **{removed_old_count}** member{'s' if removed_old_count != 1 else ''}"
            )

        detail_text = f" ({', '.join(details)})" if details else ""
        return await embeds.success(
            ctx, f"Boosters will now receive {role_obj.mention}{detail_text}", message=loading_msg
        )


async def setup(bot: commands.Bot):
    cog = Greet(bot)
    slash.mount(bot, cog, "setup", {"welcome": "welcome", "leave": "goodbye", "boost": "boosts"})
    await bot.add_cog(cog)
