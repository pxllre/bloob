from datetime import UTC, datetime

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.views import PageControls
from utils import slash
from utils.setup import emote, hybrid

IMAGE_EXTENSIONS = [".png", ".jpg", ".jpeg", ".gif", ".webp"]
QUIET = discord.AllowedMentions.none()


def clean_url(url: str) -> str:
    """Strip query params and convert media.discordapp.net to cdn.discordapp.com"""
    url = url.split("?")[0]
    return url.replace("media.discordapp.net", "cdn.discordapp.com")


def is_image(url: str) -> bool:
    return any(url.split("?")[0].lower().endswith(ext) for ext in IMAGE_EXTENSIONS)


def _when(data: dict) -> datetime:
    return datetime.fromisoformat(data["timestamp"]).replace(tzinfo=UTC)


def time_ago(data: dict) -> str:
    seconds = max(0, int((datetime.now(UTC) - _when(data)).total_seconds()))
    if seconds < 1:
        return "just now"
    if seconds < 60:
        return f"{seconds} second{'s' if seconds != 1 else ''} ago"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} minute{'s' if minutes != 1 else ''} ago"
    hours = minutes // 60
    return f"{hours} hour{'s' if hours != 1 else ''} ago"


def message_link(guild_id: int, channel_id: int, message_id) -> str:
    return f"https://discord.com/channels/{guild_id}/{channel_id}/{message_id}"


# ----------------------------------------------------------------------
# What each kind of snipe looks like
# ----------------------------------------------------------------------


def deleted_items(data: dict, index: int, total: int, guild_id: int, channel_id: int) -> list:
    items: list[discord.ui.Item] = [discord.ui.TextDisplay(f"### {emote.snipe} {data['author_name']}")]
    content = (data.get("content") or "").strip()
    if content:
        items.append(discord.ui.TextDisplay(content[:3800]))

    attachments = data.get("attachments") or []
    media = [url for url in attachments if is_image(url)] + list(data.get("stickers") or [])
    if media:
        items.append(discord.ui.MediaGallery(*(discord.MediaGalleryItem(media=url) for url in media[:10])))
    files = [url for url in attachments if not is_image(url)]
    if files:
        items.append(
            discord.ui.TextDisplay(" • ".join(f"[Attachment {n}]({url})" for n, url in enumerate(files[:5], 1)))
        )

    items.append(discord.ui.TextDisplay(f"-# Deleted {time_ago(data)} • {index + 1}/{total} messages"))
    return items


def edited_items(data: dict, index: int, total: int, guild_id: int, channel_id: int) -> list:
    before = (data.get("before") or "").strip() or "*empty*"
    after = (data.get("after") or "").strip()
    link = message_link(guild_id, channel_id, data.get("message_id"))
    # The edited text itself links to the message, unless it can't sit inside a link
    if after and len(after) <= 300 and not any(ch in after for ch in "\n[]"):
        edited = f"[{after}]({link})"
    else:
        edited = f"{after[:1800]}\n[Jump to message]({link})" if after else f"[Jump to message]({link})"
    return [
        discord.ui.TextDisplay(f"### {emote.snipe} {data['author_name']}"),
        discord.ui.TextDisplay(f"**Original Message**\n{before[:1800]}"),
        discord.ui.Separator(),
        discord.ui.TextDisplay(f"**Edited Message**\n{edited}"),
        discord.ui.TextDisplay(f"-# Edited {time_ago(data)} • {index + 1}/{total} edits"),
    ]


def reaction_items(data: dict, index: int, total: int, guild_id: int, channel_id: int) -> list:
    link = message_link(guild_id, channel_id, data.get("message_id"))
    unix = int(_when(data).timestamp())
    items = [
        discord.ui.TextDisplay(f"### {emote.snipe} {data['user_name']}"),
        discord.ui.TextDisplay(f"Reacted with {data['emoji']} on [message]({link}) <t:{unix}:R>"),
    ]
    if total > 1:
        items.append(discord.ui.TextDisplay(f"-# {index + 1}/{total} reactions"))
    return items


KINDS = {
    # kind: (fetch one, count, render, what it's called when there's none)
    "deleted": ("get_deleted_snipe", "get_deleted_snipe_count", deleted_items, "deleted message"),
    "edited": ("get_edited_snipe", "get_edited_snipe_count", edited_items, "edited message"),
    "reaction": ("get_reaction_snipe", "get_reaction_snipe_count", reaction_items, "removed reaction"),
}


class SnipeView(PageControls, discord.ui.LayoutView):
    """One snipe card with left / right / page / cancel controls."""

    def __init__(self, bot, kind: str, author_id: int, guild_id: int, channel_id: int, total: int):
        super().__init__(timeout=180)
        self.bot = bot
        self.kind = kind
        self.author_id = author_id
        self.guild_id = guild_id
        self.channel_id = channel_id
        self.total = total
        self.index = 0
        self.message: discord.Message | None = None

    async def fetch(self, index: int) -> dict | None:
        getter = getattr(self.bot.guildsdb, KINDS[self.kind][0])
        return await getter(str(self.guild_id), str(self.channel_id), index)

    def build(self, data: dict) -> None:
        self.clear_items()
        render = KINDS[self.kind][2]
        children = render(data, self.index, self.total, self.guild_id, self.channel_id)
        # A single removed reaction is just the line, like the layout it copies
        if self.kind != "reaction" or self.total > 1:
            children.append(discord.ui.ActionRow(*self.controls()))
        self.add_item(discord.ui.Container(*children))

    async def go(self, interaction: discord.Interaction, index: int) -> None:
        index = max(0, min(index, self.total - 1))
        data = await self.fetch(index)
        if not data:
            return await embeds.interaction_respond(interaction, "That one has **expired**", level="warn")
        self.index = index
        self.build(data)
        await interaction.response.edit_message(view=self, allowed_mentions=QUIET)


