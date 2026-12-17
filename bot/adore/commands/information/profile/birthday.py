import asyncio
import logging
from calendar import monthrange
from datetime import UTC, date, datetime

import discord
import embeds.embed as embeds
from dateutil import parser as dateparser
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from handlers.parser import parse_message_flags
from handlers.permission import bot_missing
from services.birthday import DEFAULT_GUILD_MESSAGE
from utils.birthday_vars import apply_birthday_variables
from utils.setup import hybrid

log = logging.getLogger(__name__)

BIRTHDAY_VARIABLES_HELP = (
    "`{user}` `{user.mention}` `{user.name}` `{guild.name}` - standard variables\n"
    "`{birthday.date}` `{birthday.month}` `{birthday.day}` `{birthday.days_until}`\n"
    "`{birthday.role}` `{birthday.role.name}` `{birthday.channel}`"
)


class Birthday(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def parse_date(self, date_str: str) -> tuple:
        """Parse date string using dateutil, returns (year, month, day) or None."""
        try:
            # Default to leap year 2000 so inputs like "29 feb" parse without ValueError
            parsed = dateparser.parse(date_str, default=datetime(2000, 1, 1), dayfirst=True)
            if parsed:
                year = parsed.year if (1900 < parsed.year < datetime.utcnow().year) else 2000
                return (year, parsed.month, parsed.day)
        except (ValueError, TypeError, Exception):
            pass
        return None

    def validate_date(self, month: int, day: int) -> bool:
        """Validate if the date is valid."""
        if month < 1 or month > 12:
            return False
        days_in_month = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
        return 1 <= day <= days_in_month[month - 1]

    def format_date(self, month: int, day: int) -> str:
        """Format date as 'Month Day' (e.g., 'October 2')."""
        return date(2000, month, day).strftime("%B %-d")

    def get_next_birthday(self, month: int, day: int, today: date | None = None) -> date:
        """Calculate next birthday occurrence, safely handling Feb 29 on non-leap years."""
        if today is None:
            today = datetime.utcnow().date()
        for year in (today.year, today.year + 1):
            actual_day = min(day, monthrange(year, month)[1])
            next_bday = date(year, month, actual_day)
            if next_bday >= today:
                return next_bday
        actual_day = min(day, monthrange(today.year + 1, month)[1])
        return date(today.year + 1, month, actual_day)

    def days_until_birthday(self, month: int, day: int, today: date | None = None) -> int:
        """Calculate days until next birthday."""
        if today is None:
            today = datetime.utcnow().date()
        next_bday = self.get_next_birthday(month, day, today)
        return (next_bday - today).days

    @hybrid.group(
        name="birthday",
        aliases=["bday"],
        description="Manage and view birthdays",
        syntax="{prefix}birthday (user)",
        example="{prefix}birthday bob",
        permission="none",
        invoke_without_command=True,
        fallback="view",
        bot="none",
    )
    @app_commands.describe(user="Whose birthday to view (defaults to you)")
    async def birthday(self, ctx: commands.Context, user: discord.Member = None):
        """View your or another user's birthday."""
        target = user or ctx.author

        data = await self.bot.usersdb.get(str(target.id))
        birthday = data.get("birthday") if data else None

        if isinstance(birthday, str):
            try:
                birthday = date.fromisoformat(birthday[:10])
            except (ValueError, TypeError):
                birthday = None
        elif isinstance(birthday, datetime):
            birthday = birthday.date()

        if not birthday or not isinstance(birthday, date):
            msg = (
                "You haven't set a **birthday**. Use `/birthday set`"
                if target == ctx.author
                else f"{target.mention} hasn't set a **birthday**"
            )
            return await embeds.warn(ctx, msg)

        month, day = birthday.month, birthday.day
        formatted_date = self.format_date(month, day)

        target_today = None
        tz_str = data.get("timezone") if data else None
        if tz_str:
            try:
                import pytz

                tz = pytz.timezone(tz_str)
                target_today = datetime.now(tz).date()
            except Exception:
                log.exception("birthday failed")

        days_until = self.days_until_birthday(month, day, target_today)

        whose = "Your" if target == ctx.author else f"{target.mention}'s"
        if days_until == 0:
            desc = f"🎉 {whose} birthday is **today**! ({formatted_date})"
        elif days_until == 1:
            desc = f"🎂 {whose} birthday is **tomorrow**! ({formatted_date})"
        else:
            desc = f"🎂 {whose} birthday is **{formatted_date}** (in **{days_until:,} days**)"

        embed = discord.Embed(description=desc)
        return await ctx.send(
            view=layout_view(*embed_items(embed), accent=await embeds.getcolor(ctx)), allowed_mentions=ALLOWED_MENTIONS
        )

    @birthday.command(
        name="set",
        description="Set your birthday",
        syntax="{prefix}birthday set (date)",
        example="{prefix}birthday set 2 oct",
        permission="none",
        bot="none",
    )
    @app_commands.rename(date_input="date")
    @app_commands.describe(date_input="Your birthday, e.g. 25 December or 12/25")
    async def birthday_set(self, ctx: commands.Context, *, date_input: str = None):
        if not date_input:
            return await ctx.invoke(self.bot.get_command("help"), command="birthday set")

        parsed = self.parse_date(date_input)
        if not parsed:
            return await embeds.warn(
                ctx, "Please provide a **valid format** like, **2 oct**, **oct 2**, **10/2**, or **October 2nd**"
            )

        year, month, day = parsed
        if not self.validate_date(month, day):
            return await embeds.warn(ctx, f"Invalid date: **{month}/{day}**")

        try:
            birthday_date = date(year, month, day)
        except ValueError:
            birthday_date = date(2000, month, day)

        await self.bot.usersdb.ensure(str(ctx.author.id))
        success = await self.bot.usersdb.update(str(ctx.author.id), birthday=birthday_date)
        if not success:
            return await embeds.warn(ctx, "Failed to save your birthday. Please try again.")

        return await embeds.success(ctx, f"Your birthday has been set to **{self.format_date(month, day)}**")

    @birthday.command(
        name="remove",
        aliases=["delete", "reset", "unset"],
        description="Remove your birthday",
        syntax="{prefix}birthday remove",
        example="{prefix}birthday remove",
        permission="none",
        bot="none",
    )
    async def birthday_remove(self, ctx: commands.Context):
        data = await self.bot.usersdb.get(str(ctx.author.id))
        birthday = data.get("birthday") if data else None
        if isinstance(birthday, str):
            try:
                birthday = date.fromisoformat(birthday[:10])
            except (ValueError, TypeError):
                birthday = None
        elif isinstance(birthday, datetime):
            birthday = birthday.date()

        if not birthday:
            return await embeds.warn(ctx, "You don't have a birthday set")

        await self.bot.usersdb.update(str(ctx.author.id), birthday=None)
        return await embeds.success(ctx, "Your birthday has been **removed**")

    @birthday.command(
        name="list",
        description="View a list of every member's birthday",
        syntax="{prefix}birthday list",
        example="{prefix}birthday list",
        permission="none",
        bot="none",
    )
    async def birthday_list(self, ctx: commands.Context):
        if not ctx.guild.chunked:
            try:
                await asyncio.wait_for(ctx.guild.chunk(), timeout=2.0)
            except Exception:
                log.exception("birthday_list failed")

        member_ids = [str(m.id) for m in ctx.guild.members if not m.bot]

        birthdays_data = await self.bot.usersdb.get_birthdays(member_ids)

        birthdays = []
        for user_id, bday in birthdays_data.items():
            if isinstance(bday, str):
                try:
                    bday = date.fromisoformat(bday[:10])
                except (ValueError, TypeError):
                    bday = None
            elif isinstance(bday, datetime):
                bday = bday.date()

            member = ctx.guild.get_member(int(user_id))
            if member and isinstance(bday, date):
                birthdays.append(
                    {
                        "member": member,
                        "month": bday.month,
                        "day": bday.day,
                        "days_until": self.days_until_birthday(bday.month, bday.day),
                    }
                )

        if not birthdays:
            return await embeds.warn(ctx, "No birthdays have been set in this server")

        birthdays.sort(key=lambda x: x["days_until"])

        def format_birthday(idx: int, b: dict) -> str:
            formatted = self.format_date(b["month"], b["day"])
            days = b["days_until"]

            today = datetime.utcnow().date()
            next_bday = self.get_next_birthday(b["month"], b["day"], today)
            timestamp = int(datetime(next_bday.year, next_bday.month, next_bday.day, tzinfo=UTC).timestamp())

            if days == 0:
                return f"{idx}. **{b['member'].name}** - **Today** ({formatted})"
            elif days == 1:
                return f"{idx}. **{b['member'].name}** - **Tomorrow** ({formatted})"
            else:
                return f"{idx}. **{b['member'].name}** - {formatted} (<t:{timestamp}:R>)"

        return await embeds.list_paginated(
            ctx=ctx,
            items=birthdays,
            title=f"Upcoming Birthdays in {ctx.guild.name}",
            formatter=format_birthday,
            empty_message="No birthdays have been set in this server",
        )

    @birthday.command(
        name="enable",
        aliases=["on"],
        description="Enable birthday celebrations in this server",
        syntax="{prefix}birthday enable",
        example="{prefix}birthday enable",
        permission="manage_guild",
        bot="none",
    )
    async def birthday_enable(self, ctx: commands.Context):
        config = await self.bot.guildsdb.get_birthday_config(str(ctx.guild.id))
        if config and config.get("enabled"):
            return await embeds.warn(ctx, "Birthday celebrations are **already enabled**")

        if not config or not config.get("channel_id"):
            return await embeds.warn(ctx, "Set a birthday channel first with `/birthday channel`")

        await self.bot.guildsdb.set_birthday_enabled(str(ctx.guild.id), True)
        return await embeds.success(ctx, "**Enabled** birthday celebrations in this server")

    @birthday.command(
        name="disable",
        aliases=["off"],
        description="Disable birthday celebrations in this server",
        syntax="{prefix}birthday disable",
        example="{prefix}birthday disable",
        permission="manage_guild",
        bot="none",
    )
    async def birthday_disable(self, ctx: commands.Context):
        config = await self.bot.guildsdb.get_birthday_config(str(ctx.guild.id))
        if not config or not config.get("enabled"):
            return await embeds.warn(ctx, "Birthday celebrations are **already disabled**")

        await self.bot.guildsdb.set_birthday_enabled(str(ctx.guild.id), False)
        return await embeds.success(ctx, "**Disabled** birthday celebrations in this server")

    @birthday.command(
        name="role",
        description="Set the birthday role given for 24 hours",
        syntax="{prefix}birthday role (role)",
        example="{prefix}birthday role @Birthday Boy",
        permission="manage_guild",
        bot="manage_roles",
    )
    @app_commands.describe(role="Role given to members on their birthday")
    async def birthday_role(self, ctx: commands.Context, *, role: discord.Role = None):
        if not role:
            return await ctx.invoke(self.bot.get_command("help"), command="birthday role")

        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        birthday_role = result.result
        if birthday_role >= ctx.guild.me.top_role:
            return await embeds.warn(ctx, f"I can't assign {birthday_role.mention} - it's **higher** than my top role")

        await self.bot.guildsdb.set_birthday_role(str(ctx.guild.id), birthday_role.id)
        return await embeds.success(
            ctx, f"Set birthday role to {birthday_role.mention} - members get it for **24 hours** on their birthday"
        )

    @birthday.command(
        name="channel",
        aliases=["ch"],
        description="Set the channel for birthday announcements",
        syntax="{prefix}birthday channel (channel)",
        example="{prefix}birthday channel #general",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(channel="Channel where birthday messages are posted")
    async def birthday_channel(self, ctx: commands.Context, *, channel: discord.TextChannel = None):
        if not channel:
            return await ctx.invoke(self.bot.get_command("help"), command="birthday channel")

        result = await self.bot.find.messagechannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        birthday_channel = result.result
        can_send, can_embed = self.bot.find.message_channel_perms(birthday_channel, ctx.guild.me)
        if not can_send:
            return await embeds.warn(
                ctx,
                bot_missing(ctx, "send_messages", channel=birthday_channel),
            )

        await self.bot.guildsdb.set_birthday_channel(str(ctx.guild.id), birthday_channel.id)
        return await embeds.success(ctx, f"Set birthday channel to {birthday_channel.mention}")

    @birthday.command(
        name="message",
        aliases=["msg"],
        description="Set the birthday announcement message",
        syntax="{prefix}birthday message (message) (para)",
        example="{prefix}birthday message @everyone wish {user.mention} a happy birthday!! ({birthday.date}) --mention",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(message="The birthday message, supports variables")
    async def birthday_message(self, ctx: commands.Context, *, message: str = None):
        config = await self.bot.guildsdb.get_birthday_config(str(ctx.guild.id)) or {}

        if not message:
            custom = config.get("message")
            preview = custom or DEFAULT_GUILD_MESSAGE
            mentions = "`Enabled`" if (config.get("allow_mentions") or not custom) else "`Disabled`"
            embed = discord.Embed(
                title="Birthday Message",
                description=(
                    f"**Current message:**\n{preview}\n\n"
                    f"**Mentions:** {mentions}\n\n"
                    f"**Default:**\n{DEFAULT_GUILD_MESSAGE} `--mention`\n\n"
                    f"**Variables:**\n{BIRTHDAY_VARIABLES_HELP}"
                ),
                color=await embeds.getcolor(ctx),
            )
            return await ctx.send(
                view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
                allowed_mentions=ALLOWED_MENTIONS,
            )

        flags = parse_message_flags(message)
        clean_message = flags["message"]

        if len(clean_message) > 2000:
            return await embeds.warn(ctx, "Message must be **2000 characters or less**")

        await self.bot.guildsdb.set_birthday_message(str(ctx.guild.id), clean_message, allow_mentions=flags["mention"])

        data = await self.bot.usersdb.get(str(ctx.author.id))
        preview_bday = data.get("birthday") if data else None
        if isinstance(preview_bday, str):
            try:
                preview_bday = date.fromisoformat(preview_bday[:10])
            except (ValueError, TypeError):
                preview_bday = None
        elif isinstance(preview_bday, datetime):
            preview_bday = preview_bday.date()

        if not preview_bday or not isinstance(preview_bday, date):
            today = datetime.utcnow().date()
            actual_day = min(today.day, monthrange(2000, today.month)[1])
            preview_bday = date(2000, today.month, actual_day)

        preview_message = apply_birthday_variables(clean_message, ctx.author, preview_bday, config)

        try:
            await self.bot.embedparser.send(
                ctx.channel,
                preview_message,
                ctx.author,
                allow_mention_flag=flags["mention"],
            )
        except (discord.HTTPException, AttributeError):
            pass

        return await embeds.success(ctx, "Updated **birthday announcement** message")

    @birthday.command(
        name="menu",
        aliases=["overview", "config", "settings"],
        description="View the Birthdays configuration",
        syntax="{prefix}birthday menu",
        example="{prefix}birthday menu",
        permission="manage_guild",
        bot="none",
        extras={"legacy_name": "birthday overview"},
    )
    async def birthday_overview(self, ctx: commands.Context):
        from commands.security.overview import BirthdayPanel, open_panel

        await open_panel(ctx, BirthdayPanel)


async def setup(bot: commands.Bot):
    cog = Birthday(bot)
    await bot.add_cog(cog)
