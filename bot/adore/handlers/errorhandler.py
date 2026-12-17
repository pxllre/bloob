import asyncio
import io
import logging
import math
import random
import string
import time
import traceback
from pathlib import Path

import aiohttp
import discord
import embeds.embed as embeds
from discord.ext import commands
from handlers.permission import bot_missing, forbidden_message
from utils import modules, slash
from utils.constants import ERROR_LOG_CHANNEL_ID, SUPPORT_INVITE_URL

# Transport-level failures that can kill an outgoing send independently of the
# original command error (stale keep-alive sockets, resets, timeouts).
SEND_FAILURES = (discord.HTTPException, aiohttp.ClientError, OSError, asyncio.TimeoutError)

# Connection-level failures talking to Discord (reset sockets, dropped keep-alives,
# read timeouts). These are environmental, not bugs, so they get a retry hint
# instead of an error code + dev-channel report.
TRANSIENT_NETWORK = (
    aiohttp.ClientConnectionError,
    aiohttp.ClientPayloadError,
    ConnectionError,
    asyncio.TimeoutError,
)


# Logged exceptions that are Discord saying no (missing access, deleted message, outage, rate limit) or a
# timeout. Everything else that reaches log.exception goes to the error log channel.
EXPECTED = (discord.Forbidden, discord.NotFound, discord.DiscordServerError, asyncio.TimeoutError)
REPEAT_WINDOW = 600  # the same error in the same place is sent at most once per 10 minutes


class ErrorLogChannel(logging.Handler):
    """Sends exceptions logged anywhere (log.exception, discord.py's own error logs) to the error log channel."""

    def __init__(self, cog: "ErrorHandler"):
        super().__init__(level=logging.ERROR)
        self.cog = cog
        self.last_sent: dict[tuple, float] = {}

    def emit(self, record: logging.LogRecord) -> None:
        error = record.exc_info[1] if record.exc_info else None
        if error is None or isinstance(error, EXPECTED):
            return
        if isinstance(error, discord.HTTPException) and error.status == 429:
            return
        loop = self.cog.bot.loop
        if loop.is_closed():
            return

        frame = traceback.extract_tb(error.__traceback__)[-1] if error.__traceback__ else None
        where = f"{Path(frame.filename).name}:{frame.lineno} in {frame.name}" if frame else record.funcName
        key = (where, type(error).__name__)
        now = time.monotonic()
        if now - self.last_sent.get(key, -REPEAT_WINDOW) < REPEAT_WINDOW:
            return
        self.last_sent[key] = now

        code = self.cog.generate_error_code()
        errordata = {
            "error": f"{record.getMessage()}: {type(error).__name__}: {error}",
            "traceback": "".join(traceback.format_exception(type(error), error, error.__traceback__)),
            "command": where,
        }
        self.cog.bot.errors[code] = errordata
        loop.call_soon_threadsafe(lambda: loop.create_task(self.cog.logtodev(code, errordata)))


