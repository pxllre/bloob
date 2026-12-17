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


class GitHub(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.api_url = "https://api.github.com"

    async def fetch_profile(self, username: str) -> dict:
        """Fetch GitHub profile using public API"""
        url = f"{self.api_url}/users/{username}"

        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "X-GitHub-Api-Version": "2022-11-28",
        }

        # Add GitHub token if available (optional for public data)
        import os

        github_token = os.getenv("GITHUB_TOKEN")
        if github_token:
            headers["Authorization"] = f"Bearer {github_token}"

        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status == 404:
                    raise ValueError(f"Profile **{username}** not found")
                elif resp.status == 403:
                    # Check rate limit headers
                    remaining = resp.headers.get("X-RateLimit-Remaining", "0")

                    if remaining == "0":
                        if github_token:
                            raise ValueError("GitHub API rate limit exceeded (authenticated). Try again later")
                        else:
                            raise ValueError(
                                "GitHub API rate limit exceeded. Add GITHUB_TOKEN to .env for higher limits"
                            )
                    else:
                        raise ValueError("GitHub API access forbidden")
                elif resp.status == 401:
                    raise ValueError("Invalid GitHub token")
                elif resp.status != 200:
                    raise Exception("GitHub API error")  # Will trigger api_error

                return await resp.json()

    async def fetch_repos(self, username: str) -> list:
        """Fetch user's repositories"""
        url = f"{self.api_url}/users/{username}/repos?sort=updated&per_page=3"

        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "X-GitHub-Api-Version": "2022-11-28",
        }

        # Add GitHub token if available (optional for public data)
        import os

        github_token = os.getenv("GITHUB_TOKEN")
        if github_token:
            headers["Authorization"] = f"Bearer {github_token}"

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    if resp.status == 200:
                        return await resp.json()
        except Exception:
            log.exception("fetch_repos failed")
        return []

    async def build_embed(self, ctx, user: dict, repos: list, requester: discord.Member) -> discord.Embed:
        """Build profile embed"""
        username = user.get("login", "")
        name = user.get("name", "")
        bio = user.get("bio", "")

        title = f"{name} (@{username})" if name else f"@{username}"

        embed = discord.Embed(
            title=title, url=user.get("html_url", f"https://github.com/{username}"), color=await embeds.getcolor(ctx)
        )

        embed.set_author(name=requester.name, icon_url=requester.display_avatar.url)

        # Information field
        info_parts = []
        if bio:
            info_parts.append(f":e_mail: {bio}")
        if user.get("company"):
            info_parts.append(f":office: {user['company']}")
        if user.get("location"):
            info_parts.append(f":earth_americas: {user['location']}")

        if info_parts:
            embed.add_field(name="Information", value="\n".join(info_parts), inline=False)

        # Repositories field
        repo_count = user.get("public_repos", 0)
        if repos:
            repo_lines = []
            for repo in repos[:3]:
                stars = repo.get("stargazers_count", 0)
                updated = repo.get("pushed_at", "")
                repo_name = repo.get("name", "")
                repo_url = repo.get("html_url", "")

                date_str = ""
                if updated:
                    try:
                        dt = datetime.fromisoformat(updated.replace("Z", "+00:00"))
                        date_str = dt.strftime("%m/%d/%y")
                    except Exception:
                        log.exception("build_embed failed")

                repo_lines.append(f"[`⭐ {stars}, {date_str}` {repo_name}]({repo_url})")

            embed.add_field(name=f"Repositories ({repo_count})", value="\n".join(repo_lines), inline=False)

        avatar = user.get("avatar_url")
        if avatar:
            embed.set_thumbnail(url=avatar)

        # Footer with created date
        created = user.get("created_at", "")
        if created:
            try:
                dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
                embed.set_footer(
                    text=f"Created on {dt.strftime('%m/%d/%Y')}",
                    icon_url="https://cdn.discordapp.com/emojis/1459411579119472764.png",
                )
            except Exception:
                embed.set_footer(text="GitHub", icon_url="https://cdn.discordapp.com/emojis/1459411579119472764.png")

        return embed

    @hybrid.command(
        name="github",
        aliases=["git"],
        description="Get profile information on a GitHub user",
        syntax="{prefix}github (username)",
        example="{prefix}github torvalds",
        bot="none",
    )
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def github(self, ctx: commands.Context, username: str = None):
        """View a GitHub profile"""
        if not username:
            return await embeds.warn(ctx, "Please provide a **GitHub username**")

        username = username.strip().lstrip("@")

        async with ctx.typing():
            try:
                user = await self.fetch_profile(username)
                repos = await self.fetch_repos(username)
                embed = await self.build_embed(ctx, user, repos, ctx.author)
                return await ctx.send(
                    view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
                    allowed_mentions=ALLOWED_MENTIONS,
                )
            except ValueError as e:
                return await embeds.warn(ctx, str(e))
            except Exception:
                return await embeds.api_error(ctx, "GitHub")


async def setup(bot: commands.Bot):
    cog = GitHub(bot)
    slash.mount(bot, cog, "social", {"github": "github"})
    await bot.add_cog(cog)
