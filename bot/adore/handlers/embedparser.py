import asyncio
import hashlib
import logging
import re
import secrets
from datetime import datetime, timedelta

import discord
import pytz
from discord.ext import commands
from handlers.finder import webhook_thread_kwargs
from utils.embed_vars import (
    apply_variable_map,
    format_user_badges,
    get_join_position,
    get_user_nick,
    resolve_embed_user,
)
from utils.setup import color

log = logging.getLogger("bloob.embedparser")

# `$v` and `&&` split a code; written `\$v` and `\&&` they are kept as text, which is how a
# private reply's own code sits inside a button.
_SPLIT_V = re.compile(r"(?<!\\)\$v")
_SPLIT_AND = re.compile(r"(?<!\\)&&")


def split_parts(content: str) -> list[str]:
    """A code's `$v{...}` parts, each without its own outer braces."""
    parts = []
    for raw in _SPLIT_V.split(content):
        part = raw.strip()
        if part.startswith("{"):
            part = part[1:]
        if part.endswith("}"):
            part = part[:-1]
        part = part.strip()
        if part:
            parts.append(part.replace("\\$v", "$v"))
    return parts


class EmbedCodeError(ValueError):
    """A code that can't be sent, with the reason in words for the person who wrote it."""


try:
    from utils.constants import LIMIT_REPLY, REPLY_PREFIX, reply_options
except ImportError:
    REPLY_PREFIX = "bloob:reply:"
    LIMIT_REPLY = 100 - len(REPLY_PREFIX)

    def reply_options(text: str | None) -> list[str]:
        return [part.strip() for part in (text or "").split(",") if part.strip()]


