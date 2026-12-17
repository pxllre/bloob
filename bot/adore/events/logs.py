"""Server log listeners: turn Discord events into log cards for the log groups that want them.

Who did something comes from ``on_audit_log_entry_create`` (needs View Audit Log);
everything Discord doesn't audit (messages, joins and leaves, voice, threads,
invites, scheduled events, stages, boosts) comes from the gateway events.
Member join and leave cards are sent from ``memberjoin.py`` / ``memberleave.py``,
mod cases from ``services/moderation.py``.
"""

from __future__ import annotations

import datetime as dt
import io
import logging
import re

import discord
import embeds.embed as embeds
from database.models._sql import decode_json
from discord.ext import commands
from services import logs
from services.logs import card, clip, full_stamp, stamp
from utils.constants import emote

log = logging.getLogger("bloob.logs")

LINK = "\N{LINK SYMBOL}"
ARROW = "->"
SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]")
GALLERY_TYPES = ("image/", "video/")

CHANNEL_KINDS = {
    discord.ChannelType.text: "Text channel",
    discord.ChannelType.voice: "Voice channel",
    discord.ChannelType.category: "Category",
    discord.ChannelType.news: "Announcement channel",
    discord.ChannelType.stage_voice: "Stage channel",
    discord.ChannelType.forum: "Forum channel",
    discord.ChannelType.media: "Media channel",
}

# Changes that are noise in an update card (channel and role reordering, internal ids).
SKIP_CHANGES = {"position", "id", "type", "flags", "available", "guild", "format_type", "permissions_new"}


def kind(channel_type) -> str:
    return CHANNEL_KINDS.get(channel_type, "Channel")


# discord.py's flag names that read differently in Discord's own settings.
PERM_NAMES = {
    "read_messages": "View Channel",
    "moderate_members": "Timeout Members",
    "external_emojis": "Use External Emojis",
}


def perm_name(name: str) -> str:
    return PERM_NAMES.get(name) or name.replace("_", " ").replace("guild", "server").title()


def fmt(value) -> str:
    """One changed value, the way an update card shows it."""
    if value is None or value == "" or value == []:
        return "None"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, discord.Colour):
        return f"`#{value.value:06x}`"
    if isinstance(value, discord.Asset):
        return f"[View]({value.url})"
    if isinstance(value, dt.datetime):
        return stamp(value)
    if isinstance(value, dt.timedelta):
        return f"{int(value.total_seconds())}s"
    if isinstance(value, discord.Object):
        return f"`{value.id}`"
    if hasattr(value, "mention"):
        return value.mention
    if type(value).__name__.startswith("_EnumValue_"):  # discord.py enums (tuples underneath)
        return str(value.name).replace("_", " ").title()
    if isinstance(value, (list, tuple, set)):
        shown = [fmt(item) for item in list(value)[:10]]
        return ", ".join(shown) + (f" and {len(value) - 10} more" if len(value) > 10 else "")
    return clip(str(value), 200)


def perm_changes(before: discord.Permissions | None, after: discord.Permissions | None) -> list[str]:
    before = before or discord.Permissions.none()
    after = after or discord.Permissions.none()
    added = [perm_name(name) for name, on in after if on and not getattr(before, name)]
    removed = [perm_name(name) for name, on in before if on and not getattr(after, name)]
    lines = []
    if added:
        lines.append(f"**Permissions Added**: {', '.join(added)}")
    if removed:
        lines.append(f"**Permissions Removed**: {', '.join(removed)}")
    return lines


def overwrite_changes(entry: discord.AuditLogEntry) -> list[str]:
    """Per-permission ✅ / ❌ / ➖ states of a channel overwrite, before → after."""

    def state(allow, deny, name):
        if allow and getattr(allow, name, False):
            return "✅"
        if deny and getattr(deny, name, False):
            return "❌"
        return "➖"

    b_allow, b_deny = getattr(entry.before, "allow", None), getattr(entry.before, "deny", None)
    a_allow, a_deny = getattr(entry.after, "allow", None), getattr(entry.after, "deny", None)
    lines = []
    for name, _ in discord.Permissions.none():
        old, new = state(b_allow, b_deny, name), state(a_allow, a_deny, name)
        if old != new:
            lines.append(f"**{perm_name(name)}**: {old} {ARROW} {new}")
    return lines[:25]


def diff_lines(entry: discord.AuditLogEntry, *, skip: set[str] = frozenset()) -> list[str]:
    """``**Field**: before → after`` for every change in an audit entry."""
    before = dict(iter(entry.before))
    after = dict(iter(entry.after))
    lines = []
    for attr in dict.fromkeys([*before, *after]):
        if attr in SKIP_CHANGES or attr in skip:
            continue
        old, new = before.get(attr), after.get(attr)
        if old == new:
            continue
        if isinstance(old, discord.Permissions) or isinstance(new, discord.Permissions):
            lines.extend(perm_changes(old, new))
            continue
        lines.append(f"**{attr.replace('_', ' ').title()}**: {fmt(old)} {ARROW} {fmt(new)}")
    return lines


def by(user) -> str:
    return f" by {user.mention}" if user else ""


def reason_block(reason: str | None) -> str | None:
    return f"**Reason**\n>>> {clip(reason)}" if reason else None


def moderator_block(mod) -> str | None:
    return f"**Moderator**\n{mod.mention} (`{mod.id}`)" if mod else None


def thumb(text: str, url: str | None) -> discord.ui.Item | str:
    if not url:
        return text
    return discord.ui.Section(discord.ui.TextDisplay(text), accessory=discord.ui.Thumbnail(url))


# ----------------------------------------------------------------------
# Mod case cards: Edit Reason, Provide Evidence, User History
# ----------------------------------------------------------------------

UPDATED_PREFIX = "-# Reason updated by "


async def warn(interaction: discord.Interaction, text: str) -> None:
    card = embeds.interaction_card(interaction, text, level="warn")
    if interaction.response.is_done():
        await interaction.followup.send(view=card, ephemeral=True)
    else:
        await interaction.response.send_message(view=card, ephemeral=True)


