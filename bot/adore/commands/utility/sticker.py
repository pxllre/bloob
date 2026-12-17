import io
import re

import aiohttp
import discord
import embeds.embed as embeds
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


class Sticker(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.message_link_pattern = re.compile(
            r"https?://(?:ptb\.|canary\.)?discord(?:app)?\.com/channels/(\d+)/(\d+)/(\d+)"
        )
        # Pattern to match invite links in sticker names
        self.invite_pattern = re.compile(r"(?:discord\.gg/|\.gg/|gg/|/)[a-zA-Z0-9]+", re.IGNORECASE)

    async def tag_sticker_name(self, guild: discord.Guild, original_name: str) -> str:
        """Add server tag to sticker name at the end"""
        # Get server vanity URL or use server name
        if guild.vanity_url_code:
            server_tag = f".gg/{guild.vanity_url_code}"
        else:
            # Use server name, clean it up for sticker naming
            server_name = re.sub(r"[^a-zA-Z0-9\s]", "", guild.name).strip()
            server_tag = server_name if server_name else "sticker"

        # Add server tag to the end of the name
        final_name = f"{original_name} {server_tag}"

        # Discord sticker names have a 30 character limit
        if len(final_name) > 30:
            # Truncate the original name to fit with the server tag
            max_name_length = 30 - len(server_tag) - 1  # -1 for the space
            if max_name_length > 0:
                original_name = original_name[:max_name_length].strip()
                final_name = f"{original_name} {server_tag}"
            else:
                # If server tag is too long, just use it
                final_name = server_tag[:30]

        return final_name

    async def cleanup_sticker_name(self, guild: discord.Guild, original_name: str) -> str:
        """Clean up sticker name by removing invite links"""
        # Remove invite links from the name
        cleaned_name = self.invite_pattern.sub("", original_name).strip()

        # If name is empty after cleanup, use "sticker"
        if not cleaned_name:
            cleaned_name = "sticker"

        return cleaned_name

    async def download_asset(self, url: str) -> bytes:
        """Download an asset from URL"""
        async with aiohttp.ClientSession() as session:
            async with session.get(url) as resp:
                if resp.status == 200:
                    return await resp.read()
        return None

    async def fetch_message_from_link(self, ctx: commands.Context, link: str) -> discord.Message:
        """Fetch a message from a Discord message link"""
        match = self.message_link_pattern.match(link)
        if not match:
            return None

        guild_id, channel_id, message_id = map(int, match.groups())

        try:
            channel = self.bot.get_channel(channel_id)
            if not channel:
                channel = await self.bot.fetch_channel(channel_id)
            return await channel.fetch_message(message_id)
        except Exception:
            return None

    @hybrid.group(
        name="sticker",
        description="Manage server stickers",
        syntax="{prefix}sticker (subcommand)",
        example="{prefix}sticker add (message link)",
        permission="manage_expressions",
        bot="none",
        invoke_without_command=True,
        fallback="show",
    )
    async def sticker(self, ctx: commands.Context):
        return await ctx.invoke(self.sticker_list)

    @sticker.command(
        name="add",
        description="Download a sticker and add it to the server",
        syntax="{prefix}sticker add (message link)",
        example="{prefix}sticker add https://discord.com/channels/.../...",
        permission="manage_expressions",
        bot="manage_expressions,read_message_history",
    )
    async def sticker_add(self, ctx: commands.Context, *, link: str = None):
        if not link:
            return await embeds.warn(ctx, "Please provide a **message link** containing a sticker")

        message = await self.fetch_message_from_link(ctx, link)
        if not message:
            return await embeds.warn(ctx, "Could not fetch the message from that **link**")

        if not message.stickers:
            return await embeds.warn(ctx, "That message doesn't contain any **stickers**")

        results = []
        for sticker_item in message.stickers:
            try:
                fetched = await sticker_item.fetch()
            except Exception:
                results.append(f"Failed to fetch sticker **{sticker_item.name}**")
                continue

            data = await self.download_asset(fetched.url)
            if not data:
                results.append(f"Failed to download sticker **{sticker_item.name}**")
                continue

            try:
                # Clean up the sticker name
                cleaned_name = await self.cleanup_sticker_name(ctx.guild, sticker_item.name)

                file = discord.File(fp=io.BytesIO(data), filename=f"{sticker_item.name}.png")
                created = await ctx.guild.create_sticker(
                    name=cleaned_name, description=fetched.description or "Added sticker", emoji="😀", file=file
                )
                results.append(f"Added sticker **{created.name}**")
            except discord.HTTPException as e:
                print(f"[Sticker] Failed to add sticker {sticker_item.name}: {e}")
                if "maximum" in str(e).lower():
                    results.append("Server has reached the **sticker limit**")
                    break
                results.append(f"Failed to add sticker **{sticker_item.name}**")

        if results:
            # Count successful additions
            success_count = len([r for r in results if "Added sticker" in r])
            if success_count > 1:
                return await embeds.success(ctx, f"Successfully added **{success_count}** stickers")
            else:
                return await embeds.success(ctx, "\n".join(results))

    @sticker.command(
        name="cleanup",
        description="Clean up all server stickers by removing invite links and adding server tags",
        syntax="{prefix}sticker cleanup",
        example="{prefix}sticker cleanup",
        permission="manage_expressions",
        bot="manage_expressions",
    )
    async def sticker_cleanup(self, ctx: commands.Context):
        stickers = ctx.guild.stickers

        if not stickers:
            return await embeds.warn(ctx, "This server doesn't have any **stickers** to clean up")

        # Step 1: Confirm with user
        confirmed, message = await embeds.confirm(ctx, f"sticker cleanup ({len(stickers)} stickers)")
        if not confirmed:
            return

        # Step 2: Show loading state
        await embeds.wait(ctx, f"Cleaning up **{len(stickers)}** stickers...", message=message)

        # Step 3: Process cleanup
        cleaned_count = 0
        for sticker in stickers:
            original_name = sticker.name
            cleaned_name = await self.cleanup_sticker_name(ctx.guild, original_name)

            # Skip if name doesn't need cleaning
            if original_name == cleaned_name:
                continue

            try:
                await sticker.edit(name=cleaned_name, reason=f"Sticker cleanup by {ctx.author}")
                cleaned_count += 1
            except discord.HTTPException:
                continue  # Skip failed ones silently

        if cleaned_count == 0:
            success_msg = f"All **{len(stickers)}** stickers are already **clean**"
        else:
            success_msg = f"Successfully cleaned up **{cleaned_count}** stickers"

        return await embeds.success(ctx, success_msg, message=message)

    @sticker.command(
        name="tag",
        description="Add server tags to all stickers without removing invite links",
        syntax="{prefix}sticker tag",
        example="{prefix}sticker tag",
        permission="manage_expressions",
        bot="manage_expressions",
    )
    async def sticker_tag(self, ctx: commands.Context):
        stickers = ctx.guild.stickers

        if not stickers:
            return await embeds.warn(ctx, "This server doesn't have any **stickers** to tag")

        # Step 1: Confirm with user
        confirmed, message = await embeds.confirm(ctx, f"sticker tagging ({len(stickers)} stickers)")
        if not confirmed:
            return

        # Step 2: Show loading embed
        await embeds.wait(ctx, f"adding server signature to **{len(stickers)}** stickers...", message=message)

        # Step 3: Process tagging
        tagged_count = 0
        for sticker in stickers:
            original_name = sticker.name
            tagged_name = await self.tag_sticker_name(ctx.guild, original_name)

            # Skip if name doesn't need tagging
            if original_name == tagged_name:
                continue

            try:
                await sticker.edit(name=tagged_name, reason=f"Sticker tagging by {ctx.author}")
                tagged_count += 1
            except discord.HTTPException:
                continue  # Skip failed ones silently

        # Step 4: Show success embed
        if tagged_count == 0:
            success_msg = f"All **{len(stickers)}** stickers are already **tagged**"
        else:
            success_msg = f"Successfully tagged **{tagged_count}** stickers"

        return await embeds.success(ctx, success_msg, message=message)

    @sticker.command(
        name="remove",
        aliases=["delete"],
        description="Remove a sticker from the server",
        syntax="{prefix}sticker remove (sticker)",
        example="{prefix}sticker remove https://discord.com/channels/.../...",
        permission="manage_expressions",
        bot="manage_expressions,read_message_history",
    )
    async def sticker_remove(self, ctx: commands.Context, *, query: str = None):
        if not query:
            return await embeds.warn(ctx, "Please provide a **message link** or **sticker name**")

        # Check if it's a message link
        if self.message_link_pattern.match(query):
            message = await self.fetch_message_from_link(ctx, query)
            if not message:
                return await embeds.warn(ctx, "Could not fetch the message from that **link**")

            if not message.stickers:
                return await embeds.warn(ctx, "That message doesn't contain any **stickers**")

            results = []
            for sticker_item in message.stickers:
                # Find matching sticker in guild
                guild_sticker = discord.utils.get(ctx.guild.stickers, name=sticker_item.name)

                if not guild_sticker:
                    # Try to match by ID if the sticker is from this guild
                    guild_sticker = discord.utils.get(ctx.guild.stickers, id=sticker_item.id)

                if not guild_sticker:
                    results.append(f"**{sticker_item.name}** is not from this server")
                    continue

                try:
                    await guild_sticker.delete(reason=f"Removed by {ctx.author}")
                    results.append(f"Removed sticker **{guild_sticker.name}**")
                except discord.HTTPException as e:
                    print(f"[Sticker] Failed to remove sticker {guild_sticker.name}: {e}")
                    results.append(f"Failed to remove **{guild_sticker.name}**")

            if results:
                return await embeds.success(ctx, "\n".join(results))
        else:
            # Treat as sticker name
            guild_sticker = discord.utils.get(ctx.guild.stickers, name=query)

            if not guild_sticker:
                return await embeds.warn(ctx, f"Sticker **{query}** not found in this server")

            try:
                await guild_sticker.delete(reason=f"Removed by {ctx.author}")
                return await embeds.success(ctx, f"Removed sticker **{guild_sticker.name}**")
            except discord.HTTPException as e:
                print(f"[Sticker] Failed to remove sticker: {e}")
                return await embeds.warn(ctx, "Failed to remove sticker")

    @sticker.command(
        name="list",
        description="List all server stickers",
        syntax="{prefix}sticker list",
        example="{prefix}sticker list",
        permission="none",
        bot="none",
    )
    async def sticker_list(self, ctx: commands.Context):
        stickers = ctx.guild.stickers

        def format_sticker(idx: int, sticker: discord.GuildSticker) -> str:
            return f"{idx}. [{sticker.name}]({sticker.url})"

        return await embeds.list_paginated(
            ctx=ctx,
            items=stickers,
            title=f"Server Stickers ({len(stickers)})",
            formatter=format_sticker,
            empty_message="This server doesn't have any **stickers**",
        )


async def setup(bot: commands.Bot):
    cog = Sticker(bot)
    slash.mount(bot, cog, "utility", {"sticker": "sticker"})
    await bot.add_cog(cog)
