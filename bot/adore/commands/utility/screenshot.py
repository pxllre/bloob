import os
from io import BytesIO

import aiohttp
import discord
import embeds.embed as embeds
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from utils import slash
from utils.setup import hybrid


class Screenshot(commands.Cog):
    """Website screenshot command"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.apyhub_token = os.getenv("APYHUB_TOKEN")
        self.screenshotmachine_key = os.getenv("SCREENSHOTMACHINE_KEY")
        self.screenshotapi_token = os.getenv("SCREENSHOTAPI_TOKEN")
        self.screenshotlayer_key = os.getenv("SCREENSHOTLAYER_KEY")

    async def take_screenshot_apyhub(self, url: str) -> bytes | None:
        """Primary: ApyHub API (fastest - 0.89s)"""
        if not url.startswith(("http://", "https://")):
            url = "https://" + url

        if not self.apyhub_token:
            return None

        api_url = "https://api.apyhub.com/generate/screenshot/url"
        headers = {"apy-token": self.apyhub_token}
        params = {"url": url}

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    api_url, headers=headers, params=params, timeout=aiohttp.ClientTimeout(total=15)
                ) as resp:
                    if resp.status == 200:
                        return await resp.read()
                    return None
        except Exception as e:
            print(f"ApyHub screenshot error: {e}")
            return None

    async def take_screenshot_machine(self, url: str, full_page: bool = False) -> bytes | None:
        """Fallback 1: ScreenshotMachine API (4.32s)"""
        if not url.startswith(("http://", "https://")):
            url = "https://" + url

        if not self.screenshotmachine_key:
            return None

        api_url = "https://api.screenshotmachine.com"
        params = {
            "key": self.screenshotmachine_key,
            "url": url,
            "dimension": "1920xfull" if full_page else "1920x1080",
            "format": "png",
            "cacheLimit": "0",
            "delay": "2000",
        }

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(api_url, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    if resp.status == 200:
                        return await resp.read()
                    return None
        except Exception as e:
            print(f"ScreenshotMachine error: {e}")
            return None

    async def take_screenshot_api(self, url: str, full_page: bool = False) -> bytes | None:
        """Fallback 2: ScreenshotAPI.net (6.60s)"""
        if not url.startswith(("http://", "https://")):
            url = "https://" + url

        if not self.screenshotapi_token:
            return None

        api_url = "https://shot.screenshotapi.net/screenshot"
        params = {
            "token": self.screenshotapi_token,
            "url": url,
            "output": "image",
            "file_type": "png",
            "wait_for_event": "load",
            "full_page": "true" if full_page else "false",
        }

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(api_url, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    if resp.status == 200:
                        return await resp.read()
                    return None
        except Exception as e:
            print(f"ScreenshotAPI error: {e}")
            return None

    async def take_screenshot_layer(self, url: str, full_page: bool = False) -> bytes | None:
        """Fallback 3: ScreenshotLayer API (8.96s)"""
        if not url.startswith(("http://", "https://")):
            url = "https://" + url

        if not self.screenshotlayer_key:
            return None

        api_url = "http://api.screenshotlayer.com/api/capture"
        params = {
            "access_key": self.screenshotlayer_key,
            "url": url,
            "viewport": "1920x1080",
            "format": "PNG",
            "fullpage": "1" if full_page else "0",
        }

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(api_url, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    if resp.status == 200:
                        return await resp.read()
                    return None
        except Exception as e:
            print(f"ScreenshotLayer error: {e}")
            return None

    @hybrid.command(
        name="screenshot",
        aliases=["ss", "capture"],
        description="Get an image of a website",
        syntax="{prefix}screenshot (url)",
        example="{prefix}screenshot bloob.lol",
        permission="none",
        bot="attach_files",
    )
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def screenshot(self, ctx: commands.Context, url: str = None, *, flags: str = ""):
        """Take a screenshot of a website"""

        if not url:
            return await ctx.invoke(self.bot.get_command("help"), command="screenshot")

        # Clean and prepare URL for display
        display_url = url
        if not url.startswith(("http://", "https://")):
            display_url = url
        else:
            display_url = url.replace("https://", "").replace("http://", "")

        # Check for full page flag
        full_page = "--full" in flags.lower()

        async with ctx.typing():
            try:
                # Try APIs in order of speed (fastest first)
                image_data = None

                # 1. ApyHub (fastest - 0.89s)
                image_data = await self.take_screenshot_apyhub(url)

                # 2. ScreenshotMachine (4.32s)
                if not image_data:
                    image_data = await self.take_screenshot_machine(url, full_page)

                # 3. ScreenshotAPI.net (6.60s)
                if not image_data:
                    image_data = await self.take_screenshot_api(url, full_page)

                # 4. ScreenshotLayer (8.96s)
                if not image_data:
                    image_data = await self.take_screenshot_layer(url, full_page)

                if not image_data:
                    return await embeds.warn(
                        ctx, "Failed to take screenshot. The website might be down or blocking requests."
                    )

                # Create embed
                embed_color = await embeds.getcolor(ctx)
                embed = discord.Embed(color=embed_color)
                embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
                embed.title = f"Screenshot of {display_url}"
                embed.set_footer(text=f"Requested by {ctx.author.name}")

                # Send screenshot as file
                file = discord.File(fp=BytesIO(image_data), filename=f"screenshot_{display_url.replace('/', '_')}.png")

                embed.set_image(url=f"attachment://screenshot_{display_url.replace('/', '_')}.png")

                await ctx.send(
                    view=layout_view(*embed_items(embed), accent=embed_color),
                    allowed_mentions=ALLOWED_MENTIONS,
                    file=file,
                )

            except Exception as e:
                print(f"Screenshot command error: {e}")
                return await embeds.deny(ctx, "An error occurred while taking the screenshot. Please try again.")


async def setup(bot: commands.Bot):
    cog = Screenshot(bot)
    slash.mount(bot, cog, "utility", {"screenshot": "screenshot"})
    await bot.add_cog(cog)
