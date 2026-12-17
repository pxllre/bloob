import logging
from datetime import datetime

import discord
from discord.ext import commands, tasks
from utils.voicemaster import channel_name

log = logging.getLogger(__name__)


class VoiceMasterEvents(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Track voice join times: {(guild_id, user_id): datetime}
        self.voice_join_times = {}
        self._jtc_cooldowns = {}
        # Start the periodic update task
        self.update_voice_time.start()

    def cog_unload(self):
        """Clean up when cog is unloaded."""
        self.update_voice_time.cancel()

    @tasks.loop(minutes=5)
    async def update_voice_time(self):
        """Periodically update voice time in database for active users."""
        now_ts = datetime.utcnow().timestamp()
        self._jtc_cooldowns = {k: ts for k, ts in self._jtc_cooldowns.items() if now_ts - ts < 60.0}
        if not self.voice_join_times:
            return

        now = datetime.utcnow()

        for (guild_id, user_id), join_time in list(self.voice_join_times.items()):
            try:
                privacy = await self.bot.usersdb.get_privacy(str(user_id))
                if not privacy.get("track_stats", True):
                    self.voice_join_times.pop((guild_id, user_id), None)
                    continue

                time_spent = int((now - join_time).total_seconds())
                if time_spent > 0:
                    # Update database with accumulated time
                    await self.bot.usersdb.add_voice_time(str(user_id), str(guild_id), time_spent)

                    # Track per-channel activity for stats
                    guild = self.bot.get_guild(guild_id)
                    if guild:
                        member = guild.get_member(user_id)
                        if member and member.voice and member.voice.channel:
                            await self.bot.usersdb.track_voice_activity(
                                str(user_id), str(guild_id), str(member.voice.channel.id), time_spent
                            )

                    # Reset join time to now (so we don't double-count)
                    self.voice_join_times[(guild_id, user_id)] = now
            except Exception:
                log.exception("update_voice_time failed")

    @update_voice_time.before_loop
    async def before_update_voice_time(self):
        """Wait until bot is ready before starting the loop."""
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_voice_state_update(
        self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
    ):
        # Track voice time
        await self.track_voice_time(member, before, after)

        # Handle joining "Join to Create" channel
        if after.channel:
            await self.handle_join(member, after.channel)

        # Handle leaving a voice master channel
        if before.channel and before.channel != after.channel:
            await self.handle_leave(member, before.channel)

        if before.channel != after.channel:
            await self.update_join_role(member, after.channel)

    async def update_join_role(self, member: discord.Member, channel: discord.VoiceChannel | None):
        """Give the server's Join Role while the member is in a VoiceMaster channel, take it away after."""
        if member.bot:
            return
        guild_id = str(member.guild.id)
        vm_config = await self.bot.guildsdb.get_voicemaster(guild_id)
        role_id = (vm_config or {}).get("join_role_id")
        if not vm_config or not vm_config.get("enabled") or not role_id:
            return
        role = member.guild.get_role(int(role_id))
        if role is None:
            return

        in_vm = bool(channel and await self.bot.guildsdb.get_voicemaster_channel(guild_id, channel.id))
        try:
            if in_vm and role not in member.roles:
                await member.add_roles(role, reason="VoiceMaster: joined a voice channel")
            elif not in_vm and role in member.roles:
                await member.remove_roles(role, reason="VoiceMaster: left the voice channel")
        except discord.HTTPException:
            pass

    async def track_voice_time(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        """Track time spent in voice channels."""
        if member.bot:
            return

        try:
            guild_id = member.guild.id
            user_id = member.id
            key = (guild_id, user_id)
            now = datetime.utcnow()

            privacy = await self.bot.usersdb.get_privacy(str(user_id))
            if not privacy.get("track_stats", True):
                self.voice_join_times.pop(key, None)
                return

            # User left a voice channel
            if before.channel and not after.channel:
                if key in self.voice_join_times:
                    join_time = self.voice_join_times.pop(key)
                    time_spent = int((now - join_time).total_seconds())
                    if time_spent > 0:
                        await self.bot.usersdb.add_voice_time(str(user_id), str(guild_id), time_spent)
                        # Track per-channel activity for stats
                        await self.bot.usersdb.track_voice_activity(
                            str(user_id), str(guild_id), str(before.channel.id), time_spent
                        )

            # User joined a voice channel
            elif not before.channel and after.channel:
                self.voice_join_times[key] = now

            # User switched channels
            elif before.channel and after.channel and before.channel != after.channel:
                if key in self.voice_join_times:
                    join_time = self.voice_join_times[key]
                    time_spent = int((now - join_time).total_seconds())
                    if time_spent > 0:
                        await self.bot.usersdb.add_voice_time(str(user_id), str(guild_id), time_spent)
                        # Track per-channel activity for stats
                        await self.bot.usersdb.track_voice_activity(
                            str(user_id), str(guild_id), str(before.channel.id), time_spent
                        )
                self.voice_join_times[key] = now
        except Exception:
            log.exception("track_voice_time failed")

    async def handle_join(self, member: discord.Member, channel: discord.VoiceChannel):
        """Handle user joining the Join to Create channel."""
        guild_id = str(member.guild.id)
        vm_config = await self.bot.guildsdb.get_voicemaster(guild_id)

        if not vm_config or not vm_config.get("enabled"):
            return

        jtc_id = vm_config.get("jtc_channel_id")
        if not jtc_id or channel.id != jtc_id:
            return

        now = datetime.utcnow().timestamp()
        cooldown_key = (member.guild.id, member.id)
        last_created = self._jtc_cooldowns.get(cooldown_key, 0)
        if now - last_created < 10.0:
            try:
                await member.move_to(None)
            except (discord.Forbidden, discord.HTTPException):
                pass
            return

        active_channels = await self.bot.guildsdb.get_voicemaster_channels(guild_id)
        # Only channels that still exist count (rows for channels deleted by hand linger)
        if sum(1 for c in active_channels if member.guild.get_channel(int(c["channel_id"]))) >= 50:
            try:
                await member.move_to(None)
            except (discord.Forbidden, discord.HTTPException):
                pass
            return

        for ch_data in active_channels:
            if ch_data.get("owner_id") == member.id:
                existing_ch = member.guild.get_channel(int(ch_data.get("channel_id")))
                if existing_ch:
                    try:
                        await member.move_to(existing_ch)
                    except (discord.Forbidden, discord.HTTPException):
                        pass
                    return

        category_id = vm_config.get("category_id")
        category = member.guild.get_channel(int(category_id)) if category_id else None

        # The server's defaults from /voicemaster menu
        options = {}
        if vm_config.get("default_bitrate"):
            options["bitrate"] = min(int(vm_config["default_bitrate"]) * 1000, int(member.guild.bitrate_limit))
        if vm_config.get("default_region"):
            options["rtc_region"] = vm_config["default_region"]

        try:
            self._jtc_cooldowns[cooldown_key] = now
            # Create new voice channel for the user
            new_channel = await member.guild.create_voice_channel(
                name=channel_name(self.bot, member, vm_config),
                category=category,
                reason=f"Voice Master: Created for {member}",
                **options,
            )

            # Apply moderator role permissions
            mod_role_ids = await self.bot.guildsdb.get_voicemaster_moderators(guild_id)
            if isinstance(mod_role_ids, (list, set, tuple)):
                for mod_role_id in mod_role_ids:
                    mod_role = member.guild.get_role(mod_role_id)
                    if mod_role:
                        try:
                            await new_channel.set_permissions(
                                mod_role,
                                overwrite=discord.PermissionOverwrite(
                                    connect=True, view_channel=True, move_members=True
                                ),
                            )
                        except (discord.Forbidden, discord.HTTPException):
                            pass

            # Register the channel before moving, so the move already counts as joining
            # a VoiceMaster channel (Join Role).
            await self.bot.guildsdb.add_voicemaster_channel(guild_id, new_channel.id, member.id)
            try:
                await member.move_to(new_channel)
            except discord.HTTPException:
                await self.bot.guildsdb.remove_voicemaster_channel(guild_id, new_channel.id)
                await new_channel.delete(reason="Voice Master: couldn't move the member in")
                return

            from commands.server.voicemaster import vm_log

            await vm_log(self.bot, "vm_create", new_channel, member, "created by")

            # Send the interface to the voice channel's text chat
            if vm_config.get("send_interface") is not False:
                await self.send_panel_to_voice_channel(new_channel, member.guild.id)

        except discord.HTTPException:
            pass

    async def send_panel_to_voice_channel(self, voice_channel: discord.VoiceChannel, guild_id: int):
        """Send the voicemaster panel to the voice channel's text chat."""
        try:
            from commands.server.voicemaster import create_voicemaster_panel

            await voice_channel.send(view=create_voicemaster_panel(self.bot))
        except discord.HTTPException:
            pass

    async def handle_leave(self, member: discord.Member, channel: discord.VoiceChannel):
        """Handle user leaving a voice master channel - delete if empty."""
        guild_id = str(member.guild.id)

        # Check if this is a voicemaster channel using normalized table
        channel_data = await self.bot.guildsdb.get_voicemaster_channel(guild_id, channel.id)

        if not channel_data:
            return

        # Check if channel is empty
        if len(channel.members) == 0:
            try:
                await channel.delete(reason="Voice Master: Channel empty")
            except discord.NotFound:
                pass  # deleted by hand: still forget it, or it counts toward the 50 channel cap forever
            except discord.HTTPException:
                return

            # Remove from normalized table
            await self.bot.guildsdb.remove_voicemaster_channel(guild_id, channel.id)
            from commands.server.voicemaster import vm_log

            await vm_log(self.bot, "vm_delete", channel, member, "deleted when empty, last to leave was")


async def setup(bot: commands.Bot):
    await bot.add_cog(VoiceMasterEvents(bot))
