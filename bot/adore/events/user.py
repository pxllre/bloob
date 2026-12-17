import discord
from discord.ext import commands
from services import logs


class NameChange(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_user_update(self, before: discord.User, after: discord.User):
        """Track username and display name changes and send notification."""
        username_changed = before.name != after.name
        display_changed = before.global_name != after.global_name and before.global_name is not None
        if not username_changed and not display_changed:
            return

        # Track username changes
        if username_changed:
            # Send notification about the old username becoming available
            username_cog = self.bot.get_cog("Username")
            if username_cog:
                await username_cog.send_username_notification(before.name)

        privacy = await self.bot.usersdb.get_privacy(str(after.id))
        if not privacy.get("track_names", True):
            return

        if username_changed:
            # Save to user's name history using normalized table
            await self.bot.usersdb.add_name_history(str(after.id), before.name)

        # Track display name (global_name) changes - only if they had one before
        if display_changed:
            # Save to user's name history using normalized table
            await self.bot.usersdb.add_name_history(str(after.id), before.global_name)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        """Track nickname changes and enforce forcenick."""
        if before.nick == after.nick:
            return

        # Check for forcenick enforcement using normalized table
        forced_nick = await self.bot.guildsdb.get_forcenick(str(after.guild.id), str(after.id))

        if forced_nick:
            # If they changed away from their forced nick, change it back
            if after.nick != forced_nick:
                try:
                    await after.edit(nick=forced_nick, reason="Forcenick enforcement")
                except discord.HTTPException:
                    return
                await logs.post(
                    self.bot,
                    after.guild,
                    "forcenick_restore",
                    "Forced Nickname Restored",
                    f"{after.mention}'s nickname was set back to **{discord.utils.escape_markdown(forced_nick)}**",
                    user_id=after.id,
                    members=[after],
                )
            return  # Don't track forcenick changes in history


async def setup(bot: commands.Bot):
    await bot.add_cog(NameChange(bot))
