import discord
import embeds.embed as embeds
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


class ModerationSetup(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="setup",
        aliases=["setme", "quicksetup", "setupme"],
        description="Set up Jail and the jailed role",
        syntax="{prefix}setup",
        example="{prefix}setup",
        permission="administrator",
        bot="manage_roles,manage_channels",
    )
    async def setup(self, ctx: commands.Context):
        """Setup jail system in the server."""

        async def update_status(msg, status):
            await embeds.wait(ctx, status, message=msg)

        msg = await embeds.wait(ctx, "Starting **jail system** setup...")

        created = []
        existing = []

        await update_status(msg, "Creating **jailed role**...")
        role = await self.bot.moderation.role(ctx.guild, "jailed")
        if role:
            existing.append("jailed role")
        else:
            role = await ctx.guild.create_role(
                name="jailed", color=discord.Color(0x2F3136), reason=f"Moderation setup by {ctx.author}"
            )
            created.append("jailed role")

        await update_status(msg, "Updating **channel permissions** for jailed role...")
        for channel in ctx.guild.channels:
            try:
                overwrites = channel.overwrites_for(role)
                overwrites.view_channel = False
                overwrites.send_messages = False
                await channel.set_permissions(role, overwrite=overwrites, reason="Jail setup")
            except discord.Forbidden:
                pass

        await update_status(msg, "Creating **jailed channel**...")
        jailed_channel = discord.utils.get(ctx.guild.text_channels, name="jailed")
        if jailed_channel:
            existing.append("jailed channel")
            await jailed_channel.set_permissions(
                role,
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                reason="Jail setup - updating permissions",
            )
            await jailed_channel.set_permissions(
                ctx.guild.me,
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                embed_links=True,
                attach_files=True,
                reason="Jail setup - ensuring bot permissions",
            )
        else:
            overwrites = {
                ctx.guild.default_role: discord.PermissionOverwrite(view_channel=False),
                ctx.guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True),
                role: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
            }
            jailed_channel = await ctx.guild.create_text_channel(
                name="jailed", overwrites=overwrites, reason=f"Moderation setup by {ctx.author}"
            )
            created.append("jailed channel")

        await embeds.success(
            ctx,
            "**Jail system setup** has been completed. Please make sure that all of your **channels and roles** have correct permissions",
            message=msg,
        )

    @hybrid.command(
        name="setupmute",
        aliases=["setmute", "quicksetupmute"],
        description="Set up muted roles and channel permissions",
        syntax="{prefix}setupmute",
        example="{prefix}setupmute",
        permission="administrator",
        bot="manage_roles,manage_channels",
    )
    async def setupmute(self, ctx: commands.Context):
        """Setup mute roles in the server."""

        async def update_status(msg, status):
            await embeds.wait(ctx, status, message=msg)

        msg = await embeds.wait(ctx, "Starting **mute roles** setup...")

        roles_config = {
            "muted": {"send_messages": False, "add_reactions": False, "speak": False},
            "imuted": {"attach_files": False, "embed_links": False},
            "rmuted": {"add_reactions": False, "use_external_emojis": False, "use_external_stickers": False},
        }

        role_display = {"muted": "muted", "imuted": "image muted", "rmuted": "reaction muted"}
        created = []
        existing = []

        for role_name, perms in roles_config.items():
            display_name = role_display.get(role_name, role_name)

            await update_status(msg, f"Creating **{display_name}** role...")
            role = await self.bot.moderation.role(ctx.guild, role_name)

            if role:
                existing.append(role_name)
            else:
                role = await ctx.guild.create_role(
                    name=role_name, color=discord.Color(0x2F3136), reason=f"Mute setup by {ctx.author}"
                )
                created.append(role_name)

            await update_status(msg, f"Updating **channel permissions** for {display_name} role...")
            for channel in ctx.guild.channels:
                try:
                    overwrites = channel.overwrites_for(role)
                    for perm, value in perms.items():
                        setattr(overwrites, perm, value)
                    await channel.set_permissions(role, overwrite=overwrites, reason="Mute setup")
                except discord.Forbidden:
                    pass

        await embeds.success(
            ctx,
            "Muted setup **finished**! Permissions for all channels have been updated",
            message=msg,
        )


async def setup(bot: commands.Bot):
    cog = ModerationSetup(bot)
    slash.mount(bot, cog, "overview", {"setup": "jail", "setupmute": "mute"})
    await bot.add_cog(cog)
