"""Approve and Reject on an appeal's review card (services/appeals.py posts it in the review channel).

Only the server's managers decide, like the dashboard's Appeals page: the owner, Administrator or Manage Server.
"""

from __future__ import annotations

import re

import discord
import embeds.embed as embeds
from discord.ext import commands
from services import appeals

ERRORS = {
    "gone": "This appeal was already decided",
    "lift_failed": "bloob couldn't lift it: it needs the moderation permission and a role above them",
    "not_found": "This appeal isn't there anymore",
}


class AppealButton(
    discord.ui.DynamicItem[discord.ui.Button], template=r"bloob:appeal:(?P<decision>approve|deny):(?P<id>\d{1,10})"
):
    def __init__(self, decision: str, appeal_id: int, item: discord.ui.Button | None = None):
        super().__init__(item or discord.ui.Button(label=decision, custom_id=f"bloob:appeal:{decision}:{appeal_id}"))
        self.decision = decision
        self.appeal_id = appeal_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str]):
        return cls(match["decision"], int(match["id"]), item)

    async def callback(self, interaction: discord.Interaction):
        member = interaction.user
        guild = interaction.guild
        perms = member.guild_permissions if isinstance(member, discord.Member) else None
        if guild is None or not (
            guild.owner_id == member.id or (perms and (perms.administrator or perms.manage_guild))
        ):
            return await embeds.interaction_respond(
                interaction, "Only server managers can decide appeals", level="warn"
            )
        await interaction.response.defer(ephemeral=True, thinking=True)
        out, error = await appeals.decide(
            interaction.client, guild.id, member.id, {"appeal": self.appeal_id, "decision": self.decision}
        )
        if error:
            return await embeds.interaction_respond(interaction, ERRORS.get(error, "That didn't work"), level="warn")
        told = "They were told in DMs." if out["dm"] else "bloob couldn't DM them."
        word = "Approved" if out["status"] == "approved" else "Rejected"
        await embeds.interaction_respond(interaction, f"{word}. {told}", level="success")


class AppealButtons(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.add_dynamic_items(AppealButton)

    async def cog_unload(self):
        self.bot.remove_dynamic_items(AppealButton)


async def setup(bot: commands.Bot):
    await bot.add_cog(AppealButtons(bot))
