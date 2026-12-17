"""Approve / Reject on the template review cards.

A template posted on bloob.lol waits for the team: the status site posts a card for it in the review
channel (tools/status/server/src/templateReview.ts) with the buttons ``bloob:tplreview:approve:<id>``
and ``bloob:tplreview:reject:<id>``. A click goes to the site, which checks the clicker is on the team
(STATUS_ADMIN_IDS), saves the decision and edits the card.
"""

from __future__ import annotations

import re

import discord
import embeds.embed as embeds
from discord.ext import commands
from services.status_site import SiteError, StatusSite


class ReviewButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"bloob:tplreview:(?P<verb>approve|reject):(?P<id>[\w-]{4,40})",
):
    site: StatusSite | None = None

    def __init__(self, verb: str, template_id: str, item: discord.ui.Button | None = None):
        super().__init__(item or discord.ui.Button(label=verb, custom_id=f"bloob:tplreview:{verb}:{template_id}"))
        self.verb = verb
        self.template_id = template_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str]):
        return cls(match["verb"], match["id"], item)

    async def callback(self, interaction: discord.Interaction):
        site = self.site
        if site is None or not site.enabled:
            return await embeds.interaction_respond(interaction, "bloob.lol isn't connected here", level="warn")
        await interaction.response.defer()  # the site edits the card itself
        try:
            status, _ = await site.review_template(self.template_id, self.verb == "approve", interaction.user.id)
        except SiteError:
            return await embeds.interaction_respond(interaction, "bloob.lol didn't answer, try again", level="warn")
        if status == 403:
            return await embeds.interaction_respond(
                interaction, "Only the bloob team can review templates", level="deny"
            )
        if status == 409:
            return await embeds.interaction_respond(interaction, "Someone already reviewed this template", level="warn")
        if status != 200:
            return await embeds.interaction_respond(interaction, "Couldn't save that, try again", level="warn")


class TemplateReview(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.site = StatusSite()
        ReviewButton.site = self.site

    async def cog_load(self):
        self.bot.add_dynamic_items(ReviewButton)

    async def cog_unload(self):
        self.bot.remove_dynamic_items(ReviewButton)
        await self.site.close()


async def setup(bot: commands.Bot):
    await bot.add_cog(TemplateReview(bot))
