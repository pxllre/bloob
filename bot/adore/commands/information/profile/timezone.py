import asyncio
import logging
import re
from datetime import datetime

import discord
import embeds.embed as embeds
import pytz
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view

# Geocoding and timezone lookup
from geopy.geocoders import Nominatim
from timezonefinder import TimezoneFinder
from utils.setup import hybrid

log = logging.getLogger(__name__)

COMMON_TIMEZONE_ALIASES = {
    # US / Americas
    "est": "America/New_York",
    "edt": "America/New_York",
    "et": "America/New_York",
    "cst": "America/Chicago",
    "cdt": "America/Chicago",
    "ct": "America/Chicago",
    "mst": "America/Denver",
    "mdt": "America/Denver",
    "mt": "America/Denver",
    "pst": "America/Los_Angeles",
    "pdt": "America/Los_Angeles",
    "pt": "America/Los_Angeles",
    "akst": "America/Anchorage",
    "akdt": "America/Anchorage",
    "hst": "Pacific/Honolulu",
    "brt": "America/Sao_Paulo",
    "art": "America/Argentina/Buenos_Aires",
    # Europe
    "gmt": "UTC",
    "utc": "UTC",
    "bst": "Europe/London",
    "wet": "Europe/Lisbon",
    "cet": "Europe/Paris",
    "cest": "Europe/Paris",
    "eet": "Europe/Athens",
    "eest": "Europe/Athens",
    "msk": "Europe/Moscow",
    # Asia / Middle East
    "ist": "Asia/Kolkata",
    "pkt": "Asia/Karachi",
    "bst_bangladesh": "Asia/Dhaka",
    "ict": "Asia/Bangkok",
    "wib": "Asia/Jakarta",
    "wita": "Asia/Makassar",
    "wit": "Asia/Jayapura",
    "cst_china": "Asia/Shanghai",
    "hkt": "Asia/Hong_Kong",
    "sgt": "Asia/Singapore",
    "jst": "Asia/Tokyo",
    "kst": "Asia/Seoul",
    "gst": "Asia/Dubai",
    "ast": "Asia/Riyadh",
    # Oceania
    "awst": "Australia/Perth",
    "acst": "Australia/Adelaide",
    "acdt": "Australia/Adelaide",
    "aest": "Australia/Sydney",
    "aedt": "Australia/Sydney",
    "nzst": "Pacific/Auckland",
    "nzdt": "Pacific/Auckland",
    # Cities commonly abbreviated or typed without full country
    "nyc": "America/New_York",
    "ny": "America/New_York",
    "la": "America/Los_Angeles",
    "sf": "America/Los_Angeles",
    "chi": "America/Chicago",
    "toronto": "America/Toronto",
    "vancouver": "America/Vancouver",
    "london": "Europe/London",
    "paris": "Europe/Paris",
    "berlin": "Europe/Berlin",
    "rome": "Europe/Rome",
    "madrid": "Europe/Madrid",
    "amsterdam": "Europe/Amsterdam",
    "dublin": "Europe/Dublin",
    "tokyo": "Asia/Tokyo",
    "seoul": "Asia/Seoul",
    "singapore": "Asia/Singapore",
    "hong kong": "Asia/Hong_Kong",
    "mumbai": "Asia/Kolkata",
    "delhi": "Asia/Kolkata",
    "bangalore": "Asia/Kolkata",
    "sydney": "Australia/Sydney",
    "melbourne": "Australia/Melbourne",
    "auckland": "Pacific/Auckland",
    "dubai": "Asia/Dubai",
}


def parse_offset_string(query: str) -> int | None:
    """Parse numeric offset queries like 'UTC+5', 'GMT-4', '+5', '-8'."""
    q = query.upper().replace(" ", "")
    m = re.match(r"^(?:UTC|GMT)?([+-]?\d{1,2})(?::(\d{2}))?$", q)
    if m:
        hours = int(m.group(1))
        minutes = int(m.group(2)) if m.group(2) else 0
        if -12 <= hours <= 14:
            if minutes >= 30:
                hours = hours + (1 if hours >= 0 else -1)
            return hours
    return None


