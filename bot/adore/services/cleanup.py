"""Periodic cleanup for stale guild/channel-bound config.

Removes or disables rows that point at servers the bot is no longer in,
or Discord channels that no longer exist - so pollers stop retrying forever.
"""

from __future__ import annotations

import logging

import discord
from discord.ext import tasks

log = logging.getLogger("bloob.cleanup")

# How often to sweep the database for dead destinations.
CLEANUP_INTERVAL_HOURS = 1


class CleanupService:
    def __init__(self, bot):
        self.bot = bot
        self.cleanup_loop.start()

    def stop(self):
        self.cleanup_loop.cancel()

    @tasks.loop(hours=CLEANUP_INTERVAL_HOURS)
    async def cleanup_loop(self):
        try:
            await self.run()
        except Exception as exc:
            log.warning("Cleanup sweep failed: %s", exc)

    @cleanup_loop.before_loop
    async def before_cleanup(self):
        await self.bot.wait_until_ready()
        # Run once shortly after ready so dead YouTube subs are gone before
        # the next social-notification poll cycle piles up.
        try:
            await self.run()
        except Exception as exc:
            log.warning("Initial cleanup sweep failed: %s", exc)

    async def run(self) -> dict:
        """Run all cleanup passes. Returns counts of actions taken."""
        if not self.bot.guildsdb or not self.bot.guildsdb.pg:
            return {}

        counts = {
            "social_removed": 0,
            "bump_disabled": 0,
            "bump_channel_cleared": 0,
            "birthday_disabled": 0,
            "birthday_channel_cleared": 0,
        }

        counts["social_removed"] = await self._cleanup_social_notifications()
        bump_d, bump_c = await self._cleanup_bump_reminders()
        counts["bump_disabled"] = bump_d
        counts["bump_channel_cleared"] = bump_c
        bday_d, bday_c = await self._cleanup_birthdays()
        counts["birthday_disabled"] = bday_d
        counts["birthday_channel_cleared"] = bday_c

        total = sum(counts.values())
        if total:
            log.info(
                "Cleanup: social=%s bump_off=%s bump_ch=%s birthday_off=%s birthday_ch=%s",
                counts["social_removed"],
                counts["bump_disabled"],
                counts["bump_channel_cleared"],
                counts["birthday_disabled"],
                counts["birthday_channel_cleared"],
            )
        else:
            log.debug("Cleanup: nothing stale")

        return counts

    async def _channel_alive(self, guild: discord.Guild, channel_id: int) -> bool:
        channel = guild.get_channel(int(channel_id))
        if isinstance(channel, (discord.TextChannel, discord.Thread, discord.VoiceChannel, discord.ForumChannel)):
            return True
        try:
            fetched = await self.bot.fetch_channel(int(channel_id))
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return False
        if not isinstance(
            fetched,
            (discord.TextChannel, discord.Thread, discord.VoiceChannel, discord.ForumChannel),
        ):
            return False
        owner = getattr(fetched, "guild", None)
        return bool(owner and owner.id == guild.id)

    async def _cleanup_social_notifications(self) -> int:
        rows = await self.bot.guildsdb.get_social_notifications()
        removed = 0
        for row in rows:
            guild = self.bot.get_guild(int(row["guild_id"]))
            if not guild:
                await self.bot.guildsdb.remove_social_notification_by_id(row["id"])
                removed += 1
                continue
            if not await self._channel_alive(guild, row["channel_id"]):
                await self.bot.guildsdb.remove_social_notification_by_id(row["id"])
                removed += 1
        return removed

    async def _cleanup_bump_reminders(self) -> tuple[int, int]:
        pg = self.bot.guildsdb.pg
        rows = await pg.fetch(
            """SELECT guild_id, channel_id, enabled
               FROM guild_bump_reminder
               WHERE enabled = true OR channel_id IS NOT NULL"""
        )
        disabled = 0
        cleared = 0
        for row in rows:
            guild_id = row["guild_id"]
            guild = self.bot.get_guild(guild_id)
            if not guild:
                if row["enabled"]:
                    await self.bot.guildsdb.set_bump_reminder_enabled(str(guild_id), False)
                    disabled += 1
                continue
            channel_id = row["channel_id"]
            if channel_id and not await self._channel_alive(guild, channel_id):
                await pg.execute(
                    "UPDATE guild_bump_reminder SET channel_id = NULL WHERE guild_id = $1",
                    guild_id,
                )
                cleared += 1
        return disabled, cleared

    async def _cleanup_birthdays(self) -> tuple[int, int]:
        pg = self.bot.guildsdb.pg
        rows = await pg.fetch(
            """SELECT guild_id, channel_id, enabled
               FROM guild_birthday
               WHERE enabled = true OR channel_id IS NOT NULL"""
        )
        disabled = 0
        cleared = 0
        for row in rows:
            guild_id = row["guild_id"]
            guild = self.bot.get_guild(guild_id)
            if not guild:
                if row["enabled"]:
                    await self.bot.guildsdb.set_birthday_enabled(str(guild_id), False)
                    disabled += 1
                continue
            channel_id = row["channel_id"]
            if channel_id and not await self._channel_alive(guild, channel_id):
                await pg.execute(
                    "UPDATE guild_birthday SET channel_id = NULL WHERE guild_id = $1",
                    int(guild_id),
                )
                cleared += 1
        return disabled, cleared
