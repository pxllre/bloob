import asyncio
import logging

import discord
import embeds.embed as embeds
from discord.ext import commands
from embeds.views import not_for_you
from services import logs
from utils.setup import emote, hybrid
from utils.voicemaster import channel_name, lock_role, region_name, region_options

log = logging.getLogger(__name__)

VM_BUTTON_STYLE = discord.ButtonStyle.secondary


async def vm_log(bot, event: str, channel: discord.VoiceChannel, user: discord.Member, text: str) -> None:
    """Post a VoiceMaster event to Server Logs."""
    body = f"{channel.mention} {text} {user.mention}"
    await logs.post(bot, channel.guild, event, logs.EVENT_LABELS[event], body, user_id=user.id, members=[user])


def create_voicemaster_panel(bot: commands.Bot) -> "VoiceMasterPanel":
    """The VoiceMaster interface (Components V2). Send it with `channel.send(view=...)`."""
    return VoiceMasterPanel(bot)


async def _safe_get_moderators(bot: commands.Bot, guild_id: str | int) -> list:
    if not bot.guildsdb:
        return []
    getter = getattr(bot.guildsdb, "get_voicemaster_moderators", None)
    if not getter or not callable(getter):
        return []
    try:
        res = getter(str(guild_id))
        if asyncio.iscoroutine(res):
            res = await res
        return res if isinstance(res, (list, tuple, set)) else []
    except Exception:
        return []


async def _safe_is_moderator(bot: commands.Bot, member) -> bool:
    if not bot.guildsdb or not member:
        return False
    checker = getattr(bot.guildsdb, "is_voicemaster_moderator", None)
    if not checker or not callable(checker):
        return False
    try:
        res = checker(member)
        if asyncio.iscoroutine(res):
            res = await res
        return bool(res)
    except Exception:
        return False


async def _ensure_moderator_permissions(bot: commands.Bot, guild: discord.Guild | None, channel: discord.VoiceChannel):
    """Ensure voicemaster moderator roles have bypass permissions on the channel."""
    if not guild:
        return
    mod_role_ids = await _safe_get_moderators(bot, guild.id)
    for mod_role_id in mod_role_ids:
        mod_role = guild.get_role(mod_role_id)
        if mod_role:
            try:
                await channel.set_permissions(
                    mod_role,
                    overwrite=discord.PermissionOverwrite(connect=True, view_channel=True, move_members=True),
                )
            except (discord.Forbidden, discord.HTTPException):
                pass


async def _lock_role(bot: commands.Bot, guild: discord.Guild) -> discord.Role:
    """The role lock/hide shut out (the server's Lock Role, or @everyone)."""
    return lock_role(guild, await bot.guildsdb.get_voicemaster(str(guild.id)))


async def _keep_members_in(channel: discord.VoiceChannel) -> None:
    """Let everyone already in the channel keep seeing and joining it.

    Lock and hide deny the Lock Role, which would also shut out the owner and
    whoever is inside (they'd lose the channel or couldn't rejoin after a drop).
    """
    for member in channel.members:
        overwrite = channel.overwrites_for(member)
        if overwrite.connect and overwrite.view_channel:
            continue
        overwrite.update(connect=True, view_channel=True)
        try:
            await channel.set_permissions(
                member, overwrite=overwrite, reason="VoiceMaster: keep members already in the channel"
            )
        except discord.HTTPException:
            pass


async def get_owned_channel(
    bot: commands.Bot,
    interaction: discord.Interaction,
) -> discord.VoiceChannel | None:
    user = interaction.user
    if not isinstance(user, discord.Member) and interaction.guild:
        user = interaction.guild.get_member(user.id) or user
    voice = getattr(user, "voice", None)
    if not voice or not voice.channel:
        return None

    channel_data = await bot.guildsdb.get_voicemaster_channel(str(interaction.guild.id), voice.channel.id)
    if channel_data:
        if channel_data.get("owner_id") == user.id:
            return voice.channel
        if await _safe_is_moderator(bot, user):
            return voice.channel
    return None


# Panel buttons in order, three rows of three (VM_PANEL_ROW). custom_id is `vm_<action>`; lock/unlock/
# ghost/unghost/claim/increase/decrease keep the IDs older panels used.
VM_PANEL_ROW = 3
VM_PANEL_BUTTONS = (
    ("unlock", "vm_unlocked"),
    ("lock", "vm_locked"),
    ("rename", "vm_rename"),
    ("ghost", "vm_ghost"),
    ("unghost", "vm_unghost"),
    ("claim", "vm_claim"),
    ("increase", "vm_increase"),
    ("decrease", "vm_decrease"),
    ("delete", "vm_delete"),
)


async def _vm_view_error(interaction: discord.Interaction) -> None:
    try:
        await embeds.interaction_respond(
            interaction,
            "An error occurred while processing this action",
            level="deny",
            ephemeral=True,
        )
    except Exception:
        log.exception("_vm_view_error failed")


def _vm_button(actions: "VoiceMasterActions", action: str, emoji_attr: str) -> discord.ui.Button:
    button = discord.ui.Button(style=VM_BUTTON_STYLE, emoji=getattr(emote, emoji_attr), custom_id=f"vm_{action}")

    async def callback(interaction: discord.Interaction):
        await actions.handle_action(interaction, action)

    button.callback = callback
    return button


