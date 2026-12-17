import os

import aiohttp
import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands


class OCR(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.api_url = "https://api.ocr.space/parse/image"
        self.api_key = os.getenv("OCR_SPACE_API_KEY", "helloworld")

        self.ocr_context_menu = app_commands.ContextMenu(
            name="OCR",
            callback=self.ocr_context_callback,
        )
        self.ocr_context_menu.allowed_installs = app_commands.AppInstallationType(guild=True, user=True)
        self.ocr_context_menu.allowed_contexts = app_commands.AppCommandContext(
            guild=True, dm_channel=True, private_channel=True
        )
        self.bot.tree.add_command(self.ocr_context_menu)

    async def cog_unload(self):
        self.bot.tree.remove_command(self.ocr_context_menu.name, type=self.ocr_context_menu.type)

    async def extract_text_from_image(self, image_url: str) -> dict:
        """Extract text from image using OCR.space API"""
        headers = {"apikey": self.api_key}

        data = {
            "url": image_url,
            "language": "auto",
            "isOverlayRequired": "false",
            "detectOrientation": "true",
            "scale": "true",
            "OCREngine": "2",
            "filetype": "auto",
        }

        timeout = aiohttp.ClientTimeout(total=30)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(self.api_url, headers=headers, data=data) as response:
                if response.status != 200:
                    raise Exception(f"API request failed with status {response.status}")
                return await response.json()

    def format_ocr_result(self, result: dict) -> str:
        """Format OCR result into readable text"""
        if result.get("IsErroredOnProcessing", True):
            error_messages = result.get("ErrorMessage", ["Unknown error occurred"])
            if isinstance(error_messages, list):
                error_msg = " | ".join(error_messages)
            else:
                error_msg = str(error_messages)
            return f"**OCR Error**: {error_msg}"

        parsed_results = result.get("ParsedResults", [])

        if not parsed_results:
            return "**No text found** in the image"

        extracted_texts = []

        for i, parsed_result in enumerate(parsed_results):
            file_exit_code = parsed_result.get("FileParseExitCode", 0)
            parsed_text = parsed_result.get("ParsedText", "").strip()

            if file_exit_code == 1 and parsed_text:
                if len(parsed_results) > 1:
                    extracted_texts.append(f"**Page {i + 1}:**\n{parsed_text}")
                else:
                    extracted_texts.append(parsed_text)

        if not extracted_texts:
            return "**No readable text found** in the image"

        return "\n\n".join(extracted_texts)

    async def ocr_context_callback(self, interaction: discord.Interaction, message: discord.Message):
        """Extract text from an attached image or embed image via right-click Apps > OCR."""
        valid_extensions = (".png", ".jpg", ".jpeg", ".gif", ".tif", ".tiff", ".bmp", ".pdf")
        image_url = None

        if message.attachments:
            attachment = message.attachments[0]
            if not attachment.filename.lower().endswith(valid_extensions):
                return await embeds.interaction_respond(
                    interaction,
                    "Please use a **valid image or PDF** file (PNG, JPG, GIF, TIF, BMP, PDF)",
                    level="warn",
                )
            max_size = 1 * 1024 * 1024
            if attachment.size > max_size:
                return await embeds.interaction_respond(
                    interaction,
                    f"File is too **large**. Maximum size is **1MB**\nYour file: **{attachment.size / 1024 / 1024:.1f}MB**",
                    level="warn",
                )
            image_url = attachment.url
        elif message.embeds:
            for embed in message.embeds:
                if embed.image and embed.image.url:
                    image_url = embed.image.url
                    break
                if embed.thumbnail and embed.thumbnail.url:
                    image_url = embed.thumbnail.url
                    break

        if not image_url:
            return await embeds.interaction_respond(
                interaction,
                "This message has **no image** to extract text from (under **1MB**)",
                level="warn",
            )

        await interaction.response.defer()

        try:
            result = await self.extract_text_from_image(image_url=image_url)
            formatted_text = self.format_ocr_result(result)

            if len(formatted_text) > 1900:
                formatted_text = formatted_text[:1897] + "..."

            await interaction.followup.send(
                formatted_text,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except Exception as e:
            print(f"[OCR] Error: {e}")
            await embeds.interaction_respond(
                interaction,
                "Failed to extract text - **OCR.space** error",
                level="deny",
            )


async def setup(bot: commands.Bot):
    await bot.add_cog(OCR(bot))
