import logging
import os
import re
from datetime import datetime
from urllib.parse import quote

import aiohttp
import discord
import embeds.embed as embeds
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from utils import slash
from utils.setup import hybrid

log = logging.getLogger("bloob.valorant")


class Valorant(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.api_key = os.getenv("VALORANT_API_KEY")
        self.headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        if self.api_key:
            self.headers["Authorization"] = self.api_key
        else:
            log.warning("[Valorant] No API key found in environment")

    def parse_username(self, text: str) -> tuple:
        """Parse username#tag format"""
        text = text.strip()
        if "#" not in text:
            return None, None

        username, tag = text.rsplit("#", 1)
        username = username.strip()
        tag = tag.strip()

        if not re.match(r"^[a-zA-Z0-9_ ]{1,16}$", username):
            return None, None
        if not re.match(r"^[a-zA-Z0-9_]{1,5}$", tag):
            return None, None

        return username, tag

    def _quote_player(self, value: str) -> str:
        return quote(value, safe="")

    def _normalize_account(self, account: dict) -> dict:
        """Normalize v1/v2 account payloads for embed building"""
        card = account.get("card")
        if isinstance(card, str) and card:
            account["card"] = {"small": f"https://media.valorant-api.com/playercards/{card}/smallart.png"}

        if not account.get("last_update_raw") and account.get("updated_at"):
            try:
                updated = account["updated_at"].replace("Z", "+00:00")
                account["last_update_raw"] = datetime.fromisoformat(updated).timestamp()
            except (TypeError, ValueError):
                pass

        return account

    async def fetch_account(self, username: str, tag: str) -> dict:
        """Fetch account data using v2 API"""
        url = f"https://api.henrikdev.xyz/valorant/v2/account/{self._quote_player(username)}/{self._quote_player(tag)}"

        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=self.headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                log.info(f"[Valorant] Account API status: {resp.status} for {username}#{tag}")

                if resp.status == 401:
                    log.error("[Valorant] 401 Unauthorized - API key missing or invalid")
                    raise Exception("Valorant API error")
                elif resp.status == 403:
                    log.error("[Valorant] 403 Forbidden - Riot API maintenance or bot prevention")
                    raise Exception("Valorant API error")
                elif resp.status == 404:
                    raise ValueError(f"Player `{username}#{tag}` not found")
                elif resp.status == 408:
                    log.error("[Valorant] 408 Timeout - Riot API timeout")
                    raise Exception("Valorant API error")
                elif resp.status == 429:
                    raise ValueError("API rate limit exceeded, try again later")
                elif resp.status == 503:
                    log.error("[Valorant] 503 Service Unavailable - Riot API down")
                    raise Exception("Valorant API error")
                elif resp.status != 200:
                    log.error(f"[Valorant] API error: status {resp.status}")
                    raise Exception("Valorant API error")

                data = await resp.json()
                log.debug(f"[Valorant] Response data keys: {data.keys()}")

                # Check for error in response
                if data.get("status") != 200:
                    log.error(f"[Valorant] API returned error status: {data.get('status')}")
                    raise ValueError(f"Player `{username}#{tag}` not found")

                return self._normalize_account(data.get("data", {}))

    async def fetch_mmr(self, region: str, name: str, tag: str) -> dict:
        """Fetch MMR data using v2 API"""
        url = f"https://api.henrikdev.xyz/valorant/v2/mmr/{region}/{self._quote_player(name)}/{self._quote_player(tag)}"

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, headers=self.headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    log.info(f"[Valorant] MMR API status: {resp.status} for {name}#{tag}")
                    if resp.status == 200:
                        data = await resp.json()
                        if data.get("status") == 200:
                            return data.get("data", {})
                    log.warning(f"[Valorant] MMR fetch failed with status {resp.status}")
        except Exception as e:
            log.warning(f"[Valorant] MMR fetch failed: {e}")
        return {}

    async def fetch_matches(self, region: str, name: str, tag: str) -> list:
        """Fetch recent competitive matches using v3 API"""
        url = (
            f"https://api.henrikdev.xyz/valorant/v3/matches/{region}/"
            f"{self._quote_player(name)}/{self._quote_player(tag)}?mode=competitive&size=5"
        )

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, headers=self.headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    log.info(f"[Valorant] Matches API status: {resp.status} for {name}#{tag}")
                    if resp.status == 200:
                        data = await resp.json()
                        if data.get("status") == 200:
                            return data.get("data", [])
                    log.warning(f"[Valorant] Matches fetch failed with status {resp.status}")
        except Exception as e:
            log.warning(f"[Valorant] Matches fetch failed: {e}")
        return []

    def process_matches(self, matches: list, name: str, tag: str) -> tuple:
        """Process matches and calculate stats"""
        stats = {"kills": 0, "deaths": 0, "assists": 0, "matches": 0, "wins": 0}
        competitive = []

        for match in matches[:5]:
            metadata = match.get("metadata", {})
            players = match.get("players", {})
            teams = match.get("teams", {})

            all_players = players.get("all_players", [])
            player = next((p for p in all_players if p.get("name") == name and p.get("tag") == tag), None)

            if not player:
                continue

            player_stats = player.get("stats", {})
            stats["kills"] += player_stats.get("kills", 0)
            stats["deaths"] += player_stats.get("deaths", 0)
            stats["assists"] += player_stats.get("assists", 0)
            stats["matches"] += 1

            team = player.get("team", "")
            result = "Match"

            if team == "Red":
                won = teams.get("red", {}).get("has_won", False)
                result = "Victory" if won else "Defeat"
                if won:
                    stats["wins"] += 1
            elif team == "Blue":
                won = teams.get("blue", {}).get("has_won", False)
                result = "Victory" if won else "Defeat"
                if won:
                    stats["wins"] += 1

            kda = f"{player_stats.get('kills', 0)}/{player_stats.get('deaths', 0)}/{player_stats.get('assists', 0)}"
            game_start = metadata.get("game_start", 0)

            competitive.append(f"<t:{game_start}:R> • {result} • **`{kda}`**")

        return competitive, stats

    async def build_embed(
        self, ctx, account: dict, mmr: dict, matches: list, stats: dict, requester: discord.Member
    ) -> discord.Embed:
        """Build profile embed"""
        region = account.get("region", "").upper() or "VALORANT"
        name = account.get("name", "")
        tag = account.get("tag", "")
        level = account.get("account_level", "N/A")
        card = account.get("card", {})
        last_update = account.get("last_update_raw")

        url = f"https://tracker.gg/valorant/profile/riot/{name}%23{tag}/overview"

        embed = discord.Embed(title=f"{region} • {name}#{tag}", url=url, color=await embeds.getcolor(ctx))

        embed.set_author(name=requester.name, icon_url=requester.display_avatar.url)

        if card.get("small"):
            embed.set_thumbnail(url=card["small"])

        # Description with rank info
        rank = mmr.get("currenttierpatched", "Unranked")
        elo = mmr.get("elo", 0)
        mmr_change = mmr.get("mmr_change_to_last_game")
        leaderboard = mmr.get("ranking_in_tier")

        description = f"**Account Level** {level}"

        if rank or elo:
            description += f"\n**Current Rank** {rank}"
            description += f"\n**Rating** {elo} RR"

            if mmr_change:
                change = f"+{mmr_change}" if mmr_change >= 0 else str(mmr_change)
                description += f" `{change}`"

            if leaderboard:
                description += f"\n**Leaderboard** #{leaderboard:,}"

        embed.description = description

        # Recent performance stats
        if stats["matches"] > 0:
            kd = stats["kills"] / max(stats["deaths"], 1)
            win_rate = (stats["wins"] / stats["matches"]) * 100
            avg_kills = stats["kills"] / stats["matches"]
            avg_deaths = stats["deaths"] / stats["matches"]
            avg_assists = stats["assists"] / stats["matches"]

            perf_text = f"> **win rate** {win_rate:.1f}% ({stats['wins']}W {stats['matches'] - stats['wins']}L)"
            perf_text += f"\n> **k/d ratio** {kd:.2f}"
            perf_text += f"\n> **kda** {avg_kills:.1f} / {avg_deaths:.1f} / {avg_assists:.1f}"

            embed.add_field(name="Recent Performance", value=perf_text, inline=True)

        # Recent matches
        if matches:
            embed.add_field(name="Recent Matches", value="\n".join(matches), inline=False)
        else:
            embed.add_field(name="Recent Matches", value="No recent **competitive** matches found", inline=False)

        footer_text = "Last Updated" if last_update else "Valorant Profile"
        embed.set_footer(text=footer_text, icon_url="https://img.icons8.com/color/512/valorant.png")

        if last_update:
            embed.timestamp = datetime.fromtimestamp(last_update)

        return embed

    @hybrid.command(
        name="valorant",
        aliases=["valo", "val"],
        description="Get Valorant player information",
        syntax="{prefix}valorant (username#tag)",
        example="{prefix}valorant TenZ#0505",
        bot="none",
    )
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def valorant(self, ctx: commands.Context, *, username: str = None):
        """View a Valorant player profile"""
        if not username:
            return await embeds.warn(ctx, "Please provide a **Valorant username** (e.g. `username#TAG`)")

        name, tag = self.parse_username(username)

        if not name or not tag:
            return await embeds.warn(ctx, "Please provide a **valid Valorant username** (e.g. `username#TAG`)")

        async with ctx.typing():
            try:
                account = await self.fetch_account(name, tag)

                region = account.get("region", "na")
                actual_name = account.get("name", name)
                actual_tag = account.get("tag", tag)

                mmr = await self.fetch_mmr(region, actual_name, actual_tag)
                matches_data = await self.fetch_matches(region, actual_name, actual_tag)

                matches, stats = self.process_matches(matches_data, actual_name, actual_tag)

                embed = await self.build_embed(ctx, account, mmr, matches, stats, ctx.author)
                return await ctx.send(
                    view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
                    allowed_mentions=ALLOWED_MENTIONS,
                )
            except ValueError as e:
                return await embeds.warn(ctx, str(e))
            except Exception:
                return await embeds.api_error(ctx, "Valorant")


async def setup(bot: commands.Bot):
    cog = Valorant(bot)
    slash.mount(bot, cog, "social", {"valorant": "valorant"})
    await bot.add_cog(cog)