class VoiceMasterPanel(discord.ui.LayoutView):
    """Persistent VoiceMaster interface: heading, separator, then the control buttons."""

    def __init__(self, bot: commands.Bot):
        super().__init__(timeout=None)
        actions = VoiceMasterActions(bot)
        container = discord.ui.Container()
        container.add_item(
            discord.ui.TextDisplay(
                f"### {emote.bloob} VoiceMaster Interface\n-# Use the buttons below to control your voice channel."
            )
        )
        container.add_item(discord.ui.Separator())
        for start in range(0, len(VM_PANEL_BUTTONS), VM_PANEL_ROW):
            row = discord.ui.ActionRow()
            for action, emoji_attr in VM_PANEL_BUTTONS[start : start + VM_PANEL_ROW]:
                row.add_item(_vm_button(actions, action, emoji_attr))
            container.add_item(row)
        self.add_item(container)

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item) -> None:
        await _vm_view_error(interaction)


class VoiceMasterRenameModal(discord.ui.Modal, title="Rename your voice channel"):
    def __init__(self, channel: discord.VoiceChannel):
        super().__init__(timeout=300)
        self.channel = channel
        self.name = discord.ui.TextInput(
            placeholder=channel.name[:100], default=channel.name[:100], min_length=1, max_length=100
        )
        self.add_item(discord.ui.Label(text="Name", description="The new name of your channel", component=self.name))

    async def on_submit(self, interaction: discord.Interaction):
        name = self.name.value.strip()
        if not name:
            return await embeds.interaction_respond(interaction, "Please enter a **name**", level="warn")
        await interaction.response.defer(ephemeral=True)
        try:
            # Discord allows 2 renames per 10 minutes; don't hang waiting on that limit.
            await asyncio.wait_for(self.channel.edit(name=name), timeout=10)
        except TimeoutError:
            return await embeds.interaction_respond(
                interaction, "Discord only allows **2 renames every 10 minutes**, try again later", level="warn"
            )
        except discord.Forbidden:
            return await embeds.interaction_respond(
                interaction, "I'm missing permissions to manage this channel", level="warn"
            )
        except discord.HTTPException:
            return await embeds.interaction_respond(interaction, "Failed to rename channel", level="warn")
        await embeds.interaction_respond(
            interaction, f"Your **voice channel** has been renamed to **{name}**", level="success"
        )


async def _set_region(channel: discord.VoiceChannel, region: str) -> str | None:
    """Move the channel to ``region`` ("auto" lets Discord pick). Returns a reason on failure."""
    try:
        await channel.edit(rtc_region=None if region == "auto" else region)
    except discord.Forbidden:
        return "I'm missing permissions to manage this channel"
    except discord.HTTPException:
        return "Failed to set region"
    return None


class RegionForm(discord.ui.Modal, title="Voice region"):
    """Pop-up form with the region dropdown, for `/voicemaster region`."""

    def __init__(self, channel: discord.VoiceChannel):
        super().__init__(timeout=300)
        self.channel = channel
        self.region = discord.ui.Select(options=region_options(channel.rtc_region))
        self.add_item(
            discord.ui.Label(text="Region", description="Where your channel's voice is hosted", component=self.region)
        )

    async def on_submit(self, interaction: discord.Interaction):
        region = self.region.values[0]
        error = await _set_region(self.channel, region)
        if error:
            return await embeds.interaction_respond(interaction, error, level="warn")
        await embeds.interaction_respond(
            interaction,
            f"Your **voice channel**'s region has been updated to **{region_name(region)}**",
            level="success",
        )


class RegionView(discord.ui.View):
    """The same dropdown in a message, for prefix invocations (a form needs a slash command)."""

    def __init__(self, channel: discord.VoiceChannel, author_id: int):
        super().__init__(timeout=120)
        self.channel = channel
        self.author_id = author_id
        self.region = discord.ui.Select(placeholder="Pick a region", options=region_options(channel.rtc_region))
        self.region.callback = self._picked
        self.add_item(self.region)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await not_for_you(interaction, "menu")
            return False
        return True

    async def _picked(self, interaction: discord.Interaction):
        region = self.region.values[0]
        error = await _set_region(self.channel, region)
        if error:
            return await embeds.interaction_respond(interaction, error, level="warn", edit=True)
        self.stop()
        await embeds.interaction_respond(
            interaction,
            f"Your **voice channel**'s region has been updated to **{region_name(region)}**",
            level="success",
            edit=True,
        )


async def resend_interface(
    bot: commands.Bot, guild: discord.Guild, channel: discord.abc.Messageable | None = None
) -> tuple[discord.abc.GuildChannel | None, str | None]:
    """Delete the old interface and post a new one in ``channel`` (default: where it was).

    Returns ``(channel, None)`` on success or ``(None, reason)``.
    """
    config = await bot.guildsdb.get_voicemaster(str(guild.id))
    if not config or not config.get("enabled"):
        return None, "VoiceMaster isn't **set up** here, run `/voicemaster setup` first"

    old_channel_id = config.get("panel_channel_id")
    old_channel = guild.get_channel(int(old_channel_id)) if old_channel_id else None
    target = channel or old_channel
    if target is None:
        return None, "The **interface channel** is gone, pick a new one with `/voicemaster panel`"
    if not target.permissions_for(guild.me).send_messages:
        return None, f"I need **Send Messages** in {target.mention}"

    old_message_id = config.get("panel_message_id")
    if old_channel and old_message_id:
        try:
            await old_channel.get_partial_message(int(old_message_id)).delete()
        except discord.HTTPException:
            pass

    message = await target.send(view=create_voicemaster_panel(bot))
    await bot.guildsdb.set_voicemaster(str(guild.id), panel_channel_id=target.id, panel_message_id=message.id)
    return target, None


