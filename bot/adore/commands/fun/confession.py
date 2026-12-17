"""Anonymous confessions: the confess form, posting, reports and moderation.

Settings live in ``/confession menu`` (``ConfessionsPanel`` in
``commands/security/overview.py``). Buttons on confessions and report cards are
handled by ``on_interaction`` through their ``bloob:confession:`` custom ids, so
they keep working after a restart.
"""

from __future__ import annotations

import io
import logging
import re
from datetime import timedelta

import asyncpg
import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from handlers.permission import bot_missing
from PIL import Image
from utils.constants import color, emote
from utils.setup import hybrid

log = logging.getLogger(__name__)

PREFIX = "bloob:confession:"
SUBMIT_ID = f"{PREFIX}submit"

DEFAULT_MESSAGE = (
    "{container}$v{section: ### Confession #{confession.number} && button && secondary && Report}"
    "$v{text: {confession.text}}"
)
# Stands in for the confession's text while the Message script is parsed, so
# nothing a member writes can be read as script.
TEXT_TOKEN = "￼confession.text￼"

LINK = re.compile(r"https?://|www\.|discord(?:\.gg|(?:app)?\.com/invite)/", re.IGNORECASE)
MENTION = re.compile(r"<@[!&]?\d+>|@everyone|@here")
MEDIA = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4", ".mov", ".webm")

# Every confession setting and its value when a server hasn't set it.
CONFIG_DEFAULTS = {
    "channel_id": None,
    "logs_channel_id": None,
    "message": None,
    "is_enabled": True,
    "anonymous": False,
    "cooldown_minutes": 0,
    "required_role_id": None,
    "min_member_days": 0,
    "allow_attachments": True,
    "allow_links": True,
    "allow_mentions": False,
    "active_button_message_id": None,
}


async def sanitize_confession_attachment(attachment: discord.Attachment, index: int) -> discord.File:
    """Strip EXIF, GPS, and device metadata from confession attachments to preserve anonymity."""
    raw_data = await attachment.read()
    filename = f"{index}_" + re.sub(r"[^\w.-]", "_", attachment.filename or "attachment.png")
    lower_name = filename.lower()
    content_type = (getattr(attachment, "content_type", "") or "").lower()

    if content_type.startswith("image/") or lower_name.endswith((".jpg", ".jpeg", ".png", ".webp")):
        try:
            with Image.open(io.BytesIO(raw_data)) as img:
                out = io.BytesIO()
                fmt = img.format or "PNG"
                if fmt.upper() in ("JPEG", "JPG"):
                    if img.mode in ("RGBA", "P"):
                        img = img.convert("RGB")
                    img.save(out, format="JPEG", quality=95)
                else:
                    img.save(out, format=fmt)
                out.seek(0)
                return discord.File(out, filename=filename)
        except Exception:
            log.exception("sanitize_confession_attachment failed")
    return discord.File(io.BytesIO(raw_data), filename=filename)


async def show_command_help(ctx: commands.Context) -> None:
    """Invoke Bloob's native help command for the current command."""
    help_cmd = ctx.bot.get_command("help")
    if help_cmd is None:
        return
    name = ctx.command.qualified_name if ctx.command else None
    await ctx.invoke(help_cmd, command=name)


def confess_button() -> discord.ui.Button:
    return discord.ui.Button(label="Confess", style=discord.ButtonStyle.secondary, custom_id=SUBMIT_ID)


async def respond(interaction: discord.Interaction, text: str, level: str = "warn") -> None:
    card = embeds.interaction_card(interaction, text, level=level)
    if interaction.response.is_done():
        await interaction.followup.send(view=card, ephemeral=True)
    else:
        await interaction.response.send_message(view=card, ephemeral=True)


