"""One stats card in the logs server's stats channel (STATS_CHANNEL_ID), edited every 10 minutes.

Same look as the other log cards (scripts/logcard.py): `### icon Title`, a divider, a summary line,
**bold-label** blocks and a small footer. The card is found again after a restart (bloob's newest message
in the channel), so the channel only ever has the one message.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import time

import discord
from discord.ext import commands, tasks
from embeds.components import ALLOWED_MENTIONS, separator, text
from utils.constants import STATS_CHANNEL_ID, emote

log = logging.getLogger(__name__)

EVERY = 10  # minutes
TITLE = "bloob Stats"


def _gb(kb: float) -> str:
    return f"{kb / 1024 / 1024:.1f} GB"


async def _cpu_percent() -> float | None:
    """CPU use over one second, from /proc/stat (the container sees the whole server's)."""

    def read() -> tuple[int, int]:
        with open("/proc/stat") as f:
            values = [int(v) for v in f.readline().split()[1:]]
        idle = values[3] + (values[4] if len(values) > 4 else 0)
        return idle, sum(values)

    try:
        idle1, total1 = read()
        await asyncio.sleep(1)
        idle2, total2 = read()
    except (OSError, ValueError, IndexError):
        return None
    total = total2 - total1
    return 100 * (1 - (idle2 - idle1) / total) if total > 0 else None


def _memory() -> tuple[float, float] | None:
    """(used, total) in kB from /proc/meminfo."""
    try:
        info = {}
        with open("/proc/meminfo") as f:
            for line in f:
                key, _, rest = line.partition(":")
                info[key] = int(rest.split()[0])
        return info["MemTotal"] - info["MemAvailable"], info["MemTotal"]
    except (OSError, KeyError, ValueError, IndexError):
        return None


class StatsCard(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.started = int(time.time())
        self.message_id: int | None = None
        self.update.start()

    def cog_unload(self):
        self.update.cancel()

    async def _site_numbers(self) -> dict[str, int] | None:
        try:
            row = await self.bot.pg.fetchrow(
                """
                SELECT
                  (SELECT COUNT(*) FROM bloob_status.users) AS accounts,
                  (SELECT COUNT(*) FROM bloob_status.users WHERE created_at > now() - interval '24 hours') AS new,
                  (SELECT COUNT(*) FROM bloob_status.presences WHERE enabled) AS statuses,
                  (SELECT COUNT(*) FROM bloob_status.presences WHERE enabled AND online) AS online,
                  (SELECT COUNT(*) FROM bloob_status.users WHERE app_installed_at IS NOT NULL) AS installs,
                  (SELECT COUNT(*) FROM guild_command_log WHERE used_at > now() - interval '24 hours') AS commands
                """
            )
        except Exception as e:
            log.warning("stats card: couldn't read the numbers: %s", e)
            return None
        return dict(row) if row else None

    async def build(self) -> discord.ui.LayoutView:
        guilds = self.bot.guilds
        members = sum(g.member_count or 0 for g in guilds)
        ping = round(self.bot.latency * 1000) if self.bot.latency == self.bot.latency else None  # NaN before ready
        site = await self._site_numbers()

        summary = f"**{len(guilds):,}** servers • **{members:,}** members"
        if site:
            summary += f" • **{site['accounts']:,}** bloob.lol accounts"

        bot_lines = [f"**Servers**: {len(guilds):,}", f"**Members**: {members:,}"]
        if ping is not None:
            bot_lines.append(f"**Ping**: {ping} ms")
        bot_lines.append(f"**In voice**: {len(self.bot.voice_clients):,}")
        bot_lines.append(f"**Up since**: <t:{self.started}:R>")
        blocks = [("bloob", "\n".join(bot_lines))]

        if site:
            blocks.append(
                (
                    "bloob.lol",
                    f"**Accounts**: {site['accounts']:,} (+{site['new']:,} today)\n"
                    f"**Statuses on**: {site['statuses']:,}\n"
                    f"**Showing now**: {site['online']:,}\n"
                    f"**bloob presence installs**: {site['installs']:,}",
                )
            )
            blocks.append(("Last 24 Hours", f"**Commands used**: {site['commands']:,}"))

        server_lines = []
        cpu = await _cpu_percent()
        if cpu is not None:
            server_lines.append(f"**CPU**: {cpu:.0f}%")
        mem = _memory()
        if mem:
            used, total = mem
            server_lines.append(f"**Memory**: {_gb(used)} of {_gb(total)} ({used / total:.0%})")
        try:
            disk = shutil.disk_usage("/")
            server_lines.append(
                f"**Disk**: {disk.used / 1024**3:.0f} GB of {disk.total / 1024**3:.0f} GB ({disk.used / disk.total:.0%})"
            )
        except OSError:
            pass
        if server_lines:
            blocks.append(("Server", "\n".join(server_lines)))

        now = int(time.time())
        items: list[discord.ui.Item] = [text(f"### {emote.log_stats} {TITLE}"), separator(), text(summary)]
        items.extend(text(f"**{label}**\n{value}") for label, value in blocks)
        items.append(text(f"-# Updated every {EVERY} minutes • next <t:{now + EVERY * 60}:R> • <t:{now}:f>"))
        layout = discord.ui.LayoutView(timeout=None)
        layout.add_item(discord.ui.Container(*items))
        return layout

    async def _find_card(self, channel: discord.TextChannel) -> int | None:
        me = self.bot.user
        async for message in channel.history(limit=15):
            if me and message.author.id == me.id and TITLE in str(message.components):
                return message.id
        return None

    @tasks.loop(minutes=EVERY)
    async def update(self):
        channel = self.bot.get_channel(STATS_CHANNEL_ID)
        if not isinstance(channel, discord.TextChannel):
            return
        layout = await self.build()
        try:
            if self.message_id is None:
                self.message_id = await self._find_card(channel)
            if self.message_id is not None:
                try:
                    await channel.get_partial_message(self.message_id).edit(view=layout)
                    return
                except discord.NotFound:
                    self.message_id = None
            message = await channel.send(view=layout, allowed_mentions=ALLOWED_MENTIONS)
            self.message_id = message.id
        except discord.HTTPException as e:
            log.warning("stats card: couldn't post or edit: %s", e)

    @update.before_loop
    async def before_update(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(StatsCard(bot))
