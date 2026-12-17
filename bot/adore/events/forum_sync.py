"""Sends what people write in #ask (FORUM_CHANNEL_ID) to bloob.lol's Forum.

A new question there (a forum post, or a message in a text channel, which gets a thread) becomes a post on
bloob.lol, and messages in its thread become comments; a reply to a comment stays a reply. Deleted threads
and messages go from the site too. Posts and comments written on bloob.lol arrive here through the
"bloob forum" webhook (tools/status/server/src/forum.ts), so webhook messages are skipped.
"""

import logging

import discord
from discord.ext import commands
from services.status_site import SiteError, StatusSite
from utils.constants import FORUM_CHANNEL_ID

log = logging.getLogger(__name__)

KINDS = (discord.MessageType.default, discord.MessageType.reply)


class ForumSync(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.site = StatusSite()

    async def cog_unload(self):
        await self.site.close()

    async def _send(self, kind: str, body: dict) -> None:
        try:
            await self.site.forum(kind, body)
        except SiteError as e:
            log.warning("forum sync (%s) failed: %s", kind, e)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not self.site.enabled or message.author.bot or message.webhook_id or message.type not in KINDS:
            return
        channel = message.channel
        in_thread = isinstance(channel, discord.Thread) and channel.parent_id == FORUM_CHANNEL_ID
        if not in_thread and channel.id != FORUM_CHANNEL_ID:
            return
        text = message.clean_content.strip()
        # pictures stay on Discord: the site shows their links
        images = [a.url for a in message.attachments if (a.content_type or "").startswith("image/")]
        if not text and not images:
            return
        body = {
            "messageId": str(message.id),
            "body": text,
            "images": images,
            "author": {
                "id": str(message.author.id),
                "name": message.author.display_name,
                "avatar": message.author.display_avatar.url,
            },
        }
        if in_thread:
            ref = message.reference.message_id if message.reference else None
            body |= {
                "threadId": str(channel.id),
                "title": channel.name,
                "starter": message.id == channel.id,
                "replyTo": str(ref) if ref else None,
            }
        else:
            # a question asked in the text channel itself gets a thread for its answers
            title = text.split("\n")[0][:100] or "Picture"
            try:
                thread = await message.create_thread(name=title, auto_archive_duration=10080)
            except discord.HTTPException as e:
                log.warning("forum sync: couldn't start a thread on %s: %s", message.id, e)
                return
            body |= {"threadId": str(thread.id), "title": title, "starter": True}
        await self._send("message", body)

    @commands.Cog.listener()
    async def on_raw_thread_delete(self, payload: discord.RawThreadDeleteEvent):
        if self.site.enabled and payload.parent_id == FORUM_CHANNEL_ID:
            await self._send("delete", {"threadId": str(payload.thread_id)})

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent):
        if not self.site.enabled:
            return
        channel = self.bot.get_channel(payload.channel_id)
        if payload.channel_id == FORUM_CHANNEL_ID or getattr(channel, "parent_id", None) == FORUM_CHANNEL_ID:
            await self._send("delete", {"messageId": str(payload.message_id)})


async def setup(bot: commands.Bot):
    await bot.add_cog(ForumSync(bot))
