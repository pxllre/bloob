import asyncio
import logging

import discord
from discord.ext import commands
from utils.honeypot import (
    VALID_PUNISHMENTS,
    build_honeypot_dm_view,
    build_honeypot_warning_view,
)

log = logging.getLogger("bloob.honeypot")


class HoneypotEvents(commands.Cog):
    """Punish anyone who messages a configured honeypot channel."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._processing: set[tuple[int, int]] = set()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild or message.author.bot or message.webhook_id:
            return

        if not isinstance(message.author, discord.Member):
            return

        guild_id = str(message.guild.id)

        async def load_channels() -> dict[int, dict]:
            rows = await self.bot.guildsdb.get_honeypot_channels(guild_id)
            return {int(row["channel_id"]): row for row in rows}

        channels = await self.bot.event_cache.honeypot_channels(guild_id, load_channels)
        config = channels.get(message.channel.id)
        if not config:
            return

        key = (message.guild.id, message.author.id)
        if key in self._processing:
            return
        self._processing.add(key)

        try:
            await self._trap(message, config)
        finally:
            self._processing.discard(key)

    async def _trap(self, message: discord.Message, config: dict):
        member = message.author
        guild = message.guild
        punishment = (config.get("punishment") or "softban").lower()
        if punishment not in VALID_PUNISHMENTS:
            punishment = "softban"

        # Can't moderate the owner or members above the bot
        if member.id == guild.owner_id:
            return
        if member.top_role >= guild.me.top_role:
            return

        reason = "Honey trap activated"
        invite_url = await self.bot.moderation.create_punishment_invite(guild)

        # DM before removing them so the invite is useful
        await self._send_dm(member, guild, invite_url, punishment)

        try:
            if punishment == "kick":
                try:
                    await message.delete()
                except (discord.Forbidden, discord.HTTPException):
                    pass
                # Logged below; keep the audit log listener from adding a second case
                self.bot.moderation.mark_audit_handled(guild.id, member.id, "kick")
                await member.kick(reason=reason)
                await self.bot.moderation.add_case_and_log(guild, "kick", guild.me, member, reason)
            elif punishment == "ban":
                self.bot.moderation.mark_audit_handled(guild.id, member.id, "ban")
                try:
                    await member.ban(reason=reason, delete_message_seconds=86400)
                except discord.Forbidden:
                    self.bot.moderation.unmark_audit_handled(guild.id, member.id, "ban")
                    return
                await self.bot.moderation.add_case_and_log(guild, "ban", guild.me, member, reason)
            else:
                # softban: ban (delete 24h) then unban
                self.bot.moderation.mark_audit_handled(guild.id, member.id, "ban")
                self.bot.moderation.mark_audit_handled(guild.id, member.id, "unban")
                try:
                    await member.ban(reason=reason, delete_message_seconds=86400)
                    await guild.unban(member, reason="Honey trap softban unban")
                except discord.Forbidden:
                    self.bot.moderation.unmark_audit_handled(guild.id, member.id, "ban")
                    self.bot.moderation.unmark_audit_handled(guild.id, member.id, "unban")
                    return
                await self.bot.moderation.add_case_and_log(guild, "softban", guild.me, member, reason, "1d")
        except discord.Forbidden:
            log.warning(
                "[HONEYPOT] Missing permissions to %s %s in %s",
                punishment,
                member.id,
                guild.id,
            )
            return
        except discord.HTTPException as exc:
            log.error(
                "[HONEYPOT] Failed to %s %s in %s: %s",
                punishment,
                member.id,
                guild.id,
                exc,
            )
            return

        kicks = await self.bot.guildsdb.increment_honeypot_kicks(str(guild.id), message.channel.id)
        if kicks is not None:
            asyncio.create_task(self._update_bait_message(message.channel, config, kicks, punishment))

        log.info(
            "[HONEYPOT] %s %s (%s) in #%s (%s)",
            punishment,
            member,
            member.id,
            message.channel,
            guild.id,
        )

    async def _send_dm(
        self,
        member: discord.Member,
        guild: discord.Guild,
        invite_url: str | None,
        punishment: str,
    ):
        try:
            dm = member.dm_channel or await member.create_dm()
            view = build_honeypot_dm_view(member, guild, invite_url, punishment)
            await dm.send(
                view=view,
                allowed_mentions=discord.AllowedMentions(users=True),
            )
        except (discord.Forbidden, discord.HTTPException) as exc:
            log.debug("[HONEYPOT] Could not DM %s: %s", member.id, exc)

    async def _update_bait_message(
        self,
        channel: discord.abc.Messageable,
        config: dict,
        kicks: int,
        punishment: str,
    ):
        message_id = config.get("message_id")
        if not message_id:
            return

        try:
            msg = await channel.fetch_message(message_id)
            await msg.edit(view=build_honeypot_warning_view(kicks, punishment))
        except (discord.NotFound, discord.Forbidden, discord.HTTPException) as exc:
            log.debug("[HONEYPOT] Failed to update bait message: %s", exc)


async def setup(bot: commands.Bot):
    await bot.add_cog(HoneypotEvents(bot))
