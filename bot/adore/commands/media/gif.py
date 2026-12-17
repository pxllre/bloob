import asyncio
from io import BytesIO

import aiohttp
import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from PIL import Image

try:
    import imageio

    IMAGEIO_AVAILABLE = True
except ImportError:
    IMAGEIO_AVAILABLE = False

VIDEO_EXTENSIONS = (".mp4", ".webm", ".mov")
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".gif")
MAX_INPUT_BYTES = 10 * 1024 * 1024
MAX_OUTPUT_BYTES = 25 * 1024 * 1024


class Gif(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

        self.mp4_to_gif_menu = app_commands.ContextMenu(
            name="Convert MP4 to GIF",
            callback=self.mp4_to_gif_callback,
        )
        self.mp4_to_gif_menu.allowed_installs = app_commands.AppInstallationType(guild=True, user=True)
        self.mp4_to_gif_menu.allowed_contexts = app_commands.AppCommandContext(
            guild=True, dm_channel=True, private_channel=True
        )
        self.bot.tree.add_command(self.mp4_to_gif_menu)

        self.img_to_gif_menu = app_commands.ContextMenu(
            name="Convert Image to GIF",
            callback=self.img_to_gif_callback,
        )
        self.img_to_gif_menu.allowed_installs = app_commands.AppInstallationType(guild=True, user=True)
        self.img_to_gif_menu.allowed_contexts = app_commands.AppCommandContext(
            guild=True, dm_channel=True, private_channel=True
        )
        self.bot.tree.add_command(self.img_to_gif_menu)

    async def cog_unload(self):
        self.bot.tree.remove_command(self.mp4_to_gif_menu.name, type=self.mp4_to_gif_menu.type)
        self.bot.tree.remove_command(self.img_to_gif_menu.name, type=self.img_to_gif_menu.type)

    async def fetch_media(self, url: str) -> bytes:
        """Fetch media from URL and return bytes."""
        timeout = aiohttp.ClientTimeout(total=30)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(str(url)) as resp:
                if resp.status != 200:
                    raise Exception("Failed to fetch media")
                return await resp.read()

    @staticmethod
    def _find_video_url(message: discord.Message) -> tuple[str | None, str | None]:
        for attachment in message.attachments:
            is_video = attachment.filename.lower().endswith(VIDEO_EXTENSIONS) or (
                attachment.content_type and attachment.content_type.startswith("video/")
            )
            if is_video:
                if attachment.size > MAX_INPUT_BYTES:
                    return None, "File is too **large**. Please use a video under **10MB**"
                return attachment.url, None
        for embed in message.embeds:
            if embed.video and embed.video.url:
                return embed.video.url, None
        return None, "This message has **no video** (MP4, WebM, MOV) to convert"

    @staticmethod
    def _find_image_url(message: discord.Message) -> tuple[str | None, str | None]:
        for attachment in message.attachments:
            is_image = attachment.filename.lower().endswith(IMAGE_EXTENSIONS) or (
                attachment.content_type and attachment.content_type.startswith("image/")
            )
            if is_image:
                if attachment.size > MAX_INPUT_BYTES:
                    return None, "File is too **large**. Please use an image under **10MB**"
                return attachment.url, None
        for embed in message.embeds:
            if embed.image and embed.image.url:
                return embed.image.url, None
            if embed.thumbnail and embed.thumbnail.url:
                return embed.thumbnail.url, None
        return None, "This message has **no image** (PNG, JPG, WebP) to convert"

    @staticmethod
    def _convert_video_bytes(media_data: bytes) -> tuple[BytesIO | None, str | None]:
        temp_input = BytesIO(media_data)
        reader = imageio.get_reader(temp_input, format="FFMPEG")
        try:
            metadata = reader.get_meta_data()
            duration = metadata.get("duration", 0)
            if duration > 10:
                return None, "Video is too **long**. Please use a video under **10 seconds**"

            frames = [Image.fromarray(frame) for frame in reader]
        finally:
            reader.close()

        if not frames:
            return None, "Failed to extract frames from video"

        max_frames = 100
        if len(frames) > max_frames:
            step = len(frames) // max_frames
            frames = frames[::step][:max_frames]

        frame_duration = max(20, int((duration * 1000) / len(frames))) if duration else 50

        palette_img = frames[0].convert("RGB").quantize(colors=256, method=Image.MEDIANCUT, dither=Image.NONE)
        quantized_frames = [frame.convert("RGB").quantize(palette=palette_img, dither=Image.NONE) for frame in frames]

        output = BytesIO()
        quantized_frames[0].save(
            output,
            format="GIF",
            save_all=True,
            append_images=quantized_frames[1:],
            duration=frame_duration,
            loop=0,
            optimize=True,
            disposal=1,
        )
        output.seek(0)

        file_size = output.getbuffer().nbytes
        if file_size > MAX_OUTPUT_BYTES:
            return (
                None,
                f"Output GIF is too **large** ({file_size / 1024 / 1024:.1f}MB). Try with a shorter video",
            )
        return output, None

    @staticmethod
    def _convert_image_bytes(media_data: bytes) -> BytesIO:
        image = Image.open(BytesIO(media_data))
        if image.mode != "RGB":
            image = image.convert("RGB")

        output = BytesIO()
        image.save(output, format="GIF", optimize=True)
        output.seek(0)
        return output

    async def mp4_to_gif_callback(self, interaction: discord.Interaction, message: discord.Message):
        """Convert a video attachment/embed to GIF via right-click Apps > Convert MP4 to GIF."""
        if not IMAGEIO_AVAILABLE:
            return await embeds.interaction_respond(
                interaction,
                "Video conversion is currently unavailable",
                level="deny",
            )

        media_url, error = self._find_video_url(message)
        if error:
            return await embeds.interaction_respond(interaction, error, level="warn")

        await interaction.response.defer()

        try:
            media_data = await self.fetch_media(media_url)
            output, err = await asyncio.to_thread(self._convert_video_bytes, media_data)
            if err:
                return await embeds.interaction_respond(interaction, err, level="warn")

            file = discord.File(output, filename="bloob.gif")
            await interaction.followup.send(file=file)
        except Exception as e:
            print(f"[Gif] Video conversion error: {e}")
            await embeds.interaction_respond(
                interaction,
                "Failed to **convert** video to GIF",
                level="deny",
            )

    async def img_to_gif_callback(self, interaction: discord.Interaction, message: discord.Message):
        """Convert an image attachment/embed to a static GIF via right-click Apps > Convert Image to GIF."""
        media_url, error = self._find_image_url(message)
        if error:
            return await embeds.interaction_respond(interaction, error, level="warn")

        await interaction.response.defer()

        try:
            media_data = await self.fetch_media(media_url)
            output = await asyncio.to_thread(self._convert_image_bytes, media_data)
            file = discord.File(output, filename="bloob.gif")
            await interaction.followup.send(file=file)
        except Exception as e:
            print(f"[Gif] Image conversion error: {e}")
            await embeds.interaction_respond(
                interaction,
                "Failed to **convert** image to GIF",
                level="deny",
            )


async def setup(bot: commands.Bot):
    await bot.add_cog(Gif(bot))
