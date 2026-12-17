"""Phone commands - userphone, serverphone, phone tools, hangup."""

from __future__ import annotations

import random

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from services.phone import RING_TIMEOUT, CallAcceptView, phone_card
from services.phone_templates import ringing_server_message, ringing_user_message
from utils.setup import color, hybrid


class Phone(commands.Cog):
    """Anonymous phone calls between users and servers."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @property
    def phone(self):
        return self.bot.phone

    @property
    def db(self):
        return self.bot.phonedb

    async def _require_not_banned(self, ctx: commands.Context) -> bool:
        if await self.db.is_banned(ctx.author.id):
            await embeds.deny(ctx, "You are **phone banned** and cannot use phone commands")
            return False
        return True

    @hybrid.group(
        name="call",
        description="Make anonymous server or user phone calls",
        syntax="/call (subcommand)",
        example="/call server",
        invoke_without_command=True,
        bot="none",
    )
    # User calls run in the bot's DMs, so /call has to work there too.
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=False)
    async def call_group(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="call")

    # ------------------------------------------------------------------
    # end (hangup)
    # ------------------------------------------------------------------

    @call_group.command(
        name="end",
        description="Disconnect your active phone call",
        syntax="/call end",
        example="/call end",
        bot="none",
    )
    async def hangup(self, ctx: commands.Context):
        call = None
        if ctx.guild:
            # Prefer the server call so anyone in the guild can hang up
            call = self.phone.get_call_for_guild(ctx.guild.id)
            if call is None:
                call = self.phone.get_call_for_channel(ctx.channel.id)
            if call is None:
                call = self.phone.get_call_for_user(ctx.author.id)
        else:
            call = self.phone.get_call_for_user(ctx.author.id)

        if not call:
            return await embeds.warn(ctx, "You are **not** in a phone call")

        await self.phone.end_call(call, "hangup")
        return await embeds.success(ctx, "Call **disconnected**")

    # ------------------------------------------------------------------
    # user (userphone)
    # ------------------------------------------------------------------

    @call_group.command(
        name="user",
        description="Call a random user who's active right now",
        syntax="/call user",
        example="/call user",
        bot="none",
    )
    async def userphone(self, ctx: commands.Context):
        if not await self._require_not_banned(ctx):
            return

        if self.phone.get_call_for_user(ctx.author.id):
            return await embeds.warn(ctx, "You are **already in a call**. Use `/call end` first")

        remaining = await self.phone.cooldown_remaining(ctx.author.id)
        if remaining > 0:
            return await embeds.warn(ctx, f"Wait **{int(remaining)}s** before starting another call")

        caller = await self.db.ensure_user(ctx.author.id)
        if caller.get("missed_call"):
            await self.db.set_missed(ctx.author.id, False)
        caller_dm = await self.phone.open_dm(ctx.author.id)
        if not caller_dm:
            return await embeds.warn(ctx, "I **can't DM you**. Open your DMs and try again")

        status = await embeds.default(ctx, "Looking for someone to call...")

        candidates = await self.phone.find_user_candidates(ctx.author.id)
        if not candidates:
            return await embeds.warn(
                ctx,
                "No one is available to call right now. Try again in a bit",
                message=status,
            )

        random.shuffle(candidates)
        for callee_id in candidates[:MATCH_LIMIT]:
            connected = await self._ring_user(ctx, caller, callee_id, status)
            if connected:
                return

        try:
            await caller_dm.send(view=phone_card("No one answered your call.", accent=color.warn))
        except discord.HTTPException:
            pass
        return await embeds.warn(ctx, "No one picked up. Try again later", message=status)

    async def _ring_user(
        self,
        ctx: commands.Context,
        caller: dict,
        callee_id: int,
        status: discord.Message,
    ) -> bool:
        if callee_id in self.phone._ringing_users:
            return False
        if self.phone.get_call_for_user(callee_id):
            return False

        callee_dm = await self.phone.open_dm(callee_id)
        if not callee_dm:
            return False

        self.phone._ringing_users.add(ctx.author.id)
        self.phone._ringing_users.add(callee_id)
        await self.db.touch_call(ctx.author.id)

        try:
            await embeds.default(
                ctx,
                "Calling... they have **60 seconds** to answer. Check your DMs.",
                message=status,
            )

            view = CallAcceptView(
                ringing_user_message(caller["phone_id"]), allowed_ids={callee_id}, timeout=RING_TIMEOUT
            )
            ring = await callee_dm.send(view=view)
            view.message = ring
            await view.wait()

            if view.value is not True:
                await self.db.touch_call(callee_id)
                if view.accepter_id is None:
                    # Nobody pressed a button: no more random calls until they make one
                    await self.db.set_missed(callee_id, True)
                return False

            callee = await self.db.ensure_user(callee_id)
            call = await self.phone.connect_user_call(
                ctx.author.id,
                callee_id,
                self.db.display_name(caller),
                self.db.display_name(callee),
            )
            if not call:
                await embeds.deny(
                    ctx,
                    "Couldn't connect. One side couldn't receive DMs",
                    message=status,
                )
                return False
            await embeds.success(
                ctx,
                "Connected. Continue the call in your **DMs**",
                message=status,
            )
            return True
        finally:
            self.phone._ringing_users.discard(ctx.author.id)
            self.phone._ringing_users.discard(callee_id)

    # ------------------------------------------------------------------
    # server (serverphone)
    # ------------------------------------------------------------------

    @call_group.command(
        name="server",
        description="Call another server's phone channel",
        syntax="/call server",
        example="/call server",
        bot="send_messages,embed_links",
    )
    async def serverphone(self, ctx: commands.Context):
        if not ctx.guild:
            return await embeds.warn(ctx, "Serverphone can only be used in a **server**")
        if not await self._require_not_banned(ctx):
            return

        settings = await self.db.get_guild_phone(ctx.guild.id)
        if not settings or not settings.get("channel_id") or not settings.get("enabled"):
            return await embeds.warn(
                ctx,
                "Server calls are **off** here. Someone with **Manage Channels** can turn them on in `/call menu`",
            )

        if self.phone.get_call_for_guild(ctx.guild.id):
            return await embeds.warn(ctx, "This server is **already in a call**. Use `/call end` first")

        remaining = await self.phone.cooldown_remaining(ctx.author.id)
        if remaining > 0:
            return await embeds.warn(ctx, f"Wait **{int(remaining)}s** before starting another call")

        status = await embeds.default(ctx, "Looking for another server...")
        candidates = await self.db.get_configured_guilds(exclude_guild_id=ctx.guild.id)
        random.shuffle(candidates)

        await self.db.touch_call(ctx.author.id)
        starter = await self.db.ensure_user(ctx.author.id)
        self.phone._ringing_guilds.add(ctx.guild.id)

        try:
            for row in candidates[:25]:
                other_gid = row["guild_id"]
                other_cid = row["channel_id"]
                if other_gid in self.phone._ringing_guilds:
                    continue
                if self.phone.get_call_for_guild(other_gid):
                    continue

                other_channel = self.bot.get_channel(other_cid)
                if other_channel is None:
                    try:
                        other_channel = await self.bot.fetch_channel(other_cid)
                    except discord.HTTPException:
                        continue
                if not isinstance(other_channel, discord.TextChannel):
                    continue

                self.phone._ringing_guilds.add(other_gid)
                await embeds.default(
                    ctx,
                    "Calling another server... waiting for them to answer",
                    message=status,
                )

                view = CallAcceptView(
                    ringing_server_message(starter["phone_id"]),
                    allow_anyone=True,
                    timeout=RING_TIMEOUT,
                    server_call=True,
                )
                try:
                    ring = await other_channel.send(view=view)
                except discord.HTTPException:
                    self.phone._ringing_guilds.discard(other_gid)
                    continue

                view.message = ring
                await view.wait()

                if view.value is not True:
                    self.phone._ringing_guilds.discard(other_gid)
                    continue

                accepter = await self.db.ensure_user(view.accepter_id or ctx.author.id)
                call = await self.phone.connect_server_call(
                    ctx.guild.id,
                    settings["channel_id"],
                    other_gid,
                    other_cid,
                    self.db.display_name(starter),
                    self.db.display_name(accepter),
                    ctx.author.id,
                    view.accepter_id or ctx.author.id,
                    accepter=view.accepter,
                )
                self.phone._ringing_guilds.discard(other_gid)
                if not call:
                    return await embeds.deny(ctx, "Failed to connect the servers", message=status)
                who = view.accepter.mention if view.accepter is not None else "someone"
                return await embeds.success(
                    ctx,
                    f"Servers are **connected**. Accepted by {who}",
                    message=status,
                )

            return await embeds.warn(ctx, "No other servers answered. Try later", message=status)
        finally:
            self.phone._ringing_guilds.discard(ctx.guild.id)

    # ------------------------------------------------------------------
    # overview & report
    # ------------------------------------------------------------------

    @call_group.command(
        name="menu",
        description="View your Call settings, caller ID and blocked callers",
        syntax="/call menu",
        example="/call menu",
        bot="none",
        extras={"legacy_name": "call overview"},
    )
    async def phone_overview(self, ctx: commands.Context):
        if not await self._require_not_banned(ctx):
            return
        from commands.security.overview import CallSettings, open_panel

        await open_panel(ctx, CallSettings)

    @call_group.command(
        name="report",
        description="Report a phone id for abuse",
        syntax="/call report (phone id) [reason]",
        example="/call report 29121 harassment",
        bot="none",
    )
    @app_commands.describe(
        phone_id="The phone ID to report",
        reason="Reason for reporting this phone user",
    )
    async def phone_report(self, ctx: commands.Context, phone_id: str, *, reason: str | None = None):
        profile = await self.db.resolve_target(phone_id)
        if not profile:
            return await embeds.warn(ctx, "Unknown **phone id**")

        reporter = await self.db.ensure_user(ctx.author.id)
        await self.phone.send_report(
            kind="user report",
            reported_phone_id=profile["phone_id"],
            reported_user_id=profile["user_id"],
            reporter_phone_id=reporter["phone_id"],
            reporter_user_id=ctx.author.id,
            reason=(reason or "no reason provided").strip(),
            auto=False,
        )
        return await embeds.success(ctx, f"Report submitted for phone id `{profile['phone_id']}`")


MATCH_LIMIT = 25


async def setup(bot: commands.Bot):
    await bot.add_cog(Phone(bot))
