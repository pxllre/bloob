import asyncio
import logging

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils.constants import DEV_GUILD_ID
from utils.setup import hybrid

log = logging.getLogger(__name__)


class Messaging(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_check(self, ctx: commands.Context) -> bool:
        return await self.bot.is_owner(ctx.author)

    async def _build_payload(self, ctx: commands.Context, content: str):
        """Return (text, embed_or_none, view_or_none) from plain text or embed code."""
        if not content:
            return None, None, None

        stripped = content.strip()
        if stripped.lower().startswith("{embed}") or "$v{" in stripped:
            first, second, text, view = self.bot.embedparser.parse(stripped, ctx)
            # Prefer first embed / container
            if isinstance(first, discord.Embed):
                return text, first, view
            if first is not None:
                # CV2 / container, send via embedparser
                return ("__CV2__", first, view)
            return text, None, view

        return content, None, None

    @hybrid.command(
        name="broadcast",
        description="DM every server owner and fake owner the bot shares a guild with",
        syntax="/broadcast (message)",
        example="/broadcast Hello owners",
        permission="Developer",
    )
    @app_commands.guilds(DEV_GUILD_ID)
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(message="Plain text or embed code to DM server owners")
    @commands.is_owner()
    async def broadcast(self, ctx: commands.Context, *, message: str):
        text, embed, view = await self._build_payload(ctx, message)
        recipients: dict[int, discord.abc.User] = {}
        guild_ids: list[int] = []
        for guild in self.bot.guilds:
            guild_ids.append(guild.id)
            if guild.owner_id and guild.owner_id not in recipients:
                recipients[guild.owner_id] = guild.owner or await self.bot.fetch_user(guild.owner_id)

        if self.bot.pg and guild_ids:
            rows = await self.bot.pg.fetch(
                "SELECT fakeowner FROM guilds WHERE fakeowner IS NOT NULL AND guild_id = ANY($1::bigint[])",
                guild_ids,
            )
            for row in rows:
                fakeowner_id = int(row["fakeowner"])
                if fakeowner_id not in recipients:
                    try:
                        recipients[fakeowner_id] = await self.bot.fetch_user(fakeowner_id)
                    except Exception:
                        log.exception("broadcast failed")

        await embeds.success(ctx, f"Broadcasting to **{len(recipients)}** unique recipients…")

        async def _run():
            ok = fail = 0
            for owner in recipients.values():
                if not owner or owner.bot:
                    continue
                try:
                    if text == "__CV2__":
                        await self.bot.embedparser.send(owner, message, ctx.author)
                    elif embed:
                        await owner.send(content=text, embed=embed, view=view)
                    else:
                        await owner.send(content=text or message)
                    ok += 1
                except Exception:
                    fail += 1
                await asyncio.sleep(0.35)
            try:
                await embeds.default(ctx, f"Broadcast done - **{ok}** sent, **{fail}** failed")
            except Exception:
                log.exception("_run failed")

        asyncio.create_task(_run())

    @hybrid.command(
        name="dm",
        description="DM a user a message or embed",
        syntax="/dm (user) (message)",
        example="/dm @user Hello",
        permission="Developer",
    )
    @app_commands.guilds(DEV_GUILD_ID)
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(user="User to DM", message="Plain text or embed code to send")
    @commands.is_owner()
    async def dm(self, ctx: commands.Context, user: discord.User, *, message: str):
        text, embed, view = await self._build_payload(ctx, message)
        try:
            if text == "__CV2__":
                await self.bot.embedparser.send(user, message, ctx.author)
            elif embed:
                await user.send(content=text, embed=embed, view=view)
            else:
                await user.send(content=text or message)
        except discord.Forbidden:
            return await embeds.warn(ctx, f"Can't DM `{user}` - DMs closed")
        except discord.HTTPException as e:
            return await embeds.warn(ctx, f"Failed to DM: {e}")

        name = user.name
        return await embeds.success(
            ctx,
            f"Sent DM to [`{name}`](https://discord.com/users/{user.id}) (`{user.id}`)",
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(Messaging(bot), guild=discord.Object(id=DEV_GUILD_ID))
