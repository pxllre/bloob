import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.views import ConfirmView
from utils import slash
from utils.setup import hybrid


class Settings(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="fakeowner",
        description="Set or remove a fake owner who has owner-level permissions",
        syntax="{prefix}fakeowner [member]",
        example="{prefix}fakeowner bob",
        permission="real_owner",
        bot="none",
    )
    @app_commands.describe(member="The new fake owner (leave empty to remove the current one)")
    async def fakeowner(self, ctx: commands.Context, member: discord.Member | None = None):
        guilddata = await self.bot.guildsdb.get(str(ctx.guild.id))
        current_fakeowner = guilddata.get("fakeowner")

        if member is None:
            if not current_fakeowner:
                return await embeds.warn(ctx, "This server doesn't have a **fake owner** configured")
            await self.bot.guildsdb.update(str(ctx.guild.id), fakeowner=None)
            return await embeds.success(ctx, "successfully removed the **fake owner** from this server")

        if member.id == ctx.guild.owner_id:
            return await embeds.warn(ctx, "You are not allowed to set **yourself** as fake owner")
        if member.bot:
            return await embeds.warn(ctx, "You are not allowed to set a **bot** as fake owner")

        if current_fakeowner and int(current_fakeowner) == member.id:
            await self.bot.guildsdb.update(str(ctx.guild.id), fakeowner=None)
            return await embeds.success(
                ctx, f"successfully removed {member.mention} as **fake owner** from this server"
            )

        view = ConfirmView(author_id=ctx.author.id, timeout=60)
        msg = await embeds.warn(
            ctx,
            f"Are you sure you want to set {member.mention} as the "
            "**fake owner**? They will have **owner-level permissions** in this server.",
            view=view,
        )
        await view.wait()

        if not view.value:
            return await msg.delete()

        await self.bot.guildsdb.update(str(ctx.guild.id), fakeowner=member.id)
        return await embeds.success(
            ctx, f"successfully set {member.mention} as the **fake owner** in this server", message=msg
        )

    @hybrid.command(
        name="baserole",
        description="Set the role booster roles are placed under",
        syntax="{prefix}baserole [role]",
        example="{prefix}baserole base",
        permission="administrator",
        bot="none",
    )
    @app_commands.describe(role="The base role (leave empty to see the current one)")
    async def baserole(self, ctx: commands.Context, role: discord.Role | None = None):
        if role is None:
            data = await self.bot.guildsdb.get(str(ctx.guild.id))
            baserole_id = data.get("boosterrole_baserole")
            if baserole_id:
                baserole = ctx.guild.get_role(int(baserole_id))
                if baserole:
                    return await embeds.success(ctx, f"The current **baserole** is set to {baserole.mention}")
            return await embeds.warn(ctx, "This server doesn't have a **baserole** configured for booster roles")

        if role >= ctx.guild.me.top_role:
            return await embeds.warn(ctx, f"The role {role.mention} is **higher than or equal** to my top role")

        await self.bot.guildsdb.update(str(ctx.guild.id), boosterrole_baserole=role.id)
        return await embeds.success(
            ctx, f"successfully set the **baserole** to {role.mention} for booster roles in this server"
        )


async def setup(bot: commands.Bot):
    cog = Settings(bot)
    slash.mount(bot, cog, "overview", {"fakeowner": None, "baserole": None})
    await bot.add_cog(cog)
