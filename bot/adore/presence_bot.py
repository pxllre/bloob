"""bloob presence: a second, small bot with only /presence (app PRESENCE_APP_ID).

It's installed as a user app (and can be added to servers), so /presence works in DMs, group chats
and any server, even ones bloob isn't in. It runs the same commands as the main bot
(commands/utility/presence.py), posts the templates channel (events/template_feed.py) and welcomes new
bloob.lol accounts in DMs (events/welcome_dm.py), with nothing else loaded: no database, no prefix commands, no gateway intents. Run by the `presence` compose service; off without PRESENCE_BOT_TOKEN.
"""

import asyncio
import logging
import os

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv
from utils import constants

load_dotenv()
log = logging.getLogger("presence_bot")

# The main bot's emojis live in its servers, which this bot isn't in: use the copies on this app.
APP_EMOJIS = {
    "bloob": "<a:bloob:1576881249514033242>",
    "overview": "<a:bloob:1576881249514033242>",
    "approve": "<a:success:1576881252210835508>",
    "warn": "<a:warn:1576881255923064834>",
    "deny": "<a:deny:1576881260457099385>",
    "info": "<a:info:1576881265033093192>",
    "pencil": "<:pencil:1576881270263251145>",
    "enabled": "<:enabled:1576881274940039339>",
    "disabled": "<:disabled:1576881278681096303>",
    "toggle_on": "<:enabled:1576881274940039339>",
    "toggle_off": "<:disabled:1576881278681096303>",
}
# before the commands (and the embed helpers they import) read them
for name, markup in APP_EMOJIS.items():
    setattr(constants.emote, name, markup)


class PresenceBot(commands.Bot):
    private_replies = False  # /presence edit, presets and doctor are posted for everyone to see

    def __init__(self) -> None:
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=discord.Intents.none(),
            help_command=None,
            activity=discord.CustomActivity(name="bloob.lol"),  # the same status as the main bot (events/presence.py)
        )
        # the embed helpers ask the database for a server's colour; this bot has none, so it's bloob's
        self.guildsdb = None

    async def setup_hook(self) -> None:
        await self.load_extension("commands.utility.presence")
        await self.load_extension("events.template_feed")  # the bloob server's templates channel
        await self.load_extension("events.welcome_dm")  # a short DM to new bloob.lol accounts
        from events.ready import sync_global  # after the emoji swap above, like the commands

        synced = await sync_global(self)  # keeps the Activity's Entry Point command (it opens bloob.lol)
        log.info("synced %s commands: %s", len(synced), ", ".join(c["name"] for c in synced))

    async def on_ready(self) -> None:
        log.info("bloob presence is online as %s", self.user)

    async def on_command_error(self, ctx: commands.Context, error: commands.CommandError) -> None:
        log.error("/%s failed", ctx.command, exc_info=error)
        text = f"{constants.emote.warn} Something went wrong. Try again, or ask in {constants.SUPPORT_INVITE_URL}"
        try:
            await ctx.send(text, ephemeral=True)
        except discord.HTTPException:
            pass


async def main() -> None:
    token = os.getenv("PRESENCE_BOT_TOKEN", "").strip()
    if not token:
        log.warning("PRESENCE_BOT_TOKEN isn't set; bloob presence stays off")
        while True:
            await asyncio.sleep(3600)
    async with PresenceBot() as bot:
        bot.tree.on_error = on_tree_error
        await bot.start(token)


async def on_tree_error(interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
    log.error("app command failed", exc_info=error)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    asyncio.run(main())
