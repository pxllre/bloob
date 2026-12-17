import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from handlers.permission import bot_missing
from utils.setup import hybrid


class ForceNick(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _has_permission(self, ctx: commands.Context) -> bool:
        """Check if author has permission to manage nicknames (including fake perms/owner/dev)."""
        if not ctx.guild:
            return False
        if ctx.author == ctx.guild.owner or ctx.author.id == ctx.guild.owner_id:
            return True
        if self.bot.perms:
            if self.bot.perms.isdeveloper(ctx.author.id) or await self.bot.perms.isowner(ctx):
                return True
            allowed, _ = await self.bot.perms.resolve(ctx.guild, ctx.author, "manage_nicknames")
            if allowed:
                return True
        author_perms = getattr(ctx.author, "guild_permissions", None)
        if author_perms and (author_perms.administrator or author_perms.manage_nicknames):
            return True
        user_roles = [r.id for r in ctx.author.roles] if hasattr(ctx.author, "roles") else []
        if user_roles and self.bot.guildsdb:
            if await self.bot.guildsdb.has_fake_permission(
                str(ctx.guild.id), user_roles, "manage_nicknames"
            ) or await self.bot.guildsdb.has_fake_permission(str(ctx.guild.id), user_roles, "administrator"):
                return True
        return False

    @hybrid.group(
        name="forcenickname",
        aliases=["forcenick", "fn"],
        description="Force a members current nickname",
        syntax="{prefix}forcenickname set (user) (nickname)",
        example="{prefix}forcenickname set alice Ali",
        permission="none",
        bot="manage_nicknames",
        invoke_without_command=True,
        fallback="set",
    )
    @app_commands.describe(
        member="The member whose nickname to lock", nickname="The nickname to force (leave empty to remove)"
    )
    async def forcenick(self, ctx: commands.Context, member: discord.Member = None, *, nickname: str = None):
        if member is None:
            return await ctx.invoke(self.bot.get_command("help"), command="forcenickname")

        if not ctx.guild:
            return await embeds.warn(ctx, "This command can only be used in a server.")

        has_perm = await self._has_permission(ctx)
        token_consumed = False
        token_item_id = "forcenick"
        if not has_perm:
            if not self.bot.inventorydb:
                return await embeds.warn(ctx, "Inventory service is currently unavailable.")
            owned = await self.bot.inventorydb.get_item_count(ctx.author.id, "forcenick")
            if owned > 0:
                token_item_id = "forcenick"
            else:
                owned_fn = await self.bot.inventorydb.get_item_count(ctx.author.id, "fn")
                if owned_fn > 0:
                    token_item_id = "fn"
                    owned = owned_fn
            if owned <= 0:
                return await embeds.warn(
                    ctx,
                    f"You need the **Manage Nicknames** permission to use this command, "
                    f"or a **Force Nickname** token from `{ctx.prefix}store`.",
                )
            if not nickname:
                return await embeds.warn(
                    ctx,
                    "Please provide the nickname to force!\nUsage: `/forcenickname set`",
                )
            token_consumed = True

        # Find the member
        result = await self.bot.find.member(ctx.guild, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result

        if member.bot:
            return await embeds.warn(ctx, "You cannot force a bot's nickname.")

        # If user has staff permission but target is higher role, check if they own a Force Nickname token to bypass role hierarchy
        if (
            not token_consumed
            and member.top_role > ctx.author.top_role
            and ctx.author.id != ctx.guild.owner_id
            and nickname
        ):
            if self.bot.inventorydb:
                owned = await self.bot.inventorydb.get_item_count(ctx.author.id, "forcenick")
                if owned > 0:
                    token_item_id = "forcenick"
                    token_consumed = True
                else:
                    owned_fn = await self.bot.inventorydb.get_item_count(ctx.author.id, "fn")
                    if owned_fn > 0:
                        token_item_id = "fn"
                        token_consumed = True

        if token_consumed:
            # Token usage: protect server owner, fake owner, admins, and bot hierarchy
            if member.id == ctx.guild.owner_id or member == ctx.guild.owner:
                return await embeds.warn(ctx, "You cannot force the server owner's nickname.")
            if await self.bot.perms.isfakeowner(ctx.guild.id, member.id):
                return await embeds.warn(ctx, "You cannot force the fake owner's nickname.")

            target_perms = getattr(member, "guild_permissions", None)
            target_has_admin = getattr(target_perms, "administrator", False) if target_perms else False
            target_roles = [r.id for r in member.roles] if hasattr(member, "roles") else []
            target_fake_admin = (
                await self.bot.guildsdb.has_fake_permission(str(ctx.guild.id), target_roles, "administrator")
                if (target_roles and self.bot.guildsdb)
                else False
            )
            if target_has_admin or target_fake_admin:
                return await embeds.warn(ctx, "You cannot force the nickname of an administrator.")

            if ctx.guild.me.top_role <= member.top_role:
                return await embeds.warn(ctx, "I do not have sufficient permissions to change that member's nickname.")
        else:
            # Check hierarchy for staff moderation command (allow self-forcenick)
            if member != ctx.author:
                if not await self.bot.perms.checkhierarchy(ctx, member, "forcenick", allow_self=True):
                    return

        guild_id = str(ctx.guild.id)
        user_id = str(member.id)

        # Check for existing forcenick using normalized table
        existing = await self.bot.guildsdb.get_forcenick(guild_id, user_id)

        # fn @user - toggle (reset if forced, force current name if not)
        if nickname is None:
            if existing:
                # Remove forcenick using normalized table
                await self.bot.guildsdb.remove_forcenick(guild_id, user_id)
                try:
                    await member.edit(nick=None, reason=f"Forcenick removed by {ctx.author}")
                except (discord.Forbidden, discord.HTTPException):
                    pass

                return await embeds.success(ctx, f"Removed **forcenick** from **{member.name}**")
            else:
                # Force their current display name
                nickname = member.display_name

        # fn @user name - set forcenick using normalized table
        if nickname:
            nickname = nickname[:32]

        try:
            await member.edit(
                nick=nickname,
                reason=f"Forcenick set by {ctx.author}" + (" (via store token)" if token_consumed else ""),
            )
        except (discord.Forbidden, discord.HTTPException):
            return await embeds.warn(ctx, bot_missing(ctx))

        await self.bot.guildsdb.add_forcenick(guild_id, user_id, nickname)

        if token_consumed:
            await self.bot.inventorydb.remove_item(ctx.author.id, token_item_id, 1)
            from commands.fun.economy.store import STORE_ITEMS, build_item_action_card

            item = STORE_ITEMS.get(
                "forcenick",
                {
                    "id": "forcenick",
                    "name": "Force Nickname",
                    "emoji": "🏷️",
                    "type": "Moderation / Server Action",
                },
            )
            card = build_item_action_card(
                user=ctx.author,
                item=item,
                title="🏷️ Force Nickname Activated",
                description=f"Successfully forced and locked **{member.mention}**'s server nickname!",
                fields=[
                    ("Target", member.mention, True),
                    ("New Nickname", f"`{nickname}`", True),
                    ("Item Consumed", "1x Force Nickname", True),
                ],
                footer="Bloob Server Commands",
            )
            return await ctx.send(view=card, allowed_mentions=embeds.ALLOWED_MENTIONS)

        await embeds.success(ctx, f"**{member.name}** is now **forcenicked** to `{nickname}`")

    @forcenick.command(
        name="remove",
        description="Stop forcing a member's nickname",
        syntax="{prefix}forcenickname remove (member)",
        example="{prefix}forcenickname remove bob",
        permission="manage_nicknames",
        bot="manage_nicknames",
    )
    @app_commands.describe(member="The member whose nickname to stop forcing")
    async def forcenick_remove(self, ctx: commands.Context, member: discord.Member):
        if not await self.bot.guildsdb.remove_forcenick(str(ctx.guild.id), str(member.id)):
            return await embeds.warn(ctx, f"**{member.name}** isn't **forcenicked**")
        try:
            await member.edit(nick=None, reason=f"Forcenick removed by {ctx.author}")
        except discord.HTTPException:
            pass
        return await embeds.success(ctx, f"Removed **forcenick** from **{member.name}**")

    @forcenick.command(
        name="list",
        description="View a list of all forced nicknames",
        syntax="{prefix}forcenickname list",
        example="{prefix}forcenickname list",
        permission="manage_nicknames",
        bot="none",
    )
    async def forcenick_list(self, ctx: commands.Context):
        # Get forcenicks from normalized table
        forcenick_records = await self.bot.guildsdb.get_forcenicks(str(ctx.guild.id))

        valid_items = []
        stale_ids = []

        for entry in forcenick_records:
            user_id = str(entry["user_id"])
            nickname = entry["nickname"]
            member = ctx.guild.get_member(int(user_id))

            if member:
                valid_items.append((member.name, nickname, False))
            else:
                # Keep entries for members who left but mark them
                valid_items.append((f"<@{user_id}>", nickname, True))
                stale_ids.append(user_id)

        # Clean up stale entries
        for uid in stale_ids:
            await self.bot.guildsdb.remove_forcenick(str(ctx.guild.id), uid)

        def format_forcenick(idx: int, item: tuple) -> str:
            name, nickname, left = item
            status = " *(left)*" if left else ""
            return f"{idx}. **{name}** - `{nickname}`{status}"

        return await embeds.list_paginated(
            ctx=ctx,
            items=valid_items,
            title=f"Forcenicked Members in {ctx.guild.name}",
            formatter=format_forcenick,
            empty_message="There are **no forcenicked members** in this server",
        )


async def setup(bot: commands.Bot):
    cog = ForceNick(bot)
    await bot.add_cog(cog)
