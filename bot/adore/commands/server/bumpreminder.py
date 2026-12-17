from datetime import datetime, timedelta

import discord
import embeds.embed as embeds
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from handlers.parser import parse_message_flags
from handlers.permission import bot_missing
from utils import slash
from utils.setup import hybrid

# Default messages
DEFAULT_THANKYOU_MESSAGE = "{container}$v{message: {user.mention}}$v{text: thank you for bumping **{guild.name}**, please bump again {bumpreminder.next_bump} }"
DEFAULT_REMINDER_MESSAGE = "{container}$v{message: {bumpreminder.last_user_bump}}$v{text: it's been **2 hours** since the last bump, could you </bump:947088344167366698> the server?}"


def resolve_bump_message(message: str, allow_mentions: bool) -> tuple[str, bool]:
    """Strip legacy --mention flags from stored text and resolve the mention setting."""
    if not message:
        return message, allow_mentions

    flags = parse_message_flags(message)
    if flags["mention"] or flags["message"] != message:
        return flags["message"], allow_mentions or flags["mention"]
    return message, allow_mentions


def apply_bump_variables(message: str, *, bumper_mention: str, next_bump_timestamp: int) -> str:
    message = message.replace("{bumpreminder.last_user_bump}", bumper_mention)
    message = message.replace("{bumpreminder.next_bump}", f"<t:{next_bump_timestamp}:R>")
    return message


async def send_bump_message(
    bot,
    channel: discord.abc.Messageable,
    template: str,
    user: discord.Member | discord.User,
    allow_mentions: bool,
    *,
    next_bump_timestamp: int,
    bumper_mention: str | None = None,
):
    """Send a bump thank-you or reminder message with full variable and mention support."""
    clean_message, mention_flag = resolve_bump_message(template, allow_mentions)
    mention = bumper_mention or getattr(user, "mention", str(user))
    processed = apply_bump_variables(
        clean_message,
        bumper_mention=mention,
        next_bump_timestamp=next_bump_timestamp,
    )
    await bot.embedparser.send(
        channel,
        processed,
        user,
        allow_mention_flag=mention_flag,
    )


