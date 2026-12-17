import logging
import re
import time
from datetime import datetime, timedelta

import discord
import embeds.embed as embeds
from handlers.parser import parse_duration
from utils.constants import emote
from utils.embed_vars import apply_variable_map

log = logging.getLogger("bloob.moderation")

MODLOG_AUTHOR = "Moderation Entry"

# Heading icon of each case card.
ACTION_EMOJI = {
    "warn": emote.warn,
    "clearwarns": emote.warn,
    "mute": "\N{SPEAKER WITH CANCELLATION STROKE}",
    "unmute": "\N{SPEAKER}",
    "imute": "\N{FRAME WITH PICTURE}\ufe0f",
    "iunmute": "\N{FRAME WITH PICTURE}\ufe0f",
    "rmute": "\N{SPEAKER WITH CANCELLATION STROKE}",
    "runmute": "\N{SPEAKER}",
    "timeout": "\N{STOPWATCH}\ufe0f",
    "untimeout": "\N{STOPWATCH}\ufe0f",
    "jail": "\N{LOCK}",
    "unjail": "\N{OPEN LOCK}",
    "kick": "\N{ATHLETIC SHOE}",
    "ban": "\N{HAMMER}",
    "hackban": "\N{HAMMER}",
    "hardban": "\N{HAMMER}",
    "unban": "\N{HAMMER}",
    "softban": "\N{HAMMER}",
    "stripstaff": "\N{SHIELD}\ufe0f",
}
# Shown as "Duration: Indefinite" when they're given without a duration.
INDEFINITE_ACTIONS = {"jail", "mute", "imute", "rmute"}
CASE_ID_RE = re.compile(r"Case #(?:ID )?(\d+)")

ACTION_DISPLAY = {
    "warn": "Warned",
    "clearwarns": "Warnings Cleared",
    "mute": "Muted",
    "unmute": "Unmuted",
    "imute": "Image Muted",
    "iunmute": "Image Unmuted",
    "rmute": "Reaction Muted",
    "runmute": "Reaction Unmuted",
    "timeout": "Timed Out",
    "untimeout": "Timeout Removed",
    "jail": "Jailed",
    "unjail": "Unjailed",
    "kick": "Kicked",
    "ban": "Banned",
    "hackban": "Hackbanned",
    "hardban": "Hardbanned",
    "unban": "Unbanned",
    "softban": "Softbanned",
    "stripstaff": "Staff Stripped",
}

DM_ACTION_TEXT = {
    "warn": "warned",
    "mute": "muted",
    "imute": "image muted",
    "rmute": "reaction muted",
    "timeout": "timed out",
    "jail": "jailed",
    "kick": "kicked",
    "ban": "banned",
    "hardban": "hardbanned",
    "softban": "softbanned",
}

# Punishments the dashboard's appeal page takes: bans, timeouts, jails and mutes (never kicks, warns, softbans,
# image or reaction mutes)
APPEALABLE = {"ban", "hardban", "timeout", "jail", "mute"}

# Actions that support custom invoke message / DM templates
INVOKE_ACTIONS = (
    "jail",
    "unjail",
    "kick",
    "ban",
    "softban",
    "hardban",
    "unban",
    "timeout",
    "untimeout",
    "warn",
    "mute",
    "unmute",
    "imute",
    "iunmute",
    "rmute",
    "runmute",
)

MOD_STATS_ACTIONS = (
    "warn",
    "mute",
    "imute",
    "rmute",
    "jail",
    "timeout",
    "kick",
    "ban",
    "hardban",
    "softban",
    "unban",
    "stripstaff",
)


def get_default_dm_template(action: str) -> str | None:
    past = DM_ACTION_TEXT.get(action)
    if not past:
        return None

    preposition = "from" if action == "kick" else "in"
    description = (
        f"You've been {past} by __{{moderator.name}}__ due to **{{reason}}** for a period of **{{duration}}**."
    )
    if action == "softban":
        description += " You can rejoin using {invite_url}."

    return (
        "{embed}"
        "$v{color: {moderator.color}}"
        "$v{author: {user.name} && {user.display_avatar}}"
        "$v{thumbnail: {guild.icon}}"
        f"$v{{title: You're now {past} {preposition} **{{guild.name}}**}}"
        f"$v{{description: {description}}}"
        "$v{footer: Moderator ID: {moderator.id}}"
    )


