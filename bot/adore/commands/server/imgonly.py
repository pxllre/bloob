import discord
import embeds.embed as embeds
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


class ImageOnly(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.group(
        name="imgonly",
        aliases=["imageonly", "mediaonly", "io"],
        description="Manage image/media-only channels (text messages are auto-deleted)",
        syntax="{prefix}imgonly (subcommand)",
        example="{prefix}imgonly add #media",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
    )
    async def imgonly(self, ctx: commands.Context):
        return await ctx.invoke(self.imgonly_list)

    @imgonly.command(
        name="add",
        description="Set a gallery channel",
        syntax="{prefix}imgonly add (channel)",
        example="{prefix}imgonly add #media",
        permission="manage_guild",
        bot="none",
    )
    async def imgonly_add(self, ctx: commands.Context, channel: discord.TextChannel = None):
        if not channel:
            return await ctx.invoke(self.bot.get_command("help"), command="imgonly add")

        # Find the channel
        result = await self.bot.find.textchannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        channel = result.result

        # Check if channel already has imgonly
        imgonly_channels = await self.bot.guildsdb.get_imgonly_channels(str(ctx.guild.id))

        if channel.id in [ch["channel_id"] for ch in imgonly_channels]:
            return await embeds.warn(ctx, f"{channel.mention} is **already** an image-only channel")

        if len(imgonly_channels) >= 25:
            return await embeds.warn(ctx, "You have reached the **maximum** of **25 image-only channels**")

        await self.bot.guildsdb.add_imgonly_channel(str(ctx.guild.id), channel.id)

        return await embeds.success(
            ctx,
            f"Added {channel.mention} as an **image-only channel**, "
            f"*messages without images, videos, or attachments will be auto-deleted*",
        )

    @imgonly.command(
        name="remove",
        description="Remove a gallery channel",
        syntax="{prefix}imgonly remove (channel)",
        example="{prefix}imgonly remove #media",
        permission="manage_guild",
        bot="none",
    )
    async def imgonly_remove(self, ctx: commands.Context, channel: discord.TextChannel = None):
        if not channel:
            return await ctx.invoke(self.bot.get_command("help"), command="imgonly remove")

        # Find the channel
        result = await self.bot.find.textchannel(ctx.guild, channel)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        channel = result.result

        # Check if channel has imgonly
        imgonly_channels = await self.bot.guildsdb.get_imgonly_channels(str(ctx.guild.id))

        if channel.id not in [ch["channel_id"] for ch in imgonly_channels]:
            return await embeds.warn(ctx, f"{channel.mention} is **not** an image-only channel")

        await self.bot.guildsdb.remove_imgonly_channel(str(ctx.guild.id), channel.id)

        return await embeds.success(ctx, f"Removed {channel.mention} from **image-only channels**")

    @imgonly.command(
        name="list",
        description="List all image-only channels",
        syntax="{prefix}imgonly list",
        example="{prefix}imgonly list",
        permission="manage_guild",
        bot="none",
    )
    async def imgonly_list(self, ctx: commands.Context):
        imgonly_channels = await self.bot.guildsdb.get_imgonly_channels(str(ctx.guild.id))

        # Filter out deleted channels and clean up stale entries
        valid_items = []
        for io_ch in imgonly_channels:
            channel = ctx.guild.get_channel(io_ch["channel_id"])
            if channel:
                valid_items.append(channel)
            else:
                await self.bot.guildsdb.remove_imgonly_channel(str(ctx.guild.id), io_ch["channel_id"])

        def format_imgonly(idx: int, channel: discord.TextChannel) -> str:
            return f"{idx}. {channel.mention}"

        return await embeds.list_paginated(
            ctx=ctx,
            items=valid_items,
            title=f"Image-Only Channels in {ctx.guild.name}",
            formatter=format_imgonly,
            empty_message="This server doesn't have any **image-only channels** set",
        )

    @imgonly.command(
        name="reset",
        description="Remove all image-only channels",
        syntax="{prefix}imgonly reset",
        example="{prefix}imgonly reset",
        permission="manage_guild",
        bot="none",
    )
    async def imgonly_reset(self, ctx: commands.Context):
        imgonly_channels = await self.bot.guildsdb.get_imgonly_channels(str(ctx.guild.id))

        if not imgonly_channels:
            return await embeds.warn(ctx, "This server doesn't have any **image-only channels** to reset")

        count = len(imgonly_channels)

        confirmed, message = await embeds.confirm(ctx, f"image-only channel ({count})")
        if not confirmed:
            return

        # Remove all imgonly channels for this guild
        for io_ch in imgonly_channels:
            await self.bot.guildsdb.remove_imgonly_channel(str(ctx.guild.id), io_ch["channel_id"])

        return await embeds.success(ctx, f"Cleared **{count}** image-only channel(s)", message=message)


async def setup(bot: commands.Bot):
    cog = ImageOnly(bot)
    slash.mount(bot, cog, "setup", {"imgonly": "imgonly"})
    await bot.add_cog(cog)
