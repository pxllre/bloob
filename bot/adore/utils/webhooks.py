"""Posting a message as somebody other than the bot.

A webhook is the only way to override the author of a message, so anything that
wants to speak as a member goes through here. That costs the bot **Manage
Webhooks** in the channel; without it there is nothing this module can do and
every call reports failure rather than raising.

One webhook is kept per *channel*, per name, so a busy feature does not create a
webhook per post and does not walk into Discord's per-channel ceiling. The cache
is the only state: it is keyed by channel, not by message or by member, so it
does not grow with how much gets posted.

Threads have no webhooks of their own. They borrow the parent channel's and are
addressed with the ``thread=`` argument at send time, which is why every lookup
resolves to the parent first.
"""

from __future__ import annotations

import logging
import re

import discord

log = logging.getLogger("bloob.webhooks")

# Discord's per-channel webhook ceiling.
MAX_CHANNEL_WEBHOOKS = 15

# Discord rejects a webhook username containing either of these. A zero width
# space between the first two letters keeps the name readable while getting it
# past that check.
BANNED_NAMES = re.compile(r"clyde|discord", re.IGNORECASE)

# Discord's cap on a webhook username.
MAX_USERNAME = 80


def parent_channel(channel: discord.abc.GuildChannel) -> discord.abc.GuildChannel:
    """The channel that actually owns a webhook. A thread's is its parent."""
    return channel.parent if isinstance(channel, discord.Thread) else channel


def sanitize_username(name: str | None) -> str:
    """A name Discord will accept as a webhook username.

    Takes a plain string rather than a member, because the caller may only have a
    name recorded earlier: the person it belonged to can have left by then.
    """
    name = (name or "").strip()
    name = BANNED_NAMES.sub(lambda m: m.group(0)[0] + "\u200b" + m.group(0)[1:], name)
    return name[:MAX_USERNAME] or "member"


def webhook_username(user: discord.Member | discord.User) -> str:
    """As :func:`sanitize_username`, for someone still in front of us."""
    return sanitize_username(getattr(user, "display_name", None) or getattr(user, "name", None))


def can_post(channel: discord.abc.GuildChannel, me: discord.Member | None) -> bool:
    """Whether a webhook post into ``channel`` can be attempted at all.

    Checked before doing any work so a caller can say why nothing happened
    instead of failing silently. The ``create_webhook`` test covers channel types
    that hold messages but own no webhooks, where the permission bit alone would
    be misleading.
    """
    if me is None:
        return False
    parent = parent_channel(channel)
    if not hasattr(parent, "create_webhook"):
        return False
    return parent.permissions_for(me).manage_webhooks


class WebhookPoster:
    """A reusable webhook per channel, all sharing one name.

    Construct one per feature. Two features with different names get one webhook
    each per channel, which keeps them from renaming each other's and stays well
    inside :data:`MAX_CHANNEL_WEBHOOKS`.
    """

    def __init__(self, bot: discord.Client, name: str):
        self.bot = bot
        self.name = name
        # channel id -> webhook, so a burst of posts costs one lookup.
        self._webhooks: dict[int, discord.Webhook] = {}

    async def webhook(self, channel: discord.abc.GuildChannel, skip: set[int] | None = None) -> discord.Webhook | None:
        """Our webhook for a channel, creating it the first time.

        ``skip`` holds ids already known to be dead, so a retry after a 404
        cannot pick the same one back off a list that has not caught up yet.
        """
        parent = parent_channel(channel)
        skip = skip or set()

        cached = self._webhooks.get(parent.id)
        if cached is not None and cached.id not in skip:
            return cached

        try:
            hooks = await parent.webhooks()
        except (discord.Forbidden, discord.HTTPException) as exc:
            log.warning("cannot list webhooks in %s: %s", parent.id, exc)
            return None

        hook = discord.utils.find(
            lambda w: w.name == self.name and w.user == self.bot.user and w.id not in skip,
            hooks,
        )

        if hook is None:
            if len(hooks) >= MAX_CHANNEL_WEBHOOKS:
                log.warning("channel %s is at the webhook limit", parent.id)
                return None
            try:
                hook = await parent.create_webhook(name=self.name)
            except (discord.Forbidden, discord.HTTPException) as exc:
                log.warning("cannot create a webhook in %s: %s", parent.id, exc)
                return None

        self._webhooks[parent.id] = hook
        return hook

    async def send(
        self,
        channel: discord.abc.GuildChannel,
        *,
        username: str,
        avatar_url: str | None = None,
        **kwargs,
    ) -> bool:
        """Post as ``username``. False when it could not be delivered.

        Extra keyword arguments go straight to :meth:`discord.Webhook.send`, so
        content, embeds and allowed_mentions are the caller's to decide. Callers
        that want mentions to fire have to say so: nothing is assumed here.
        """
        payload: dict = dict(kwargs)
        payload["username"] = username
        if avatar_url:
            payload["avatar_url"] = avatar_url
        # wait=False returns as soon as Discord accepts the request instead of
        # waiting for the created message to come back. Errors still raise either
        # way. A caller that needs the message can pass wait=True.
        payload.setdefault("wait", False)
        if isinstance(channel, discord.Thread):
            payload["thread"] = channel

        parent_id = parent_channel(channel).id
        dead: set[int] = set()

        for attempt in (1, 2):
            hook = await self.webhook(channel, dead)
            if hook is None:
                return None if payload.get("wait") else False
            try:
                res = await hook.send(**payload)
                self._webhooks[parent_id] = hook
                return res if payload.get("wait") else True
            except discord.NotFound:
                # Someone deleted the webhook out from under the cache. Remember
                # it as dead, drop the cache, and let the second pass make a new
                # one rather than find the same corpse again.
                dead.add(hook.id)
                self._webhooks.pop(parent_id, None)
                if attempt == 2:
                    return None if payload.get("wait") else False
            except (discord.Forbidden, discord.HTTPException) as exc:
                log.warning("%s send failed in %s: %s", self.name, channel.id, exc)
                return None if payload.get("wait") else False
        return None if payload.get("wait") else False
