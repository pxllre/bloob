import discord
import embeds.embed as embeds
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from utils import slash
from utils.setup import hybrid


class Boosters(commands.Cog):
    """Boost tracking commands"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.group(
        name="boosters",
        aliases=["booster"],
        description="View boost tracking information",
        syntax="{prefix}boosters (subcommand)",
        example="{prefix}boosters lost",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
    )
    async def boosters(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="boosters")

    @boosters.command(
        name="lost",
        description="View recently lost boosters",
        syntax="{prefix}boosters lost",
        example="{prefix}boosters lost",
        permission="manage_guild",
        bot="none",
    )
    async def boosters_lost(self, ctx: commands.Context):
        """View recently lost boosters."""
        guild_id = str(ctx.guild.id)

        try:
            # Get recent boost losses
            losses = await self.bot.usersdb.get_recent_boost_losses(guild_id, limit=10)

            if not losses:
                return await embeds.warn(ctx, "No recent **boost losses** found")

            # Build embed
            accent = await embeds.getcolor(ctx)
            embed = discord.Embed(title="Recently Lost Boosters", color=accent, description="")

            for loss in losses:
                user = ctx.guild.get_member(int(loss["user_id"]))
                user_name = user.mention if user else f"<@{loss['user_id']}>"
                timestamp = int(loss["event_at"].timestamp())
                embed.description += f"{user_name} - <t:{timestamp}:R>\n"

            embed.set_footer(text=f"Total: {len(losses)} recent losses")
            await ctx.send(
                view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
                allowed_mentions=ALLOWED_MENTIONS,
            )

        except Exception as e:
            await embeds.deny(ctx, "An error occurred while fetching boost losses")
            print(f"Boost lost command error: {e}")

    @boosters.command(
        name="new",
        description="View recently new boosters",
        syntax="{prefix}boosters new",
        example="{prefix}boosters new",
        permission="manage_guild",
        bot="none",
    )
    async def boosters_new(self, ctx: commands.Context):
        """View recently new boosters."""
        guild_id = str(ctx.guild.id)

        try:
            # Get recent boost gains
            gains = await self.bot.usersdb.get_recent_boost_gains(guild_id, limit=10)

            if not gains:
                return await embeds.warn(ctx, "No recent **new boosters** found")

            # Build embed
            embed = discord.Embed(title="Recently New Boosters", color=await embeds.getcolor(ctx), description="")

            for gain in gains:
                user = ctx.guild.get_member(int(gain["user_id"]))
                user_name = user.mention if user else f"<@{gain['user_id']}>"
                timestamp = int(gain["event_at"].timestamp())
                embed.description += f"{user_name} - <t:{timestamp}:R>\n"

            embed.set_footer(text=f"Total: {len(gains)} recent boosts")
            await ctx.send(
                view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
                allowed_mentions=ALLOWED_MENTIONS,
            )

        except Exception as e:
            await embeds.deny(ctx, "An error occurred while fetching new boosters")
            print(f"Boost new command error: {e}")


async def setup(bot: commands.Bot):
    cog = Boosters(bot)
    slash.mount(bot, cog, "utility", {"boosters": "boosters"})
    await bot.add_cog(cog)
