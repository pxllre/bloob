import aiohttp
import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.components import embed_items, layout_view
from utils import slash
from utils.setup import hybrid

ROLEPLAY_MENTIONS = discord.AllowedMentions(users=True)


class Roleplay(commands.Cog):
    """Roleplay commands with GIFs from OtakuGIFs"""

    # Map our roleplay actions to OtakuGIFs reaction names for actions that
    # don't share the same name. https://otakugifs.xyz/api
    OTAKU_MAP = {
        "angry": "angrystare",
        "bonk": "smack",
        "bully": "punch",
        "kill": "punch",
        "glomp": "nuzzle",
        "highfive": "brofist",
        "yeet": "smack",
    }

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _fetch_sfw_gif(self, action: str) -> str | None:
        """Fetch a SFW GIF URL from the OtakuGIFs API (nekos.best fallback)."""
        reaction = self.OTAKU_MAP.get(action, action)

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    "https://api.otakugifs.xyz/gif",
                    params={"reaction": reaction, "format": "gif"},
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        if data.get("url"):
                            return data["url"]
                    else:
                        print(f"[Roleplay] OtakuGIFs returned {resp.status} for {reaction}")
        except Exception as e:
            print(f"[Roleplay] OtakuGIFs API failed for {action} ({reaction}): {e}")

        # Fallback to nekos.best if OtakuGIFs is unavailable
        return await self._fetch_sfw_gif_nekos(action)

    async def _fetch_sfw_gif_nekos(self, action: str) -> str | None:
        """Fallback SFW GIF fetcher using nekos.best API v2."""
        nekos_actions = {
            "bite",
            "blush",
            "bored",
            "cry",
            "cuddle",
            "dance",
            "facepalm",
            "feed",
            "handhold",
            "happy",
            "highfive",
            "hug",
            "kiss",
            "laugh",
            "lurk",
            "nod",
            "nom",
            "nope",
            "pat",
            "peck",
            "poke",
            "pout",
            "punch",
            "shrug",
            "slap",
            "sleep",
            "smile",
            "smug",
            "stare",
            "think",
            "thumbsup",
            "tickle",
            "wave",
            "wink",
            "yeet",
        }

        if action in nekos_actions:
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(f"https://nekos.best/api/v2/{action}") as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            if data.get("results") and len(data["results"]) > 0:
                                return data["results"][0].get("url")
            except Exception as e:
                print(f"[Roleplay] Nekos.best API failed for {action}: {e}")

        fallback_mapping = {
            "headpat": "pat",
            "angry": "pout",
            "bonk": "punch",
            "bully": "punch",
            "kill": "punch",
            "glomp": "hug",
            "lick": "kiss",
        }

        if action in fallback_mapping:
            return await self._fetch_sfw_gif_nekos(fallback_mapping[action])

        return None

    async def _track_roleplay_interaction(self, user_id: str, target_id: str, action: str) -> int:
        """Track roleplay interaction and return count"""
        try:
            return await self.bot.usersdb.track_roleplay(user_id, target_id, action)
        except Exception as e:
            print(f"Failed to track roleplay interaction: {e}")
            return 1  # Return 1 as fallback

    async def _get_roleplay_count(self, user_id: str, target_id: str, action: str) -> int:
        """Get roleplay count between two users for a specific action"""
        try:
            return await self.bot.usersdb.get_roleplay_count(user_id, target_id, action)
        except Exception as e:
            print(f"Failed to get roleplay count: {e}")
            return 0  # Return 0 as fallback

    def _get_ordinal(self, num: int) -> str:
        """Convert number to ordinal form (1st, 2nd, 3rd, etc.)"""
        suffixes = ["th", "st", "nd", "rd"]
        value = num % 100
        return str(num) + (
            suffixes[(value - 20) % 10]
            if (value - 20) % 10 < 4 and value > 20
            else suffixes[value]
            if value < 4
            else suffixes[0]
        )

    async def _send_roleplay_view(
        self,
        ctx: commands.Context,
        description: str,
        gif_url: str,
        footer: str = None,
    ):
        embed = discord.Embed(
            description=description,
            color=await embeds.getcolor(ctx),
        )
        embed.set_image(url=gif_url)
        if footer:
            embed.set_footer(text=footer)
        await ctx.send(
            view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
            allowed_mentions=ROLEPLAY_MENTIONS,
        )

    async def _roleplay_self(self, ctx: commands.Context, action: str, label: str):
        try:
            gif_url = await self._fetch_sfw_gif(action)
            if not gif_url:
                return await embeds.deny(ctx, f"Failed to fetch {action} GIF! Please try again.")
            await self._send_roleplay_view(ctx, f"<@{ctx.author.id}> {label}", gif_url)
        except Exception as e:
            print(f"[Roleplay] {action} command failed: {e}")
            return await embeds.deny(ctx, f"Failed to {action}! Please try again later.")

    async def _roleplay_sfw(self, ctx: commands.Context, action: str, action_past_tense: str, user_input: str = None):
        """Handle a SFW roleplay command"""
        try:
            author = ctx.author

            if user_input:
                result = await self.bot.find.user(ctx, user_input)
                if not result.found:
                    return await embeds.warn(ctx, result.error)
                target_user = result.result
            else:
                target_user = author

            # Check if targeting bot
            if target_user.id == self.bot.user.id:
                return await ctx.send(view=embeds.interaction_card("Leave me alone!", level="warn"))

            gif_url = await self._fetch_sfw_gif(action)
            if not gif_url:
                return await embeds.deny(ctx, f"Failed to fetch {action} GIF! Please try again.")

            count = await self._track_roleplay_interaction(str(author.id), str(target_user.id), action)
            reverse_count = await self._get_roleplay_count(str(target_user.id), str(author.id), action)

            if target_user.id == author.id:
                description = f"<@{author.id}> just **{action_past_tense}** themselves"
            else:
                description = f"<@{author.id}> just **{action_past_tense}** <@{target_user.id}> for the **{self._get_ordinal(count)}** time!"

            footer = None
            if reverse_count > 0 and target_user.id != author.id:
                footer = f"{target_user.name} {action_past_tense} {author.name} {reverse_count} times before"

            await self._send_roleplay_view(ctx, description, gif_url, footer=footer)

        except Exception as e:
            print(f"[Roleplay] {action} command failed: {e}")
            return await embeds.deny(ctx, f"Failed to {action}! Please try again later.")

    # ==================== SFW ROLEPLAY COMMANDS ====================

    @hybrid.command(
        name="angry", description="Show you're angry", syntax="{prefix}angry", example="{prefix}angry", bot="none"
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def angry(self, ctx: commands.Context):
        await self._roleplay_self(ctx, "angry", "is angry")

    @hybrid.command(
        name="bite", description="Bite someone", syntax="{prefix}bite (user)", example="{prefix}bite bob", bot="none"
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def bite(self, ctx: commands.Context, user: discord.User = None):
        await self._roleplay_sfw(ctx, "bite", "bit", user)

    @hybrid.command(
        name="blush", description="Show you're blushing", syntax="{prefix}blush", example="{prefix}blush", bot="none"
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def blush(self, ctx: commands.Context):
        await self._roleplay_self(ctx, "blush", "is blushing")

    @hybrid.command(
        name="bonk", description="Bonk someone", syntax="{prefix}bonk (user)", example="{prefix}bonk bob", bot="none"
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def bonk(self, ctx: commands.Context, user: discord.User = None):
        await self._roleplay_sfw(ctx, "bonk", "bonked", user)

    @hybrid.command(
        name="bully",
        description="Bully someone",
        syntax="{prefix}bully (user)",
        example="{prefix}bully bob",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def bully(self, ctx: commands.Context, user: discord.User = None):
        await self._roleplay_sfw(ctx, "bully", "bullied", user)

    @hybrid.command(
        name="kill", description="Kill someone", syntax="{prefix}kill (user)", example="{prefix}kill bob", bot="none"
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def kill(self, ctx: commands.Context, user: discord.User = None):
        await self._roleplay_sfw(ctx, "kill", "killed", user)

    @hybrid.command(
        name="cry", description="Show you're crying", syntax="{prefix}cry", example="{prefix}cry", bot="none"
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def cry(self, ctx: commands.Context):
        await self._roleplay_self(ctx, "cry", "is crying")

    @hybrid.command(
        name="cuddle",
        description="Cuddle someone",
        syntax="{prefix}cuddle (user)",
        example="{prefix}cuddle bob",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def cuddle(self, ctx: commands.Context, user: discord.User = None):
        await self._roleplay_sfw(ctx, "cuddle", "cuddled", user)

    @hybrid.command(
        name="dance",
        description="Dance with someone",
        syntax="{prefix}dance (user)",
        example="{prefix}dance bob",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def dance(self, ctx: commands.Context, user: discord.User = None):
        await self._roleplay_sfw(ctx, "dance", "danced with", user)

    @hybrid.command(
        name="glomp",
        description="Glomp someone",
        syntax="{prefix}glomp (user)",
        example="{prefix}glomp bob",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def glomp(self, ctx: commands.Context, user: discord.User = None):
        await self._roleplay_sfw(ctx, "glomp", "glomped", user)

    @hybrid.command(
        name="headpat",
        description="Give someone a headpat",
        syntax="{prefix}headpat (user)",
        example="{prefix}headpat bob",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def headpat(self, ctx: commands.Context, user: discord.User = None):
        await self._roleplay_sfw(ctx, "pat", "patted", user)

    @hybrid.command(
        name="highfive",
        description="Highfive someone",
        syntax="{prefix}highfive (user)",
        example="{prefix}highfive bob",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def highfive(self, ctx: commands.Context, user: discord.User = None):
        await self._roleplay_sfw(ctx, "highfive", "highfived", user)

    @hybrid.command(
        name="hug",
        description="Hug someone",
        syntax="{prefix}hug (user)",
        example="{prefix}hug bob",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def hug(self, ctx: commands.Context, user: discord.User = None):
        await self._roleplay_sfw(ctx, "hug", "hugged", user)

    @hybrid.command(
        name="kiss",
        description="Kiss someone",
        syntax="{prefix}kiss (user)",
        example="{prefix}kiss bob",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def kiss(self, ctx: commands.Context, user: discord.User = None):
        await self._roleplay_sfw(ctx, "kiss", "kissed", user)

    @hybrid.command(
        name="lick", description="Lick someone", syntax="{prefix}lick (user)", example="{prefix}lick bob", bot="none"
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def lick(self, ctx: commands.Context, user: discord.User = None):
        await self._roleplay_sfw(ctx, "lick", "licked", user)

    @hybrid.command(
        name="nom", description="Nibble someone", syntax="{prefix}nom (user)", example="{prefix}nom bob", bot="none"
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def nom(self, ctx: commands.Context, user: discord.User = None):
        await self._roleplay_sfw(ctx, "nom", "nommed", user)

    @hybrid.command(
        name="pat",
        description="Pat someone",
        syntax="{prefix}pat (user)",
        example="{prefix}pat bob",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def pat(self, ctx: commands.Context, user: discord.User = None):
        await self._roleplay_sfw(ctx, "pat", "patted", user)

    @hybrid.command(
        name="poke", description="Poke someone", syntax="{prefix}poke (user)", example="{prefix}poke bob", bot="none"
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def poke(self, ctx: commands.Context, user: discord.User = None):
        await self._roleplay_sfw(ctx, "poke", "poked", user)

    @hybrid.command(
        name="slap", description="Slap someone", syntax="{prefix}slap (user)", example="{prefix}slap bob", bot="none"
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def slap(self, ctx: commands.Context, user: discord.User = None):
        await self._roleplay_sfw(ctx, "slap", "slapped", user)

    @hybrid.command(
        name="wave",
        description="Wave at someone",
        syntax="{prefix}wave (user)",
        example="{prefix}wave bob",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def wave(self, ctx: commands.Context, user: discord.User = None):
        await self._roleplay_sfw(ctx, "wave", "waved at", user)

    @hybrid.command(
        name="wink",
        description="Wink at someone",
        syntax="{prefix}wink (user)",
        example="{prefix}wink bob",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def wink(self, ctx: commands.Context, user: discord.User = None):
        await self._roleplay_sfw(ctx, "wink", "winked at", user)

    @hybrid.command(
        name="yeet", description="Yeet someone", syntax="{prefix}yeet (user)", example="{prefix}yeet bob", bot="none"
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def yeet(self, ctx: commands.Context, user: discord.User = None):
        await self._roleplay_sfw(ctx, "yeet", "yeeted", user)


async def setup(bot: commands.Bot):
    cog = Roleplay(bot)
    # /action kiss, /action hug, /action cry, etc. (22/25 subcommands in one top-level slot)
    slash.mount(
        bot,
        cog,
        "action",
        {
            "bite": None,
            "bonk": None,
            "bully": None,
            "kill": None,
            "cuddle": None,
            "dance": None,
            "glomp": None,
            "headpat": None,
            "highfive": None,
            "hug": None,
            "kiss": None,
            "lick": None,
            "nom": None,
            "pat": None,
            "poke": None,
            "slap": None,
            "wave": None,
            "wink": None,
            "yeet": None,
            "angry": None,
            "blush": None,
            "cry": None,
        },
    )
    await bot.add_cog(cog)
