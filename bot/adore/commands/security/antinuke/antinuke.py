from typing import Literal

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils.setup import emote, hybrid

State = Literal["on", "off"]
Punishment = Literal["strip", "kick", "ban"]
Limit = app_commands.Range[int, 1, 10]

DEFAULT_CONFIG = {"enabled": False, "limit": 3, "punishment": "strip"}


class Antinuke(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.group(
        name="antinuke",
        description="Protect the server from staff abusing their permissions",
        syntax="{prefix}antinuke (subcommand)",
        example="{prefix}antinuke menu",
        permission="security_admin",
        bot="none",
    )
    async def antinuke(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            await ctx.invoke(self.bot.get_command("help"), command="antinuke")

    @antinuke.command(
        name="menu",
        description="View the Antinuke configuration",
        syntax="{prefix}antinuke menu",
        example="{prefix}antinuke menu",
        permission="security_admin",
        bot="none",
        extras={"legacy_name": "antinuke overview"},
    )
    async def antinuke_overview(self, ctx: commands.Context):
        from commands.security.overview import AntinukePanel, open_panel

        await open_panel(ctx, AntinukePanel)

    # ------------------------------------------------------------------
    # Whitelist (shared with antiraid)
    # ------------------------------------------------------------------
    @antinuke.group(
        name="whitelist",
        description="Members and bots antinuke ignores",
        syntax="{prefix}antinuke whitelist (subcommand)",
        example="{prefix}antinuke whitelist add bob",
        permission="security_admin",
        bot="none",
    )
    async def antinuke_whitelist(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            await ctx.invoke(self.bot.get_command("help"), command="antinuke whitelist")

    @antinuke_whitelist.command(
        name="add",
        description="Whitelist a member from triggering antinuke or a bot to join",
        syntax="{prefix}antinuke whitelist add (user)",
        example="{prefix}antinuke whitelist add bob",
        permission="security_admin",
        bot="none",
    )
    @app_commands.describe(user="The member or bot to whitelist (a user ID works too)")
    async def antinuke_whitelist_add(self, ctx: commands.Context, user: discord.User):
        if user.id == ctx.guild.owner_id:
            return await embeds.warn(ctx, "The **server owner** is already immune to antinuke")
        if await self.bot.perms.issecurityadmin(ctx.guild.id, user.id):
            return await embeds.warn(ctx, "The **security admins** are automatically immune to antinuke")

        guild_id, user_id = str(ctx.guild.id), str(user.id)
        if await self.bot.guildsdb.is_security_whitelisted(guild_id, user_id):
            return await embeds.warn(ctx, f"**{user.name}** is already whitelisted")
        await self.bot.guildsdb.add_security_whitelist(guild_id, user_id)
        return await embeds.success(ctx, f"**{user.name}** is now whitelisted and will not trigger **antinuke**")

    @antinuke_whitelist.command(
        name="remove",
        description="Remove a member or bot from the antinuke whitelist",
        syntax="{prefix}antinuke whitelist remove (user)",
        example="{prefix}antinuke whitelist remove bob",
        permission="security_admin",
        bot="none",
    )
    @app_commands.describe(user="The member or bot to remove (a user ID works too)")
    async def antinuke_whitelist_remove(self, ctx: commands.Context, user: discord.User):
        guild_id, user_id = str(ctx.guild.id), str(user.id)
        if not await self.bot.guildsdb.is_security_whitelisted(guild_id, user_id):
            return await embeds.warn(ctx, f"**{user.name}** isn't whitelisted")
        await self.bot.guildsdb.remove_security_whitelist(guild_id, user_id)
        return await embeds.success(ctx, f"**{user.name}** is no longer whitelisted")

    @antinuke_whitelist.command(
        name="list",
        description="List everyone on the whitelist",
        syntax="{prefix}antinuke whitelist list",
        example="{prefix}antinuke whitelist list",
        permission="security_admin",
        bot="none",
    )
    async def antinuke_whitelist_list(self, ctx: commands.Context):
        return await embeds.list_paginated(
            ctx,
            await self.bot.guildsdb.get_security_whitelist(str(ctx.guild.id)),
            "Whitelist",
            lambda idx, user_id: f"{idx}. <@{user_id}> - `{user_id}`",
            empty_message="This server doesn't have any **whitelisted users** configured",
        )

    # ------------------------------------------------------------------
    # Security admins (can edit antinuke and antiraid)
    # ------------------------------------------------------------------
    @antinuke.group(
        name="admin",
        description="Members who can change antinuke and antiraid",
        syntax="{prefix}antinuke admin (subcommand)",
        example="{prefix}antinuke admin add bob",
        permission="server_owner",
        bot="none",
    )
    async def antinuke_admin(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            await ctx.invoke(self.bot.get_command("help"), command="antinuke admin")

    @antinuke_admin.command(
        name="add",
        description="Give a member permissions to edit antinuke settings",
        syntax="{prefix}antinuke admin add (member)",
        example="{prefix}antinuke admin add bob",
        permission="server_owner",
        bot="none",
    )
    @app_commands.describe(member="The member to make a security admin")
    async def antinuke_admin_add(self, ctx: commands.Context, member: discord.Member):
        if member.bot:
            return await embeds.warn(ctx, "You are not allowed to set a **bot** as security admin")
        if member.id == ctx.guild.owner_id:
            return await embeds.warn(ctx, "The **server owner** already has full permissions in this server")

        guild_id, user_id = str(ctx.guild.id), str(member.id)
        if await self.bot.guildsdb.is_security_admin(guild_id, user_id):
            return await embeds.warn(ctx, f"**{member.name}** is already a **security admin**")
        await self.bot.guildsdb.add_security_admin(guild_id, user_id)
        return await embeds.success(
            ctx, f"**{member.name}** is now a **security admin** and can edit **antinuke and antiraid** setup"
        )

    @antinuke_admin.command(
        name="remove",
        description="Remove a member's permissions to edit antinuke settings",
        syntax="{prefix}antinuke admin remove (member)",
        example="{prefix}antinuke admin remove bob",
        permission="server_owner",
        bot="none",
    )
    @app_commands.describe(member="The security admin to remove")
    async def antinuke_admin_remove(self, ctx: commands.Context, member: discord.User):
        guild_id, user_id = str(ctx.guild.id), str(member.id)
        if not await self.bot.guildsdb.is_security_admin(guild_id, user_id):
            return await embeds.warn(ctx, f"**{member.name}** isn't a **security admin**")
        await self.bot.guildsdb.remove_security_admin(guild_id, user_id)
        return await embeds.success(
            ctx,
            f"**{member.name}** is no longer a **security admin** and can no longer edit **antinuke and antiraid** setup",
        )

    @antinuke_admin.command(
        name="list",
        description="List the security admins",
        syntax="{prefix}antinuke admin list",
        example="{prefix}antinuke admin list",
        permission="server_owner",
        bot="none",
    )
    async def antinuke_admin_list(self, ctx: commands.Context):
        admins = await self.bot.guildsdb.get_security_admins(str(ctx.guild.id))
        if not admins:
            return await embeds.warn(ctx, "This server doesn't have any **security admins** configured")

        def formatter(idx, admin_id):
            member = ctx.guild.get_member(int(admin_id))
            if member:
                return f"{idx}. {member.mention} - `{admin_id}`"
            return f"{idx}. <@{admin_id}> - `{admin_id}`"

        return await embeds.list_paginated(
            ctx,
            admins,
            "Security Admins",
            formatter,
            empty_message="No security admins were found",
        )

    # ------------------------------------------------------------------
    # Protections
    # ------------------------------------------------------------------
    async def _protection(
        self,
        ctx: commands.Context,
        display_name: str,
        columns: tuple,
        state: str | None,
        limit: int | None,
        punishment: str | None,
        *,
        guild_column: bool = False,
        has_limit: bool = True,
    ):
        """Show or change one antinuke protection.

        ``columns`` are the stored settings this protection writes (role and
        channel protection cover both create and delete). ``guild_column`` means
        the setting lives on the guild row instead of the security table.
        Options left out keep their current value.
        """
        guild_id = str(ctx.guild.id)
        if guild_column:
            data = await self.bot.guildsdb.get(guild_id) or {}
        else:
            data = await self.bot.guildsdb.get_security(guild_id) or {}
        config = {**DEFAULT_CONFIG, **(data.get(columns[0]) or {})}

        if state is None and limit is None and punishment is None:
            status = emote.enabled if config.get("enabled") else emote.disabled
            limit_text = f"**limit of {config.get('limit', 3)}** and " if has_limit else ""
            return await embeds.default(
                ctx,
                f"{display_name} is currently {status} with {limit_text}**punishment as {config.get('punishment', 'strip')}**",
            )

        new_state = config.get("enabled", False) if state is None else state == "on"
        new_config = {
            "enabled": new_state,
            "punishment": punishment or config.get("punishment", "strip"),
        }
        if has_limit:
            new_config["limit"] = limit or config.get("limit", 3)

        if guild_column:
            await self.bot.guildsdb.update(guild_id, **{col: new_config for col in columns})
            if new_state:
                await self.bot.guildsdb.set_security(guild_id, antinuke_enabled=True)
        else:
            kwargs = {col: new_config for col in columns}
            if new_state:
                kwargs["antinuke_enabled"] = True
            await self.bot.guildsdb.set_security(guild_id, **kwargs)

        if not new_state:
            return await embeds.success(ctx, f"successfully **disabled** the **{display_name.lower()}** in this server")
        limit_text = f"**limit of {new_config['limit']}** and " if has_limit else ""
        return await embeds.success(
            ctx,
            f"successfully **enabled** the **{display_name.lower()}** in this server with "
            f"{limit_text}**punishment as {new_config['punishment']}**",
        )

    _STATE_HELP = "Turn it on or off (leave everything empty to see the current setting)"
    _LIMIT_HELP = "How many actions in a row trip it, from 1 to 10"
    _PUNISH_HELP = "What happens to whoever trips it"

    @antinuke.command(
        name="role",
        description="Stop mass role creating and deleting",
        syntax="{prefix}antinuke role (state) [limit] [punishment]",
        example="{prefix}antinuke role on 2 kick",
        permission="security_admin",
        bot="none",
    )
    @app_commands.describe(state=_STATE_HELP, limit=_LIMIT_HELP, punishment=_PUNISH_HELP)
    async def antinuke_role(
        self,
        ctx: commands.Context,
        state: State | None = None,
        limit: Limit | None = None,
        punishment: Punishment | None = None,
    ):
        await self._protection(
            ctx, "Role protection", ("anti_role_create", "anti_role_delete"), state, limit, punishment
        )

    @antinuke.command(
        name="channel",
        description="Stop mass channel creating and deleting",
        syntax="{prefix}antinuke channel (state) [limit] [punishment]",
        example="{prefix}antinuke channel on 2",
        permission="security_admin",
        bot="none",
    )
    @app_commands.describe(state=_STATE_HELP, limit=_LIMIT_HELP, punishment=_PUNISH_HELP)
    async def antinuke_channel(
        self,
        ctx: commands.Context,
        state: State | None = None,
        limit: Limit | None = None,
        punishment: Punishment | None = None,
    ):
        await self._protection(
            ctx, "Channel protection", ("anti_channel_create", "anti_channel_delete"), state, limit, punishment
        )

    @antinuke.command(
        name="kick",
        description="Stop mass kicking",
        syntax="{prefix}antinuke kick (state) [limit] [punishment]",
        example="{prefix}antinuke kick on 1",
        permission="security_admin",
        bot="none",
    )
    @app_commands.describe(state=_STATE_HELP, limit=_LIMIT_HELP, punishment=_PUNISH_HELP)
    async def antinuke_kick(
        self,
        ctx: commands.Context,
        state: State | None = None,
        limit: Limit | None = None,
        punishment: Punishment | None = None,
    ):
        await self._protection(ctx, "Kick protection", ("anti_kick",), state, limit, punishment)

    @antinuke.command(
        name="ban",
        description="Stop mass banning",
        syntax="{prefix}antinuke ban (state) [limit] [punishment]",
        example="{prefix}antinuke ban on 1 ban",
        permission="security_admin",
        bot="none",
    )
    @app_commands.describe(state=_STATE_HELP, limit=_LIMIT_HELP, punishment=_PUNISH_HELP)
    async def antinuke_ban(
        self,
        ctx: commands.Context,
        state: State | None = None,
        limit: Limit | None = None,
        punishment: Punishment | None = None,
    ):
        await self._protection(ctx, "Ban protection", ("anti_ban",), state, limit, punishment)

    @antinuke.command(
        name="webhook",
        description="Stop mass webhook creating",
        syntax="{prefix}antinuke webhook (state) [limit] [punishment]",
        example="{prefix}antinuke webhook on 1 kick",
        permission="security_admin",
        bot="none",
    )
    @app_commands.describe(state=_STATE_HELP, limit=_LIMIT_HELP, punishment=_PUNISH_HELP)
    async def antinuke_webhook(
        self,
        ctx: commands.Context,
        state: State | None = None,
        limit: Limit | None = None,
        punishment: Punishment | None = None,
    ):
        await self._protection(ctx, "Webhook protection", ("anti_webhook_create",), state, limit, punishment)

    @antinuke.command(
        name="everyone",
        description="Stop mass @everyone and @here pings",
        syntax="{prefix}antinuke everyone (state) [limit] [punishment]",
        example="{prefix}antinuke everyone on 1",
        permission="security_admin",
        bot="none",
    )
    @app_commands.describe(state=_STATE_HELP, limit=_LIMIT_HELP, punishment=_PUNISH_HELP)
    async def antinuke_everyone(
        self,
        ctx: commands.Context,
        state: State | None = None,
        limit: Limit | None = None,
        punishment: Punishment | None = None,
    ):
        # Stored in the anti_emoji_delete column (see CLAUDE.md).
        await self._protection(ctx, "Everyone ping protection", ("anti_emoji_delete",), state, limit, punishment)

    @antinuke.command(
        name="permissions",
        description="Stop dangerous permissions (Administrator, Manage Server) being given out",
        syntax="{prefix}antinuke permissions (state) [limit] [punishment]",
        example="{prefix}antinuke permissions on 1 ban",
        permission="security_admin",
        bot="none",
    )
    @app_commands.describe(state=_STATE_HELP, limit=_LIMIT_HELP, punishment=_PUNISH_HELP)
    async def antinuke_permissions(
        self,
        ctx: commands.Context,
        state: State | None = None,
        limit: Limit | None = None,
        punishment: Punishment | None = None,
    ):
        await self._protection(
            ctx,
            "Dangerous permissions protection",
            ("antinuke_permissions",),
            state,
            limit,
            punishment,
            guild_column=True,
        )

    @antinuke.command(
        name="vanity",
        description="Stop the vanity URL being changed",
        syntax="{prefix}antinuke vanity (state) [punishment]",
        example="{prefix}antinuke vanity on ban",
        permission="security_admin",
        bot="none",
    )
    @app_commands.describe(state=_STATE_HELP, punishment=_PUNISH_HELP)
    async def antinuke_vanity(
        self, ctx: commands.Context, state: State | None = None, punishment: Punishment | None = None
    ):
        await self._protection(
            ctx,
            "Vanity URL protection",
            ("antinuke_vanity",),
            state,
            None,
            punishment,
            guild_column=True,
            has_limit=False,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(Antinuke(bot))