class ConfessionModal(discord.ui.Modal, title="Submit a confession"):
    def __init__(self, cog: Confession, config: dict) -> None:
        super().__init__(timeout=300)
        self.cog = cog
        self.contents = discord.ui.TextInput(
            label="Confession",
            style=discord.TextStyle.paragraph,
            placeholder="Write your anonymous confession…",
            # A message holds 4000 characters of text, heading included.
            max_length=3500,
            required=True,
        )
        self.add_item(self.contents)
        self.attachments = None
        if config["allow_attachments"]:
            self.attachments = discord.ui.FileUpload(required=False, min_values=1, max_values=10)
            self.add_item(
                discord.ui.Label(
                    text="Attachments (optional)",
                    description="Up to 10 files",
                    component=self.attachments,
                )
            )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        # Settings may have changed while the form was open, so check again.
        config = await self.cog.get_config(guild.id)
        problem = await self.cog.posting_problem(interaction.user, config)
        if problem:
            return await respond(interaction, problem)

        text = str(self.contents.value)
        words = await self.cog.get_blacklisted_words(guild.id)
        matched = self.cog.find_blacklisted_word(text, words) if words else None
        if matched:
            return await respond(interaction, f"Your confession contains a blocked word (`{matched}`)")
        if not config["allow_links"] and LINK.search(text):
            return await respond(interaction, "Links and invites aren't allowed in confessions here")
        if not config["allow_mentions"] and MENTION.search(text):
            return await respond(interaction, "Mentions aren't allowed in confessions here")
        uploads = list(self.attachments.values) if self.attachments and config["allow_attachments"] else []

        channel = guild.get_channel_or_thread(config["channel_id"])
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            return await respond(interaction, "The confession channel is unavailable")
        perms = channel.permissions_for(guild.me)
        if not perms.send_messages or (uploads and not perms.attach_files):
            needed = ("send_messages", "attach_files") if uploads else ("send_messages",)
            return await respond(interaction, bot_missing(*needed, guild=guild, channel=channel))

        await interaction.response.defer(ephemeral=True)
        row = None
        for _ in range(5):
            try:
                row = await self.cog.bot.pg.fetchrow(
                    """INSERT INTO guild_confessions (guild_id, channel_id, author_id, content, anonymous, number)
                       VALUES ($1, $2, $3, $4, $5,
                               (SELECT COALESCE(MAX(number), 0) + 1 FROM guild_confessions WHERE guild_id = $1))
                       RETURNING id, number, created_at""",
                    guild.id,
                    channel.id,
                    interaction.user.id,
                    text,
                    config["anonymous"],
                    guild_id=guild.id,
                )
                break
            except asyncpg.UniqueViolationError:
                continue  # another confession took that number a moment ago
        if row is None:
            return await respond(interaction, "I couldn't save your confession. Please try again")
        row_id = int(row["id"])
        number = int(row["number"])

        try:
            files = [await sanitize_confession_attachment(att, i) for i, att in enumerate(uploads)]
            message = await channel.send(
                **self.cog.build_message(guild, config, number, text, row["created_at"], files, row_id=row_id),
                files=files,
                allowed_mentions=self.cog.mentions(config),
            )
        except discord.HTTPException:
            await self.cog.bot.pg.execute("DELETE FROM guild_confessions WHERE id = $1", row_id, guild_id=guild.id)
            return await respond(interaction, "I couldn't post that confession. Please try again")

        await self.cog.bot.pg.execute(
            "UPDATE guild_confessions SET message_id = $1 WHERE id = $2", message.id, row_id, guild_id=guild.id
        )
        await self.cog.move_submit_button(guild, channel, message)
        await respond(interaction, f"Your anonymous confession was posted as **#{number}**", "success")
        await self.cog.log(
            guild,
            "confession_post",
            "Confession Posted",
            f"Confession **#{number}** was posted in {channel.mention}\n[Jump to confession]({message.jump_url})",
        )


