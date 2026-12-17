from typing import Literal

import discord
import embeds.embed as embeds
from database.models._sql import decode_json
from discord import app_commands
from discord.ext import commands
from handlers.permission import bot_missing
from services import logs
from utils import slash
from utils.setup import hybrid


class Channel(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def lock_setup(self, guild: discord.Guild) -> tuple[discord.Role, list[int]]:
        """The role lockdown takes Send Messages from (the lock role, else everyone), and the ignored channels."""
        data = await self.bot.guildsdb.get(str(guild.id))
        role = guild.get_role(data.get("lockdown_role") or 0) or guild.default_role
        return role, decode_json(data.get("lockdown_ignore"), []) or []

    @hybrid.command(
        name="lock",
        description="Lock a channel",
        syntax="/lockdown channel [channel] [reason]",
        example="/lockdown channel #general raid",
        permission="manage_channels",
        bot="manage_channels,manage_roles",
    )
    @app_commands.describe(channel="The channel to lock", reason="Why it's locked")
    async def lock(self, ctx: commands.Context, channel: discord.TextChannel = None, *, reason: str = None):
        if channel:
            # Find the channel
            result = await self.bot.find.textchannel(ctx.guild, channel)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            channel = result.result
        else:
            channel = ctx.channel

        if isinstance(channel, discord.Thread):
            if channel.locked:
                return await embeds.warn(ctx, "This **thread** is **already locked**")
            try:
                await channel.edit(locked=True, reason=reason or f"Locked by {ctx.author}")
            except discord.Forbidden:
                return await embeds.warn(ctx, bot_missing(ctx, "manage_threads"))
            return await embeds.success(ctx, "Your **thread** has been locked")

        role, _ = await self.lock_setup(ctx.guild)
        overwrite = channel.overwrites_for(role)

        if overwrite.send_messages is False:
            return await embeds.warn(ctx, f"{channel.mention} is **already locked**")

        overwrite.send_messages = False
        try:
            await channel.set_permissions(role, overwrite=overwrite, reason=reason or f"Locked by {ctx.author}")
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx))

        await embeds.success(ctx, f"{channel.mention} has been **locked**")
        await logs.post(
            self.bot,
            ctx.guild,
            "mod_lockdown",
            "Channel Locked",
            f"{channel.mention} locked by {ctx.author.mention}\n**Reason**: {reason or 'No reason given'}",
            user_id=ctx.author.id,
        )

    @hybrid.command(
        name="unlock",
        description="Unlock a channel",
        syntax="{prefix}lockdown unlock [channel] [reason]",
        example="{prefix}lockdown unlock #general",
        permission="manage_channels",
        bot="manage_channels,manage_roles",
    )
    @app_commands.describe(channel="The channel to unlock", reason="Why it's unlocked")
    async def unlock(self, ctx: commands.Context, channel: discord.TextChannel = None, *, reason: str = None):
        if channel:
            # Find the channel
            result = await self.bot.find.textchannel(ctx.guild, channel)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            channel = result.result
        else:
            channel = ctx.channel

        if isinstance(channel, discord.Thread):
            if not channel.locked:
                return await embeds.warn(ctx, "This **thread** is **not locked**")
            try:
                await channel.edit(locked=False, reason=reason or f"Unlocked by {ctx.author}")
            except discord.Forbidden:
                return await embeds.warn(ctx, bot_missing(ctx, "manage_threads"))
            return await embeds.success(ctx, "Your **thread** has been unlocked")

        role, _ = await self.lock_setup(ctx.guild)
        overwrite = channel.overwrites_for(role)

        if overwrite.send_messages is not False:
            return await embeds.warn(ctx, f"{channel.mention} is **not locked**")

        overwrite.send_messages = None
        try:
            await channel.set_permissions(role, overwrite=overwrite, reason=reason or f"Unlocked by {ctx.author}")
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx))

        await embeds.success(ctx, f"{channel.mention} has been **unlocked**")
        await logs.post(
            self.bot,
            ctx.guild,
            "mod_unlockdown",
            "Channel Unlocked",
            f"{channel.mention} unlocked by {ctx.author.mention}\n**Reason**: {reason or 'No reason given'}",
            user_id=ctx.author.id,
        )

    @hybrid.command(
        name="hide",
        description="Hide a channel from everyone",
        syntax="{prefix}hide (channel)",
        example="{prefix}hide #general",
        permission="manage_channels",
        bot="manage_channels,manage_roles",
    )
    @app_commands.describe(channel="The channel to hide")
    async def hide(self, ctx: commands.Context, channel: discord.TextChannel = None):
        if channel:
            # Find the channel
            result = await self.bot.find.textchannel(ctx.guild, channel)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            channel = result.result
        else:
            channel = ctx.channel

        if isinstance(channel, discord.Thread):
            return await embeds.warn(ctx, "You **can't** hide a thread")

        overwrite = channel.overwrites_for(ctx.guild.default_role)

        if overwrite.view_channel is False:
            return await embeds.warn(ctx, f"{channel.mention} is **already hidden**")

        overwrite.view_channel = False
        try:
            await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite)
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx))

        await embeds.success(ctx, f"{channel.mention} has been **hidden**")

    @hybrid.command(
        name="unhide",
        description="Unhide a channel for everyone",
        syntax="{prefix}unhide (channel)",
        example="{prefix}unhide #general",
        permission="manage_channels",
        bot="manage_channels,manage_roles",
    )
    @app_commands.describe(channel="The channel to unhide")
    async def unhide(self, ctx: commands.Context, channel: discord.TextChannel = None):
        if channel:
            # Find the channel
            result = await self.bot.find.textchannel(ctx.guild, channel)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            channel = result.result
        else:
            channel = ctx.channel

        if isinstance(channel, discord.Thread):
            return await embeds.warn(ctx, "You **can't** unhide a thread")

        overwrite = channel.overwrites_for(ctx.guild.default_role)

        if overwrite.view_channel is not False:
            return await embeds.warn(ctx, f"{channel.mention} is **not hidden**")

        overwrite.view_channel = None
        try:
            await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite)
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx))

        await embeds.success(ctx, f"{channel.mention} has been **unhidden**")

    @hybrid.command(
        name="lockall",
        description="Lock all channels",
        syntax="{prefix}lockdown all [reason]",
        example="{prefix}lockdown all raid",
        permission="manage_channels",
        bot="manage_channels,manage_roles",
    )
    @app_commands.describe(reason="Why they're locked")
    async def lockall(self, ctx: commands.Context, *, reason: str = None):
        await self.lock_every(ctx, False, reason or f"Lockdown by {ctx.author}")

    @hybrid.command(
        name="unlockall",
        description="Unlock all channels",
        syntax="{prefix}lockdown unlockall [reason]",
        example="{prefix}lockdown unlockall",
        permission="manage_channels",
        bot="manage_channels,manage_roles",
    )
    @app_commands.describe(reason="Why they're unlocked")
    async def unlockall(self, ctx: commands.Context, *, reason: str = None):
        await self.lock_every(ctx, None, reason or f"Lockdown lifted by {ctx.author}")

    async def lock_every(self, ctx: commands.Context, value: bool | None, reason: str) -> None:
        """Lock (``False``) or unlock (``None``) every text channel that isn't ignored."""
        if ctx.interaction is not None:
            await ctx.defer()
        role, ignored = await self.lock_setup(ctx.guild)
        changed = 0
        for channel in ctx.guild.text_channels:
            if channel.id in ignored:
                continue
            overwrite = channel.overwrites_for(role)
            if (overwrite.send_messages is False) == (value is False):
                continue
            overwrite.send_messages = value
            try:
                await channel.set_permissions(role, overwrite=overwrite, reason=reason)
            except discord.HTTPException:
                continue  # a channel the bot can't manage; do the rest
            changed += 1

        verb = "Locked" if value is False else "Unlocked"
        skipped = f" (`{len(ignored)}` ignored)" if ignored else ""
        await embeds.success(ctx, f"{verb} **{changed}** channels{skipped}")
        if changed:
            await logs.post(
                self.bot,
                ctx.guild,
                "mod_lockdown" if value is False else "mod_unlockdown",
                "Server Locked" if value is False else "Server Unlocked",
                f"{verb} **{changed}** channels by {ctx.author.mention}\n**Reason**: {reason}",
                user_id=ctx.author.id,
            )

    @hybrid.command(
        name="lockrole",
        description="Set the default lock role",
        syntax="{prefix}lockdown role (role)",
        example="{prefix}lockdown role @members",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(role="The role lockdown takes Send Messages from, instead of everyone")
    async def lockrole(self, ctx: commands.Context, *, role: discord.Role):
        await self.bot.guildsdb.update(str(ctx.guild.id), lockdown_role=role.id)
        await embeds.success(ctx, f"Lockdown now locks channels for {role.mention}")

    @hybrid.command(
        name="lockclear",
        description="Clear a lockdown setting",
        syntax="{prefix}lockdown clear (role or ignore)",
        example="{prefix}lockdown clear role",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(setting="role: lock for everyone again, ignore: stop ignoring every channel")
    async def lockclear(self, ctx: commands.Context, setting: Literal["role", "ignore"]):
        if setting == "role":
            await self.bot.guildsdb.update(str(ctx.guild.id), lockdown_role=None)
            return await embeds.success(ctx, "Lockdown locks channels for **everyone** again")
        await self.bot.guildsdb.update(str(ctx.guild.id), lockdown_ignore=[])
        await embeds.success(ctx, "Cleared the **ignored lockdown channels**")

    @hybrid.group(
        name="lockignore",
        description="Channels lockdown all and unlockall leave alone",
        syntax="{prefix}lockdown ignore (subcommand)",
        example="{prefix}lockdown ignore add #staff",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
    )
    async def lockignore(self, ctx: commands.Context):
        await ctx.invoke(self.bot.get_command("help"), command="lockdown ignore")

    @lockignore.command(
        name="add",
        description="Set an ignored lockdown channel",
        syntax="{prefix}lockdown ignore add (channel)",
        example="{prefix}lockdown ignore add #staff",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(channel="The channel to leave alone")
    async def lockignore_add(self, ctx: commands.Context, channel: discord.TextChannel):
        _, ignored = await self.lock_setup(ctx.guild)
        if channel.id in ignored:
            return await embeds.warn(ctx, f"{channel.mention} is **already ignored**")
        await self.bot.guildsdb.update(str(ctx.guild.id), lockdown_ignore=[*ignored, channel.id])
        await embeds.success(ctx, f"Lockdown will now **ignore** {channel.mention}")

    @lockignore.command(
        name="remove",
        description="Remove an ignored lockdown channel",
        syntax="{prefix}lockdown ignore remove (channel)",
        example="{prefix}lockdown ignore remove #staff",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(channel="The channel to stop ignoring")
    async def lockignore_remove(self, ctx: commands.Context, channel: discord.TextChannel):
        _, ignored = await self.lock_setup(ctx.guild)
        if channel.id not in ignored:
            return await embeds.warn(ctx, f"{channel.mention} **isn't ignored**")
        await self.bot.guildsdb.update(str(ctx.guild.id), lockdown_ignore=[c for c in ignored if c != channel.id])
        await embeds.success(ctx, f"Lockdown will **no longer ignore** {channel.mention}")

    @lockignore.command(
        name="list",
        description="View all ignored lockdown channels",
        syntax="{prefix}lockdown ignore list",
        example="{prefix}lockdown ignore list",
        permission="manage_guild",
        bot="none",
    )
    async def lockignore_list(self, ctx: commands.Context):
        _, ignored = await self.lock_setup(ctx.guild)
        return await embeds.list_paginated(
            ctx=ctx,
            items=ignored,
            title="Ignored Lockdown Channels",
            formatter=lambda idx, cid: f"{idx}. <#{cid}> (`{cid}`)",
            empty_message="There are **no ignored lockdown channels**",
            entry_noun=("channel", "channels"),
        )

    @hybrid.command(
        name="topic",
        description="Change the current channel topic",
        syntax="{prefix}topic (topic)",
        example="{prefix}topic post your feets",
        permission="manage_channels",
        bot="manage_channels",
    )
    @app_commands.describe(topic="Change the current channel topic")
    async def topic(self, ctx: commands.Context, *, topic: str):
        channel = ctx.channel

        try:
            await channel.edit(topic=topic)
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx))
        await embeds.success(ctx, f"Changed topic of {channel.mention} to **{topic}**")

    @hybrid.command(
        name="slowmode",
        description="Set Slowmode for a channel",
        syntax="{prefix}slowmode (on or off) [seconds] [channel]",
        example="{prefix}slowmode on 15",
        permission="manage_channels",
        bot="manage_channels",
    )
    @app_commands.describe(
        toggle="Restricts members to sending one message per interval",
        seconds="Slowmode delay in seconds",
        target="The channel to set slowmode",
    )
    async def slowmode(
        self, ctx: commands.Context, toggle: str = None, seconds: int = None, target: discord.TextChannel = None
    ):
        if not toggle:
            return await embeds.warn(ctx, "Please specify **on** or **off**")

        if target:
            # Find the channel
            result = await self.bot.find.textchannel(ctx.guild, target)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            target = result.result
        else:
            target = ctx.channel

        channel = target
        toggle = toggle.lower()

        if toggle == "off":
            if channel.slowmode_delay == 0:
                return await embeds.warn(ctx, f"{channel.mention} **doesn't have slowmode enabled**")
            try:
                await channel.edit(slowmode_delay=0)
            except discord.Forbidden:
                return await embeds.warn(ctx, bot_missing(ctx))
            return await embeds.success(ctx, f"**Slowmode** has been **disabled** for {channel.mention}")

        if toggle == "on":
            if not seconds:
                return await embeds.warn(ctx, "Please specify the **slowmode delay** in seconds")
            if seconds < 1 or seconds > 20000:
                return await embeds.warn(ctx, "Slowmode must be between **1** and **20000** seconds")
            try:
                await channel.edit(slowmode_delay=seconds)
            except discord.Forbidden:
                return await embeds.warn(ctx, bot_missing(ctx))
            return await embeds.success(ctx, f"**Slowmode** set to **{seconds}s** for {channel.mention}")

        return await embeds.warn(ctx, "Please specify **on** or **off**")


async def setup(bot: commands.Bot):
    cog = Channel(bot)
    slash.mount(
        bot,
        cog,
        "channel",
        {"hide": None, "unhide": None, "topic": None, "slowmode": None},
    )
    slash.mount(
        bot,
        cog,
        "lockdown",
        {
            "lock": "channel",
            "unlock": None,
            "lockall": "all",
            "unlockall": None,
            "lockrole": "role",
            "lockclear": "clear",
            "lockignore": "ignore",
        },
    )
    await bot.add_cog(cog)
