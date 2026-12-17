"""Tells status.bloob.lol what bloob sees of its users: online or offline ("hide when I'm offline"),
whether their custom activity actually shows on their profile, in which of the servers bloob shares
with them it shows (a server's own privacy setting can hide it there), and whether they're in the
bloob server. The site's "Check why", its admin panel and /presence doctor explain it from this.

The status site hands over the IDs of everyone with the activity switched on, and this reports a
change only when one of those two things flips. Off unless STATUS_INTERNAL_URL and STATUS_INTERNAL_KEY
are set.
"""

import logging
import os

import aiohttp
import discord
from discord.ext import commands, tasks
from utils.constants import COMMUNITY_GUILD_ID

log = logging.getLogger(__name__)

WATCHLIST_SECONDS = 60
# servers listed per person (the bloob server first)
SHOWN_SERVERS = 5

# (online, card showing, in the bloob server, ((server name, card showing there), ...))
Seen = tuple[bool, bool, bool, tuple[tuple[str, bool], ...]]


class StatusWatch(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.base = os.getenv("STATUS_INTERNAL_URL", "").rstrip("/")
        self.key = os.getenv("STATUS_INTERNAL_KEY", "")
        app_id = os.getenv("STATUS_DISCORD_CLIENT_ID", "")
        self.app_id = int(app_id) if app_id.isdigit() else None
        self.watched: set[int] = set()
        # Last state reported per user, so a presence update from each shared server sends once.
        self.sent: dict[int, Seen] = {}
        self.session: aiohttp.ClientSession | None = None
        if self.enabled:
            self.refresh.start()

    @property
    def enabled(self) -> bool:
        return bool(self.base and self.key)

    def cog_unload(self):
        self.refresh.cancel()
        if self.session and not self.session.closed:
            self.bot.loop.create_task(self.session.close())

    def _session(self) -> aiohttp.ClientSession:
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(
                headers={"Authorization": f"Bearer {self.key}"},
                timeout=aiohttp.ClientTimeout(total=10),
            )
        return self.session

    def _shows_card(self, activities) -> bool:
        return any(getattr(a, "application_id", None) == self.app_id for a in activities)

    def _seen(self, user_id: int) -> Seen | None:
        """What bloob sees across every server it shares with them; None if it shares none.
        Discord only shows an activity in a server whose privacy settings allow it, so the card
        counts as showing when any shared server shows it."""
        support_id = COMMUNITY_GUILD_ID
        online = visible = in_support = found = False
        servers: list[tuple[bool, str, bool]] = []
        for guild in self.bot.guilds:
            member = guild.get_member(user_id)
            if member is None:
                continue
            found = True
            shows = self._shows_card(member.activities)
            online = online or member.status is not discord.Status.offline
            visible = visible or shows
            in_support = in_support or guild.id == support_id
            servers.append((guild.id != support_id, guild.name, shows))
        if not found:
            return None
        servers.sort(key=lambda s: s[0])
        return online, visible, in_support, tuple((name, shows) for _, name, shows in servers[:SHOWN_SERVERS])

    async def report_now(self, user_id: int) -> None:
        """Sends what bloob sees of one person straight away (for /presence doctor)."""
        state = self._seen(user_id)
        if state is not None:
            await self._send([(user_id, state)])

    async def _send(self, updates: list[tuple[int, Seen]]):
        if not updates or not self.enabled:
            return
        body = {
            "updates": [
                {
                    "user_id": str(uid),
                    "online": online,
                    "visible": visible,
                    "in_support": in_support,
                    "seen_in": [{"name": name, "visible": shows} for name, shows in servers],
                }
                for uid, (online, visible, in_support, servers) in updates
            ]
        }
        try:
            async with self._session().post(f"{self.base}/internal/presence", json=body) as resp:
                if resp.status != 200:
                    log.warning("status presence push failed: HTTP %s", resp.status)
                    return
        except (aiohttp.ClientError, TimeoutError) as e:
            log.warning("status presence push failed: %s", e)
            return
        for uid, state in updates:
            self.sent[uid] = state

    @tasks.loop(seconds=WATCHLIST_SECONDS)
    async def refresh(self):
        try:
            async with self._session().get(f"{self.base}/internal/watchlist") as resp:
                if resp.status != 200:
                    log.warning("status watchlist failed: HTTP %s", resp.status)
                    return
                data = await resp.json()
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            log.warning("status watchlist failed: %s", e)
            return

        ids = {int(i) for i in data.get("ids", []) if str(i).isdigit()}
        self.watched = ids
        self.sent = {uid: v for uid, v in self.sent.items() if uid in ids}

        # New people, and anyone whose state drifted while an update was missed.
        updates = []
        for uid in ids:
            state = self._seen(uid)
            if state is not None and self.sent.get(uid) != state:
                updates.append((uid, state))
        await self._send(updates)

    @refresh.before_loop
    async def before_refresh(self):
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_presence_update(self, before: discord.Member, after: discord.Member):
        # one event per shared server; after the cache has the new presence, look across all of them
        if after.id not in self.watched:
            return
        state = self._seen(after.id)
        if state is None or self.sent.get(after.id) == state:
            return
        await self._send([(after.id, state)])


async def setup(bot: commands.Bot):
    await bot.add_cog(StatusWatch(bot))
