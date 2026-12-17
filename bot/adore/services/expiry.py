import logging
from datetime import datetime, timedelta

import discord
from discord.ext import tasks
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from utils.setup import color, emote

log = logging.getLogger(__name__)


class ExpiryService:
    """Centralized service for handling all expiring punishments (mutes, jails, etc.)."""

    def __init__(self, bot):
        self.bot = bot
        self.check_expiry.start()

    def cog_unload(self):
        self.check_expiry.cancel()

    @tasks.loop(seconds=30)
    async def check_expiry(self):
        """Single loop that checks all expiring items."""
        try:
            await self._check_mutes()
        except Exception:
            log.exception("check_expiry failed")

        try:
            await self._check_jails()
        except Exception:
            log.exception("check_expiry failed")

        try:
            await self._check_nukes()
        except Exception:
            log.exception("check_expiry failed")

        try:
            await self._check_reminders()
        except Exception:
            log.exception("check_expiry failed")

        try:
            await self._check_bump_reminders()
        except Exception:
            log.exception("check_expiry failed")

        try:
            await self._check_birthday_roles()
        except Exception:
            log.exception("check_expiry failed")

        try:
            await self._check_ticket_timers()
        except Exception:
            log.exception("check_expiry failed")

        try:
            await self._check_text_transforms()
        except Exception:
            log.exception("check_expiry failed")

        try:
            await self._check_forcenicks()
        except Exception:
            log.exception("check_expiry failed")

    @check_expiry.before_loop
    async def before_check_expiry(self):
        await self.bot.wait_until_ready()

    async def _check_mutes(self):
        """Check and expire mutes (mute, imute, rmute) using normalized table."""
        expired = await self.bot.guildsdb.get_expired_mutes()
        if not expired:
            return

        role_map = {"mute": "muted", "imute": "imuted", "rmute": "rmuted"}

        for mute in expired:
            guild_id = mute["guild_id"]
            user_id = mute["user_id"]
            mute_type = mute["mute_type"]

            guild = self.bot.get_guild(guild_id)
            if not guild:
                # Remove anyway to avoid retrying forever
                await self.bot.guildsdb.remove_mute(str(guild_id), str(user_id), mute_type)
                continue

            member = guild.get_member(user_id)
            if member:
                role_name = role_map.get(mute_type)
                role = await self.bot.moderation.role(guild, role_name)
                if role and role in member.roles:
                    try:
                        await member.remove_roles(role, reason="Mute expired")
                    except discord.Forbidden:
                        continue

            await self.bot.guildsdb.remove_mute(str(guild_id), str(user_id), mute_type)

    async def _check_jails(self):
        """Check and expire jails, restoring roles using normalized table."""
        expired = await self.bot.guildsdb.get_expired_jails()
        if not expired:
            return

        for jail in expired:
            guild_id = jail["guild_id"]
            user_id = jail["user_id"]
            saved_roles = jail.get("saved_roles") or []

            guild = self.bot.get_guild(guild_id)
            if not guild:
                await self.bot.guildsdb.remove_jail(str(guild_id), str(user_id))
                continue

            member = guild.get_member(user_id)
            if member:
                role = await self.bot.moderation.role(guild, "jailed")
                if role and role in member.roles:
                    restored_roles = []
                    for role_id in saved_roles:
                        r = guild.get_role(role_id)
                        if r and r < guild.me.top_role and not r.managed:
                            if self.bot.perms.has_dangerous_perms(r):
                                continue
                            restored_roles.append(r)

                    new_roles = [r for r in member.roles if r != role and r != guild.default_role]
                    for r in restored_roles:
                        if r not in new_roles:
                            new_roles.append(r)

                    try:
                        await member.edit(roles=new_roles, reason="Jail expired - restoring roles")
                    except (discord.Forbidden, discord.HTTPException):
                        try:
                            await member.remove_roles(role, reason="Jail expired")
                        except discord.Forbidden:
                            continue

                        for r in restored_roles:
                            try:
                                await member.add_roles(r, reason="Jail expired - restoring roles")
                            except discord.Forbidden:
                                pass

            await self.bot.guildsdb.remove_jail(str(guild_id), str(user_id))

    async def _check_nukes(self):
        """Check and execute scheduled channel nukes using normalized table."""
        expired = await self.bot.guildsdb.get_expired_nukes()
        if not expired:
            return

        for nuke in expired:
            guild_id = nuke["guild_id"]
            channel_id = nuke["channel_id"]
            interval_seconds = nuke.get("interval_seconds", 86400)
            nuke_message = nuke.get("nuke_message")

            guild = self.bot.get_guild(guild_id)
            if not guild:
                await self.bot.guildsdb.remove_scheduled_nuke(str(guild_id), channel_id)
                continue

            channel = guild.get_channel(channel_id)
            if not channel:
                # Channel no longer exists, remove from schedule
                await self.bot.guildsdb.remove_scheduled_nuke(str(guild_id), channel_id)
                continue

            # Skip rules/updates community channels
            if (guild.rules_channel and channel.id == guild.rules_channel.id) or (
                guild.public_updates_channel and channel.id == guild.public_updates_channel.id
            ):
                await self.bot.guildsdb.remove_scheduled_nuke(str(guild_id), channel_id)
                continue

            try:
                # Clone the channel
                position = channel.position
                new_channel = await channel.clone(reason="Scheduled nuke")

                try:
                    await channel.delete(reason="Scheduled nuke")
                except Exception as e:
                    # If deletion fails, clean up the cloned channel
                    try:
                        await new_channel.delete()
                    except Exception:
                        log.exception("_check_nukes failed")
                    raise e

                try:
                    await new_channel.edit(position=position)
                except (discord.Forbidden, discord.HTTPException):
                    pass

                # Migrate channel settings in normalized tables
                if self.bot.guildsdb.pg:
                    pg = self.bot.guildsdb.pg
                    g = guild_id
                    old_id = channel_id
                    new_id = new_channel.id

                    # Update channel references across normalized tables
                    for table in [
                        "guild_welcomes",
                        "guild_leaves",
                        "guild_boosts",
                        "guild_poj_channels",
                        "guild_channel_reactions",
                        "guild_sticky_messages",
                        "guild_voicemaster_channels",
                        "guild_scheduled_nukes",
                        "guild_phone",
                        "guild_starboard",
                        "guild_clownboard",
                        "guild_imgonly_channels",
                        "guild_honeypot_channels",
                    ]:
                        await pg.execute(
                            f"UPDATE {table} SET channel_id = $1 WHERE guild_id = $2 AND channel_id = $3",
                            new_id,
                            g,
                            old_id,
                        )

                    # Also update scalar fields on guilds table
                    data = await self.bot.guildsdb.get(str(guild_id))
                    scalar_updates = {}
                    from services.logs import remap_channel

                    logs_config = remap_channel(data.get("logs"), old_id, new_id)
                    if logs_config is not None:
                        scalar_updates["logs"] = logs_config
                    if scalar_updates:
                        await self.bot.guildsdb.update(str(guild_id), **scalar_updates)

                    # Migrate voicemaster scalar fields
                    vm_config = await self.bot.guildsdb.get_voicemaster(str(guild_id))
                    if vm_config:
                        if vm_config.get("panel_channel_id") == old_id:
                            await self.bot.guildsdb.set_voicemaster(str(guild_id), panel_channel_id=new_id)
                        if vm_config.get("jtc_channel_id") == old_id:
                            await self.bot.guildsdb.set_voicemaster(str(guild_id), jtc_channel_id=new_id)

                # Send nuke message
                try:
                    if nuke_message:
                        await new_channel.send(nuke_message)
                    else:
                        await new_channel.send("first")
                except (discord.Forbidden, discord.HTTPException, AttributeError):
                    pass

                # Reschedule with new next_nuke_at (channel_id already updated by migration above)
                next_nuke = datetime.utcnow() + timedelta(seconds=interval_seconds)
                await self.bot.guildsdb.add_scheduled_nuke(
                    str(guild_id),
                    new_channel.id,
                    next_nuke,
                    interval_seconds=interval_seconds,
                    nuke_message=nuke_message,
                )

            except (discord.Forbidden, discord.NotFound, discord.HTTPException, discord.DiscordException):
                # Any failure = remove from schedule, no retries
                await self.bot.guildsdb.remove_scheduled_nuke(str(guild_id), channel_id)

    async def _check_reminders(self):
        """Check and send expired reminders using PostgreSQL."""
        # Get all expired reminders from PostgreSQL
        expired_reminders = await self.bot.usersdb.get_expired_reminders()

        for reminder in expired_reminders:
            reminder_id = reminder.get("id")
            user_id = reminder.get("user_id")
            reminder_text = reminder.get("reminder_text", "No reminder text")
            channel_id = reminder.get("channel_id")
            guild_id = reminder.get("guild_id")
            message_id = reminder.get("message_id")

            # Delete the reminder regardless of send success
            await self.bot.usersdb.delete_reminder(reminder_id)

            # Try to send reminder
            try:
                user = self.bot.get_user(int(user_id))
                if not user:
                    user = await self.bot.fetch_user(int(user_id))

                # Build message link
                message_link = None
                if guild_id and channel_id and message_id:
                    message_link = f"https://discord.com/channels/{guild_id}/{channel_id}/{message_id}"

                # Build reminder embed
                remind_emote = emote.reminder
                if message_link:
                    description = f"{remind_emote} You asked me to **remind you** about **{reminder_text}** [here]({message_link})"
                else:
                    description = f"{remind_emote} You asked me to **remind you** about **{reminder_text}**"

                embed = discord.Embed(description=description, color=color.default)
                view = layout_view(*embed_items(embed))

                # Try DM first
                sent = False
                try:
                    await user.send(view=view)
                    sent = True
                except (discord.Forbidden, discord.HTTPException):
                    pass

                # If DM failed, try channel with reply
                if not sent and channel_id:
                    channel = self.bot.get_channel(int(channel_id))
                    if channel:
                        try:
                            # Try to reply to original message
                            if message_id:
                                try:
                                    original_msg = await channel.fetch_message(int(message_id))
                                    await original_msg.reply(view=view, mention_author=True)
                                    sent = True
                                except (discord.NotFound, discord.HTTPException):
                                    pass

                            # If reply failed, just send in channel
                            if not sent:
                                await channel.send(view=view, allowed_mentions=ALLOWED_MENTIONS)
                        except (discord.Forbidden, discord.HTTPException):
                            pass

            except (discord.NotFound, discord.HTTPException):
                pass

    async def _check_bump_reminders(self):
        """Check and send bump reminders for guilds that need them."""
        if not self.bot.guildsdb.pg:
            return

        # Get all guilds with bump reminders enabled
        rows = await self.bot.guildsdb.pg.fetch(
            """SELECT guild_id, channel_id, last_bumper_id, last_bump_time,
                      reminder_message, reminder_allow_mentions
               FROM guild_bump_reminder
               WHERE enabled = true
                 AND channel_id IS NOT NULL
                 AND last_bump_time IS NOT NULL
                 AND last_bump_time + INTERVAL '2 hours' <= NOW()"""
        )

        if not rows:
            return

        for row in rows:
            try:
                guild_id = row["guild_id"]
                channel_id = row["channel_id"]
                last_bumper_id = row["last_bumper_id"]
                reminder_message = row["reminder_message"]

                guild = self.bot.get_guild(guild_id)
                if not guild:
                    # Bot left / guild deleted - stop retrying forever
                    await self.bot.guildsdb.set_bump_reminder_enabled(str(guild_id), False)
                    continue

                channel = await self.bot.find.resolve_message_channel(guild, channel_id)
                if not channel:
                    # Channel deleted - clear destination so we don't keep polling
                    await self.bot.guildsdb.pg.execute(
                        "UPDATE guild_bump_reminder SET channel_id = NULL WHERE guild_id = $1",
                        guild_id,
                    )
                    continue

                # Use default message if none set
                if not reminder_message:
                    from commands.server.bumpreminder import DEFAULT_REMINDER_MESSAGE

                    reminder_message = DEFAULT_REMINDER_MESSAGE

                allow_mentions = row.get("reminder_allow_mentions", False)

                # Get last bumper
                last_bumper = guild.get_member(last_bumper_id) if last_bumper_id else None
                bumper_mention = last_bumper.mention if last_bumper else "@someone"
                next_bump_timestamp = int(datetime.utcnow().timestamp())

                from commands.server.bumpreminder import send_bump_message

                try:
                    await send_bump_message(
                        self.bot,
                        channel,
                        reminder_message,
                        last_bumper if last_bumper else guild.me,
                        allow_mentions,
                        next_bump_timestamp=next_bump_timestamp,
                        bumper_mention=bumper_mention,
                    )
                except (discord.HTTPException, AttributeError):
                    pass

                # Clear last_bump_time so we don't spam reminders
                await self.bot.guildsdb.pg.execute(
                    "UPDATE guild_bump_reminder SET last_bump_time = NULL WHERE guild_id = $1", guild_id
                )

            except Exception:
                log.exception("_check_bump_reminders failed")

    async def _check_birthday_roles(self):
        """Remove expired temporary birthday roles."""
        if not self.bot.guildsdb or not self.bot.guildsdb.pg:
            return

        expired = await self.bot.guildsdb.get_expired_birthday_roles()
        if not expired:
            return

        for grant in expired:
            guild_id = grant["guild_id"]
            user_id = grant["user_id"]
            role_id = grant["role_id"]
            grant_id = grant["id"]

            guild = self.bot.get_guild(guild_id)
            if guild:
                member = guild.get_member(user_id)
                if not member:
                    try:
                        member = await guild.fetch_member(user_id)
                    except (discord.NotFound, discord.HTTPException):
                        member = None
                role = guild.get_role(role_id)
                if member and role and role in member.roles:
                    try:
                        await member.remove_roles(role, reason="Birthday role expired")
                    except (discord.Forbidden, discord.HTTPException):
                        pass

            await self.bot.guildsdb.remove_birthday_role_grant(grant_id)

    async def _check_ticket_timers(self):
        """bleed's ticket timers: close requests, inactivity reminders, auto-close and auto-delete."""
        from commands.server.ticket._timers import run_ticket_timers

        await run_ticket_timers(self.bot)

    async def _check_text_transforms(self):
        """Check and expire temporary text transforms (uwuify, etc.)."""
        if not self.bot.guildsdb:
            return
        expired = await self.bot.guildsdb.get_expired_text_transforms()
        for item in expired:
            guild_id = str(item["guild_id"])
            user_id = str(item["user_id"])
            tt_type = item["transform_type"]
            await self.bot.guildsdb.remove_text_transform(guild_id, user_id, tt_type)
            self.bot.event_cache.invalidate_guild(guild_id)

    async def _check_forcenicks(self):
        """Check and expire temporary forcenicks (from store tokens)."""
        if not self.bot.guildsdb:
            return
        expired = await self.bot.guildsdb.get_expired_forcenicks()
        for item in expired:
            guild_id = str(item["guild_id"])
            user_id = str(item["user_id"])
            nickname = item["nickname"]
            expires_at = item["expires_at"]
            removed = await self.bot.guildsdb.remove_forcenick_if_match(guild_id, user_id, nickname, expires_at)
            if not removed:
                continue
            guild = self.bot.get_guild(int(guild_id))
            if not guild:
                continue
            member = guild.get_member(int(user_id))
            if member is None:
                try:
                    member = await guild.fetch_member(int(user_id))
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    continue
            if member and member.nick == nickname:
                try:
                    await member.edit(nick=None, reason="Forcenick token expired")
                except (discord.Forbidden, discord.HTTPException, discord.NotFound):
                    pass
