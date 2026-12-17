import logging
from datetime import datetime, timedelta

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from handlers.parser import parse_time_interval
from handlers.permission import bot_missing
from services import logs
from utils import slash
from utils.setup import hybrid

log = logging.getLogger(__name__)


class Nuke(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def clone_channel(
        self,
        channel: discord.TextChannel | discord.VoiceChannel | discord.StageChannel,
        guild_id: str,
        reason: str = None,
    ) -> discord.TextChannel | discord.VoiceChannel | discord.StageChannel:
        """Clone a channel, delete the original, and migrate settings."""
        position = channel.position
        old_channel_id = channel.id

        # Check if this is a community channel before attempting to delete
        if (channel.guild.rules_channel and channel.id == channel.guild.rules_channel.id) or (
            channel.guild.public_updates_channel and channel.id == channel.guild.public_updates_channel.id
        ):
            channel_type = (
                "Rules" if channel.guild.rules_channel and channel.id == channel.guild.rules_channel.id else "Updates"
            )
            raise discord.DiscordException(f"Cannot delete {channel_type} channel in community server")

        new_channel = await channel.clone(reason=reason)

        try:
            await channel.delete(reason=reason)
        except Exception as e:
            # If deletion fails, clean up the cloned channel
            try:
                await new_channel.delete()
            except Exception:
                log.exception("clone_channel failed")
            raise e

        try:
            await new_channel.edit(position=position)
        except (discord.Forbidden, discord.HTTPException):
            pass

        # Migrate channel settings in database
        await self.migrate_channel_settings(guild_id, old_channel_id, new_channel.id)

        return new_channel

    async def migrate_channel_settings(self, guild_id: str, old_id: int, new_id: int):
        """Migrate all channel-related settings from old channel to new channel."""

        # ---- Scalar fields on the guilds table (acceptable to use guildsdb.get/update) ----
        data = await self.bot.guildsdb.get(guild_id)
        updates = {}

        # Log groups and ignored channels (JSONB)
        from services.logs import remap_channel

        logs_config = remap_channel(data.get("logs"), old_id, new_id)
        if logs_config is not None:
            updates["logs"] = logs_config

        # Migrate voicemaster scalar fields
        vm_config = await self.bot.guildsdb.get_voicemaster(guild_id)
        if vm_config:
            if vm_config.get("panel_channel_id") == old_id:
                await self.bot.guildsdb.set_voicemaster(guild_id, panel_channel_id=new_id)
            if vm_config.get("jtc_channel_id") == old_id:
                await self.bot.guildsdb.set_voicemaster(guild_id, jtc_channel_id=new_id)

        if updates:
            await self.bot.guildsdb.update(guild_id, **updates)

        # ---- Normalized tables: update channel_id references ----
        if self.bot.guildsdb.pg:
            pg = self.bot.guildsdb.pg
            g = int(guild_id)

            # Welcomes
            await pg.execute(
                "UPDATE guild_welcomes SET channel_id = $1 WHERE guild_id = $2 AND channel_id = $3", new_id, g, old_id
            )
            # Leaves
            await pg.execute(
                "UPDATE guild_leaves SET channel_id = $1 WHERE guild_id = $2 AND channel_id = $3", new_id, g, old_id
            )
            # Boosts
            await pg.execute(
                "UPDATE guild_boosts SET channel_id = $1 WHERE guild_id = $2 AND channel_id = $3", new_id, g, old_id
            )
            # POJ channels
            await pg.execute(
                "UPDATE guild_poj_channels SET channel_id = $1 WHERE guild_id = $2 AND channel_id = $3",
                new_id,
                g,
                old_id,
            )
            # Channel reactions
            await pg.execute(
                "UPDATE guild_channel_reactions SET channel_id = $1 WHERE guild_id = $2 AND channel_id = $3",
                new_id,
                g,
                old_id,
            )
            # Sticky messages
            await pg.execute(
                "UPDATE guild_sticky_messages SET channel_id = $1 WHERE guild_id = $2 AND channel_id = $3",
                new_id,
                g,
                old_id,
            )
            # Voicemaster channels
            await pg.execute(
                "UPDATE guild_voicemaster_channels SET channel_id = $1 WHERE guild_id = $2 AND channel_id = $3",
                new_id,
                g,
                old_id,
            )
            # Scheduled nukes
            await pg.execute(
                "UPDATE guild_scheduled_nukes SET channel_id = $1 WHERE guild_id = $2 AND channel_id = $3",
                new_id,
                g,
                old_id,
            )
            # Serverphone channel
            await pg.execute(
                "UPDATE guild_phone SET channel_id = $1 WHERE guild_id = $2 AND channel_id = $3", new_id, g, old_id
            )
            # Starboard
            await pg.execute(
                "UPDATE guild_starboard SET channel_id = $1 WHERE guild_id = $2 AND channel_id = $3", new_id, g, old_id
            )
            # Clownboard
            await pg.execute(
                "UPDATE guild_clownboard SET channel_id = $1 WHERE guild_id = $2 AND channel_id = $3", new_id, g, old_id
            )
            # Imgonly
            await pg.execute(
                "UPDATE guild_imgonly_channels SET channel_id = $1 WHERE guild_id = $2 AND channel_id = $3",
                new_id,
                g,
                old_id,
            )
            # Honeypot
            await pg.execute(
                "UPDATE guild_honeypot_channels SET channel_id = $1 WHERE guild_id = $2 AND channel_id = $3",
                new_id,
                g,
                old_id,
            )

        phone = getattr(self.bot, "phone", None)
        if phone:
            for call in list(phone.active.values()):
                for endpoint in (call.endpoint_a, call.endpoint_b):
                    if endpoint.channel_id == old_id:
                        phone.by_channel.pop(old_id, None)
                        endpoint.channel_id = new_id
                        phone.by_channel[new_id] = call.call_id

    @hybrid.group(
        name="nuke",
        description="Clone the current channel",
        syntax="{prefix}nuke (channel)",
        example="{prefix}nuke #general",
        permission="administrator",
        bot="manage_channels",
        invoke_without_command=True,
        fallback="now",
    )
    @app_commands.describe(channel="The channel to clone and delete (defaults to this one)")
    async def nuke(self, ctx: commands.Context, channel: discord.TextChannel | discord.VoiceChannel = None):
        """Clone a channel."""
        if channel:
            # Find the channel (supports text and voice channels)
            result = await self.bot.find.text_or_voice_channel(ctx.guild, channel)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            channel = result.result
        else:
            channel = ctx.channel

        if isinstance(channel, discord.Thread):
            return await embeds.warn(ctx, "You **can't** nuke a thread channel")

        if isinstance(channel, discord.CategoryChannel):
            return await embeds.warn(ctx, "You **can't** nuke a category")

        if not isinstance(channel, (discord.TextChannel, discord.VoiceChannel, discord.StageChannel)):
            return await embeds.warn(ctx, "You can only nuke **text or voice channels**")

        # Check if this is a community channel that cannot be deleted
        if (ctx.guild.rules_channel and channel.id == ctx.guild.rules_channel.id) or (
            ctx.guild.public_updates_channel and channel.id == ctx.guild.public_updates_channel.id
        ):
            channel_type = (
                "Rules" if ctx.guild.rules_channel and channel.id == ctx.guild.rules_channel.id else "Updates"
            )
            return await embeds.warn(
                ctx,
                f"Cannot nuke **{channel.mention}** as it's the server's **{channel_type} channel**. Community servers require these channels and they cannot be deleted.",
            )

        # Confirmation
        from embeds.views import ConfirmView

        channel_display = f"#{channel.name}" if isinstance(channel, discord.TextChannel) else channel.name
        view = ConfirmView(author_id=ctx.author.id, timeout=30)
        message = await embeds.warn(
            ctx,
            f"Are you sure you want to **nuke {channel_display}**? This action **cannot** be undone.",
            view=view,
        )
        await view.wait()

        if view.value is not True:
            try:
                return await message.delete()
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return

        target_channel_id = channel.id
        try:
            new_channel = await self.clone_channel(channel, str(ctx.guild.id), reason=f"Nuked by {ctx.author}")
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx), message=message)
        except discord.NotFound:
            return await embeds.warn(ctx, "Channel **not found** or was already deleted", message=message)
        except discord.HTTPException as e:
            if e.status == 400:
                # Check if it's a community channel error
                error_text = str(e).lower()
                if "community" in error_text or "rules" in error_text or "updates" in error_text:
                    return await embeds.warn(
                        ctx,
                        "Cannot nuke this channel as it's a **community channel** (Rules or Updates channel). Community channels cannot be deleted.",
                        message=message,
                    )
                else:
                    return await embeds.warn(ctx, f"Discord API error: {e}", message=message)
            elif e.status == 404:
                return await embeds.warn(ctx, "Channel **not found** or was already deleted", message=message)
            elif e.status == 429:
                return await embeds.warn(ctx, "Rate limited by Discord. Please wait and try again.", message=message)
            return await embeds.warn(ctx, str(e), message=message)
        except discord.DiscordException as e:
            return await embeds.warn(ctx, str(e), message=message)

        try:
            await new_channel.send("I think I'm first")
        except (discord.Forbidden, discord.HTTPException, AttributeError):
            pass
        await logs.post(
            self.bot,
            ctx.guild,
            "mod_nuke",
            "Channel Nuked",
            f"**#{channel.name}** nuked by {ctx.author.mention}, the new channel is {new_channel.mention}",
            user_id=ctx.author.id,
        )

        # If nuked from a different channel, send success confirmation in current channel
        if ctx.channel.id != target_channel_id:
            await embeds.success(ctx, f"Successfully nuked {new_channel.mention}", message=message)

    @nuke.command(
        name="view",
        description="View the message posted after a scheduled nuke",
        syntax="{prefix}nuke view (channel)",
        example="{prefix}nuke view #general",
        permission="administrator",
        bot="none",
    )
    @app_commands.describe(channel="The channel to check (defaults to this one)")
    async def nuke_view(self, ctx: commands.Context, channel: discord.TextChannel | discord.VoiceChannel = None):
        if channel:
            # Find the channel (supports text and voice channels)
            result = await self.bot.find.text_or_voice_channel(ctx.guild, channel)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            channel = result.result
        else:
            channel = ctx.channel

        # Get scheduled nukes from normalized table
        nukes = await self.bot.guildsdb.get_scheduled_nukes(str(ctx.guild.id))
        nuke_data = next((n for n in nukes if n["channel_id"] == channel.id), None)

        if not nuke_data:
            return await embeds.warn(ctx, f"{channel.mention} doesn't have a **scheduled nuke**")

        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(color=embed_color)
        embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
        channel_name_display = f"#{channel.name}" if isinstance(channel, discord.TextChannel) else channel.name
        embed.title = f"Scheduled Nuke for {channel_name_display}"

        interval_secs = nuke_data.get("interval_seconds", 86400)
        # Format interval for display
        hours = interval_secs // 3600
        mins = (interval_secs % 3600) // 60
        if hours and mins:
            interval_str = f"{hours}h{mins}m"
        elif hours:
            interval_str = f"{hours}h"
        else:
            interval_str = f"{mins}m"

        message = nuke_data.get("nuke_message") or "No custom message set"
        next_nuke = nuke_data.get("next_nuke_at")

        embed.add_field(name="Interval", value=f"`{interval_str}`", inline=True)
        if next_nuke:
            embed.add_field(name="Next Nuke", value=f"<t:{int(next_nuke.timestamp())}:R>", inline=True)
        embed.add_field(name="Message", value=f"```{message[:500]}```", inline=False)

        return await ctx.send(
            view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
            allowed_mentions=ALLOWED_MENTIONS,
        )

    @nuke.command(
        name="add",
        description="Schedule a recurring channel clone",
        syntax="{prefix}nuke add (interval) (channel) (message)",
        example="{prefix}nuke add 6h #general fresh start",
        permission="administrator",
        bot="none",
    )
    @app_commands.describe(
        interval="How often to nuke, e.g. 12h or 1d",
        channel="The channel to nuke (defaults to this one)",
        message="Message posted after each nuke",
    )
    async def nuke_add(
        self,
        ctx: commands.Context,
        interval: str = None,
        channel: discord.TextChannel | discord.VoiceChannel = None,
        *,
        message: str = None,
    ):
        if not interval:
            return await ctx.invoke(self.bot.get_command("help"), command="nuke add")

        if channel:
            # Find the channel (supports text and voice channels)
            result = await self.bot.find.text_or_voice_channel(ctx.guild, channel)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            channel = result.result
        else:
            channel = ctx.channel

        if isinstance(channel, discord.Thread):
            return await embeds.warn(ctx, "You **can't** schedule a nuke for a thread")

        if isinstance(channel, discord.CategoryChannel):
            return await embeds.warn(ctx, "You **can't** schedule a nuke for a category")

        if not isinstance(channel, (discord.TextChannel, discord.VoiceChannel, discord.StageChannel)):
            return await embeds.warn(ctx, "You can only schedule nukes for **text or voice channels**")

        # Parse interval
        parsed_seconds = parse_time_interval(interval)
        if not parsed_seconds:
            return await embeds.warn(ctx, "Please provide a **valid format** like, **10m**, **20h**, **30d**")

        if parsed_seconds < 3600:  # Minimum 1 hour
            return await embeds.warn(ctx, "Minimum interval for nuke is **1 hour**")

        if parsed_seconds > 2592000:  # Maximum 30 days
            return await embeds.warn(ctx, "Maximum interval for nuke is **30 days**")

        # Check max nukes from normalized table
        existing_nukes = await self.bot.guildsdb.get_scheduled_nukes(str(ctx.guild.id))
        if len(existing_nukes) >= 10:
            return await embeds.warn(ctx, "You have reached the **maximum** of **10 scheduled nukes** in this server")

        next_nuke = datetime.utcnow() + timedelta(seconds=parsed_seconds)

        # Add scheduled nuke using normalized table
        await self.bot.guildsdb.add_scheduled_nuke(
            str(ctx.guild.id), channel.id, next_nuke, interval_seconds=parsed_seconds, nuke_message=message
        )

        msg = f"Scheduled nuke for {channel.mention} every **{interval}**"
        if message:
            msg += " with custom message"
        return await embeds.success(ctx, msg)

    @nuke.command(
        name="remove",
        description="Remove a scheduled nuke",
        syntax="{prefix}nuke remove (channel)",
        example="{prefix}nuke remove #general",
        permission="administrator",
        bot="none",
    )
    @app_commands.describe(channel="The channel to stop nuking (defaults to this one)")
    async def nuke_remove(self, ctx: commands.Context, channel: discord.TextChannel | discord.VoiceChannel = None):
        if channel:
            # Find the channel (supports text and voice channels)
            result = await self.bot.find.text_or_voice_channel(ctx.guild, channel)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            channel = result.result
        else:
            channel = ctx.channel

        # Remove scheduled nuke using normalized table
        removed = await self.bot.guildsdb.remove_scheduled_nuke(str(ctx.guild.id), channel.id)

        if not removed:
            return await embeds.warn(ctx, f"{channel.mention} doesn't have a **scheduled nuke**")

        return await embeds.success(ctx, f"Removed scheduled nuke for {channel.mention}")

    @nuke.command(
        name="list",
        description="View all scheduled nukes",
        syntax="{prefix}nuke list",
        example="{prefix}nuke list",
        permission="administrator",
        bot="none",
    )
    async def nuke_list(self, ctx: commands.Context):
        # Get scheduled nukes from normalized table
        nukes = await self.bot.guildsdb.get_scheduled_nukes(str(ctx.guild.id))

        # Filter out deleted channels and clean up stale entries
        valid_nukes = []
        for nuke in nukes:
            channel = ctx.guild.get_channel(nuke["channel_id"])
            if channel:
                valid_nukes.append(nuke)
            else:
                await self.bot.guildsdb.remove_scheduled_nuke(str(ctx.guild.id), nuke["channel_id"])

        def format_nuke(idx: int, item: dict) -> str:
            channel = ctx.guild.get_channel(item["channel_id"])
            channel_str = channel.mention

            interval_secs = item.get("interval_seconds", 86400)
            hours = interval_secs // 3600
            mins = (interval_secs % 3600) // 60
            if hours and mins:
                interval_str = f"{hours}h{mins}m"
            elif hours:
                interval_str = f"{hours}h"
            else:
                interval_str = f"{mins}m"

            next_nuke = item.get("next_nuke_at")
            if next_nuke:
                next_str = f"<t:{int(next_nuke.timestamp())}:R>"
            else:
                next_str = "N/A"

            return f"{idx}. {channel_str} - **{interval_str}** ({next_str})"

        return await embeds.list_paginated(
            ctx=ctx,
            items=valid_nukes,
            title=f"Scheduled Nukes in {ctx.guild.name}",
            formatter=format_nuke,
            empty_message="This server doesn't have any **scheduled nukes**",
        )


async def setup(bot: commands.Bot):
    cog = Nuke(bot)
    slash.mount(bot, cog, "channel", {"nuke": None})
    await bot.add_cog(cog)
