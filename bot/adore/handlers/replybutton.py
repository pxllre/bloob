"""Handles clicks on ``{button: reply && <text> && <label>}``.

The button posts ``<text>`` into the channel as the person who clicked it, using
their name and avatar, as plain text. One click per person per message; every
click after the first is silently swallowed.

Impersonating the clicker means a webhook, because that is the only way to
override the author of a message. That costs the bot **Manage Webhooks** in the
channel; without it the button does nothing.

Dispatched from ``on_interaction`` rather than a registered ``View``. The text
lives in the custom_id, so there is no fixed set of ids to register, and
discord.py's view store only routes interactions for views it knows about, which
after a restart is none of them.

Nothing is tracked per button or per message. A thousand greets cost the same
memory as one: the only in-memory state is a webhook per *channel*, held by the
shared poster in utils/webhooks.py, and the only stored state is a click row,
which exists to stop one person pressing twice. That is why a click costs one
database round trip and one HTTP request regardless of how many buttons are out
there.
"""

from __future__ import annotations

import logging
import random
from datetime import timedelta

import discord
from discord.ext import commands, tasks

try:
    from utils.constants import REPLY_PREFIX, reply_options
except ImportError:
    try:
        from handlers.embedparser import REPLY_PREFIX, reply_options
    except ImportError:
        REPLY_PREFIX = "bloob:reply:"

        def reply_options(text: str | None) -> list[str]:
            return [part.strip() for part in (text or "").split(",") if part.strip()]


from utils.webhooks import WebhookPoster, can_post, webhook_username

log = logging.getLogger("bloob.replybutton")

# Reused per channel so a busy button does not create a webhook per click. Its own
# name, not shared with any other feature, so nothing else can adopt or rename
# this webhook out from under the cache.
WEBHOOK_NAME = "bloob replies"

# User mentions resolve so a `{user.mention}` in the reply text is a real ping of
# the person the greet is about. Roles and @everyone stay off: a button any member
# can press must not be able to ring the whole server.
REPLY_MENTIONS = discord.AllowedMentions(everyone=False, roles=False, users=True)

# How long after a message its reply button keeps working.
#
# Not a performance measure: nothing is held per button, so an old button costs
# nothing to leave working. It is here to bound the click table, which is the one
# thing that does grow. Once a button can no longer be pressed, its click rows can
# never be read again, so PRUNE_EVERY deletes them.
#
# An hour is long enough that a greeting nobody sees within the hour was not going
# to be answered anyway, and short enough to keep the table to roughly one hour of
# clicks. It is one constant: shorten it if you want a tighter window.
REPLY_WINDOW = timedelta(hours=1)
PRUNE_EVERY = timedelta(minutes=30)


