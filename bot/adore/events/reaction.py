import asyncio
import logging

import discord
from discord.ext import commands
from services import logs

log = logging.getLogger("bloob.reaction")


class ReactionEvents(commands.Cog):
    """Central reaction event handler - dispatches to starboard, reaction roles, etc."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def handle_reaction_role(self, payload: discord.RawReactionActionEvent, is_add: bool):
        """Handle reaction role additions and removals."""
        try:
            guild = self.bot.get_guild(payload.guild_id)
            if not guild:
                return

            # Get reaction roles for this message
            reaction_roles = await self.bot.guildsdb.get_reaction_roles(str(guild.id), payload.message_id)
            if not reaction_roles:
                return

            # Find matching emoji
            emoji_str = str(payload.emoji)
            matching_role = next((rr for rr in reaction_roles if rr["emoji"] == emoji_str), None)

            if not matching_role:
                return

            # Get member and role
            member = guild.get_member(payload.user_id)
            if not member or member.bot:
                return

            role = guild.get_role(matching_role["role_id"])
            if not role:
                return

            # Add or remove role
            try:
                if is_add:
                    if role.managed:
                        return
                    if not guild.me or role >= guild.me.top_role:
                        log.warning(
                            f"Reaction role {role.id} in guild {guild.id} is higher than or equal to bot's top role"
                        )
                        return
                    if self.bot.perms.has_dangerous_perms(role):
                        log.warning(
                            f"Refusing to grant dangerous reaction role {role.id} ({role.name}) in guild {guild.id}"
                        )
                        return
                    if role not in member.roles:
                        await member.add_roles(role, reason="Reaction role")
                        await logs.role_change(self.bot, member, "reaction_role", [role])
                else:
                    if role in member.roles:
                        await member.remove_roles(role, reason="Reaction role removed")
                        await logs.role_change(self.bot, member, "reaction_role", [role], given=False)
            except discord.Forbidden:
                log.warning(f"Missing permissions to manage reaction role {role.id} in guild {guild.id}")
            except discord.HTTPException as e:
                log.error(f"Failed to manage reaction role: {e}")

        except Exception as e:
            log.error(f"Error in handle_reaction_role: {e}")

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        """Handle all reaction additions."""
        if not payload.guild_id:
            return

        if await self.bot.system.isblacklisteduser(str(payload.user_id)):
            return

        # Analytics: log reaction activity (skip bot reactions) in background

        if not (payload.member and payload.member.bot):
            try:
                asyncio.create_task(
                    self.bot.usersdb.track_reaction(str(payload.user_id), str(payload.guild_id), str(payload.emoji))
                )
            except Exception as e:
                log.debug(f"reaction analytics skip: {e}")

        # Reaction roles
        await self.handle_reaction_role(payload, is_add=True)

        # Starboard
        starboard_cog = self.bot.get_cog("StarboardEvents")
        if starboard_cog:
            await starboard_cog.handle_starboard_update(payload, is_add=True)

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload: discord.RawReactionActionEvent):
        """Handle all reaction removals."""
        if not payload.guild_id:
            return

        if await self.bot.system.isblacklisteduser(str(payload.user_id)):
            return

        # Reaction roles
        await self.handle_reaction_role(payload, is_add=False)

        # Starboard
        starboard_cog = self.bot.get_cog("StarboardEvents")
        if starboard_cog:
            await starboard_cog.handle_starboard_update(payload, is_add=False)


async def setup(bot: commands.Bot):
    await bot.add_cog(ReactionEvents(bot))
