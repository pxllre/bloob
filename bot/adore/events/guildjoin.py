import logging

import discord
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from utils.constants import SUPPORT_INVITE_URL
from utils.setup import color, emote

log = logging.getLogger(__name__)


class OnGuildJoin(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild):
        serverid = str(guild.id)
        print(f"[GUILD] Joined: {guild.name} ({guild.id})")

        # Check if server is blacklisted
        if await self.bot.system.isblacklistedserver(serverid):
            await guild.leave()
            return

        # Send welcome and grant customiser role
        await self.sendwelcome(guild)
        await self.grant_customiser_role(guild)

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild):
        # Only log if we have guild info (not orphaned data from startup)
        if guild.name:
            print(f"[GUILD] Left: {guild.name} ({guild.id})")

        # Drop social notification subscriptions so the poller stops retrying
        try:
            removed = await self.bot.guildsdb.remove_social_notifications_for_guild(str(guild.id))
            if removed:
                log.info(
                    "Removed %s social notification(s) for left guild %s",
                    removed,
                    guild.id,
                )
        except Exception as e:
            log.warning("Failed cleaning social notifications for guild %s: %s", guild.id, e)

    async def sendwelcome(self, guild: discord.Guild):
        channel = self.findchannel(guild)
        if not channel:
            return

        embed = discord.Embed(color=color.default)
        embed.set_author(name=self.bot.user.name, icon_url=self.bot.user.display_avatar.url)
        embed.title = "Getting Started with Bloob"
        embed.description = (
            "Thank you for choosing **Bloob**. "
            "The following will help you get started with setting up Bloob in your server!\n\n"
            f"{emote.category} **Slash Commands**\n"
            "Bloob uses **slash commands only** (`/`). Type `/` in any channel to browse commands or run `/help`.\n\n"
            f"{emote.category} **Moderation System**\n"
            "To set up the jail role and channel, run `/overview jail`. "
            "For mute commands (`/mute add`, `/mute image`, `/mute reaction`), configure the mute roles with `/overview mute`.\n\n"
            f"{emote.category} **Overview & Setup**\n"
            "Use `/overview view` to inspect and edit your server's settings panels, `/setup` for welcome, goodbye, boost, starboard and server appearance, and `/logs menu` for server logs."
        )
        embed.set_footer(text="Use /help to browse all Bloob commands")
        embed.set_thumbnail(url=self.bot.user.display_avatar.url)

        button = discord.ui.Button(label="Bloob Server", url=SUPPORT_INVITE_URL, style=discord.ButtonStyle.link)
        view = layout_view(*embed_items(embed), discord.ui.ActionRow(button))

        try:
            await channel.send(view=view, allowed_mentions=ALLOWED_MENTIONS)
        except Exception:
            log.exception("sendwelcome failed")

    def findchannel(self, guild: discord.Guild) -> discord.TextChannel:
        # Try system channel first
        if guild.system_channel and guild.system_channel.permissions_for(guild.me).send_messages:
            return guild.system_channel

        # Try to find a general/welcome channel
        for channel in guild.text_channels:
            if channel.permissions_for(guild.me).send_messages:
                if any(name in channel.name.lower() for name in ["general", "chat", "welcome", "lobby"]):
                    return channel

        # Fall back to first available channel
        for channel in guild.text_channels:
            if channel.permissions_for(guild.me).send_messages:
                return channel

        return None

    async def grant_customiser_role(self, guild: discord.Guild):
        """Grant the customiser role to the guild owner in the support server."""
        bloob_guild_id = getattr(self.bot.config, "bloob_guild_id", None)
        role_id = getattr(self.bot.config, "customiser_role_id", None)
        if not bloob_guild_id or not role_id or guild.id == bloob_guild_id:
            return

        support_guild = self.bot.get_guild(bloob_guild_id)
        if not support_guild:
            return

        member = support_guild.get_member(guild.owner_id)
        if not member:
            try:
                member = await support_guild.fetch_member(guild.owner_id)
            except (discord.NotFound, discord.HTTPException):
                return

        role = support_guild.get_role(role_id)
        if role and role not in member.roles:
            try:
                await member.add_roles(role, reason=f"Customiser role (added bot to {guild.name})")
            except discord.HTTPException:
                pass


async def setup(bot: commands.Bot):
    await bot.add_cog(OnGuildJoin(bot))
