import discord
import embeds.embed as embeds
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from services import logs
from utils.setup import emote, hybrid

DEFAULT_MESSAGE = "{user.mention} is now repping the **{guild.name}** server tag!"

MAX_BADGE_ROLES = 10


def is_repping(member: discord.Member, guild: discord.Guild) -> bool:
    """Return True if the member is currently displaying this guild's server tag."""
    primary = getattr(member, "primary_guild", None)
    if primary is None or primary.id is None:
        return False
    if primary.id != guild.id:
        return False
    return primary.identity_enabled is not False


def resolve_badge_roles(
    guild: discord.Guild, role_ids: list[str], bot: commands.Bot | None = None
) -> list[discord.Role]:
    """Resolve configured role ids into roles this bot can assign."""
    me = guild.me
    roles: list[discord.Role] = []
    perms_checker = None
    if bot:
        perms_checker = bot.perms
    elif hasattr(guild, "_state") and hasattr(guild._state, "_get_client"):
        client = guild._state._get_client()
        if client and hasattr(client, "perms"):
            perms_checker = client.perms

    for rid in role_ids:
        try:
            role = guild.get_role(int(rid))
        except (ValueError, TypeError):
            continue
        if role and not role.managed and (me is None or role < me.top_role):
            if perms_checker and perms_checker.has_dangerous_perms(role):
                continue
            roles.append(role)
    return roles


async def apply_badge_roles(
    guild: discord.Guild,
    member: discord.Member,
    role_ids: list[str],
    bot: commands.Bot | None = None,
) -> str | None:
    """Add or remove badge roles for a member based on tag status."""
    if member.bot:
        return None

    roles = resolve_badge_roles(guild, role_ids, bot=bot)
    if not roles:
        return None

    if is_repping(member, guild):
        to_add = [r for r in roles if r not in member.roles]
        if to_add:
            try:
                await member.add_roles(*to_add, reason="Displaying server tag (badge)")
                await logs.role_change(bot, member, "guild_tag_role", to_add)
                return "added"
            except discord.HTTPException:
                return None
    else:
        to_remove = [r for r in roles if r in member.roles]
        if to_remove:
            try:
                await member.remove_roles(*to_remove, reason="No longer displaying server tag (badge)")
                await logs.role_change(bot, member, "guild_tag_role", to_remove, given=False)
                return "removed"
            except discord.HTTPException:
                return None

    return None


