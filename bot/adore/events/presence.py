import logging

import discord
from discord.ext import commands, tasks
from discord.gateway import DiscordWebSocket

log = logging.getLogger(__name__)


async def _identify_vr(self):
    payload = {
        "op": self.IDENTIFY,
        "d": {
            "token": self.token,
            "properties": {
                "os": "Discord VR",
                "browser": "Discord VR",
                "device": "Discord VR",
            },
            "compress": True,
            "large_threshold": 250,
        },
    }

    if self.shard_id is not None and self.shard_count is not None:
        payload["d"]["shard"] = [self.shard_id, self.shard_count]

    state = self._connection
    if state._activity is not None or state._status is not None:
        payload["d"]["presence"] = {
            "status": state._status,
            "game": state._activity,
            "since": 0,
            "afk": False,
        }

    if state._intents is not None:
        payload["d"]["intents"] = state._intents.value

    await self.send_as_json(payload)


DiscordWebSocket.identify = _identify_vr


class Presence(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.current = 0

        self.statuses = [
            "bloob.lol",
        ]

        self.statusloop.start()

    def cog_unload(self):
        self.statusloop.cancel()

    @tasks.loop(seconds=10)
    async def statusloop(self):
        status = self.statuses[self.current]

        try:
            await self.bot.change_presence(status=discord.Status.online, activity=discord.CustomActivity(name=status))
        except (ConnectionResetError, discord.ConnectionClosed):
            pass  # the gateway is reconnecting; the next tick sets it again
        except Exception:
            log.exception("statusloop failed")

        self.current = (self.current + 1) % len(self.statuses)

    @statusloop.before_loop
    async def beforestatusloop(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(Presence(bot))
