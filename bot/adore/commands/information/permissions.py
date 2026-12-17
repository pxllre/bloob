import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from utils import slash
from utils.setup import hybrid


class Permissions(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="permissions",
        aliases=["perms"],
        description="View permissions for a user, role, or channel",
        syntax="{prefix}permissions (target)",
        example="{prefix}permissions bob",
        permission="none",
        bot="none",
    )
    @app_commands.describe(target="The user, role, or channel to check permissions for")
    async def permissions(self, ctx: commands.Context, *, target: str = None):
        if not target:
            # Show permissions for command author
            return await self._show_user_permissions(ctx, ctx.author)

        # Try to find as user first
        user_result = await self.bot.find.member(ctx.guild, target)
        if user_result.found:
            return await self._show_user_permissions(ctx, user_result.result)

        # Try to find as role
        role_result = await self.bot.find.role(ctx.guild, target)
        if role_result.found:
            return await self._show_role_permissions(ctx, role_result.result)

        # Try to find as channel
        channel_result = await self.bot.find.channel(ctx.guild, target)
        if channel_result.found:
            return await self._show_channel_permissions(ctx, channel_result.result)

        # Nothing found
        return await embeds.warn(ctx, f"Could not find user, role, or channel: **{target}**")

    async def _show_user_permissions(self, ctx: commands.Context, member: discord.Member):
        """Show permissions for a user"""
        perms = member.guild_permissions

        # Check special status
        is_owner = member.id == ctx.guild.owner_id
        is_fake_owner = False
        is_fake_owner = await self.bot.perms.isfakeowner(ctx.guild.id, member.id)

        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(
            title=f"Permissions for {member.name}",
            description=f"{member.mention} (`{member.id}`)",
            color=embed_color,
        )
        embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)

        # Show roles with moderator permissions only
        roles = [r for r in member.roles if r != ctx.guild.default_role]
        mod_roles = []
        for role in roles:
            role_perms = role.permissions
            if (
                role_perms.administrator
                or role_perms.manage_guild
                or role_perms.manage_channels
                or role_perms.manage_roles
                or role_perms.manage_messages
                or role_perms.kick_members
                or role_perms.ban_members
                or role_perms.moderate_members
            ):
                mod_roles.append(role)

        if mod_roles:
            mod_roles.sort(key=lambda r: r.position, reverse=True)
            role_mentions = [r.mention for r in mod_roles[:5]]
            if len(mod_roles) > 5:
                role_mentions.append(f"... +{len(mod_roles) - 5} more")
            embed.add_field(name=f"Moderator Roles ({len(mod_roles)})", value=" ".join(role_mentions), inline=False)

        # Special permissions and fake permissions overlay
        can_see_fake_perms = (
            member.id == ctx.author.id or ctx.author.id == ctx.guild.owner_id or (await self.bot.perms.isowner(ctx))
        )

        special_perms = []

        # Add special status
        if is_owner:
            special_perms.append("server owner")
        elif is_fake_owner and can_see_fake_perms:
            special_perms.append("fake owner")

        # Add fake permissions
        if can_see_fake_perms:
            user_roles = [role.id for role in member.roles if role != ctx.guild.default_role]
            user_fake_perms = []

            for role_id in user_roles:
                role_perms = await self.bot.guildsdb.get_fake_permissions(str(ctx.guild.id), str(role_id))
                for perm in role_perms:
                    if perm not in user_fake_perms:
                        user_fake_perms.append(perm)

            if user_fake_perms:
                fake_perms_list = ", ".join(sorted(user_fake_perms))
                special_perms.append(f"fake permissions - {fake_perms_list}")

        if special_perms:
            special_perms_text = ", ".join(special_perms)
            embed.add_field(name="Special Permissions", value=special_perms_text, inline=False)

        # All permissions - using actual permission names for underscore format
        all_permissions = [
            ("create_instant_invite", perms.create_instant_invite),
            ("kick_members", perms.kick_members),
            ("ban_members", perms.ban_members),
            ("administrator", perms.administrator),
            ("manage_channels", perms.manage_channels),
            ("manage_guild", perms.manage_guild),
            ("add_reactions", perms.add_reactions),
            ("view_audit_log", perms.view_audit_log),
            ("priority_speaker", perms.priority_speaker),
            ("stream", perms.stream),
            ("read_messages", perms.read_messages),
            ("send_messages", perms.send_messages),
            ("send_tts_messages", perms.send_tts_messages),
            ("manage_messages", perms.manage_messages),
            ("embed_links", perms.embed_links),
            ("attach_files", perms.attach_files),
            ("read_message_history", perms.read_message_history),
            ("mention_everyone", perms.mention_everyone),
            ("use_external_emojis", perms.use_external_emojis),
            ("view_guild_insights", perms.view_guild_insights),
            ("connect", perms.connect),
            ("speak", perms.speak),
            ("mute_members", perms.mute_members),
            ("deafen_members", perms.deafen_members),
            ("move_members", perms.move_members),
            ("use_voice_activation", perms.use_voice_activation),
            ("change_nickname", perms.change_nickname),
            ("manage_nicknames", perms.manage_nicknames),
            ("manage_roles", perms.manage_roles),
            ("manage_webhooks", perms.manage_webhooks),
            ("manage_expressions", perms.manage_expressions),
            ("use_application_commands", perms.use_application_commands),
            ("request_to_speak", perms.request_to_speak),
            ("manage_events", perms.manage_events),
            ("manage_threads", perms.manage_threads),
            ("create_public_threads", perms.create_public_threads),
            ("create_private_threads", perms.create_private_threads),
            ("use_external_stickers", perms.use_external_stickers),
            ("send_messages_in_threads", perms.send_messages_in_threads),
            ("use_embedded_activities", perms.use_embedded_activities),
            ("moderate_members", perms.moderate_members),
            ("view_creator_monetization_analytics", perms.view_creator_monetization_analytics),
            ("use_soundboard", perms.use_soundboard),
            ("create_expressions", perms.create_expressions),
            ("create_events", perms.create_events),
            ("use_external_sounds", perms.use_external_sounds),
            ("send_voice_messages", perms.send_voice_messages),
            ("send_polls", perms.send_polls),
            ("use_external_apps", perms.use_external_apps),
        ]

        allowed = [name for name, has_perm in all_permissions if has_perm]
        denied = [name for name, has_perm in all_permissions if not has_perm]

        if allowed:
            allowed_text = "\n".join(allowed)
            embed.add_field(name="Allowed", value=allowed_text, inline=True)

        if denied and not perms.administrator:
            denied_text = "\n".join(denied)
            embed.add_field(name="Denied", value=denied_text, inline=True)

        embed.set_thumbnail(url=member.display_avatar.url)
        await ctx.send(view=layout_view(*embed_items(embed), accent=embed_color), allowed_mentions=ALLOWED_MENTIONS)

    async def _show_role_permissions(self, ctx: commands.Context, role: discord.Role):
        """Show permissions for a role"""
        perms = role.permissions

        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(
            title=f"Permissions for {role.name}", description=f"{role.mention} (`{role.id}`)", color=embed_color
        )
        embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)

        # Role info
        embed.add_field(
            name="Role Info",
            value=f"Position: **{role.position}**\nMembers: **{len(role.members)}**\nMentionable: **{role.mentionable}**",
            inline=True,
        )

        # Dangerous permissions check
        dangerous_perms = []
        if perms.administrator:
            dangerous_perms.append("Administrator")
        if perms.manage_guild:
            dangerous_perms.append("Manage Server")
        if perms.manage_roles:
            dangerous_perms.append("Manage Roles")
        if perms.ban_members:
            dangerous_perms.append("Ban Members")
        if perms.kick_members:
            dangerous_perms.append("Kick Members")

        if dangerous_perms:
            embed.add_field(
                name="⚠️ Dangerous Permissions", value="\n".join([f"• {perm}" for perm in dangerous_perms]), inline=True
            )

        # Show special permissions for this role (restricted to staff/owner)
        can_see_role_fake_perms = (
            ctx.author.id == ctx.guild.owner_id
            or (await self.bot.perms.isowner(ctx))
            or ctx.author.guild_permissions.manage_guild
        )
        if can_see_role_fake_perms:
            role_fake_perms = await self.bot.guildsdb.get_fake_permissions(str(ctx.guild.id), str(role.id))
            if role_fake_perms:
                fake_perms_text = ", ".join([f"`{perm}`" for perm in sorted(role_fake_perms)])
                embed.add_field(name="Special Permissions", value=fake_perms_text, inline=False)

        # All permissions - using actual permission names for underscore format
        all_permissions = [
            ("create_instant_invite", perms.create_instant_invite),
            ("kick_members", perms.kick_members),
            ("ban_members", perms.ban_members),
            ("administrator", perms.administrator),
            ("manage_channels", perms.manage_channels),
            ("manage_guild", perms.manage_guild),
            ("add_reactions", perms.add_reactions),
            ("view_audit_log", perms.view_audit_log),
            ("priority_speaker", perms.priority_speaker),
            ("stream", perms.stream),
            ("read_messages", perms.read_messages),
            ("send_messages", perms.send_messages),
            ("send_tts_messages", perms.send_tts_messages),
            ("manage_messages", perms.manage_messages),
            ("embed_links", perms.embed_links),
            ("attach_files", perms.attach_files),
            ("read_message_history", perms.read_message_history),
            ("mention_everyone", perms.mention_everyone),
            ("use_external_emojis", perms.use_external_emojis),
            ("view_guild_insights", perms.view_guild_insights),
            ("connect", perms.connect),
            ("speak", perms.speak),
            ("mute_members", perms.mute_members),
            ("deafen_members", perms.deafen_members),
            ("move_members", perms.move_members),
            ("use_voice_activation", perms.use_voice_activation),
            ("change_nickname", perms.change_nickname),
            ("manage_nicknames", perms.manage_nicknames),
            ("manage_roles", perms.manage_roles),
            ("manage_webhooks", perms.manage_webhooks),
            ("manage_expressions", perms.manage_expressions),
            ("use_application_commands", perms.use_application_commands),
            ("request_to_speak", perms.request_to_speak),
            ("manage_events", perms.manage_events),
            ("manage_threads", perms.manage_threads),
            ("create_public_threads", perms.create_public_threads),
            ("create_private_threads", perms.create_private_threads),
            ("use_external_stickers", perms.use_external_stickers),
            ("send_messages_in_threads", perms.send_messages_in_threads),
            ("use_embedded_activities", perms.use_embedded_activities),
            ("moderate_members", perms.moderate_members),
            ("view_creator_monetization", perms.view_creator_monetization_analytics),
            ("use_soundboard", perms.use_soundboard),
            ("create_expressions", perms.create_expressions),
            ("create_events", perms.create_events),
            ("use_external_sounds", perms.use_external_sounds),
            ("send_voice_messages", perms.send_voice_messages),
            ("send_polls", perms.send_polls),
            ("use_external_apps", perms.use_external_apps),
        ]

        allowed = [name for name, has_perm in all_permissions if has_perm]
        denied = [name for name, has_perm in all_permissions if not has_perm]

        if allowed:
            allowed_text = "\n".join(allowed)
            embed.add_field(name="Allowed", value=allowed_text, inline=True)

        if denied:
            denied_text = "\n".join(denied)
            embed.add_field(name="Denied", value=denied_text, inline=True)

        await ctx.send(view=layout_view(*embed_items(embed), accent=embed_color), allowed_mentions=ALLOWED_MENTIONS)

    async def _show_channel_permissions(self, ctx: commands.Context, channel: discord.abc.GuildChannel):
        """Show permissions for a channel"""
        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(
            title=f"Permissions for #{channel.name}",
            description=f"{channel.mention} (`{channel.id}`)",
            color=embed_color,
        )
        embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)

        # Channel info
        channel_type = str(channel.type).replace("_", " ").title()
        info_text = f"Type: **{channel_type}**\nCategory: **{channel.category.name if channel.category else 'None'}**"

        if hasattr(channel, "position"):
            info_text += f"\nPosition: **{channel.position}**"

        embed.add_field(name="Channel Info", value=info_text, inline=False)

        # Show author's permissions in this channel
        author_perms = channel.permissions_for(ctx.author)

        # All channel-relevant permissions
        all_permissions = [
            ("view_channel", author_perms.view_channel),
            ("manage_channels", author_perms.manage_channels),
            ("manage_permissions", author_perms.manage_permissions),
            ("manage_webhooks", author_perms.manage_webhooks),
            ("create_instant_invite", author_perms.create_instant_invite),
            ("send_messages", author_perms.send_messages),
            ("send_messages_in_threads", author_perms.send_messages_in_threads),
            ("create_public_threads", author_perms.create_public_threads),
            ("create_private_threads", author_perms.create_private_threads),
            ("embed_links", author_perms.embed_links),
            ("attach_files", author_perms.attach_files),
            ("add_reactions", author_perms.add_reactions),
            ("use_external_emojis", author_perms.use_external_emojis),
            ("use_external_stickers", author_perms.use_external_stickers),
            ("mention_everyone", author_perms.mention_everyone),
            ("manage_messages", author_perms.manage_messages),
            ("manage_threads", author_perms.manage_threads),
            ("read_message_history", author_perms.read_message_history),
            ("send_tts_messages", author_perms.send_tts_messages),
            ("use_application_commands", author_perms.use_application_commands),
            ("send_voice_messages", author_perms.send_voice_messages),
            ("use_embedded_activities", author_perms.use_embedded_activities),
        ]

        # Add voice channel permissions if applicable
        if hasattr(author_perms, "connect"):
            all_permissions.extend(
                [
                    ("connect", author_perms.connect),
                    ("speak", author_perms.speak),
                    ("stream", author_perms.stream),
                    ("use_voice_activation", author_perms.use_voice_activation),
                    ("priority_speaker", author_perms.priority_speaker),
                    ("mute_members", author_perms.mute_members),
                    ("deafen_members", author_perms.deafen_members),
                    ("move_members", author_perms.move_members),
                    ("use_soundboard", author_perms.use_soundboard),
                    ("use_external_sounds", author_perms.use_external_sounds),
                ]
            )

        allowed = [name for name, has_perm in all_permissions if has_perm]
        denied = [name for name, has_perm in all_permissions if not has_perm]

        if allowed:
            allowed_text = "\n".join(allowed)
            embed.add_field(name="Allowed", value=allowed_text, inline=True)

        if denied:
            denied_text = "\n".join(denied)
            embed.add_field(name="Denied", value=denied_text, inline=True)

        await ctx.send(view=layout_view(*embed_items(embed), accent=embed_color), allowed_mentions=ALLOWED_MENTIONS)


async def setup(bot: commands.Bot):
    cog = Permissions(bot)
    slash.mount(bot, cog, "server", {"permissions": None})
    await bot.add_cog(cog)