class ErrorHandler(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.bot.errors = {}  # Store errors by code
        bot.add_check(self.globalcheck)
        self.log_handler = ErrorLogChannel(self)
        logging.getLogger().addHandler(self.log_handler)

    async def cog_unload(self):
        logging.getLogger().removeHandler(self.log_handler)

    def generate_error_code(self) -> str:
        return "".join(random.choices(string.ascii_letters + string.digits, k=12))

    async def _errorlogchannel(self):
        """Resolve the developer error-log channel, or None if unreachable."""
        channel_id = getattr(self.bot.config, "error_log_channel_id", None) or ERROR_LOG_CHANNEL_ID
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except SEND_FAILURES:
                return None
        return channel if isinstance(channel, discord.abc.Messageable) else None

    async def logtodev(self, error_code: str, errordata: dict):
        """Ship an unexpected error's context + traceback to the dev channel."""
        from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
        from embeds.stafflogs import error_log

        channel = await self._errorlogchannel()
        if channel is None:
            return

        embed = error_log(
            error_code,
            summary=errordata["error"],
            user_id=errordata.get("user_id"),
            guild_id=errordata.get("guild_id"),
            command=errordata.get("command") or "unknown",
        )
        tb = errordata["traceback"]
        file = discord.File(
            io.BytesIO(tb.encode("utf-8")),
            filename=f"traceback-{error_code}.txt",
        )

        try:
            await channel.send(view=layout_view(*embed_items(embed)), file=file, allowed_mentions=ALLOWED_MENTIONS)
        except SEND_FAILURES as exc:
            print(f"[ERROR] Failed to log error {error_code} to dev channel: {exc!r}")

    def _root_command(self, command: commands.Command) -> commands.Command:
        cmd = command
        while cmd.parent:
            cmd = cmd.parent
        return cmd

    def _unwrap_error(self, error: BaseException) -> BaseException:
        """Unwrap HybridCommandError / CommandInvokeError layers to the root cause."""
        seen = set()
        while id(error) not in seen:
            seen.add(id(error))
            if isinstance(error, commands.HybridCommandError):
                error = error.original
                continue
            if isinstance(error, commands.CommandInvokeError):
                error = error.original
                continue
            # discord.app_commands.CommandInvokeError
            if type(error).__name__ == "CommandInvokeError" and hasattr(error, "original"):
                error = error.original
                continue
            break
        return error

    async def _slash_migration_notice(self, ctx: commands.Context) -> None:
        """Let prefix `,help` users know the bot has moved to slash commands only (throttled)."""
        bucket = getattr(self.bot, "cooldown_error_bucket", None)
        if bucket is not None and not bucket.update(ctx.author):
            return

        try:
            await embeds.warn(
                ctx,
                "We have moved to **slash commands only** as per Discord guidelines, "
                "and soon all other bots will follow this. Use `/help` to browse commands.",
            )
        except SEND_FAILURES:
            pass

    async def globalcheck(self, ctx: commands.Context) -> bool:
        # Prefix commands are retired (developer commands remain prefix-only).
        if ctx.interaction is None and ctx.command and modules.is_slash_only(ctx.command):
            if ctx.command.name == "help":
                await self._slash_migration_notice(ctx)
            return False

        if await self.bot.system.isblacklisteduser(str(ctx.author.id)):
            return False

        if ctx.guild:
            if await self.bot.system.isblacklistedserver(str(ctx.guild.id)):
                return False

            # Check if command is disabled or restricted
            if ctx.command:
                author_perms = getattr(ctx.author, "guild_permissions", None)
                has_admin = getattr(author_perms, "administrator", False) if author_perms else False
                is_owner = await self.bot.perms.isowner(ctx)

                # Check for fake administrator permission
                user_roles = [role.id for role in ctx.author.roles] if hasattr(ctx.author, "roles") else []
                has_fake_admin = await self.bot.guildsdb.has_fake_permission(
                    str(ctx.guild.id), user_roles, "administrator"
                )

                # Restrictions are stored on root parent commands only.
                if not (is_owner or has_admin or has_fake_admin):
                    # Commands moved under a slash group keep settings saved under
                    # their old name (``avatar`` is now ``user avatar``).
                    root_names = {
                        self._root_command(ctx.command).qualified_name.lower(),
                        slash.legacy_path(ctx.command).split()[0].lower(),
                    }
                    restrictions = []
                    for root_name in root_names:
                        restrictions.extend(
                            await self.bot.guildsdb.get_command_restrictions(
                                str(ctx.guild.id),
                                root_name,
                            )
                            or []
                        )

                    if restrictions:
                        # Command is restricted - check if user has any of the required roles
                        user_role_ids = [str(role.id) for role in ctx.author.roles]
                        has_required_role = any(role_id in restrictions for role_id in user_role_ids)

                        if not has_required_role:
                            # User doesn't have the required role - silently fail (pretend command doesn't exist)
                            return False

                # Skip disable check if user has administrator permissions
                if not (is_owner or has_admin or has_fake_admin):
                    command_names = {
                        ctx.command.qualified_name.lower(),
                        slash.legacy_path(ctx.command).lower(),
                    }

                    for command_name_lower in command_names:
                        is_disabled = await self.bot.guildsdb.is_command_disabled(
                            str(ctx.guild.id), command_name_lower, str(ctx.channel.id), [str(r) for r in user_roles]
                        )

                        if is_disabled:
                            return False

                    # Modules cover the command's file, feature folder and category,
                    # so disabling any of those names blocks the command too.
                    module_names = modules.module_names(ctx.command)

                    if module_names:
                        module_disabled = await self.bot.guildsdb.is_module_disabled(
                            str(ctx.guild.id), list(module_names), str(ctx.channel.id), [str(r) for r in user_roles]
                        )

                        if module_disabled:
                            return False

        return True

    @commands.Cog.listener()
    async def on_command_error(self, ctx: commands.Context, error: commands.CommandError):

        # Helper function to safely send error messages
        async def safe_warn(message: str, **kwargs):
            try:
                return await embeds.warn(ctx, message, **kwargs)
            except SEND_FAILURES as exc:
                # Channel might be deleted/inaccessible, or the socket died mid-send
                print(
                    f"[ERROR] Failed to send error message in {ctx.command.qualified_name if ctx.command else 'unknown'}: {message} ({exc!r})"
                )
                return

        async def report_unexpected(err: BaseException):
            """Unexpected errors stay invisible to the user and go to the dev channel."""
            error_code = self.generate_error_code()
            errordata = {
                "error": str(err) or type(err).__name__,
                "traceback": "".join(traceback.format_exception(type(err), err, err.__traceback__)),
                "command": ctx.command.qualified_name if ctx.command else "Unknown",
                "user": str(ctx.author),
                "user_id": ctx.author.id,
                "guild": ctx.guild.name if ctx.guild else "DM",
                "guild_id": ctx.guild.id if ctx.guild else None,
                "message": ctx.message.content if ctx.message else None,
            }
            self.bot.errors[error_code] = errordata

            print(f"[ERROR] Unexpected error {error_code} in {errordata['command']}:")
            print(errordata["traceback"])

            # Ship to PostHog telemetry
            if self.bot.telemetry:
                self.bot.telemetry.capture_error(
                    error_id=error_code,
                    guild_id=ctx.guild.id if ctx.guild else None,
                    user_id=ctx.author.id,
                    command=ctx.command.qualified_name if ctx.command else "Unknown",
                    exception=err,
                    traceback_str=errordata["traceback"],
                )

            command_name = ctx.command.qualified_name if ctx.command else "in bloob"
            await safe_warn(
                f"Error occurred while performing command **{command_name}**. Use the error code `{error_code}` to report it to the developers in the [support server]({SUPPORT_INVITE_URL}).",
                errorcode=error_code,
            )
            return await self.logtodev(error_code, errordata)

        # Hybrid slash commands wrap failures as HybridCommandError → CommandInvokeError
        root = self._unwrap_error(error)

        if isinstance(error, commands.CommandNotFound) or isinstance(root, commands.CommandNotFound):
            return
        elif isinstance(error, commands.MissingPermissions) or isinstance(root, commands.MissingPermissions):
            missing_error = root if isinstance(root, commands.MissingPermissions) else error
            missing = ", ".join([f"`{p.replace('_', ' ')}`" for p in missing_error.missing_permissions])
            return await safe_warn(f"You're **missing** permission: {missing}")
        elif isinstance(error, commands.BotMissingPermissions) or isinstance(root, commands.BotMissingPermissions):
            missing_error = root if isinstance(root, commands.BotMissingPermissions) else error
            action = ctx.command.name if ctx.command else "perform this action"
            return await safe_warn(bot_missing(ctx, *missing_error.missing_permissions, action=action))
        elif isinstance(error, commands.CommandOnCooldown) or isinstance(root, commands.CommandOnCooldown):
            cooldown_error = root if isinstance(root, commands.CommandOnCooldown) else error

            # Throttle cooldown error responses so selfbot spam doesn't trigger 429
            if not self.bot.cooldown_error_bucket.update(ctx.author):
                return

            remaining = max(1, math.ceil(cooldown_error.retry_after))
            if remaining < 60:
                time_str = f"**{remaining}s**"
            else:
                minutes, secs = divmod(remaining, 60)
                hours, minutes = divmod(minutes, 60)
                days, hours = divmod(hours, 24)
                parts = []
                if days:
                    parts.append(f"{days}d")
                if hours:
                    parts.append(f"{hours}h")
                if minutes:
                    parts.append(f"{minutes}m")
                if secs and not hours and not days:
                    parts.append(f"{secs}s")
                time_str = f"**{''.join(parts)}**"
            try:
                msg = await embeds.cooldown(ctx, f"This command is on **cooldown**. Try again in {time_str}")
                if msg:
                    await msg.delete(delay=5)
            except discord.HTTPException:
                pass
        elif isinstance(error, commands.NoPrivateMessage) or isinstance(root, commands.NoPrivateMessage):
            return await safe_warn("This command can only be used in a **server**")
        elif isinstance(error, commands.CheckFailure) or isinstance(root, commands.CheckFailure):
            # Permission checks send their own message. Silent checks (disabled,
            # restricted, blacklisted) would leave a slash command hanging on
            # "did not respond", so acknowledge those privately.
            interaction = ctx.interaction
            if interaction is not None and not interaction.response.is_done():
                try:
                    await interaction.response.send_message(
                        view=embeds.interaction_card("You can't use this command here.", level="warn"), ephemeral=True
                    )
                except SEND_FAILURES:
                    pass
            return
        elif isinstance(error, commands.MissingRequiredArgument) or isinstance(root, commands.MissingRequiredArgument):
            arg_error = root if isinstance(root, commands.MissingRequiredArgument) else error

            # Throttle missing argument error responses
            if not self.bot.cooldown_error_bucket.update(ctx.author):
                return

            return await safe_warn(f"Missing **required** argument: `{arg_error.param.name}`")
        elif isinstance(error, commands.ArgumentParsingError) or isinstance(root, commands.ArgumentParsingError):
            parse_err = root if isinstance(root, commands.ArgumentParsingError) else error
            if isinstance(parse_err, commands.UnexpectedQuoteError):
                return await safe_warn(f"Unexpected quote mark `{parse_err.quote}` in command arguments")
            elif isinstance(parse_err, commands.ExpectedClosingQuoteError):
                return await safe_warn(f"Missing closing quote mark `{parse_err.close_quote}`")
            elif isinstance(parse_err, commands.InvalidEndOfQuotedStringError):
                return await safe_warn(f"Expected space after closing quote, found `{parse_err.char}`")
            return await safe_warn(f"Invalid quote syntax in command arguments: `{parse_err}`")
        elif isinstance(error, commands.BadArgument) or isinstance(root, commands.BadArgument):
            arg_error = root if isinstance(root, commands.BadArgument) else error
            return await safe_warn(f"Invalid argument: {arg_error}")
        elif isinstance(error, commands.TooManyArguments) or isinstance(root, commands.TooManyArguments):
            return await safe_warn("Too many arguments provided")
        elif isinstance(root, discord.app_commands.TransformerError):
            # a slash option Discord filled but we couldn't use, e.g. a member option given someone who left
            if root.type is discord.AppCommandOptionType.user:
                return await safe_warn(
                    f"**{discord.utils.escape_markdown(str(root.value))}** isn't a member of this server"
                )
            return await safe_warn(f"Invalid argument: **{discord.utils.escape_markdown(str(root.value))}**")
        elif isinstance(error, commands.MemberNotFound) or isinstance(root, commands.MemberNotFound):
            not_found = root if isinstance(root, commands.MemberNotFound) else error
            return await safe_warn(f"I was unable to find a **member** with the name: **{not_found.argument}**")
        elif isinstance(error, commands.UserNotFound) or isinstance(root, commands.UserNotFound):
            not_found = root if isinstance(root, commands.UserNotFound) else error
            return await safe_warn(f"I was unable to find a **user** with the name: **{not_found.argument}**")
        elif isinstance(error, commands.RoleNotFound) or isinstance(root, commands.RoleNotFound):
            not_found = root if isinstance(root, commands.RoleNotFound) else error
            return await safe_warn(f"I was unable to find a **role** with the name: **{not_found.argument}**")
        elif isinstance(error, commands.ChannelNotFound) or isinstance(root, commands.ChannelNotFound):
            not_found = root if isinstance(root, commands.ChannelNotFound) else error
            return await safe_warn(f"I was unable to find a **channel** with the name: **{not_found.argument}**")
        elif isinstance(root, discord.NotFound):
            if "Unknown Message" in str(root):
                print(
                    f"[ERROR] Unknown Message error in {ctx.command.qualified_name if ctx.command else 'unknown'}: {root}"
                )
                return
            return await safe_warn("The requested resource was not found")
        elif isinstance(root, discord.Forbidden):
            return await safe_warn(forbidden_message(root, ctx=ctx))
        elif isinstance(root, discord.DiscordServerError):
            print(f"[ERROR] Discord server error in {ctx.command.qualified_name if ctx.command else 'unknown'}: {root}")
            return await safe_warn("Discord is experiencing server issues. Please try again in a moment.")
        elif isinstance(root, discord.HTTPException):
            cmd_name = ctx.command.qualified_name if ctx.command else "unknown"

            if root.status == 404:
                print(f"[ERROR] 404 error in {cmd_name}: {root}")
                return
            elif root.status == 400:
                error_text = str(root).lower()
                print(f"[ERROR] Discord API error (400) in {cmd_name}: {root}")

                if cmd_name in ["embed create", "createembed", "ce"] or cmd_name.startswith("ticket panel"):
                    if "not a well formed url" in error_text:
                        return await safe_warn(
                            "Invalid URL detected in your embed. Please check all image and media URLs are valid"
                        )
                    elif "invalid emoji" in error_text:
                        return await safe_warn("Invalid emoji detected. Please use valid Discord emojis")
                    elif "invalid form body" in error_text and "color" in error_text:
                        return await safe_warn("Invalid embed color. Please use a valid hex color code")
                    else:
                        return await safe_warn("Invalid embed format. Please check your embed code syntax")
                else:
                    return await safe_warn("Invalid request. Please check your input and try again")
            elif root.status == 500:
                print(f"[ERROR] Discord server error (500) in {cmd_name}: {root}")
                return await safe_warn("Discord is experiencing server issues. Please try again in a moment.")
            elif root.status in (502, 503):
                print(f"[ERROR] Discord service error ({root.status}) in {cmd_name}: {root}")
                return await safe_warn("Discord services are temporarily unavailable. Please try again later.")
            elif root.status == 429:
                print(f"[ERROR] Rate limited in {cmd_name}: {root}")
                return await safe_warn("We're being rate limited by Discord. Please wait a moment and try again.")
            else:
                print(f"[ERROR] Discord API error ({root.status}) in {cmd_name}: {root}")
                return await safe_warn(f"Discord API error ({root.status}). Please try again.")
        elif isinstance(root, (aiohttp.ClientResponseError, aiohttp.WSServerHandshakeError)) and root.status in (
            502,
            503,
            504,
        ):
            cmd_name = ctx.command.qualified_name if ctx.command else "unknown"
            print(f"[ERROR] Service unavailable ({root.status}) in {cmd_name}: {root}")
            return await safe_warn("This service is currently unavailable. Please try again later.")
        elif isinstance(root, TRANSIENT_NETWORK):
            cmd_name = ctx.command.qualified_name if ctx.command else "unknown"
            print(f"[ERROR] Network connection dropped in {cmd_name}: {root!r}")
            return await safe_warn("The connection dropped. Please try again.")
        else:
            return await report_unexpected(root if root is not error else error)


async def setup(bot: commands.Bot):
    await bot.add_cog(ErrorHandler(bot))
