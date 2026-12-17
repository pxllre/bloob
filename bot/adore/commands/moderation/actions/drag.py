import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils.setup import hybrid


class Drag(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="drag",
        description="Drag members to a voice channel",
        syntax="{prefix}drag (members) [channel]",
        example="{prefix}drag bob @alice #General",
        permission="move_members",
        bot="move_members",
    )
    @app_commands.describe(
        user1="Member to drag",
        channel="Voice channel to drag them to, leave empty for yours",
        user2="Another member to drag",
        user3="Another member to drag",
        user4="Another member to drag",
        user5="Another member to drag",
    )
    @commands.guild_only()
    async def drag(
        self,
        ctx: commands.Context,
        user1: discord.Member,
        channel: discord.VoiceChannel | discord.StageChannel | None = None,
        user2: discord.Member = None,
        user3: discord.Member = None,
        user4: discord.Member = None,
        user5: discord.Member = None,
    ):
        channel = channel or (ctx.author.voice.channel if ctx.author.voice else None)
        if channel is None:
            return await embeds.warn(ctx, "Join a **voice channel** or name one to drag them to")

        moved, missed = [], []
        for member in dict.fromkeys(m for m in (user1, user2, user3, user4, user5) if m):
            if member.voice is None or member.voice.channel == channel:
                missed.append(member)
                continue
            try:
                await member.move_to(channel, reason=f"Dragged by {ctx.author}")
            except discord.HTTPException:
                missed.append(member)
                continue
            moved.append(member)

        if not moved:
            return await embeds.warn(
                ctx, f"Nobody could be dragged to {channel.mention}; they need to be in another voice channel"
            )
        names = ", ".join(f"**{m.name}**" for m in moved)
        skipped = f" (skipped {', '.join(f'**{m.name}**' for m in missed)})" if missed else ""
        await embeds.success(ctx, f"Dragged {names} to {channel.mention}{skipped}")


async def setup(bot: commands.Bot):
    await bot.add_cog(Drag(bot))
