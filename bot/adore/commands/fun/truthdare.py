import logging
import random

import aiohttp
import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.components import embed_items
from utils import slash
from utils.setup import hybrid

log = logging.getLogger(__name__)


class TruthDare(commands.Cog):
    """Truth or Dare game commands with interactive buttons"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.api_base = "https://api.truthordarebot.xyz/v1"

    async def _fetch_question(self, question_type: str, rating: str = "pg") -> dict | None:
        """Fetch a question from the Truth or Dare API"""
        try:
            valid_ratings = "pg&rating=pg13"
            url = f"{self.api_base}/{question_type}?rating={valid_ratings}"

            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=5) as resp:
                    if resp.status == 200:
                        return await resp.json()
        except Exception as e:
            print(f"Error fetching {question_type} question: {e}")
        return None

    async def _create_question_embed(self, ctx, data: dict, author_name: str, author_icon: str) -> discord.Embed:
        """Create an embed for displaying a question"""
        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(color=embed_color)
        embed.set_author(name=f"requested by {author_name}", icon_url=author_icon)
        embed.title = data["question"]
        embed.set_footer(text=f"{data['rating']} | ID: {data['id']}")
        return embed

    def _card(self, embed: discord.Embed, *buttons: discord.ui.Button) -> discord.ui.LayoutView:
        """The question card with its buttons; the buttons are also kept in `view.buttons`"""
        view = discord.ui.LayoutView(timeout=120)
        view.buttons = list(buttons)
        view.add_item(
            discord.ui.Container(
                *embed_items(embed),
                discord.ui.Separator(),
                discord.ui.ActionRow(*buttons),
                accent_colour=embed.colour,
            )
        )
        return view

    def _create_truth_dare_buttons(self, embed: discord.Embed) -> discord.ui.LayoutView:
        """Create interactive buttons for Truth or Dare"""
        return self._card(
            embed,
            discord.ui.Button(label="Truth", style=discord.ButtonStyle.success, custom_id="tod_truth"),
            discord.ui.Button(label="Random", style=discord.ButtonStyle.primary, custom_id="tod_random"),
            discord.ui.Button(label="Dare", style=discord.ButtonStyle.danger, custom_id="tod_dare"),
        )

    def _create_single_button(self, embed: discord.Embed, label: str, custom_id: str) -> discord.ui.LayoutView:
        """Create a single button for games like NHIE, Paranoia, WYR"""
        return self._card(embed, discord.ui.Button(label=label, style=discord.ButtonStyle.primary, custom_id=custom_id))

    async def _handle_truth_dare_game(self, ctx, initial_type: str, rating: str):
        """Handle Truth or Dare game with interactive buttons"""
        question_data = await self._fetch_question(initial_type, rating)
        if not question_data:
            return await embeds.api_error(ctx, "Truth or Dare")

        embed = await self._create_question_embed(ctx, question_data, ctx.author.name, ctx.author.display_avatar.url)

        view = self._create_truth_dare_buttons(embed)

        # Set up button callbacks
        async def button_callback(interaction: discord.Interaction):
            if interaction.user.id != ctx.author.id:
                return await interaction.response.send_message(
                    view=embeds.interaction_card("This game is not for you!", level="warn"), ephemeral=True
                )

            button_type = interaction.data["custom_id"].split("_")[1]
            new_type = button_type

            if button_type == "random":
                new_type = random.choice(["truth", "dare"])

            new_question = await self._fetch_question(new_type, rating)
            if not new_question:
                return await interaction.response.send_message(
                    view=embeds.interaction_card("Failed to fetch question. Please try again.", level="warn"),
                    ephemeral=True,
                )

            new_embed = await self._create_question_embed(
                ctx, new_question, ctx.author.name, ctx.author.display_avatar.url
            )

            # Disable old buttons and acknowledge interaction
            for item in view.buttons:
                item.disabled = True

            await interaction.response.edit_message(view=view)

            # Send new message with new buttons
            new_view = self._create_truth_dare_buttons(new_embed)

            # Set up callbacks for new buttons
            for item in new_view.buttons:
                item.callback = button_callback

            # This press's own token: ctx.send reuses the slash command's, which expires after 15 minutes
            await interaction.followup.send(view=new_view)

        # Assign callbacks to buttons
        for item in view.buttons:
            item.callback = button_callback

        # Handle timeout
        async def on_timeout():
            for item in view.buttons:
                item.disabled = True
            try:
                await message.edit(view=view)
            except Exception:
                log.exception("on_timeout failed")

        view.on_timeout = on_timeout

        message = await ctx.send(view=view)

    async def _handle_single_question_game(self, ctx, question_type: str, button_label: str, rating: str):
        """Handle single question games like NHIE, Paranoia, WYR"""
        question_data = await self._fetch_question(question_type, rating)
        if not question_data:
            return await embeds.api_error(ctx, "Truth or Dare")

        embed = await self._create_question_embed(ctx, question_data, ctx.author.name, ctx.author.display_avatar.url)

        view = self._create_single_button(embed, button_label, f"{question_type}_next")

        # Set up button callback
        async def button_callback(interaction: discord.Interaction):
            if interaction.user.id != ctx.author.id:
                return await interaction.response.send_message(
                    view=embeds.interaction_card("This game is not for you!", level="warn"), ephemeral=True
                )

            new_question = await self._fetch_question(question_type, rating)
            if not new_question:
                return await interaction.response.send_message(
                    view=embeds.interaction_card("Failed to fetch question. Please try again.", level="warn"),
                    ephemeral=True,
                )

            new_embed = await self._create_question_embed(
                ctx, new_question, ctx.author.name, ctx.author.display_avatar.url
            )

            # Disable old button and acknowledge interaction
            for item in view.buttons:
                item.disabled = True

            await interaction.response.edit_message(view=view)

            # Send new message with new button
            new_view = self._create_single_button(new_embed, button_label, f"{question_type}_next")

            # Set up callback for new button
            for item in new_view.buttons:
                item.callback = button_callback

            # This press's own token: ctx.send reuses the slash command's, which expires after 15 minutes
            await interaction.followup.send(view=new_view)

        # Assign callback to button
        for item in view.buttons:
            item.callback = button_callback

        # Handle timeout
        async def on_timeout():
            for item in view.buttons:
                item.disabled = True
            try:
                await message.edit(view=view)
            except Exception:
                log.exception("on_timeout failed")

        view.on_timeout = on_timeout

        message = await ctx.send(view=view)

    @hybrid.command(
        name="truth", description="Get a truth question", syntax="{prefix}truth", example="{prefix}truth", bot="none"
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def truth(self, ctx: commands.Context):
        """Get a truth question with interactive buttons"""
        await self._handle_truth_dare_game(ctx, "truth", "pg")

    @hybrid.command(
        name="dare", description="Get a dare challenge", syntax="{prefix}dare", example="{prefix}dare", bot="none"
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def dare(self, ctx: commands.Context):
        """Get a dare challenge with interactive buttons"""
        rating = "pg"
        await self._handle_truth_dare_game(ctx, "dare", rating)

    @hybrid.command(
        name="nhie",
        aliases=["neverhaveiever"],
        description="Get a never have I ever question",
        syntax="{prefix}nhie",
        example="{prefix}nhie",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def nhie(self, ctx: commands.Context):
        """Get a never have I ever question"""
        rating = "pg"
        await self._handle_single_question_game(ctx, "nhie", "Never have I ever", rating)

    @hybrid.command(
        name="paranoia",
        description="Get a paranoia question",
        syntax="{prefix}paranoia",
        example="{prefix}paranoia",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def paranoia(self, ctx: commands.Context):
        """Get a paranoia question"""
        rating = "pg"
        await self._handle_single_question_game(ctx, "paranoia", "Paranoia", rating)

    @hybrid.command(
        name="wyr",
        aliases=["wouldyourather"],
        description="Play would you rather",
        syntax="{prefix}wyr",
        example="{prefix}wyr",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def wyr(self, ctx: commands.Context):
        """Get a would you rather question"""
        rating = "pg"
        await self._handle_single_question_game(ctx, "wyr", "Would you rather", rating)


async def setup(bot: commands.Bot):
    cog = TruthDare(bot)
    slash.mount(
        bot,
        cog,
        "game",
        {"truth": None, "dare": None, "nhie": None, "paranoia": None, "wyr": None},
    )
    await bot.add_cog(cog)
