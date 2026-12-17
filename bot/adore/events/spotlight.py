import logging
from collections import defaultdict

import discord
from commands.utility._spotlight_ui import (
    CONTEXT_MESSAGE_LIMIT,
    SpotlightMessage,
    build_spotlight_dm,
    get_keyword_pattern,
    invalidate_keyword_patterns,
)
from discord.ext import commands

log = logging.getLogger("bloob.spotlight")


class SpotlightIndex:
    __slots__ = ("by_guild_keyword",)

    def __init__(self) -> None:
        self.by_guild_keyword: dict[tuple[int, str], list[int]] = {}

    @property
    def active(self) -> bool:
        return bool(self.by_guild_keyword)


class SpotlightEvents(commands.Cog):
    """DM users when a spotlight keyword is used in a shared server."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._ignore_cache: dict[int, dict[str, set[int]]] = {}
        self._spotlight_index: SpotlightIndex | None = None

    async def _get_spotlight_index(self) -> SpotlightIndex:
        if self._spotlight_index is not None:
            return self._spotlight_index

        rows = await self.bot.usersdb.get_all_spotlights()
        by_guild_keyword: dict[tuple[int, str], list[int]] = defaultdict(list)
        for row in rows:
            guild_id = int(row["guild_id"])
            keyword = row["keyword"]
            by_guild_keyword[(guild_id, keyword)].append(int(row["user_id"]))
            get_keyword_pattern(keyword)

        index = SpotlightIndex()
        index.by_guild_keyword = dict(by_guild_keyword)
        self._spotlight_index = index
        return index

    def invalidate_spotlight_cache(self, keyword: str | None = None) -> None:
        self._spotlight_index = None
        invalidate_keyword_patterns(keyword)

    async def _get_ignores(self, user_id: int) -> dict[str, set[int]]:
        cached = self._ignore_cache.get(user_id)
        if cached is not None:
            return cached

        rows = await self.bot.usersdb.get_spotlight_ignores(str(user_id))
        ignores = {"member": set(), "channel": set(), "role": set()}
        for row in rows:
            target_type = row.get("target_type")
            target_id = row.get("target_id")
            if target_type in ignores and target_id is not None:
                ignores[target_type].add(int(target_id))

        self._ignore_cache[user_id] = ignores
        return ignores

    def invalidate_ignore_cache(self, user_id: int | None = None):
        if user_id is None:
            self._ignore_cache.clear()
        else:
            self._ignore_cache.pop(user_id, None)

    def _is_ignored(
        self,
        ignores: dict[str, set[int]],
        message: discord.Message,
    ) -> bool:
        if message.author.id in ignores["member"]:
            return True
        if message.channel.id in ignores["channel"]:
            return True
        role_ids = {role.id for role in message.author.roles}
        if role_ids.intersection(ignores["role"]):
            return True
        return False

    def _to_spotlight_message(self, message: discord.Message) -> SpotlightMessage:
        return SpotlightMessage(
            message_id=message.id,
            author_name=message.author.name,
            content=message.content or "",
            created_at=message.created_at,
            jump_url=message.jump_url,
        )

    def _include_in_context(self, message: discord.Message) -> bool:
        return not message.author.bot and bool(message.content)

    async def _gather_context_messages(
        self,
        message: discord.Message,
    ) -> list[SpotlightMessage]:
        """Return the trigger message plus recent channel messages for context."""
        collected: list[discord.Message] = []

        if self._include_in_context(message):
            collected.append(message)

        if len(collected) < CONTEXT_MESSAGE_LIMIT:
            try:
                async for hist_msg in message.channel.history(
                    limit=50,
                    before=message,
                ):
                    if not self._include_in_context(hist_msg):
                        continue
                    collected.append(hist_msg)
                    if len(collected) >= CONTEXT_MESSAGE_LIMIT:
                        break
            except (discord.Forbidden, discord.HTTPException):
                pass

        collected.reverse()
        return [self._to_spotlight_message(msg) for msg in collected]

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild or message.author.bot or not message.content:
            return

        if await self.bot.system.isblacklisteduser(str(message.author.id)):
            return

        index = await self._get_spotlight_index()
        if not index.active:
            return

        notified: set[int] = set()
        content = message.content
        guild_id = message.guild.id

        for (watch_guild_id, keyword), watcher_ids in index.by_guild_keyword.items():
            if watch_guild_id != guild_id:
                continue
            if not get_keyword_pattern(keyword).search(content):
                continue

            for watcher_id in watcher_ids:
                if watcher_id in notified:
                    continue
                if watcher_id == message.author.id:
                    continue

                watcher = message.guild.get_member(watcher_id)
                if not watcher:
                    try:
                        watcher = await message.guild.fetch_member(watcher_id)
                    except (discord.NotFound, discord.HTTPException):
                        continue

                perms = message.channel.permissions_for(watcher)
                if not perms.read_messages or not perms.read_message_history:
                    continue

                if await self.bot.system.isblacklisteduser(str(watcher_id)):
                    continue

                ignores = await self._get_ignores(watcher_id)
                if self._is_ignored(ignores, message):
                    continue

                context_messages = await self._gather_context_messages(message)
                if not context_messages:
                    continue

                view = build_spotlight_dm(
                    guild=message.guild,
                    keyword=keyword,
                    messages=context_messages,
                )
                try:
                    await watcher.send(
                        view=view,
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
                    notified.add(watcher_id)
                except discord.Forbidden:
                    pass
                except discord.HTTPException as exc:
                    log.warning("Failed to DM spotlight to %s: %s", watcher_id, exc)


async def setup(bot: commands.Bot):
    await bot.add_cog(SpotlightEvents(bot))
