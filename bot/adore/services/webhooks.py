"""Persistent log-webhook credential store.

Webhooks are addressable by (id, token) alone - that pair is all Discord needs
to execute one. So there is no reason to call ``channel.webhooks()`` before
every log message: we resolve the webhook once, persist the credentials, and
rebuild a client-side ``discord.Webhook`` object from them on every later send.
That turns a 2-request log write into a 1-request log write.

Lookup order:
    1. in-memory dict          (0 calls, survives until restart)
    2. Redis                   (0 Discord calls, survives restarts)
    3. Discord discovery       (channel.webhooks(), then create_webhook)

Credentials are invalidated when Discord tells us they are dead (401/404 on a
send) or when someone touches the channel's webhooks (on_webhooks_update).
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

import aiohttp
import discord

log = logging.getLogger("bloob.webhooks")

MessageChannel = discord.TextChannel | discord.Thread

DEFAULT_NAME = "bloob logs"

# Credentials do not expire on Discord's side, so keep them for a long time.
CRED_TTL = 7 * 24 * 60 * 60
# How long to remember "we cannot make a webhook here" (missing perms, hook cap).
MISS_TTL = 300

# Statuses that mean "these credentials are dead, stop reusing them".
# 403 is deliberately excluded: a permission error is not a missing webhook, and
# re-resolving would just burn a discovery call to fail the same way.
DEAD_STATUSES = (401, 404)

CredKey = tuple[int, str]


class WebhookStore:
    """Caches log webhook credentials and sends through partial webhooks."""

    def __init__(self, bot):
        self.bot = bot
        self._creds: dict[CredKey, tuple[int, str]] = {}
        self._misses: dict[CredKey, float] = {}
        self._locks: dict[CredKey, asyncio.Lock] = {}
        self._stored_at: dict[CredKey, float] = {}
        # guild_id -> channel_ids we hold credentials for, so guild-wide
        # invalidation does not have to guess.
        self._guilds: dict[int, set[int]] = {}
        # Names we have ever cached, so invalidate() can clear every variant
        # for a channel without running a Redis SCAN.
        self._names: set[str] = {DEFAULT_NAME}

    # ------------------------------------------------------------------ utils

    @staticmethod
    def _redis_key(channel_id: int, name: str) -> str:
        return f"logwebhook:{channel_id}:{name}"

    def _lock(self, key: CredKey) -> asyncio.Lock:
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    @staticmethod
    def _split(
        destination: MessageChannel,
    ) -> tuple[discord.TextChannel | None, discord.Thread | None]:
        """Split a destination into (parent text channel, thread or None)."""
        if isinstance(destination, discord.Thread):
            return destination.parent, destination
        if isinstance(destination, discord.TextChannel):
            return destination, None
        return None, None

    def _build(self, creds: tuple[int, str], channel: discord.TextChannel) -> discord.Webhook | None:
        """Rebuild a usable webhook object from credentials - no API call.

        ``client=`` attaches the bot's connection state and reuses the bot's
        existing aiohttp session, so there is nothing extra to close.
        """
        try:
            webhook = discord.Webhook.partial(creds[0], creds[1], client=self.bot)
        except (TypeError, AttributeError):
            # Bot not logged in yet: no internal session to borrow.
            return None

        # A partial webhook has no idea where it points, so webhook.guild and
        # webhook.channel return None - which silently breaks callers that use
        # them (embed variable replacement, log messages). Both are plain
        # attributes, so fill them from the channel we already resolved to keep
        # parity with a fetched webhook.
        webhook.channel_id = channel.id
        webhook.guild_id = channel.guild.id if channel.guild else None
        return webhook

    # ------------------------------------------------------------- credentials

    async def _load(self, key: CredKey) -> tuple[int, str] | None:
        cached = self._creds.get(key)
        if cached:
            return cached

        redis = getattr(self.bot, "redis", None)
        if not redis:
            return None

        data = await redis.get(self._redis_key(*key))
        if not isinstance(data, dict):
            return None

        webhook_id = data.get("id")
        token = data.get("token")
        if not webhook_id or not token:
            return None

        creds = (int(webhook_id), str(token))
        self._creds[key] = creds
        return creds

    async def _store(self, key: CredKey, webhook: discord.Webhook) -> None:
        if not webhook.token:
            return

        creds = (webhook.id, webhook.token)
        self._creds[key] = creds
        self._names.add(key[1])
        self._misses.pop(key, None)
        self._stored_at[key] = time.monotonic()
        if webhook.guild_id:
            self._guilds.setdefault(webhook.guild_id, set()).add(key[0])

        redis = getattr(self.bot, "redis", None)
        if redis:
            await redis.set(
                self._redis_key(*key),
                {"id": webhook.id, "token": webhook.token},
                ttl=CRED_TTL,
            )

    async def invalidate_guild(self, guild_id: int) -> None:
        """Forget every cached webhook for a guild we no longer serve.

        Only touches channels we actually cached, so leaving a 500-channel
        guild does not fire 500 pointless Redis deletes.
        """
        for channel_id in list(self._guilds.pop(guild_id, ())):
            await self.invalidate(channel_id)

    async def invalidate(self, channel_id: int, name: str | None = None) -> None:
        """Forget cached credentials for a channel (all names unless given)."""
        names = [name] if name else list(self._names)
        redis = getattr(self.bot, "redis", None)

        for n in names:
            key = (channel_id, n)
            self._creds.pop(key, None)
            self._misses.pop(key, None)
            self._stored_at.pop(key, None)
            if redis:
                await redis.delete(self._redis_key(*key))

    def recently_stored(self, channel_id: int, within: float = 5.0) -> bool:
        """True if we cached creds for this channel moments ago.

        Used to ignore the ``on_webhooks_update`` event our own create_webhook
        call triggers, so we don't invalidate what we just resolved.
        """
        for (cid, _), ts in self._stored_at.items():
            if cid == channel_id and (time.monotonic() - ts) < within:
                return True
        return False

    # ---------------------------------------------------------------- discovery

    async def _discover(self, channel: discord.TextChannel, name: str) -> discord.Webhook | None:
        """Find or create the named webhook. Costs 1-2 API calls."""
        try:
            for webhook in await channel.webhooks():
                if webhook.name != name:
                    continue
                if webhook.token:
                    return webhook
                # Ours by name but tokenless (created by another app/user):
                # unusable for execution, so replace it.
                try:
                    await webhook.delete()
                except discord.HTTPException:
                    pass

            avatar = None
            if self.bot.user and self.bot.user.display_avatar:
                try:
                    avatar = await self.bot.user.display_avatar.read()
                except (discord.HTTPException, OSError):
                    avatar = None

            return await channel.create_webhook(name=name, avatar=avatar)
        except (discord.Forbidden, discord.HTTPException, OSError, aiohttp.ClientError) as exc:
            log.debug("Webhook discovery failed for channel %s: %s", channel.id, exc)
            return None

    # ------------------------------------------------------------------ resolve

    async def resolve(
        self,
        destination: MessageChannel,
        *,
        name: str = DEFAULT_NAME,
        refresh: bool = False,
    ) -> tuple[discord.Webhook | None, discord.Thread | None]:
        """Return (webhook, thread) for a log destination.

        Hits Discord only on a cold cache or after an invalidation.
        """
        channel, thread = self._split(destination)
        if channel is None:
            return None, None

        key: CredKey = (channel.id, name)
        self._names.add(name)

        if refresh:
            await self.invalidate(channel.id, name)
        else:
            creds = await self._load(key)
            if creds:
                webhook = self._build(creds, channel)
                if webhook:
                    return webhook, thread

            missed_at = self._misses.get(key)
            if missed_at and (time.monotonic() - missed_at) < MISS_TTL:
                return None, thread

        async with self._lock(key):
            # Another task may have resolved it while we waited.
            if not refresh:
                creds = await self._load(key)
                if creds:
                    webhook = self._build(creds, channel)
                    if webhook:
                        return webhook, thread

            webhook = await self._discover(channel, name)
            if not webhook or not webhook.token:
                self._misses[key] = time.monotonic()
                return None, thread

            await self._store(key, webhook)
            return webhook, thread

    # --------------------------------------------------------------- dispatch

    async def dispatch(
        self,
        destination: MessageChannel,
        sender: Callable[[discord.Webhook, discord.Thread | None], Awaitable],
        *,
        name: str = DEFAULT_NAME,
    ):
        """Run ``sender(webhook, thread)``, re-resolving once if creds are dead.

        This is where invalidation actually happens: cached credentials stay
        cached until a send proves they are gone.
        """
        webhook, thread = await self.resolve(destination, name=name)
        if not webhook:
            return None

        try:
            return await sender(webhook, thread)
        except discord.HTTPException as exc:
            if exc.status == 429:
                # discord.py retried this internally and still gave up, so the
                # log entry is being dropped. Surface it: this means the
                # webhook's send budget is genuinely exhausted.
                log.warning(
                    "Webhook for %s exhausted its rate limit; log entry dropped",
                    destination.id,
                )
                return None
            if exc.status not in DEAD_STATUSES:
                log.debug("Webhook send failed for %s: %s", destination.id, exc)
                return None
        except (OSError, aiohttp.ClientError) as exc:
            log.debug("Webhook transport error for %s: %s", destination.id, exc)
            return None

        # Dead credentials: drop them, rebuild, try once more.
        webhook, thread = await self.resolve(destination, name=name, refresh=True)
        if not webhook:
            return None

        try:
            return await sender(webhook, thread)
        except (discord.HTTPException, OSError, aiohttp.ClientError) as exc:
            log.warning("Webhook retry failed for %s: %s", destination.id, exc)
            return None

    async def send(
        self,
        destination: MessageChannel,
        *,
        name: str = DEFAULT_NAME,
        **kwargs,
    ):
        """Convenience wrapper around :meth:`dispatch` for plain sends."""

        async def sender(webhook: discord.Webhook, thread: discord.Thread | None):
            payload = dict(kwargs)
            if isinstance(thread, discord.Thread):
                payload["thread"] = thread
            # A failed attempt leaves file pointers at EOF, so rewind before
            # every attempt or a retry would upload empty files.
            for value in (payload.get("file"), *(payload.get("files") or ())):
                if isinstance(value, discord.File):
                    value.reset(seek=True)
            return await webhook.send(**payload)

        return await self.dispatch(destination, sender, name=name)
