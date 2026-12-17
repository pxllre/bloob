import logging

import discord
import embeds.embed as embeds
from commands.server._shared import button_style, message_from_link, split_label_and_role
from discord.ext import commands
from utils import slash
from utils.setup import hybrid

log = logging.getLogger(__name__)


async def update_message_components(bot: commands.Bot, guild: discord.Guild, message: discord.Message):
    """Rebuild and update both dropdown role and button role components on a message."""
    dropdown_roles = await bot.guildsdb.get_dropdown_roles(str(guild.id), message.id)
    dropdown_settings = await bot.guildsdb.get_dropdown_settings(str(guild.id), message.id)
    button_roles = await bot.guildsdb.get_button_roles(str(guild.id), message.id)

    # Helper to parse emoji string into Discord PartialEmoji object or unicode string
    def parse_emoji_obj(emoji_str: str | None):
        if not emoji_str:
            return None
        try:
            return discord.PartialEmoji.from_str(emoji_str)
        except Exception:
            return emoji_str

    # Build Select Menu
    select_menu = None
    if dropdown_roles:
        options = []
        for dr in dropdown_roles:
            role = guild.get_role(dr["role_id"])
            if not role:
                continue
            label = (dr.get("label") or role.name)[:100]
            description = dr.get("description")
            if description:
                description = description[:100]
            emoji_obj = parse_emoji_obj(dr.get("emoji"))
            options.append(
                discord.SelectOption(
                    label=label,
                    value=str(dr["role_id"]),
                    description=description or None,
                    emoji=emoji_obj,
                )
            )

        if options:
            placeholder = "Select a role..."
            if dropdown_settings and dropdown_settings.get("placeholder"):
                placeholder = dropdown_settings["placeholder"][:150]

            select_menu = discord.ui.Select(
                custom_id=f"dropdownrole_{message.id}",
                placeholder=placeholder,
                min_values=0,
                max_values=min(len(options), 25),
                options=options[:25],
            )

    # Build Buttons
    buttons = []
    if button_roles:
        for br in button_roles:
            role = guild.get_role(br["role_id"])
            if not role:
                continue
            style = button_style(br.get("style", "secondary"))
            btn_emoji = parse_emoji_obj(br.get("emoji"))
            button = discord.ui.Button(
                style=style,
                label=br.get("label", "") or None,
                emoji=btn_emoji,
                custom_id=br["button_id"],
            )
            buttons.append(button)

    # Check if message has a container (LayoutView) by checking raw components
    try:
        raw_data = await bot.http.get_message(message.channel.id, message.id)
        components = raw_data.get("components", [])
        has_container = any(c.get("type") == 17 for c in components)
    except Exception:
        has_container = False

    if has_container:
        try:
            layout_view = discord.ui.LayoutView()
            for component in components:
                if component.get("type") == 17:
                    container = discord.ui.Container()
                    if component.get("accent_color"):
                        container.accent_colour = component.get("accent_color")

                    for child in component.get("components", []):
                        child_type = child.get("type")
                        if child_type == 1:  # Skip old ActionRows
                            continue
                        elif child_type == 10:  # TextDisplay
                            container.add_item(discord.ui.TextDisplay(child.get("content", "")))
                        elif child_type == 14:  # Separator
                            spacing = (
                                discord.SeparatorSpacing.large
                                if child.get("spacing") == 2
                                else discord.SeparatorSpacing.small
                            )
                            container.add_item(discord.ui.Separator(spacing=spacing))
                        elif child_type == 9:  # Section
                            section_texts = []
                            for section_child in child.get("components", []):
                                if section_child.get("type") == 10:
                                    section_texts.append(section_child.get("content", ""))

                            accessory = child.get("accessory")
                            if accessory and accessory.get("type") == 11:
                                media = accessory.get("media", {})
                                thumbnail_url = media.get("url")
                                if thumbnail_url:
                                    section = discord.ui.Section(accessory=discord.ui.Thumbnail(thumbnail_url))
                                    for text in section_texts:
                                        section.add_item(discord.ui.TextDisplay(text))
                                    container.add_item(section)
                                else:
                                    for text in section_texts:
                                        container.add_item(discord.ui.TextDisplay(text))
                            elif accessory and accessory.get("type") == 13:
                                media = accessory.get("media", {})
                                media_url = media.get("url")
                                if media_url:
                                    section = discord.ui.Section(accessory=discord.ui.Media(media_url))
                                    for text in section_texts:
                                        section.add_item(discord.ui.TextDisplay(text))
                                    container.add_item(section)
                                else:
                                    for text in section_texts:
                                        container.add_item(discord.ui.TextDisplay(text))
                            else:
                                for text in section_texts:
                                    container.add_item(discord.ui.TextDisplay(text))
                        elif child_type == 12:  # MediaGallery
                            items = child.get("items", [])
                            media_items = []
                            for item in items:
                                media = item.get("media", {})
                                url = media.get("url")
                                if url:
                                    media_items.append(discord.MediaGalleryItem(media=url))
                            if media_items:
                                container.add_item(discord.ui.MediaGallery(*media_items))

                    # Add select menu action row
                    if select_menu:
                        container.add_item(discord.ui.ActionRow(select_menu))

                    # Add button action rows (up to 5 buttons per row)
                    if buttons:
                        for i in range(0, len(buttons), 5):
                            chunk = buttons[i : i + 5]
                            container.add_item(discord.ui.ActionRow(*chunk))

                    layout_view.add_item(container)

            await message.edit(view=layout_view)
        except Exception as e:
            print(f"[DropdownRole] Failed to update container message: {e}")
    else:
        # Standard View
        if not select_menu and not buttons:
            try:
                await message.edit(view=None)
            except Exception:
                log.exception("update_message_components failed")
            return

        view = discord.ui.View(timeout=None)
        if select_menu:
            view.add_item(select_menu)
        for btn in buttons:
            view.add_item(btn)

        try:
            await message.edit(view=view)
        except Exception as e:
            print(f"[DropdownRole] Failed to update regular message view: {e}")


