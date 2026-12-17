import discord
import embeds.embed as embeds
from commands.server._shared import message_from_link, split_label_and_role
from commands.server.dropdownrole import update_message_components
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


class ButtonRole(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.group(
        name="buttonrole",
        description="Manage button roles on messages",
        syntax="{prefix}buttonrole (subcommand)",
        example="{prefix}buttonrole add (message link) primary 🛠️ notification annc",
        permission="manage_roles",
        bot="none",
        invoke_without_command=True,
        fallback="show",
    )
    async def buttonrole(self, ctx: commands.Context):
        return await ctx.invoke(self.buttonrole_list)

    @buttonrole.command(
        name="add",
        description="Add a button role to a message",
        syntax="{prefix}buttonrole add (message link) (style) (emote) (label) (role)",
        example="{prefix}buttonrole add https://discord.com/... primary 🛠️ notification annc",
        permission="manage_roles",
        bot="read_message_history",
    )
    async def buttonrole_add(
        self,
        ctx: commands.Context,
        link: str = None,
        style: str = None,
        emote: str = None,
        *,
        label_and_role: str = None,
    ):
        if not all([link, style, emote, label_and_role]):
            return await ctx.invoke(self.bot.get_command("help"), command="buttonrole add")

        label, role = await split_label_and_role(self.bot, ctx.guild, label_and_role)
        if not role:
            return await embeds.warn(ctx, "Please provide a valid **role** at the end of the command")
        if not label:
            return await embeds.warn(ctx, "Please provide a **button label** before the role")

        message = await message_from_link(ctx.guild, link)
        if not message:
            return await embeds.warn(
                ctx, "Could not find that **message**. Make sure the link is valid and from this server"
            )

        if message.author.id != self.bot.user.id:
            return await embeds.warn(ctx, "I can only add buttons to **my own messages**")

        if role.managed:
            return await embeds.warn(ctx, "You cannot use a **managed/integrated role** for button roles")

        if not await self.bot.perms.check_dangerous_perms(ctx, role):
            return

        if role >= ctx.guild.me.top_role:
            return await embeds.warn(ctx, f"{role.mention} is **higher than or equal** to my top role")

        if role >= ctx.author.top_role and ctx.author.id != ctx.guild.owner_id:
            return await embeds.warn(ctx, f"{role.mention} is **higher than or equal** to your top role")

        all_buttonroles = await self.bot.guildsdb.get_button_roles(str(ctx.guild.id))
        if len(all_buttonroles) >= 500:
            return await embeds.warn(ctx, "You have reached the **maximum** of **500 button roles** in this server")

        buttonroles = [br for br in all_buttonroles if br["message_id"] == message.id]

        # Check if role already exists on this message
        existing = next((br for br in buttonroles if br["role_id"] == role.id), None)
        if existing:
            return await embeds.warn(ctx, f"{role.mention} is **already a button role** on that message")

        if len(buttonroles) >= 25:
            return await embeds.warn(ctx, "That message already has the **maximum** of **25 buttons**")

        button_id = f"buttonrole_{message.id}_{role.id}"

        await self.bot.guildsdb.add_button_role(
            str(ctx.guild.id),
            message.id,
            message.channel.id,
            button_id,
            role.id,
            label=label,
            style=style.lower(),
            emoji=emote,
        )

        # Update the message with new button
        await self.update_message_buttons(ctx.guild, message)

        return await embeds.success(ctx, f"Added button role **{label}** for {role.mention}")

    async def update_message_buttons(self, guild: discord.Guild, message: discord.Message):
        """Update a message with its components (button roles and dropdown roles)"""
        await update_message_components(self.bot, guild, message)

    @buttonrole.command(
        name="remove",
        description="Remove a button role from a message",
        syntax="{prefix}buttonrole remove (message link) (role)",
        example="{prefix}buttonrole remove https://discord.com/... annc",
        permission="manage_roles",
        bot="read_message_history",
    )
    async def buttonrole_remove(self, ctx: commands.Context, link: str = None, role: discord.Role = None):
        if not link or not role:
            return await ctx.invoke(self.bot.get_command("help"), command="buttonrole remove")

        # Find the role
        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        role = result.result

        message = await message_from_link(ctx.guild, link)
        if not message:
            return await embeds.warn(ctx, "I can't find that **message**")

        buttonroles = await self.bot.guildsdb.get_button_roles(str(ctx.guild.id), message.id)

        existing = next((br for br in buttonroles if br["role_id"] == role.id), None)
        if not existing:
            return await embeds.warn(ctx, f"{role.mention} is not a **button role** on that message")

        await self.bot.guildsdb.remove_button_role(str(ctx.guild.id), message.id, existing["button_id"])

        await self.update_message_buttons(ctx.guild, message)

        return await embeds.success(ctx, f"Removed button role for {role.mention}")

    @buttonrole.command(
        name="removeall",
        description="Remove all button roles from a message",
        syntax="{prefix}buttonrole removeall (message link)",
        example="{prefix}buttonrole removeall https://discord.com/...",
        permission="manage_roles",
        bot="read_message_history",
    )
    async def buttonrole_removeall(self, ctx: commands.Context, link: str = None):
        if not link:
            return await ctx.invoke(self.bot.get_command("help"), command="buttonrole removeall")

        message = await message_from_link(ctx.guild, link)
        if not message:
            return await embeds.warn(ctx, "Could not find that **message**")

        buttonroles = await self.bot.guildsdb.get_button_roles(str(ctx.guild.id), message.id)

        if not buttonroles:
            return await embeds.warn(ctx, "That message doesn't have any **button roles**")

        count = len(buttonroles)
        await self.bot.guildsdb.clear_button_roles(str(ctx.guild.id), message.id)

        await self.update_message_buttons(ctx.guild, message)

        return await embeds.success(ctx, f"Removed **{count}** button role(s) from that message")

    @buttonrole.command(
        name="list",
        description="List all button roles",
        syntax="{prefix}buttonrole list",
        example="{prefix}buttonrole list",
        permission="manage_roles",
        bot="none",
    )
    async def buttonrole_list(self, ctx: commands.Context):
        buttonroles = await self.bot.guildsdb.get_button_roles(str(ctx.guild.id))

        # Filter out deleted roles/channels and clean up
        valid_items = []
        for br in buttonroles:
            role = ctx.guild.get_role(br["role_id"])
            channel = ctx.guild.get_channel(br["channel_id"])
            if role and channel:
                valid_items.append((br.get("emoji", ""), br.get("label", ""), role, channel))
            else:
                await self.bot.guildsdb.remove_button_role(str(ctx.guild.id), br["message_id"], br["button_id"])

        def format_button_role(idx: int, item: tuple) -> str:
            emote, label, role, channel = item
            return f"{idx}. {emote} {label} → {role.mention} in {channel.mention}"

        return await embeds.list_paginated(
            ctx=ctx,
            items=valid_items,
            title=f"Button Roles in {ctx.guild.name}",
            formatter=format_button_role,
            empty_message="This server doesn't have any **button roles** set",
        )

    @buttonrole.command(
        name="reset",
        description="Remove all button roles",
        syntax="{prefix}buttonrole reset",
        example="{prefix}buttonrole reset",
        permission="manage_roles",
        bot="none",
    )
    async def buttonrole_reset(self, ctx: commands.Context):
        buttonroles = await self.bot.guildsdb.get_button_roles(str(ctx.guild.id))

        if not buttonroles:
            return await embeds.warn(ctx, "This server doesn't have any **button roles** to reset")

        count = len(buttonroles)

        confirmed, message = await embeds.confirm(ctx, f"buttonrole ({count})")
        if not confirmed:
            return

        await self.bot.guildsdb.clear_button_roles(str(ctx.guild.id))

        return await embeds.success(ctx, f"Cleared **{count}** button role(s)", message=message)


async def setup(bot: commands.Bot):
    cog = ButtonRole(bot)
    slash.mount(bot, cog, "automation", {"buttonrole": "buttonrole"})
    await bot.add_cog(cog)
