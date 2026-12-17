from typing import Literal

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils.setup import emote, hybrid

State = Literal["on", "off"]
Punishment = Literal["kick", "ban"]


class Antiraid(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.group(
        name="antiraid",
        description="Protect the server from raids and suspicious joins",
        syntax="{prefix}antiraid (subcommand)",
        example="{prefix}antiraid menu",
        permission="security_admin",
        bot="none",
    )
    async def antiraid(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            await ctx.invoke(self.bot.get_command("help"), command="antiraid")

    @antiraid.command(
        name="menu",
        description="View the Antiraid configuration",
        syntax="{prefix}antiraid menu",
        example="{prefix}antiraid menu",
        permission="security_admin",
        bot="none",
        extras={"legacy_name": "antiraid overview"},
    )
    async def antiraid_overview(self, ctx: commands.Context):
        from commands.security.overview import AntiraidPanel, open_panel

        await open_panel(ctx, AntiraidPanel)

    async def _protection(
        self,
        ctx,
        column_name: str,
        display_name: str,
        state: str | None,
        punishment: str | None,
        use_security_table: bool = True,
    ):
        """Show or change one antiraid protection. Options left out keep their current value."""
        guild_id = str(ctx.guild.id)
        if use_security_table:
            data = await self.bot.guildsdb.get_security(guild_id) or {}
        else:
            data = await self.bot.guildsdb.get(guild_id) or {}
        config = {"enabled": False, "punishment": "kick", **(data.get(column_name) or {})}

        if state is None and punishment is None:
            status = emote.enabled if config.get("enabled") else emote.disabled
            return await embeds.default(
                ctx, f"{display_name} is currently {status} with **punishment as {config.get('punishment', 'kick')}**"
            )

        new_state = config.get("enabled", False) if state is None else state == "on"
        new_config = {**config, "enabled": new_state, "punishment": punishment or config.get("punishment", "kick")}

        if use_security_table:
            await self.bot.guildsdb.set_security(guild_id, **{column_name: new_config})
        else:
            await self.bot.guildsdb.update(guild_id, **{column_name: new_config})

        if not new_state:
            return await embeds.success(ctx, f"successfully **disabled** the **{display_name.lower()}** in this server")
        return await embeds.success(
            ctx,
            f"successfully **enabled** the **{display_name.lower()}** in this server with "
            f"**punishment as {new_config['punishment']}**",
        )

    _STATE_HELP = "Turn it on or off (leave both empty to see the current setting)"
    _PUNISH_HELP = "What happens to whoever trips it"

    @antiraid.command(
        name="newaccount",
        description="Punish new accounts that join",
        syntax="{prefix}antiraid newaccount (state) [punishment]",
        example="{prefix}antiraid newaccount on ban",
        permission="security_admin",
        bot="none",
    )
    @app_commands.describe(state=_STATE_HELP, punishment=_PUNISH_HELP)
    async def antiraid_newaccount(
        self, ctx: commands.Context, state: State | None = None, punishment: Punishment | None = None
    ):
        await self._protection(ctx, "antiraid_newaccount_config", "New account protection", state, punishment)

    @antiraid.command(
        name="avatar",
        description="Punish accounts with no profile picture that join",
        syntax="{prefix}antiraid avatar (state) [punishment]",
        example="{prefix}antiraid avatar on ban",
        permission="security_admin",
        bot="none",
    )
    @app_commands.describe(state=_STATE_HELP, punishment=_PUNISH_HELP)
    async def antiraid_avatar(
        self, ctx: commands.Context, state: State | None = None, punishment: Punishment | None = None
    ):
        await self._protection(ctx, "antiraid_avatar_config", "Default avatar protection", state, punishment)

    @antiraid.command(
        name="botadd",
        description="Punish bots added by anyone who isn't whitelisted",
        syntax="{prefix}antiraid botadd (state) [punishment]",
        example="{prefix}antiraid botadd on ban",
        permission="security_admin",
        bot="none",
    )
    @app_commands.describe(state=_STATE_HELP, punishment=_PUNISH_HELP)
    async def antiraid_botadd(
        self, ctx: commands.Context, state: State | None = None, punishment: Punishment | None = None
    ):
        await self._protection(
            ctx, "antiraid_bot_config", "Bot protection", state, punishment, use_security_table=False
        )

    # ------------------------------------------------------------------
    # Whitelist (the same list antinuke uses)
    # ------------------------------------------------------------------
    @antiraid.group(
        name="whitelist",
        description="Members antiraid ignores (shared with antinuke)",
        syntax="{prefix}antiraid whitelist (subcommand)",
        example="{prefix}antiraid whitelist add bob",
        permission="security_admin",
        bot="none",
    )
    async def antiraid_whitelist(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            await ctx.invoke(self.bot.get_command("help"), command="antiraid whitelist")

    @antiraid_whitelist.command(
        name="add",
        description="Whitelist a user from triggering antiraid",
        syntax="{prefix}antiraid whitelist add (user)",
        example="{prefix}antiraid whitelist add bob",
        permission="security_admin",
        bot="none",
    )
    @app_commands.describe(user="The member to whitelist (a user ID works too)")
    async def antiraid_whitelist_add(self, ctx: commands.Context, user: discord.User):
        if user.bot:
            return await embeds.warn(ctx, "You are not allowed to **whitelist a bot** in antiraid")
        if user.id == ctx.guild.owner_id:
            return await embeds.warn(ctx, "The **server owner** is already immune to antiraid")
        if await self.bot.perms.issecurityadmin(ctx.guild.id, user.id):
            return await embeds.warn(ctx, "The **security admins** are automatically immune to antiraid")

        guild_id, user_id = str(ctx.guild.id), str(user.id)
        if await self.bot.guildsdb.is_security_whitelisted(guild_id, user_id):
            return await embeds.warn(ctx, f"**{user.name}** is already whitelisted")
        await self.bot.guildsdb.add_security_whitelist(guild_id, user_id)
        return await embeds.success(ctx, f"**{user.name}** is now whitelisted and will not trigger **antiraid**")

    @antiraid_whitelist.command(
        name="remove",
        description="Remove a user from the antiraid whitelist",
        syntax="{prefix}antiraid whitelist remove (user)",
        example="{prefix}antiraid whitelist remove bob",
        permission="security_admin",
        bot="none",
    )
    @app_commands.describe(user="The member to remove (a user ID works too)")
    async def antiraid_whitelist_remove(self, ctx: commands.Context, user: discord.User):
        guild_id, user_id = str(ctx.guild.id), str(user.id)
        if not await self.bot.guildsdb.is_security_whitelisted(guild_id, user_id):
            return await embeds.warn(ctx, f"**{user.name}** isn't whitelisted")
        await self.bot.guildsdb.remove_security_whitelist(guild_id, user_id)
        return await embeds.success(ctx, f"**{user.name}** is no longer whitelisted")

    @antiraid_whitelist.command(
        name="list",
        description="List everyone on the whitelist",
        syntax="{prefix}antiraid whitelist list",
        example="{prefix}antiraid whitelist list",
        permission="security_admin",
        bot="none",
    )
    async def antiraid_whitelist_list(self, ctx: commands.Context):
        return await embeds.list_paginated(
            ctx,
            await self.bot.guildsdb.get_security_whitelist(str(ctx.guild.id)),
            "Whitelist",
            lambda idx, user_id: f"{idx}. <@{user_id}> - `{user_id}`",
            empty_message="This server doesn't have any **whitelisted users** configured",
        )


async def setup(bot: commands.Bot):
    from utils import slash

    cog = Antiraid(bot)
    slash.merge_group(bot, cog, "antiraid")
    await bot.add_cog(cog)
