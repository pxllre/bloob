"""bloob presence (presence_bot.py, not the main bot) posts every bloob.lol template in
TEMPLATE_CHANNEL_ID, one every 2 minutes, oldest first; new templates follow as they're made.

Each post: "created by {name}", a picture of the template as Discord shows it on its author's
profile (the same drawing as /presence presets) and three buttons under it: **Use** adds it as a
preset and makes that the clicker's live status (like Use on bloob.lol; the preset that was live
stays), **Preset** adds it to their presets, and the visit emoji opens the template on bloob.lol. The buttons act as the clicker through the status site's
private door (services/status_site.py), so the site's rules apply. The site keeps which templates
are posted (bloob_status.template_posts), since bloob presence has no database.
"""

from __future__ import annotations

import io
import logging
import re

import discord
import embeds.embed as embeds
from discord.ext import commands, tasks
from discord.utils import escape_markdown
from services.status_site import NotLinked, SiteError, StatusSite
from utils.constants import TEMPLATE_CHANNEL_ID, WEBSITE_URL, emote

log = logging.getLogger(__name__)


class TemplateButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"tpl:(?P<action>use|preset):(?P<id>[\w-]{1,32})",
):
    """Use / Preset on a template post. Works after restarts: the template ID is in the button."""

    site: StatusSite | None = None

    def __init__(self, action: str, template_id: str):
        super().__init__(
            discord.ui.Button(
                label="Use" if action == "use" else "Preset",
                style=discord.ButtonStyle.secondary,
                custom_id=f"tpl:{action}:{template_id}",
            )
        )
        self.action = action
        self.template_id = template_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str]):
        return cls(match["action"], match["id"])

    async def callback(self, interaction: discord.Interaction):
        site = TemplateButton.site
        if site is None or not site.enabled:
            return await embeds.interaction_respond(interaction, "Templates aren't available right now", level="warn")
        await interaction.response.defer(ephemeral=True, thinking=True)
        uid = interaction.user.id
        try:
            preset = await site.template(uid, self.template_id)
            name = escape_markdown(preset["label"])
            label = preset["label"].lower()[:40]
            if self.action == "use":
                # its own preset goes live; the one that was live stays as it was (the same template
                # used again goes back to the copy already made)
                state = await site.state(uid)
                same = next(
                    (
                        p
                        for p in state["presets"]
                        if p["label"] == label and all(p.get(k) == preset.get(k) for k in ("name", "details", "state"))
                    ),
                    None,
                )
                preset_id = same["id"] if same else (await site.save_preset(uid, {**preset, "label": label}))["id"]
                await site.go_live(uid, preset_id)
                text = f"Your status is now **{name}**"
            else:
                await site.save_preset(uid, {**preset, "label": label})
                text = f"Added **{name}** to your presets on [bloob.lol]({WEBSITE_URL})"
        except NotLinked:
            text, level = f"Set up your status on **[bloob.lol]({WEBSITE_URL})** first, then come back", "warn"
        except SiteError as e:
            text, level = str(e), "warn"
        else:
            level = "success"
        await embeds.interaction_respond(interaction, text, level=level)


def template_post(template_id: str, author: str) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(
        discord.ui.Container(
            discord.ui.TextDisplay(f"{emote.leaderboard} **created by {escape_markdown(author)}**"),
            discord.ui.MediaGallery(discord.MediaGalleryItem("attachment://template.png")),
        )
    )
    view.add_item(
        discord.ui.ActionRow(
            TemplateButton("use", template_id),
            TemplateButton("preset", template_id),
            discord.ui.Button(emoji=emote.visit, url=f"{WEBSITE_URL}/?tpl={template_id}"),
        )
    )
    return view


class TemplateFeed(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.site = StatusSite()
        TemplateButton.site = self.site

    async def cog_load(self):
        self.bot.add_dynamic_items(TemplateButton)
        self.post_next.start()

    async def cog_unload(self):
        self.post_next.cancel()
        self.bot.remove_dynamic_items(TemplateButton)
        await self.site.close()

    @tasks.loop(minutes=2)
    async def post_next(self):
        if not self.site.enabled:
            return
        try:
            row = await self.site.next_template_post()
        except SiteError as e:
            log.warning("template feed: %s", e)
            return
        if row is None:
            return
        picture = await self.site.template_picture(int(row["user_id"]), row["id"])
        if picture is None:
            log.warning("template feed: no picture for %s", row["id"])
            return
        channel = self.bot.get_partial_messageable(TEMPLATE_CHANNEL_ID)
        try:
            message = await channel.send(
                view=template_post(row["id"], row["username"]),
                file=discord.File(io.BytesIO(picture), "template.png"),
            )
        except discord.HTTPException as e:
            log.warning("template feed: couldn't post %s: %s", row["id"], e)
            return
        try:
            await self.site.template_posted(row["id"], message.id)
        except SiteError as e:
            log.warning("template feed: posted %s but couldn't note it: %s", row["id"], e)

    @post_next.before_loop
    async def before_post(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(TemplateFeed(bot))
