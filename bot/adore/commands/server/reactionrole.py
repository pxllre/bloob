import logging

import discord
import embeds.embed as embeds
from commands.server._shared import message_from_link, parse_emoji
from discord.ext import commands
from utils import slash
from utils.setup import hybrid

log = logging.getLogger(__name__)


class ReactionRole(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.group(
        name="reactionrole",
        aliases=["rr"],
        description="Manage reaction roles on messages",
        syntax="{prefix}reactionrole (subcommand)",
        example="{prefix}reactionrole add (message link) 🛠️ update",
        permission="manage_roles",
        bot="none",
        invoke_without_command=True,
        fallback="show",
    )
    async def reactionrole(self, ctx: commands.Context):
        return await ctx.invoke(self.reactionrole_list)

    @reactionrole.command(
        name="add",
        description="Add a reaction role to a message",
        syntax="{prefix}reactionrole add (message link) (reaction) (role)",
        example="{prefix}reactionrole add https://discord.com/... ��️ update",
        permission="manage_roles",
        bot="read_message_history,add_reactions",
    )
    async def reactionrole_add(
        self, ctx: commands.Context, link: str = None, reaction: str = None, role: discord.Role = None
    ):
        if not all([link, reaction, role]):
            return await ctx.invoke(self.bot.get_command("help"), command="reactionrole add")

        # Parse emoji
        emoji = parse_emoji(self.bot, reaction)
        if not emoji:
            return await embeds.warn(ctx, "Invalid **emoji** provided")

        # Find the role
        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role = result.result

        message = await message_from_link(ctx.guild, link)
        if not message:
            return await embeds.warn(
                ctx, "Could not find that **message**. Make sure the link is valid and from this server"
            )

        if role.managed:
            return await embeds.warn(ctx, "You cannot use a **managed/integrated role** for reaction roles")

        if not await self.bot.perms.check_dangerous_perms(ctx, role):
            return

        if role >= ctx.guild.me.top_role:
            return await embeds.warn(ctx, f"{role.mention} is **higher than or equal** to my top role")

        if role >= ctx.author.top_role and ctx.author.id != ctx.guild.owner_id:
            return await embeds.warn(ctx, f"{role.mention} is **higher than or equal** to your top role")

        all_reactionroles = await self.bot.guildsdb.get_reaction_roles(str(ctx.guild.id))
        if len(all_reactionroles) >= 500:
            return await embeds.warn(ctx, "You have reached the **maximum** of **500 reaction roles** in this server")

        reactionroles = [rr for rr in all_reactionroles if rr["message_id"] == message.id]

        # Check if role already exists on this message
        existing = next((rr for rr in reactionroles if rr["role_id"] == role.id), None)
        if existing:
            return await embeds.warn(ctx, f"{role.mention} is **already a reaction role** on that message")

        # Check if emoji already exists on this message
        existing_emoji = next((rr for rr in reactionroles if rr["emoji"] == emoji), None)
        if existing_emoji:
            return await embeds.warn(ctx, "That **emoji** is already used on that message")

        if len(reactionroles) >= 20:
            return await embeds.warn(ctx, "That message already has the **maximum** of **20 reaction roles**")

        await self.bot.guildsdb.add_reaction_role(str(ctx.guild.id), message.id, message.channel.id, emoji, role.id)

        # Add the reaction to the message
        try:
            await message.add_reaction(emoji)
        except Exception:
            log.exception("reactionrole_add failed")

        return await embeds.success(ctx, f"Added reaction role {emoji} for {role.mention}")

    @reactionrole.command(
        name="remove",
        description="Remove a reaction role from a message",
        syntax="{prefix}reactionrole remove (message link) (reaction)",
        example="{prefix}reactionrole remove https://discord.com/... 🌟",
        permission="manage_roles",
        bot="read_message_history,manage_messages",
    )
    async def reactionrole_remove(self, ctx: commands.Context, link: str = None, reaction: str = None):
        if not link or not reaction:
            return await ctx.invoke(self.bot.get_command("help"), command="reactionrole remove")

        # Parse emoji
        emoji = parse_emoji(self.bot, reaction)
        if not emoji:
            return await embeds.warn(ctx, "Invalid **emoji** provided")

        message = await message_from_link(ctx.guild, link)
        if not message:
            return await embeds.warn(ctx, "I can't find that **message**")

        reactionroles = await self.bot.guildsdb.get_reaction_roles(str(ctx.guild.id), message.id)

        existing = next((rr for rr in reactionroles if rr["emoji"] == emoji), None)
        if not existing:
            return await embeds.warn(ctx, "That **emoji** is not a reaction role on that message")

        await self.bot.guildsdb.remove_reaction_role(str(ctx.guild.id), message.id, emoji)

        # Remove the reaction from the message
        try:
            await message.clear_reaction(emoji)
        except Exception:
            log.exception("reactionrole_remove failed")

        role = ctx.guild.get_role(existing["role_id"])
        role_mention = role.mention if role else "deleted role"
        return await embeds.success(ctx, f"Removed reaction role {emoji} for {role_mention}")

    @reactionrole.command(
        name="removeall",
        description="Remove all reaction roles from a message",
        syntax="{prefix}reactionrole removeall (message link)",
        example="{prefix}reactionrole removeall https://discord.com/...",
        permission="manage_roles",
        bot="read_message_history,manage_messages",
    )
    async def reactionrole_removeall(self, ctx: commands.Context, link: str = None):
        if not link:
            return await ctx.invoke(self.bot.get_command("help"), command="reactionrole removeall")

        message = await message_from_link(ctx.guild, link)
        if not message:
            return await embeds.warn(ctx, "Could not find that **message**")

        reactionroles = await self.bot.guildsdb.get_reaction_roles(str(ctx.guild.id), message.id)

        if not reactionroles:
            return await embeds.warn(ctx, "That message doesn't have any **reaction roles**")

        count = len(reactionroles)
        await self.bot.guildsdb.clear_reaction_roles(str(ctx.guild.id), message.id)

        # Clear all reactions from the message
        try:
            await message.clear_reactions()
        except Exception:
            log.exception("reactionrole_removeall failed")

        return await embeds.success(ctx, f"Removed **{count}** reaction role(s) from that message")

    @reactionrole.command(
        name="list",
        description="List all reaction roles",
        syntax="{prefix}reactionrole list",
        example="{prefix}reactionrole list",
        permission="manage_roles",
        bot="none",
    )
    async def reactionrole_list(self, ctx: commands.Context):
        reactionroles = await self.bot.guildsdb.get_reaction_roles(str(ctx.guild.id))

        # Filter out deleted roles/channels and clean up
        valid_items = []
        for rr in reactionroles:
            role = ctx.guild.get_role(rr["role_id"])
            channel = ctx.guild.get_channel(rr["channel_id"])
            if role and channel:
                valid_items.append((rr.get("emoji", ""), role, channel))
            else:
                await self.bot.guildsdb.remove_reaction_role(str(ctx.guild.id), rr["message_id"], rr.get("emoji", ""))

        def format_reaction_role(idx: int, item: tuple) -> str:
            emoji, role, channel = item
            return f"{idx}. {emoji} → {role.mention} in {channel.mention}"

        return await embeds.list_paginated(
            ctx=ctx,
            items=valid_items,
            title=f"Reaction Roles in {ctx.guild.name}",
            formatter=format_reaction_role,
            empty_message="This server doesn't have any **reaction roles** set",
        )

    @reactionrole.command(
        name="reset",
        description="Remove all reaction roles",
        syntax="{prefix}reactionrole reset",
        example="{prefix}reactionrole reset",
        permission="manage_roles",
        bot="none",
    )
    async def reactionrole_reset(self, ctx: commands.Context):
        reactionroles = await self.bot.guildsdb.get_reaction_roles(str(ctx.guild.id))

        if not reactionroles:
            return await embeds.warn(ctx, "This server doesn't have any **reaction roles** to reset")

        count = len(reactionroles)

        confirmed, message = await embeds.confirm(ctx, f"reactionrole ({count})")
        if not confirmed:
            return

        await self.bot.guildsdb.clear_reaction_roles(str(ctx.guild.id))

        return await embeds.success(ctx, f"Cleared **{count}** reaction role(s)", message=message)


async def setup(bot: commands.Bot):
    cog = ReactionRole(bot)
    slash.mount(bot, cog, "automation", {"reactionrole": "reactionrole"})
    await bot.add_cog(cog)
