"""Birthday celebration service - global DMs, guild announcements, and role grants."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, date, datetime, timedelta, timezone

import discord
import pytz
from discord.ext import tasks
from utils.birthday_vars import apply_birthday_variables, is_birthday_today
from utils.constants import SUPPORT_INVITE_URL

log = logging.getLogger("bloob.birthday")

DEFAULT_GUILD_MESSAGE = "everyone wish {user.mention} a very happy birthday!!"

BIRTHDAY_DM_TEMPLATE = (
    "{embed}"
    "$v{author: {user.name} && {user.avatar}}"
    "$v{title: happy birthday {user.name}}"
    "$v{description: I wanted to take a quick moment to send you a personal note. Thank you for being such an awesome part of our little community.\n"
    "-# As a present from our side, you have been granted 7 days of bloob premium! Enjoy your week.}"
    "$v{thumbnail:https://media.discordapp.net/attachments/1521596728686542988/1526202403182088363/birthday.gif?ex=6a562a40&is=6a54d8c0&hm=be9a95a10a70bc7efc6fda26143e22a8bfa70dc5626eed9dac27093c47d0d040&=&width=480&height=405 }"
    "$v{footer: Team bloob ♥︎ }"
    f"$v{{button: {SUPPORT_INVITE_URL} && Support Server && enabled}}"
)

_tz_cache: dict[str, pytz.BaseTzInfo] = {}


def get_user_tz(tz_str: str | None) -> pytz.BaseTzInfo | timezone:
    if not tz_str:
        return UTC
    if tz_str in _tz_cache:
        return _tz_cache[tz_str]
    try:
        tz = pytz.timezone(tz_str)
        _tz_cache[tz_str] = tz
        return tz
    except Exception:
        return UTC


BIRTHDAY_PREMIUM_DURATION = timedelta(days=7)


class BirthdayService:
    def __init__(self, bot):
        self.bot = bot
        self.check_birthdays.start()

    def stop(self):
        self.check_birthdays.cancel()

    @tasks.loop(minutes=1)
    async def check_birthdays(self):
        if not self.bot.usersdb or not self.bot.guildsdb or not self.bot.pg:
            return
        try:
            await self._process_birthdays()
        except Exception as exc:
            log.warning("Birthday check failed: %s", exc)

    @check_birthdays.before_loop
    async def before_check_birthdays(self):
        await self.bot.wait_until_ready()
        # Align with the start of the next minute
        now = datetime.now(UTC)
        sleep_sec = 60 - now.second - (now.microsecond / 1_000_000.0)
        if 0 < sleep_sec < 60:
            await asyncio.sleep(sleep_sec)

    async def _process_birthdays(self):
        rows = await self.bot.usersdb.get_all_birthdays()
        if not rows:
            return

        now_utc = datetime.now(UTC)
        guild_configs = None

        for row in rows:
            bday = row.get("birthday")
            if not bday:
                continue

            tz_str = row.get("timezone")
            user_tz = get_user_tz(tz_str)
            user_now = now_utc.astimezone(user_tz)
            today_local = user_now.date()

            if not is_birthday_today(bday, today_local):
                continue

            user_id = str(row["user_id"])
            if await self.bot.system.isblacklisteduser(user_id):
                continue

            user = self.bot.get_user(int(user_id))
            if not user:
                try:
                    user = await self.bot.fetch_user(int(user_id))
                except (discord.NotFound, discord.HTTPException):
                    continue

            if await self.bot.guildsdb.try_log_birthday_dm(user_id, today_local):
                await self._send_birthday_dm(user)
                await self._grant_birthday_premium(user_id)

            if guild_configs is None:
                guild_configs = await self.bot.guildsdb.get_enabled_birthday_guilds()

            for config in guild_configs:
                await self._celebrate_in_guild(config, user_id, user, bday, today_local)

    async def _send_birthday_dm(self, user: discord.User):
        try:
            dm = user.dm_channel or await user.create_dm()
        except (discord.Forbidden, discord.HTTPException):
            return

        class FakeCtx:
            def __init__(self, author, channel):
                self.guild = None
                self.author = author
                self.channel = channel

        fake_ctx = FakeCtx(user, dm)
        allowed = discord.AllowedMentions(everyone=False, roles=False, users=True)

        try:
            result = self.bot.embedparser.parse(BIRTHDAY_DM_TEMPLATE, fake_ctx, allow_mention_flag=False)
            embed, view, content, _ = result
            await dm.send(content=content, embed=embed, view=view, allowed_mentions=allowed)
        except (discord.Forbidden, discord.HTTPException, Exception) as exc:
            log.debug("Birthday DM failed for %s: %s", user.id, exc)

    async def _grant_birthday_premium(self, user_id: str):
        expires = datetime.now(UTC) + BIRTHDAY_PREMIUM_DURATION
        if self.bot.system:
            try:
                await self.bot.system.addpremium(user_id, expires_at=expires, source="birthday")
                log.info("Granted 7 days of birthday premium to user %s (expires: %s)", user_id, expires)
            except Exception as exc:
                log.debug("Birthday premium grant failed for %s: %s", user_id, exc)

    async def _celebrate_in_guild(
        self,
        config: dict,
        user_id: str,
        user: discord.User,
        birthday: date,
        today: date,
    ):
        guild_id = config["guild_id"]
        guild = self.bot.get_guild(guild_id)
        if not guild:
            # Bot left / guild deleted - disable so we stop loading this config
            try:
                await self.bot.guildsdb.set_birthday_enabled(str(guild_id), False)
            except Exception:
                log.exception("_celebrate_in_guild failed")
            return

        if not await self.bot.guildsdb.try_log_birthday_guild(str(guild_id), user_id, today):
            return

        member = guild.get_member(int(user_id))
        if not member:
            return

        role_id = config.get("role_id")
        if role_id:
            role = guild.get_role(int(role_id))
            if role and not role.managed and role < guild.me.top_role and not self.bot.perms.has_dangerous_perms(role):
                try:
                    await member.add_roles(role, reason="Birthday celebration")
                    expires = datetime.now(UTC) + timedelta(hours=24)
                    await self.bot.guildsdb.add_birthday_role_grant(str(guild_id), user_id, int(role_id), expires)
                except (discord.Forbidden, discord.HTTPException):
                    pass

        channel_id = config.get("channel_id")
        if not channel_id:
            return

        channel = await self.bot.find.resolve_message_channel(guild, channel_id)
        if not channel:
            # Channel deleted - clear so future polls skip announce
            try:
                await self.bot.guildsdb.pg.execute(
                    "UPDATE guild_birthday SET channel_id = NULL WHERE guild_id = $1",
                    int(guild_id),
                )
            except Exception:
                log.exception("_celebrate_in_guild failed")
            return

        message = config.get("message") or DEFAULT_GUILD_MESSAGE
        allow_mentions = config.get("allow_mentions", False)
        if not config.get("message"):
            allow_mentions = True

        message = apply_birthday_variables(message, member, birthday, config)

        try:
            await self.bot.embedparser.send(
                channel,
                message,
                member,
                allow_mention_flag=allow_mentions,
            )
        except (discord.HTTPException, AttributeError):
            pass