class Badge(commands.Cog):
    """Reward members who display this server's tag (server tag / guild tag)."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.group(
        name="badge",
        aliases=["servertag"],
        description="Reward members who display this server's tag with a role",
        syntax="{prefix}badge (subcommand)",
        example="{prefix}badge role add Repper",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
    )
    async def badge(self, ctx: commands.Context):
        """Show the server tag (badge) overview."""
        return await ctx.invoke(self.badge_overview)

    @badge.command(
        name="menu",
        aliases=["overview", "status", "settings", "config"],
        description="View the Guild Tag Rewards configuration",
        syntax="{prefix}badge menu",
        example="{prefix}badge menu",
        permission="manage_guild",
        bot="none",
        extras={"legacy_name": "badge overview"},
    )
    async def badge_overview(self, ctx: commands.Context):
        config = await self.bot.guildsdb.get_badge(str(ctx.guild.id)) or {}
        role_ids = await self.bot.guildsdb.get_badge_roles(str(ctx.guild.id))

        enabled = bool(config.get("enabled", False)) and bool(role_ids)
        channel_id = config.get("channel_id")
        message = config.get("message")

        repping = sum(1 for m in ctx.guild.members if not m.bot and is_repping(m, ctx.guild))

        embed_color = await embeds.getcolor_for_guild(self.bot, ctx.guild.id)
        embed = discord.Embed(title=f"{ctx.guild.name} server tag overview", color=embed_color)
        embed.set_author(name=ctx.guild.name, icon_url=ctx.guild.icon.url if ctx.guild.icon else None)

        status = emote.enabled if enabled else emote.disabled
        embed.add_field(
            name="Server tag rewards", value=(f"> status {status}\n> members repping **{repping}**"), inline=True
        )

        announce_lines = []
        if channel_id:
            ch = await self.bot.find.resolve_message_channel(ctx.guild, int(channel_id))
            announce_lines.append(f"> channel {ch.mention if ch else '*deleted channel*'}")
        else:
            announce_lines.append("> channel *not set* - use `/badge channel`")
        announce_lines.append(f"> message **{'custom' if message else 'default'}**")
        embed.add_field(name="Announcement", value="\n".join(announce_lines), inline=True)

        roles_value = f"> **{len(role_ids)}** configured"
        if role_ids:
            role_lines = []
            for rid in role_ids[:5]:
                role = ctx.guild.get_role(int(rid))
                role_lines.append(f"> {role.mention if role else f'<@&{rid}>'}")
            if len(role_ids) > 5:
                role_lines.append(f"> *...and {len(role_ids) - 5} more*")
            roles_value = "\n".join(role_lines)
        embed.add_field(name=f"Reward roles ({len(role_ids)})", value=roles_value, inline=False)

        if not role_ids:
            embed.set_footer(text="Add a role with /badge role add to activate")

        return await ctx.send(
            view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
            allowed_mentions=ALLOWED_MENTIONS,
        )

    @badge.command(
        name="sync",
        description="Sync guild tag member roles",
        syntax="{prefix}badge sync",
        example="{prefix}badge sync",
        permission="administrator",
        bot="manage_roles",
    )
    @commands.cooldown(1, 1800, commands.BucketType.guild)
    async def badge_sync(self, ctx: commands.Context):
        role_ids = await self.bot.guildsdb.get_badge_roles(str(ctx.guild.id))
        if not role_ids:
            return await embeds.warn(ctx, "No **badge roles** have been set up. Add one with `/badge role add`")

        msg = await embeds.wait(ctx, "Syncing server tag roles for all members...")

        added = 0
        removed = 0
        for member in ctx.guild.members:
            if member.bot:
                continue
            result = await apply_badge_roles(ctx.guild, member, role_ids, bot=self.bot)
            if result == "added":
                added += 1
            elif result == "removed":
                removed += 1

        return await embeds.success(
            ctx,
            f"Added to **{added}** members\nRemoved from **{removed}** members",
            message=msg,
        )

    @badge.command(
        name="channel",
        description="Set the channel or thread for server tag announcements",
        syntax="{prefix}badge channel (channel)",
        example="{prefix}badge channel #tags",
        permission="administrator",
        bot="none",
    )
    async def badge_channel(self, ctx: commands.Context, channel: str = None):
        config = await self.bot.guildsdb.get_badge(str(ctx.guild.id))

        if channel is None:
            channel_id = config.get("channel_id") if config else None
            if channel_id:
                ch = await self.bot.find.resolve_message_channel(ctx.guild, int(channel_id))
                if ch:
                    return await embeds.default(ctx, f"Server tag announcements are sent to {ch.mention}")
            return await embeds.warn(ctx, "No **announcement channel** is set. Use `/badge channel #channel`")

        if channel.lower() == "remove":
            await self.bot.guildsdb.set_badge(str(ctx.guild.id), channel_id=None)
            return await embeds.success(ctx, "Removed the server tag **announcement channel**")

        result = await self.bot.find.messagechannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        target_channel = result.result
        await self.bot.guildsdb.set_badge(str(ctx.guild.id), channel_id=str(target_channel.id))
        return await embeds.success(ctx, f"Set the server tag announcement channel to {target_channel.mention}")

    @badge.command(
        name="message",
        description="Set the server tag announcement message (supports embed code)",
        syntax="{prefix}badge message (message)",
        example="{prefix}badge message {user.mention} is repping our tag!",
        permission="administrator",
        bot="none",
    )
    async def badge_message(self, ctx: commands.Context, *, message: str = None):
        variables_text = (
            "`{user}` `{user.mention}` `{user.name}` `{user.display_avatar}`\n"
            "`{guild.name}` `{guild.count}` `{guild.icon}`\n"
            "Supports full embed code (`{embed}$v{...}`)"
        )

        if message is None or message.lower() == "view":
            config = await self.bot.guildsdb.get_badge(str(ctx.guild.id))
            current = (config.get("message") if config else None) or DEFAULT_MESSAGE

            embed_color = await embeds.getcolor_for_guild(self.bot, ctx.guild.id)
            embed = discord.Embed(title="Server tag announcement message", color=embed_color)
            embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
            embed.description = f"```{current}```"
            embed.add_field(name="Variables", value=variables_text, inline=False)
            return await ctx.send(
                view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
                allowed_mentions=ALLOWED_MENTIONS,
            )

        if message.lower() == "reset":
            await self.bot.guildsdb.set_badge(str(ctx.guild.id), message=None)
            return await embeds.success(ctx, "Reset the server tag announcement message to **default**")

        if len(message) > 2000:
            return await embeds.warn(ctx, "Message must be **2000 characters** or less")

        await self.bot.guildsdb.set_badge(str(ctx.guild.id), message=message)
        return await embeds.success(ctx, "Updated the server tag **announcement message**")

    @badge.group(
        name="role",
        aliases=["roles"],
        description="Manage the roles granted for displaying the server tag",
        syntax="{prefix}badge role (subcommand)",
        example="{prefix}badge role add Repper",
        permission="administrator",
        bot="none",
        invoke_without_command=True,
    )
    async def badge_role(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="badge role")

    @badge_role.command(
        name="add",
        description="Add a role granted while a member displays the server tag",
        syntax="{prefix}badge role add (role)",
        example="{prefix}badge role add Repper",
        permission="administrator",
        bot="none",
    )
    async def badge_role_add(self, ctx: commands.Context, *, role: discord.Role = None):
        if not role:
            return await ctx.invoke(self.bot.get_command("help"), command="badge role add")

        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role_obj = result.result

        if role_obj >= ctx.guild.me.top_role:
            return await embeds.warn(
                ctx, f"I **can't** assign {role_obj.mention}, it's **higher or equal** to my top role"
            )

        if role_obj.managed:
            return await embeds.warn(ctx, f"{role_obj.mention} is a **managed role** and can't be assigned")

        if not await self.bot.perms.check_dangerous_perms(ctx, role_obj):
            return

        role_ids = await self.bot.guildsdb.get_badge_roles(str(ctx.guild.id))

        if str(role_obj.id) in role_ids:
            return await embeds.warn(ctx, f"{role_obj.mention} is **already** a badge role")

        if len(role_ids) >= MAX_BADGE_ROLES:
            return await embeds.warn(ctx, f"You have reached the **maximum** of **{MAX_BADGE_ROLES} badge roles**")

        await self.bot.guildsdb.add_badge_role(str(ctx.guild.id), str(role_obj.id))
        await self.bot.guildsdb.set_badge(str(ctx.guild.id), enabled=True)

        return await embeds.success(
            ctx, f"Added {role_obj.mention} as a **badge role**. Run `/badge sync` to apply it now"
        )

    @badge_role.command(
        name="remove",
        aliases=["delete"],
        description="Remove a role from the server tag rewards",
        syntax="{prefix}badge role remove (role)",
        example="{prefix}badge role remove Repper",
        permission="administrator",
        bot="none",
    )
    async def badge_role_remove(self, ctx: commands.Context, *, role: discord.Role = None):
        if not role:
            return await ctx.invoke(self.bot.get_command("help"), command="badge role remove")

        role_ids = await self.bot.guildsdb.get_badge_roles(str(ctx.guild.id))
        if not role_ids:
            return await embeds.warn(ctx, "No **badge roles** have been set up")

        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role_obj = result.result

        if str(role_obj.id) not in role_ids:
            return await embeds.warn(ctx, f"{role_obj.mention} is **not** a badge role")

        await self.bot.guildsdb.remove_badge_role(str(ctx.guild.id), str(role_obj.id))

        remaining = [r for r in role_ids if r != str(role_obj.id)]
        if not remaining:
            await self.bot.guildsdb.set_badge(str(ctx.guild.id), enabled=False)

        return await embeds.success(ctx, f"Removed {role_obj.mention} from the **badge roles**")

    @badge_role.command(
        name="list",
        aliases=["view"],
        description="List all server tag reward roles",
        syntax="{prefix}badge role list",
        example="{prefix}badge role list",
        permission="manage_guild",
        bot="none",
    )
    async def badge_role_list(self, ctx: commands.Context):
        role_ids = await self.bot.guildsdb.get_badge_roles(str(ctx.guild.id))
        if not role_ids:
            return await embeds.warn(ctx, "No **badge roles** have been set up")

        valid_roles = []
        for rid in role_ids:
            role = ctx.guild.get_role(int(rid))
            if role:
                valid_roles.append(role)

        if not valid_roles:
            return await embeds.warn(ctx, "No **badge roles** have been set up")

        def format_role(idx: int, role: discord.Role) -> str:
            return f"{idx}. {role.mention}"

        return await embeds.list_paginated(
            ctx=ctx,
            items=valid_roles,
            title=f"Badge roles in {ctx.guild.name}",
            formatter=format_role,
            empty_message="No badge roles have been set up",
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(Badge(bot))