class Snipe(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return
        if not message.content and not message.attachments and not message.stickers:
            return

        content = message.content or ""
        attachments = [clean_url(a.url) for a in message.attachments]

        stickers = []
        for sticker in message.stickers:
            sticker_url = f"https://cdn.discordapp.com/stickers/{sticker.id}.png"
            if sticker.format.name == "lottie":
                sticker_url = f"https://cdn.discordapp.com/stickers/{sticker.id}.png?size=160"
            stickers.append(sticker_url)

        message_data = {
            "author_name": message.author.name,
            "author_avatar": message.author.display_avatar.url,
            "author_id": str(message.author.id),
            "content": content,
            "attachments": attachments,
            "stickers": stickers,
            "timestamp": datetime.utcnow().isoformat(),
            "image": attachments[0] if attachments and is_image(attachments[0]) else None,
            "reference_id": str(message.reference.message_id) if message.reference else None,
        }

        await self.bot.guildsdb.add_deleted_snipe(str(message.guild.id), str(message.channel.id), message_data)

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        if before.author.bot or not before.guild:
            return
        if before.content == after.content:
            return

        message_data = {
            "author_name": before.author.name,
            "author_avatar": before.author.display_avatar.url,
            "author_id": str(before.author.id),
            "before": before.content,
            "after": after.content,
            "message_id": str(after.id),
            "timestamp": datetime.utcnow().isoformat(),
        }

        await self.bot.guildsdb.add_edited_snipe(str(before.guild.id), str(before.channel.id), message_data)

    @commands.Cog.listener()
    async def on_reaction_remove(self, reaction: discord.Reaction, user: discord.User):
        if user.bot or not reaction.message.guild:
            return

        emoji_str = str(reaction.emoji)
        if isinstance(reaction.emoji, discord.PartialEmoji) or isinstance(reaction.emoji, discord.Emoji):
            emoji_url = reaction.emoji.url
        else:
            emoji_url = None

        reaction_data = {
            "user_name": user.name,
            "user_avatar": user.display_avatar.url,
            "user_id": str(user.id),
            "emoji": emoji_str,
            "emoji_url": emoji_url,
            "message_id": str(reaction.message.id),
            "message_content": reaction.message.content[:100] if reaction.message.content else None,
            "message_author": reaction.message.author.name,
            "timestamp": datetime.utcnow().isoformat(),
        }

        await self.bot.guildsdb.add_reaction_snipe(
            str(reaction.message.guild.id), str(reaction.message.channel.id), reaction_data
        )

    async def _show(self, ctx: commands.Context, kind: str, index: int | None, window: str):
        getter, counter, _, noun = KINDS[kind]
        guild_id, channel_id = ctx.guild.id, ctx.channel.id
        total = await getattr(self.bot.guildsdb, counter)(str(guild_id), str(channel_id))
        idx = max(0, (index or 1) - 1)
        data = await getattr(self.bot.guildsdb, getter)(str(guild_id), str(channel_id), idx) if total else None
        if not data:
            if idx and total:
                return await embeds.warn(ctx, f"There are only **{total}** to snipe here, pick **1** to **{total}**")
            return await embeds.warn(ctx, f"No **{noun}s** to snipe within the last **{window}**")

        view = SnipeView(self.bot, kind, ctx.author.id, guild_id, channel_id, max(total, idx + 1))
        view.index = idx
        view.build(data)
        view.message = await ctx.send(view=view, allowed_mentions=QUIET)

    @hybrid.command(
        name="snipe",
        aliases=["s"],
        description="Snipe the latest message that was deleted",
        syntax="/snipe message [index]",
        example="/snipe message 2",
        bot="none",
    )
    @commands.guild_only()
    @app_commands.describe(index="Which deleted message to view (1 = most recent)")
    async def snipe(self, ctx: commands.Context, index: int | None = 1):
        await self._show(ctx, "deleted", index, "2 hours")

    @hybrid.command(
        name="editsnipe",
        aliases=["es"],
        description="Snipe the latest message that was edited",
        syntax="/snipe edit [index]",
        example="/snipe edit 3",
        bot="none",
    )
    @commands.guild_only()
    @app_commands.describe(index="Which edited message to view (1 = most recent)")
    async def editsnipe(self, ctx: commands.Context, index: int | None = 1):
        await self._show(ctx, "edited", index, "2 hours")

    @hybrid.command(
        name="reactionsnipe",
        aliases=["rs"],
        description="Snipe the latest reaction that was removed",
        syntax="/snipe reaction [index]",
        example="/snipe reaction 2",
        bot="none",
    )
    @commands.guild_only()
    @app_commands.describe(index="Which removed reaction to view (1 = most recent)")
    async def reactionsnipe(self, ctx: commands.Context, index: int | None = 1):
        await self._show(ctx, "reaction", index, "5 minutes")

    @hybrid.command(
        name="clearsnipe",
        aliases=["cs"],
        description="Clear all results for reactions, edits and messages",
        syntax="/snipe clear",
        example="/snipe clear",
        permission="manage_messages",
        bot="none",
    )
    @commands.guild_only()
    async def clearsnipe(self, ctx: commands.Context):
        await self.bot.guildsdb.clear_snipes(str(ctx.guild.id), str(ctx.channel.id))
        await embeds.success(ctx, "Cleared all **sniped messages** in this channel")


async def setup(bot: commands.Bot):
    cog = Snipe(bot)
    slash.mount(
        bot,
        cog,
        "snipe",
        {
            "snipe": "message",
            "editsnipe": "edit",
            "reactionsnipe": "reaction",
            "clearsnipe": "clear",
        },
    )
    await bot.add_cog(cog)
