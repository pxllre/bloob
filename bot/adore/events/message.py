import asyncio
import logging
from datetime import datetime

import discord
import embeds.embed as embeds
from discord.ext import commands, tasks
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from utils.setup import color, emote

# Use standard Python logging with reduced verbosity
log = logging.getLogger("bloob.messages")
log.setLevel(logging.INFO)


class MessageEvents(commands.Cog):
    """Handles message and message edit events."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.watchers = {}
        self.ar_cooldowns = {}  # (guild_id, user_id, trigger) -> timestamp
        self.sticky_timer = {}  # channel_id -> timestamp of last message
        self.sticky_msg_id = {}  # channel_id -> message id of current sticky
        self.xp_cooldowns = {}  # (guild_id, user_id) -> timestamp
        self.xp_buffer = {}  # (guild_id, user_id) -> accumulated_xp
        self.message_buffer = {}  # (user_id, guild_id, channel_id) -> count
        self.flush_xp_buffer.start()
        self.flush_message_buffer.start()

    def cog_unload(self):
        """Clean up when cog is unloaded."""
        self.flush_xp_buffer.cancel()
        self.flush_message_buffer.cancel()

    def register(self, name: str, pattern, callback):
        """Register a word pattern with a callback function."""
        self.watchers[name] = {"pattern": pattern, "callback": callback}

    def cleanup_old_data(self):
        """Clean up old cooldowns to prevent memory leaks."""
        now = datetime.utcnow().timestamp()

        # Remove cooldowns older than 1 hour
        expired_ar = [key for key, timestamp in self.ar_cooldowns.items() if now - timestamp > 3600]
        for key in expired_ar:
            self.ar_cooldowns.pop(key, None)

        # Remove XP cooldowns older than 2 minutes
        expired_xp = [key for key, timestamp in self.xp_cooldowns.items() if now - timestamp > 120]
        for key in expired_xp:
            self.xp_cooldowns.pop(key, None)

    @tasks.loop(seconds=60)
    async def flush_xp_buffer(self):
        """Periodically flush buffered XP to database (every 60 seconds)."""
        if not self.xp_buffer:
            return

        # Copy buffer and clear it to avoid race conditions
        buffer_snapshot = dict(self.xp_buffer)
        self.xp_buffer.clear()

        # Batch write all accumulated XP to database
        for (guild_id, user_id), xp_amount in buffer_snapshot.items():
            try:
                if xp_amount > 0:
                    await self.bot.usersdb.add_xp(user_id, guild_id, xp_amount)
            except Exception as e:
                log.error(f"[XP_FLUSH] Failed to flush XP for user {user_id} in guild {guild_id}: {e}")

    @flush_xp_buffer.before_loop
    async def before_flush_xp_buffer(self):
        """Wait until bot is ready before starting the loop."""
        await self.bot.wait_until_ready()

    @tasks.loop(seconds=60)
    async def flush_message_buffer(self):
        """Periodically flush buffered message stats to the database."""
        if not self.message_buffer:
            return

        buffer_snapshot = {
            (str(user_id), str(guild_id), str(channel_id)): count
            for (user_id, guild_id, channel_id), count in self.message_buffer.items()
        }
        self.message_buffer.clear()

        if not buffer_snapshot:
            return

        try:
            await self.bot.usersdb.batch_track_messages(buffer_snapshot)
        except Exception as e:
            log.error(f"[STATS_FLUSH] Failed to flush message buffer: {e}")

    @flush_message_buffer.before_loop
    async def before_flush_message_buffer(self):
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        # Removed verbose debug logging to reduce noise

        # Handle sticky messages for all messages (including bots, but not our own stickies).
        # In the background: it waits 3s for the chat to go quiet, and AFK, leveling and
        # commands for this message must not wait with it.
        if message.guild:
            asyncio.create_task(self.handle_stickymessages(message))

        # Check for Disboard bump before skipping bot messages
        if message.author.bot and message.author.id == 302050872383242240:
            try:
                await self.handle_disboard_bump(message)
            except Exception as e:
                log.error(f"[BUMP] error: {e}")

        if message.author.bot:
            return

        # Skip system messages (boost notifications, pin notifications, etc.) for chat features
        if message.is_system():
            return

        # Periodic cleanup (roughly every 1000 messages)
        import random

        if random.randint(1, 1000) == 1:
            self.cleanup_old_data()

        # Handle AFK system
        try:
            await self.handle_afk(message)
        except Exception as e:
            log.error(f"[AFK] error: {e}")

        # Handle autoresponders
        try:
            await self.handle_autoresponders(message)
        except Exception as e:
            log.error(f"[AR] error: {e}")

        # Handle leveling XP
        try:
            await self.handle_leveling(message)
        except Exception as e:
            log.error(f"[LVL] error: {e}")

        # Track message activity for stats
        if message.guild:
            key = (message.author.id, message.guild.id, message.channel.id)
            self.message_buffer[key] = self.message_buffer.get(key, 0) + 1

        # Log message for ticket transcripts
        if message.guild:
            try:
                await self.handle_ticket_message_log(message)
            except Exception as e:
                log.error(f"[TICKET] error logging message: {e}")

        # Handle text transform (uwu and freaky users)
        try:
            await self.handle_text_transform(message)
        except Exception as e:
            log.error(f"[TT] error: {e}")

        for _name, watcher in self.watchers.items():
            matches = watcher["pattern"].findall(message.content)
            if matches:
                try:
                    await watcher["callback"](message, matches)
                except Exception:
                    log.exception("on_message failed")

        # Active phone calls consume text/reactions traffic (skip commands)
        phone = getattr(self.bot, "phone", None)
        if phone is not None:
            if not message.author.bot:
                phone.mark_active(message.author.id)
            try:
                if await phone.consume_message(message):
                    return
            except Exception as e:
                log.error(f"[PHONE] error: {e}")

        # Only process commands if not already processed by alias handler
        if not hasattr(self.bot, "_processed_alias_messages"):
            self.bot._processed_alias_messages = set()

        # Skip command processing if bot is shutting down
        if getattr(self.bot, "is_shutting_down", False):
            return

        if message.id not in self.bot._processed_alias_messages:
            await self.bot.process_commands(message)

    async def handle_ticket_message_log(self, message: discord.Message):
        """Log messages in ticket channels for transcripts."""
        if not message.guild:
            return

        # Check if this channel is a ticket
        ticket = await self.bot.guildsdb.get_ticket_by_channel(message.channel.id)
        if not ticket:
            return

        # Only log for open tickets
        if ticket.get("status") != "open":
            return

        # Collect attachment URLs
        attachments = [att.url for att in message.attachments] if message.attachments else []

        # Collect embed data (simplified - just titles and descriptions)
        embeds_data = []
        if message.embeds:
            for embed in message.embeds:
                embed_info = {}
                if embed.title:
                    embed_info["title"] = embed.title
                if embed.description:
                    embed_info["description"] = (
                        embed.description[:500] if len(embed.description) > 500 else embed.description
                    )
                if embed_info:
                    embeds_data.append(embed_info)

        # Log the message
        await self.bot.guildsdb.log_ticket_message(
            ticket["id"],
            message.id,
            message.author.id,
            message.author.name,
            str(message.author.display_avatar.url) if message.author.display_avatar else None,
            message.content,
            attachments,
            embeds_data,
        )

        # Update ticket activity timestamp if this is from the ticket creator
        if message.author.id == ticket["creator_id"]:
            await self.bot.guildsdb.update_ticket_activity(ticket["id"])

            # The creator replied: a close request's timer stops (its buttons keep working)
            if ticket.get("remind_close_at"):
                cleared = await self.bot.guildsdb.clear_ticket_reminder(ticket["id"])
                if cleared:
                    from commands.server.ticket._logging import log_ticket_event

                    await log_ticket_event(
                        self.bot,
                        message.guild,
                        message.channel,
                        ticket,
                        "close_request_stopped",
                        actor=message.author,
                        reason="The ticket creator replied.",
                    )

    async def handle_leveling(self, message: discord.Message):
        """Handle XP gain for leveling system."""
        if not message.guild:
            return

        guild_id = str(message.guild.id)
        leveling = await self.bot.event_cache.leveling(
            guild_id,
            lambda: self.bot.guildsdb.get_leveling(guild_id),
        )

        if not leveling or not leveling.get("enabled", False):
            return

        # Check cooldown (60 seconds per user per guild)
        cooldown_key = (str(message.guild.id), str(message.author.id))
        now = datetime.utcnow().timestamp()
        last_xp = self.xp_cooldowns.get(cooldown_key, 0)

        if now - last_xp < 60:
            return

        self.xp_cooldowns[cooldown_key] = now

        # Get multiplier.
        multiplier = leveling.get("multiplier", 1)

        # Add XP to in-memory buffer instead of writing to database immediately
        buffer_key = (str(message.guild.id), str(message.author.id))
        buffered = self.xp_buffer.get(buffer_key, 0) + multiplier
        self.xp_buffer[buffer_key] = buffered

        # Get current XP from database (includes buffered XP from previous flushes)
        old_xp = await self.bot.usersdb.get_xp(str(message.author.id), str(message.guild.id))
        # Buffer may have been flushed during the await - use local/current amount
        buffered = self.xp_buffer.get(buffer_key, buffered)
        old_level = self._get_level_from_xp(old_xp)

        # Calculate new XP including buffered amount
        new_xp = old_xp + buffered
        new_level = self._get_level_from_xp(new_xp)

        # Check for level up
        if new_level > old_level:
            # Flush buffered XP immediately on level up to ensure accurate level rewards
            buffered_amount = self.xp_buffer.pop(buffer_key, 0)
            if buffered_amount > 0:
                new_xp = await self.bot.usersdb.add_xp(str(message.author.id), str(message.guild.id), buffered_amount)

            await self._handle_level_up(message, new_level, new_xp, leveling)

    async def handle_text_transform(self, message: discord.Message):
        """Handle automatic text transformation for users in the uwu or freaky lists using webhooks."""
        if not message.guild:
            return

        user_id = str(message.author.id)
        guild_id = str(message.guild.id)

        # Check if user is in uwu or freaky list using proper methods
        is_uwu = await self.bot.guildsdb.has_text_transform(guild_id, user_id, "uwu")
        is_freaky = await self.bot.guildsdb.has_text_transform(guild_id, user_id, "freaky")

        # Return early if user is not on any list
        if not is_uwu and not is_freaky:
            return

        # Get prefix to check for commands
        data = await self.bot.guildsdb.get(guild_id)
        prefix = data.get("prefix", ",")
        if message.content.startswith(prefix):
            return

        # Don't transform empty messages
        if not message.content.strip() and not message.attachments:
            return

        # Don't transform if message is too long
        if len(message.content) > 1000:
            return

        try:
            import uwuify

            # Transform message content using uwuify for both
            transformed = None
            if message.content:
                flags = uwuify.SMILEY | uwuify.YU
                transformed = uwuify.uwu(message.content, flags=flags)

            # Resolve the channel's webhook from cached credentials.
            # Done before deleting the original so we never destroy a message
            # we cannot re-send.
            store = getattr(self.bot, "webhooks", None)
            if not store:
                return

            webhook, _ = await store.resolve(message.channel)
            if not webhook:
                return

            # Handle attachments before deleting
            files = []
            if message.attachments:
                for attachment in message.attachments:
                    try:
                        file = await attachment.to_file()
                        files.append(file)
                    except Exception:
                        continue

            # Delete the original message
            await message.delete()

            # Send transformed message via webhook with user's name and avatar.
            # store.send re-resolves credentials if this webhook was deleted.
            await store.send(
                message.channel,
                content=transformed or "",
                username=message.author.name,
                avatar_url=message.author.display_avatar.url,
                files=files if files else discord.utils.MISSING,
                allowed_mentions=discord.AllowedMentions(everyone=False, users=True, roles=False),
            )

        except discord.HTTPException:
            pass
        except ImportError:
            pass

    def _get_level_from_xp(self, xp: int) -> int:
        """Calculate level from total XP."""
        level = 0
        while self._get_xp_for_level(level + 1) <= xp:
            level += 1
        return level

    def _get_xp_for_level(self, level: int) -> int:
        """Calculate total XP needed to reach a level."""
        if level <= 0:
            return 0
        return level * level * 10

    async def _get_user_rank(self, guild: discord.Guild, user_id: str) -> int:
        """Get user's rank in the server leaderboard."""
        leaderboard = await self.bot.usersdb.get_leaderboard(str(guild.id), limit=1000)

        for i, entry in enumerate(leaderboard):
            if str(entry["user_id"]) == user_id:
                return i + 1

        return len(leaderboard) + 1

    async def _handle_level_up(self, message: discord.Message, new_level: int, new_xp: int, leveling: dict):
        """Handle level up event - award roles and send message."""
        # Fetch rewards from database using proper method
        rewards = await self.bot.guildsdb.get_level_rewards(str(message.guild.id))
        stack_roles = leveling.get("stack_roles", True)

        if stack_roles:
            # Add all roles up to current level
            roles_to_add = []
            for r in rewards:
                if r["level"] <= new_level:
                    role = message.guild.get_role(int(r["role_id"]))
                    if role and role not in message.author.roles:
                        if (
                            role.managed
                            or role >= message.guild.me.top_role
                            or self.bot.perms.has_dangerous_perms(role)
                        ):
                            continue
                        roles_to_add.append(role)

            if roles_to_add:
                try:
                    await message.author.add_roles(*roles_to_add, reason=f"Reached level {new_level}")
                except discord.HTTPException:
                    pass
        else:
            # Only keep the highest level role, remove others
            roles_to_add = []
            roles_to_remove = []
            highest_reward = None

            for r in sorted(rewards, key=lambda x: x["level"], reverse=True):
                role = message.guild.get_role(int(r["role_id"]))
                if not role:
                    continue

                if r["level"] <= new_level:
                    if highest_reward is None:
                        highest_reward = role
                        if role not in message.author.roles:
                            if not (
                                role.managed
                                or role >= message.guild.me.top_role
                                or self.bot.perms.has_dangerous_perms(role)
                            ):
                                roles_to_add.append(role)
                    else:
                        if role in message.author.roles:
                            roles_to_remove.append(role)

            try:
                if roles_to_add:
                    await message.author.add_roles(*roles_to_add, reason=f"Reached level {new_level}")
                if roles_to_remove:
                    await message.author.remove_roles(*roles_to_remove, reason="Level role cleanup (stack disabled)")
            except discord.HTTPException:
                pass

        # Send level up message
        message_mode = leveling.get("message_mode", "context")
        if message_mode == "none":
            return

        # Get user's new rank in server
        new_rank = await self._get_user_rank(message.guild, str(message.author.id))

        level_message = leveling.get(
            "level_up_message",
            "{user.mention} has reached level **{level}**!",
        )

        # Replace level-specific variables (before embed parser handles the rest)
        level_message = level_message.replace("{level}", str(new_level))
        level_message = level_message.replace("{xp}", str(new_xp))
        level_message = level_message.replace("{level.new_rank}", str(new_rank))
        level_message = level_message.replace("{level.user_xp}", str(new_xp))

        try:
            if message_mode == "context":
                await self.bot.embedparser.send(message.channel, level_message, message.author)
            elif message_mode == "pm":
                await self.bot.embedparser.send(message.author, level_message, message.author)
            elif message_mode == "channel":
                channel_id = leveling.get("channel_id")
                if channel_id:
                    channel = await self.bot.find.resolve_message_channel(message.guild, int(channel_id))
                    if channel:
                        await self.bot.embedparser.send(channel, level_message, message.author)
        except discord.HTTPException:
            pass

    async def handle_afk(self, message: discord.Message):
        """Handle AFK status removal and mention notifications."""
        # Check if author is AFK and remove their status
        afk_data = await self.bot.usersdb.get_afk(str(message.author.id))

        if afk_data and afk_data.get("enabled"):
            since = afk_data.get("since")
            if since:
                # Handle both datetime objects and ISO strings
                if isinstance(since, str):
                    since_dt = datetime.fromisoformat(since)
                else:
                    since_dt = since
                unix_ts = int(since_dt.timestamp())
                duration = f"<t:{unix_ts}:R>"
            else:
                duration = "a while ago"

            # Clear AFK status using normalized table method
            await self.bot.usersdb.clear_afk(str(message.author.id))

            try:
                embed_color = (
                    await embeds.getcolor_for_guild(self.bot, message.guild.id) if message.guild else color.default
                )
                embed = discord.Embed(
                    description=f"{emote.wave} Welcome back {message.author.mention}, you went AFK {duration}",
                    color=embed_color,
                )
                await message.channel.send(
                    view=layout_view(*embed_items(embed), accent=embed_color),
                    allowed_mentions=ALLOWED_MENTIONS,
                    delete_after=5,
                )
            except discord.HTTPException:
                pass

        # Check if any mentioned users are AFK
        if message.mentions:
            afk_users = []
            for user in message.mentions:
                if user.bot or user.id == message.author.id:
                    continue

                user_afk = await self.bot.usersdb.get_afk(str(user.id))

                if user_afk and user_afk.get("enabled"):
                    reason = user_afk.get("reason", "AFK")
                    since = user_afk.get("since")
                    if since:
                        # Handle both datetime objects and ISO strings
                        if isinstance(since, str):
                            since_dt = datetime.fromisoformat(since)
                        else:
                            since_dt = since
                        unix_ts = int(since_dt.timestamp())
                        afk_users.append(f"**{user.name}** is AFK: {reason} - <t:{unix_ts}:R>")
                    else:
                        afk_users.append(f"**{user.name}** is AFK: {reason}")

            if afk_users:
                try:
                    embed_color = (
                        await embeds.getcolor_for_guild(self.bot, message.guild.id) if message.guild else color.default
                    )
                    embed = discord.Embed(description=f"{emote.sleep} " + "\n".join(afk_users), color=embed_color)
                    await message.channel.send(
                        view=layout_view(*embed_items(embed), accent=embed_color),
                        allowed_mentions=ALLOWED_MENTIONS,
                        delete_after=10,
                    )
                except discord.HTTPException:
                    pass

    async def handle_autoresponders(self, message: discord.Message):
        if not message.guild:
            return

        autoresponders = await self.bot.event_cache.autoresponders(
            str(message.guild.id),
            lambda: self.bot.guildsdb.get_autoresponders(str(message.guild.id)),
        )

        if not autoresponders:
            return

        content_lower = message.content.lower()
        author_role_ids = {r.id for r in message.author.roles}

        for ar in autoresponders:
            trigger = ar["trigger_text"]
            not_strict = ar.get("not_strict", False)

            # Check if trigger matches
            if not_strict:
                # Not strict: trigger can be anywhere in message
                if trigger not in content_lower:
                    continue
            else:
                # Strict: message must be exactly the trigger
                if content_lower != trigger:
                    continue

            allowed_channels = ar.get("allowed_channel_ids")
            if allowed_channels and not {message.channel.id, getattr(message.channel, "parent_id", None)} & set(
                allowed_channels
            ):
                continue

            allowed_roles = ar.get("allowed_role_ids")
            if allowed_roles and not author_role_ids & set(allowed_roles):
                continue

            # Check --ignore flag (don't trigger for users with this role)
            ignore_id = ar.get("ignore_role_id")
            if ignore_id:
                if int(ignore_id) in author_role_ids:
                    continue

            # Check --cooldown flag
            cooldown = ar.get("cooldown_seconds")
            if cooldown:
                cooldown_key = (str(message.guild.id), str(message.author.id), trigger)
                now = datetime.utcnow().timestamp()
                last_used = self.ar_cooldowns.get(cooldown_key, 0)
                if now - last_used < cooldown:
                    continue
                self.ar_cooldowns[cooldown_key] = now

            try:
                import re

                delete_trigger = ar.get("delete_trigger", False)
                # Delete wins over reply: a reply to a deleted message has nothing to point at.
                reply = ar.get("reply_to_trigger", False) and not delete_trigger
                self_destruct = ar.get("self_destruct_seconds")
                response = ar["response"]

                # Check for {button:ID} pattern
                button_match = re.match(r"^\{button:(\d+)\}$", response.strip())

                if button_match:
                    # Send just the button(s) without any text
                    button_index = int(button_match.group(1))
                    sent_msg = await self.send_button_response(message, button_index, reply)

                    # Delete trigger message for button responses
                    if delete_trigger:
                        try:
                            await message.delete()
                        except discord.HTTPException:
                            pass
                else:
                    allow_mentions = ar.get("allow_mentions", False)
                    sent_msg = await self.bot.embedparser.send(
                        message.channel,
                        response,
                        message.author,
                        reference=message if reply else None,
                        allow_mention_flag=allow_mentions,
                    )

                    # Delete trigger message if --delete flag
                    if delete_trigger:
                        try:
                            await message.delete()
                        except discord.HTTPException:
                            pass

                # Self destruct after N seconds if specified (in the background: leveling and
                # command processing for this message must not wait)
                if self_destruct and sent_msg:
                    await sent_msg.delete(delay=self_destruct)

            except discord.Forbidden:
                pass
            break

    async def send_button_response(self, message: discord.Message, button_index: int, reply: bool = False):
        """Send a button from buttonresponders by its index (1-based)"""
        buttonresponders = await self.bot.guildsdb.get_button_responders(str(message.guild.id))

        if not buttonresponders or button_index < 1 or button_index > len(buttonresponders):
            return None

        br = buttonresponders[button_index - 1]

        # Build button style
        styles = {
            "primary": discord.ButtonStyle.primary,
            "secondary": discord.ButtonStyle.secondary,
            "success": discord.ButtonStyle.success,
            "danger": discord.ButtonStyle.danger,
            "blurple": discord.ButtonStyle.primary,
            "grey": discord.ButtonStyle.secondary,
            "gray": discord.ButtonStyle.secondary,
            "green": discord.ButtonStyle.success,
            "red": discord.ButtonStyle.danger,
        }
        style = styles.get(br.get("style", "secondary").lower(), discord.ButtonStyle.secondary)

        view = discord.ui.View(timeout=None)
        button = discord.ui.Button(style=style, label=br["label"], emoji=br.get("emote"), custom_id=br["button_id"])
        view.add_item(button)

        return await message.channel.send(view=view, reference=message if reply else None)

    async def handle_stickymessages(self, message: discord.Message):
        """Handle sticky messages - wait 3s of inactivity then resend."""
        import time

        if not message.guild:
            return

        channel_id = str(message.channel.id)

        # Ignore ALL bot messages to prevent loops
        if message.author.bot:
            return

        guild_id = str(message.guild.id)
        sticky = await self.bot.event_cache.sticky(
            guild_id,
            message.channel.id,
            lambda: self.bot.guildsdb.get_sticky(guild_id, message.channel.id),
        )
        if not sticky:
            return

        # Sync in-memory cache with database on first encounter (handles bot restart)
        if channel_id not in self.sticky_msg_id and sticky.get("last_message_id"):
            self.sticky_msg_id[channel_id] = int(sticky["last_message_id"])

        # Parse flags from message text
        msg_text = sticky["message"]
        allow_mentions = False
        reply = False
        role_id = None
        ignore_id = None

        # Check for flags embedded in message
        import re

        if "--mention" in msg_text:
            allow_mentions = True
        if "--reply" in msg_text:
            reply = True
        role_match = re.search(r"--role\s+(\S+)", msg_text)
        if role_match:
            role_id = role_match.group(1)
        ignore_match = re.search(r"--ignore\s+(\S+)", msg_text)
        if ignore_match:
            ignore_id = ignore_match.group(1)

        # Check --role flag
        if role_id:
            if not any(str(r.id) == role_id for r in message.author.roles):
                return

        # Check --ignore flag
        if ignore_id:
            if any(str(r.id) == ignore_id for r in message.author.roles):
                return

        # Update last message time for this channel
        current_time = time.time()
        self.sticky_timer[channel_id] = current_time

        # Wait 3 seconds
        await asyncio.sleep(3)

        # Check if a newer message came in (timer was updated)
        if self.sticky_timer.get(channel_id) != current_time:
            return

        # Use a lock key to prevent race conditions
        lock_key = f"sticky_lock_{channel_id}"
        if getattr(self, lock_key, False):
            return
        setattr(self, lock_key, True)

        try:
            # Delete old sticky if we have one tracked (memory or database)
            old_msg_id = self.sticky_msg_id.get(channel_id)
            if old_msg_id:
                try:
                    old_msg = await message.channel.fetch_message(old_msg_id)
                    await old_msg.delete()
                except Exception:
                    log.exception("handle_stickymessages failed")

            # Re-fetch sticky config (cache keeps TTL short; invalidates on writes)
            fresh_sticky = await self.bot.event_cache.sticky(
                guild_id,
                message.channel.id,
                lambda: self.bot.guildsdb.get_sticky(guild_id, message.channel.id),
            )

            if not fresh_sticky:
                return

            # Clean the message text (remove flags for display)
            clean_message = fresh_sticky["message"]
            clean_message = re.sub(r"--mention\s*", "", clean_message)
            clean_message = re.sub(r"--reply\s*", "", clean_message)
            clean_message = re.sub(r"--role\s+\S+\s*", "", clean_message)
            clean_message = re.sub(r"--ignore\s+\S+\s*", "", clean_message)
            clean_message = clean_message.strip()

            try:
                sent = await self.bot.embedparser.send(
                    message.channel,
                    clean_message,
                    message.author,
                    reference=message if reply else None,
                    allow_mention_flag=allow_mentions,
                )
                if sent:
                    # Update in-memory cache
                    self.sticky_msg_id[channel_id] = sent.id

                    # Persist to database for bot restart recovery
                    await self.bot.guildsdb.update_sticky_message_id(str(message.guild.id), message.channel.id, sent.id)
            except Exception:
                log.exception("handle_stickymessages failed")
        finally:
            setattr(self, lock_key, False)

    async def handle_disboard_bump(self, message: discord.Message):
        """Handle Disboard bump detection and send thank you + schedule reminder"""
        if not message.guild:
            return

        # Check if message has embeds
        if not message.embeds:
            return

        embed = message.embeds[0]

        # Check for successful bump - look for "Bump done!" in description
        if not embed.description or "Bump done!" not in embed.description:
            return

        # Get who bumped from interaction metadata
        bumper_id = None

        # Check interaction metadata (newer discord.py)
        if hasattr(message, "interaction_metadata") and message.interaction_metadata:
            bumper_id = message.interaction_metadata.user.id

        if not bumper_id:
            log.debug("[BUMP] Could not determine bumper ID")
            return

        # Get bump reminder config
        bump_reminder = await self.bot.guildsdb.get_bump_reminder(str(message.guild.id))

        if not bump_reminder or not bump_reminder.get("enabled"):
            return

        channel_id = bump_reminder.get("channel_id")
        if not channel_id:
            return

        channel = await self.bot.find.resolve_message_channel(message.guild, int(channel_id))
        if not channel:
            return

        # Get the bumper
        try:
            bumper = await self.bot.fetch_user(bumper_id)
        except discord.NotFound:
            bumper = None

        if not bumper:
            return

        # Update last bump info
        from datetime import timedelta

        now = datetime.utcnow()
        await self.bot.guildsdb.update_bump_reminder_last_bump(str(message.guild.id), str(bumper_id), now)

        # Send thank you message
        thank_you_message = bump_reminder.get("thankyou_message")
        allow_mentions = bump_reminder.get("thankyou_allow_mentions", False)
        if not thank_you_message:
            from commands.server.bumpreminder import DEFAULT_THANKYOU_MESSAGE

            thank_you_message = DEFAULT_THANKYOU_MESSAGE
            allow_mentions = True

        # Calculate next bump timestamp
        next_bump_time = now + timedelta(hours=2)
        next_bump_timestamp = int(next_bump_time.timestamp())

        # Send message with small delay
        await asyncio.sleep(1.5)

        try:
            from commands.server.bumpreminder import send_bump_message

            await send_bump_message(
                self.bot,
                channel,
                thank_you_message,
                bumper,
                allow_mentions,
                next_bump_timestamp=next_bump_timestamp,
            )
        except (discord.HTTPException, AttributeError):
            pass

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        """Process commands when a message is edited"""
        # Only process if content actually changed
        if before.content == after.content:
            return

        # Skip if bot is shutting down
        if getattr(self.bot, "is_shutting_down", False):
            return

        # Process the edited message as if it were a new message
        await self.bot.process_commands(after)


async def setup(bot: commands.Bot):
    await bot.add_cog(MessageEvents(bot))
