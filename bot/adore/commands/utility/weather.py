"""Weather lookup via OpenWeatherMap."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from urllib.parse import quote_plus

import aiohttp
import discord
import embeds.embed as embeds
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from utils import slash
from utils.setup import hybrid

# Free key fallback; prefer OPENWEATHER_API_KEY in .env (keys can take ~2h to activate)
OPENWEATHER_KEY = os.getenv("OPENWEATHER_API_KEY", "")
OWM_CURRENT = "https://api.openweathermap.org/data/2.5/weather"


class Weather(commands.Cog):
    """Show current weather for a city."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @staticmethod
    def _fmt_temp(celsius: float) -> str:
        fahrenheit = celsius * 9 / 5 + 32
        return f"{celsius:.2f} °C / {fahrenheit:.2f} °F"

    @staticmethod
    def _fmt_wind(speed_ms: float) -> str:
        mph = speed_ms * 2.23694
        return f"{mph:.1f} mph"

    @staticmethod
    def _fmt_sun(ts: int, offset: int) -> str:
        local = datetime.fromtimestamp(ts, tz=UTC) + timedelta(seconds=offset)
        return local.strftime("%I:%M:%S %p").lstrip("0")

    @hybrid.command(
        name="weather",
        aliases=["temp"],
        description="View the weather for a city",
        syntax="{prefix}weather (city)",
        example="{prefix}weather Los Angeles",
        permission="none",
        bot="none",
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def weather(self, ctx: commands.Context, *, city: str = None):
        if not city:
            return await ctx.invoke(self.bot.get_command("help"), command="weather")

        async with ctx.typing():
            params = {
                "q": city,
                "appid": OPENWEATHER_KEY,
                "units": "metric",
            }
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(OWM_CURRENT, params=params, timeout=aiohttp.ClientTimeout(total=12)) as resp:
                        data = await resp.json(content_type=None)
                        if resp.status == 401:
                            return await embeds.deny(
                                ctx,
                                "Weather API key is **invalid** or not activated yet "
                                "(new OpenWeather keys can take up to **2 hours**)",
                            )
                        if resp.status == 404 or data.get("cod") in (404, "404"):
                            return await embeds.warn(ctx, f"No weather found for **{city}**")
                        if resp.status != 200:
                            return await embeds.api_error(ctx, "OpenWeather")
            except Exception:
                return await embeds.api_error(ctx, "OpenWeather")

            weather_list = data.get("weather") or [{}]
            weather0 = weather_list[0]
            main = data.get("main") or {}
            wind = data.get("wind") or {}
            sys = data.get("sys") or {}
            clouds = data.get("clouds") or {}
            visibility_m = data.get("visibility")
            offset = int(data.get("timezone") or 0)

            condition = (weather0.get("description") or "Unknown").title()
            name = data.get("name") or city
            country = sys.get("country")
            place = f"{name}, {country}" if country else name

            icon = weather0.get("icon") or "01d"
            icon_url = f"https://openweathermap.org/img/wn/{icon}@2x.png"
            maps_url = f"https://openweathermap.org/find?q={quote_plus(place)}"

            embed_color = await embeds.getcolor(ctx)
            embed = discord.Embed(
                title=place,
                url=maps_url,
                description=f"**{condition}**",
                color=embed_color,
            )
            embed.set_author(
                name=ctx.author.name,
                icon_url=ctx.author.display_avatar.url,
            )
            embed.set_thumbnail(url=icon_url)

            temp = main.get("temp")
            if temp is not None:
                embed.add_field(name="Temperature", value=self._fmt_temp(float(temp)), inline=True)

            if wind.get("speed") is not None:
                embed.add_field(name="Wind", value=self._fmt_wind(float(wind["speed"])), inline=True)

            if main.get("humidity") is not None:
                embed.add_field(name="Humidity", value=f"{main['humidity']}%", inline=True)

            if sys.get("sunrise"):
                embed.add_field(
                    name="Sun Rise",
                    value=self._fmt_sun(int(sys["sunrise"]), offset),
                    inline=True,
                )
            if sys.get("sunset"):
                embed.add_field(
                    name="Sun Set",
                    value=self._fmt_sun(int(sys["sunset"]), offset),
                    inline=True,
                )

            if visibility_m is not None:
                embed.add_field(
                    name="Visibility",
                    value=f"{float(visibility_m) / 1000:.1f} km",
                    inline=True,
                )
            elif clouds.get("all") is not None:
                embed.add_field(name="Clouds", value=f"{clouds['all']}%", inline=True)

            await ctx.send(view=layout_view(*embed_items(embed), accent=embed_color), allowed_mentions=ALLOWED_MENTIONS)


async def setup(bot: commands.Bot):
    cog = Weather(bot)
    slash.mount(bot, cog, "utility", {"weather": "weather"})
    await bot.add_cog(cog)