def rebuild_case(message: discord.Message, change) -> discord.ui.LayoutView:
    """The case card as it is, with ``change(items)`` applied to its box. Pictures keep pointing at the
    message's own attachments (``attachment://``) so they don't expire."""
    old = discord.ui.LayoutView.from_message(message, timeout=None)
    by_path = {a.url.split("?")[0]: a.filename for a in message.attachments}

    def local(media) -> str:
        url = media.url if hasattr(media, "url") else str(media)
        name = by_path.get(url.split("?")[0])
        return f"attachment://{name}" if name else url

    view = discord.ui.LayoutView(timeout=None)
    for child in old.children:
        if isinstance(child, discord.ui.Container):
            items = []
            for item in child.children:
                if isinstance(item, discord.ui.MediaGallery):
                    for entry in item.items:
                        entry.media = local(entry.media)
                elif isinstance(item, discord.ui.File):
                    item.media = local(item.media)
                items.append(item)
            items = change(items)
            child = discord.ui.Container(*items, accent_colour=child.accent_colour)
        view.add_item(child)
    view.stop()
    return view


def _split_updated(items: list) -> tuple[list, list]:
    """The box's items, and its trailing "Reason updated by" line with the line above it."""
    for index, item in enumerate(items):
        if isinstance(item, discord.ui.TextDisplay) and item.content.startswith(UPDATED_PREFIX):
            start = index - 1 if index and isinstance(items[index - 1], discord.ui.Separator) else index
            return items[:start], items[start:]
    return items, []


class ReasonForm(discord.ui.Modal):
    def __init__(self, case: dict, message: discord.Message) -> None:
        super().__init__(title=f"Case #{case['case_id']}", timeout=300)
        self.case = case
        self.message = message
        self.reason = discord.ui.TextInput(
            style=discord.TextStyle.paragraph, default=(case.get("reason") or "")[:1000] or None, max_length=1000
        )
        self.add_item(discord.ui.Label(text="Reason", description="Why this action was taken", component=self.reason))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        reason = self.reason.value.strip()
        bot = interaction.client
        await bot.guildsdb.set_case_reason(str(interaction.guild.id), self.case["case_id"], reason)
        await logs.post(
            bot,
            interaction.guild,
            "case_reason",
            "Reason Edited",
            f"Reason for **Case #{self.case['case_id']}** changed by {interaction.user.mention}\n>>> {logs.clip(reason)}",
            user_id=interaction.user.id,
        )
        updated = f"{UPDATED_PREFIX}{discord.utils.escape_markdown(interaction.user.name)} <t:{logs.now()}:R>"

        def change(items):
            body, _ = _split_updated(items)
            for item in body:
                if isinstance(item, discord.ui.TextDisplay) and item.content.startswith("**Reason**"):
                    item.content = f"**Reason**\n>>> {reason}"
            return [*body, discord.ui.Separator(), discord.ui.TextDisplay(updated)]

        view = rebuild_case(self.message, change)
        await interaction.response.edit_message(
            view=view, attachments=self.message.attachments, allowed_mentions=discord.AllowedMentions.none()
        )


