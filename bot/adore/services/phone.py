"""Anonymous phone call service - matching, filters, live sessions, reports."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

import discord
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from services.phone_templates import (
    accepted_server_message,
    accepted_user_message,
    connected_server_message,
    connected_user_message,
    disabled_call_message,
    disconnect_hint,
    missed_call_message,
    rejected_call_message,
)
from utils.constants import REPORT_LOG_CHANNEL_ID
from utils.setup import color

log = logging.getLogger("bloob.phone")

RING_TIMEOUT = 60
MISSED_DISABLE_ID = "phonecall:disable"
CALL_COOLDOWN = 30
IDLE_TIMEOUT = 300
# Random user calls pick from people seen active this recently (seconds). The bot
# runs without the presences intent, so Discord's online status isn't available.
ACTIVE_WINDOW = 900

INVITE_RE = re.compile(
    r"(?:https?:\/\/)?(?:www\.|ptb\.|canary\.)?discord(?:app)?\.(?:(?:com|gg)"
    r"[/\\]+(?:invite|servers)[/\\]+[a-z0-9-_]+)|(?:https?://)?(?:www\.)?"
    r"(?:dsc\.gg|invite\.gg+|discord\.link|(?:discord\.(gg|io|me|li|id))"
    r"|disboard\.org)[/\\]+[a-z0-9-_/]+",
    re.IGNORECASE,
)

SLUR_RE = re.compile(
    r"\b("
    r"nigg(?:a|er|ers)?|faggot|faggots|fag\b|retard(?:ed|s)?|"
    r"tranny|trannies|kike|kikes|chink|chinks|spic|spics|"
    r"coon|coons|raper|rapist"
    r")\b",
    re.IGNORECASE,
)

PROMO_RE = re.compile(
    r"("
    r"join\s+(?:my|this|our|the)\s+(?:discord\s+)?server|"
    r"come\s+(?:to|join)\s+(?:my|this|our)\s+server|"
    r"check\s+out\s+(?:my|this|our)\s+(?:discord\s+)?server|"
    r"(?:pls|please|plz)\s+(?:join|invite)|"
    r"(?:^|\s)/(?:invite|join|discord|server|boost)\b|"
    r"(?:free|cheap)\s+nitro|"
    r"dm\s+me\s+for\s+(?:nitro|server|invite|boosts?)|"
    r"invite\s+link|"
    r"add\s+me\s+(?:on|to)\s+(?:discord|my\s+server)|"
    r"my\s+discord\s+(?:server|invite)|"
    r"selling\s+(?:nitro|boosts?)|"
    r"promo\s*code"
    r")",
    re.IGNORECASE,
)

HANGUP_RE = re.compile(
    r"^(?:hangup|hang\s*up|"
    r"(?:userphone|serverphone|phone)\s+(?:hangup|hang\s*up))\b",
    re.IGNORECASE,
)


def phone_embed(description: str, *, accent: int | None = None) -> discord.Embed:
    embed = discord.Embed(description=description)
    if accent is not None:
        embed.colour = accent
    return embed


def phone_card(
    description: str, *controls: discord.ui.Item, accent: int | None = None, timeout: float | None = None
) -> discord.ui.LayoutView:
    """A phone message as a card, with its buttons in a row after a separator."""
    items = [discord.ui.TextDisplay(description)]
    if controls:
        items += [discord.ui.Separator(), discord.ui.ActionRow(*controls)]
    return layout_view(*items, accent=accent, timeout=timeout)


@dataclass
class CallEndpoint:
    kind: str  # "user_dm" | "guild_channel"
    user_id: int | None = None
    guild_id: int | None = None
    channel_id: int | None = None


@dataclass
class PhoneCall:
    call_id: int
    call_type: str  # "user" | "server"
    status: str  # "ringing" | "active"
    endpoint_a: CallEndpoint
    endpoint_b: CallEndpoint
    display_a: str = "Bloob user#00000"
    display_b: str = "Bloob user#00000"
    participants: set[int] = field(default_factory=set)
    msg_map: dict[int, tuple[int, int]] = field(default_factory=dict)
    reverse_map: dict[int, tuple[int, int]] = field(default_factory=dict)
    last_activity: float = field(default_factory=time.monotonic)
    idle_task: asyncio.Task | None = None


class CallAcceptView(discord.ui.LayoutView):
    def __init__(
        self,
        text: str,
        *,
        allowed_ids: set[int] | None = None,
        allow_anyone: bool = False,
        timeout: float = RING_TIMEOUT,
        server_call: bool = False,
    ):
        super().__init__(timeout=timeout)
        self.allowed_ids = allowed_ids or set()
        self.allow_anyone = allow_anyone
        self.server_call = server_call
        self.value: bool | None = None
        self.accepter_id: int | None = None
        self.accepter: discord.abc.User | None = None
        self.message: discord.Message | None = None
        self.buttons = []
        for label, style, callback in (
            ("Accept", discord.ButtonStyle.green, self.accept),
            ("Reject", discord.ButtonStyle.red, self.reject),
            ("Disable", discord.ButtonStyle.grey, self.disable),
        ):
            button = discord.ui.Button(label=label, style=style)
            button.callback = callback
            self.buttons.append(button)
        self.draw(text)

    def draw(self, text: str, accent: int | None = None):
        """Show text in the card, above the buttons."""
        self.clear_items()
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(text),
                discord.ui.Separator(),
                discord.ui.ActionRow(*self.buttons),
                accent_colour=accent,
            )
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if hasattr(interaction.client, "system") and await interaction.client.system.isblacklisteduser(
            str(interaction.user.id)
        ):
            return False
        if self.allow_anyone:
            return True
        if interaction.user.id not in self.allowed_ids:
            from embeds.views import not_for_you

            await not_for_you(interaction, "call")
            return False
        return True

    def _result(self, user: discord.abc.User, accepted: bool, disabled: bool = False) -> tuple[str, int | None]:
        if accepted:
            description = accepted_server_message(user) if self.server_call else accepted_user_message()
            accent = color.success
        elif disabled:
            description = disabled_call_message(user, self.server_call)
            accent = color.warn
        else:
            description = rejected_call_message()
            accent = color.warn
        return description, accent

    async def _finish(self, interaction: discord.Interaction, value: bool, disabled: bool = False):
        self.value = value
        self.accepter_id = interaction.user.id
        self.accepter = interaction.user
        for item in self.buttons:
            item.disabled = True
        self.draw(*self._result(interaction.user, value, disabled))
        await interaction.response.edit_message(embed=None, view=self)
        self.stop()

    async def accept(self, interaction: discord.Interaction):
        await self._finish(interaction, True)

    async def reject(self, interaction: discord.Interaction):
        await self._finish(interaction, False)

    async def disable(self, interaction: discord.Interaction):
        bot = interaction.client
        if self.server_call:
            allowed, _ = await bot.perms.resolve(interaction.guild, interaction.user, "manage_channels")
            if not allowed:
                import embeds.embed as embeds

                card = embeds.interaction_card(
                    interaction, "You need **Manage Channels** to turn off server calls", level="warn"
                )
                return await interaction.response.send_message(view=card, ephemeral=True)
            await bot.phonedb.set_guild_phone(interaction.guild.id, enabled=False)
        else:
            await bot.phonedb.set_enabled(interaction.user.id, False)
        await self._finish(interaction, False, disabled=True)

    async def on_timeout(self):
        self.value = False
        for item in self.buttons:
            item.disabled = True
        if self.message:
            try:
                if self.server_call:
                    # Nobody answered: take the ring off the other server's channel.
                    await self.message.delete()
                else:
                    # The view stops listening here, so Disable gets an id events.phone answers.
                    disable = discord.ui.Button(
                        label="Disable", style=discord.ButtonStyle.grey, custom_id=MISSED_DISABLE_ID
                    )
                    self.buttons = [disable]
                    self.draw(missed_call_message(), color.warn)
                    await self.message.edit(embed=None, view=self)
            except discord.HTTPException:
                pass


class PhoneReportView(discord.ui.LayoutView):
    """Staff report card - its buttons are handled by events.phone on_interaction."""

    def __init__(
        self,
        embed: discord.Embed,
        reporter_id: int,
        reported_id: int,
        *,
        show_reporter: bool = True,
    ):
        super().__init__(timeout=None)
        buttons = []
        if show_reporter and reporter_id:
            buttons.append(
                discord.ui.Button(
                    label="Reporter",
                    style=discord.ButtonStyle.secondary,
                    custom_id=f"phone:reporter:{reporter_id}:{reported_id}",
                )
            )
        buttons.append(
            discord.ui.Button(
                label="Respond",
                style=discord.ButtonStyle.primary,
                custom_id=f"phone:respond:{reporter_id}:{reported_id}",
            )
        )
        buttons.append(
            discord.ui.Button(
                label="Warn",
                style=discord.ButtonStyle.danger,
                custom_id=f"phone:warn:{reported_id}:0",
            )
        )
        accent = embed.colour.value if embed.colour else None
        self.add_item(
            discord.ui.Container(
                *embed_items(embed), discord.ui.Separator(), discord.ui.ActionRow(*buttons), accent_colour=accent
            )
        )


class PhoneService:
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._call_seq = 0
        self.active: dict[int, PhoneCall] = {}
        self.by_user: dict[int, int] = {}
        self.by_guild: dict[int, int] = {}
        self.by_channel: dict[int, int] = {}
        self._ringing_users: set[int] = set()
        self._ringing_guilds: set[int] = set()
        # user id -> time.monotonic() of their last message or command
        self.last_active: dict[int, float] = {}

    @property
    def db(self):
        return self.bot.phonedb

    def _next_call_id(self) -> int:
        self._call_seq += 1
        return self._call_seq

    def get_call_for_user(self, user_id: int) -> PhoneCall | None:
        cid = self.by_user.get(user_id)
        return self.active.get(cid) if cid else None

    def get_call_for_guild(self, guild_id: int) -> PhoneCall | None:
        cid = self.by_guild.get(guild_id)
        return self.active.get(cid) if cid else None

    def get_call_for_channel(self, channel_id: int) -> PhoneCall | None:
        cid = self.by_channel.get(channel_id)
        return self.active.get(cid) if cid else None

    def _register(self, call: PhoneCall) -> None:
        self.active[call.call_id] = call
        if call.endpoint_a.user_id:
            self.by_user[call.endpoint_a.user_id] = call.call_id
        if call.endpoint_b.user_id:
            self.by_user[call.endpoint_b.user_id] = call.call_id
        if call.endpoint_a.guild_id:
            self.by_guild[call.endpoint_a.guild_id] = call.call_id
        if call.endpoint_b.guild_id:
            self.by_guild[call.endpoint_b.guild_id] = call.call_id
        if call.endpoint_a.channel_id:
            self.by_channel[call.endpoint_a.channel_id] = call.call_id
        if call.endpoint_b.channel_id:
            self.by_channel[call.endpoint_b.channel_id] = call.call_id

    def _unregister(self, call: PhoneCall) -> None:
        self.active.pop(call.call_id, None)
        for uid in list(self.by_user):
            if self.by_user.get(uid) == call.call_id:
                self.by_user.pop(uid, None)
        for gid in list(self.by_guild):
            if self.by_guild.get(gid) == call.call_id:
                self.by_guild.pop(gid, None)
        for ch in list(self.by_channel):
            if self.by_channel.get(ch) == call.call_id:
                self.by_channel.pop(ch, None)

    async def cooldown_remaining(self, user_id: int) -> float:
        profile = await self.db.ensure_user(user_id)
        last = profile.get("last_call_at")
        if not last:
            return 0.0
        if last.tzinfo is None:
            last = last.replace(tzinfo=UTC)
        elapsed = (datetime.now(UTC) - last).total_seconds()
        return max(0.0, CALL_COOLDOWN - elapsed)

    def mark_active(self, user_id: int) -> None:
        """Remember that a user just sent a message or used a command."""
        now = time.monotonic()
        self.last_active[user_id] = now
        if len(self.last_active) > 5000:
            cutoff = now - ACTIVE_WINDOW
            self.last_active = {uid: ts for uid, ts in self.last_active.items() if ts >= cutoff}

    async def find_user_candidates(self, caller_id: int) -> list[int]:
        """People active in the last ACTIVE_WINDOW seconds who take user calls.

        Most recently active first; user calls are on unless someone opted out.
        """
        cutoff = time.monotonic() - ACTIVE_WINDOW
        recent = sorted(
            (uid for uid, ts in self.last_active.items() if ts >= cutoff and uid != caller_id),
            key=lambda uid: self.last_active[uid],
            reverse=True,
        )
        candidates: list[int] = []
        for uid in recent[:200]:
            if uid in self.by_user or uid in self._ringing_users:
                continue
            user = self.bot.get_user(uid)
            if user is not None and user.bot:
                continue
            profile = await self.db.get_by_user(uid)
            if profile and profile.get("banned"):
                continue
            if not self.db.is_receiving(profile) or (profile and profile.get("missed_call")):
                continue
            if await self.bot.system.isblacklisteduser(str(uid)):
                continue
            if await self.db.is_blocked_either(caller_id, uid):
                continue
            candidates.append(uid)
            if len(candidates) >= 50:
                break
        return candidates

    async def open_dm(self, user_id: int) -> discord.DMChannel | None:
        user = self.bot.get_user(user_id)
        if user is None:
            try:
                user = await self.bot.fetch_user(user_id)
            except discord.HTTPException:
                return None
        try:
            return await user.create_dm()
        except discord.HTTPException:
            return None

    async def send_report(
        self,
        *,
        kind: str,
        reported_phone_id: int | None,
        reported_user_id: int | None,
        reporter_phone_id: int | None = None,
        reporter_user_id: int | None = None,
        reason: str,
        content: str | None = None,
        auto: bool = False,
    ) -> None:
        from embeds.stafflogs import report_log

        report_channel_id = getattr(self.bot.config, "report_log_channel_id", None) or REPORT_LOG_CHANNEL_ID
        channel = self.bot.get_channel(report_channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(report_channel_id)
            except discord.HTTPException:
                log.warning("Phone report channel unavailable")
                return

        reported_tag = f"#{reported_phone_id}" if reported_phone_id is not None else "unknown"
        reported_username = None
        reporter_username = None
        if reported_user_id:
            user = self.bot.get_user(reported_user_id)
            reported_username = user.name if user else None
        if reporter_user_id:
            user = self.bot.get_user(reporter_user_id)
            reporter_username = user.name if user else None

        author_icon = self.bot.user.display_avatar.url if self.bot.user else None
        headline = (
            f"Phone #{reported_phone_id} has been reported"
            if reported_phone_id is not None
            else "Phone user has been reported"
        )
        embed = report_log(
            headline=headline,
            author_name="phone auto reported" if auto else "phone reported",
            author_icon=author_icon,
            reported_label="Phone",
            reported_tag=reported_tag,
            reported_user_id=reported_user_id,
            reported_username=reported_username,
            reporter_tag=(f"#{reporter_phone_id}" if reporter_phone_id is not None else "-"),
            reporter_user_id=None if auto else reporter_user_id,
            reporter_username=None if auto else reporter_username,
            reason=reason,
            snippet=content,
            footer=f"Type: {kind}",
            include_reporter=not auto,
        )

        reporter = 0 if auto else (reporter_user_id or 0)
        reported = reported_user_id or 0
        view = PhoneReportView(
            embed,
            reporter,
            reported,
            show_reporter=bool(not auto and reporter),
        )

        try:
            await channel.send(view=view, allowed_mentions=ALLOWED_MENTIONS)
        except discord.HTTPException as exc:
            log.warning("Failed to send phone report: %s", exc)

    def classify_content(self, content: str) -> tuple[bool, str | None]:
        """Return (blocked, auto_report_reason)."""
        if INVITE_RE.search(content):
            return True, "invite link"
        if PROMO_RE.search(content):
            return True, "server promotion"
        if SLUR_RE.search(content):
            return False, "hardcore slur"
        return False, None

    def format_line(self, display: str, content: str) -> str:
        return f"**{display}**: {content}"

    def report_tip(self, phone_id: int) -> str:
        return f"feel free to report the user with **/call report {phone_id}** and we will verify"

    async def _resolve_endpoint_channel(self, endpoint: CallEndpoint):
        if endpoint.kind == "user_dm":
            return await self.open_dm(endpoint.user_id)
        channel = self.bot.get_channel(endpoint.channel_id)
        if channel is None and endpoint.channel_id:
            try:
                channel = await self.bot.fetch_channel(endpoint.channel_id)
            except discord.HTTPException:
                return None
        return channel

    async def _notify_endpoints(self, call: PhoneCall, *, embed: discord.Embed) -> None:
        for endpoint in (call.endpoint_a, call.endpoint_b):
            channel = await self._resolve_endpoint_channel(endpoint)
            if not channel:
                continue
            try:
                await channel.send(
                    view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
                    allowed_mentions=ALLOWED_MENTIONS,
                )
            except discord.HTTPException:
                pass

    async def end_call(self, call: PhoneCall, reason: str = "ended") -> None:
        if call.call_id not in self.active:
            return
        if call.idle_task and not call.idle_task.done():
            call.idle_task.cancel()
        self._unregister(call)

        for uid in call.participants:
            self._ringing_users.discard(uid)
            try:
                await self.db.increment_hangups(uid)
            except Exception:
                log.exception("end_call failed")

        if call.endpoint_a.guild_id:
            self._ringing_guilds.discard(call.endpoint_a.guild_id)
        if call.endpoint_b.guild_id:
            self._ringing_guilds.discard(call.endpoint_b.guild_id)

        descriptions = {
            "hangup": "The call was **disconnected**.",
            "reject": "The call was **rejected**.",
            "timeout": "The call **timed out**.",
            "idle": "The call ended due to **inactivity**.",
            "error": "The call ended due to an **error**.",
            "ban": "The call ended because a participant was **phone banned**.",
            "reset": "The call ended because a participant was **reset**.",
        }
        text = descriptions.get(reason, "The call has **ended**.")
        text += disconnect_hint()
        embed = phone_embed(text, accent=color.warn)
        await self._notify_endpoints(call, embed=embed)

    async def _idle_watch(self, call: PhoneCall) -> None:
        try:
            while call.call_id in self.active:
                await asyncio.sleep(15)
                if time.monotonic() - call.last_activity >= IDLE_TIMEOUT:
                    await self.end_call(call, "idle")
                    return
        except asyncio.CancelledError:
            return

    def _start_idle(self, call: PhoneCall) -> None:
        if call.idle_task and not call.idle_task.done():
            call.idle_task.cancel()
        call.idle_task = asyncio.create_task(self._idle_watch(call))

    async def connect_user_call(
        self,
        caller_id: int,
        callee_id: int,
        caller_display: str,
        callee_display: str,
    ) -> PhoneCall | None:
        if await self.bot.system.isblacklisteduser(str(caller_id)) or await self.bot.system.isblacklisteduser(
            str(callee_id)
        ):
            return None

        caller_dm = await self.open_dm(caller_id)
        callee_dm = await self.open_dm(callee_id)
        if not caller_dm or not callee_dm:
            return None

        call = PhoneCall(
            call_id=self._next_call_id(),
            call_type="user",
            status="active",
            endpoint_a=CallEndpoint(
                kind="user_dm",
                user_id=caller_id,
                channel_id=caller_dm.id,
            ),
            endpoint_b=CallEndpoint(
                kind="user_dm",
                user_id=callee_id,
                channel_id=callee_dm.id,
            ),
            display_a=caller_display,
            display_b=callee_display,
            participants={caller_id, callee_id},
        )
        self._register(call)
        self._start_idle(call)

        try:
            await self.db.increment_calls(caller_id)
            await self.db.increment_calls(callee_id)
        except Exception:
            log.exception("connect_user_call failed")

        try:
            for dm, display in ((caller_dm, caller_display), (callee_dm, callee_display)):
                connected = phone_embed(connected_user_message(display), accent=color.success)
                await dm.send(
                    view=layout_view(*embed_items(connected), accent=color.success), allowed_mentions=ALLOWED_MENTIONS
                )
        except discord.HTTPException:
            await self.end_call(call, "error")
            return None
        return call

    async def connect_server_call(
        self,
        guild_a: int,
        channel_a: int,
        guild_b: int,
        channel_b: int,
        display_a: str,
        display_b: str,
        starter_id: int,
        accepter_id: int,
        accepter: discord.abc.User | None = None,
    ) -> PhoneCall | None:
        if await self.bot.system.isblacklisteduser(str(starter_id)) or await self.bot.system.isblacklisteduser(
            str(accepter_id)
        ):
            return None

        call = PhoneCall(
            call_id=self._next_call_id(),
            call_type="server",
            status="active",
            endpoint_a=CallEndpoint(
                kind="guild_channel",
                user_id=starter_id,
                guild_id=guild_a,
                channel_id=channel_a,
            ),
            endpoint_b=CallEndpoint(
                kind="guild_channel",
                user_id=accepter_id,
                guild_id=guild_b,
                channel_id=channel_b,
            ),
            display_a=display_a,
            display_b=display_b,
            participants={starter_id, accepter_id},
        )
        self._register(call)
        self._start_idle(call)

        try:
            await self.db.increment_calls(starter_id)
            await self.db.increment_calls(accepter_id)
        except Exception:
            log.exception("connect_server_call failed")

        await self._notify_endpoints(
            call,
            embed=phone_embed(
                connected_server_message(accepter=accepter),
                accent=color.success,
            ),
        )
        return call

    def _endpoint_for_message(
        self, call: PhoneCall, message: discord.Message
    ) -> tuple[CallEndpoint, CallEndpoint, str] | None:
        ch_id = message.channel.id
        if call.endpoint_a.channel_id == ch_id:
            return call.endpoint_a, call.endpoint_b, call.display_a
        if call.endpoint_b.channel_id == ch_id:
            return call.endpoint_b, call.endpoint_a, call.display_b

        if call.call_type == "user" and message.guild is None:
            if message.author.id == call.endpoint_a.user_id:
                return call.endpoint_a, call.endpoint_b, call.display_a
            if message.author.id == call.endpoint_b.user_id:
                return call.endpoint_b, call.endpoint_a, call.display_b
        return None

    async def _get_prefixes(self, message: discord.Message) -> list[str]:
        getter = self.bot.command_prefix
        if callable(getter):
            prefixes = getter(self.bot, message)
            if asyncio.iscoroutine(prefixes):
                prefixes = await prefixes
        else:
            prefixes = getter or ","
        if isinstance(prefixes, str):
            prefixes = [prefixes]
        return [prefix for prefix in prefixes if prefix]

    async def _strip_command_prefix(self, message: discord.Message) -> str | None:
        content = (message.content or "").lstrip()
        if not content:
            return None
        for prefix in await self._get_prefixes(message):
            if content.startswith(prefix):
                return content[len(prefix) :].strip()
        return None

    async def _is_prefixed_hangup(self, message: discord.Message) -> bool:
        rest = await self._strip_command_prefix(message)
        if rest is None:
            return False
        return bool(HANGUP_RE.match(rest))

    def _is_bare_hangup(self, message: discord.Message) -> bool:
        content = (message.content or "").strip()
        return bool(content) and bool(HANGUP_RE.match(content))

    async def consume_message(self, message: discord.Message) -> bool:
        """Relay call traffic. Return True to skip command processing."""
        if message.author.bot:
            return False

        if message.guild is None:
            call = self.get_call_for_user(message.author.id)
        else:
            call = self.get_call_for_channel(message.channel.id)
            if call is None:
                call = self.get_call_for_guild(message.guild.id)

        if call is None or call.status != "active":
            return False

        # Prefixed hangup (,hangup) - let the hangup command handle feedback
        if await self._is_prefixed_hangup(message):
            return False

        # Bare "hangup" / "hang up" in an active call - end immediately
        # (otherwise it was being relayed as chat and felt like hangup was broken)
        if self._is_bare_hangup(message):
            await self.end_call(call, "hangup")
            return True

        if await self._strip_command_prefix(message) is not None:
            return False

        content = (message.content or "").strip()

        ends = self._endpoint_for_message(call, message)
        if not ends:
            return False

        _source, dest, display = ends

        if call.call_type == "server" and message.channel.id not in {
            call.endpoint_a.channel_id,
            call.endpoint_b.channel_id,
        }:
            return False

        # Attachments/stickers - silently drop (no spam notice)
        if message.attachments or message.stickers:
            return True

        if not content:
            return True

        if await self.bot.system.isblacklisteduser(str(message.author.id)):
            return True

        if await self.db.is_banned(message.author.id):
            return True

        blocked, report_reason = self.classify_content(content)
        profile = await self.db.ensure_user(message.author.id)

        if report_reason:
            await self.send_report(
                kind=report_reason,
                reported_phone_id=profile.get("phone_id"),
                reported_user_id=message.author.id,
                reporter_phone_id=None,
                reporter_user_id=None,
                reason=f"auto: {report_reason}",
                content=content,
                auto=True,
            )

        if blocked:
            dest_channel = await self._resolve_endpoint_channel(dest)
            if dest_channel:
                try:
                    await dest_channel.send(self.report_tip(profile["phone_id"]))
                except discord.HTTPException:
                    pass
            return True

        dest_channel = await self._resolve_endpoint_channel(dest)
        if not dest_channel:
            await self.end_call(call, "error")
            return True

        if call.call_type == "server":
            display = self.db.display_name(profile)
            call.participants.add(message.author.id)

        line = self.format_line(display, content)
        try:
            sent = await dest_channel.send(line)
        except discord.HTTPException:
            await self.end_call(call, "error")
            return True

        call.msg_map[message.id] = (sent.id, dest_channel.id)
        call.reverse_map[sent.id] = (message.id, message.channel.id)
        call.last_activity = time.monotonic()
        return True

    async def relay_reaction(
        self,
        *,
        user_id: int,
        message_id: int,
        channel_id: int,
        emoji: discord.PartialEmoji | str,
        add: bool,
    ) -> None:
        if await self.bot.system.isblacklisteduser(str(user_id)):
            return

        call = self.get_call_for_channel(channel_id) or self.get_call_for_user(user_id)
        if not call or call.status != "active":
            return

        mapped = call.msg_map.get(message_id) or call.reverse_map.get(message_id)
        if not mapped:
            return

        target_msg_id, target_channel_id = mapped
        channel = self.bot.get_channel(target_channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(target_channel_id)
            except discord.HTTPException:
                return

        try:
            message = await channel.fetch_message(target_msg_id)
        except discord.HTTPException:
            return

        try:
            if add:
                await message.add_reaction(emoji)
            else:
                await message.remove_reaction(emoji, self.bot.user)
        except discord.HTTPException:
            pass
        else:
            call.last_activity = time.monotonic()
