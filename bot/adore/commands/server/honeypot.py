import discord
import embeds.embed as embeds
from discord.ext import commands
from utils import slash
from utils.honeypot import (
    VALID_PUNISHMENTS,
    build_honeypot_warning_view,
    punishment_phrase,
)
from utils.setup import hybrid


class Honeypot(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.group(
        name="honeypot",
        aliases=["honeytrap", "hp"],
        description="Set up a bait channel to catch spammers",
        syntax="{prefix}honeypot (subcommand) (args)",
        example="{prefix}honeypot add #dont-type-here",
        permission="administrator",
        bot="ban_members",
        invoke_without_command=True,
    )
    async def honeypot(self, ctx: commands.Context):
        return await ctx.invoke(self.honeypot_list)

    @honeypot.command(
        name="add",
        description="Add a honeypot bait channel",
        syntax="{prefix}honeypot add (channel) [punishment]",
        example="{prefix}honeypot add #dont-type-here softban",
        permission="administrator",
        bot="ban_members",
    )
    async def honeypot_add(self, ctx: commands.Context, channel: discord.TextChannel = None, punishment: str = None):
        if not channel:
            return await ctx.invoke(self.bot.get_command("help"), command="honeypot add")

        result = await self.bot.find.textchannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        channel = result.result
        punishment = (punishment or "softban").lower()
        if punishment not in VALID_PUNISHMENTS:
            return await embeds.warn(
                ctx,
                f"Invalid punishment - use **{'**, **'.join(VALID_PUNISHMENTS)}**",
            )

        existing = await self.bot.guildsdb.get_honeypot_channels(str(ctx.guild.id))
        if channel.id in [row["channel_id"] for row in existing]:
            return await embeds.warn(ctx, f"{channel.mention} is **already** a honeypot channel")

        if len(existing) >= 10:
            return await embeds.warn(ctx, "You have reached the **maximum** of **10 honeypot channels**")

        me = ctx.guild.me
        perms = channel.permissions_for(me)
        if not perms.send_messages or not perms.embed_links or not perms.view_channel:
            return await embeds.warn(
                ctx,
                f"I need **View Channel**, **Send Messages**, and **Embed Links** in {channel.mention}",
            )

        if punishment in ("softban", "ban") and not me.guild_permissions.ban_members:
            return await embeds.warn(ctx, "I need the **Ban Members** permission to use this punishment")
        if punishment == "kick" and not me.guild_permissions.kick_members:
            return await embeds.warn(ctx, "I need the **Kick Members** permission to use this punishment")

        view = build_honeypot_warning_view(kicks=0, punishment=punishment)
        try:
            bait = await channel.send(view=view)
        except discord.Forbidden:
            return await embeds.warn(ctx, f"I **can't send messages** in {channel.mention}")
        except discord.HTTPException:
            return await embeds.deny(ctx, f"Failed to send the honeypot message in {channel.mention}")

        await self.bot.guildsdb.add_honeypot_channel(
            str(ctx.guild.id),
            channel.id,
            punishment=punishment,
            message_id=bait.id,
        )

        return await embeds.success(
            ctx,
            f"Set {channel.mention} as a **honeypot** with punishment **{punishment}**, "
            f"anyone who sends a message there will receive {punishment_phrase(punishment)}",
        )

    @honeypot.command(
        name="remove",
        description="Remove a honeypot bait channel",
        syntax="{prefix}honeypot remove (channel)",
        example="{prefix}honeypot remove #dont-type-here",
        permission="administrator",
        bot="none",
    )
    async def honeypot_remove(self, ctx: commands.Context, channel: discord.TextChannel = None):
        if not channel:
            return await ctx.invoke(self.bot.get_command("help"), command="honeypot remove")

        result = await self.bot.find.textchannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        channel = result.result
        config = await self.bot.guildsdb.get_honeypot_channel(str(ctx.guild.id), channel.id)
        if not config:
            return await embeds.warn(ctx, f"{channel.mention} is **not** a honeypot channel")

        if config.get("message_id"):
            try:
                msg = await channel.fetch_message(config["message_id"])
                await msg.delete()
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass

        await self.bot.guildsdb.remove_honeypot_channel(str(ctx.guild.id), channel.id)
        return await embeds.success(ctx, f"Removed {channel.mention} as a **honeypot channel**")

    @honeypot.command(
        name="list",
        description="List all honeypot bait channels",
        syntax="{prefix}honeypot list",
        example="{prefix}honeypot list",
        permission="administrator",
        bot="none",
    )
    async def honeypot_list(self, ctx: commands.Context):
        rows = await self.bot.guildsdb.get_honeypot_channels(str(ctx.guild.id))

        valid_items = []
        for row in rows:
            channel = ctx.guild.get_channel(row["channel_id"])
            if channel:
                valid_items.append((channel, row))
            else:
                await self.bot.guildsdb.remove_honeypot_channel(str(ctx.guild.id), row["channel_id"])

        def format_honeypot(idx: int, item) -> str:
            channel, row = item
            return (
                f"{idx}. {channel.mention} - **{row.get('punishment', 'softban')}** (kicks: **{row.get('kicks', 0)}**)"
            )

        return await embeds.list_paginated(
            ctx=ctx,
            items=valid_items,
            title=f"Honeypot Channels in {ctx.guild.name}",
            formatter=format_honeypot,
            empty_message="This server doesn't have any **honeypot channels** set",
        )


async def setup(bot: commands.Bot):
    cog = Honeypot(bot)
    slash.mount(bot, cog, "antiraid", {"honeypot": "honeypot"})
    await bot.add_cog(cog)