class EvidenceForm(discord.ui.Modal):
    def __init__(self, case: dict, message: discord.Message) -> None:
        super().__init__(title=f"Case #{case['case_id']}", timeout=300)
        self.case = case
        self.message = message
        self.note = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False, max_length=1000)
        self.upload = discord.ui.FileUpload(required=False, min_values=0, max_values=5)
        self.add_item(
            discord.ui.Label(text="Evidence", description="What happened, in your own words", component=self.note)
        )
        self.add_item(
            discord.ui.Label(text="Attachments", description="Screenshots or files that show it", component=self.upload)
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        note = (self.note.value or "").strip()
        uploads = list(self.upload.values or [])
        if not note and not uploads:
            await warn(interaction, "Add a note or an attachment")
            return
        kept = list(self.message.attachments)
        if len(kept) + len(uploads) > 10:
            await warn(interaction, f"This case can hold **{10 - len(kept)}** more attachments")
            return

        await interaction.response.defer()
        items = []
        for upload in uploads:
            if upload.size > interaction.guild.filesize_limit:
                continue
            try:
                items.append((upload.filename, await upload.read(), upload.content_type))
            except discord.HTTPException:
                continue
        added, files = evidence(self.case["case_id"], interaction.user, items, len(kept), note=note)

        def change(items):
            body, updated = _split_updated(items)
            return [*body, *added, *updated]

        view = rebuild_case(self.message, change)
        try:
            await interaction.edit_original_response(
                view=view, attachments=[*kept, *files], allowed_mentions=discord.AllowedMentions.none()
            )
        except discord.HTTPException as exc:
            await warn(interaction, f"Couldn't add the evidence: {exc.text or exc}")
            return
        await proof_logged(interaction.client, interaction.guild, self.case, interaction.user, "case_proof_add")


def evidence(
    case_id: int, user, uploads: list[tuple[str, bytes, str | None]], start: int, *, note: str = "", links=()
) -> tuple[list[discord.ui.Item], list[discord.File]]:
    """The "Evidence" block for a case card, and the files it points at (``attachment://``)."""
    files, gallery, others = [], [], []
    for index, (filename, data, content_type) in enumerate(uploads, start=start):
        name = f"evidence_{case_id}_{index}_{SAFE_NAME.sub('_', filename)}"
        files.append(discord.File(io.BytesIO(data), filename=name))
        if (content_type or "").startswith(GALLERY_TYPES):
            gallery.append(discord.MediaGalleryItem(f"attachment://{name}"))
        else:
            others.append(discord.ui.File(f"attachment://{name}"))
    gallery.extend(discord.MediaGalleryItem(link) for link in links)

    count = len(files) + len(links)
    who = f"{discord.utils.escape_markdown(user.name)} (`{user.id}`)"
    meta = f"{count} attachment{'s' if count != 1 else ''} · {who}" if count else who
    text = f"**Evidence**\n-# {meta}" + (f"\n>>> {note}" if note else "")
    added = [discord.ui.Separator(), discord.ui.TextDisplay(text)]
    if gallery:
        added.append(discord.ui.MediaGallery(*gallery))
    added.extend(others)
    return added, files


def proof_media(message: discord.Message) -> list[tuple[str, str, bool]]:
    """(link, name, in a gallery) of every picture and file on a case card, top to bottom."""
    names = {a.url.split("?")[0]: a.filename for a in message.attachments}
    found = []
    for child in discord.ui.LayoutView.from_message(message, timeout=None).children:
        if not isinstance(child, discord.ui.Container):
            continue
        for item in child.children:
            if isinstance(item, discord.ui.MediaGallery):
                media = [entry.media for entry in item.items]
            elif isinstance(item, discord.ui.File):
                media = [item.media]
            else:
                continue
            for entry in media:
                path = entry.url.split("?")[0]
                found.append(
                    (
                        entry.url,
                        names.get(path) or path.rsplit("/", 1)[-1],
                        isinstance(item, discord.ui.MediaGallery),
                    )
                )
    return found


async def case_messages(bot, guild: discord.Guild, case: dict) -> list[tuple[discord.Webhook, object, discord.Message]]:
    """The case's cards in the mod log, fetched through the "bloob logs" webhook that posted them."""
    found = []
    for channel_id, message_id in decode_json(case.get("entries"), []) or []:
        destination = guild.get_channel_or_thread(int(channel_id))
        if destination is None:
            continue
        webhook, thread = await bot.webhooks.resolve(destination, name=logs.WEBHOOK_NAME)
        if webhook is None:
            continue
        try:
            message = await webhook.fetch_message(int(message_id), thread=thread or discord.utils.MISSING)
        except discord.HTTPException:
            continue
        found.append((webhook, thread, message))
    return found


async def add_proof(bot, guild: discord.Guild, case: dict, user, uploads, links=()) -> str | None:
    """Add pictures, files or links to every card of a case. Returns a reason when it can't."""
    cards = await case_messages(bot, guild, case)
    if not cards:
        return f"**Case #{case['case_id']}** has no card in the mod log to hold proof"
    for webhook, thread, message in cards:
        kept = list(message.attachments)
        if len(kept) + len(uploads) > 10:
            return f"**Case #{case['case_id']}** can hold **{max(10 - len(kept), 0)}** more attachments"
        added, files = evidence(case["case_id"], user, uploads, len(kept), links=links)

        def change(items, added=added):
            body, updated = _split_updated(items)
            return [*body, *added, *updated]

        try:
            await webhook.edit_message(
                message.id,
                view=rebuild_case(message, change),
                attachments=[*kept, *files],
                thread=thread or discord.utils.MISSING,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException as exc:
            return f"Couldn't add the proof: {exc.text or exc}"
    await proof_logged(bot, guild, case, user, "case_proof_add")
    return None


async def remove_proof(bot, guild: discord.Guild, case: dict, index: int, user) -> str | None:
    """Take the ``index``-th (from 1) picture or file off every card of a case."""
    cards = await case_messages(bot, guild, case)
    if not cards:
        return f"**Case #{case['case_id']}** has no card in the mod log"
    for webhook, thread, message in cards:
        media = proof_media(message)
        if not 1 <= index <= len(media):
            return f"**Case #{case['case_id']}** has **{len(media)}** attachments"
        url, name, _ = media[index - 1]
        attached = any(a.filename == name and a.url.split("?")[0] == url.split("?")[0] for a in message.attachments)
        target = f"attachment://{name}" if attached else url

        def change(items, target=target):
            kept = []
            for item in items:
                if isinstance(item, discord.ui.MediaGallery):
                    entries = [entry for entry in item.items if entry.media.url != target]
                    if entries:
                        kept.append(discord.ui.MediaGallery(*entries))
                elif not (isinstance(item, discord.ui.File) and item.media.url == target):
                    kept.append(item)
            return kept

        try:
            await webhook.edit_message(
                message.id,
                view=rebuild_case(message, change),
                attachments=[a for a in message.attachments if not (attached and a.filename == name)],
                thread=thread or discord.utils.MISSING,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException as exc:
            return f"Couldn't remove the proof: {exc.text or exc}"
    await proof_logged(bot, guild, case, user, "case_proof_remove")
    return None


async def proof_logged(bot, guild: discord.Guild, case: dict, user, event: str) -> None:
    verb = "added to" if event == "case_proof_add" else "removed from"
    title = "Proof Added" if event == "case_proof_add" else "Proof Removed"
    text = f"Proof {verb} **Case #{case['case_id']}** by {user.mention}"
    await logs.post(bot, guild, event, title, text, user_id=user.id)


class ServerLogs(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def emit(self, guild, event, view, **kwargs):
        return await logs.emit(self.bot, guild, event, view, **kwargs)

    async def wanted(self, guild, event, **kwargs) -> bool:
        return bool(await logs.destinations(self.bot, guild, event, **kwargs))

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        if interaction.type is not discord.InteractionType.component or interaction.guild is None:
            return
        custom_id = (interaction.data or {}).get("custom_id", "")
        if not custom_id.startswith("modlog:"):
            return
        _, action, number = (custom_id.split(":") + ["", ""])[:3]
        if not number.isdigit():
            return
        allowed, reason = await self.bot.perms.resolve(interaction.guild, interaction.user, "manage_messages")
        if not allowed:
            await warn(interaction, reason or "You need **Manage Messages** for this")
            return
        case = await self.bot.guildsdb.get_case(str(interaction.guild.id), int(number))
        if case is None:
            await warn(interaction, f"**Case #{number}** doesn't exist anymore")
            return
        if action == "reason":
            await interaction.response.send_modal(ReasonForm(case, interaction.message))
        elif action == "evidence":
            await interaction.response.send_modal(EvidenceForm(case, interaction.message))
        elif action == "history":
            await self.case_history(interaction, case)

    async def case_history(self, interaction: discord.Interaction, case: dict) -> None:
        """Private list of the member's latest cases."""
        target_id = case["target_id"]
        cases = await self.bot.guildsdb.get_cases(str(interaction.guild.id), str(target_id))
        lines = []
        for row in cases[:10]:
            action = self.bot.moderation.format_action(row["action"])
            when = stamp(row["created_at"], "R") if row.get("created_at") else ""
            lines.append(
                f"`#{row['case_id']}` **{action}** · {when}\n-# {clip(row.get('reason') or 'No reason provided', 120)}"
            )
        total = f"{len(cases)} case{'s' if len(cases) != 1 else ''}"
        more = f", showing the latest {len(lines)}" if len(cases) > len(lines) else ""
        user = self.bot.get_user(target_id)
        name = discord.utils.escape_markdown(user.name) if user else str(target_id)
        view = discord.ui.LayoutView()
        view.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {emote.bloob} {name}'s history\n-# {total}{more}"),
                discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
                discord.ui.TextDisplay("\n".join(lines)),
            )
        )
        await interaction.response.send_message(view=view, ephemeral=True)

    def own(self, message: discord.Message) -> bool:
        """bloob's own messages and webhook posts (log cards among them) are never logged."""
        return bool(message.webhook_id) or (self.bot.user is not None and message.author.id == self.bot.user.id)

    # ------------------------------------------------------------------
    # Messages
    # ------------------------------------------------------------------

    async def _copies(self, message: discord.Message) -> tuple[list[tuple[str, bytes]], list[discord.ui.Item]]:
        """Re-upload a deleted message's attachments so the log keeps them after Discord drops the originals."""
        files, gallery, others = [], [], []
        limit = message.guild.filesize_limit
        for index, attachment in enumerate(message.attachments[:10]):
            if attachment.size > limit:
                continue
            try:
                data = await attachment.read(use_cached=True)
            except (discord.HTTPException, discord.NotFound):
                continue
            name = f"{index}_{SAFE_NAME.sub('_', attachment.filename)}"
            files.append((name, data))
            if (attachment.content_type or "").startswith(GALLERY_TYPES):
                gallery.append(discord.MediaGalleryItem(f"attachment://{name}"))
            else:
                others.append(discord.ui.File(f"attachment://{name}"))
        items: list[discord.ui.Item] = []
        if gallery:
            items.append(discord.ui.MediaGallery(*gallery))
        items.extend(others)
        return files, items

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent):
        message = payload.cached_message
        if not payload.guild_id or message is None or message.guild is None or self.own(message):
            return
        if not await self.wanted(message.guild, "message_delete", members=[message.author], channel=message.channel):
            return

        lines = []
        if message.content:
            lines.append(clip(message.content))
        lines.extend(f"{LINK}[{a.filename}]({a.url})" for a in message.attachments)
        lines.extend(f"Sticker: **{s.name}**" for s in message.stickers)
        files, copies = await self._copies(message)

        view = card(
            "message_delete",
            "Message Deleted",
            f"Message from {message.author.mention} deleted in {message.channel.mention}\n"
            f"It was sent at {stamp(message.created_at)}",
            "**Message Content**\n" + "\n".join(lines) if lines else None,
            *copies,
            user_id=message.author.id,
        )
        await self.emit(
            message.guild, "message_delete", view, members=[message.author], channel=message.channel, files=files
        )

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent):
        guild = self.bot.get_guild(payload.guild_id) if payload.guild_id else None
        channel = guild.get_channel_or_thread(payload.channel_id) if guild else None
        if channel is None:
            return
        cached = sorted((m for m in payload.cached_messages if not self.own(m)), key=lambda m: m.created_at)
        if not cached or not await self.wanted(guild, "message_bulk_delete", channel=channel):
            return

        text = "".join(
            f"{m.created_at:%m/%d/%Y @ %H:%M:%S} - {m.author.name} ({m.author.id}): {m.content}\n" for m in cached
        )
        authors = list(dict.fromkeys(m.author for m in cached))
        mentions = " ".join(a.mention for a in authors[:10])
        if len(authors) > 10:
            mentions += f" and {len(authors) - 10} more"
        name = f"bulk_delete_{payload.channel_id}_{logs.now()}.txt"
        view = card(
            "message_bulk_delete",
            "Bulk Message Delete",
            f"**{len(payload.message_ids)} messages** deleted in {channel.mention}\n**Members**: {mentions}",
            discord.ui.File(f"attachment://{name}"),
        )
        await self.emit(guild, "message_bulk_delete", view, channel=channel, files=[(name, text.encode())])

    @staticmethod
    def _reply_line(message: discord.Message) -> str:
        ref = message.reference
        resolved = ref.resolved if ref else None
        if isinstance(resolved, discord.Message):
            return f"-# [Replying to message sent by {resolved.author.name}]({resolved.jump_url})\n"
        return ""

    @commands.Cog.listener()
    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent):
        message = payload.cached_message
        if not payload.guild_id or message is None or message.guild is None or self.own(message):
            return
        after = payload.data.get("content")
        if after is None or after == message.content:
            return
        if not await self.wanted(message.guild, "message_edit", members=[message.author], channel=message.channel):
            return

        reply = self._reply_line(message)
        view = card(
            "message_edit",
            "Message Edited",
            f"Message from {message.author.mention} edited {stamp(message.created_at, 'R')}\n"
            f"[View the message in #{message.channel.name}]({message.jump_url})",
            f"**Before**\n{reply}{clip(message.content) or '*No text*'}",
            f"**After**\n{reply}{clip(after) or '*No text*'}",
            user_id=message.author.id,
        )
        await self.emit(message.guild, "message_edit", view, members=[message.author], channel=message.channel)

    # ------------------------------------------------------------------
    # Members (join and leave cards are sent by memberjoin.py / memberleave.py)
    # ------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        guild = after.guild
        if before.guild_avatar != after.guild_avatar:
            if after.guild_avatar:
                body = thumb(f"{after.mention} changed their server avatar", after.guild_avatar.url)
            else:
                body = f"{after.mention} removed their server avatar"
            view = card("member_avatar", "Server Avatar Changed", body, user_id=after.id)
            await self.emit(guild, "member_avatar", view, members=[after])

        if before.premium_since is None and after.premium_since is not None:
            view = card(
                "boost_start",
                "Boost Started",
                f"{after.mention} boosted the server\n**Boosts**: {guild.premium_subscription_count}",
                user_id=after.id,
            )
            await self.emit(guild, "boost_start", view, members=[after])
        elif before.premium_since is not None and after.premium_since is None:
            view = card(
                "boost_end",
                "Boost Ended",
                f"{after.mention} stopped boosting the server\n**Boosted since**: {full_stamp(before.premium_since)}",
                user_id=after.id,
            )
            await self.emit(guild, "boost_end", view, members=[after])

    # ------------------------------------------------------------------
    # Voice
    # ------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_voice_state_update(
        self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
    ):
        guild = member.guild
        title = "Voice State Updated"
        if before.channel != after.channel:
            old = discord.utils.escape_markdown(before.channel.name) if before.channel else ""
            new = discord.utils.escape_markdown(after.channel.name) if after.channel else ""
            if before.channel is None:
                event, text = "voice_join", f"{member.mention} joined **{new}**"
                blocks = [f"**Current Channel**\n{after.channel.mention}"]
            elif after.channel is None:
                event, text, blocks = "voice_leave", f"{member.mention} left **{old}**", []
            else:
                event, text = "voice_move", f"{member.mention} moved from **{old}** to **{new}**"
                blocks = [f"**Old Channel**\n{before.channel.mention}", f"**Current Channel**\n{after.channel.mention}"]
            channel = after.channel or before.channel
            view = card(event, title, text, *blocks, user_id=member.id)
            await self.emit(guild, event, view, members=[member], channel=channel)

        channel = after.channel or before.channel
        current = f"**Current Channel**\n{channel.mention}" if channel else None
        if before.mute != after.mute and channel is not None:
            text = f"{member.mention} was server {'muted' if after.mute else 'unmuted'}"
            view = card("voice_mute", title, text, current, user_id=member.id)
            await self.emit(guild, "voice_mute", view, members=[member], channel=channel)
        if before.deaf != after.deaf and channel is not None:
            text = f"{member.mention} was server {'deafened' if after.deaf else 'undeafened'}"
            view = card("voice_deafen", title, text, current, user_id=member.id)
            await self.emit(guild, "voice_deafen", view, members=[member], channel=channel)

    # ------------------------------------------------------------------
    # Threads
    # ------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_thread_create(self, thread: discord.Thread):
        parent = f" in {thread.parent.mention}" if thread.parent else ""
        owner = f" by <@{thread.owner_id}>" if thread.owner_id else ""
        view = card(
            "thread_create", "Thread Created", f"{thread.mention} created{owner}{parent}", user_id=thread.owner_id
        )
        await self.emit(thread.guild, "thread_create", view, members=[thread.owner], channel=thread)

    @commands.Cog.listener()
    async def on_thread_update(self, before: discord.Thread, after: discord.Thread):
        if not before.archived and after.archived:
            view = card("thread_archive", "Thread Archived", f"{after.mention} was archived")
            await self.emit(after.guild, "thread_archive", view, channel=after)
            return
        lines = []
        for attr, label in (
            ("name", "Name"),
            ("archived", "Archived"),
            ("locked", "Locked"),
            ("slowmode_delay", "Slowmode"),
            ("auto_archive_duration", "Hide After Inactivity"),
        ):
            old, new = getattr(before, attr), getattr(after, attr)
            if old != new:
                lines.append(f"**{label}**: {fmt(old)} {ARROW} {fmt(new)}")
        old_tags, new_tags = set(before.applied_tags), set(after.applied_tags)
        if old_tags != new_tags:
            lines.append(f"**Tags**: {fmt([t.name for t in old_tags])} {ARROW} {fmt([t.name for t in new_tags])}")
        if not lines:
            return
        view = card("thread_update", "Thread Updated", f"{after.mention} was updated", "\n".join(lines))
        await self.emit(after.guild, "thread_update", view, channel=after)

    @commands.Cog.listener()
    async def on_raw_thread_delete(self, payload: discord.RawThreadDeleteEvent):
        guild = self.bot.get_guild(payload.guild_id)
        if guild is None:
            return
        name = f"**{payload.thread.name}**" if payload.thread else f"`{payload.thread_id}`"
        view = card("thread_delete", "Thread Deleted", f"Thread {name} deleted in <#{payload.parent_id}>")
        parent = guild.get_channel(payload.parent_id)
        await self.emit(guild, "thread_delete", view, channel=parent)

    # ------------------------------------------------------------------
    # Invites
    # ------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite):
        if invite.guild is None or not isinstance(invite.guild, discord.Guild):
            return
        inviter = invite.inviter
        text = f"New Invite [`{invite.code}`](https://discord.gg/{invite.code}) created{by(inviter)}"
        view = card("invite_create", "Invite Created", text, user_id=inviter.id if inviter else None)
        await self.emit(invite.guild, "invite_create", view, members=[inviter], channel=invite.channel)

    @commands.Cog.listener()
    async def on_invite_delete(self, invite: discord.Invite):
        if invite.guild is None or not isinstance(invite.guild, discord.Guild):
            return
        where = f" for {invite.channel.mention}" if getattr(invite.channel, "mention", None) else ""
        view = card("invite_delete", "Invite Deleted", f"Invite `{invite.code}`{where} was deleted")
        await self.emit(invite.guild, "invite_delete", view, channel=invite.channel)

    # ------------------------------------------------------------------
    # AutoMod actions
    # ------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_automod_action(self, execution: discord.AutoModAction):
        guild = execution.guild
        kind_ = execution.action.type
        events = {
            discord.AutoModRuleActionType.block_message: ("automod_block", "Message Blocked", "blocked a message from"),
            discord.AutoModRuleActionType.send_alert_message: (
                "automod_alert",
                "Message Flagged",
                "flagged a message from",
            ),
            discord.AutoModRuleActionType.timeout: ("automod_timeout", "Member Timed Out", "timed out"),
        }
        if kind_ not in events:
            return
        event, title, verb = events[kind_]
        member = execution.member or guild.get_member(execution.user_id)
        channel = guild.get_channel_or_thread(execution.channel_id) if execution.channel_id else None
        where = f" in {channel.mention}" if channel else ""
        text = f"AutoMod {verb} <@{execution.user_id}>{where}"
        if kind_ is discord.AutoModRuleActionType.timeout and execution.action.duration:
            text += f"\n**Duration**: {int(execution.action.duration.total_seconds() // 60)} minutes"
        if execution.matched_keyword:
            text += f"\n**Keyword**: `{clip(execution.matched_keyword, 100)}`"
        content = f"**Message Content**\n{clip(execution.content)}" if execution.content else None
        view = card(event, title, text, content, user_id=execution.user_id)
        await self.emit(guild, event, view, members=[member], channel=channel)

    # ------------------------------------------------------------------
    # Community: scheduled events and stages
    # ------------------------------------------------------------------

    @staticmethod
    def _where(event: discord.ScheduledEvent) -> str:
        if event.channel:
            return event.channel.mention
        return clip(event.location or "Unknown", 100)

    @commands.Cog.listener()
    async def on_scheduled_event_create(self, event: discord.ScheduledEvent):
        text = (
            f"Event **{clip(event.name, 100)}** created{by(event.creator)}\n"
            f"**Starts**: {full_stamp(event.start_time)}\n**Where**: {self._where(event)}"
        )
        view = card("event_create", "Event Created", text, user_id=event.creator_id)
        await self.emit(event.guild, "event_create", view)

    @commands.Cog.listener()
    async def on_scheduled_event_update(self, before: discord.ScheduledEvent, after: discord.ScheduledEvent):
        lines = []
        for attr in ("name", "description", "start_time", "end_time", "status", "location", "channel"):
            old, new = getattr(before, attr), getattr(after, attr)
            if old != new:
                lines.append(f"**{attr.replace('_', ' ').title()}**: {fmt(old)} {ARROW} {fmt(new)}")
        if not lines:
            return
        view = card("event_update", "Event Updated", f"Event **{clip(after.name, 100)}** was updated", "\n".join(lines))
        await self.emit(after.guild, "event_update", view)

    @commands.Cog.listener()
    async def on_scheduled_event_delete(self, event: discord.ScheduledEvent):
        view = card("event_delete", "Event Deleted", f"Event **{clip(event.name, 100)}** was deleted")
        await self.emit(event.guild, "event_delete", view)

    @commands.Cog.listener()
    async def on_scheduled_event_user_add(self, event: discord.ScheduledEvent, user: discord.User):
        text = f"{user.mention} is interested in **{clip(event.name, 100)}**"
        await self.emit(
            event.guild, "event_join", card("event_join", "Event Join", text, user_id=user.id), members=[user]
        )

    @commands.Cog.listener()
    async def on_scheduled_event_user_remove(self, event: discord.ScheduledEvent, user: discord.User):
        text = f"{user.mention} is no longer interested in **{clip(event.name, 100)}**"
        view = card("event_leave", "Event Leave", text, user_id=user.id)
        await self.emit(event.guild, "event_leave", view, members=[user])

    @commands.Cog.listener()
    async def on_stage_instance_create(self, stage: discord.StageInstance):
        text = f"Stage **{clip(stage.topic, 100)}** started in {stage.channel.mention if stage.channel else 'a stage'}"
        await self.emit(stage.guild, "stage_start", card("stage_start", "Stage Started", text), channel=stage.channel)

    @commands.Cog.listener()
    async def on_stage_instance_update(self, before: discord.StageInstance, after: discord.StageInstance):
        if before.topic == after.topic and before.privacy_level == after.privacy_level:
            return
        lines = []
        if before.topic != after.topic:
            lines.append(f"**Topic**: {fmt(before.topic)} {ARROW} {fmt(after.topic)}")
        if before.privacy_level != after.privacy_level:
            lines.append(f"**Privacy**: {fmt(before.privacy_level)} {ARROW} {fmt(after.privacy_level)}")
        where = after.channel.mention if after.channel else "a stage"
        view = card("stage_update", "Stage Updated", f"The stage in {where} was updated", "\n".join(lines))
        await self.emit(after.guild, "stage_update", view, channel=after.channel)

    @commands.Cog.listener()
    async def on_stage_instance_delete(self, stage: discord.StageInstance):
        text = f"Stage **{clip(stage.topic, 100)}** ended in {stage.channel.mention if stage.channel else 'a stage'}"
        await self.emit(stage.guild, "stage_end", card("stage_end", "Stage Ended", text), channel=stage.channel)

    # ------------------------------------------------------------------
    # Everything with a moderator: the audit log
    # ------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_audit_log_entry_create(self, entry: discord.AuditLogEntry):
        handler = getattr(self, f"audit_{entry.action.name}", None)
        if handler is None:
            return
        try:
            await handler(entry, entry.guild, entry.user or entry.guild.get_member(entry.user_id or 0))
        except Exception:
            log.exception("Logging audit entry %s failed", entry.action.name)

    @staticmethod
    def _name(entry: discord.AuditLogEntry) -> str:
        name = getattr(entry.after, "name", None) or getattr(entry.before, "name", None)
        name = name or getattr(entry.target, "name", None)
        return clip(str(name), 100) if name else f"`{getattr(entry.target, 'id', 'unknown')}`"

    # Messages ---------------------------------------------------------

    async def _pin(self, entry, guild, mod, event, verb, title):
        channel = getattr(entry.extra, "channel", None)
        message_id = getattr(entry.extra, "message_id", None)
        where = f" in {channel.mention}" if channel else ""
        link = f"https://discord.com/channels/{guild.id}/{getattr(channel, 'id', 0)}/{message_id}"
        author = f" from <@{entry.target.id}>" if entry.target else ""
        text = f"{mod.mention if mod else 'Someone'} {verb} a [message]({link}){author}{where}"
        await self.emit(guild, event, card(event, title, text, user_id=getattr(mod, "id", None)), channel=channel)

    async def audit_message_pin(self, entry, guild, mod):
        await self._pin(entry, guild, mod, "message_pin", "pinned", "Message Pinned")

    async def audit_message_unpin(self, entry, guild, mod):
        await self._pin(entry, guild, mod, "message_unpin", "unpinned", "Message Unpinned")

    # Members ----------------------------------------------------------

    async def audit_member_update(self, entry, guild, mod):
        target = entry.target
        member = guild.get_member(target.id) if target else None
        if hasattr(entry.after, "nick") or hasattr(entry.before, "nick"):
            old, new = getattr(entry.before, "nick", None), getattr(entry.after, "nick", None)
            changer = "" if mod is None or mod.id == target.id else f" by {mod.mention}"
            view = card(
                "nickname_change",
                "Nickname Changed",
                f"<@{target.id}>'s nickname was changed{changer}",
                f"**Before**: {clip(old, 100) if old else 'None'}\n**After**: {clip(new, 100) if new else 'None'}",
                user_id=target.id,
            )
            await self.emit(guild, "nickname_change", view, members=[member or target])
        if hasattr(entry.after, "timed_out_until"):
            until = entry.after.timed_out_until
            if until:
                title = "Member Timed Out"
                text = f"<@{target.id}> timed out until <t:{int(until.timestamp())}> ({stamp(until, 'R')})"
            else:
                title, text = "Timeout Removed", f"<@{target.id}>'s timeout was removed"
            view = card(
                "member_timeout",
                title,
                text,
                moderator_block(mod),
                reason_block(entry.reason),
                user_id=target.id,
            )
            await self.emit(guild, "member_timeout", view, members=[member or target])

    async def audit_member_role_update(self, entry, guild, mod):
        target = entry.target
        added = getattr(entry.after, "roles", None) or []
        removed = getattr(entry.before, "roles", None) or []
        if not added and not removed:
            return
        lines = []
        if added:
            lines.append(f"<@{target.id}> was granted {fmt(added)}")
        if removed:
            lines.append(f"<@{target.id}> was removed from {fmt(removed)}")
        view = card(
            "member_roles",
            "Member Roles Updated",
            "\n".join(lines),
            moderator_block(mod),
            user_id=target.id,
        )
        await self.emit(guild, "member_roles", view, members=[guild.get_member(target.id) or target])

    async def audit_ban(self, entry, guild, mod):
        target = entry.target
        name = discord.utils.escape_markdown(getattr(target, "name", "") or str(target.id))
        view = card(
            "member_ban",
            "Member Banned",
            f"<@{target.id}> ({name}) was banned{by(mod)}",
            reason_block(entry.reason),
            user_id=target.id,
        )
        await self.emit(guild, "member_ban", view, members=[target])

    async def audit_unban(self, entry, guild, mod):
        target = entry.target
        name = discord.utils.escape_markdown(getattr(target, "name", "") or str(target.id))
        view = card(
            "member_unban",
            "Member Unbanned",
            f"<@{target.id}> ({name}) was unbanned{by(mod)}",
            reason_block(entry.reason),
            user_id=target.id,
        )
        await self.emit(guild, "member_unban", view, members=[target])

    async def audit_bot_add(self, entry, guild, mod):
        target = entry.target
        avatar = getattr(getattr(target, "display_avatar", None), "url", None)
        view = card("bot_add", "Bot Added", thumb(f"<@{target.id}> was added{by(mod)}", avatar), user_id=target.id)
        await self.emit(guild, "bot_add", view)

    # Roles ------------------------------------------------------------

    async def audit_role_create(self, entry, guild, mod):
        role = guild.get_role(entry.target.id)
        colour = getattr(entry.after, "colour", None) or getattr(entry.after, "color", None)
        mention = role.mention if role else f"**{self._name(entry)}**"
        view = card(
            "role_create",
            "Role Created",
            f"Role {mention} created{by(mod)}",
            f"**Name**\n{self._name(entry)}",
            f"**Color**\n{fmt(colour)}" if colour is not None else None,
            user_id=getattr(mod, "id", None),
            accent=(colour.value if colour is not None else 0) or 0x242429,
        )
        await self.emit(guild, "role_create", view)

    async def audit_role_update(self, entry, guild, mod):
        lines = diff_lines(entry)
        if not lines:
            return
        view = card(
            "role_update",
            "Role Updated",
            f"Role <@&{entry.target.id}> updated{by(mod)}",
            "\n".join(lines),
            user_id=getattr(mod, "id", None),
        )
        await self.emit(guild, "role_update", view)

    async def audit_role_delete(self, entry, guild, mod):
        view = card(
            "role_delete",
            "Role Deleted",
            f"Role **{self._name(entry)}** deleted{by(mod)}\n"
            f"Role was created at {full_stamp(discord.utils.snowflake_time(entry.target.id))}",
            user_id=getattr(mod, "id", None),
        )
        await self.emit(guild, "role_delete", view)

    # Channels ---------------------------------------------------------

    async def audit_channel_create(self, entry, guild, mod):
        channel = guild.get_channel(entry.target.id)
        mention = channel.mention if channel else f"**#{self._name(entry)}**"
        text = f"{kind(getattr(entry.after, 'type', None))} {mention} created{by(mod)}"
        await self.emit(
            guild, "channel_create", card("channel_create", "Channel Created", text, user_id=getattr(mod, "id", None))
        )

    async def audit_channel_update(self, entry, guild, mod):
        lines = diff_lines(entry)
        if not lines:
            return
        channel = guild.get_channel(entry.target.id)
        mention = channel.mention if channel else f"<#{entry.target.id}>"
        view = card(
            "channel_update",
            "Channel Updated",
            f"{kind(getattr(channel, 'type', None))} {mention} updated{by(mod)}",
            "\n".join(lines),
            user_id=getattr(mod, "id", None),
        )
        await self.emit(guild, "channel_update", view, channel=channel)

    async def audit_channel_delete(self, entry, guild, mod):
        created = full_stamp(discord.utils.snowflake_time(entry.target.id))
        text = (
            f"{kind(getattr(entry.before, 'type', None))} **#{self._name(entry)}** deleted{by(mod)}\n"
            f"Channel was created at {created}"
        )
        await self.emit(
            guild, "channel_delete", card("channel_delete", "Channel Deleted", text, user_id=getattr(mod, "id", None))
        )

    async def _overwrite(self, entry, guild, mod, event, title, verb):
        target = entry.extra
        who = getattr(target, "mention", None)
        if who is None and target is not None:
            who = f"<@{target.id}>" if getattr(target, "type", None) is discord.Member else f"<@&{target.id}>"
        who = who or "someone"
        channel = guild.get_channel(entry.target.id)
        mention = channel.mention if channel else f"<#{entry.target.id}>"
        lines = overwrite_changes(entry) if event != "permission_delete" else []
        view = card(
            event,
            title,
            f"Channel permissions {mention} for {who} {verb}{by(mod)}",
            "**Permissions Updated**\n" + "\n".join(lines) if lines else None,
            user_id=getattr(mod, "id", None),
        )
        await self.emit(guild, event, view, channel=channel)

    async def audit_overwrite_create(self, entry, guild, mod):
        await self._overwrite(entry, guild, mod, "permission_create", "Channel Permissions Created", "created")

    async def audit_overwrite_update(self, entry, guild, mod):
        await self._overwrite(entry, guild, mod, "permission_update", "Channel Permissions Updated", "updated")

    async def audit_overwrite_delete(self, entry, guild, mod):
        await self._overwrite(entry, guild, mod, "permission_delete", "Channel Permissions Deleted", "deleted")

    # Emojis and stickers ----------------------------------------------

    async def _asset(self, entry, guild, mod, event, title, verb, url=None):
        lines = diff_lines(entry, skip={"name"} if verb != "updated" else set())
        text = f"{title.split()[0]} **{self._name(entry)}** {verb}{by(mod)}"
        view = card(
            event,
            title,
            thumb(text, url),
            "\n".join(lines) if verb == "updated" and lines else None,
            user_id=getattr(mod, "id", None),
        )
        await self.emit(guild, event, view)

    @staticmethod
    def _emoji_url(entry) -> str:
        return f"https://cdn.discordapp.com/emojis/{entry.target.id}.png"

    async def audit_emoji_create(self, entry, guild, mod):
        await self._asset(entry, guild, mod, "emoji_create", "Emoji Created", "created", self._emoji_url(entry))

    async def audit_emoji_update(self, entry, guild, mod):
        await self._asset(entry, guild, mod, "emoji_update", "Emoji Updated", "updated", self._emoji_url(entry))

    async def audit_emoji_delete(self, entry, guild, mod):
        await self._asset(entry, guild, mod, "emoji_delete", "Emoji Deleted", "deleted")

    async def audit_sticker_create(self, entry, guild, mod):
        await self._asset(entry, guild, mod, "sticker_create", "Sticker Created", "created")

    async def audit_sticker_update(self, entry, guild, mod):
        await self._asset(entry, guild, mod, "sticker_update", "Sticker Updated", "updated")

    async def audit_sticker_delete(self, entry, guild, mod):
        await self._asset(entry, guild, mod, "sticker_delete", "Sticker Deleted", "deleted")

    # Server -----------------------------------------------------------

    async def audit_guild_update(self, entry, guild, mod):
        mod_id = getattr(mod, "id", None)
        if hasattr(entry.after, "vanity_url_code") or hasattr(entry.before, "vanity_url_code"):
            old = getattr(entry.before, "vanity_url_code", None)
            new = getattr(entry.after, "vanity_url_code", None)
            view = card(
                "vanity_change",
                "Vanity Changed",
                f"The server vanity was changed{by(mod)}",
                f"**Before**: {f'`{old}`' if old else 'None'}\n**After**: {f'`{new}`' if new else 'None'}",
                user_id=mod_id,
            )
            await self.emit(guild, "vanity_change", view)
        lines = diff_lines(entry, skip={"vanity_url_code"})
        if lines:
            view = card(
                "server_update", "Server Updated", f"The server was updated{by(mod)}", "\n".join(lines), user_id=mod_id
            )
            await self.emit(guild, "server_update", view)

    async def _simple(self, entry, guild, mod, event, title, text, *, changes=False):
        lines = diff_lines(entry) if changes else []
        view = card(event, title, text, "\n".join(lines) if lines else None, user_id=getattr(mod, "id", None))
        await self.emit(guild, event, view)

    async def audit_webhook_create(self, entry, guild, mod):
        channel = getattr(entry.after, "channel", None)
        where = f" in {fmt(channel)}" if channel else ""
        await self._simple(
            entry,
            guild,
            mod,
            "webhook_create",
            "Webhook Created",
            f"Webhook **{self._name(entry)}** created{where}{by(mod)}",
        )

    async def audit_webhook_update(self, entry, guild, mod):
        if not diff_lines(entry):
            return
        text = f"Webhook **{self._name(entry)}** updated{by(mod)}"
        await self._simple(entry, guild, mod, "webhook_update", "Webhook Updated", text, changes=True)

    async def audit_webhook_delete(self, entry, guild, mod):
        await self._simple(
            entry, guild, mod, "webhook_delete", "Webhook Deleted", f"Webhook **{self._name(entry)}** deleted{by(mod)}"
        )

    async def audit_integration_create(self, entry, guild, mod):
        text = f"Integration **{self._name(entry)}** added{by(mod)}"
        await self._simple(entry, guild, mod, "integration_create", "Integration Added", text)

    async def audit_integration_delete(self, entry, guild, mod):
        text = f"Integration **{self._name(entry)}** removed{by(mod)}"
        await self._simple(entry, guild, mod, "integration_delete", "Integration Removed", text)

    async def audit_soundboard_sound_create(self, entry, guild, mod):
        text = f"Sound **{self._name(entry)}** added{by(mod)}"
        await self._simple(entry, guild, mod, "soundboard_create", "Soundboard Sound Added", text)

    async def audit_soundboard_sound_update(self, entry, guild, mod):
        text = f"Sound **{self._name(entry)}** updated{by(mod)}"
        await self._simple(entry, guild, mod, "soundboard_update", "Soundboard Sound Updated", text, changes=True)

    async def audit_soundboard_sound_delete(self, entry, guild, mod):
        text = f"Sound **{self._name(entry)}** deleted{by(mod)}"
        await self._simple(entry, guild, mod, "soundboard_delete", "Soundboard Sound Deleted", text)

    # AutoMod rules ----------------------------------------------------

    async def audit_automod_rule_create(self, entry, guild, mod):
        text = f"AutoMod rule **{self._name(entry)}** created{by(mod)}"
        await self._simple(entry, guild, mod, "automod_rule_create", "AutoMod Rule Created", text)

    async def audit_automod_rule_update(self, entry, guild, mod):
        text = f"AutoMod rule **{self._name(entry)}** updated{by(mod)}"
        await self._simple(entry, guild, mod, "automod_rule_update", "AutoMod Rule Updated", text, changes=True)

    async def audit_automod_rule_delete(self, entry, guild, mod):
        text = f"AutoMod rule **{self._name(entry)}** deleted{by(mod)}"
        await self._simple(entry, guild, mod, "automod_rule_delete", "AutoMod Rule Deleted", text)

    # Onboarding -------------------------------------------------------

    ONBOARDING = {
        "onboarding_create": "Onboarding was set up",
        "onboarding_update": "Onboarding was updated",
        "onboarding_prompt_create": "An onboarding question was added",
        "onboarding_prompt_update": "An onboarding question was updated",
        "onboarding_prompt_delete": "An onboarding question was removed",
    }

    async def _onboarding(self, entry, guild, mod):
        text = f"{self.ONBOARDING[entry.action.name]}{by(mod)}"
        await self._simple(entry, guild, mod, "onboarding_update", "Onboarding Updated", text, changes=True)

    audit_onboarding_create = _onboarding
    audit_onboarding_update = _onboarding
    audit_onboarding_prompt_create = _onboarding
    audit_onboarding_prompt_update = _onboarding
    audit_onboarding_prompt_delete = _onboarding


async def setup(bot: commands.Bot):
    await bot.add_cog(ServerLogs(bot))
