"""Logs bloob being added to or removed from a server, in the logs server's "server adds" channel.

The cards have the same look as bloob's server logs and scripts/logcard.py: `### icon Title`, a divider, a
summary with the server icon beside it, **bold-label** blocks and a small footer.

Who added bloob comes from Discord's USER_JOIN system message (its `actor` field, 2026-11), read from the
server's system channel, falling back to the audit log. Who removed it comes from the kick/ban audit entry.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

import discord
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, clip, separator, text
from utils.constants import GUILD_LOG_CHANNEL_ID, emote

log = logging.getLogger("bloob.devlog")

USER_JOIN = 7  # message type of "X joined the server"; for a bot it carries `actor`


def _ts(when: datetime | None) -> int | None:
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return int(when.timestamp())


def _person(user_id: int | None) -> str:
    return f"<@{user_id}> (`{user_id}`)"


def _log_card(icon: str, title: str, summary: str, blocks: list[tuple[str, str]], foot: str, thumb: str | None):
    items: list[discord.ui.Item] = [text(f"### {icon} {title}"), separator()]
    body = discord.ui.TextDisplay(content=clip(summary, 1000))
    items.append(discord.ui.Section(body, accessory=discord.ui.Thumbnail(thumb)) if thumb else body)
    items.extend(text(f"**{label}**\n{value}") for label, value in blocks if value)
    items.append(text(f"-# {foot} • <t:{int(discord.utils.utcnow().timestamp())}:f>"))
    layout = discord.ui.LayoutView(timeout=None)
    layout.add_item(discord.ui.Container(*items))
    return layout


class DevLog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.guild_log_channel_id = getattr(bot.config, "guild_log_channel_id", GUILD_LOG_CHANNEL_ID)
        self._guild_meta: dict[int, dict] = {}
        self._pending_removers: dict[int, int] = {}

    async def _resolve_log_channel(self, channel_id: int) -> discord.abc.Messageable | None:
        # Archived threads aren't cached, so fall back to fetching them.
        channel = self.bot.get_channel(channel_id)
        if isinstance(channel, (discord.TextChannel, discord.Thread)):
            return channel
        try:
            fetched = await self.bot.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            log.warning("Guild log channel %s not found or inaccessible", channel_id)
            return None
        return fetched if isinstance(fetched, (discord.TextChannel, discord.Thread)) else None

    def _store_meta(self, guild: discord.Guild) -> None:
        me = guild.me
        self._guild_meta[guild.id] = {
            "name": guild.name,
            "member_count": guild.member_count,
            "owner_id": guild.owner_id,
            "icon_url": guild.icon.url if guild.icon else None,
            "joined_at": me.joined_at if me else None,
        }

    async def _adder_from_system_message(self, guild: discord.Guild) -> int | None:
        """The `actor` on the "bloob joined" system message. discord.py doesn't parse it, so read the raw message."""
        channel = guild.system_channel
        me = self.bot.user
        if channel is None or me is None:
            return None
        await asyncio.sleep(3)  # the system message comes just after GUILD_CREATE
        try:
            raw = await self.bot.http.logs_from(channel.id, 10)
        except (discord.Forbidden, discord.HTTPException):
            return None
        for message in raw:
            if message.get("type") == USER_JOIN and str(message.get("author", {}).get("id")) == str(me.id):
                actor = message.get("actor") or {}
                return int(actor["id"]) if actor.get("id") else None
        return None

    async def _adder_from_audit_log(self, guild: discord.Guild) -> int | None:
        me = guild.me or self.bot.user
        if me is None:
            return None
        try:
            async for entry in guild.audit_logs(limit=6, action=discord.AuditLogAction.bot_add):
                if getattr(entry.target, "id", None) == me.id:
                    return entry.user.id if entry.user else None
        except (discord.Forbidden, discord.HTTPException):
            return None
        return None

    def _server_block(self, members: int | None, owner_id: int | None, created: int | None) -> str:
        lines = []
        if members is not None:
            lines.append(f"**Members**: {members:,}")
        if owner_id:
            lines.append(f"**Owner**: {_person(owner_id)}")
        if created:
            lines.append(f"**Created**: <t:{created}:D> (<t:{created}:R>)")
        return "\n".join(lines)

    async def _send(self, layout: discord.ui.LayoutView, what: str) -> None:
        channel = await self._resolve_log_channel(self.guild_log_channel_id)
        if not channel:
            return
        try:
            await channel.send(view=layout, allowed_mentions=ALLOWED_MENTIONS)
        except discord.HTTPException as exc:
            log.warning("Failed to send guild %s log: %s", what, exc)

    async def log_guild_join(self, guild: discord.Guild) -> None:
        adder = await self._adder_from_system_message(guild) or await self._adder_from_audit_log(guild)
        summary = f"**{discord.utils.escape_markdown(guild.name)}** added bloob"
        if adder:
            summary += f"\nAdded by {_person(adder)}"
        blocks = [
            ("Server", self._server_block(guild.member_count, guild.owner_id, _ts(guild.created_at))),
            ("bloob Is Now In", f"{len(self.bot.guilds):,} servers"),
        ]
        icon = guild.icon.url if guild.icon else None
        await self._send(
            _log_card(emote.log_join, "bloob Added to a Server", summary, blocks, f"Server ID: {guild.id}", icon),
            "join",
        )

    async def log_guild_leave(self, guild: discord.Guild) -> None:
        meta = self._guild_meta.pop(guild.id, {})
        remover = self._pending_removers.pop(guild.id, None)
        name = meta.get("name") or guild.name or "A server"
        summary = f"**{discord.utils.escape_markdown(name)}** removed bloob"
        joined = _ts(meta.get("joined_at"))
        if joined:
            summary += f" after being there since <t:{joined}:D>"
        if remover:
            summary += f"\nRemoved by {_person(remover)}"
        members = meta.get("member_count", guild.member_count)
        blocks = [
            ("Server", self._server_block(members, meta.get("owner_id", guild.owner_id), None)),
            ("bloob Is Now In", f"{len(self.bot.guilds):,} servers"),
        ]
        icon = meta.get("icon_url") or (guild.icon.url if guild.icon else None)
        await self._send(
            _log_card(emote.log_leave, "bloob Removed from a Server", summary, blocks, f"Server ID: {guild.id}", icon),
            "leave",
        )

    @commands.Cog.listener()
    async def on_ready(self):
        for guild in self.bot.guilds:
            self._store_meta(guild)

    @commands.Cog.listener()
    async def on_audit_log_entry_create(self, entry: discord.AuditLogEntry):
        """Capture who removed the bot before on_guild_remove fires."""
        if not self.bot.user:
            return
        if entry.action not in (discord.AuditLogAction.kick, discord.AuditLogAction.ban):
            return
        try:
            target = entry.target
        except Exception:
            return
        if not target or getattr(target, "id", None) != self.bot.user.id:
            return
        if entry.user:
            self._pending_removers[entry.guild.id] = entry.user.id

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild):
        self._store_meta(guild)
        await self.log_guild_join(guild)

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild):
        if guild.name or guild.id in self._guild_meta:
            await self.log_guild_leave(guild)


async def setup(bot: commands.Bot):
    await bot.add_cog(DevLog(bot))
