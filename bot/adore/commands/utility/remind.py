from datetime import datetime

import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from handlers.parser import parse_duration
from utils import slash
from utils.setup import hybrid


class Remind(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.group(
        name="remind",
        description="Get reminded about whatever you choose",
        syntax="{prefix}remind (duration) (reminder)",
        example="{prefix}remind 1h check the oven",
        invoke_without_command=True,
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def remind(self, ctx: commands.Context, duration: str = None, *, reminder: str = None):
        if not duration or not reminder:
            return await ctx.invoke(self.bot.get_command("help"), command="remind")

        delta = parse_duration(duration)
        if not delta:
            return await embeds.warn(ctx, "Invalid duration format. Use `1h`, `30m`, `1d`, etc.")

        # Max 100 years
        if delta.total_seconds() > 3153600000:
            return await embeds.warn(ctx, "Reminder duration **cannot exceed 100 years**")

        # Min 1 minute
        if delta.total_seconds() < 60:
            return await embeds.warn(ctx, "Reminder duration must be **at least 1 minute**")

        if len(reminder) > 500:
            return await embeds.warn(ctx, "Reminder must be **500 characters or less**")

        reminders = await self.bot.usersdb.get_user_reminders(str(ctx.author.id))

        if len(reminders) >= 25:
            return await embeds.warn(ctx, "You have reached the **maximum of 25 reminders**")

        expires_at = datetime.utcnow() + delta

        await self.bot.usersdb.add_reminder(
            str(ctx.author.id),
            reminder,
            expires_at,
            channel_id=str(ctx.channel.id),
            guild_id=str(ctx.guild.id) if ctx.guild else None,
            message_id=str(ctx.message.id) if ctx.message and ctx.interaction is None else None,
        )

        unix_ts = int(expires_at.timestamp())
        return await ctx.send(view=embeds.interaction_card(f"I'll remind you <t:{unix_ts}:R>", level="success"))

    @remind.command(
        name="add",
        description="Get reminded about whatever you choose",
        syntax="{prefix}remind add (duration) (reminder)",
        example="{prefix}remind add 1h check the oven",
        bot="none",
    )
    async def remind_add(self, ctx: commands.Context, duration: str = None, *, reminder: str = None):
        # Just invoke the main remind command
        return await self.remind(ctx, duration, reminder=reminder)

    @remind.command(
        name="remove",
        description="Remove a reminder",
        syntax="{prefix}remind remove (id)",
        example="{prefix}remind remove 1",
        bot="none",
    )
    async def remind_remove(self, ctx: commands.Context, reminder_id: int = None):
        if not reminder_id:
            return await ctx.invoke(self.bot.get_command("help"), command="remind remove")

        reminders = await self.bot.usersdb.get_user_reminders(str(ctx.author.id))

        reminder = next((r for r in reminders if r.get("id") == reminder_id), None)
        if not reminder:
            return await embeds.warn(ctx, f"**Reminder with ID {reminder_id} not found**")

        await self.bot.usersdb.delete_reminder(reminder_id)

        return await embeds.success(ctx, f"Removed reminder **#{reminder_id}**")

    @remind.command(
        name="list",
        description="View your reminders",
        syntax="{prefix}remind list",
        example="{prefix}remind list",
        permission="none",
        bot="none",
    )
    async def remind_list(self, ctx: commands.Context):
        reminders = await self.bot.usersdb.get_user_reminders(str(ctx.author.id))

        def format_reminder(idx: int, reminder: dict) -> str:
            rid = reminder.get("id", "?")
            text = reminder.get("reminder_text", "something")
            if len(text) > 50:
                text = text[:47] + "..."
            expires = reminder["expires_at"]
            unix_ts = int(expires.timestamp())
            return f"`{rid:02d}` {text} - <t:{unix_ts}:R>"

        return await embeds.list_paginated(
            ctx=ctx,
            items=reminders,
            title="Your Reminders",
            formatter=format_reminder,
            empty_message="You don't have any **reminders** set",
        )


async def setup(bot: commands.Bot):
    cog = Remind(bot)
    slash.mount(bot, cog, "utility", {"remind": "remind"})
    await bot.add_cog(cog)
