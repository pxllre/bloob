import re

import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


class Autoreact(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def parse_emoji(self, emoji_str: str) -> str | None:
        """Parse emoji string and return usable format."""
        # Check for custom emoji <:name:id> or <a:name:id>
        custom_match = re.match(r"<a?:\w+:(\d+)>", emoji_str)
        if custom_match:
            return emoji_str

        # Check if it's a unicode emoji (single character or emoji sequence)
        if len(emoji_str) <= 4 or emoji_str.startswith("\\U"):
            return emoji_str

        return None

    @hybrid.group(
        name="autoreact",
        description="Manage automatic reactions to trigger words",
        syntax="{prefix}autoreact (subcommand)",
        example="{prefix}autoreact add 👍 hello",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
        fallback="show",
    )
    async def autoreact(self, ctx: commands.Context):
        return await ctx.invoke(self.autoreact_list)

    @autoreact.command(
        name="add",
        description="Add an autoreact emoji to a trigger word",
        syntax="{prefix}autoreact add (emoji) (trigger)",
        example="{prefix}autoreact add 👍 hello",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(emoji="The emoji to react with", trigger="The trigger word")
    async def autoreact_add(self, ctx: commands.Context, emoji: str = None, *, trigger: str = None):
        if not emoji or not trigger:
            return await ctx.invoke(self.bot.get_command("help"), command="autoreact add")

        trigger = trigger.lower().strip()
        if len(trigger) > 50:
            return await embeds.warn(ctx, "Trigger word must be **50 characters or less**")

        # Validate emoji
        parsed = self.parse_emoji(emoji)
        if not parsed:
            return await embeds.warn(ctx, "Invalid **emoji** provided")

        # Check if custom emoji is accessible (bot must be in the server with that emoji)
        custom_match = re.match(r"<a?:\w+:(\d+)>", emoji)
        if custom_match:
            emoji_id = int(custom_match.group(1))
            found_emoji = self.bot.get_emoji(emoji_id)
            if not found_emoji:
                return await embeds.warn(ctx, "I **can't** use that emoji, I need to be in a **mutual server** with it")

        autoreacts = await self.bot.guildsdb.get_autoreacts(str(ctx.guild.id))

        # Find the existing trigger entry
        existing = next((ar for ar in autoreacts if ar["trigger"] == trigger), None)
        current_emojis = existing["emojis"] if existing else []

        if emoji in current_emojis:
            return await embeds.warn(ctx, f"{emoji} is **already** a reaction for `{trigger}`")

        if len(current_emojis) >= 5:
            return await embeds.warn(ctx, f"Trigger `{trigger}` already has **5 reactions** (max)")

        if not existing and len(autoreacts) >= 200:
            return await embeds.warn(ctx, "You have reached the **maximum** of **200 triggers**")

        new_emojis = current_emojis + [emoji]
        await self.bot.guildsdb.add_autoreact(str(ctx.guild.id), trigger, new_emojis)

        return await embeds.success(ctx, f"Added {emoji} as a reaction for `{trigger}`")

    @autoreact.command(
        name="remove",
        description="Remove an autoreact emoji from a trigger word",
        syntax="{prefix}autoreact remove (emoji) (trigger)",
        example="{prefix}autoreact remove 👍 hello",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(emoji="The emoji to remove", trigger="The trigger word")
    async def autoreact_remove(self, ctx: commands.Context, emoji: str = None, *, trigger: str = None):
        if not emoji or not trigger:
            return await ctx.invoke(self.bot.get_command("help"), command="autoreact remove")

        trigger = trigger.lower().strip()

        autoreacts = await self.bot.guildsdb.get_autoreacts(str(ctx.guild.id))

        existing = next((ar for ar in autoreacts if ar["trigger"] == trigger), None)
        if not existing:
            return await embeds.warn(ctx, f"No autoreacts found for `{trigger}`")

        if emoji not in existing["emojis"]:
            return await embeds.warn(ctx, f"{emoji} is **not** a reaction for `{trigger}`")

        new_emojis = [e for e in existing["emojis"] if e != emoji]

        # Clean up empty triggers
        if not new_emojis:
            await self.bot.guildsdb.remove_autoreact(str(ctx.guild.id), trigger)
        else:
            await self.bot.guildsdb.add_autoreact(str(ctx.guild.id), trigger, new_emojis)

        return await embeds.success(ctx, f"Removed {emoji} from reactions for `{trigger}`")

    @autoreact.command(
        name="deleteall",
        description="Delete all reactions for a trigger word",
        syntax="{prefix}autoreact deleteall (trigger)",
        example="{prefix}autoreact deleteall hello",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(trigger="The trigger word to delete all reactions for")
    async def autoreact_deleteall(self, ctx: commands.Context, *, trigger: str = None):
        if not trigger:
            return await ctx.invoke(self.bot.get_command("help"), command="autoreact deleteall")

        trigger = trigger.lower().strip()

        autoreacts = await self.bot.guildsdb.get_autoreacts(str(ctx.guild.id))

        existing = next((ar for ar in autoreacts if ar["trigger"] == trigger), None)
        if not existing:
            return await embeds.warn(ctx, f"No autoreacts found for `{trigger}`")

        count = len(existing["emojis"])

        confirmed, message = await embeds.confirm(ctx, f"autoreact for `{trigger}` ({count} reactions)")
        if not confirmed:
            return

        await self.bot.guildsdb.remove_autoreact(str(ctx.guild.id), trigger)

        return await embeds.success(ctx, f"Deleted **{count}** reaction(s) for `{trigger}`", message=message)

    @autoreact.command(
        name="list",
        description="List all autoreacts",
        syntax="{prefix}autoreact list",
        example="{prefix}autoreact list",
        permission="manage_guild",
        bot="none",
    )
    async def autoreact_list(self, ctx: commands.Context):
        autoreacts = await self.bot.guildsdb.get_autoreacts(str(ctx.guild.id))

        sorted_autoreacts = sorted(autoreacts, key=lambda ar: ar["trigger"])

        def format_autoreact(idx: int, item: dict) -> str:
            emoji_str = " ".join(item["emojis"])
            return f"{idx}. **{item['trigger']}** - {emoji_str}"

        return await embeds.list_paginated(
            ctx=ctx,
            items=sorted_autoreacts,
            title=f"Autoreacts in {ctx.guild.name}",
            formatter=format_autoreact,
            empty_message="This server doesn't have any **autoreacts** set",
        )

    @autoreact.command(
        name="reset",
        description="Remove all autoreacts",
        syntax="{prefix}autoreact reset",
        example="{prefix}autoreact reset",
        permission="manage_guild",
        bot="none",
    )
    async def autoreact_reset(self, ctx: commands.Context):
        autoreacts = await self.bot.guildsdb.get_autoreacts(str(ctx.guild.id))

        if not autoreacts:
            return await embeds.warn(ctx, "This server doesn't have any **autoreacts** to reset")

        count = len(autoreacts)

        confirmed, message = await embeds.confirm(ctx, f"autoreact ({count} triggers)")
        if not confirmed:
            return

        for ar in autoreacts:
            await self.bot.guildsdb.remove_autoreact(str(ctx.guild.id), ar["trigger"])

        return await embeds.success(ctx, f"Cleared **{count}** autoreact trigger(s)", message=message)


async def setup(bot: commands.Bot):
    cog = Autoreact(bot)
    slash.mount(bot, cog, "automation", {"autoreact": "autoreact"})
    await bot.add_cog(cog)
