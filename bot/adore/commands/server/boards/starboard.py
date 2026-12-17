import embeds.embed as embeds
from commands.server.boards._sharedboard import BoardCommandsMixin
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


class Starboard(BoardCommandsMixin, commands.Cog):
    """Starboard system for highlighting popular messages"""

    board_label = "Starboard"

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def get_board_channel(self, guild_id: str):
        return await self.bot.guildsdb.get_starboard_channel(guild_id)

    async def set_board_channel(self, guild_id: str, channel_id):
        return await self.bot.guildsdb.set_starboard_channel(guild_id, channel_id)

    async def get_board_threshold(self, guild_id: str):
        return await self.bot.guildsdb.get_starboard_threshold(guild_id)

    async def set_board_threshold(self, guild_id: str, threshold: int):
        return await self.bot.guildsdb.set_starboard_threshold(guild_id, threshold)

    async def get_board_emoji(self, guild_id: str):
        return await self.bot.guildsdb.get_starboard_emoji(guild_id)

    async def set_board_emoji(self, guild_id: str, emoji: str):
        return await self.bot.guildsdb.set_starboard_emoji(guild_id, emoji)

    @hybrid.group(
        name="starboard",
        aliases=["board"],
        description="Set up a starboard system for highlighting popular messages",
        syntax="{prefix}starboard (subcommand)",
        example="{prefix}starboard set #starboard",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
    )
    async def starboard(self, ctx: commands.Context):
        return await ctx.invoke(self.starboard_check)

    @starboard.command(
        name="channel",
        aliases=["set"],
        description="Set or remove the starboard channel",
        syntax="{prefix}starboard channel (channel)",
        example="{prefix}starboard channel #starboard",
        permission="manage_guild",
        bot="none",
    )
    async def starboard_channel(self, ctx: commands.Context, channel: str = None):
        return await self.board_channel_cmd(ctx, channel)

    @starboard.command(
        name="threshold",
        aliases=["stars", "min"],
        description="Set the minimum reactions needed",
        syntax="{prefix}starboard threshold (number)",
        example="{prefix}starboard threshold 5",
        permission="manage_guild",
        bot="none",
    )
    async def starboard_threshold(self, ctx: commands.Context, threshold: int = None):
        return await self.board_threshold_cmd(ctx, threshold)

    @starboard.command(
        name="emoji",
        aliases=["reaction"],
        description="Set the starboard emoji",
        syntax="{prefix}starboard emoji (emoji)",
        example="{prefix}starboard emoji ⭐",
        permission="manage_guild",
        bot="none",
    )
    async def starboard_emoji(self, ctx: commands.Context, emoji: str = None):
        return await self.board_emoji_cmd(ctx, emoji)

    @starboard.command(
        name="menu",
        aliases=["overview", "status", "config"],
        description="View the Starboard settings",
        syntax="{prefix}starboard menu",
        example="{prefix}starboard menu",
        permission="manage_guild",
        bot="none",
    )
    async def starboard_check(self, ctx: commands.Context):
        return await self.board_overview_cmd(ctx)

    @starboard.command(
        name="ignore",
        description="Ignore a channel, role, or member from the starboard (leave empty to list)",
        syntax="/setup starboard ignore [target]",
        example="/setup starboard ignore #giveaways",
        permission="manage_guild",
        bot="none",
    )
    async def starboard_ignore(self, ctx: commands.Context, *, target: str = None):
        if not target or target.lower() == "list":
            return await self._starboard_ignore_list(ctx)

        guild = ctx.guild
        target_type = None
        resolved = None
        label = None

        if target.startswith("<#") or target.startswith("#"):
            channel_result = await self.bot.find.channel(guild, target)
            if channel_result.found:
                target_type = "channel"
                resolved = channel_result.result
                label = resolved.mention

        elif target.startswith("<@&"):
            role_result = await self.bot.find.role(guild, target)
            if role_result.found:
                target_type = "role"
                resolved = role_result.result
                label = resolved.mention

        elif target.startswith("<@"):
            member_result = await self.bot.find.member(guild, target)
            if member_result.found:
                target_type = "member"
                resolved = member_result.result
                label = resolved.mention

        if not resolved:
            channel_result = await self.bot.find.channel(guild, target)
            if channel_result.found:
                target_type = "channel"
                resolved = channel_result.result
                label = resolved.mention
            else:
                role_result = await self.bot.find.role(guild, target)
                if role_result.found:
                    target_type = "role"
                    resolved = role_result.result
                    label = resolved.mention
                else:
                    member_result = await self.bot.find.member(guild, target)
                    if member_result.found:
                        target_type = "member"
                        resolved = member_result.result
                        label = resolved.mention
                    else:
                        return await embeds.warn(
                            ctx,
                            "I couldn't find a **member**, **channel**, or **role** with that input",
                        )

        now_ignored = await self.bot.guildsdb.toggle_starboard_ignore(str(ctx.guild.id), target_type, resolved.id)

        if now_ignored:
            return await embeds.success(ctx, f"Now **ignoring** {label} from the starboard")
        return await embeds.success(ctx, f"No longer **ignoring** {label} from the starboard")

    async def _starboard_ignore_list(self, ctx: commands.Context):
        ignores = await self.bot.guildsdb.get_starboard_ignores(str(ctx.guild.id))
        if not ignores:
            return await embeds.warn(ctx, "This server doesn't have any **starboard ignores**")

        items = []
        for entry in ignores:
            target_type = entry["target_type"]
            target_id = entry["target_id"]
            if target_type == "channel":
                ch = ctx.guild.get_channel(target_id)
                label = ch.mention if ch else f"`{target_id}`"
                items.append((label, "channel"))
            elif target_type == "role":
                role = ctx.guild.get_role(target_id)
                label = role.mention if role else f"`{target_id}`"
                items.append((label, "role"))
            elif target_type in ("member", "user"):
                mem = ctx.guild.get_member(target_id)
                label = mem.mention if mem else f"`{target_id}`"
                items.append((label, "member"))

        def format_ignore(idx: int, item: tuple) -> str:
            label, kind = item
            return f"{idx}. {label} - {kind}"

        return await embeds.list_paginated(
            ctx=ctx,
            items=items,
            title="Starboard Ignores",
            formatter=format_ignore,
            empty_message="This server doesn't have any **starboard ignores**",
        )


async def setup(bot: commands.Bot):
    cog = Starboard(bot)
    slash.mount(bot, cog, "setup", {"starboard": "starboard"})
    await bot.add_cog(cog)
