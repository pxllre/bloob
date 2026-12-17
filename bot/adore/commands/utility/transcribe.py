import logging

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from services import workers_ai

log = logging.getLogger("bloob.transcribe")


class Transcribe(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.audio_extensions = (
            ".mp3",
            ".wav",
            ".ogg",
            ".m4a",
            ".flac",
            ".aac",
            ".opus",
            ".webm",
            ".mp4",
            ".mov",
            ".avi",
            ".mkv",
        )

        self.transcribe_context_menu = app_commands.ContextMenu(
            name="Transcribe",
            callback=self.transcribe_context_callback,
        )
        self.transcribe_context_menu.allowed_installs = app_commands.AppInstallationType(guild=True, user=True)
        self.transcribe_context_menu.allowed_contexts = app_commands.AppCommandContext(
            guild=True, dm_channel=True, private_channel=True
        )
        self.bot.tree.add_command(self.transcribe_context_menu)

    async def cog_unload(self):
        self.bot.tree.remove_command(self.transcribe_context_menu.name, type=self.transcribe_context_menu.type)

    def is_audio_or_video(self, attachment: discord.Attachment) -> bool:
        """Check if attachment is audio or video"""
        if attachment.content_type:
            if attachment.content_type.startswith(("audio/", "video/")):
                return True
        if attachment.filename.lower().endswith(self.audio_extensions):
            return True
        return False

    def get_audio_url_from_message(self, message: discord.Message) -> str | None:
        """Return the first audio or video attachment URL on a message."""
        for attachment in message.attachments:
            if self.is_audio_or_video(attachment):
                return attachment.url
        return None

    async def transcribe_context_callback(self, interaction: discord.Interaction, message: discord.Message):
        if not await self.bot.perms.ispremium(interaction.user.id):
            return await embeds.interaction_respond(
                interaction,
                "To use this command you need to **boost this server**",
                level="warn",
            )

        audio_url = self.get_audio_url_from_message(message)
        if not audio_url:
            return await embeds.interaction_respond(
                interaction,
                "This message has **no audio or video** to transcribe",
                level="warn",
            )

        await interaction.response.defer()

        try:
            text = await workers_ai.transcribe(audio_url)

            if not text or text.strip() == "":
                return await embeds.interaction_respond(
                    interaction,
                    "No speech detected in the audio",
                    level="warn",
                    ephemeral=False,
                )

            if len(text) > 2000:
                text = text[:1997] + "..."

            await interaction.followup.send(text)
        except Exception as exc:
            log.warning("transcription error: %s", exc)
            await embeds.interaction_respond(
                interaction,
                "Failed to transcribe audio - **Cloudflare AI** error",
                level="deny",
                ephemeral=False,
            )


async def setup(bot: commands.Bot):
    await bot.add_cog(Transcribe(bot))
