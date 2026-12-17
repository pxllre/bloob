"""Buttons on messages bloob sent from embed.bloob.lol (Send to › bloob bot).

Each non-link button's custom ID is ``bloob:emb:<id>``; the status site stored what it does in
``bloob_status.embed_actions`` when it sent the message (tools/status/server/src/embedBot.ts): a
private reply, or a role that each click gives or takes back. The site only lets someone pick a role
below their own and bloob's highest role; it's checked again here, since roles move.

Buttons from bloob code (handlers/embedparser.py) work the same way without the site:
``bloob:private:<id>`` replies only to the clicker with the text stored in ``reply_templates``, and
``bloob:role:<role id>`` gives or takes the role (only on bloob's own messages, never a webhook's).
A reply may itself be bloob code (``{embed}...`` / ``{container}...``); it's built for the clicker.
"""

from __future__ import annotations

import logging
import re

import discord
import embeds.embed as embeds
from discord.ext import commands
from services import logs

log = logging.getLogger(__name__)


class _Ctx:
    """What variables in a reply's code are filled from: the clicker, here."""

    def __init__(self, interaction: discord.Interaction):
        self.guild = interaction.guild
        self.author = interaction.user
        self.channel = interaction.channel


async def send_reply(interaction: discord.Interaction, text: str):
    """A private reply: plain text, or bloob code built for the person who clicked."""
    parser = getattr(interaction.client, "embedparser", None)
    if parser is not None and text.lstrip().startswith(("{embed}", "{container}")):
        try:
            out = parser.build(text, _Ctx(interaction))
        except Exception as e:
            log.warning("embed button: reply code failed: %s", e)
            out = {}
        out.pop("poll", None)  # Discord doesn't take polls in a private reply
        out.pop("silent", None)
        if out.get("content") or out.get("embeds") or out.get("view"):
            return await interaction.response.send_message(
                **out, ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
            )
    await interaction.response.send_message(
        text[:2000], ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
    )


def from_bloob(interaction: discord.Interaction) -> bool:
    """A role button only counts on a message bloob itself sent (a webhook could copy its ID)."""
    message = interaction.message
    return message is not None and message.webhook_id is None and message.author.id == interaction.client.user.id


async def toggle_role(interaction: discord.Interaction, role_id: int):
    guild = interaction.guild
    role = guild.get_role(role_id) if guild else None
    member = interaction.user if isinstance(interaction.user, discord.Member) else None
    if role is None or member is None:
        return await embeds.interaction_respond(interaction, "That role isn't there anymore", level="warn")
    me = guild.me
    if not me.guild_permissions.manage_roles or role >= me.top_role or role.managed:
        return await embeds.interaction_respond(interaction, f"bloob can't give {role.mention} anymore", level="warn")
    try:
        if role in member.roles:
            await member.remove_roles(role, reason="bloob role button")
            text = f"Took back {role.mention}"
        else:
            await member.add_roles(role, reason="bloob role button")
            text = f"Gave you {role.mention}"
    except discord.HTTPException as e:
        log.warning("embed button: role %s in %s failed: %s", role.id, guild.id, e)
        return await embeds.interaction_respond(
            interaction, f"Discord didn't let bloob change {role.mention}", level="warn"
        )
    await embeds.interaction_respond(interaction, text, level="success")
    await logs.role_change(interaction.client, member, "button_role", [role], given=text.startswith("Gave"))


class EmbedButton(discord.ui.DynamicItem[discord.ui.Button], template=r"bloob:emb:(?P<id>[\w-]{6,24})"):
    def __init__(self, action_id: str, item: discord.ui.Button | None = None):
        super().__init__(item or discord.ui.Button(label="Button", custom_id=f"bloob:emb:{action_id}"))
        self.action_id = action_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str]):
        return cls(match["id"], item)

    async def callback(self, interaction: discord.Interaction):
        row = await interaction.client.pg.fetchrow(
            "SELECT guild_id, kind, text, role_id FROM bloob_status.embed_actions WHERE id = $1", self.action_id
        )
        guild = interaction.guild
        if row is None or guild is None or str(guild.id) != row["guild_id"]:
            return await embeds.interaction_respond(
                interaction, "This button doesn't do anything anymore", level="warn"
            )

        if row["kind"] == "reply":
            return await send_reply(interaction, row["text"])
        if not from_bloob(interaction):
            return await embeds.interaction_respond(interaction, "This button doesn't do anything here", level="warn")
        await toggle_role(interaction, int(row["role_id"]))


class PrivateButton(discord.ui.DynamicItem[discord.ui.Button], template=r"bloob:private:(?P<id>p[0-9a-f]{12})"):
    """`button: private && <text or code>` from bloob code: a reply only the clicker sees."""

    def __init__(self, key: str, item: discord.ui.Button | None = None):
        super().__init__(item or discord.ui.Button(label="Button", custom_id=f"bloob:private:{key}"))
        self.key = key

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str]):
        return cls(match["id"], item)

    async def callback(self, interaction: discord.Interaction):
        options = await interaction.client.guildsdb.get_reply_template(self.key)
        if not options:
            return await embeds.interaction_respond(
                interaction, "This button doesn't do anything anymore", level="warn"
            )
        await send_reply(interaction, options[0])


class RoleButton(discord.ui.DynamicItem[discord.ui.Button], template=r"bloob:role:(?P<id>\d{15,22})"):
    """`button: role && <role id>` from /embed create: each click gives the role or takes it back."""

    def __init__(self, role_id: str, item: discord.ui.Button | None = None):
        super().__init__(item or discord.ui.Button(label="Button", custom_id=f"bloob:role:{role_id}"))
        self.role_id = int(role_id)

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str]):
        return cls(match["id"], item)

    async def callback(self, interaction: discord.Interaction):
        if interaction.guild is None or not from_bloob(interaction):
            return await embeds.interaction_respond(interaction, "This button doesn't do anything here", level="warn")
        await toggle_role(interaction, self.role_id)


class QuietButton(discord.ui.DynamicItem[discord.ui.Button], template=r"bloob:none:(?P<id>[\w-]{4,24})"):
    """A button set to do nothing: the click is acknowledged so Discord doesn't show an error."""

    def __init__(self, key: str, item: discord.ui.Button | None = None):
        super().__init__(item or discord.ui.Button(label="Button", custom_id=f"bloob:none:{key}"))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str]):
        return cls(match["id"], item)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()


class EmbedButtons(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.add_dynamic_items(EmbedButton, QuietButton, PrivateButton, RoleButton)

    async def cog_unload(self):
        self.bot.remove_dynamic_items(EmbedButton, QuietButton, PrivateButton, RoleButton)


async def setup(bot: commands.Bot):
    await bot.add_cog(EmbedButtons(bot))
