"""bloob presence (presence_bot.py, not the main bot) welcomes each new bloob.lol account with one short DM.

Only people who added the bloob presence app when they signed up get it, once: the site hands each
of them out a single time (/internal/welcome/next). **Activity** opens bloob.lol inside Discord, **Website**
in the browser: while the app isn't verified, Discord may refuse to open the Activity in a DM.
"""

from __future__ import annotations

import logging
from pathlib import Path

import discord
from discord.ext import commands, tasks
from services.status_site import SiteError, StatusSite
from utils.constants import WEBSITE_URL, emote

log = logging.getLogger(__name__)

BANNER = Path(__file__).resolve().parents[2] / "adore-asset" / "media" / "welcome.png"


class ActivityButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label="Activity", emoji=emote.pencil, style=discord.ButtonStyle.secondary, custom_id="welcome:activity"
        )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.launch_activity()


class WelcomeCard(discord.ui.LayoutView):
    """The DM. Send it with ``file=discord.File(BANNER)``. Its button works after restarts (the cog registers it)."""

    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(
            discord.ui.Container(
                discord.ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{BANNER.name}")),
                discord.ui.TextDisplay(
                    f"### {emote.bloob} Welcome to bloob\n"
                    "Your Discord profile just got its own card\n"
                    "> -# **Make it** from a template or from scratch\n"
                    "> -# **Turn on** Activity Rich Presence\n"
                    "> -# **Done**, it stays up even after you close bloob"
                ),
                discord.ui.ActionRow(
                    ActivityButton(), discord.ui.Button(label="Website", emoji=emote.visit, url=WEBSITE_URL)
                ),
            )
        )


class WelcomeDM(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.site = StatusSite()

    async def cog_load(self):
        self.bot.add_view(WelcomeCard())
        self.welcome_next.start()

    async def cog_unload(self):
        self.welcome_next.cancel()
        await self.site.close()

    @tasks.loop(seconds=30)
    async def welcome_next(self):
        if not self.site.enabled:
            return
        try:
            user_id = await self.site.next_welcome()
        except SiteError as e:
            log.warning("welcome DM: %s", e)
            return
        if user_id is None:
            return
        try:
            channel = await self.bot.create_dm(discord.Object(user_id))
            await channel.send(view=WelcomeCard(), file=discord.File(BANNER))
        except discord.HTTPException as e:  # their DMs are closed, or they removed the app again
            log.info("welcome DM not delivered: %s", e)

    @welcome_next.before_loop
    async def before_welcome(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(WelcomeDM(bot))