class EmbedParser:
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def replacevariables(self, content: str, ctx: commands.Context) -> str:
        guild = ctx.guild
        user = resolve_embed_user(guild, ctx.author)
        channel = ctx.channel
        variables = self.build_variables(guild, user, channel)
        return apply_variable_map(content, variables)

    def build_variables(self, guild=None, user=None, channel=None) -> dict:
        pst = pytz.timezone("America/Los_Angeles")
        utc = pytz.UTC
        nowpst = datetime.now(pst)
        nowutc = datetime.now(utc)

        variables = {}

        if guild:
            variables.update(
                {
                    "{guild.name}": guild.name,
                    "{guild.id}": str(guild.id),
                    "{guild.count}": str(guild.member_count),
                    "{guild.shard}": str(guild.shard_id) if guild.shard_id else "1",
                    "{guild.owner_id}": str(guild.owner_id),
                    "{guild.created_at}": guild.created_at.strftime("%Y-%m-%d %H:%M:%S UTC"),
                    "{guild.created_at_timestamp}": str(int(guild.created_at.timestamp())),
                    "{guild.emoji_count}": str(len(guild.emojis)),
                    "{guild.role_count}": str(len(guild.roles)),
                    "{guild.boost_count}": str(guild.premium_subscription_count or 0),
                    "{guild.boost_tier}": f"{guild.premium_tier}" if guild.premium_tier else "N/A",
                    "{guild.preferred_locale}": str(guild.preferred_locale),
                    "{guild.key_features}": ", ".join(guild.features) if guild.features else "N/A",
                    "{guild.icon}": str(guild.icon.url) if guild.icon else "N/A",
                    "{guild.banner}": str(guild.banner.url) if guild.banner else "N/A",
                    "{guild.splash}": str(guild.splash.url) if guild.splash else "N/A",
                    "{guild.discovery}": str(guild.discovery_splash.url) if guild.discovery_splash else "N/A",
                    "{guild.max_presences}": str(guild.max_presences or 25000),
                    "{guild.max_members}": str(guild.max_members or 500000),
                    "{guild.max_video_channel_users}": str(guild.max_video_channel_users or 25),
                    "{guild.afk_timeout}": str(guild.afk_timeout),
                    "{guild.afk_channel}": guild.afk_channel.name if guild.afk_channel else "N/A",
                    "{guild.channels}": ", ".join([c.name for c in guild.channels[:20]]) or "N/A",
                    "{guild.channels_count}": str(len(guild.channels)),
                    "{guild.text_channels}": ", ".join([c.name for c in guild.text_channels[:20]]) or "N/A",
                    "{guild.text_channels_count}": str(len(guild.text_channels)),
                    "{guild.voice_channels}": ", ".join([c.name for c in guild.voice_channels[:20]]) or "N/A",
                    "{guild.voice_channels_count}": str(len(guild.voice_channels)),
                    "{guild.category_channels}": ", ".join([c.name for c in guild.categories[:20]]) or "N/A",
                    "{guild.category_channels_count}": str(len(guild.categories)),
                    "{guild.vanity}": guild.vanity_url_code or "N/A",
                    "{guild.membercount}": str(guild.member_count),
                }
            )

        if user:
            roles = [r for r in user.roles if r.name != "@everyone"] if hasattr(user, "roles") else []
            join_position, join_position_suffix = (
                get_join_position(user) if isinstance(user, discord.Member) else ("N/A", "N/A")
            )

            variables.update(
                {
                    "{user}": f"{user.name}#{user.discriminator}" if user.discriminator != "0" else user.name,
                    "{user.id}": str(user.id),
                    "{user.mention}": user.mention,
                    "{user.name}": user.name,
                    "{user.tag}": user.discriminator if user.discriminator != "0" else "0",
                    "{user.avatar}": str(user.avatar.url) if user.avatar else str(user.default_avatar.url),
                    "{user.guild_avatar}": str(user.guild_avatar.url)
                    if hasattr(user, "guild_avatar") and user.guild_avatar
                    else "N/A",
                    "{user.display_avatar}": str(user.display_avatar.url),
                    "{user.joined_at}": user.joined_at.strftime("%Y-%m-%d %H:%M:%S UTC")
                    if hasattr(user, "joined_at") and user.joined_at
                    else "N/A",
                    "{user.joined_at_timestamp}": str(int(user.joined_at.timestamp()))
                    if hasattr(user, "joined_at") and user.joined_at
                    else "N/A",
                    "{user.created_at}": user.created_at.strftime("%Y-%m-%d %H:%M:%S UTC"),
                    "{user.created_at_timestamp}": str(int(user.created_at.timestamp())),
                    "{user.display_name}": user.display_name,
                    "{user.nick}": get_user_nick(user),
                    "{user.nickname}": get_user_nick(user),
                    "{user.boost}": "Yes" if hasattr(user, "premium_since") and user.premium_since else "No",
                    "{user.boost_since}": user.premium_since.strftime("%Y-%m-%d %H:%M:%S UTC")
                    if hasattr(user, "premium_since") and user.premium_since
                    else "N/A",
                    "{user.boost_since_timestamp}": str(int(user.premium_since.timestamp()))
                    if hasattr(user, "premium_since") and user.premium_since
                    else "N/A",
                    "{user.boost_count}": "1" if hasattr(user, "premium_since") and user.premium_since else "0",
                    "{boost.count}": "1" if hasattr(user, "premium_since") and user.premium_since else "0",
                    "{user.color}": f"#{user.color.value:06x}" if hasattr(user, "color") else "#000000",
                    "{user.top_role}": user.top_role.name
                    if hasattr(user, "top_role") and user.top_role.name != "@everyone"
                    else "N/A",
                    "{user.role_list}": " ".join([r.mention for r in roles[:20]]) if roles else "N/A",
                    "{user.role_text_list}": ", ".join([r.name for r in roles[:20]]) if roles else "N/A",
                    "{user.bot}": "Yes" if user.bot else "No",
                    "{user.badges_icons}": format_user_badges(user, icons=True),
                    "{user.badges}": format_user_badges(user, icons=False),
                    "{user.join_position}": join_position,
                    "{user.join_position_suffix}": join_position_suffix,
                }
            )

        if channel:
            # DMChannel / GroupChannel lack .name and category - use getattr
            category = getattr(channel, "category", None)
            category_id = getattr(channel, "category_id", None)
            channel_name = getattr(channel, "name", None)
            if channel_name is None:
                channel_name = "DM" if isinstance(channel, discord.DMChannel) else "Unknown"
            variables.update(
                {
                    "{channel.name}": channel_name,
                    "{channel.id}": str(channel.id),
                    "{channel.mention}": getattr(channel, "mention", f"<#{channel.id}>"),
                    "{channel.topic}": getattr(channel, "topic", None) or "N/A",
                    "{channel.type}": str(getattr(channel, "type", "unknown")),
                    "{channel.category_id}": str(category_id) if category_id else "N/A",
                    "{channel.category_name}": category.name if category else "N/A",
                    "{channel.position}": str(getattr(channel, "position", "N/A")),
                    "{channel.slowmode_delay}": str(getattr(channel, "slowmode_delay", 0)),
                }
            )

        variables.update(
            {
                "{date.now}": nowpst.strftime("%Y-%m-%d"),
                "{date.utc_timestamp}": str(int(nowutc.timestamp())),
                "{date.now_proper}": nowpst.strftime("%B %d, %Y"),
                "{date.now_short}": nowpst.strftime("%b %d, %Y"),
                "{date.now_shorter}": nowpst.strftime("%m/%d/%y"),
                "{time.now}": nowpst.strftime("%I:%M %p"),
                "{time.now_military}": nowpst.strftime("%H:%M"),
                "{date.utc_now}": nowutc.strftime("%Y-%m-%d"),
                "{date.utc_now_proper}": nowutc.strftime("%B %d, %Y"),
                "{date.utc_now_short}": nowutc.strftime("%b %d, %Y"),
                "{date.utc_now_shorter}": nowutc.strftime("%m/%d/%y"),
                "{time.utc_now}": nowutc.strftime("%I:%M %p"),
                "{time.utc_now_military}": nowutc.strftime("%H:%M"),
            }
        )

        return variables

    def _var(self, text: str, ctx: commands.Context = None) -> str:
        if not text:
            return text
        text = text.replace("\\&&", "&&")
        if not ctx:
            return text
        return self.replacevariables(text, ctx)

    @staticmethod
    def _args(text: str) -> list[str]:
        """`a && b && c`, where a backslash before `&&` keeps it as text (a private reply's own code)."""
        return [a.strip().replace("\\&&", "&&") for a in _SPLIT_AND.split(text)]

    def parsecolor(self, colorstr: str) -> int:
        colorstr = colorstr.strip()
        if colorstr.startswith("#"):
            try:
                return int(colorstr[1:], 16)
            except ValueError:
                return color.default
        if re.fullmatch(r"[0-9a-fA-F]{6}", colorstr):
            try:
                return int(colorstr, 16)
            except ValueError:
                return color.default
        return color.default

    def _resolve_button_emoji(self, emoji_str: str | None):
        if not emoji_str:
            return None

        emoji_str = emoji_str.strip()
        # Placeholder used in templates for "no emoji" (e.g. && /e && enabled)
        if emoji_str.lower() in {"/e", "e", "none", "null", "n/a", "-"}:
            return None

        try:
            partial = discord.PartialEmoji.from_str(emoji_str)
            if partial.id is not None:
                return partial
            if partial.name and any(ord(ch) > 127 for ch in partial.name):
                return partial.name
        except ValueError:
            pass

        # If it was formatted as a custom emoji tag `<...>` but didn't parse a valid ID, it's invalid.
        if emoji_str.startswith("<"):
            return None

        # ASCII-only leftovers are not valid Discord emojis
        if emoji_str.isascii():
            return None

        return emoji_str or None

    # Style keyword -> ButtonStyle, shared by button: parts and section accessories
    BUTTON_STYLES = {
        "primary": discord.ButtonStyle.primary,
        "secondary": discord.ButtonStyle.secondary,
        "success": discord.ButtonStyle.success,
        "danger": discord.ButtonStyle.danger,
        "gray": discord.ButtonStyle.secondary,
        "grey": discord.ButtonStyle.secondary,
        "blue": discord.ButtonStyle.primary,
        "green": discord.ButtonStyle.success,
        "red": discord.ButtonStyle.danger,
    }
    # Reverse map for tocontainer()/parsecomponent()
    BUTTON_STYLE_NAMES = {1: "primary", 2: "secondary", 3: "success", 4: "danger"}

    def _build_button(self, args: list, ctx=None, roles_by: discord.Member | None = None) -> discord.ui.Button | None:
        """
        Build a Button from its `&&` arguments. Shared by `button:` parts (action row) and `section:` accessories.

        - `<url> && <label> && <emoji>`: opens the link.
        - `<style> && <label> && <emoji>`: does nothing (bloob only acknowledges the click).
        - `reply && <text> && <label> && <emoji>`: posts the text as the person who clicked.
        - `private && <text or code> && <label> && <emoji> && <style>`: replies only to them.
        - `role && <role id> && <label> && <emoji> && <style>`: gives the role, the next click takes it back.

        `disabled` after those greys it out.
        """
        args = [a.strip().replace("\\&&", "&&") for a in args if a is not None]

        if not args or not args[0]:
            return None

        kind = args[0].lower()
        if kind == "reply":
            return self._build_reply_button(args[1:], ctx=ctx)
        if kind in ("private", "role"):
            return self._build_answer_button(kind, args[1:], roles_by)

        args = [a for a in args if a.lower() != "enabled"]

        if not args or not args[0]:
            return None

        styleorurl = args[0]
        label = args[1] if len(args) > 1 else ""
        emoji = self._resolve_button_emoji(args[2] if len(args) > 2 else None)
        # Discord needs a label or an emoji; an emoji-only button gets no label.
        if not label:
            label = None if emoji else "​"

        if styleorurl.startswith("http"):
            button = discord.ui.Button(label=label, url=styleorurl, style=discord.ButtonStyle.link)
        else:
            style = self.BUTTON_STYLES.get(styleorurl.lower(), discord.ButtonStyle.secondary)
            # bloob acknowledges these clicks (QuietButton), so Discord doesn't say it failed
            button = discord.ui.Button(label=label, style=style, custom_id=f"bloob:none:{secrets.token_urlsafe(6)}")

        if emoji:
            button.emoji = emoji
        button.disabled = any(a.lower() == "disabled" for a in args[3:])

        return button

    def _build_answer_button(self, kind: str, args: list, roles_by: discord.Member | None) -> discord.ui.Button | None:
        """A `private` reply or a `role` button (see _build_button)."""
        value = args[0] if args else ""
        if not value:
            return None
        label = args[1] if len(args) > 1 else ""
        emoji = self._resolve_button_emoji(args[2] if len(args) > 2 else None)
        style = discord.ButtonStyle.secondary
        disabled = False
        for flag in args[3:]:
            word = flag.lower()
            if word == "disabled":
                disabled = True
            elif word in self.BUTTON_STYLES:
                style = self.BUTTON_STYLES[word]

        if kind == "private":
            template_id = "p" + hashlib.sha256(value.encode()).hexdigest()[:12]
            if getattr(self.bot, "guildsdb", None):
                try:
                    asyncio.get_running_loop().create_task(self.bot.guildsdb.save_reply_template(template_id, [value]))
                except RuntimeError:
                    pass
            custom_id = f"bloob:private:{template_id}"
        else:
            # Only codes written by someone who may hand the role out (`/embed create`) make role buttons.
            if roles_by is None:
                # anywhere but /embed create (welcome messages, autoresponders...) they're left out
                return None
            found = re.fullmatch(r"<@&(\d{15,22})>|(\d{15,22})", value)
            if not found:
                raise EmbedCodeError("A role button needs a role ID or mention")
            role = roles_by.guild.get_role(int(found[1] or found[2]))
            if role is None or not self.can_hand_out(roles_by, role):
                raise EmbedCodeError(f"You or bloob can't give {role.mention if role else 'that role'}")
            custom_id = f"bloob:role:{role.id}"

        if not label and not emoji:
            label = "​"
        return discord.ui.Button(label=label or None, style=style, custom_id=custom_id, emoji=emoji, disabled=disabled)

    @staticmethod
    def can_hand_out(member: discord.Member, role: discord.Role) -> bool:
        """Whether a role button may give `role`: below bloob's highest role, and below theirs with Manage Roles."""
        guild = member.guild
        me = guild.me
        if role.is_default() or role.managed or me is None:
            return False
        if not me.guild_permissions.manage_roles or role >= me.top_role:
            return False
        if member.id == guild.owner_id:
            return True
        return member.guild_permissions.manage_roles and role < member.top_role

    def _build_reply_button(self, args: list, ctx=None) -> discord.ui.Button | None:
        raw_text = args[0] if args else ""
        options = reply_options(raw_text)
        if not options:
            return None

        template_id = hashlib.sha256(",".join(options).encode()).hexdigest()[:10]

        if getattr(self.bot, "guildsdb", None):
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self.bot.guildsdb.save_reply_template(template_id, options))
            except RuntimeError:
                pass

        label = args[1].strip() if len(args) > 1 else ""
        emoji = self._resolve_button_emoji(args[2] if len(args) > 2 else None)
        if not label and not emoji:
            label = "reply"

        return discord.ui.Button(
            label=label or None,
            style=discord.ButtonStyle.secondary,
            custom_id=f"{REPLY_PREFIX}t:{template_id}",
            emoji=emoji,
        )

    # Discord fits at most 5 buttons in one action row.
    ROW_LIMIT = 5

    def parsebuttons(self, parts: list, ctx=None, roles_by: discord.Member | None = None) -> list[list]:
        """
        Group `button:` parts into action rows.

        A `{row}` part starts a new row, and a row that already holds 5 buttons
        wraps onto the next one. Empty rows are dropped.
        """
        rows: list[list] = [[]]

        for part in parts:
            if part == "row":
                rows.append([])
                continue
            if not part.startswith("button:"):
                continue

            button = self._build_button(_SPLIT_AND.split(part[7:].strip()), ctx=ctx, roles_by=roles_by)
            if not button:
                continue
            if len(rows[-1]) >= self.ROW_LIMIT:
                rows.append([])
            rows[-1].append(button)

        return [row for row in rows if row]

    def parse(self, content: str, ctx: commands.Context = None, allow_mention_flag: bool = False):
        content = content.strip()

        # Check for --mention flag (only works if allow_mention_flag is True)
        has_mention = False
        if allow_mention_flag and content.endswith("--mention"):
            has_mention = True
            content = content[:-9].strip()

        if ctx:
            content = self.replacevariables(content, ctx)

        if content.startswith("{container}"):
            content = content[11:].strip()
            view, _, message_content = self.parsecontainer(content, ctx)
            return view, None, message_content, has_mention
        elif content.startswith("{embed}"):
            content = content[7:].strip()
            embed, view, message_content = self.parseembed(content, ctx)
            return embed, view, message_content, has_mention
        else:
            embed, view, message_content = self.parseembed(content, ctx)
            return embed, view, message_content, has_mention

    @staticmethod
    def hasembed(embed: discord.Embed) -> bool:
        """Whether an embed has anything Discord would show (an empty one is refused)."""
        return any(
            [
                embed.title,
                embed.description,
                embed.fields,
                embed.author.name if embed.author else None,
                embed.image.url if embed.image else None,
                embed.thumbnail.url if embed.thumbnail else None,
                embed.footer.text if embed.footer else None,
            ]
        )

    @staticmethod
    def _timestamp(value: str) -> datetime | None:
        """`timestamp: <unix seconds or ms, or an ISO time>`."""
        value = value.strip()
        if re.fullmatch(r"\d{9,13}", value):
            number = int(value)
            return datetime.fromtimestamp(number / 1000 if number > 10**11 else number, tz=pytz.UTC)
        try:
            when = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return when if when.tzinfo else when.replace(tzinfo=pytz.UTC)

    def _embedfrom(self, parts: list, ctx: commands.Context = None) -> discord.Embed:
        """One embed from its parts (everything between `$v{embed}` separators)."""
        embed = discord.Embed()

        for part in parts:
            if part.startswith("color:"):
                embed.color = self.parsecolor(self._var(part[6:].strip(), ctx))

            elif part.startswith("author:"):
                args = self._args(part[7:])
                name = self._var(args[0], ctx)
                icon = self._var(args[1], ctx) if len(args) > 1 else None
                url = self._var(args[2], ctx) if len(args) > 2 else None
                # Validate icon URL - Discord rejects non-http(s) URLs
                if icon and not icon.startswith(("http://", "https://")):
                    icon = None
                if url and not url.startswith(("http://", "https://")):
                    url = None
                embed.set_author(name=name, icon_url=icon, url=url)

            elif part.startswith("title:"):
                title = self._var(part[6:].strip(), ctx)
                if not title or title.strip().upper() in {"N/A", "NONE", "-"}:
                    continue
                # Discord embed titles must be 256 characters or fewer
                if len(title) > 256:
                    title = title[:256]
                embed.title = title

            elif part.startswith("url:"):
                url = self._var(part[4:].strip(), ctx)
                if url and url.startswith(("http://", "https://")):
                    embed.url = url

            elif part.startswith("description:"):
                embed.description = self._var(part[12:].strip(), ctx)

            elif part.startswith("thumbnail:"):
                url = self._var(part[10:].strip(), ctx)
                if url and url.startswith(("http://", "https://")):
                    embed.set_thumbnail(url=url)

            elif part.startswith("image:"):
                url = self._var(part[6:].strip(), ctx)
                if url and url.startswith(("http://", "https://")):
                    embed.set_image(url=url)

            elif part.startswith("footer:"):
                args = self._args(part[7:])
                text = self._var(args[0], ctx)
                icon = self._var(args[1], ctx) if len(args) > 1 else None
                # Validate icon URL
                if icon and not icon.startswith(("http://", "https://")):
                    icon = None
                embed.set_footer(text=text, icon_url=icon)

            elif part.startswith("field:"):
                args = self._args(part[6:])
                name = self._var(args[0] if len(args) > 0 else "Field", ctx)
                value = self._var(args[1] if len(args) > 1 else "​", ctx)
                inline_flag = args[2].lower() if len(args) > 2 else ""
                inline = inline_flag in ("true", "inline", "yes", "1")
                # Shorthand: "... inline" at end of value without a third && arg
                if not inline and isinstance(value, str):
                    inline_match = re.search(r"\s+inline\s*$", value, re.IGNORECASE)
                    if inline_match:
                        value = value[: inline_match.start()].rstrip()
                        inline = True
                embed.add_field(name=name, value=value, inline=inline)

            elif part == "timestamp":
                embed.timestamp = datetime.now()

            elif part.startswith("timestamp:"):
                embed.timestamp = self._timestamp(part[10:]) or datetime.now()

        return embed

    @staticmethod
    def _content(parts: list, ctx, var) -> str | None:
        for part in parts:
            if part.startswith("content:") or part.startswith("message:"):
                return var(part[8:].strip(), ctx)
        return None

    def parseembed(self, content: str, ctx: commands.Context = None, roles_by: discord.Member | None = None) -> tuple:
        """The first embed, its buttons and the message text. `build()` has every embed, the poll and the flags."""
        embeds, view, message_content = self.parseembeds(content, ctx, roles_by)
        return embeds[0], view, message_content

    def parseembeds(self, content: str, ctx: commands.Context = None, roles_by: discord.Member | None = None) -> tuple:
        """Every embed (`$v{embed}` starts the next one), the buttons and the message text."""
        parts = split_parts(content)
        groups: list[list] = [[]]
        for part in parts:
            if part == "embed":
                groups.append([])
            else:
                groups[-1].append(part)
        embeds = [self._embedfrom(group, ctx) for group in groups]

        view = discord.ui.View()
        rows = self.parsebuttons(parts, ctx, roles_by)
        for index, row in enumerate(rows):
            for button in row:
                button.row = index
                view.add_item(button)

        return embeds, view if rows else None, self._content(parts, ctx, self._var)

    def _galleryitem(self, raw: str, ctx=None) -> discord.MediaGalleryItem | None:
        """`url | description | spoiler` (both after the link optional)."""
        bits = [b.strip() for b in raw.split("|")]
        url = self._var(bits[0], ctx)
        if not url:
            return None
        spoiler = any(b.lower() == "spoiler" for b in bits[1:])
        description = next((b for b in bits[1:] if b and b.lower() != "spoiler"), None)
        return discord.MediaGalleryItem(media=url, description=description, spoiler=spoiler)

    def parsecontainer(self, content: str, ctx: commands.Context = None, roles_by: discord.Member | None = None):
        """
        A Components V2 message. Everything goes into one container unless the code says otherwise:
        `$v{container}` starts another container, and `$v{/container}` puts what follows outside of one.
        """
        parts = split_parts(content)

        # Don't set default color - only use color if user specifies it
        container: discord.ui.Container | None = discord.ui.Container()
        # what the message holds, in order: containers and items outside them
        items: list = [container]
        content_text = self._content(parts, ctx, self._var)

        def add(item):
            if container is not None:
                container.add_item(item)
            else:
                items.append(item)

        # Buttons stay where they are written: a run of `button:` / `row` parts
        # becomes action rows at that spot in the container.
        pending: list = []

        def flush():
            for row in self.parsebuttons(pending, ctx, roles_by):
                add(discord.ui.ActionRow(*row))
            pending.clear()

        for part in parts:
            # Skip content/message since we handle it at root level
            if part.startswith("content:") or part.startswith("message:"):
                continue

            if part.startswith("button:") or part == "row":
                pending.append(part)
                continue
            if not part.startswith("color:"):
                flush()

            if part == "container":
                container = discord.ui.Container()
                items.append(container)

            elif part == "/container":
                container = None

            elif part.startswith("color:"):
                if container is not None:
                    container.accent_colour = self.parsecolor(self._var(part[6:].strip(), ctx))

            elif part == "spoiler":
                if container is not None:
                    container.spoiler = True

            elif part.startswith("text:"):
                add(discord.ui.TextDisplay(self._var(part[5:].strip(), ctx)))

            elif part == "separator" or part.startswith("separator:"):
                words = {w.lower() for w in self._args(part[10:])} if ":" in part else set()
                spacing = discord.SeparatorSpacing.large if "large" in words else discord.SeparatorSpacing.small
                add(discord.ui.Separator(spacing=spacing, visible="hidden" not in words))

            elif part.startswith("section:"):
                # {section: text && <thumbnail url>}, up to 3 texts before it
                # {section: text && button && <button arguments>}
                args = self._args(part[8:])
                accessory = None
                lower = [a.lower() for a in args]
                if "button" in lower[1:]:
                    at = lower.index("button", 1)
                    texts = args[:at]
                    accessory = self._build_button(
                        [self._var(a, ctx) for a in args[at + 1 :]], ctx=ctx, roles_by=roles_by
                    )
                else:
                    texts = args[:-1] if len(args) > 1 else args
                    thumbnail_url = self._var(args[-1], ctx) if len(args) > 1 else ""
                    if thumbnail_url.startswith(("http://", "https://")):
                        accessory = discord.ui.Thumbnail(thumbnail_url)
                texts = [self._var(t, ctx) for t in texts if t and t.upper() not in {"N/A", "NONE"}][:3] or ["​"]

                if accessory is not None:
                    section = discord.ui.Section(accessory=accessory)
                    for text in texts:
                        section.add_item(discord.ui.TextDisplay(text))
                    add(section)
                else:
                    add(discord.ui.TextDisplay("\n".join(texts)))

            elif part.startswith("image:") or part.startswith("gallery:"):
                raw = part[6:] if part.startswith("image:") else part[8:]
                gallery = [g for g in (self._galleryitem(a, ctx) for a in self._args(raw)) if g]
                if gallery:
                    add(discord.ui.MediaGallery(*gallery[:10]))

        flush()

        view = discord.ui.LayoutView()
        # Add content as root-level TextDisplay (above container, like traditional content)
        if content_text:
            view.add_item(discord.ui.TextDisplay(content_text))
        kept = [i for i in items if not (isinstance(i, discord.ui.Container) and not i.children)]
        for item in kept or items[:1]:
            view.add_item(item)
        return view, None, None

    def build(self, code: str, ctx: commands.Context = None, roles_by: discord.Member | None = None) -> dict:
        """
        Everything a code makes, as keyword arguments for `send()`: `content`, `embeds`, `view`, `poll`,
        `silent` and `suppress_embeds`. Text without `$v` parts is plain text. Raises EmbedCodeError with
        a reason a person can act on.
        """
        code = (code or "").strip()
        if ctx:
            code = self.replacevariables(code, ctx)
        if code.startswith("{container}"):
            body = code[11:].strip()
            view, _, _ = self.parsecontainer(body, ctx, roles_by)
            out: dict = {"view": view}
        elif code.startswith("{embed}") or _SPLIT_V.search(code):
            body = code[7:].strip() if code.startswith("{embed}") else code
            embeds, view, content = self.parseembeds(body, ctx, roles_by)
            out = {}
            if content:
                out["content"] = content
            shown = [e for e in embeds if self.hasembed(e)][:10]
            if shown:
                out["embeds"] = shown
            if view:
                out["view"] = view
            poll = self._poll(split_parts(body), ctx)
            if poll:
                out["poll"] = poll
        else:
            return {"content": code} if code else {}

        parts = split_parts(body)
        if "silent" in parts:
            out["silent"] = True
        if "nopreviews" in parts:
            out["suppress_embeds"] = True
        return out

    def _poll(self, parts: list, ctx=None) -> discord.Poll | None:
        """`poll: question && answer && answer | emoji`, with `poll_hours: 24` and `poll_multi`."""
        found = next((p for p in parts if p.startswith("poll:")), None)
        if not found:
            return None
        args = self._args(found[5:])
        hours = next((p[11:].strip() for p in parts if p.startswith("poll_hours:")), "24")
        hours = int(hours) if hours.isdigit() and 1 <= int(hours) <= 768 else 24
        poll = discord.Poll(
            question=self._var(args[0], ctx)[:300], duration=timedelta(hours=hours), multiple="poll_multi" in parts
        )
        for answer in args[1:11]:
            text, _, emoji = answer.partition("|")
            if text.strip():
                poll.add_answer(
                    text=self._var(text.strip(), ctx)[:55], emoji=self._resolve_button_emoji(emoji.strip()) or None
                )
        if len(poll.answers) < 1:
            return None
        return poll

    def buttonparts(self, components: list) -> list:
        """Collect `$v{button: ...}` parts from raw action row payloads, with `$v{row}` between rows."""
        parts = []

        for component in components or []:
            if component.get("type") != 1:
                continue
            if parts:
                parts.append("$v{row}")
            for child in component.get("components", []):
                if child.get("type") == 2:
                    parts.append(f"$v{{button: {' && '.join(self.buttonargs(child))}}}")

        return parts

    def toembed(self, embed: discord.Embed, content: str = None, components: list = None) -> str:
        """
        Turn an embed back into `{embed}` code.

        Canonical part order, which the builder on bloob.lol mirrors:
        content, color, author, title, description, thumbnail, image, fields,
        footer, timestamp, buttons. Any order still parses - this is just the
        one we emit.
        """
        codeparts = ["{embed}"]

        if content:
            codeparts.append(f"$v{{content: {content}}}")

        if embed.color:
            codeparts.append(f"$v{{color: #{embed.color.value:06x}}}")

        if embed.author and embed.author.name:
            authorparts = [embed.author.name]
            if embed.author.url:
                # The parser reads author as name && icon && url, so a URL
                # without an icon needs a placeholder in the middle slot.
                authorparts.append(embed.author.icon_url or "N/A")
                authorparts.append(embed.author.url)
            elif embed.author.icon_url:
                authorparts.append(embed.author.icon_url)
            codeparts.append(f"$v{{author: {' && '.join(authorparts)}}}")

        if embed.title:
            codeparts.append(f"$v{{title: {embed.title}}}")

        if embed.url:
            codeparts.append(f"$v{{url: {embed.url}}}")

        if embed.description:
            codeparts.append(f"$v{{description: {embed.description}}}")

        if embed.thumbnail:
            codeparts.append(f"$v{{thumbnail: {embed.thumbnail.url}}}")

        if embed.image:
            codeparts.append(f"$v{{image: {embed.image.url}}}")

        for field in embed.fields:
            inline = "true" if field.inline else "false"
            codeparts.append(f"$v{{field: {field.name} && {field.value} && {inline}}}")

        if embed.footer and embed.footer.text:
            footerparts = [embed.footer.text]
            if embed.footer.icon_url:
                footerparts.append(embed.footer.icon_url)
            codeparts.append(f"$v{{footer: {' && '.join(footerparts)}}}")

        if embed.timestamp:
            codeparts.append("$v{timestamp}")

        codeparts.extend(self.buttonparts(components))

        return "".join(codeparts)

    def tocontainer(self, components: list) -> str:
        codeparts = ["{container}"]

        # A root-level TextDisplay sits above the container, which is how
        # parsecontainer() renders the message content.
        for component in components:
            if component.get("type") == 10 and component.get("content"):
                codeparts.append(f"$v{{content: {component['content']}}}")
                break

        for component in components:
            ctype = component.get("type")

            if ctype == 17:
                accentcolor = component.get("accent_color")
                if accentcolor:
                    codeparts.append(f"$v{{color: #{accentcolor:06x}}}")

                previous = None
                for child in component.get("components", []):
                    if child.get("type") == 1 and previous == 1:
                        codeparts.append("$v{row}")
                    codeparts.append(self.parsecomponent(child))
                    previous = child.get("type")

            elif ctype == 1:
                # Action row outside the container - still a button for us
                codeparts.append("$v{row}")
                codeparts.append(self.parsecomponent(component))

        return "".join(codeparts)

    def parsecomponent(self, component: dict) -> str:
        ctype = component.get("type")

        if ctype == 10:
            content = component.get("content", "")
            return f"$v{{text: {content}}}"

        elif ctype == 14:
            spacing = component.get("spacing", 1)
            if spacing == 2:
                return "$v{separator:large}"
            return "$v{separator}"

        elif ctype == 9:
            texts = []
            thumbnail = None
            accessorybutton = None

            accessory = component.get("accessory")
            if accessory:
                if accessory.get("type") == 11:
                    media = accessory.get("media", {})
                    thumbnail = media.get("url")
                elif accessory.get("type") == 2:
                    accessorybutton = accessory

            for child in component.get("components", []):
                if child.get("type") == 10:
                    texts.append(child.get("content", ""))

            text = "\n".join(texts)
            if accessorybutton:
                args = self.buttonargs(accessorybutton)
                return f"$v{{section: {text} && button && {' && '.join(args)}}}"
            if thumbnail:
                return f"$v{{section: {text} && {thumbnail}}}"
            return f"$v{{text: {text}}}"

        elif ctype == 12:
            items = component.get("items", [])
            urls = []
            for item in items:
                media = item.get("media", {})
                url = media.get("url")
                if url:
                    urls.append(url)

            if len(urls) == 1:
                return f"$v{{image: {urls[0]}}}"
            elif urls:
                return f"$v{{gallery: {' && '.join(urls)}}}"
            return ""

        elif ctype == 1:
            buttons = []
            for child in component.get("components", []):
                if child.get("type") == 2:
                    args = self.buttonargs(child)
                    buttons.append(f"$v{{button: {' && '.join(args)}}}")

            return "".join(buttons)

        return ""

    @staticmethod
    def emojitag(emoji: dict | None) -> str:
        """Raw emoji payload -> `<a:name:id>` for custom emojis, the character for unicode ones."""
        if not emoji:
            return ""
        name = emoji.get("name") or ""
        if emoji.get("id"):
            return f"<{'a' if emoji.get('animated') else ''}:{name or 'emoji'}:{emoji['id']}>"
        return name

    def buttonargs(self, button: dict) -> list:
        """Turn a button payload into `<url|style> && <label> && <emoji>` args."""
        label = button.get("label", "")
        url = button.get("url")
        emoji = self.emojitag(button.get("emoji"))

        if url:
            args = [url, label]
        else:
            style = button.get("style", 2)
            args = [self.BUTTON_STYLE_NAMES.get(style, "secondary"), label]

        if emoji:
            args.append(emoji)

        return args

    async def send(
        self,
        channel: discord.TextChannel,
        message: str,
        user: discord.Member | discord.User = None,
        reference: discord.Message = None,
        allow_mention_flag: bool = False,
    ):
        """
        Send a message to a channel with full embed/container/variable support.
        Handles plain text, {embed}, {container}, variables, and --mention flag.

        Args:
            channel: The channel to send to
            message: The message content (can be plain text, {embed}..., or {container}...)
            user: The user for variable replacement (optional, uses bot if not provided)
            reference: Message to reply to (optional)
            allow_mention_flag: Whether to allow mentions (from --mention flag stored in db)
        """
        # Check thread permissions first
        if isinstance(channel, discord.Thread):
            bot_perms = channel.permissions_for(channel.guild.me)
            if not bot_perms.send_messages_in_threads:
                return None
            if message.startswith("{embed}") and not bot_perms.embed_links:
                return None
        else:
            # Regular channel permission check
            bot_perms = channel.permissions_for(channel.guild.me)
            if not bot_perms.send_messages:
                return None
            if message.startswith("{embed}") and not bot_perms.embed_links:
                return None

        # Create fake context for variable replacement
        class FakeCtx:
            def __init__(self, guild, author, ch):
                self.guild = guild
                self.author = author
                self.channel = ch

        fake_ctx = FakeCtx(channel.guild, user or self.bot.user, channel)

        # Check for --mention flag in message or use parameter
        has_mention = allow_mention_flag or message.rstrip().endswith("--mention")
        if message.rstrip().endswith("--mention"):
            message = message.rstrip()[:-9].rstrip()

        # Set allowed mentions based on flag
        allowed = (
            discord.AllowedMentions(everyone=True, roles=True, users=True)
            if has_mention
            else discord.AllowedMentions.none()
        )
        allowed.users = True  # Always allow user mentions

        try:
            # Check if it's an embed or container
            if message.startswith("{embed}") or message.startswith("{container}"):
                result = self.parse(message, fake_ctx, allow_mention_flag=False)

                if message.startswith("{container}"):
                    view, _, content, _ = result
                    # Containers (components v2) cannot have content field
                    return await channel.send(view=view, allowed_mentions=allowed, reference=reference)
                else:
                    embed, view, content, _ = result
                    # A code with only `message:` and buttons builds an empty embed, which Discord refuses.
                    return await channel.send(
                        content=content,
                        embed=embed if self.hasembed(embed) else None,
                        view=view,
                        allowed_mentions=allowed,
                        reference=reference,
                    )
            else:
                # Plain text - use variable replacement
                processed_message = self.replacevariables(message, fake_ctx)
                return await channel.send(processed_message, allowed_mentions=allowed, reference=reference)
        except (discord.Forbidden, discord.HTTPException, Exception):
            return None

    async def send_webhook(
        self,
        webhook: discord.Webhook,
        message: str,
        user: discord.Member | discord.User = None,
        *,
        thread: discord.Thread | None = None,
    ):
        """
        Send a message via webhook with full embed/container/variable support.

        Args:
            webhook: The webhook to send through
            message: The message content (can be plain text, {embed}..., or {container}...)
            user: The user for variable replacement (optional, uses bot if not provided)
        """

        # Create fake context for variable replacement
        class FakeCtx:
            def __init__(self, guild, author, ch):
                self.guild = guild
                self.author = author
                self.channel = ch

        # Get guild from webhook if possible
        guild = getattr(webhook, "guild", None)
        channel = getattr(webhook, "channel", None)
        fake_ctx = FakeCtx(guild, user or self.bot.user, channel)

        # Check for --mention flag
        has_mention = message.rstrip().endswith("--mention")
        if has_mention:
            message = message.rstrip()[:-9].rstrip()

        # Set allowed mentions based on flag
        allowed = (
            discord.AllowedMentions(everyone=True, roles=True, users=True)
            if has_mention
            else discord.AllowedMentions.none()
        )
        allowed.users = True  # Always allow user mentions

        # Webhook settings
        avatar_url = user.display_avatar.url if user else None
        username = "bloob logs"
        send_kwargs = {
            "allowed_mentions": allowed,
            "username": username,
            "avatar_url": avatar_url,
            "wait": True,
        }

        # Build the payload once so a retry does not re-parse it.
        try:
            if message.startswith("{embed}") or message.startswith("{container}"):
                result = self.parse(message, fake_ctx, allow_mention_flag=False)

                if message.startswith("{container}"):
                    view, _, content, _ = result
                    payload = {"view": view}
                else:
                    embed, view, content, _ = result
                    payload = {"content": content}
                    if self.hasembed(embed):
                        payload["embed"] = embed
                    # Only pass view if it's not None
                    if view:
                        payload["view"] = view
            else:
                # Plain text - use variable replacement
                payload = {"content": self.replacevariables(message, fake_ctx)}
        except (AttributeError, ValueError, TypeError, KeyError) as e:
            log.warning("Webhook payload build failed: %s", e)
            return None

        async def send(hook: discord.Webhook, hook_thread: discord.Thread | None):
            return await hook.send(**send_kwargs, **payload, **webhook_thread_kwargs(hook_thread))

        # Route through the credential store so dead webhooks are re-resolved
        # instead of silently dropping the log entry. Falls back to a direct
        # send when we cannot work out the destination.
        store = getattr(self.bot, "webhooks", None)
        destination = thread if isinstance(thread, discord.Thread) else channel
        if store is not None and isinstance(destination, (discord.TextChannel, discord.Thread)):
            return await store.dispatch(destination, send)

        try:
            return await send(webhook, thread)
        except (discord.Forbidden, discord.HTTPException, OSError, AttributeError) as e:
            log.warning("Webhook send failed: %s", e)
            return None


async def setup(bot: commands.Bot):
    bot.embedparser = EmbedParser(bot)
