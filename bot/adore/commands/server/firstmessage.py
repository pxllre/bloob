import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from handlers.permission import bot_missing
from utils import slash
from utils.setup import hybrid


class FirstMessage(commands.Cog):
    """Get the first message in a channel"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="firstmessage",
        aliases=["first"],
        description="Jump to the first message in a channel",
        syntax="{prefix}firstmessage (channel)",
        example="{prefix}firstmessage #general",
        permission="none",
        bot="read_message_history",
    )
    @app_commands.describe(channel="The channel to get the first message from")
    async def firstmessage(self, ctx: commands.Context, channel: discord.TextChannel = None):
        """Get the first message sent in a channel"""

        channel = channel or ctx.channel

        # Check if it's a text channel
        if not isinstance(channel, discord.TextChannel):
            return await embeds.warn(ctx, "This command only works in **text channels**")

        # Check permissions
        if not channel.permissions_for(ctx.author).read_messages:
            return await embeds.warn(ctx, f"You **don't have permission** to read messages in {channel.mention}")

        if not channel.permissions_for(ctx.guild.me).read_message_history:
            return await embeds.warn(
                ctx,
                bot_missing(ctx, "read_message_history", channel=channel),
            )

        async with ctx.typing():
            try:
                # Get the first message
                first_message = None
                async for message in channel.history(limit=None, oldest_first=True):
                    first_message = message
                    break

                if not first_message:
                    return await embeds.warn(ctx, f"**No messages found** in {channel.mention}")

                # Create embed
                embed_color = await embeds.getcolor(ctx)
                embed = discord.Embed(color=embed_color)
                embed.set_author(
                    name=f"First message in #{channel.name}", icon_url=first_message.author.display_avatar.url
                )

                # Message content
                content = first_message.content
                if not content:
                    content = "*[No text content]*"
                elif len(content) > 1024:
                    content = content[:1021] + "..."

                embed.add_field(name="Content", value=content, inline=False)
                embed.add_field(
                    name="Author", value=f"{first_message.author.mention} ({first_message.author})", inline=True
                )
                embed.add_field(name="Message ID", value=f"`{first_message.id}`", inline=True)
                embed.add_field(name="Jump to Message", value=f"[Click here]({first_message.jump_url})", inline=True)

                # Timestamp
                timestamp = first_message.created_at
                embed.add_field(
                    name="Sent",
                    value=f"<t:{int(timestamp.timestamp())}:F>\n<t:{int(timestamp.timestamp())}:R>",
                    inline=False,
                )

                # Attachments
                if first_message.attachments:
                    attachment_list = []
                    for attachment in first_message.attachments[:5]:  # Show max 5 attachments
                        attachment_list.append(f"[{attachment.filename}]({attachment.url})")

                    embed.add_field(
                        name=f"Attachments ({len(first_message.attachments)})",
                        value="\n".join(attachment_list),
                        inline=False,
                    )

                # Set image if first attachment is an image
                if first_message.attachments and first_message.attachments[0].content_type:
                    if first_message.attachments[0].content_type.startswith("image/"):
                        embed.set_image(url=first_message.attachments[0].url)

                embed.set_footer(text=f"Requested by {ctx.author.name}")

                await ctx.send(
                    view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
                    allowed_mentions=ALLOWED_MENTIONS,
                )

            except discord.Forbidden:
                return await embeds.warn(
                    ctx,
                    bot_missing(ctx, "read_message_history", channel=channel),
                )
            except Exception as e:
                print(f"First message error: {e}")
                return await embeds.deny(ctx, "An error occurred while fetching the first message")


async def setup(bot: commands.Bot):
    cog = FirstMessage(bot)
    slash.mount(bot, cog, "channel", {"firstmessage": "first"})
    await bot.add_cog(cog)
