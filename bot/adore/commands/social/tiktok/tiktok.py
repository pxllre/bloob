import io
import os
import random

import aiohttp
import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from utils import slash
from utils.setup import hybrid


class TikTok(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.tiktok_api_key = os.getenv("TIKTOK_API_KEY")
        self.tiktok_session_id = os.getenv("TIKTOK_SESSION_ID")

    async def fetch_fyp_video(self) -> dict:
        if self.tiktok_api_key:
            return await self.fetch_fyp_authenticated()
        return await self.fetch_fyp_tikwm()

    async def fetch_fyp_tikwm(self) -> dict:
        hashtags = [
            "fyp",
            "foryou",
            "foryoupage",
            "viral",
            "trending",
            "tiktok",
            "funny",
            "bop",
            "explore",
            "blowthisup",
        ]
        hashtag = random.choice(hashtags)

        url = "https://www.tikwm.com/api/feed/search"
        params = {
            "keywords": hashtag,
            "count": 20,
            "cursor": 0,
            "region": "US",
            "hd": 1,
        }

        async with aiohttp.ClientSession() as session:
            async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    raise RuntimeError("tiktok API error")

                data = await resp.json()
                if data.get("code") != 0:
                    raise RuntimeError("tiktok API error")

                videos = data.get("data", {}).get("videos", [])
                if not videos:
                    raise ValueError("No videos found on FYP")

                return random.choice(videos)

    async def fetch_fyp_authenticated(self) -> dict:
        url = "https://api.tikapi.io/public/feed"
        headers = {
            "X-API-KEY": self.tiktok_api_key,
            "Content-Type": "application/json",
        }
        params = {"count": 20}

        if self.tiktok_session_id:
            headers["X-SESSION-ID"] = self.tiktok_session_id

        async with aiohttp.ClientSession() as session:
            async with session.get(
                url, headers=headers, params=params, timeout=aiohttp.ClientTimeout(total=15)
            ) as resp:
                if resp.status != 200:
                    return await self.fetch_fyp_tikwm()

                data = await resp.json()
                items = data.get("itemList", [])
                if not items:
                    return await self.fetch_fyp_tikwm()

                return self.transform_tikapi_to_tikwm(random.choice(items))

    def transform_tikapi_to_tikwm(self, tikapi_video: dict) -> dict:
        video_info = tikapi_video.get("video", {})
        author_info = tikapi_video.get("author", {})

        return {
            "video_id": tikapi_video.get("id", ""),
            "author": {
                "unique_id": author_info.get("uniqueId", ""),
                "nickname": author_info.get("nickname", ""),
            },
            "title": tikapi_video.get("desc", ""),
            "play": video_info.get("playAddr", ""),
            "wmplay": video_info.get("downloadAddr", ""),
            "hdplay": video_info.get("playAddr", ""),
        }

    @hybrid.command(
        name="fyp",
        aliases=["foryou", "foryoupage"],
        description="Get a random TikTok video",
        syntax="{prefix}fyp",
        example="{prefix}fyp",
        permission="none",
        bot="attach_files",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def fyp(self, ctx: commands.Context):
        async with ctx.typing():
            try:
                video = await self.fetch_fyp_video()

                video_url = video.get("play") or video.get("wmplay") or video.get("hdplay")
                if not video_url:
                    return await embeds.warn(ctx, "No **video URL** found")

                if video_url.startswith("/"):
                    video_url = "https://www.tikwm.com" + video_url

                video_id = video.get("video_id", video.get("id", "fyp"))

                try:
                    async with aiohttp.ClientSession() as session:
                        async with session.get(video_url, timeout=aiohttp.ClientTimeout(total=60)) as resp:
                            if resp.status != 200:
                                return await embeds.warn(ctx, "Failed to download **video**")

                            buffer = io.BytesIO()
                            async for chunk in resp.content.iter_chunked(8192):
                                buffer.write(chunk)
                            buffer.seek(0)
                except Exception as exc:
                    print(f"Failed to download FYP video: {exc}")
                    return await embeds.warn(ctx, "Failed to download **video** (file may be too large)")

                embed = discord.Embed(color=await embeds.getcolor(ctx))
                embed.set_author(
                    name=ctx.author.name,
                    icon_url=ctx.author.display_avatar.url,
                )

                author_info = video.get("author", {})
                nickname = author_info.get("nickname", "")
                username = author_info.get("unique_id", "")
                description_text = video.get("title", video.get("desc", ""))

                description_parts = []
                if nickname and username:
                    description_parts.append(f"{nickname} (@**{username}**)")
                elif username:
                    description_parts.append(f"@**{username}**")

                if description_text:
                    if len(description_text) > 200:
                        description_text = description_text[:197] + "..."
                    description_parts.append(f"↳ {description_text}")

                if description_parts:
                    embed.description = "\n".join(description_parts)

                file = discord.File(buffer, filename=f"tiktok_{video_id}.mp4")
                return await ctx.send(
                    view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
                    allowed_mentions=ALLOWED_MENTIONS,
                    file=file,
                )

            except ValueError as exc:
                return await embeds.warn(ctx, str(exc))
            except Exception as exc:
                print(f"FYP error: {exc}")
                return await embeds.api_error(ctx, "tiktok")


async def setup(bot: commands.Bot):
    cog = TikTok(bot)
    slash.mount(bot, cog, "social", {"fyp": "fyp"})
    await bot.add_cog(cog)