async def setup_voicemaster(bot: commands.Bot, guild: discord.Guild, by: str) -> str | None:
    """`/voicemaster setup` (and the dashboard's Set up): the category, its interface channel and Join to Create.

    Returns why it can't, or None.
    """
    vm_config = await bot.guildsdb.get_voicemaster(str(guild.id))
    if vm_config and vm_config.get("enabled"):
        ids = (vm_config.get("category_id"), vm_config.get("jtc_channel_id"), vm_config.get("panel_channel_id"))
        if any(channel_id and guild.get_channel(int(channel_id)) for channel_id in ids):
            return "Server already have setup for **VoiceMaster**, run `voicemaster reset` to reset the VoiceMaster server setup."
    if not guild.me.guild_permissions.manage_channels:
        return "I need **Manage Channels** to create the VoiceMaster channels"

    reason = f"Voice Master setup by {by}"
    created_channels = []
    try:
        category = await guild.create_category(name="Voice Master", reason=reason)
        created_channels.append(category)

        # Apply moderator role permissions to category if any configured
        for mod_role_id in await _safe_get_moderators(bot, guild.id):
            mod_role = guild.get_role(mod_role_id)
            if mod_role:
                try:
                    await category.set_permissions(
                        mod_role,
                        overwrite=discord.PermissionOverwrite(connect=True, view_channel=True, move_members=True),
                    )
                except (discord.Forbidden, discord.HTTPException):
                    pass

        panel_channel = await guild.create_text_channel(name="panel", category=category, reason=reason)
        created_channels.append(panel_channel)
        jtc_channel = await guild.create_voice_channel(name="Join to Create", category=category, reason=reason)
        created_channels.append(jtc_channel)
        panel_message = await panel_channel.send(view=create_voicemaster_panel(bot))

        await bot.guildsdb.set_voicemaster(
            str(guild.id),
            enabled=True,
            category_id=category.id,
            jtc_channel_id=jtc_channel.id,
            panel_channel_id=panel_channel.id,
            panel_message_id=panel_message.id,
        )
        return None
    except Exception:
        for ch in reversed(created_channels):
            try:
                await ch.delete(reason="Voice Master setup failed cleanup")
            except (discord.NotFound, discord.HTTPException):
                pass
        raise


async def reset_voicemaster(bot: commands.Bot, guild: discord.Guild, by: str) -> None:
    """`/voicemaster reset`: delete the category and its channels, the settings' channels, live channels and moderators."""
    vm_config = await bot.guildsdb.get_voicemaster(str(guild.id)) or {}
    category_id = vm_config.get("category_id")
    category = guild.get_channel(int(category_id)) if category_id else None
    if isinstance(category, discord.CategoryChannel):
        for channel in category.channels:
            try:
                await channel.delete(reason=f"Voice Master reset by {by}")
            except (discord.NotFound, discord.HTTPException):
                pass
        try:
            await category.delete(reason=f"Voice Master reset by {by}")
        except (discord.NotFound, discord.HTTPException):
            pass

    await bot.guildsdb.set_voicemaster(
        str(guild.id),
        enabled=False,
        category_id=None,
        jtc_channel_id=None,
        panel_channel_id=None,
        panel_message_id=None,
    )
    # Remove all active VM channels and moderators for this guild
    if bot.guildsdb.pg:
        await bot.guildsdb.pg.execute("DELETE FROM guild_voicemaster_channels WHERE guild_id = $1", int(guild.id))
        await bot.guildsdb.pg.execute("DELETE FROM guild_voicemaster_moderators WHERE guild_id = $1", int(guild.id))
        if bot.guildsdb.redis and bot.guildsdb.redis.enabled:
            try:
                await bot.guildsdb.redis.delete(f"vm_moderators:{guild.id}")
            except Exception:
                log.exception("vm_reset failed")


async def toggle_moderator(bot: commands.Bot, guild: discord.Guild, role: discord.Role) -> tuple[bool, str | None]:
    """`/voicemaster moderator (role)`: add or remove a moderator role and its access to every VoiceMaster channel.

    Returns ``(added, None)`` or ``(False, reason)``.
    """
    if role.is_default():
        return False, "You **cannot** set the default role as a VoiceMaster moderator"
    if role.managed:
        return False, f"{role.mention} is an **integrated role** and cannot be used"

    toggled = await bot.guildsdb.toggle_voicemaster_moderator(str(guild.id), role.id)
    overwrite = discord.PermissionOverwrite(connect=True, view_channel=True, move_members=True) if toggled else None

    vm_config = await bot.guildsdb.get_voicemaster(str(guild.id))
    if vm_config and vm_config.get("category_id"):
        category = guild.get_channel(int(vm_config["category_id"]))
        if category and isinstance(category, discord.CategoryChannel):
            try:
                await category.set_permissions(role, overwrite=overwrite)
            except (discord.Forbidden, discord.HTTPException):
                pass

    for ch_data in await bot.guildsdb.get_voicemaster_channels(str(guild.id)):
        ch = guild.get_channel(ch_data["channel_id"])
        if ch and isinstance(ch, discord.VoiceChannel):
            try:
                await ch.set_permissions(role, overwrite=overwrite)
            except (discord.Forbidden, discord.HTTPException):
                pass
    return toggled, None


