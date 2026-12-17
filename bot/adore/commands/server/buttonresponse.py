import logging

import discord
import embeds.embed as embeds
from commands.server._shared import button_style, message_from_link
from discord.ext import commands
from utils import slash
from utils.setup import hybrid

log = logging.getLogger(__name__)


class ButtonResponder(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.group(
        name="buttonresponder",
        description="Manage button responses on messages",
        syntax="{prefix}buttonresponder (subcommand)",
        example="{prefix}buttonresponder add (message link) primary 📜 Rules, Here are the rules...",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
        fallback="show",
    )
    async def buttonresponder(self, ctx: commands.Context):
        return await ctx.invoke(self.buttonresponder_list)

    @buttonresponder.command(
        name="add",
        description="Add a button response to a message",
        syntax="{prefix}buttonresponder add (message link) (style) (emote) (name), (response)",
        example="{prefix}buttonresponder add https://discord.com/... primary 📜 Rules, Here are the rules!",
        permission="manage_guild",
        bot="read_message_history",
    )
    async def buttonresponder_add(
        self, ctx: commands.Context, link: str = None, style: str = None, emote: str = None, *, args: str = None
    ):
        # Parse name and response from args (name, response)
        name = None
        response = None
        if args and "," in args:
            parts = args.split(",", 1)
            name = parts[0].strip()
            response = parts[1].strip() if len(parts) > 1 else None

        if not all([link, style, emote, name, response]):
            return await ctx.invoke(self.bot.get_command("help"), command="buttonresponder add")

        message = await message_from_link(ctx.guild, link)
        if not message:
            return await embeds.warn(
                ctx, "Could not find that **message**. Make sure the link is valid and from this server"
            )

        if message.author.id != self.bot.user.id:
            return await embeds.warn(ctx, "I can only add buttons to **my own messages**")

        if len(response) > 2000:
            return await embeds.warn(ctx, "Response must be **2000 characters or less**")

        # Get existing responders to count and generate ID
        all_responders = await self.bot.guildsdb.get_button_responders(str(ctx.guild.id))

        # Count buttons on this message (using interaction event, not stored per-message)
        if len(all_responders) >= 200:
            return await embeds.warn(ctx, "You have reached the **maximum of 200 button responders**")

        # Generate unique button ID
        button_id = f"buttonresp_{message.id}_{len(all_responders) + 1}"

        await self.bot.guildsdb.add_button_responder(
            str(ctx.guild.id), button_id, name, response, style=style.lower(), emote=emote
        )

        # Update the message with new button
        await self.update_message_buttons(ctx.guild, message, button_id)

        return await embeds.success(ctx, f"Added button response **{name}**")

    async def update_message_buttons(self, guild: discord.Guild, message: discord.Message, new_button_id: str = None):
        """Update a message with its button responses by retrieving from DB."""
        all_responders = await self.bot.guildsdb.get_button_responders(str(guild.id))

        # Collect all button IDs from the current message's view
        existing_ids = set()
        if message.components:
            for row in message.components:
                for component in row.children:
                    if hasattr(component, "custom_id") and component.custom_id:
                        existing_ids.add(component.custom_id)

        # Add new button_id if provided
        if new_button_id:
            existing_ids.add(new_button_id)

        # Filter responders to those belonging to this message
        message_responders = [br for br in all_responders if br["button_id"] in existing_ids]

        if not message_responders:
            try:
                await message.edit(view=None)
            except Exception:
                log.exception("update_message_buttons failed")
            return

        view = discord.ui.View(timeout=None)
        for br in message_responders:
            style = button_style(br.get("style", "secondary"))
            button = discord.ui.Button(style=style, label=br["label"], emoji=br.get("emote"), custom_id=br["button_id"])
            view.add_item(button)

        try:
            await message.edit(view=view)
        except Exception:
            log.exception("update_message_buttons failed")

    @buttonresponder.command(
        name="remove",
        description="Remove a button response",
        syntax="{prefix}buttonresponder remove (button_id)",
        example="{prefix}buttonresponder remove buttonresp_123_1",
        permission="manage_guild",
        bot="none",
    )
    async def buttonresponder_remove(self, ctx: commands.Context, *, button_id: str = None):
        if not button_id:
            return await ctx.invoke(self.bot.get_command("help"), command="buttonresponder remove")

        all_responders = await self.bot.guildsdb.get_button_responders(str(ctx.guild.id))

        existing = next((br for br in all_responders if br["button_id"] == button_id), None)
        if not existing:
            # Try numeric index
            try:
                idx = int(button_id) - 1
                if 0 <= idx < len(all_responders):
                    existing = all_responders[idx]
            except ValueError:
                pass

        if not existing:
            return await embeds.warn(ctx, "Could not find that **button responder**")

        removed_label = existing["label"]
        await self.bot.guildsdb.remove_button_responder(str(ctx.guild.id), existing["button_id"])

        return await embeds.success(ctx, f"Removed button response **{removed_label}**")

    @buttonresponder.command(
        name="list",
        description="List all button responses",
        syntax="{prefix}buttonresponder list",
        example="{prefix}buttonresponder list",
        permission="manage_guild",
        bot="none",
    )
    async def buttonresponder_list(self, ctx: commands.Context):
        all_responders = await self.bot.guildsdb.get_button_responders(str(ctx.guild.id))

        def format_button_response(idx: int, item: dict) -> str:
            emote_str = item.get("emote", "") or ""
            return f"{idx}. {emote_str} {item['label']} - `{item['button_id']}`"

        return await embeds.list_paginated(
            ctx=ctx,
            items=all_responders,
            title=f"Button Responses in {ctx.guild.name}",
            formatter=format_button_response,
            empty_message="This server doesn't have any **button responses** set",
        )

    @buttonresponder.command(
        name="reset",
        description="Remove all button responses",
        syntax="{prefix}buttonresponder reset",
        example="{prefix}buttonresponder reset",
        permission="manage_guild",
        bot="none",
    )
    async def buttonresponder_reset(self, ctx: commands.Context):
        all_responders = await self.bot.guildsdb.get_button_responders(str(ctx.guild.id))

        if not all_responders:
            return await embeds.warn(ctx, "This server doesn't have any **button responses** to reset")

        count = len(all_responders)

        confirmed, message = await embeds.confirm(ctx, f"buttonresponder ({count})")
        if not confirmed:
            return

        await self.bot.guildsdb.clear_button_responders(str(ctx.guild.id))

        return await embeds.success(ctx, f"Cleared **{count}** button response(s)", message=message)


async def setup(bot: commands.Bot):
    cog = ButtonResponder(bot)
    slash.mount(bot, cog, "automation", {"buttonresponder": "buttonresponder"})
    await bot.add_cog(cog)