class BumpReminder(commands.Cog):
    """Automatic bump reminders for Disboard"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _preview_message(
        self,
        ctx: commands.Context,
        template: str,
        allow_mentions: bool,
    ):
        next_bump_timestamp = int((datetime.utcnow() + timedelta(hours=2)).timestamp())
        try:
            await send_bump_message(
                self.bot,
                ctx.channel,
                template,
                ctx.author,
                allow_mentions,
                next_bump_timestamp=next_bump_timestamp,
            )
        except (discord.HTTPException, AttributeError):
            pass

    @hybrid.group(
        name="bumpreminder",
        aliases=["bprm"],
        description="Set up automatic bump reminders for Disboard",
        syntax="{prefix}bumpreminder (subcommand)",
        example="{prefix}bumpreminder enable",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
    )
    async def bumpreminder(self, ctx: commands.Context):
        """Show bump reminder configuration"""
        return await ctx.invoke(self.bumpreminder_overview)

    @bumpreminder.command(
        name="disable",
        aliases=["off"],
        description="Disable the bump reminder system",
        syntax="{prefix}bumpreminder disable",
        example="{prefix}bumpreminder disable",
        permission="manage_guild",
        bot="none",
    )
    async def bumpreminder_disable(self, ctx: commands.Context):
        """Disable bump reminder system"""
        bump_reminder = await self.bot.guildsdb.get_bump_reminder(str(ctx.guild.id))

        if not bump_reminder or not bump_reminder.get("enabled"):
            return await embeds.warn(ctx, "Bump reminder system is **already disabled**")

        await self.bot.guildsdb.set_bump_reminder_enabled(str(ctx.guild.id), False)
        return await embeds.success(ctx, "**Disabled** the bump reminder system")

    @bumpreminder.command(
        name="enable",
        aliases=["on"],
        description="Enable the bump reminder system",
        syntax="{prefix}bumpreminder enable",
        example="{prefix}bumpreminder enable",
        permission="manage_guild",
        bot="none",
    )
    async def bumpreminder_enable(self, ctx: commands.Context):
        """Enable bump reminder system"""
        bump_reminder = await self.bot.guildsdb.get_bump_reminder(str(ctx.guild.id))

        if bump_reminder and bump_reminder.get("enabled"):
            return await embeds.warn(ctx, "Bump reminder system is **already enabled**")

        await self.bot.guildsdb.set_bump_reminder_enabled(str(ctx.guild.id), True)
        return await embeds.success(ctx, "**Enabled** the bump reminder system")

    @bumpreminder.command(
        name="channel",
        aliases=["ch"],
        description="Set the channel for bump reminders",
        syntax="{prefix}bumpreminder channel (channel)",
        example="{prefix}bumpreminder channel #bumps",
        permission="manage_guild",
        bot="none",
    )
    async def bumpreminder_channel(
        self, ctx: commands.Context, *, channel: discord.TextChannel | discord.Thread = None
    ):
        """Set bump reminder channel"""
        if not channel:
            return await ctx.invoke(self.bot.get_command("help"), command="bumpreminder channel")

        # Find the channel
        result = await self.bot.find.messagechannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        bump_channel = result.result

        # Check bot permissions
        can_send, can_embed = self.bot.find.message_channel_perms(bump_channel, ctx.guild.me)
        if not can_send or not can_embed:
            return await embeds.warn(
                ctx,
                bot_missing(ctx, "send_messages", "embed_links", channel=bump_channel),
            )

        await self.bot.guildsdb.set_bump_reminder_channel(str(ctx.guild.id), bump_channel.id)
        return await embeds.success(ctx, f"Set bump reminder channel to {bump_channel.mention}")

    @bumpreminder.command(
        name="thankyou",
        aliases=["thanks", "ty"],
        description="Set or view the thank you message sent after a bump",
        syntax="{prefix}bumpreminder thankyou (message)",
        example="{prefix}bumpreminder thankyou Thanks {user.mention}! --mention",
        permission="manage_guild",
        bot="none",
    )
    async def bumpreminder_thankyou(self, ctx: commands.Context, *, message: str = None):
        """Set or view thank you message"""
        bump_reminder = await self.bot.guildsdb.get_bump_reminder(str(ctx.guild.id)) or {}

        if not message:
            return await ctx.invoke(self.bot.get_command("help"), command="bumpreminder thankyou")

        if message.lower() == "view":
            thank_you_message = bump_reminder.get("thankyou_message") or DEFAULT_THANKYOU_MESSAGE
            allow_mentions = bump_reminder.get("thankyou_allow_mentions", False)
            if not bump_reminder.get("thankyou_message"):
                allow_mentions = True
            clean_message, allow_mentions = resolve_bump_message(thank_you_message, allow_mentions)
            return await self._preview_message(ctx, clean_message, allow_mentions)

        flags = parse_message_flags(message)
        clean_message = flags["message"]

        if len(clean_message) > 2000:
            return await embeds.warn(ctx, "Message must be **2000 characters or less**")

        await self.bot.guildsdb.set_bump_reminder_thankyou(
            str(ctx.guild.id), clean_message, allow_mentions=flags["mention"]
        )

        await self._preview_message(ctx, clean_message, flags["mention"])
        return await embeds.success(ctx, "Updated the **thank you** message for bump reminders")

    @bumpreminder.command(
        name="message",
        aliases=["msg", "reminder"],
        description="Set or view the reminder message sent after 2 hours",
        syntax="{prefix}bumpreminder message (message)",
        example="{prefix}bumpreminder message @bump Time to bump! --mention",
        permission="manage_guild",
        bot="none",
    )
    async def bumpreminder_message(self, ctx: commands.Context, *, message: str = None):
        """Set or view reminder message"""
        bump_reminder = await self.bot.guildsdb.get_bump_reminder(str(ctx.guild.id)) or {}

        if not message:
            return await ctx.invoke(self.bot.get_command("help"), command="bumpreminder message")

        if message.lower() == "view":
            reminder_message = bump_reminder.get("reminder_message") or DEFAULT_REMINDER_MESSAGE
            allow_mentions = bump_reminder.get("reminder_allow_mentions", False)
            clean_message, allow_mentions = resolve_bump_message(reminder_message, allow_mentions)
            return await self._preview_message(ctx, clean_message, allow_mentions)

        flags = parse_message_flags(message)
        clean_message = flags["message"]

        if len(clean_message) > 2000:
            return await embeds.warn(ctx, "Message must be **2000 characters or less**")

        await self.bot.guildsdb.set_bump_reminder_message(
            str(ctx.guild.id), clean_message, allow_mentions=flags["mention"]
        )

        await self._preview_message(ctx, clean_message, flags["mention"])
        return await embeds.success(ctx, "Updated the **reminder** message for bump reminders")

    @bumpreminder.command(
        name="menu",
        aliases=["overview", "config", "settings", "status"],
        description="View the Bump Reminder configuration",
        syntax="{prefix}bumpreminder menu",
        example="{prefix}bumpreminder menu",
        permission="manage_guild",
        bot="none",
    )
    async def bumpreminder_overview(self, ctx: commands.Context):
        """Show bump reminder configuration"""
        bump_reminder = await self.bot.guildsdb.get_bump_reminder(str(ctx.guild.id))

        if not bump_reminder:
            bump_reminder = {}

        status = "`Enabled`" if bump_reminder.get("enabled") else "`Disabled`"

        channel_id = bump_reminder.get("channel_id")
        if channel_id:
            ch = await self.bot.find.resolve_message_channel(ctx.guild, int(channel_id))
            channel = ch.mention if ch else "`Deleted channel` ⚠️"
        else:
            channel = "`Not set`"

        last_bumper_id = bump_reminder.get("last_bumper_id")
        last_bumper = f"<@{last_bumper_id}>" if last_bumper_id else "`None`"

        last_bump_time = bump_reminder.get("last_bump_time")
        if last_bump_time:
            if isinstance(last_bump_time, datetime):
                last_bump_timestamp = int(last_bump_time.timestamp())
            else:
                last_bump_timestamp = (
                    int(last_bump_time.timestamp()) if hasattr(last_bump_time, "timestamp") else last_bump_time
                )
            last_bump = f"<t:{last_bump_timestamp}:R>"
            next_bump_timestamp = last_bump_timestamp + (2 * 60 * 60)
            next_bump = f"<t:{next_bump_timestamp}:R>"
        else:
            last_bump = "`Never`"
            next_bump = "`N/A`"

        thank_you_msg = "`Custom`" if bump_reminder.get("thankyou_message") else "`Default`"
        reminder_msg = "`Custom`" if bump_reminder.get("reminder_message") else "`Default`"
        thankyou_mentions = (
            "`Enabled`"
            if (bump_reminder.get("thankyou_allow_mentions") or not bump_reminder.get("thankyou_message"))
            else "`Disabled`"
        )
        reminder_mentions = "`Enabled`" if bump_reminder.get("reminder_allow_mentions") else "`Disabled`"

        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(
            title="Bump Reminder Configuration",
            description=(
                f"**Status:** {status}\n"
                f"**Channel:** {channel}\n"
                f"**Last Bumper:** {last_bumper}\n"
                f"**Last Bump:** {last_bump}\n"
                f"**Next Bump:** {next_bump}\n"
                f"**Thank You Message:** {thank_you_msg} (mentions: {thankyou_mentions})\n"
                f"**Reminder Message:** {reminder_msg} (mentions: {reminder_mentions})"
            ),
            color=embed_color,
        )
        embed.set_author(name=ctx.guild.name, icon_url=ctx.guild.icon.url if ctx.guild.icon else None)
        embed.set_footer(text="Use ,bumpreminder thankyou view or ,bumpreminder message view to preview messages")

        return await ctx.send(
            view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
            allowed_mentions=ALLOWED_MENTIONS,
        )

    @bumpreminder.command(
        name="reset",
        description="Reset bump reminder to default settings",
        syntax="{prefix}bumpreminder reset",
        example="{prefix}bumpreminder reset",
        permission="manage_guild",
        bot="none",
    )
    async def bumpreminder_reset(self, ctx: commands.Context):
        """Reset bump reminder messages to default"""
        await self.bot.guildsdb.set_bump_reminder_thankyou(str(ctx.guild.id), None, allow_mentions=False)
        await self.bot.guildsdb.set_bump_reminder_message(str(ctx.guild.id), None, allow_mentions=False)
        return await embeds.success(ctx, "Reset bump reminder messages to **default**")

    @bumpreminder.command(
        name="variables",
        aliases=["vars"],
        description="Shows available variables for bump reminder messages",
        syntax="{prefix}bumpreminder variables",
        example="{prefix}bumpreminder variables",
        permission="none",
        bot="none",
    )
    async def bumpreminder_variables(self, ctx: commands.Context):
        """Show available variables"""
        next_bump_time = datetime.utcnow() + timedelta(hours=2)
        next_bump_timestamp = int(next_bump_time.timestamp())

        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(
            title="Bump Reminder Variables",
            description=(
                "**Bump Reminder Specific:**\n"
                f"`{{bumpreminder.last_user_bump}}` - {ctx.author.mention}\n"
                f"`{{bumpreminder.next_bump}}` - <t:{next_bump_timestamp}:R>\n\n"
                "**User Variables:**\n"
                f"`{{user.mention}}` - {ctx.author.mention}\n"
                f"`{{user.name}}` - {ctx.author.name}\n"
                f"`{{user.id}}` - {ctx.author.id}\n\n"
                "**Server Variables:**\n"
                f"`{{guild.name}}` - {ctx.guild.name}\n"
                f"`{{guild.count}}` - {ctx.guild.member_count}\n"
                "`{guild.icon}` - Server icon URL\n\n"
                "Add `--mention` at the end of your message to ping roles and @everyone."
            ),
            color=embed_color,
        )

        return await ctx.send(
            view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
            allowed_mentions=ALLOWED_MENTIONS,
        )


async def setup(bot: commands.Bot):
    cog = BumpReminder(bot)
    slash.mount(bot, cog, "bump", {"bumpreminder": "reminder"})
    await bot.add_cog(cog)
