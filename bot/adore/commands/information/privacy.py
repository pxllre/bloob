import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils.setup import hybrid


class PrivacyModal(discord.ui.Modal, title="Privacy"):
    def __init__(self, bot: commands.Bot, prefs: dict[str, bool]):
        super().__init__(timeout=300)
        self.bot = bot

        self.tracking = discord.ui.CheckboxGroup(
            required=False,
            options=[
                discord.CheckboxGroupOption(
                    label="Statistics Tracking",
                    value="track_stats",
                    description="Your message count and voice hours",
                    default=bool(prefs.get("track_stats", True)),
                ),
                discord.CheckboxGroupOption(
                    label="Name Tracking",
                    value="track_names",
                    description="Your previous usernames and display names",
                    default=bool(prefs.get("track_names", True)),
                ),
            ],
        )
        self.add_item(
            discord.ui.Label(
                text="Tracking",
                description="What bloob saves about you",
                component=self.tracking,
            )
        )

        self.sharing = discord.ui.CheckboxGroup(
            required=False,
            options=[
                discord.CheckboxGroupOption(
                    label="AI Sharing",
                    value="ai_sharing",
                    description="Your /ask questions are sent to AI providers",
                    default=bool(prefs.get("ai_sharing", True)),
                ),
            ],
        )
        self.add_item(
            discord.ui.Label(
                text="Sharing",
                description="What bloob sends to other services",
                component=self.sharing,
            )
        )

        self.delete_data = discord.ui.CheckboxGroup(
            required=False,
            options=[
                discord.CheckboxGroupOption(
                    label="My Statistics",
                    value="delete_stats",
                    default=False,
                ),
                discord.CheckboxGroupOption(
                    label="My Name History",
                    value="delete_names",
                    default=False,
                ),
            ],
        )
        self.add_item(
            discord.ui.Label(
                text="Delete Saved Data",
                description="This can't be undone",
                component=self.delete_data,
            )
        )

    def _purge_in_memory_stats(self, user_id: int) -> None:
        msg_cog = self.bot.get_cog("MessageEvents")
        if msg_cog and hasattr(msg_cog, "message_buffer"):
            for key in [k for k in msg_cog.message_buffer if k[0] == user_id]:
                msg_cog.message_buffer.pop(key, None)

        vm_cog = self.bot.get_cog("VoiceMasterEvents")
        if vm_cog and hasattr(vm_cog, "voice_join_times"):
            for key in [k for k in vm_cog.voice_join_times if k[1] == user_id]:
                vm_cog.voice_join_times.pop(key, None)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)

        user_id = str(interaction.user.id)
        tracking_values = set(self.tracking.values)
        sharing_values = set(self.sharing.values)
        delete_values = set(self.delete_data.values)

        track_stats = "track_stats" in tracking_values
        track_names = "track_names" in tracking_values
        ai_sharing = "ai_sharing" in sharing_values

        await self.bot.usersdb.set_privacy(
            user_id,
            track_stats=track_stats,
            track_names=track_names,
            ai_sharing=ai_sharing,
        )

        if not track_stats:
            self._purge_in_memory_stats(interaction.user.id)

        deleted_parts: list[str] = []
        if "delete_stats" in delete_values:
            self._purge_in_memory_stats(interaction.user.id)
            await self.bot.usersdb.clear_user_stats(user_id)
            deleted_parts.append("**statistics**")

        if "delete_names" in delete_values:
            await self.bot.usersdb.clear_name_history(user_id)
            deleted_parts.append("**name history**")

        if deleted_parts:
            summary = f"Updated your **privacy settings** and deleted your {' and '.join(deleted_parts)}"
        else:
            summary = "Updated your **privacy settings**"

        await embeds.interaction_respond(interaction, summary, level="success", ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        await embeds.interaction_respond(
            interaction,
            "Failed to save your **privacy settings**, please try again",
            level="deny",
            ephemeral=True,
        )


class Privacy(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="privacy",
        description="Manage what bloob saves about you",
        syntax="/privacy",
        example="/privacy",
        permission="none",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def privacy(self, ctx: commands.Context):
        interaction = ctx.interaction
        if interaction is None or interaction.response.is_done():
            return await embeds.warn(ctx, "Use `/privacy` to open the privacy settings form")

        prefs = await self.bot.usersdb.get_privacy(str(ctx.author.id))
        await interaction.response.send_modal(PrivacyModal(self.bot, prefs))


async def setup(bot: commands.Bot):
    await bot.add_cog(Privacy(bot))
