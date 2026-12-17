import base64
import re

import aiohttp
import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


class Customize(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def is_valid_url(self, url: str) -> bool:
        pattern = r"^https?://.*\.(png|jpg|jpeg|gif|webp)(\?.*)?$"
        return bool(re.match(pattern, url, re.IGNORECASE))

    async def get_image_url(
        self,
        ctx: commands.Context,
        url: str = None,
        image: discord.Attachment | None = None,
    ) -> str | None:
        if url:
            return url.strip()

        if image is not None:
            if (image.content_type or "").startswith("image/") or image.filename.lower().endswith(
                (".png", ".jpg", ".jpeg", ".gif", ".webp")
            ):
                return image.url
            return None

        if ctx.message.attachments:
            attachment = ctx.message.attachments[0]
            if attachment.content_type and attachment.content_type.startswith("image/"):
                return attachment.url
            if any(attachment.filename.lower().endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".gif", ".webp")):
                return attachment.url

        for embed in ctx.message.embeds:
            if embed.image and embed.image.url:
                image_url = embed.image.url
                if not any(token in image_url.lower() for token in (".mp4", ".webm", "video")):
                    return image_url
            if embed.thumbnail and embed.thumbnail.url:
                image_url = embed.thumbnail.url
                if not any(token in image_url.lower() for token in (".mp4", ".webm", "video")):
                    return image_url

        if ctx.message.reference:
            try:
                replied = await ctx.channel.fetch_message(ctx.message.reference.message_id)
                if replied.attachments:
                    attachment = replied.attachments[0]
                    if attachment.content_type and attachment.content_type.startswith("image/"):
                        return attachment.url
                    if any(
                        attachment.filename.lower().endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".gif", ".webp")
                    ):
                        return attachment.url
                for embed in replied.embeds:
                    if embed.image and embed.image.url:
                        image_url = embed.image.url
                        if not any(token in image_url.lower() for token in (".mp4", ".webm", "video")):
                            return image_url
                    if embed.thumbnail and embed.thumbnail.url:
                        image_url = embed.thumbnail.url
                        if not any(token in image_url.lower() for token in (".mp4", ".webm", "video")):
                            return image_url
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass

        return None

    async def fetch_image_as_data_uri(self, url: str) -> str | None:
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url) as resp:
                    if resp.status != 200:
                        return None

                    content_type = resp.headers.get("Content-Type", "image/png")
                    if not content_type.startswith("image/"):
                        return None

                    image_data = await resp.read()
                    b64_data = base64.b64encode(image_data).decode("utf-8")
                    return f"data:{content_type};base64,{b64_data}"
        except Exception:
            return None

    async def allowed(self, ctx: commands.Context) -> bool:
        """The owner and fake owner, and Administrators when the owner lets them (the dashboard's Bot profile page)."""
        if await self.bot.perms.isowner(ctx):
            return True
        pg = self.bot.guildsdb.pg
        return bool(
            pg and await pg.fetchval("SELECT customize_admins FROM guild_config WHERE guild_id = $1", ctx.guild.id)
        )

    async def update_guild_member(self, guild_id: int, **kwargs) -> bool:
        try:
            url = f"https://discord.com/api/v10/guilds/{guild_id}/members/@me"
            headers = {"Authorization": f"Bot {self.bot.config.token}", "Content-Type": "application/json"}

            async with aiohttp.ClientSession() as session:
                async with session.patch(url, json=kwargs, headers=headers) as resp:
                    return resp.status in (200, 204)
        except Exception:
            return False

    @hybrid.group(
        name="customize",
        description="Customize the bot's server appearance",
        syntax="{prefix}customize (subcommand)",
        example="{prefix}customize avatar (link)",
        permission="server_owner",
        invoke_without_command=True,
        bot="none",
    )
    async def customize(self, ctx: commands.Context):
        await ctx.invoke(self.bot.get_command("help"), command="customize")

    @customize.command(
        name="avatar",
        description="Customize the bot's server avatar",
        syntax="{prefix}customize avatar (url)",
        example="{prefix}customize avatar https://example.com/avatar.png",
        permission="server_owner,administrator",
        bot="none",
    )
    @app_commands.describe(
        url="Link to the new avatar image (leave empty to reset)",
        image="Upload the new avatar image instead of a link",
    )
    @commands.cooldown(1, 60, commands.BucketType.guild)
    async def avatar(self, ctx: commands.Context, url: str = None, image: discord.Attachment = None):
        if not await self.allowed(ctx):
            return await embeds.warn(ctx, "Only the **server owner** can change bloob's profile here")
        image_url = await self.get_image_url(ctx, url, image)

        async with ctx.typing():
            if not image_url:
                success = await self.update_guild_member(ctx.guild.id, avatar=None)
                if success:
                    await self.bot.guildsdb.setcustomize(str(ctx.guild.id), "avatar", None)
                    return await embeds.success(ctx, "Bot's **server avatar has been reset** successfully")
                return await embeds.warn(ctx, "Failed to reset avatar, **please try again** later")

            if url and not self.is_valid_url(image_url):
                return await embeds.warn(ctx, "Please provide a **valid format** for the avatar")

            data_uri = await self.fetch_image_as_data_uri(image_url)
            if not data_uri:
                return await embeds.warn(ctx, "Failed to access, provide a **valid url** for the avatar")

            success = await self.update_guild_member(ctx.guild.id, avatar=data_uri)
            if success:
                await self.bot.guildsdb.setcustomize(str(ctx.guild.id), "avatar", image_url)
                return await embeds.success(ctx, f"Set **bloob's avatar** to [`Image`]({image_url})")
            else:
                return await embeds.warn(ctx, "Failed to set avatar, **please try again** later")

    @customize.command(
        name="banner",
        description="Customize the bot's server banner",
        syntax="{prefix}customize banner (url)",
        example="{prefix}customize banner https://example.com/banner.png",
        permission="server_owner,administrator",
        bot="none",
    )
    @app_commands.describe(
        url="Link to the new banner image (leave empty to reset)",
        image="Upload the new banner image instead of a link",
    )
    @commands.cooldown(1, 60, commands.BucketType.guild)
    async def banner(self, ctx: commands.Context, url: str = None, image: discord.Attachment = None):
        if not await self.allowed(ctx):
            return await embeds.warn(ctx, "Only the **server owner** can change bloob's profile here")
        image_url = await self.get_image_url(ctx, url, image)

        async with ctx.typing():
            if not image_url:
                success = await self.update_guild_member(ctx.guild.id, banner=None)
                if success:
                    await self.bot.guildsdb.setcustomize(str(ctx.guild.id), "banner", None)
                    return await embeds.success(ctx, "Bot's **server banner has been reset** successfully")
                return await embeds.warn(ctx, "Failed to reset banner, **please try again** later")

            if url and not self.is_valid_url(image_url):
                return await embeds.warn(ctx, "Please provide a **valid format** for the banner")

            data_uri = await self.fetch_image_as_data_uri(image_url)
            if not data_uri:
                return await embeds.warn(ctx, "Failed to access, provide a **valid url** for the banner")

            success = await self.update_guild_member(ctx.guild.id, banner=data_uri)
            if success:
                await self.bot.guildsdb.setcustomize(str(ctx.guild.id), "banner", image_url)
                return await embeds.success(ctx, f"Set **bloob's banner** to [`Image`]({image_url})")
            else:
                return await embeds.warn(ctx, "Failed to set banner, **please try again** later")

    @customize.command(
        name="bio",
        description="Customize the bot's server bio",
        syntax="{prefix}customize bio (text)",
        example="{prefix}customize bio This is a test bio!",
        permission="server_owner,administrator",
        bot="none",
    )
    @app_commands.describe(text="Customize the bot's server bio")
    @commands.cooldown(1, 60, commands.BucketType.guild)
    async def bio(self, ctx: commands.Context, *, text: str = None):
        if not await self.allowed(ctx):
            return await embeds.warn(ctx, "Only the **server owner** can change bloob's profile here")
        async with ctx.typing():
            if not text:
                success = await self.update_guild_member(ctx.guild.id, bio=None)
                if success:
                    await self.bot.guildsdb.setcustomize(str(ctx.guild.id), "bio", None)
                    return await embeds.success(ctx, "Bot's **server bio has been reset** successfully")
                return await embeds.warn(ctx, "Failed to reset bio, **please try again** later")

            if len(text) > 190:
                return await embeds.warn(ctx, "Bio must be **190 characters** or less than that")

            success = await self.update_guild_member(ctx.guild.id, bio=text)
            if success:
                await self.bot.guildsdb.setcustomize(str(ctx.guild.id), "bio", text)
                return await embeds.success(ctx, f"Set **bloob's description** to `{text}`")
            else:
                return await embeds.warn(ctx, "Failed to set bio, **please try again** later")

    # STUFF NEEDED FOR CUSTOMIZE EMBED COLOR - Now using bot.find.color() instead

    @customize.command(
        name="name",
        description="Customize the bot's server nickname",
        syntax="{prefix}customize name (new name)",
        example="{prefix}customize name adorable",
        permission="server_owner,administrator",
        bot="none",
    )
    @app_commands.describe(text="Customize the bot's server nickname")
    @commands.cooldown(1, 60, commands.BucketType.guild)
    async def name(self, ctx: commands.Context, *, text: str = None):
        if not await self.allowed(ctx):
            return await embeds.warn(ctx, "Only the **server owner** can change bloob's profile here")
        async with ctx.typing():
            if not text:
                success = await self.update_guild_member(ctx.guild.id, nick=None)
                if success:
                    await self.bot.guildsdb.setcustomize(str(ctx.guild.id), "name", None)
                    return await embeds.success(ctx, "Bot's **server nickname has been reset** successfully")
                return await embeds.warn(ctx, "Failed to reset nickname, **please try again** later")

            if len(text) > 32:
                return await embeds.warn(ctx, "Nickname must be **32 characters** or less than that")

            success = await self.update_guild_member(ctx.guild.id, nick=text)
            if success:
                await self.bot.guildsdb.setcustomize(str(ctx.guild.id), "name", text)
                return await embeds.success(ctx, f"Set **bloob's nickname** to `{text}`")
            else:
                return await embeds.warn(ctx, "Failed to set nickname, **please try again** later")

    @customize.command(
        name="color",
        description="Customize the bot's server embed color",
        syntax="{prefix}customize color (hex)",
        example="{prefix}customize color #558184",
        permission="server_owner",
        bot="none",
    )
    @app_commands.describe(hex_color="Customize the bot's server embed color")
    @commands.cooldown(1, 60, commands.BucketType.guild)
    async def color(self, ctx: commands.Context, *, hex_color: str = None):
        if not hex_color:
            success = await self.bot.guildsdb.setcustomize(str(ctx.guild.id), "color", None)
            if success:
                return await embeds.success(ctx, "Bot's **embed color has been reset** successfully")
            return await embeds.warn(ctx, "Failed to reset color, **please try again** later")

        async with ctx.typing():
            # Use the same color finder as the utility color command
            result = await self.bot.find.color(hex_color)

            if not result.found:
                return await embeds.warn(ctx, result.error)

            hex_code = result.hex
            success = await self.bot.guildsdb.setcustomize(str(ctx.guild.id), "color", hex_code.lower())
            if success:
                return await embeds.success(ctx, f"Set **bloob's color** to [`#{hex_code}`]")
            else:
                return await embeds.warn(ctx, "Failed to set color, **please try again** later")


async def setup(bot: commands.Bot):
    cog = Customize(bot)
    slash.mount(bot, cog, "setup", {"customize": "customize"})
    await bot.add_cog(cog)
