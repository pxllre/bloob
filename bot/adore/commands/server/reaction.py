import discord
import embeds.embed as embeds
from commands.server._shared import parse_emoji
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


class Reaction(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.group(
        name="reaction",
        description="Manage automatic reactions on channels",
        syntax="{prefix}reaction (subcommand)",
        example="{prefix}reaction add #channel 👍 👎",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
    )
    async def reaction(self, ctx: commands.Context):
        return await ctx.invoke(self.reaction_list)

    @reaction.command(
        name="add",
        description="Add reactions to a channel",
        syntax="{prefix}reaction add (channel) (reactions...)",
        example="{prefix}reaction add #media 👍 👎 ❤️",
        permission="manage_guild",
        bot="none",
    )
    async def reaction_add(self, ctx: commands.Context, channel: discord.TextChannel = None, *, reactions: str = None):
        if not channel or not reactions:
            return await ctx.invoke(self.bot.get_command("help"), command="reaction add")

        # Find the channel
        result = await self.bot.find.textchannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        channel = result.result

        # Parse reactions
        emoji_list = reactions.split()
        if not emoji_list:
            return await embeds.warn(ctx, "You must provide at least **1 reaction**")

        valid_emojis = []
        for emoji in emoji_list:
            parsed = parse_emoji(self.bot, emoji)
            if parsed:
                valid_emojis.append(parsed)

        if not valid_emojis:
            return await embeds.warn(ctx, "No valid **emojis** provided")

        if len(valid_emojis) > 3:
            return await embeds.warn(ctx, "You can only add up to **3 reactions** per channel")

        # Check if channel already has reactions
        existing = await self.bot.guildsdb.get_channel_reactions(str(ctx.guild.id), channel.id)
        if existing:
            return await embeds.warn(ctx, f"{channel.mention} **already has reactions set**. Remove them first")

        await self.bot.guildsdb.set_channel_reactions(str(ctx.guild.id), channel.id, valid_emojis)

        # Set channel slowmode to 3 seconds
        try:
            await channel.edit(slowmode_delay=3, reason="Reaction channel setup")
        except (discord.Forbidden, discord.HTTPException):
            pass

        emoji_display = " ".join(valid_emojis)
        return await embeds.success(ctx, f"Added reactions {emoji_display} to {channel.mention}")

    @reaction.command(
        name="remove",
        description="Remove reactions from a channel",
        syntax="{prefix}reaction remove (channel)",
        example="{prefix}reaction remove #media",
        permission="manage_guild",
        bot="none",
    )
    async def reaction_remove(self, ctx: commands.Context, channel: discord.TextChannel = None):
        if not channel:
            return await ctx.invoke(self.bot.get_command("help"), command="reaction remove")

        # Find the channel
        result = await self.bot.find.textchannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        channel = result.result

        existing = await self.bot.guildsdb.get_channel_reactions(str(ctx.guild.id), channel.id)
        if not existing:
            return await embeds.warn(ctx, f"{channel.mention} doesn't have any reactions set")

        await self.bot.guildsdb.remove_channel_reactions(str(ctx.guild.id), channel.id)

        return await embeds.success(ctx, f"Removed reactions from {channel.mention}")

    @reaction.command(
        name="list",
        description="List all channel reactions",
        syntax="{prefix}reaction list",
        example="{prefix}reaction list",
        permission="manage_guild",
        bot="none",
    )
    async def reaction_list(self, ctx: commands.Context):
        all_reactions = await self.bot.guildsdb.get_channel_reactions(str(ctx.guild.id))

        # Filter out deleted channels and clean up stale entries
        valid_items = []
        for cr in all_reactions:
            channel = ctx.guild.get_channel(cr["channel_id"])
            if channel:
                emojis = " ".join(cr.get("emojis", []))
                valid_items.append((channel, emojis))
            else:
                await self.bot.guildsdb.remove_channel_reactions(str(ctx.guild.id), cr["channel_id"])

        def format_reaction(idx: int, item: tuple) -> str:
            channel, emojis = item
            return f"{idx}. {channel.mention} - {emojis}"

        return await embeds.list_paginated(
            ctx=ctx,
            items=valid_items,
            title=f"Channel Reactions in {ctx.guild.name}",
            formatter=format_reaction,
            empty_message="This server doesn't have any **channel reactions** set",
        )

    @reaction.command(
        name="reset",
        description="Remove all channel reactions",
        syntax="{prefix}reaction reset",
        example="{prefix}reaction reset",
        permission="manage_guild",
        bot="none",
    )
    async def reaction_reset(self, ctx: commands.Context):
        all_reactions = await self.bot.guildsdb.get_channel_reactions(str(ctx.guild.id))

        if not all_reactions:
            return await embeds.warn(ctx, "This server doesn't have any **channel reactions** to reset")

        count = len(all_reactions)

        confirmed, message = await embeds.confirm(ctx, f"channel reactions ({count} channels)")
        if not confirmed:
            return

        for cr in all_reactions:
            await self.bot.guildsdb.remove_channel_reactions(str(ctx.guild.id), cr["channel_id"])

        return await embeds.success(ctx, f"Cleared reactions from **{count}** channel(s)", message=message)


async def setup(bot: commands.Bot):
    cog = Reaction(bot)
    slash.mount(bot, cog, "automation", {"reaction": "reaction"})
    await bot.add_cog(cog)