def human_duration(delta: timedelta) -> str:
    """``2 days``, ``10 minutes``: the largest whole unit, like bleed's case cards."""
    seconds = int(delta.total_seconds())
    for size, word in ((86400, "day"), (3600, "hour"), (60, "minute"), (1, "second")):
        if seconds >= size:
            count = seconds // size
            return f"{count} {word}{'s' if count != 1 else ''}"
    return "0 seconds"


def case_card(
    case_id: int | None,
    action: str,
    moderator: discord.abc.User,
    target: discord.abc.User,
    reason: str | None,
    duration: str | None = None,
) -> discord.ui.LayoutView:
    """bleed's mod log entry: heading, time, user and moderator beside the user's avatar, the reason, and
    Edit Reason / Provide Evidence / User History buttons (answered by ``events/logs.py``)."""
    name = ACTION_DISPLAY.get(action, action.capitalize())
    emoji = ACTION_EMOJI.get(action, "\N{HAMMER}")
    number = f"Case #{case_id} · " if case_id else ""
    lines = [
        f"**User**: {discord.utils.escape_markdown(target.name)} (`{target.id}`)",
        f"**Moderator**: {discord.utils.escape_markdown(moderator.name)} (`{moderator.id}`)",
    ]
    delta = parse_duration(duration) if duration else None
    if delta:
        lines.append(f"**Until**: <t:{int(time.time() + delta.total_seconds())}>")
        lines.append(f"**Duration**: {human_duration(delta)}")
    elif action in INDEFINITE_ACTIONS:
        lines.append("**Duration**: Indefinite")

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(
        discord.ui.Container(
            discord.ui.Section(
                discord.ui.TextDisplay(f"### {emoji} {number}{name}\n-# <t:{int(time.time())}:f>"),
                discord.ui.TextDisplay("\n".join(lines)),
                accessory=discord.ui.Thumbnail(target.display_avatar.url),
            ),
            discord.ui.TextDisplay(f"**Reason**\n>>> {reason or 'No reason provided'}"),
        )
    )
    if case_id:
        row = discord.ui.ActionRow()
        for key, label in (("reason", "Edit Reason"), ("evidence", "Provide Evidence"), ("history", "User History")):
            row.add_item(
                discord.ui.Button(label=label, style=discord.ButtonStyle.secondary, custom_id=f"modlog:{key}:{case_id}")
            )
        view.add_item(row)
    # Not kept in discord.py's view store: the buttons are answered by a listener, after restarts too.
    view.stop()
    return view


def _moderator_color(moderator: discord.Member | discord.User) -> str:
    color_value = getattr(moderator, "color", None)
    if color_value is not None and getattr(color_value, "value", 0):
        return f"#{color_value.value:06x}"
    return "#2f3136"


# The jail and mute roles: the one picked on the dashboard (guilds.jail_role / mute_role), else the role named
# "jailed" / "muted" as before. Image and reaction mute roles are always found by name.
PICKED_ROLES = {"jailed": "jail_role", "muted": "mute_role"}


