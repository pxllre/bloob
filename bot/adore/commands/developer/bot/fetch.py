import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils.constants import DEV_GUILD_ID
from utils.setup import hybrid


class Fetch(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_check(self, ctx: commands.Context) -> bool:
        return await self.bot.is_owner(ctx.author)

    @hybrid.group(
        name="fetch",
        description="Fetch mutuals or invites",
        syntax="/fetch (subcommand)",
        example="/fetch mutual @user",
        permission="Developer",
        invoke_without_command=True,
    )
    @app_commands.guilds(DEV_GUILD_ID)
    @app_commands.default_permissions(administrator=True)
    @commands.is_owner()
    async def fetch(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="fetch")

    @fetch.command(
        name="mutual",
        description="Dump mutual server IDs for a user",
        syntax="/fetch mutual (user)",
        example="/fetch mutual @user",
        permission="Developer",
    )
    @app_commands.describe(user="User ID, mention, or username")
    @commands.is_owner()
    async def fetch_mutuals(self, ctx: commands.Context, *, user: str):
        result = await self.bot.find.user(ctx, user)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        target = result.result
        uid = target.id
        mutuals = [g for g in self.bot.guilds if g.get_member(uid)]
        if not mutuals:
            return await embeds.warn(ctx, f"No mutual servers with `{target}` (`{uid}`)")

        body = "\n".join(str(g.id) for g in mutuals)
        if len(body) > 1900:
            from io import BytesIO

            file = discord.File(BytesIO(body.encode()), filename=f"mutuals-{uid}.txt")
            return await ctx.send(file=file)

        return await ctx.send(f"```\n{body}\n```")

    @fetch.command(
        name="invite",
        description="Create an invite for a server (plain URL)",
        syntax="/fetch invite (server id)",
        example="/fetch invite 123456789",
        permission="Developer",
    )
    @app_commands.describe(guild_id="The server ID to create an invite for")
    @commands.is_owner()
    async def fetch_invite(self, ctx: commands.Context, guild_id: str):
        if not guild_id.isdigit():
            return await embeds.warn(ctx, "Please provide a **valid server ID**")

        guild = self.bot.get_guild(int(guild_id))
        if not guild:
            return await embeds.warn(ctx, f"Bot is not in server `{guild_id}`")

        for channel in guild.text_channels:
            if channel.permissions_for(guild.me).create_instant_invite:
                try:
                    invite = await channel.create_invite(max_age=0, max_uses=0)
                    return await ctx.send(invite.url)
                except discord.HTTPException:
                    continue

        return await embeds.warn(ctx, f"No permission to create invite in **{guild.name}**")


async def setup(bot: commands.Bot):
    await bot.add_cog(Fetch(bot), guild=discord.Object(id=DEV_GUILD_ID))