class ReportModal(discord.ui.Modal):
    def __init__(self, cog: Confession, row_id: int, number: int, jump_url: str) -> None:
        super().__init__(title=f"Report Confession #{number}"[:45], timeout=300)
        self.cog = cog
        self.row_id = row_id
        self.number = number
        self.jump_url = jump_url
        self.reason = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=1000)
        self.add_item(
            discord.ui.Label(text="Reason", description="Why this confession should be removed", component=self.reason)
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        config = await self.cog.get_config(guild.id)
        channel = guild.get_channel_or_thread(config["logs_channel_id"] or 0)
        if not isinstance(channel, discord.abc.Messageable):
            return await respond(interaction, "This server has no reports channel")
        if not channel.permissions_for(guild.me).send_messages:
            return await respond(interaction, bot_missing("send_messages", guild=guild, channel=channel))

        text = (
            f"### {emote.bloob} Confession #{self.number} Reported\n"
            f"[Jump to confession]({self.jump_url})\n"
            f"**Reason**: {self.reason.value}"
        )
        n = self.row_id  # buttons carry the row id; the text shows the per-server number
        card = discord.ui.LayoutView().add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(text),
                discord.ui.ActionRow(
                    discord.ui.Button(
                        label="Remove", style=discord.ButtonStyle.danger, custom_id=f"{PREFIX}remove:{n}"
                    ),
                    discord.ui.Button(
                        label="Block Author", style=discord.ButtonStyle.secondary, custom_id=f"{PREFIX}block:{n}"
                    ),
                    discord.ui.Button(
                        label="Dismiss", style=discord.ButtonStyle.secondary, custom_id=f"{PREFIX}dismiss:{n}"
                    ),
                ),
            )
        )
        try:
            await channel.send(view=card, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            return await respond(interaction, "I couldn't send your report. Please try again")
        await respond(interaction, "Your report was sent to the moderators", "success")
        await self.cog.log(
            guild,
            "confession_report",
            "Confession Reported",
            f"Confession **#{self.number}** was reported\n[Jump to confession]({self.jump_url})",
            f"**Reason**\n>>> {self.reason.value}",
        )


class Confession(commands.Cog):
    """Anonymous confessions, reports, and moderation."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # ------------------------------------------------------------------
    # Database helper methods
    # ------------------------------------------------------------------

    async def get_config(self, guild_id: int) -> dict:
        row = await self.bot.pg.fetchrow(
            f"SELECT {', '.join(CONFIG_DEFAULTS)} FROM guild_confession_config WHERE guild_id = $1",
            guild_id,
            guild_id=guild_id,
        )
        config = dict(CONFIG_DEFAULTS)
        if row:
            config.update({k: v for k, v in dict(row).items() if v is not None})
        return config

    async def set_config(self, guild_id: int, **values) -> None:
        """Save some confession settings, leaving the others as they are."""
        from database.models._sql import checked_columns

        columns = await checked_columns(self.bot.pg, "guild_confession_config", values, protected=("guild_id",))
        await self.bot.guildsdb.ensure(str(guild_id))
        placeholders = ", ".join(f"${i}" for i in range(2, len(columns) + 2))
        updates = ", ".join(f"{col} = EXCLUDED.{col}" for col in columns)
        await self.bot.pg.execute(
            f"""INSERT INTO guild_confession_config (guild_id, {", ".join(columns)})
                VALUES ($1, {placeholders})
                ON CONFLICT (guild_id) DO UPDATE SET {updates}, updated_at = NOW()""",
            guild_id,
            *values.values(),
            guild_id=guild_id,
        )

    async def posting_problem(self, member: discord.Member, config: dict) -> str | None:
        """Why ``member`` can't post a confession right now, or None if they can."""
        guild = member.guild
        if not config["is_enabled"]:
            return "Confessions are turned off in this server"
        if config["channel_id"] is None:
            return "Confessions haven't been set up in this server yet"
        if await self.is_blocked(guild.id, member.id):
            return "You're blocked from posting confessions in this server"
        role_id = config["required_role_id"]
        if role_id and member.get_role(role_id) is None:
            return f"You need the <@&{role_id}> role to post confessions"
        days = config["min_member_days"]
        if days and member.joined_at and discord.utils.utcnow() - member.joined_at < timedelta(days=days):
            return f"You need to have been in this server for {days} day{'s' if days != 1 else ''} to post confessions"
        minutes = config["cooldown_minutes"]
        if minutes:
            last = await self.bot.pg.fetchval(
                "SELECT MAX(created_at) FROM guild_confessions WHERE guild_id = $1 AND author_id = $2",
                guild.id,
                member.id,
                guild_id=guild.id,
            )
            ready = last + timedelta(minutes=minutes) if last else None
            if ready and ready > discord.utils.utcnow():
                return f"You can post another confession {discord.utils.format_dt(ready, 'R')}"
        return None

    async def get_blacklisted_words(self, guild_id: int) -> list[str]:
        rows = await self.bot.pg.fetch(
            "SELECT word FROM guild_confession_blacklist WHERE guild_id = $1 ORDER BY word ASC",
            guild_id,
            guild_id=guild_id,
        )
        return [r["word"] for r in rows]

    async def add_blacklisted_word(self, guild_id: int, word: str, user_id: int | None = None) -> bool:
        await self.bot.guildsdb.ensure(str(guild_id))
        res = await self.bot.pg.execute(
            """INSERT INTO guild_confession_blacklist (guild_id, word, added_by, created_at)
               VALUES ($1, $2, $3, NOW())
               ON CONFLICT (guild_id, word) DO NOTHING""",
            guild_id,
            word,
            user_id,
            guild_id=guild_id,
        )
        return res == "INSERT 0 1"

    async def remove_blacklisted_word(self, guild_id: int, word: str) -> bool:
        res = await self.bot.pg.fetchval(
            "DELETE FROM guild_confession_blacklist WHERE guild_id = $1 AND word = $2 RETURNING word",
            guild_id,
            word,
            guild_id=guild_id,
        )
        return bool(res)

    def find_blacklisted_word(self, content: str, words: list[str]) -> str | None:
        content_lower = content.lower()
        for word in words:
            clean = word.lower().strip()
            if not clean:
                continue
            if not clean.isalnum():
                if clean in content_lower:
                    return clean
            else:
                if re.search(rf"\b{re.escape(clean)}\b", content_lower):
                    return clean
        return None

    async def set_channel(self, guild: discord.Guild, channel_obj) -> str | None:
        """Make ``channel_obj`` the confession channel and post the Confess button there.

        Returns a message explaining why it can't, or None on success. Used by
        the ``confession menu`` panel.
        """
        if not isinstance(channel_obj, (discord.TextChannel, discord.Thread)):
            return "The confession channel must be a text channel or thread."

        perms = channel_obj.permissions_for(guild.me)
        if not perms.send_messages or not perms.embed_links:
            return bot_missing("send_messages", "embed_links", guild=guild, channel=channel_obj)

        await self.set_config(guild.id, channel_id=channel_obj.id, is_enabled=True)
        try:
            panel_msg = await self.send_panel(channel_obj)
            await self.move_submit_button(guild, channel_obj, panel_msg)
        except discord.HTTPException:
            pass
        return None

    async def get_blocked_ids(self, guild_id: int) -> list[int]:
        rows = await self.bot.pg.fetch(
            "SELECT user_id FROM guild_confession_blocks WHERE guild_id = $1 ORDER BY user_id",
            guild_id,
            guild_id=guild_id,
        )
        return [int(r["user_id"]) for r in rows]

    async def block_user(self, guild_id: int, user_id: int, blocked_by: int) -> None:
        await self.bot.pg.execute(
            """INSERT INTO guild_confession_blocks (guild_id, user_id, blocked_by)
               VALUES ($1, $2, $3)
               ON CONFLICT (guild_id, user_id) DO NOTHING""",
            guild_id,
            user_id,
            blocked_by,
            guild_id=guild_id,
        )
        # Confessions are anonymous: the log never names who was blocked.
        await self.log(
            self.bot.get_guild(guild_id),
            "confession_block",
            "Author Blocked",
            f"A confession author was blocked by <@{blocked_by}>",
            user_id=blocked_by,
        )

    async def log(self, guild: discord.Guild | None, event: str, title: str, *blocks: str, user_id=None) -> None:
        """Post a Confessions log card to the log groups that have this event on."""
        from services import logs

        if guild is not None:
            await logs.emit(self.bot, guild, event, logs.card(event, title, *blocks, user_id=user_id))

    async def unblock_user(self, guild_id: int, user_id: int) -> None:
        await self.bot.pg.execute(
            "DELETE FROM guild_confession_blocks WHERE guild_id = $1 AND user_id = $2",
            guild_id,
            user_id,
            guild_id=guild_id,
        )

    async def is_blocked(self, guild_id: int, user_id: int) -> bool:
        val = await self.bot.pg.fetchval(
            "SELECT 1 FROM guild_confession_blocks WHERE guild_id = $1 AND user_id = $2",
            guild_id,
            user_id,
            guild_id=guild_id,
        )
        return bool(val)

    def block_problem(self, guild: discord.Guild, user_id: int) -> str | None:
        """Why ``user_id`` can't be blocked, or None if they can."""
        if user_id == guild.owner_id:
            return "You can't block the server owner"
        member = guild.get_member(user_id)
        if member and member.guild_permissions.manage_guild:
            return f"{member.mention} is a moderator and can't be blocked"
        return None

    async def get_confession(self, guild_id: int, number: int):
        """A confession by the number members see (per server)."""
        return await self.bot.pg.fetchrow(
            "SELECT id, number, channel_id, message_id, author_id, anonymous FROM guild_confessions "
            "WHERE number = $1 AND guild_id = $2",
            number,
            guild_id,
            guild_id=guild_id,
        )

    async def get_confession_by_id(self, guild_id: int, row_id: int):
        """A confession by row id, which is what the buttons carry (older ones too)."""
        return await self.bot.pg.fetchrow(
            "SELECT id, number, channel_id, message_id, author_id, anonymous FROM guild_confessions "
            "WHERE id = $1 AND guild_id = $2",
            row_id,
            guild_id,
            guild_id=guild_id,
        )

    # ------------------------------------------------------------------
    # Posting
    # ------------------------------------------------------------------

    @staticmethod
    def mentions(config: dict) -> discord.AllowedMentions:
        if config["allow_mentions"]:
            return discord.AllowedMentions(everyone=False, users=True, roles=True)
        return discord.AllowedMentions.none()

    def build_message(
        self,
        guild: discord.Guild,
        config: dict,
        number: int,
        text: str,
        when,
        files: list[discord.File] = (),
        row_id: int | None = None,
    ) -> dict:
        """The ``send`` arguments for one confession, from the server's Message script.

        A button labelled Report reports the confession, and the Confess button
        goes under it.
        """
        script = config["message"] or DEFAULT_MESSAGE
        variables = {
            "{confession.number}": str(number),
            "{confession.text}": TEXT_TOKEN,
            "{confession.date}": discord.utils.format_dt(when, "f"),
            "{guild.name}": guild.name,
            "{guild.id}": str(guild.id),
            "{guild.count}": str(guild.member_count or 0),
            "{guild.icon}": guild.icon.url if guild.icon else "",
        }
        for key, value in variables.items():
            script = script.replace(key, value)

        def report(item) -> None:
            if isinstance(item, discord.ui.Button) and item.url is None and (item.label or "").lower() == "report":
                item.custom_id = f"{PREFIX}report:{row_id if row_id is not None else number}"

        parser = self.bot.embedparser
        if script.startswith("{container}"):
            view, _, _, _ = parser.parse(script)
            for item in view.walk_children():
                if isinstance(item, discord.ui.TextDisplay):
                    item.content = item.content.replace(TEXT_TOKEN, text)
                report(item)
            container = next(item for item in view.children if isinstance(item, discord.ui.Container))
            media = [f for f in files if f.filename.lower().endswith(MEDIA)]
            if media:
                container.add_item(
                    discord.ui.MediaGallery(*(discord.MediaGalleryItem(f"attachment://{f.filename}") for f in media))
                )
            for f in files:
                if f not in media:
                    container.add_item(discord.ui.File(f"attachment://{f.filename}"))
            view.add_item(discord.ui.ActionRow(confess_button()))
            return {"view": view}

        if script.startswith("{embed}"):
            embed, view, content, _ = parser.parse(script)

            def fill(value):
                if isinstance(value, str):
                    return value.replace(TEXT_TOKEN, text)
                if isinstance(value, dict):
                    return {k: fill(v) for k, v in value.items()}
                if isinstance(value, list):
                    return [fill(v) for v in value]
                return value

            view = view or discord.ui.View()
            for item in view.children:
                report(item)
            view.add_item(confess_button())
            return {"content": fill(content), "embed": discord.Embed.from_dict(fill(embed.to_dict())), "view": view}

        return {
            "content": script.replace(TEXT_TOKEN, text),
            "view": discord.ui.View().add_item(confess_button()),
        }

    async def preview(self, interaction: discord.Interaction, config: dict) -> None:
        """Show a sample confession the way it will be posted, only to the viewer."""
        number = await self.bot.pg.fetchval(
            "SELECT COALESCE(MAX(number), 0) + 1 FROM guild_confessions WHERE guild_id = $1", interaction.guild.id
        )
        kwargs = self.build_message(
            interaction.guild, config, number, "This is what a confession looks like.", discord.utils.utcnow()
        )
        await interaction.response.send_message(
            **kwargs, ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
        )

    async def move_submit_button(
        self,
        guild: discord.Guild,
        channel: discord.abc.Messageable,
        newest: discord.Message,
    ) -> None:
        """Keep the Confess button on only the newest confession."""
        previous_id = (await self.get_config(guild.id))["active_button_message_id"]
        if previous_id and int(previous_id) != newest.id:
            try:
                previous = await channel.fetch_message(int(previous_id))
                cls = discord.ui.LayoutView if previous.flags.components_v2 else discord.ui.View
                view = cls.from_message(previous)
                for item in list(view.children):
                    inner = item.children if isinstance(item, discord.ui.ActionRow) else [item]
                    if any(getattr(child, "custom_id", None) == SUBMIT_ID for child in inner):
                        view.remove_item(item)
                await previous.edit(view=view)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass
        await self.set_config(guild.id, active_button_message_id=newest.id)

    async def send_panel(self, channel: discord.abc.Messageable) -> discord.Message:
        """Send the public message with the Confess button."""
        view = discord.ui.LayoutView()
        view.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    "**Confessions**\nShare something anonymously. Your identity is hidden from other members."
                ),
                accent_colour=color.default,
            )
        )
        view.add_item(discord.ui.ActionRow(confess_button()))
        return await channel.send(
            view=view,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    # ------------------------------------------------------------------
    # Buttons: Confess, Report, and the report card's actions
    # ------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type is not discord.InteractionType.component or interaction.guild is None:
            return
        custom_id = (interaction.data or {}).get("custom_id") or ""
        if not custom_id.startswith(PREFIX):
            return
        action, _, number = custom_id[len(PREFIX) :].partition(":")
        if action == "submit":
            await self.open_confess(interaction)
        elif number.isdigit() and action == "report":
            await self.open_report(interaction, int(number))
        elif number.isdigit() and action in ("remove", "block", "dismiss"):
            await self.handle_report(interaction, action, int(number))

    async def open_confess(self, interaction: discord.Interaction) -> None:
        config = await self.get_config(interaction.guild.id)
        problem = await self.posting_problem(interaction.user, config)
        if problem:
            return await respond(interaction, problem)
        await interaction.response.send_modal(ConfessionModal(self, config))

    async def open_report(self, interaction: discord.Interaction, number: int) -> None:
        guild = interaction.guild
        row = await self.get_confession_by_id(guild.id, number)
        if row is None or not row["message_id"]:
            return await respond(interaction, "That confession is gone")
        if not (await self.get_config(guild.id))["logs_channel_id"]:
            return await respond(interaction, "This server has no reports channel, so confessions can't be reported")
        jump_url = f"https://discord.com/channels/{guild.id}/{row['channel_id']}/{row['message_id']}"
        await interaction.response.send_modal(ReportModal(self, int(row["id"]), int(row["number"]), jump_url))

    async def handle_report(self, interaction: discord.Interaction, action: str, number: int) -> None:
        guild = interaction.guild
        allowed, reason = await self.bot.perms.resolve(guild, interaction.user, "manage_guild")
        if not allowed:
            return await respond(interaction, reason)

        row = await self.get_confession_by_id(guild.id, number)
        mod = interaction.user.mention
        if action == "remove":
            if row is not None and row["message_id"]:
                channel = guild.get_channel_or_thread(int(row["channel_id"]))
                try:
                    await channel.get_partial_message(int(row["message_id"])).delete()
                except (AttributeError, discord.NotFound):
                    pass
                except discord.HTTPException:
                    return await respond(interaction, "I couldn't delete that confession")
            done = f"Removed by {mod}"
            await self.log(
                guild,
                "confession_remove",
                "Confession Removed",
                f"Confession **#{row['number'] if row else number}** was removed by {mod}",
                user_id=interaction.user.id,
            )
        elif action == "block":
            if row is None:
                return await respond(interaction, "That confession is gone")
            problem = self.block_problem(guild, int(row["author_id"]))
            if problem:
                return await respond(interaction, problem)
            await self.block_user(guild.id, int(row["author_id"]), interaction.user.id)
            done = f"Author blocked by {mod}"
        else:
            done = f"Dismissed by {mod}"

        view = discord.ui.LayoutView.from_message(interaction.message)
        for container in view.children:
            if isinstance(container, discord.ui.Container):
                for item in list(container.children):
                    if isinstance(item, discord.ui.ActionRow):
                        container.remove_item(item)
                container.add_item(discord.ui.TextDisplay(f"-# {done}"))
        await interaction.response.edit_message(view=view, allowed_mentions=discord.AllowedMentions.none())

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

    @app_commands.command(name="confess", description="Post an anonymous confession")
    @app_commands.guild_only()
    async def confess_slash(self, interaction: discord.Interaction) -> None:
        await self.open_confess(interaction)

    @hybrid.group(
        name="confession",
        aliases=["confessions", "confess"],
        invoke_without_command=True,
        description="Manage anonymous confessions",
        syntax="{prefix}confession",
        example="{prefix}confession menu",
        bot="none",
    )
    @commands.guild_only()
    async def confession(self, ctx: commands.Context) -> None:
        await show_command_help(ctx)

    async def resolve_target(self, ctx: commands.Context, target: str) -> tuple[int | None, int | None, object]:
        """A confession number or a user: (author id, confession number, user)."""
        clean = target.strip().lstrip("#")
        if clean.isdigit():
            row = await self.get_confession(ctx.guild.id, int(clean))
            if row:
                return int(row["author_id"]), int(row["number"]), None

        user_result = await self.bot.find.member(ctx.guild, target)
        if not user_result.found:
            user_result = await self.bot.find.user(ctx, target)
        if user_result.found:
            return user_result.result.id, None, user_result.result
        if clean.isdigit() and len(clean) >= 15:
            try:
                user = await self.bot.fetch_user(int(clean))
                return user.id, None, user
            except discord.HTTPException:
                pass
        return None, None, None

    @confession.command(
        name="block",
        aliases=["mute", "ban"],
        description="Stop a confession's author or a member from confessing",
        syntax="{prefix}confession block (number / user)",
        example="{prefix}confession block 42",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(target="A confession number or a member")
    @commands.guild_only()
    async def confession_block(self, ctx: commands.Context, *, target: str) -> None:
        author_id, number, user = await self.resolve_target(ctx, target)
        if author_id is None:
            return await embeds.warn(ctx, f"Unable to find a confession or user matching `{target}`")
        if author_id == ctx.author.id:
            return await embeds.deny(ctx, "You **can't** block yourself")
        problem = self.block_problem(ctx.guild, author_id)
        if problem:
            return await embeds.deny(ctx, problem)

        label = f"The author of confession **#{number}**" if number else (f"**{user}**" if user else f"`{author_id}`")
        if await self.is_blocked(ctx.guild.id, author_id):
            return await embeds.warn(ctx, f"{label} is **already blocked**")
        await self.block_user(ctx.guild.id, author_id, ctx.author.id)
        return await embeds.success(ctx, f"{label} is now **blocked** from posting confessions")

    @confession.command(
        name="unblock",
        aliases=["unmute", "unban"],
        description="Let a blocked author or member confess again",
        syntax="{prefix}confession unblock (number / user)",
        example="{prefix}confession unblock 42",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(target="A confession number or a member")
    @commands.guild_only()
    async def confession_unblock(self, ctx: commands.Context, *, target: str) -> None:
        author_id, number, user = await self.resolve_target(ctx, target)
        if author_id is None:
            return await embeds.warn(ctx, f"Unable to find a confession or user matching `{target}`")

        label = f"The author of confession **#{number}**" if number else (f"**{user}**" if user else f"`{author_id}`")
        if not await self.is_blocked(ctx.guild.id, author_id):
            return await embeds.warn(ctx, f"{label} is **not blocked**")
        await self.unblock_user(ctx.guild.id, author_id)
        return await embeds.success(ctx, f"{label} is **unblocked**")

    @confession.command(
        name="author",
        description="View who sent a confession",
        syntax="{prefix}confession author (number)",
        example="{prefix}confession author 42",
        permission="real_owner",
        bot="none",
    )
    @app_commands.describe(number="The confession's number")
    @commands.guild_only()
    async def confession_author(self, ctx: commands.Context, number: int) -> None:
        row = await self.get_confession(ctx.guild.id, number)
        if row is None:
            text, level = f"There's no confession **#{number}** in this server", "warn"
        elif row["anonymous"]:
            text, level = (
                f"Confession **#{number}** was posted while **Anonymous** was on, so nobody can see who posted it",
                "warn",
            )
        else:
            author = int(row["author_id"])
            text, level = f"Confession **#{number}** was posted by <@{author}> (`{author}`)", "info"
        await ctx.send(view=embeds.interaction_card(ctx.interaction, text, level=level), ephemeral=True)

    @confession.command(
        name="menu",
        aliases=["overview", "config", "settings"],
        description="View the Confessions settings",
        syntax="{prefix}confession menu",
        example="{prefix}confession menu",
        permission="manage_guild",
        bot="none",
        extras={"legacy_name": "confession overview"},
    )
    @commands.guild_only()
    async def confession_overview(self, ctx: commands.Context) -> None:
        from commands.security.overview import ConfessionsPanel, open_panel

        await open_panel(ctx, ConfessionsPanel)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Confession(bot))
