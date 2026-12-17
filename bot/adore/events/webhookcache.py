"""Keeps cached log-webhook credentials honest.

Cached (id, token) pairs are only wrong when the webhook is deleted or the
channel goes away. Discord tells us both, so we listen instead of re-checking
``channel.webhooks()`` on every log write.
"""

import logging

import discord
from discord.ext import commands

log = logging.getLogger("bloob.webhooks")


class WebhookCache(commands.Cog):
    """Invalidates cached log webhook credentials on relevant gateway events."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @property
    def store(self):
        return getattr(self.bot, "webhooks", None)

    @commands.Cog.listener()
    async def on_webhooks_update(self, channel: discord.abc.GuildChannel):
        """Fires when any webhook in a channel is created, edited or deleted."""
        store = self.store
        if not store:
            return

        # Our own create_webhook triggers this event too - don't throw away
        # credentials we just resolved.
        if store.recently_stored(channel.id):
            return

        await store.invalidate(channel.id)

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        store = self.store
        if store:
            await store.invalidate(channel.id)

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild):
        store = self.store
        if store:
            await store.invalidate_guild(guild.id)


async def setup(bot: commands.Bot):
    await bot.add_cog(WebhookCache(bot))