class ReplyButton(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Holds one webhook per channel, so a burst of clicks costs one lookup.
        # This is the only thing this cog keeps, and it is per channel, not per
        # button, so it does not grow with the number of greets sent.
        self._poster = WebhookPoster(bot, WEBHOOK_NAME)
        self._prune.start()

    def cog_unload(self) -> None:
        self._prune.cancel()

    # -------------------------------------------------------------------- prune
    @tasks.loop(seconds=PRUNE_EVERY.total_seconds())
    async def _prune(self) -> None:
        """Drop click rows for buttons that can no longer be pressed."""
        try:
            removed = await self.bot.guildsdb.prune_reply_clicks(int(REPLY_WINDOW.total_seconds()))
        except Exception:
            log.debug("reply click prune skipped", exc_info=True)
            return
        if removed:
            log.debug("pruned %s expired reply click(s)", removed)

    @_prune.before_loop
    async def _before_prune(self) -> None:
        try:
            await self.bot.wait_until_ready()
        except RuntimeError:
            # Not logged in. Happens under SKIP_DB=1, which loads every extension
            # to check it registers without ever connecting. Letting this escape
            # would kill the loop and report an unretrieved task exception.
            self._prune.cancel()

    # ------------------------------------------------------------------ webhooks
    async def _post(
        self,
        channel: discord.TextChannel | discord.Thread,
        member: discord.Member,
        text: str,
    ) -> discord.WebhookMessage | None:
        """Post ``text`` as ``member``. None when it could not be delivered."""
        res = await self._poster.send(
            channel,
            username=webhook_username(member),
            # Discord downloads this when posting; a 1024px animated one can be too big and comes out blank.
            avatar_url=member.display_avatar.replace(size=256).url,
            content=text,
            allowed_mentions=REPLY_MENTIONS,
            wait=True,
        )
        return res if isinstance(res, discord.Message) else None

    # ----------------------------------------------------------------- listener
    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type is not discord.InteractionType.component:
            return

        custom_id = (interaction.data or {}).get("custom_id") or ""
        if not custom_id.startswith(REPLY_PREFIX):
            return

        member = interaction.user
        channel = interaction.channel
        message = interaction.message

        if (
            interaction.guild is None
            or message is None
            or not isinstance(member, discord.Member)
            or not isinstance(channel, (discord.TextChannel, discord.Thread))
        ):
            return

        # Age comes out of the message id: a Discord snowflake carries its own
        # creation time, so an expired button is rejected with no lookup and no
        # stored state of any kind.
        age = discord.utils.utcnow() - discord.utils.snowflake_time(message.id)
        if age > REPLY_WINDOW:
            return await self._quiet(interaction, "that message is too old to reply to")

        if not can_post(channel, interaction.guild.me):
            return await self._quiet(interaction, "i need **manage webhooks** here to post that")

        # Acknowledged before any I/O. Everything above this line is arithmetic on
        # values already in memory, so the button stops spinning as fast as the
        # gateway allows.
        await self._ack(interaction)

        # One reply, or a comma separated set to choose between.
        payload = custom_id[len(REPLY_PREFIX) :]
        if payload.startswith("t:"):
            template_id = payload[2:]
            options = await self.bot.guildsdb.get_reply_template(template_id)
        else:
            # Fallback for legacy buttons with inline options
            options = reply_options(payload)

        text = random.choice(options) if options else ""
        if not text:
            return

        # Claimed before posting, so two fast clicks cannot both get through. The
        # claim is handed back below if the post then fails.
        try:
            first = await self.bot.guildsdb.claim_reply_click(message.id, member.id)
        except Exception:
            log.exception("failed to claim a reply click on message %s", message.id)
            return

        if not first:
            # Already used it, so there is nothing left to do.
            return

        # Post via webhook
        webhook_msg = await self._post(channel, member, text)
        if not webhook_msg:
            try:
                await self.bot.guildsdb.release_reply_click(message.id, member.id)
            except Exception:
                log.exception("failed to release a reply click on %s", message.id)
            return

        # Reward user with 120 coins
        try:
            await self.bot.economydb.add_wallet(member.id, 120)
        except Exception:
            log.exception("failed to reward coins for welcome reply button to user %s", member.id)

        # React with <:08_pinheart:1548047246635835433> to the webhook message
        REACTION_EMOJI_ID = 1548047246635835433
        REACTION_EMOJI_NAME = "08_pinheart"
        emoji = self.bot.get_emoji(REACTION_EMOJI_ID) or discord.PartialEmoji(
            name=REACTION_EMOJI_NAME, id=REACTION_EMOJI_ID, animated=False
        )
        try:
            await webhook_msg.add_reaction(emoji)
        except (discord.HTTPException, discord.Forbidden, discord.NotFound) as exc:
            log.warning("failed to add pinheart reaction to webhook message %s: %s", webhook_msg.id, exc)

    # ------------------------------------------------------------------ replies
    @staticmethod
    async def _ack(interaction: discord.Interaction) -> None:
        """Acknowledge without changing the message or showing anything."""
        try:
            if not interaction.response.is_done():
                await interaction.response.defer()
        except (discord.HTTPException, discord.InteractionResponded):
            pass

    @staticmethod
    async def _quiet(interaction: discord.Interaction, note: str) -> None:
        """Tell only the clicker something went wrong."""
        try:
            if not interaction.response.is_done():
                await interaction.response.send_message(note, ephemeral=True)
        except (discord.HTTPException, discord.InteractionResponded):
            pass


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ReplyButton(bot))
