import logging
from datetime import datetime

import aiohttp
import discord
import embeds.embed as embeds
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from utils import slash
from utils.setup import hybrid

log = logging.getLogger(__name__)


class Roblox(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    async def fetch_profile(self, username: str, avatar_size: str = "420x420") -> dict:
        """Fetch a Roblox profile using the public APIs"""
        async with aiohttp.ClientSession(headers=self.headers) as session:
            # 1. Resolve username -> userId
            async with session.post(
                "https://users.roblox.com/v1/usernames/users",
                json={"usernames": [username], "excludeBannedUsers": False},
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status != 200:
                    raise Exception("Roblox API error")
                matches = (await resp.json()).get("data", [])

            if not matches:
                raise ValueError(f"Profile **{username}** not found")

            user_id = matches[0]["id"]

            # 2. Full profile details
            async with session.get(
                f"https://users.roblox.com/v1/users/{user_id}",
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status != 200:
                    raise Exception("Roblox API error")
                profile = await resp.json()

            # 3. Social counts (best effort)
            counts = {}
            for kind in ("friends", "followers", "followings"):
                try:
                    async with session.get(
                        f"https://friends.roblox.com/v1/users/{user_id}/{kind}/count",
                        timeout=aiohttp.ClientTimeout(total=10),
                    ) as resp:
                        if resp.status == 200:
                            counts[kind] = (await resp.json()).get("count", 0)
                except Exception:
                    log.exception("fetch_profile failed")

            # 4. Avatar thumbnail (best effort)
            avatar = None
            try:
                async with session.get(
                    "https://thumbnails.roblox.com/v1/users/avatar",
                    params={"userIds": str(user_id), "size": avatar_size, "format": "Png", "isCircular": "false"},
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as resp:
                    if resp.status == 200:
                        data = (await resp.json()).get("data", [])
                        if data:
                            avatar = data[0].get("imageUrl")
            except Exception:
                log.exception("fetch_profile failed")

        profile["counts"] = counts
        profile["avatar"] = avatar
        return profile

    async def build_embed(self, ctx, user: dict, requester: discord.Member) -> discord.Embed:
        username = user.get("name", "")
        display_name = user.get("displayName", "")
        user_id = user.get("id")
        description = user.get("description", "")
        verified = user.get("hasVerifiedBadge", False)
        banned = user.get("isBanned", False)

        title = display_name if display_name else username
        if display_name and display_name != username:
            title = f"{display_name} (@{username})"
        if verified:
            title += " ☑️"
        if banned:
            title += " 🚫"

        embed = discord.Embed(
            title=title,
            url=f"https://www.roblox.com/users/{user_id}/profile",
            color=await embeds.getcolor(ctx),
        )
        embed.set_author(name=requester.name, icon_url=requester.display_avatar.url)

        if description:
            embed.description = description[:200]

        counts = user.get("counts", {})
        embed.add_field(name="Friends", value=f"{counts.get('friends', 0):,}", inline=True)
        embed.add_field(name="Followers", value=f"{counts.get('followers', 0):,}", inline=True)
        embed.add_field(name="Following", value=f"{counts.get('followings', 0):,}", inline=True)

        if user.get("avatar"):
            embed.set_thumbnail(url=user["avatar"])

        created = user.get("created", "")
        if created:
            try:
                dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
                embed.set_footer(
                    text=f"Created on {dt.strftime('%m/%d/%Y')}",
                    icon_url="https://cdn.discordapp.com/emojis/1521748389425844295.png",
                )
            except Exception:
                embed.set_footer(
                    text=f"Roblox @{username}",
                    icon_url="https://cdn.discordapp.com/emojis/1521748389425844295.png",
                )

        return embed

    @hybrid.group(
        name="roblox",
        aliases=["rblx"],
        description="Get profile information on a Roblox user",
        syntax="{prefix}roblox (subcommand)",
        example="{prefix}roblox profile builderman",
        invoke_without_command=True,
        bot="none",
    )
    async def roblox(self, ctx: commands.Context, *, username: str = None):
        """View a Roblox profile"""
        if ctx.invoked_subcommand is not None:
            return
        return await self._send_profile(ctx, username)

    @roblox.command(
        name="profile",
        description="Get profile information on a Roblox user",
        syntax="{prefix}roblox profile (username)",
        example="{prefix}roblox profile builderman",
        bot="none",
    )
    async def roblox_profile(self, ctx: commands.Context, *, username: str = None):
        """View a Roblox profile"""
        return await self._send_profile(ctx, username)

    async def _send_profile(self, ctx: commands.Context, username: str | None):

        if not username:
            return await embeds.warn(ctx, "Please provide a **Roblox username**")

        username = username.strip().lstrip("@")

        async with ctx.typing():
            try:
                user = await self.fetch_profile(username)
                embed = await self.build_embed(ctx, user, ctx.author)
                return await ctx.send(
                    view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
                    allowed_mentions=ALLOWED_MENTIONS,
                )
            except ValueError as e:
                return await embeds.warn(ctx, str(e))
            except Exception:
                return await embeds.api_error(ctx, "Roblox")

    @roblox.command(
        name="avatar",
        aliases=["av", "pfp"],
        description="View a Roblox user's avatar",
        syntax="{prefix}roblox avatar (username)",
        example="{prefix}roblox avatar builderman",
        bot="none",
    )
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def roblox_avatar(self, ctx: commands.Context, *, username: str = None):
        """View a Roblox user's avatar as a large image"""
        if not username:
            return await embeds.warn(ctx, "Please provide a **Roblox username**")

        username = username.strip().lstrip("@")

        async with ctx.typing():
            try:
                user = await self.fetch_profile(username, avatar_size="720x720")
                avatar = user.get("avatar")
                if not avatar:
                    return await embeds.warn(ctx, "No **avatar** found for that user")

                display = user.get("displayName") or user.get("name")
                embed = discord.Embed(
                    title=f"{display}'s avatar",
                    url=f"https://www.roblox.com/users/{user.get('id')}/profile",
                    color=await embeds.getcolor(ctx),
                )
                embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
                embed.set_image(url=avatar)
                embed.set_footer(
                    text=f"Roblox @{user.get('name')}",
                    icon_url="https://cdn.discordapp.com/emojis/1521748389425844295.png",
                )
                return await ctx.send(
                    view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
                    allowed_mentions=ALLOWED_MENTIONS,
                )
            except ValueError as e:
                return await embeds.warn(ctx, str(e))
            except Exception:
                return await embeds.api_error(ctx, "Roblox")


async def setup(bot: commands.Bot):
    cog = Roblox(bot)
    slash.mount(bot, cog, "social", {"roblox": "roblox"})
    await bot.add_cog(cog)
