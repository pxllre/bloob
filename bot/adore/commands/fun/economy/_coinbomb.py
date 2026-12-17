"""Coin Bomb: the store item that drops coins anyone can claim with a button."""

from __future__ import annotations

import asyncio
import logging
import secrets

import discord
import embeds.embed as embeds
from discord.ext import commands

log = logging.getLogger("bloob.commands.fun.economy.coinbomb")


COIN_BOMB_EMOTE = "<:coin_bomb:1578342958724284460>"


class CoinBombDropView(discord.ui.View):
    """Interactive button view for claiming coin bomb giveaways."""

    def __init__(
        self,
        bot: commands.Bot,
        amount: int,
        dropped_by: int,
        author_name: str,
        timeout: float = 60.0,
    ):
        super().__init__(timeout=timeout)
        self.bot = bot
        self.amount = amount
        self.dropped_by = dropped_by
        self.author_name = author_name
        self.claimed: bool = False
        self.claimed_by: int | None = None
        self.lock = asyncio.Lock()
        self.message: discord.Message | None = None

        self.claim_button = discord.ui.Button(
            label="Claim Coins",
            style=discord.ButtonStyle.secondary,
            emoji=discord.PartialEmoji.from_str(COIN_BOMB_EMOTE),
            custom_id=f"coinbomb:{dropped_by}:{secrets.token_hex(4)}",
        )
        self.claim_button.callback = self.claim_callback
        self.add_item(self.claim_button)

    async def claim_callback(self, interaction: discord.Interaction) -> None:
        if self.claimed:
            return await interaction.response.send_message(
                view=embeds.interaction_card("This Coin Bomb has already detonated and been claimed!", level="warn"),
                ephemeral=True,
            )

        if interaction.user.id == self.dropped_by:
            return await interaction.response.send_message(
                view=embeds.interaction_card(
                    "You ignited this Coin Bomb, you cannot claim your own giveaway!", level="warn"
                ),
                ephemeral=True,
            )

        async with self.lock:
            if self.claimed:
                return await interaction.response.send_message(
                    view=embeds.interaction_card(
                        "This Coin Bomb has already detonated and been claimed!", level="warn"
                    ),
                    ephemeral=True,
                )
            if interaction.user.id == self.dropped_by:
                return await interaction.response.send_message(
                    view=embeds.interaction_card(
                        "You ignited this Coin Bomb, you cannot claim your own giveaway!", level="warn"
                    ),
                    ephemeral=True,
                )

            self.claimed = True
            self.claimed_by = interaction.user.id

            await self.bot.economydb.add_wallet(interaction.user.id, self.amount)
            self.claim_button.disabled = True
            self.clear_items()
            self.stop()

            content = f"{COIN_BOMB_EMOTE} **{interaction.user.mention}** jumped on the **Coin Bomb** and claimed **{self.amount:,}** coins!"
            try:
                await interaction.response.edit_message(content=content, view=None)
            except Exception:
                if self.message:
                    await self.message.edit(content=content, view=None)

    async def on_timeout(self) -> None:
        if not self.claimed:
            self.claim_button.disabled = True
            self.clear_items()
            self.stop()
            try:
                if self.message:
                    await self.message.edit(
                        content=f"{COIN_BOMB_EMOTE} The **Coin Bomb** detonated with no one around! The **{self.amount:,}** coins vanished in smoke.",
                        view=None,
                    )
            except Exception:
                log.exception("on_timeout failed")