class Timezone(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Initialize geocoder with a user agent
        self.geolocator = Nominatim(user_agent="adore_discord_bot", timeout=5)
        self.tf = TimezoneFinder()

    def resolve_timezone(self, query: str) -> "str | None":
        """Resolve a timezone query to a valid IANA timezone."""
        query_clean = (query or "").strip()
        if not query_clean:
            return None

        query_lower = query_clean.lower()

        # 1. Alias lookup (e.g. 'est', 'nyc', 'ist', 'london')
        if query_lower in COMMON_TIMEZONE_ALIASES:
            return COMMON_TIMEZONE_ALIASES[query_lower]

        # 2. Exact pytz match
        if query_clean in pytz.all_timezones:
            return query_clean

        # 3. Case-insensitive exact match on pytz timezones
        for tz in pytz.all_timezones:
            if tz.lower() == query_lower:
                return tz

        # 4. Numeric offset like 'UTC+5', 'GMT-4'
        offset = parse_offset_string(query_clean)
        if offset is not None:
            if offset == 0:
                return "UTC"
            sign = "-" if offset > 0 else "+"
            return f"Etc/GMT{sign}{abs(offset)}"

        # 5. Geocode location via Nominatim + TimezoneFinder
        try:
            location = self.geolocator.geocode(query_clean)
            if location:
                tz_str = self.tf.timezone_at(lng=location.longitude, lat=location.latitude)
                if tz_str:
                    return tz_str
        except Exception:
            log.exception("resolve_timezone failed")

        # 6. Fallback: Match on the city part of pytz timezones
        for tz in pytz.all_timezones:
            parts = tz.split("/")
            city = parts[-1].lower().replace("_", " ")
            if city == query_lower:
                return tz

        return None

    def format_time(self, tz_str: str) -> str:
        """Format current time in a timezone."""
        try:
            tz = pytz.timezone(tz_str)
            now = datetime.now(tz)
            return now.strftime("%B %d, %I:%M %p").replace(" 0", " ").lstrip("0")
        except Exception:
            return "Unknown"

    @hybrid.group(
        name="timezone",
        aliases=["tz", "time"],
        description="Manage and view timezones",
        syntax="{prefix}timezone (user)",
        example="{prefix}timezone @user",
        permission="none",
        invoke_without_command=True,
        fallback="view",
        bot="none",
    )
    @app_commands.describe(user="Whose local time to view (defaults to you)")
    async def timezone(self, ctx: commands.Context, user: discord.Member = None):
        """View your or another user's timezone."""
        target = user or ctx.author

        data = await self.bot.usersdb.get(str(target.id))
        if not data:
            data = {}
        tz_str = data.get("timezone")

        if not tz_str:
            if target == ctx.author:
                return await embeds.warn(ctx, "You haven't set a **timezone**. Use `/timezone set`")
            return await embeds.warn(ctx, f"{target.mention} hasn't set a **timezone**")

        current_time = self.format_time(tz_str)

        if target == ctx.author:
            desc = f":alarm_clock: Your current time is **{current_time}**"
        else:
            desc = f":alarm_clock: {target.mention}'s current time is **{current_time}**"

        embed = discord.Embed(description=desc)
        return await ctx.send(view=layout_view(*embed_items(embed)), allowed_mentions=ALLOWED_MENTIONS)

    @timezone.command(
        name="set",
        description="Set your timezone",
        syntax="{prefix}timezone set (location)",
        example="{prefix}timezone set new york",
        permission="none",
        bot="none",
    )
    @app_commands.rename(query="location")
    @app_commands.describe(query="A city, country or timezone name")
    async def timezone_set(self, ctx: commands.Context, *, query: str = None):
        if not query:
            return await embeds.warn(ctx, "Please provide a **city name** or **country**")

        # Ensure user exists
        await self.bot.usersdb.ensure(str(ctx.author.id))

        # Off the event loop: the Nominatim lookup blocks for up to 5 seconds.
        tz_str = await asyncio.to_thread(self.resolve_timezone, query)

        if not tz_str:
            return await embeds.warn(ctx, f"Couldn't find timezone for **{query}**. Try a different city name")

        await self.bot.usersdb.update(str(ctx.author.id), timezone=tz_str)

        # Show the current time in the new timezone
        current_time = self.format_time(tz_str)
        return await embeds.success(
            ctx, f"Your timezone has been set to **{tz_str}**, it's currently **{current_time}** for you"
        )

    @timezone.command(
        name="remove",
        aliases=["reset", "clear", "delete"],
        description="Remove your timezone",
        syntax="{prefix}timezone remove",
        example="{prefix}timezone remove",
        permission="none",
        bot="none",
    )
    async def timezone_remove(self, ctx: commands.Context):
        data = await self.bot.usersdb.get(str(ctx.author.id))

        if not data or not data.get("timezone"):
            return await embeds.warn(ctx, "You don't have a **timezone** set")

        await self.bot.usersdb.update(str(ctx.author.id), timezone=None)
        return await embeds.success(ctx, "Removed your **timezone**")


async def setup(bot: commands.Bot):
    cog = Timezone(bot)
    await bot.add_cog(cog)