class DropdownRole(commands.Cog):
    """Allow members to self-assign roles via a dropdown menu."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.group(
        name="dropdownrole",
        aliases=["dropdownroles", "selectrole", "selectroles"],
        description="Allow members to self-assign roles via a dropdown menu",
        syntax="{prefix}dropdownrole (subcommand)",
        example="{prefix}dropdownrole add (message link) 🎮 Gamer @Member",
        permission="manage_roles",
        bot="none",
        invoke_without_command=True,
        fallback="show",
    )
    async def dropdownrole(self, ctx: commands.Context):
        return await ctx.invoke(self.dropdownrole_list)

    @dropdownrole.command(
        name="add",
        description="Add a role to a dropdown menu",
        syntax="{prefix}dropdownrole add (message link) (emote) (label) (role)",
        example="{prefix}dropdownrole add https://discord.com/... 📢 notification annc",
        permission="manage_roles",
        bot="read_message_history",
    )
    async def dropdownrole_add(
        self, ctx: commands.Context, link: str = None, emote: str = None, *, label_and_role: str = None
    ):
        if not all([link, emote, label_and_role]):
            return await ctx.invoke(self.bot.get_command("help"), command="dropdownrole add")

        label, role = await split_label_and_role(self.bot, ctx.guild, label_and_role)
        if not role:
            return await embeds.warn(ctx, "Please provide a valid **role** at the end of the command")
        if not label:
            return await embeds.warn(ctx, "Please provide a **dropdown label** before the role")

        message = await message_from_link(ctx.guild, link)
        if not message:
            return await embeds.warn(
                ctx, "Could not find that **message**. Make sure the link is valid and from this server"
            )

        if message.author.id != self.bot.user.id:
            return await embeds.warn(ctx, "I can only add dropdown select menus to **my own messages**")

        if role.managed:
            return await embeds.warn(ctx, "You cannot use a **managed/integrated role** for dropdown roles")

        if not await self.bot.perms.check_dangerous_perms(ctx, role):
            return

        if role >= ctx.guild.me.top_role:
            return await embeds.warn(ctx, f"{role.mention} is **higher than or equal** to my top role")

        if role >= ctx.author.top_role and ctx.author.id != ctx.guild.owner_id:
            return await embeds.warn(ctx, f"{role.mention} is **higher than or equal** to your top role")

        all_dropdownroles = await self.bot.guildsdb.get_dropdown_roles(str(ctx.guild.id))
        if len(all_dropdownroles) >= 500:
            return await embeds.warn(ctx, "You have reached the **maximum** of **500 dropdown roles** in this server")

        msg_roles = [dr for dr in all_dropdownroles if dr["message_id"] == message.id]
        existing = next((dr for dr in msg_roles if dr["role_id"] == role.id), None)
        if existing:
            return await embeds.warn(ctx, f"{role.mention} is **already in the dropdown** on that message")

        if len(msg_roles) >= 25:
            return await embeds.warn(ctx, "That message already has the **maximum** of **25 dropdown options**")

        emoji = None if emote.lower() in ("none", "null", "no", "-") else emote
        label = (label or role.name)[:100]

        await self.bot.guildsdb.add_dropdown_role(
            str(ctx.guild.id),
            message.id,
            message.channel.id,
            role.id,
            label=label,
            emoji=emoji,
        )

        await update_message_components(self.bot, ctx.guild, message)

        emoji_str = f"{emoji} " if emoji else ""
        return await embeds.success(ctx, f"Added dropdown role {emoji_str}**{label}** for {role.mention}")

    @dropdownrole.command(
        name="clear",
        aliases=["removeall"],
        description="Remove all dropdown roles from a message",
        syntax="{prefix}dropdownrole clear (message link)",
        example="{prefix}dropdownrole clear https://discord.com/...",
        permission="manage_roles",
        bot="read_message_history",
    )
    async def dropdownrole_clear(self, ctx: commands.Context, link: str = None):
        if not link:
            return await ctx.invoke(self.bot.get_command("help"), command="dropdownrole clear")

        message = await message_from_link(ctx.guild, link)
        if not message:
            return await embeds.warn(ctx, "Could not find that **message**")

        dropdownroles = await self.bot.guildsdb.get_dropdown_roles(str(ctx.guild.id), message.id)
        if not dropdownroles:
            return await embeds.warn(ctx, "That message doesn't have any **dropdown roles**")

        count = len(dropdownroles)
        await self.bot.guildsdb.clear_dropdown_roles(str(ctx.guild.id), message.id)
        await self.bot.guildsdb.clear_dropdown_settings(str(ctx.guild.id), message.id)

        await update_message_components(self.bot, ctx.guild, message)

        return await embeds.success(ctx, f"Removed **{count}** dropdown role(s) from that message")

    @dropdownrole.command(
        name="reset",
        description="Remove all dropdown roles in this server",
        syntax="{prefix}dropdownrole reset",
        example="{prefix}dropdownrole reset",
        permission="manage_roles",
        bot="none",
    )
    async def dropdownrole_reset(self, ctx: commands.Context):
        dropdownroles = await self.bot.guildsdb.get_dropdown_roles(str(ctx.guild.id))
        if not dropdownroles:
            return await embeds.warn(ctx, "This server doesn't have any **dropdown roles** to reset")

        count = len(dropdownroles)
        confirmed, message = await embeds.confirm(ctx, f"dropdownrole ({count})")
        if not confirmed:
            return

        await self.bot.guildsdb.clear_dropdown_roles(str(ctx.guild.id))
        await self.bot.guildsdb.clear_dropdown_settings(str(ctx.guild.id))

        return await embeds.success(ctx, f"Cleared **{count}** dropdown role(s)", message=message)

    @dropdownrole.command(
        name="description",
        description="Set (or clear) the description shown beneath a dropdown option",
        syntax="{prefix}dropdownrole description (message) (role) (description)",
        example="{prefix}dropdownrole description https://discord.com/... @Announcements Receive server updates",
        permission="manage_roles",
        bot="read_message_history",
    )
    async def dropdownrole_description(
        self, ctx: commands.Context, link: str = None, role: discord.Role = None, *, description: str = None
    ):
        if not link or not role:
            return await ctx.invoke(self.bot.get_command("help"), command="dropdownrole description")

        message = await message_from_link(ctx.guild, link)
        if not message:
            return await embeds.warn(ctx, "Could not find that **message**")

        result = await self.bot.find.role(ctx.guild, role)
        if not result.found:
            return await embeds.warn(ctx, result.error)
        role_obj = result.result

        dropdownroles = await self.bot.guildsdb.get_dropdown_roles(str(ctx.guild.id), message.id)
        existing = next((dr for dr in dropdownroles if dr["role_id"] == role_obj.id), None)
        if not existing:
            return await embeds.warn(ctx, f"{role_obj.mention} is not an option in that message's **dropdown**")

        clean_desc = (description or "").strip()
        if not clean_desc or clean_desc.lower() in ("none", "clear", "remove", "reset"):
            await self.bot.guildsdb.update_dropdown_role_description(str(ctx.guild.id), message.id, role_obj.id, None)
            await update_message_components(self.bot, ctx.guild, message)
            return await embeds.success(ctx, f"Cleared the description for {role_obj.mention}")

        if len(clean_desc) > 100:
            return await embeds.warn(ctx, "Dropdown description must be **100 characters or fewer**")

        await self.bot.guildsdb.update_dropdown_role_description(
            str(ctx.guild.id), message.id, role_obj.id, clean_desc[:100]
        )
        await update_message_components(self.bot, ctx.guild, message)

        return await embeds.success(ctx, f"Set description for {role_obj.mention} to **{clean_desc[:100]}**")

    @dropdownrole.command(
        name="placeholder",
        description="Set the placeholder text shown on the dropdown when nothing is selected",
        syntax="{prefix}dropdownrole placeholder (message) (placeholder)",
        example="{prefix}dropdownrole placeholder https://discord.com/... Choose your notification roles...",
        permission="manage_roles",
        bot="read_message_history",
    )
    async def dropdownrole_placeholder(self, ctx: commands.Context, link: str = None, *, placeholder: str = None):
        if not link:
            return await ctx.invoke(self.bot.get_command("help"), command="dropdownrole placeholder")

        message = await message_from_link(ctx.guild, link)
        if not message:
            return await embeds.warn(ctx, "Could not find that **message**")

        clean_placeholder = (placeholder or "").strip()
        if not clean_placeholder or clean_placeholder.lower() in ("none", "clear", "default", "reset"):
            await self.bot.guildsdb.set_dropdown_placeholder(str(ctx.guild.id), message.id, message.channel.id, None)
            await update_message_components(self.bot, ctx.guild, message)
            return await embeds.success(ctx, "Reset dropdown placeholder to default (**Select a role...**)")

        if len(clean_placeholder) > 150:
            return await embeds.warn(ctx, "Dropdown placeholder must be **150 characters or fewer**")

        await self.bot.guildsdb.set_dropdown_placeholder(
            str(ctx.guild.id), message.id, message.channel.id, clean_placeholder[:150]
        )
        await update_message_components(self.bot, ctx.guild, message)

        return await embeds.success(ctx, f"Updated dropdown placeholder to **{clean_placeholder[:150]}**")

    @dropdownrole.command(
        name="remove",
        description="Remove a role from a dropdown menu",
        syntax="{prefix}dropdownrole remove (message) (role)",
        example="{prefix}dropdownrole remove https://discord.com/... @Announcements",
        permission="manage_roles",
        bot="read_message_history",
    )
    async def dropdownrole_remove(self, ctx: commands.Context, link: str = None, *, target: str = None):
        if not link or not target:
            return await ctx.invoke(self.bot.get_command("help"), command="dropdownrole remove")

        message = await message_from_link(ctx.guild, link)
        if not message:
            return await embeds.warn(ctx, "Could not find that **message**")

        dropdownroles = await self.bot.guildsdb.get_dropdown_roles(str(ctx.guild.id), message.id)
        if not dropdownroles:
            return await embeds.warn(ctx, "That message doesn't have any **dropdown roles**")

        target_entry = None
        target_role = None

        clean_target = target.strip()
        # Check numerical position index (1-based)
        if clean_target.isdigit():
            idx = int(clean_target)
            if 1 <= idx <= len(dropdownroles):
                target_entry = dropdownroles[idx - 1]
                target_role = ctx.guild.get_role(target_entry["role_id"])

        if not target_entry:
            result = await self.bot.find.role(ctx.guild, clean_target)
            if result.found:
                target_role = result.result
                target_entry = next((dr for dr in dropdownroles if dr["role_id"] == target_role.id), None)

        if not target_entry:
            return await embeds.warn(ctx, "Could not find that role or option index in the message's **dropdown**")

        role_id = target_entry["role_id"]
        await self.bot.guildsdb.remove_dropdown_role(str(ctx.guild.id), message.id, role_id)

        # If no dropdown roles left, clean settings too
        remaining = await self.bot.guildsdb.get_dropdown_roles(str(ctx.guild.id), message.id)
        if not remaining:
            await self.bot.guildsdb.clear_dropdown_settings(str(ctx.guild.id), message.id)

        await update_message_components(self.bot, ctx.guild, message)

        role_display = target_role.mention if target_role else f"Role `{role_id}`"
        return await embeds.success(ctx, f"Removed dropdown role for {role_display}")

    @dropdownrole.command(
        name="reload",
        description="Re-apply the dropdown (and any button roles) to a message",
        syntax="{prefix}dropdownrole reload (message)",
        example="{prefix}dropdownrole reload https://discord.com/...",
        permission="manage_roles",
        bot="read_message_history",
    )
    async def dropdownrole_reload(self, ctx: commands.Context, link: str = None):
        if not link:
            return await ctx.invoke(self.bot.get_command("help"), command="dropdownrole reload")

        message = await message_from_link(ctx.guild, link)
        if not message:
            return await embeds.warn(ctx, "Could not find that **message**")

        if message.author.id != self.bot.user.id:
            return await embeds.warn(ctx, "I can only update components on **my own messages**")

        await update_message_components(self.bot, ctx.guild, message)

        return await embeds.success(
            ctx, f"Reloaded dropdown and button roles on that [**message**]({message.jump_url})"
        )

    @dropdownrole.command(
        name="list",
        description="View every dropdown role configured in this server",
        syntax="{prefix}dropdownrole list",
        example="{prefix}dropdownrole list",
        permission="manage_roles",
        bot="none",
    )
    async def dropdownrole_list(self, ctx: commands.Context):
        dropdownroles = await self.bot.guildsdb.get_dropdown_roles(str(ctx.guild.id))

        valid_items = []
        for dr in dropdownroles:
            role = ctx.guild.get_role(dr["role_id"])
            channel = ctx.guild.get_channel(dr["channel_id"])
            if role and channel:
                valid_items.append(
                    (
                        dr.get("emoji", ""),
                        dr.get("label", "") or role.name,
                        role,
                        channel,
                        dr.get("description", ""),
                        dr["message_id"],
                    )
                )
            else:
                await self.bot.guildsdb.remove_dropdown_role(str(ctx.guild.id), dr["message_id"], dr["role_id"])

        def format_dropdown_role(idx: int, item: tuple) -> str:
            emote, label, role, channel, desc, msg_id = item
            msg_link = f"https://discord.com/channels/{ctx.guild.id}/{channel.id}/{msg_id}"
            prefix = f"{emote} " if emote else ""
            line = f"{idx}. {prefix}**{label}** → {role.mention} in {channel.mention} ([`jump`]({msg_link}))"
            if desc:
                line += f"\n> *{desc}*"
            return line

        return await embeds.list_paginated(
            ctx=ctx,
            items=valid_items,
            title=f"Dropdown Roles in {ctx.guild.name}",
            formatter=format_dropdown_role,
            empty_message="This server doesn't have any **dropdown roles** set",
        )


async def setup(bot: commands.Bot):
    cog = DropdownRole(bot)
    slash.mount(bot, cog, "automation", {"dropdownrole": "dropdownrole"})
    await bot.add_cog(cog)