class ModerationService:
    def __init__(self, bot):
        self.bot = bot

    async def role(self, guild: discord.Guild, name: str) -> discord.Role | None:
        column = PICKED_ROLES.get(name)
        if column:
            data = await self.bot.guildsdb.get(str(guild.id)) or {}
            picked = data.get(column)
            if picked and (role := guild.get_role(int(picked))):
                return role
        return discord.utils.get(guild.roles, name=name)

    def format_action(self, action: str) -> str:
        return ACTION_DISPLAY.get(action, action.capitalize())

    def format_case_header(self, case_id: int, action: str) -> str:
        return f"**Case #{case_id} | {self.format_action(action)}**"

    def count_mod_stats(self, cases: list, days: int = None) -> dict:
        counts = {a: 0 for a in MOD_STATS_ACTIONS}
        cutoff = None
        if days:
            cutoff = datetime.utcnow() - timedelta(days=days)

        for case in cases:
            action = case["action"]
            if action not in counts:
                continue
            if cutoff:
                try:
                    ts = case["created_at"]
                    if hasattr(ts, "timestamp"):
                        if ts.replace(tzinfo=None) < cutoff:
                            continue
                    else:
                        ts = datetime.fromisoformat(str(ts))
                        if ts < cutoff:
                            continue
                except Exception:
                    continue
            counts[action] += 1

        return counts

    def mark_audit_handled(self, guild_id: int, target_id: int, action: str):
        audit_cog = self.bot.get_cog("AuditLogEvents")
        if audit_cog:
            audit_cog.mark_handled(guild_id, target_id, action)

    def unmark_audit_handled(self, guild_id: int, target_id: int, action: str):
        audit_cog = self.bot.get_cog("AuditLogEvents")
        if audit_cog:
            audit_cog.unmark_handled(guild_id, target_id, action)

    def is_modlog_embed(self, embed: discord.Embed) -> bool:
        if embed.author and embed.author.name == MODLOG_AUTHOR:
            return True
        return "Case #" in f"{embed.title or ''} {embed.description or ''}"

    def parse_case_id_from_embed(self, embed: discord.Embed) -> int | None:
        for part in (embed.title, embed.description):
            if not part:
                continue
            match = CASE_ID_RE.search(part)
            if match:
                return int(match.group(1))
        return None

    def update_reason_in_embed(self, embed: discord.Embed, reason: str) -> discord.Embed:
        embed = embed.copy()
        if embed.description:
            lines = embed.description.split("\n")
            updated = False
            for i, line in enumerate(lines):
                if line.startswith("**Reason:**"):
                    lines[i] = f"**Reason:** {reason}"
                    updated = True
                    break
            if not updated:
                lines.append(f"**Reason:** {reason}")
            embed.description = "\n".join(lines)
        for i, field in enumerate(embed.fields):
            if field.name == "Reason":
                embed.set_field_at(i, name="Reason", value=reason, inline=False)
                break
        return embed

    def case_card_texts(self, message: discord.Message) -> list[discord.ui.TextDisplay]:
        """The TextDisplays of a CV2 message, empty when it has none."""
        if not getattr(message.flags, "components_v2", False):
            return []
        view = discord.ui.LayoutView.from_message(message)
        return [item for item in view.walk_children() if isinstance(item, discord.ui.TextDisplay)]

    def is_case_card(self, message: discord.Message) -> bool:
        return self.parse_case_id_from_card(message) is not None

    def parse_case_id_from_card(self, message: discord.Message) -> int | None:
        for item in self.case_card_texts(message):
            match = CASE_ID_RE.search(item.content or "")
            if match:
                return int(match.group(1))
        return None

    def update_reason_in_card(self, message: discord.Message, reason: str) -> discord.ui.LayoutView:
        view = discord.ui.LayoutView.from_message(message)
        texts = [i for i in view.walk_children() if isinstance(i, discord.ui.TextDisplay)]
        for item in texts:
            lines = (item.content or "").split("\n")
            for i, line in enumerate(lines):
                if line.startswith("**Reason:**"):
                    lines[i] = f"**Reason:** {reason}"
                    item.content = "\n".join(lines)
                    return view
        for item in texts:
            if CASE_ID_RE.search(item.content or ""):
                item.content = f"{item.content}\n**Reason:** {reason}"
                break
        return view

    def apply_invoke_variables(
        self,
        content: str,
        guild: discord.Guild,
        user: discord.Member | discord.User,
        moderator: discord.Member | discord.User = None,
        reason: str = None,
        duration: str = None,
        channel: discord.abc.Messageable = None,
        action: str = None,
        invite_url: str = None,
    ) -> str:
        variables = self.bot.embedparser.build_variables(guild, user, channel)
        variables["{reason}"] = reason or "No reason provided"
        variables["{duration}"] = duration or "N/A"
        variables["{invite_url}"] = invite_url or "N/A"
        if action:
            variables["{action}"] = self.format_action(action)
        if moderator:
            tag = moderator.discriminator if getattr(moderator, "discriminator", "0") != "0" else "0"
            variables.update(
                {
                    "{moderator}": moderator.name,
                    "{moderator.id}": str(moderator.id),
                    "{moderator.name}": moderator.name,
                    "{moderator.tag}": tag,
                    "{moderator.avatar}": str(moderator.display_avatar.url),
                    "{moderator.bot}": "True" if moderator.bot else "False",
                    "{moderator.color}": _moderator_color(moderator),
                    "{moderator.mention}": moderator.mention,
                    "{moderator.display_name}": getattr(moderator, "display_name", moderator.name),
                    "{moderator.created_at}": moderator.created_at.strftime("%Y-%m-%d %H:%M:%S UTC"),
                }
            )
        else:
            variables.update(
                {
                    "{moderator}": "N/A",
                    "{moderator.id}": "N/A",
                    "{moderator.name}": "N/A",
                    "{moderator.tag}": "0",
                    "{moderator.avatar}": "N/A",
                    "{moderator.bot}": "False",
                    "{moderator.color}": "#2f3136",
                    "{moderator.mention}": "N/A",
                    "{moderator.display_name}": "N/A",
                    "{moderator.created_at}": "N/A",
                }
            )
        return apply_variable_map(content, variables)

    async def create_punishment_invite(self, guild: discord.Guild) -> str | None:
        """Create a single-use invite for softban rejoin DMs."""
        if guild.vanity_url_code:
            return f"https://discord.gg/{guild.vanity_url_code}"

        candidates = []
        if guild.system_channel:
            candidates.append(guild.system_channel)
        candidates.extend(guild.text_channels)

        seen = set()
        for channel in candidates:
            if not channel or channel.id in seen:
                continue
            seen.add(channel.id)
            perms = channel.permissions_for(guild.me)
            if not perms.create_instant_invite:
                continue
            try:
                invite = await channel.create_invite(
                    max_age=604800,
                    max_uses=1,
                    unique=True,
                    reason="Softban rejoin invite",
                )
                return invite.url
            except (discord.Forbidden, discord.HTTPException):
                continue
        return None

    async def send_invoke_content(
        self,
        destination: discord.abc.Messageable,
        content: str,
        guild: discord.Guild,
        user: discord.Member | discord.User,
        moderator: discord.Member | discord.User = None,
        reason: str = None,
        duration: str = None,
        action: str = None,
        invite_url: str = None,
    ):
        """Send plain text / embed / container invoke content to a channel or DM."""
        # Prefer a guild text/thread channel for {channel.*} vars; never pass DMChannel
        # (DMChannel has no .name and crashes embedparser.build_variables).
        channel = getattr(destination, "channel", destination)  # a Context sends to its channel
        var_channel = channel if isinstance(channel, (discord.TextChannel, discord.Thread)) else None
        processed = self.apply_invoke_variables(
            content, guild, user, moderator, reason, duration, var_channel, action, invite_url
        )

        class FakeCtx:
            def __init__(self, g, author, ch):
                self.guild = g
                self.author = author
                self.channel = ch

        fake_ctx = FakeCtx(guild, user, var_channel)
        allowed = discord.AllowedMentions(everyone=False, roles=False, users=True)

        try:
            if processed.startswith("{embed}") or processed.startswith("{container}"):
                result = self.bot.embedparser.parse(processed, fake_ctx, allow_mention_flag=False)
                if processed.startswith("{container}"):
                    view, _, _, _ = result
                    return await destination.send(view=view, allowed_mentions=allowed)
                embed, view, text, _ = result
                return await destination.send(content=text, embed=embed, view=view, allowed_mentions=allowed)
            return await destination.send(processed, allowed_mentions=allowed)
        except (discord.Forbidden, discord.HTTPException):
            return None

    async def send_response(
        self,
        ctx,
        action: str,
        target: discord.Member | discord.User,
        reason: str = None,
        duration: str = None,
        default: str = None,
        message: discord.Message = None,
    ):
        """Send a custom invoke channel message, or the default success response."""
        custom = await self.bot.guildsdb.get_invoke(str(ctx.guild.id), action, "message")
        if custom:
            if message:
                try:
                    await message.delete()
                except (discord.Forbidden, discord.HTTPException):
                    pass
            # ctx.send answers a slash invocation; ctx.channel.send would leave it unanswered.
            await self.send_invoke_content(ctx, custom, ctx.guild, target, ctx.author, reason, duration, action)
            return

        await embeds.success(ctx, default, message=message)

    async def get_jail_channel(self, guild: discord.Guild) -> discord.TextChannel | None:
        channel = discord.utils.get(guild.text_channels, name="jailed")
        if channel:
            return channel
        result = await self.bot.find.textchannel(guild, "jailed")
        if result.found and isinstance(result.result, discord.TextChannel):
            return result.result
        return None

    async def notify_jail_channel(
        self,
        guild: discord.Guild,
        member: discord.Member,
        moderator: discord.Member,
        reason: str = None,
        duration: str = None,
    ):
        channel = await self.get_jail_channel(guild)
        if not channel:
            log.warning("Jail channel not found in guild %s", guild.id)
            return

        if not channel.permissions_for(guild.me).send_messages:
            log.warning(
                "Missing send_messages in #%s (%s) for jail notification",
                channel.name,
                guild.id,
            )
            return

        reason_text = reason or "No reason provided"
        lines = [
            f"{member.mention}, you have been **jailed** by {moderator.mention}.",
            f"**Reason:** {reason_text}",
        ]

        if duration:
            delta = parse_duration(duration)
            if delta:
                expires_at = datetime.utcnow() + delta
                unix_ts = int(expires_at.timestamp())
                lines.append(f"**Duration:** {duration} (until <t:{unix_ts}:f>)")

        try:
            await channel.send(
                "\n".join(lines),
                allowed_mentions=discord.AllowedMentions(users=True),
            )
        except discord.Forbidden:
            log.warning(
                "Forbidden sending jail notification in #%s (%s)",
                channel.name,
                guild.id,
            )
        except discord.HTTPException as exc:
            log.warning(
                "Failed to send jail notification in guild %s: %s",
                guild.id,
                exc,
            )

    async def log_action(
        self,
        guild: discord.Guild,
        action: str,
        moderator: discord.Member | discord.User,
        target: discord.Member | discord.User,
        reason: str = None,
        duration: str = None,
        case_id: int = None,
    ):
        """Post the case card (bleed's mod log) to every log group with this mod action on."""
        from services import logs

        view = case_card(case_id, action, moderator, target, reason, duration)
        sent = await logs.emit(self.bot, guild, f"mod_{action}", view)
        if sent and case_id and case_id > 0:
            # Where the card went, so /case proof can add to it or take from it later.
            entries = [[message.channel.id, message.id] for message in sent]
            await self.bot.guildsdb.set_case_entries(str(guild.id), case_id, entries)

    async def dm_user(
        self,
        user: discord.Member | discord.User,
        guild: discord.Guild,
        action: str,
        moderator: discord.Member,
        reason: str = None,
        duration: str = None,
        invite_url: str = None,
    ):
        custom = await self.bot.guildsdb.get_invoke(str(guild.id), action, "dm")
        template = custom or get_default_dm_template(action)
        if not template:
            return
        if appeal := await self.appeal_url(guild, action):
            # a link button under an embed or container, else the link on its own line
            if template.startswith(("{embed}", "{container}")):
                template += f"$v{{button: {appeal} && Appeal}}"
            else:
                template += f"\nAppeal: {appeal}"

        try:
            dm = user.dm_channel or await user.create_dm()
        except (discord.Forbidden, discord.HTTPException):
            return

        try:
            await self.send_invoke_content(dm, template, guild, user, moderator, reason, duration, action, invite_url)
        except Exception as exc:
            log.warning(
                "Failed to DM user %s for %s in guild %s: %s",
                user.id,
                action,
                guild.id,
                exc,
            )

    async def appeal_url(self, guild: discord.Guild, action: str) -> str | None:
        """The server's bloob.lol appeal page, when it has one, appeals are on and this punishment can be appealed."""
        if action not in APPEALABLE:
            return None
        data = await self.bot.guildsdb.get(str(guild.id)) or {}
        if data.get("appeals_enabled") is False:
            return None
        try:
            slug = await self.bot.pg.fetchval("SELECT slug FROM guild_appeal_pages WHERE guild_id = $1", guild.id)
        except Exception:
            return None
        return f"https://bloob.lol/appeal/{slug}" if slug else None

    async def add_case(
        self, guild_id: str, action: str, moderator_id: str, target_id: str, reason: str = None, duration: str = None
    ) -> int:
        case_id = await self.bot.guildsdb.add_case(guild_id, action, target_id, moderator_id, reason)
        return case_id or 0

    async def add_case_and_log(
        self,
        guild: discord.Guild,
        action: str,
        moderator: discord.Member | discord.User,
        target: discord.Member | discord.User,
        reason: str = None,
        duration: str = None,
    ):
        case_id = await self.add_case(str(guild.id), action, str(moderator.id), str(target.id), reason, duration)
        await self.log_action(guild, action, moderator, target, reason, duration, case_id)
