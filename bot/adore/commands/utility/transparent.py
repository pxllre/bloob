import os
from io import BytesIO

import aiohttp
import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands


class Transparent(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.api_key = os.getenv("BGREMOVER")

        self.transparent_menu = app_commands.ContextMenu(
            name="Make Transparent",
            callback=self.transparent_context_callback,
        )
        self.transparent_menu.allowed_installs = app_commands.AppInstallationType(guild=True, user=True)
        self.transparent_menu.allowed_contexts = app_commands.AppCommandContext(
            guild=True, dm_channel=True, private_channel=True
        )
        self.bot.tree.add_command(self.transparent_menu)

    async def cog_unload(self):
        self.bot.tree.remove_command(self.transparent_menu.name, type=self.transparent_menu.type)

    async def remove_background(self, image_data: bytes) -> bytes | None:
        if not self.api_key:
            return None

        form = aiohttp.FormData()
        form.add_field("size", "auto")
        form.add_field("image_file", image_data, filename="image.png", content_type="image/png")

        async with aiohttp.ClientSession() as session:
            async with session.post(
                "https://api.remove.bg/v1.0/removebg", headers={"X-Api-Key": self.api_key}, data=form
            ) as resp:
                if resp.status == 200:
                    return await resp.read()
                return None

    async def transparent_context_callback(self, interaction: discord.Interaction, message: discord.Message):
        """Remove background from an image in the clicked message (or the author's avatar)."""
        image_url = None

        if message.attachments:
            for att in message.attachments:
                if (att.content_type and att.content_type.startswith("image")) or att.filename.lower().endswith(
                    (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")
                ):
                    image_url = att.url
                    break

        if not image_url:
            for embed in message.embeds:
                if embed.image and embed.image.url:
                    image_url = embed.image.url
                    break
                if embed.thumbnail and embed.thumbnail.url:
                    image_url = embed.thumbnail.url
                    break

        if not image_url and message.author:
            image_url = message.author.display_avatar.url

        if not image_url:
            return await embeds.interaction_respond(
                interaction, "No image found on that message.", level="warn", ephemeral=True
            )

        await interaction.response.defer()
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(str(image_url)) as resp:
                    if resp.status != 200:
                        return await interaction.followup.send(
                            view=embeds.interaction_card("**Failed** to fetch the image", level="deny"),
                            ephemeral=True,
                        )
                    image_data = await resp.read()

            result = await self.remove_background(image_data)
            if not result:
                return await interaction.followup.send(
                    view=embeds.interaction_card(
                        "**Failed** to remove background. Please try again later", level="deny"
                    ),
                    ephemeral=True,
                )

            file = discord.File(BytesIO(result), filename="transparent.png")
            await interaction.followup.send(file=file)
        except Exception:
            await interaction.followup.send(
                view=embeds.interaction_card("**Failed** to process the image", level="deny"),
                ephemeral=True,
            )


async def setup(bot: commands.Bot):
    await bot.add_cog(Transparent(bot))
