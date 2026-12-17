import asyncio
import logging

import discord
from commands.music.music import answer, reply, safe
from discord import app_commands
from discord.ext import commands
from services import music_sources
from services.shazam import is_audio_attachment, recognize_url
from utils.setup import hybrid

log = logging.getLogger("bloob.shazam")

MAX_SIZE = 25 * 1024 * 1024


def _media_url(url: str) -> str:
    """(worker thread) The audio/video file behind a page link (TikTok, SoundCloud …), or the link itself."""
    info = music_sources.extract(url)
    return (info and music_sources._pick_stream(info)) or url


async def identify(url: str, filename: str) -> tuple[str | None, str | None]:
    """(found text, warning) for the clip at ``url``."""
    try:
        match = await recognize_url(url, filename or "clip.mp3")
    except ValueError as exc:
        return None, str(exc)
    except Exception:
        log.exception("[SHAZAM] Song recognition failed for %s", url)
        return None, "Shazam is not responding right now, try again later"
    title, artist = match["title"], match["artist"]
    link = match.get("url") or "https://www.shazam.com/"
    log.info("[SHAZAM] Identified %r by %r", title, artist)
    return f"Found [`{safe(title)}`]({link}) by **{safe(artist, 100)}**", None


class ShazamCommand(commands.Cog):
    """Identify songs from audio or video: /shazam, or right-click a message > Apps > Identify Song.

    A context menu receives the full message (attachments included) without the
    Message Content intent.
    """

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.shazam_context_menu = app_commands.ContextMenu(
            name="Identify Song",
            callback=self.shazam_context_callback,
        )
        self.shazam_context_menu.allowed_installs = app_commands.AppInstallationType(guild=True, user=True)
        self.shazam_context_menu.allowed_contexts = app_commands.AppCommandContext(
            guild=True, dm_channel=True, private_channel=True
        )
        self.bot.tree.add_command(self.shazam_context_menu)

    async def cog_unload(self):
        self.bot.tree.remove_command(self.shazam_context_menu.name, type=self.shazam_context_menu.type)

    @staticmethod
    def _find_audio_attachment(message: discord.Message) -> discord.Attachment | None:
        for attachment in message.attachments:
            if is_audio_attachment(attachment.filename, attachment.content_type):
                return attachment
        return None

    @staticmethod
    def _attachment_error(attachment: discord.Attachment) -> str | None:
        if not is_audio_attachment(attachment.filename, attachment.content_type):
            return "That file isn't an **audio or video** clip"
        if attachment.size and attachment.size > MAX_SIZE:
            return "File is too large - keep it under **25MB**"
        return None

    async def shazam_context_callback(self, interaction: discord.Interaction, message: discord.Message):
        attachment = self._find_audio_attachment(message)
        if not attachment:
            return await answer(interaction, "That message has no **audio or video** clip", warn=True)
        if error := self._attachment_error(attachment):
            return await answer(interaction, error, warn=True)

        log.info("[SHAZAM] User %s requested song identification [file: %r]", interaction.user.id, attachment.filename)
        await interaction.response.defer(thinking=True)
        found, error = await identify(attachment.url, attachment.filename)
        await answer(interaction, error or found, warn=bool(error), ephemeral=bool(error))

    @hybrid.command(
        name="shazam",
        description="Find a song by providing video or audio",
        syntax="/shazam [attachment] [url]",
        example="/shazam https://www.tiktok.com/@user/video/123",
        permission="none",
        bot="none",
    )
    @app_commands.describe(attachment="An audio or video clip", url="A link to an audio or video clip")
    async def shazam(self, ctx: commands.Context, attachment: discord.Attachment | None = None, url: str | None = None):
        if attachment is not None:
            if error := self._attachment_error(attachment):
                return await reply(ctx, error, warn=True)
            source, filename = attachment.url, attachment.filename
        elif url and url.strip().startswith(("http://", "https://")):
            source, filename = url.strip().strip("<>"), "clip.mp4"
        else:
            return await reply(ctx, "Attach a **clip** or give a **link** to one", warn=True)

        log.info("[SHAZAM] User %s requested song identification [%s]", ctx.author.id, source[:120])
        await ctx.defer()
        if attachment is None:
            source = await asyncio.to_thread(_media_url, source)
        found, error = await identify(source, filename)
        await reply(ctx, error or found, warn=bool(error))


async def setup(bot: commands.Bot):
    await bot.add_cog(ShazamCommand(bot))