class VoiceMasterActions:
    """What each VoiceMaster interface button does."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def handle_action(self, interaction: discord.Interaction, action: str):
        # Lock/ghost edit one overwrite per member and claim can wait on Discord's rename
        # limit, which outlasts the 3 second reply window. Rename answers with its form.
        if action != "rename":
            await interaction.response.defer(ephemeral=True)
        if action == "claim":
            return await self.handle_claim(interaction)

        channel = await get_owned_channel(self.bot, interaction)
        if not channel:
            return await embeds.interaction_respond(
                interaction,
                "You're not connected to a **voice channel** you own",
                level="warn",
            )

        handlers = {
            "lock": self.handle_lock,
            "unlock": self.handle_unlock,
            "ghost": self.handle_ghost,
            "unghost": self.handle_unghost,
            "increase": self.handle_increase,
            "decrease": self.handle_decrease,
            "rename": self.handle_rename,
            "delete": self.handle_delete,
        }
        await handlers[action](interaction, channel)

    async def handle_rename(self, interaction: discord.Interaction, channel: discord.VoiceChannel):
        await interaction.response.send_modal(VoiceMasterRenameModal(channel))

    async def handle_delete(self, interaction: discord.Interaction, channel: discord.VoiceChannel):
        if not channel.permissions_for(interaction.guild.me).manage_channels:
            return await embeds.interaction_respond(
                interaction, "I'm missing permissions to delete this channel", level="warn"
            )
        # Answer first: the panel may live in this channel's own chat and vanish with it.
        await embeds.interaction_respond(interaction, "Your **voice channel** has been **deleted**", level="success")
        try:
            await channel.delete(reason=f"VoiceMaster: deleted by {interaction.user}")
        except discord.HTTPException:
            return
        await self.bot.guildsdb.remove_voicemaster_channel(str(interaction.guild.id), channel.id)
        await vm_log(self.bot, "vm_delete", channel, interaction.user, "deleted by")

    async def handle_lock(self, interaction: discord.Interaction, channel: discord.VoiceChannel):
        try:
            await _keep_members_in(channel)
            await channel.set_permissions(await _lock_role(self.bot, interaction.guild), connect=False)
            await _ensure_moderator_permissions(self.bot, interaction.guild, channel)
            await embeds.interaction_respond(interaction, "Your **voice channel** has been **locked**", level="success")
            await vm_log(self.bot, "vm_lock", channel, interaction.user, "locked by")
        except discord.Forbidden:
            await embeds.interaction_respond(
                interaction, "I'm missing permissions to manage this channel", level="warn"
            )
        except discord.HTTPException:
            await embeds.interaction_respond(interaction, "Failed to lock channel", level="warn")

    async def handle_unlock(self, interaction: discord.Interaction, channel: discord.VoiceChannel):
        try:
            await channel.set_permissions(await _lock_role(self.bot, interaction.guild), connect=None)
            await embeds.interaction_respond(
                interaction, "Your **voice channel** has been **unlocked**", level="success"
            )
            await vm_log(self.bot, "vm_unlock", channel, interaction.user, "unlocked by")
        except discord.Forbidden:
            await embeds.interaction_respond(
                interaction, "I'm missing permissions to manage this channel", level="warn"
            )
        except discord.HTTPException:
            await embeds.interaction_respond(interaction, "Failed to unlock channel", level="warn")

    async def handle_ghost(self, interaction: discord.Interaction, channel: discord.VoiceChannel):
        try:
            await _keep_members_in(channel)
            await channel.set_permissions(await _lock_role(self.bot, interaction.guild), view_channel=False)
            await _ensure_moderator_permissions(self.bot, interaction.guild, channel)
            await embeds.interaction_respond(
                interaction, "Your **voice channel** has been **ghosted**", level="success"
            )
        except discord.Forbidden:
            await embeds.interaction_respond(
                interaction, "I'm missing permissions to manage this channel", level="warn"
            )
        except discord.HTTPException:
            await embeds.interaction_respond(interaction, "Failed to ghost channel", level="warn")

    async def handle_unghost(self, interaction: discord.Interaction, channel: discord.VoiceChannel):
        try:
            await channel.set_permissions(await _lock_role(self.bot, interaction.guild), view_channel=None)
            await embeds.interaction_respond(
                interaction, "Your **voice channel** has been **revealed**", level="success"
            )
        except discord.Forbidden:
            await embeds.interaction_respond(
                interaction, "I'm missing permissions to manage this channel", level="warn"
            )
        except discord.HTTPException:
            await embeds.interaction_respond(interaction, "Failed to reveal channel", level="warn")

    async def handle_increase(self, interaction: discord.Interaction, channel: discord.VoiceChannel):
        current = channel.user_limit or 0
        new_limit = 1 if current == 0 else min(current + 1, 99)
        try:
            await channel.edit(user_limit=new_limit)
            await embeds.interaction_respond(
                interaction,
                f"Your **voice channel**'s limit has been updated to `{new_limit}`",
                level="success",
            )
        except discord.Forbidden:
            await embeds.interaction_respond(
                interaction, "I'm missing permissions to manage this channel", level="warn"
            )
        except discord.HTTPException:
            await embeds.interaction_respond(interaction, "Failed to update user limit", level="warn")

    async def handle_decrease(self, interaction: discord.Interaction, channel: discord.VoiceChannel):
        current = channel.user_limit or 0
        if current <= 1:
            new_limit = 0
        else:
            new_limit = current - 1
        try:
            await channel.edit(user_limit=new_limit)
            await embeds.interaction_respond(
                interaction,
                f"Your **voice channel**'s limit has been updated to `{new_limit}`",
                level="success",
            )
        except discord.Forbidden:
            await embeds.interaction_respond(
                interaction, "I'm missing permissions to manage this channel", level="warn"
            )
        except discord.HTTPException:
            await embeds.interaction_respond(interaction, "Failed to update user limit", level="warn")

    async def handle_claim(self, interaction: discord.Interaction):
        user = interaction.user
        if not isinstance(user, discord.Member) and interaction.guild:
            user = interaction.guild.get_member(user.id) or user
        voice = getattr(user, "voice", None)
        if not voice or not voice.channel:
            return await embeds.interaction_respond(
                interaction, "You're not connected to a **voice channel**", level="warn"
            )

        channel = voice.channel
        channel_data = await self.bot.guildsdb.get_voicemaster_channel(str(interaction.guild.id), channel.id)

        if not channel_data:
            return await embeds.interaction_respond(interaction, "This is not a **voice master** channel", level="warn")

        owner_id = channel_data.get("owner_id")
        owner = interaction.guild.get_member(owner_id)

        if owner_id == user.id:
            return await embeds.interaction_respond(
                interaction, "You already have **ownership** of this voice channel", level="warn"
            )

        if owner and owner in channel.members:
            return await embeds.interaction_respond(interaction, "The **owner** is still in the channel", level="warn")

        await self.bot.guildsdb.add_voicemaster_channel(str(interaction.guild.id), channel.id, user.id)
        # Answer before renaming: the rename can wait minutes on Discord's 2-per-10-minutes limit.
        await embeds.interaction_respond(interaction, "You now **own** this channel", level="success")
        await vm_log(self.bot, "vm_claim", channel, user, "claimed by")

        try:
            config = await self.bot.guildsdb.get_voicemaster(str(interaction.guild.id))
            await channel.edit(name=channel_name(self.bot, user, config))
        except discord.HTTPException:
            pass


class VoiceMaster(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.bot.add_view(VoiceMasterPanel(bot))

    async def require_owned_channel(self, ctx: commands.Context) -> discord.VoiceChannel | None:
        """Return the author's owned VM channel, or warn and return None."""
        if not ctx.author.voice or not ctx.author.voice.channel:
            await embeds.warn(ctx, "You're not connected to a **voice channel**")
            return None

        channel = ctx.author.voice.channel
        channel_data = await self.bot.guildsdb.get_voicemaster_channel(str(ctx.guild.id), channel.id)
        if not channel_data:
            await embeds.warn(ctx, "This is not a **voice master** channel")
            return None
        if channel_data.get("owner_id") != ctx.author.id:
            if not await _safe_is_moderator(self.bot, ctx.author):
                await embeds.warn(ctx, "You don't **own** this voice channel")
                return None
        return channel

    @hybrid.group(
        name="voicemaster",
        aliases=["vm", "vc"],
        description="Manage voice master settings",
        syntax="{prefix}voicemaster (subcommand)",
        example="{prefix}voicemaster setup",
        permission="none",
        bot="none",
        invoke_without_command=True,
    )
    async def voicemaster(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="voicemaster")

    @voicemaster.command(
        name="menu",
        aliases=["overview", "config", "settings"],
        description="View and edit the VoiceMaster server settings",
        syntax="{prefix}voicemaster menu",
        example="{prefix}voicemaster menu",
        permission="administrator",
        bot="none",
        extras={"legacy_name": "voicemaster overview"},
    )
    async def vm_overview(self, ctx: commands.Context):
        from commands.security.overview import VoiceMasterSettings, open_panel

        await open_panel(ctx, VoiceMasterSettings)

    @voicemaster.command(
        name="setup",
        description="Create the VoiceMaster category and channels",
        syntax="{prefix}voicemaster setup",
        example="{prefix}voicemaster setup",
        permission="administrator",
        bot="manage_channels",
    )
    async def vm_setup(self, ctx: commands.Context):
        error = await setup_voicemaster(self.bot, ctx.guild, str(ctx.author))
        if error:
            return await embeds.warn(ctx, error)
        return await embeds.success(
            ctx,
            "Finished setting up the **VoiceMaster** channels. A category and two channels have been created, you can **move the channels or rename** them if you want",
        )

    @voicemaster.command(
        name="panel",
        aliases=["sendpanel"],
        description="Resend the voice master interface and delete the old one",
        syntax="{prefix}voicemaster panel [channel]",
        example="{prefix}voicemaster panel #panel",
        permission="administrator",
        bot="send_messages",
    )
    async def vm_panel(self, ctx: commands.Context, channel: discord.TextChannel = None):
        target = None
        if channel:
            result = await self.bot.find.textchannel(ctx.guild, channel)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            target = result.result

        sent_to, error = await resend_interface(self.bot, ctx.guild, target or ctx.channel)
        if error:
            return await embeds.warn(ctx, error)
        return await embeds.success(ctx, f"Interface **resent** to {sent_to.mention}")

    @voicemaster.command(
        name="reset",
        description="Delete the VoiceMaster channels and configuration",
        syntax="{prefix}voicemaster reset",
        example="{prefix}voicemaster reset",
        permission="administrator",
        bot="manage_channels",
    )
    async def vm_reset(self, ctx: commands.Context):
        vm_config = await self.bot.guildsdb.get_voicemaster(str(ctx.guild.id))

        if not vm_config or not vm_config.get("enabled"):
            return await embeds.warn(
                ctx,
                "Server does **not have setup** for voice master, you need to run `voicemaster setup` to be able to run this command",
            )

        confirmed, message = await embeds.confirm(ctx, "voice master setup")
        if not confirmed:
            return

        await reset_voicemaster(self.bot, ctx.guild, str(ctx.author))
        return await embeds.success(ctx, "Voice master has been **reset**", message=message)

    @voicemaster.command(
        name="moderator",
        aliases=["mod"],
        description="Toggle a VoiceMaster moderator role",
        syntax="{prefix}voicemaster moderator (role)",
        example="{prefix}voicemaster moderator @Staff",
        permission="administrator",
        bot="manage_channels,manage_roles",
    )
    async def vm_moderator(self, ctx: commands.Context, *, role: discord.Role = None):
        if not role:
            mod_role_ids = await self.bot.guildsdb.get_voicemaster_moderators(str(ctx.guild.id))
            if not mod_role_ids:
                return await ctx.invoke(self.bot.get_command("help"), command="voicemaster moderator")

            roles = [ctx.guild.get_role(rid) for rid in mod_role_ids]
            valid_roles = [r.mention for r in roles if r]
            if not valid_roles:
                return await embeds.warn(ctx, "No valid **VoiceMaster moderator** roles configured")

            return await embeds.default(
                ctx,
                "**VoiceMaster Moderator Roles**\n" + "\n".join(f"• {r}" for r in valid_roles),
            )

        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role_obj = result.result

        toggled, error = await toggle_moderator(self.bot, ctx.guild, role_obj)
        if error:
            return await embeds.warn(ctx, error)

        if toggled:
            return await embeds.success(ctx, f"Added {role_obj.mention} as a **VoiceMaster moderator** role")
        else:
            return await embeds.success(ctx, f"Removed {role_obj.mention} from the **VoiceMaster moderator** roles")

    # User commands for their voice channel
    @voicemaster.command(
        name="name",
        aliases=["rename"],
        description="Rename your voice channel",
        syntax="{prefix}voicemaster name (new name)",
        example="{prefix}voicemaster name Gaming Room",
        permission="none",
        bot="manage_channels",
    )
    async def vm_name(self, ctx: commands.Context, *, name: str):
        channel = await self.require_owned_channel(ctx)
        if not channel:
            return

        if len(name) > 100:
            return await embeds.warn(ctx, "Name must be **100 characters or less**")

        try:
            await channel.edit(name=name)
            return await embeds.success(ctx, f"Your **voice channel** has been renamed to **{name}**")
        except discord.HTTPException as e:
            print(f"[Voicemaster] Failed to rename: {e}")
            return await embeds.warn(ctx, "Failed to rename channel")

    @voicemaster.command(
        name="limit",
        description="Set the member limit for your voice channel",
        syntax="{prefix}voicemaster limit (number)",
        example="{prefix}voicemaster limit 5",
        permission="none",
        bot="manage_channels",
    )
    async def vm_limit(self, ctx: commands.Context, limit: int):
        channel = await self.require_owned_channel(ctx)
        if not channel:
            return

        if limit < 0 or limit > 99:
            return await embeds.warn(ctx, "Limit must be **0-99** (0 = unlimited)")

        try:
            await channel.edit(user_limit=limit)
            return await embeds.success(ctx, f"Your **voice channel**'s limit has been updated to `{limit}`")
        except discord.HTTPException as e:
            print(f"[Voicemaster] Failed to set limit: {e}")
            return await embeds.warn(ctx, "Failed to set user limit")

    @voicemaster.command(
        name="status",
        description="Set a status for your voice channel",
        syntax="{prefix}voicemaster status (text)",
        example="{prefix}voicemaster status Playing games",
        permission="none",
        bot="manage_channels",
    )
    async def vm_status(self, ctx: commands.Context, *, status: str = None):
        channel = await self.require_owned_channel(ctx)
        if not channel:
            return

        try:
            await channel.edit(status=status)
            if status:
                return await embeds.success(ctx, f"Your **voice channel**'s status has been updated to **{status}**")
            else:
                return await embeds.success(ctx, "Your **voice channel**'s status has been **cleared**")
        except discord.HTTPException as e:
            print(f"[Voicemaster] Failed to set status: {e}")
            return await embeds.warn(ctx, "Failed to set status")

    @voicemaster.command(
        name="bitrate",
        description="Edit the bitrate of your voice channel",
        syntax="{prefix}voicemaster bitrate (kbps)",
        example="{prefix}voicemaster bitrate 96",
        permission="none",
        bot="manage_channels",
    )
    async def vm_bitrate(self, ctx: commands.Context, bitrate: int):
        channel = await self.require_owned_channel(ctx)
        if not channel:
            return

        max_bitrate = int(ctx.guild.bitrate_limit / 1000)
        if bitrate < 8 or bitrate > max_bitrate:
            return await embeds.warn(ctx, f"Bitrate must be **8-{max_bitrate}** kbps")

        try:
            await channel.edit(bitrate=bitrate * 1000)
            return await embeds.success(ctx, f"Your **voice channel**'s bitrate has been updated to **{bitrate}kbps**")
        except discord.HTTPException as e:
            print(f"[Voicemaster] Failed to set bitrate: {e}")
            return await embeds.warn(ctx, "Failed to set bitrate")

    @voicemaster.command(
        name="region",
        description="Pick the voice region for your channel",
        syntax="{prefix}voicemaster region",
        example="{prefix}voicemaster region",
        permission="none",
        bot="manage_channels",
    )
    async def vm_region(self, ctx: commands.Context):
        channel = await self.require_owned_channel(ctx)
        if not channel:
            return

        interaction = ctx.interaction
        if interaction is not None and not interaction.response.is_done():
            return await interaction.response.send_modal(RegionForm(channel))
        return await embeds.default(
            ctx,
            f"Pick a **region** for {channel.mention}, it's on **{region_name(channel.rtc_region)}** now",
            view=RegionView(channel, ctx.author.id),
        )

    @voicemaster.command(
        name="nsfw",
        description="Toggle nsfw for your voice channel",
        syntax="{prefix}voicemaster nsfw",
        example="{prefix}voicemaster nsfw",
        permission="none",
        bot="manage_channels",
    )
    async def vm_nsfw(self, ctx: commands.Context):
        channel = await self.require_owned_channel(ctx)
        if not channel:
            return

        try:
            new_nsfw = not channel.nsfw
            await channel.edit(nsfw=new_nsfw)
            status = "enabled" if new_nsfw else "disabled"
            return await embeds.success(ctx, f"Your **voice channel** is now **{status}** for NSFW")
        except discord.HTTPException as e:
            print(f"[Voicemaster] Failed to toggle NSFW: {e}")
            return await embeds.warn(ctx, "Failed to toggle NSFW")

    @voicemaster.command(
        name="claim",
        description="Claim an inactive voice channel",
        syntax="{prefix}voicemaster claim",
        example="{prefix}voicemaster claim",
        permission="none",
        bot="none",
    )
    async def vm_claim(self, ctx: commands.Context):
        if not ctx.author.voice or not ctx.author.voice.channel:
            return await embeds.warn(ctx, "You're not connected to a **voice channel**")

        channel = ctx.author.voice.channel
        channel_data = await self.bot.guildsdb.get_voicemaster_channel(str(ctx.guild.id), channel.id)

        if not channel_data:
            return await embeds.warn(ctx, "This is not a **voice master** channel")

        owner_id = channel_data.get("owner_id")
        owner = ctx.guild.get_member(owner_id)

        if owner_id == ctx.author.id:
            return await embeds.warn(ctx, "You already have **ownership** of this voice channel")

        if owner and owner in channel.members:
            return await embeds.warn(ctx, "The **owner** is still in the channel")

        # Update owner using normalized table
        await self.bot.guildsdb.add_voicemaster_channel(str(ctx.guild.id), channel.id, ctx.author.id)

        try:
            config = await self.bot.guildsdb.get_voicemaster(str(ctx.guild.id))
            await channel.edit(name=channel_name(self.bot, ctx.author, config))
        except discord.HTTPException:
            pass

        await vm_log(self.bot, "vm_claim", channel, ctx.author, "claimed by")
        return await embeds.success(ctx, "You now **own** this channel")

    @voicemaster.command(
        name="lock",
        description="Lock your voice channel",
        syntax="{prefix}voicemaster lock",
        example="{prefix}voicemaster lock",
        permission="none",
        bot="manage_channels,manage_roles",
    )
    async def vm_lock(self, ctx: commands.Context):
        channel = await self.require_owned_channel(ctx)
        if not channel:
            return

        try:
            await _keep_members_in(channel)
            await channel.set_permissions(await _lock_role(self.bot, ctx.guild), connect=False)
            await _ensure_moderator_permissions(self.bot, ctx.guild, channel)
            await vm_log(self.bot, "vm_lock", channel, ctx.author, "locked by")
            return await embeds.success(ctx, "Your **voice channel** has been **locked**")
        except discord.HTTPException as e:
            print(f"[Voicemaster] Failed to lock: {e}")
            return await embeds.warn(ctx, "Failed to lock channel")

    @voicemaster.command(
        name="unlock",
        description="Unlock your voice channel",
        syntax="{prefix}voicemaster unlock",
        example="{prefix}voicemaster unlock",
        permission="none",
        bot="manage_channels,manage_roles",
    )
    async def vm_unlock(self, ctx: commands.Context):
        channel = await self.require_owned_channel(ctx)
        if not channel:
            return

        try:
            await channel.set_permissions(await _lock_role(self.bot, ctx.guild), connect=None)
            await vm_log(self.bot, "vm_unlock", channel, ctx.author, "unlocked by")
            return await embeds.success(ctx, "Your **voice channel** has been **unlocked**")
        except discord.HTTPException as e:
            print(f"[Voicemaster] Failed to unlock: {e}")
            return await embeds.warn(ctx, "Failed to unlock channel")

    @voicemaster.command(
        name="hide",
        description="Hide your voice channel",
        syntax="{prefix}voicemaster hide",
        example="{prefix}voicemaster hide",
        permission="none",
        bot="manage_channels,manage_roles",
    )
    async def vm_hide(self, ctx: commands.Context):
        channel = await self.require_owned_channel(ctx)
        if not channel:
            return

        try:
            await _keep_members_in(channel)
            await channel.set_permissions(await _lock_role(self.bot, ctx.guild), view_channel=False)
            await _ensure_moderator_permissions(self.bot, ctx.guild, channel)
            return await embeds.success(ctx, "Your **voice channel** has been **hidden**")
        except discord.HTTPException as e:
            print(f"[Voicemaster] Failed to hide: {e}")
            return await embeds.warn(ctx, "Failed to hide channel")

    @voicemaster.command(
        name="unhide",
        description="Unhide your voice channel",
        syntax="{prefix}voicemaster unhide",
        example="{prefix}voicemaster unhide",
        permission="none",
        bot="manage_channels,manage_roles",
    )
    async def vm_unhide(self, ctx: commands.Context):
        channel = await self.require_owned_channel(ctx)
        if not channel:
            return

        try:
            await channel.set_permissions(await _lock_role(self.bot, ctx.guild), view_channel=None)
            return await embeds.success(ctx, "Your **voice channel** has been **unhidden**")
        except discord.HTTPException as e:
            print(f"[Voicemaster] Failed to unhide: {e}")
            return await embeds.warn(ctx, "Failed to unhide channel")

    @voicemaster.command(
        name="allow",
        aliases=["permit"],
        description="Allow a user to join your voice channel",
        syntax="{prefix}voicemaster allow (user)",
        example="{prefix}voicemaster allow bob",
        permission="none",
        bot="manage_channels,manage_roles",
    )
    async def vm_allow(self, ctx: commands.Context, member: discord.Member):
        # Find the member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        channel = await self.require_owned_channel(ctx)
        if not channel:
            return

        try:
            await channel.set_permissions(member, connect=True, view_channel=True)
            return await embeds.success(ctx, f"**Allowed** {member.mention} to join your channel")
        except discord.HTTPException as e:
            print(f"[Voicemaster] Failed to allow: {e}")
            return await embeds.warn(ctx, "Failed to allow user")

    @voicemaster.command(
        name="remove",
        aliases=["reject"],
        description="Remove a user from your voice channel and keep them out",
        syntax="{prefix}voicemaster remove (user)",
        example="{prefix}voicemaster remove bob",
        permission="none",
        bot="manage_channels,manage_roles,move_members",
    )
    async def vm_remove(self, ctx: commands.Context, member: discord.Member):
        # Find the member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        channel = await self.require_owned_channel(ctx)
        if not channel:
            return

        if await _safe_is_moderator(self.bot, member):
            if not await _safe_is_moderator(self.bot, ctx.author):
                return await embeds.warn(ctx, "You cannot **remove** a **VoiceMaster moderator**")

        try:
            await channel.set_permissions(member, connect=False, view_channel=False)
            if member in channel.members:
                await member.move_to(None)
            return await embeds.success(ctx, f"**Removed** {member.mention} from your channel")
        except discord.HTTPException as e:
            print(f"[Voicemaster] Failed to remove: {e}")
            return await embeds.warn(ctx, "Failed to remove user")

    @voicemaster.command(
        name="transfer",
        description="Transfer ownership of your channel to another member",
        syntax="{prefix}voicemaster transfer (user)",
        example="{prefix}voicemaster transfer bob",
        permission="none",
        bot="none",
    )
    async def vm_transfer(self, ctx: commands.Context, member: discord.Member):
        # Find the member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        channel = await self.require_owned_channel(ctx)
        if not channel:
            return

        if member.id == ctx.author.id:
            return await embeds.warn(ctx, "You can't transfer to **yourself**")

        if member.bot:
            return await embeds.warn(ctx, "You can't transfer to a **bot**")

        # Update owner using normalized table
        await self.bot.guildsdb.add_voicemaster_channel(str(ctx.guild.id), channel.id, member.id)

        try:
            config = await self.bot.guildsdb.get_voicemaster(str(ctx.guild.id))
            await channel.edit(name=channel_name(self.bot, member, config))
        except discord.HTTPException:
            pass

        await vm_log(self.bot, "vm_transfer", channel, member, f"given by {ctx.author.mention} to")
        return await embeds.success(ctx, f"**Transferred** ownership to {member.mention}")

    @voicemaster.command(
        name="leaderboard",
        aliases=["lb", "top"],
        description="View the voice time leaderboard",
        syntax="{prefix}voicemaster leaderboard",
        example="{prefix}voicemaster leaderboard",
        permission=None,
        bot="none",
    )
    async def vm_leaderboard(self, ctx: commands.Context):
        """Show voice time leaderboard for the server."""
        # Ensure guild members are chunked in memory
        if not ctx.guild.chunked:
            try:
                await asyncio.wait_for(ctx.guild.chunk(), timeout=1.5)
            except Exception:
                log.exception("vm_leaderboard failed")

        leaderboard = await self.bot.usersdb.get_voice_leaderboard(str(ctx.guild.id), limit=250)

        if not leaderboard:
            return await embeds.warn(ctx, "No one has **spent time** in voice channels yet")

        user_data = []
        for entry in leaderboard:
            member = ctx.guild.get_member(int(entry["user_id"]))
            if member is None:
                # Left the server: hidden, but their time is kept for when they rejoin
                continue
            user_data.append((discord.utils.escape_markdown(member.name), entry["total_time"]))
            if len(user_data) >= 100:
                break

        if not user_data:
            return await embeds.warn(ctx, "No valid **users** found in the leaderboard")

        def format_entry(idx: int, item: tuple) -> str:
            name, total_seconds = item

            # Convert seconds to days, hours, minutes
            days = total_seconds // 86400
            hours = (total_seconds % 86400) // 3600
            minutes = (total_seconds % 3600) // 60

            if days > 0:
                time_str = f"{days}d {hours}h {minutes}m"
            elif hours > 0:
                time_str = f"{hours}h {minutes}m"
            else:
                time_str = f"{minutes}m"

            return f"`{idx}` **{name}** spent **{time_str}**"

        return await embeds.leaderboard(
            ctx=ctx,
            items=user_data,
            title="Voice leaderboard",
            formatter=format_entry,
            empty_message="No one has spent time in voice channels yet",
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(VoiceMaster(bot))
