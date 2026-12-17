"""Developer-only phone moderation (`caller`)."""

from __future__ import annotations

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from services.phone_templates import phone_lookup_embed, send_template
from utils.constants import DEV_GUILD_ID
from utils.setup import hybrid


class Caller(commands.Cog):
    """Developer phone moderation tools."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_check(self, ctx: commands.Context) -> bool:
        return await self.bot.is_owner(ctx.author)

    @property
    def phone(self):
        return self.bot.phone

    @property
    def db(self):
        return self.bot.phonedb

    async def _resolve_profile(self, ctx: commands.Context, target: str) -> dict | None:
        """Resolve a phone profile from phone id, user id, or @mention/username."""
        target = (target or "").strip()
        if not target:
            return None

        bare = target.lstrip("#")
        if bare.isdigit():
            value = int(bare)
            if 10000 <= value <= 99999:
                profile = await self.db.get_by_phone_id(value)
                if profile:
                    return profile
            if value >= 10**16:
                profile = await self.db.get_by_user(value)
                if profile:
                    return profile

        result = await self.bot.find.user(ctx, target)
        if result.found:
            user_id = result.result.id
            return await self.db.get_by_user(user_id) or await self.db.ensure_user(user_id)

        if bare.isdigit():
            value = int(bare)
            if 10000 <= value <= 99999:
                return None
            return await self.db.get_by_user(value) or await self.db.ensure_user(value)

        return None

    @hybrid.group(
        name="caller",
        description="Developer phone moderation",
        syntax="/caller (subcommand)",
        example="/caller verify 29121",
        permission="Developer",
        invoke_without_command=True,
    )
    @app_commands.guilds(DEV_GUILD_ID)
    @app_commands.default_permissions(administrator=True)
    @commands.is_owner()
    async def caller(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="caller")

    @caller.command(
        name="ban",
        description="Ban a user from phone",
        syntax="/caller ban (user) [reason]",
        example="/caller ban @user abuse",
        permission="Developer",
    )
    @app_commands.describe(
        target="Phone ID, user ID, mention, or username",
        reason="Reason for the phone ban",
    )
    @commands.is_owner()
    async def caller_ban(self, ctx: commands.Context, target: str, *, reason: str | None = None):
        profile = await self._resolve_profile(ctx, target)
        if not profile:
            return await embeds.warn(ctx, "Unknown **user** / phone id")
        if profile.get("banned"):
            return await embeds.warn(ctx, f"Phone id `{profile['phone_id']}` is **already** banned")

        await self.db.ban(profile["user_id"], reason, ctx.author.id)
        call = self.phone.get_call_for_user(profile["user_id"])
        if call:
            await self.phone.end_call(call, "ban")
        reason_txt = f" · `{reason}`" if reason else ""
        return await embeds.success(
            ctx,
            f"Phone banned `{profile['phone_id']}` · <@{profile['user_id']}>{reason_txt}",
        )

    @caller.command(
        name="unban",
        description="Unban a user from phone",
        syntax="/caller unban (user)",
        example="/caller unban @user",
        permission="Developer",
    )
    @app_commands.describe(target="Phone ID, user ID, mention, or username")
    @commands.is_owner()
    async def caller_unban(self, ctx: commands.Context, *, target: str):
        profile = await self._resolve_profile(ctx, target)
        if not profile:
            return await embeds.warn(ctx, "Unknown **user** / phone id")
        if not profile.get("banned"):
            return await embeds.warn(ctx, f"Phone id `{profile['phone_id']}` is **not** banned")
        await self.db.unban(profile["user_id"])
        return await embeds.success(
            ctx,
            f"Phone unbanned `{profile['phone_id']}` · <@{profile['user_id']}>",
        )

    @caller.command(
        name="verify",
        description="Look up and verify a phone id or user id",
        syntax="/caller verify (user)",
        example="/caller verify @user",
        permission="Developer",
    )
    @app_commands.describe(target="Phone ID, user ID, mention, or username")
    @commands.is_owner()
    async def caller_verify(self, ctx: commands.Context, *, target: str):
        profile = await self._resolve_profile(ctx, target)
        if not profile:
            return await embeds.warn(ctx, "Unknown **user** / phone id")

        user_id = profile["user_id"]
        user = self.bot.get_user(user_id)
        if user is None:
            try:
                user = await self.bot.fetch_user(user_id)
            except discord.HTTPException:
                user = None

        if user is None:
            return await embeds.warn(ctx, "Could not resolve that **user**")

        receiving = "enabled" if profile.get("enabled", True) else "disabled"
        banned = "yes" if profile.get("banned") else "no"
        ban_reason = profile.get("ban_reason") or "none"
        username = profile.get("username") or "none"

        template = phone_lookup_embed(
            user_id=user_id,
            display=self.db.display_name(profile),
            username=username,
            receiving=receiving,
            banned=banned,
            calls=profile.get("total_calls") or 0,
            hangups=profile.get("total_hangups") or 0,
            ban_reason=ban_reason,
        )
        return await send_template(self.bot, ctx, template, user=user, guild=ctx.guild)


async def setup(bot: commands.Bot):
    await bot.add_cog(Caller(bot), guild=discord.Object(id=DEV_GUILD_ID))
