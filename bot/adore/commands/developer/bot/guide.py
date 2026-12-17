"""Developer-only guide poster, builds a server docs directory with threads."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from utils.constants import BLOOB_LOGO_URL, DEV_GUILD_ID, DOCS_URL
from utils.setup import color, hybrid

FIELD_LIMIT = 1000
DESC_LIMIT = 4000


@dataclass
class GuidePage:
    name: str
    docs: str
    title: str
    body: str
    category: str  # important | security | server | misc


def _chunk_lines(lines: list[str], max_len: int = FIELD_LIMIT) -> list[str]:
    chunks: list[str] = []
    current: list[str] = []
    length = 0
    for line in lines:
        line_len = len(line) + 1
        if current and length + line_len > max_len:
            chunks.append("\n".join(current))
            current = [line]
            length = line_len
        else:
            current.append(line)
            length += line_len
    if current:
        chunks.append("\n".join(current))
    return chunks


def _chunk_text(text: str, max_len: int = DESC_LIMIT) -> list[str]:
    if len(text) <= max_len:
        return [text]
    parts: list[str] = []
    remaining = text
    while remaining:
        if len(remaining) <= max_len:
            parts.append(remaining)
            break
        split_at = remaining.rfind("\n\n", 0, max_len)
        if split_at < max_len // 2:
            split_at = remaining.rfind("\n", 0, max_len)
        if split_at < max_len // 2:
            split_at = max_len
        parts.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()
    return parts


GUIDE_PAGES: list[GuidePage] = [
    # ── Important ──────────────────────────────────────────────────
    GuidePage(
        name="Initial Setup",
        docs=f"{DOCS_URL}/security/moderation#overview",
        title="Initial Setup",
        category="important",
        body=(
            "**Initial Commands**\n"
            "The first commands you want to run are:\n"
            "`/settings jail` & `/settings mute`.\n\n"
            "`/settings jail`: Creates the `jailed` role and `#jailed` channel\n"
            "`/settings mute`: Creates three mute roles (`muted`, `imuted` and `rmuted`)\n\n"
            "**Mod logs**\n"
            "`/logs add #channel`: set where moderation actions are logged (pick the **Mod Actions** events), or `/logs forum #forum` for a post per kind of log.\n\n"
            "**Prefix**\n"
            "Server prefix is set to `,` by default. Use `,prefix set (symbol)` to change it."
        ),
    ),
    GuidePage(
        name="Common Errors & Questions",
        docs=f"{DOCS_URL}/common-issues/permissions",
        title="Common Errors & Questions",
        category="important",
        body=(
            "**Mute / lockdown not working?**\n"
            "Usually `@everyone` channel permissions are wrong.\n"
            "∙ Set **Send Messages** to **Neutral** (`/`) on the channel - not Allow.\n"
            "∙ Check server-wide role permissions for the member role.\n"
            "∙ Check role overrides on that channel.\n"
            "∙ If you use a custom member role: `,lockdown role (role)`\n\n"
            "**Bot left my server?**\n"
            "Usually inactivity or a blacklist. Reinvite from bloob.lol - settings are kept.\n"
            f"Docs: <{DOCS_URL}/common-issues/server-removal>\n\n"
            "**iOS dashboard issues**\n"
            f"<{DOCS_URL}/common-issues/ios-dash>"
        ),
    ),
    GuidePage(
        name="Helpful Tools & Links",
        docs=f"{DOCS_URL}/overview/introduction",
        title="Helpful Tools & Links",
        category="important",
        body=(
            f"**Docs:** <{DOCS_URL}>\n"
            "**Website / invite:** <https://bloob.lol>\n"
            "**Support:** <https://discord.gg/cupi>\n"
            "**Commands:** <https://cmds.bloob.lol/>\n\n"
            "**Useful starters**\n"
            "∙ `,help` - command list\n"
            "∙ `,prefix` - change prefix\n"
            "∙ `/settings` - server settings\n"
            "∙ `/logs menu` - logging setup\n"
            "∙ `/antinuke` - security modules\n"
            "∙ `,voicemaster setup` - temp voice channels"
        ),
    ),
    # ── Security ───────────────────────────────────────────────────
    GuidePage(
        name="Antinuke",
        docs=f"{DOCS_URL}/security/antinuke",
        title="Antinuke",
        category="security",
        body=(
            "Limits destructive moderator actions in a **rolling 1-minute window**, then auto-punishes.\n\n"
            "**How it works**\n"
            "1. bloob watches audit logs (and messages for @everyone pings)\n"
            "2. Each user's actions are counted per module\n"
            "3. If they exceed the limit → punishment runs\n\n"
            "**Punishments:** `strip` (default) · `kick` · `ban`\n\n"
            "**Settings panel**\n"
            "`/antinuke menu`\n\n"
            "**Enable a module**\n"
            "`/antinuke (module) on (limit 1-10) (strip/kick/ban)`\n"
            "Modules: `ban` · `kick` · `role` · `channel` · `webhook` · `everyone` · `permissions` · `vanity`\n\n"
            "**Whitelist trusted staff/bots**\n"
            "`/antinuke whitelist add (user)` · `/antinuke whitelist remove (user)`\n"
            "`/antinuke whitelist list` - view list\n\n"
            "**Security admins** (can change antinuke and antiraid)\n"
            "`/antinuke admin add (member)` · `/antinuke admin list`\n\n"
            "**Immune users:** server owner, fake owner, security admins, whitelisted users."
        ),
    ),
    GuidePage(
        name="Antiraid",
        docs=f"{DOCS_URL}/security/antiraid",
        title="Antiraid",
        category="security",
        body=(
            "Protects against raids and suspicious joins.\n\n"
            "**New account protection** - punishes accounts younger than 7 days\n"
            "`/antiraid newaccount on (kick/ban)`\n\n"
            "**Default avatar protection** - punishes accounts with no custom pfp\n"
            "`/antiraid avatar on kick`\n\n"
            "**Bot protection** - punishes users who add bots without being whitelisted\n"
            "`/antiraid botadd on ban`\n\n"
            "**Whitelist users who should invite bots**\n"
            "`/antiraid whitelist add (user)`\n"
            "`/antiraid whitelist list` - view list\n\n"
            "Whitelist trusted people **before** they invite bots."
        ),
    ),
    GuidePage(
        name="Enabling/Disabling",
        docs=f"{DOCS_URL}/security/command-access",
        title="Enabling / Disabling Commands",
        category="security",
        body=(
            "Control which commands/modules work in your server.\n\n"
            "**Disable a command** (leave out the channel for the whole server)\n"
            "`/access command disable (command) (channel)`\n\n"
            "**Re-enable a command**\n"
            "`/access command enable (command) (channel)`\n\n"
            "**Disable or re-enable a whole module**\n"
            "`/access module disable (module)` · `/access module enable (module)`\n\n"
            "**Restrict a command to a role**\n"
            "`/access restrict add (command) (role)`\n\n"
            f"Full overview: <{DOCS_URL}/security/overview>"
        ),
    ),
    GuidePage(
        name="Fake Permissions",
        docs=f"{DOCS_URL}/security/fake-permissions",
        title="Fake Permissions",
        category="security",
        body=(
            "Grant bloob command access **without** giving dangerous Discord permissions.\n\n"
            "**Add fake permissions to a role**\n"
            "`/access fakepermissions add (role) (permission)`\n"
            "Example: `/access fakepermissions add @Mod ban_members`\n\n"
            "**Remove fake permissions**\n"
            "`/access fakepermissions remove (role) (permission)`\n\n"
            "**List fake permissions**\n"
            "`/access fakepermissions list`\n\n"
            "**Fake owner (full co-owner access)**\n"
            "`/settings fakeowner (member)`\n"
            f"Docs: <{DOCS_URL}/security/fake-owner>"
        ),
    ),
    GuidePage(
        name="Filter",
        docs=f"{DOCS_URL}/security/filter",
        title="Filter",
        category="security",
        body=(
            "Block words, invites, and spam in chat.\n\n"
            "**Add a filtered word**\n"
            "`,filter add (word)`\n\n"
            "**Remove a word**\n"
            "`,filter remove (word)`\n\n"
            "**List filtered words**\n"
            "`,filter list`\n\n"
            "**Exempt roles/channels**\n"
            "`,filter exempt add (role/channel)`\n"
            "`,filter exempt remove (role/channel)`\n\n"
            "Staff with Manage Messages can bypass the filter."
        ),
    ),
    # ── Server ─────────────────────────────────────────────────────
    GuidePage(
        name="Autoresponders",
        docs=f"{DOCS_URL}/configuration/messages/responder",
        title="Autoresponders",
        category="server",
        body=(
            "Auto-reply when someone says a trigger word/phrase.\n\n"
            "**Create a responder**\n"
            "`/automation autoresponder add trigger:welc response:welcome to the server!`\n\n"
            "**Embed responses**\n"
            "`/automation autoresponder add trigger:welc response:{embed}$v{title: welcome}$v{description: glad you're here!}`\n\n"
            "**Options**\n"
            "Open `/automation autoresponder menu` and press ✏️ to set:\n"
            "∙ **Self Destruct** - delete the answer after X seconds\n"
            "∙ **Strict** - only reply to messages that are exactly the trigger\n"
            "∙ **Delete** - delete the trigger message\n"
            "∙ **Reply** - send the answer as a reply (turning it on turns Delete off)\n"
            "∙ **Allowed For** - limit it to some channels or roles\n\n"
            "**Manage**\n"
            "`/automation autoresponder menu` · `/automation autoresponder remove (trigger)`"
        ),
    ),
    GuidePage(
        name="Booster Roles",
        docs=f"{DOCS_URL}/configuration/roles/booster",
        title="Booster Roles",
        category="server",
        body=(
            "Let server boosters create and customize a personal role.\n\n"
            "**Setup baserole first**\n"
            "`/settings baserole (role)` - booster roles are placed below this role.\n"
            "bloob's role must be **above** the baserole.\n\n"
            "**Create a booster role**\n"
            "`,boosterrole create (name) (color)`\n\n"
            "**Share / unshare with others**\n"
            "`,boosterrole share (user)` · `,boosterrole unshare (user)`\n\n"
            "**Rename / recolor / delete**\n"
            "`,boosterrole rename (name)` · `,boosterrole color (hex)` · `,boosterrole color (hex) (hex)` · `,boosterrole delete`"
        ),
    ),
    GuidePage(
        name="Booster Messages",
        docs=f"{DOCS_URL}/configuration/messages/system",
        title="Booster Messages",
        category="server",
        body=(
            "Send a custom message when someone boosts your server.\n\n"
            "**Set the boost message**\n"
            "`,boost message (message)`\n"
            "Supports raw text, embeds, and [variables](https://wiki.bloob.lol/resources/scripting/variables).\n\n"
            "**Set the boost channel**\n"
            "`,boost channel (#channel)`\n\n"
            "**Preview / reset**\n"
            "`,boost message view` · `,boost message reset`"
        ),
    ),
    GuidePage(
        name="Counters",
        docs=f"{DOCS_URL}/configuration/setup",
        title="Counters",
        category="server",
        body=(
            "Display live member stats in channel/category names.\n\n"
            "**Add a counter**\n"
            "`,counter add (channel) (type)`\n"
            "Types include member count, bot count, boost count, etc.\n\n"
            "**List counters**\n"
            "`,counter list`\n\n"
            "**Remove a counter**\n"
            "`,counter remove (channel)`"
        ),
    ),
    GuidePage(
        name="Embed Creation",
        docs=f"{DOCS_URL}/resources/scripting/embeds",
        title="Embed Creation",
        category="server",
        body=(
            "Build rich embeds with bloob's embed code syntax.\n\n"
            "**Create & send an embed**\n"
            "`,embed create {embed}$v{title: Hello}$v{description: world}`\n\n"
            "**Variables**\n"
            "Use `{user.mention}`, `{guild.name}`, `{guild.icon}`, etc.\n"
            f"Full list: <{DOCS_URL}/resources/scripting/variables>\n\n"
            "**Containers (CV2 layouts)**\n"
            f"<{DOCS_URL}/resources/scripting/containers>"
        ),
    ),
    GuidePage(
        name="Levels",
        docs=f"{DOCS_URL}/configuration/level-rewards",
        title="Levels",
        category="server",
        body=(
            "**Getting Started**\n"
            "Before you run any commands, use `,levels unlock` - otherwise XP will **not** be tracked.\n"
            "∙ `,levels lock` - temporarily stop tracking XP.\n\n"
            "**Setting up roles to reward**\n"
            "Reward members with roles when they reach a level.\n"
            "∙ `,levels add (role) (level)` - add a level reward\n"
            "∙ `,levels remove (level)` - remove a reward\n"
            "∙ `,levels sync` - apply correct roles to everyone based on current XP\n\n"
            "**Stacking level roles**\n"
            "`,levels stackroles (on/off)` - keep all earned roles or only the highest.\n\n"
            "**Customizing level-up messages**\n"
            "∙ Message can be raw text or an embed with dynamic variables.\n"
            "∙ `,levels message (text or embed code)`\n"
            "∙ `,levels message reset` - restore default.\n\n"
            "**Setting where the message is sent**\n"
            "`,levels messagemode (option)`\n"
            "∙ `pm` - user's DMs\n"
            "∙ `context` - same channel where they gained XP (default)\n"
            "∙ `channel` - dedicated channel (set with `,levels channel #channel`)\n"
            "∙ `none` - disables level-up messages entirely\n\n"
            "**More level commands**\n"
            "∙ `,setlevel (member) (level)` - set a member's level\n"
            "∙ `,setxp (member) (amount)` - set a member's XP\n"
            "∙ `,levels setrate (multiplier)` - change XP gain rate\n"
            "∙ `,rank (user)` - view level & XP\n"
            "∙ `,levels leaderboard` - server leaderboard\n"
            "∙ `,levels roles` - view rewards & remaining XP needed\n"
            "∙ `,levels menu` - full setup dashboard\n"
            "∙ `,levels list` - all configured reward roles"
        ),
    ),
    GuidePage(
        name="Lock Ignore",
        docs=f"{DOCS_URL}/common-issues/permissions",
        title="Lock Ignore",
        category="server",
        body=(
            "Lock channels during raids or emergencies.\n\n"
            "**Lock / unlock current channel**\n"
            "`,lock` · `,unlock`\n\n"
            "**Lockdown a custom member role**\n"
            "`,lockdown role (role)` - use if you don't use `@everyone` as member role.\n\n"
            "**Ignore lockdown for roles/channels**\n"
            "`,lock ignore add (role/channel)`\n"
            "`,lock ignore remove (role/channel)`\n"
            "`,lock ignore list`\n\n"
            "Staff roles added to lock ignore can still talk during lockdown."
        ),
    ),
    GuidePage(
        name="Pagination",
        docs=f"{DOCS_URL}/resources/syntax",
        title="Pagination",
        category="server",
        body=(
            "Long command outputs (history, cases, lists) use **interactive pagination**.\n\n"
            "∙ Use the **arrow buttons** on the message to flip pages.\n"
            "∙ Works on mod history, warn lists, leaderboards, config lists, etc.\n"
            "∙ No extra setup required - built into bloob's list commands."
        ),
    ),
    GuidePage(
        name="Reaction Roles",
        docs=f"{DOCS_URL}/configuration/roles/reaction",
        title="Reaction Roles",
        category="server",
        body=(
            "Members self-assign roles by reacting to a message.\n\n"
            "**Add a reaction role**\n"
            "`,reactionrole add (message link) (emoji) (role)`\n"
            "Copy the message link via right-click → **Copy Message Link**.\n\n"
            "**Remove one reaction role**\n"
            "`,reactionrole remove (message link) (emoji)`\n\n"
            "**Remove all roles on a message**\n"
            "`,reactionrole removeall (message link)`\n\n"
            "**List / reset**\n"
            "`,reactionrole list` · `,reactionrole reset` (removes **all** server reaction roles)"
        ),
    ),
    GuidePage(
        name="Starboard/Clownboard",
        docs=f"{DOCS_URL}/configuration/starboard",
        title="Starboard / Clownboard",
        category="server",
        body=(
            "**Starboard** - reposts messages that get enough reactions.\n"
            "`,starboard channel (#channel)`\n"
            "`,starboard emoji ⭐` - reaction to track\n"
            "`,starboard threshold (number)` - minimum reactions needed\n"
            "`,starboard selfstar (on/off)` - allow self-starring\n\n"
            "**Clownboard** - same idea but for clown reactions.\n"
            "`,clownboard channel (#channel)`\n"
            "`,clownboard emoji 🤡`\n"
            f"Docs: <{DOCS_URL}/features/clownboard>"
        ),
    ),
    GuidePage(
        name="VoiceMaster",
        docs=f"{DOCS_URL}/configuration/voicemaster",
        title="VoiceMaster",
        category="server",
        body=(
            "Temporary voice channels members create by joining **Join to Create**.\n\n"
            "**Initial setup**\n"
            "`,voicemaster setup` - creates interface + join-to-create channels.\n"
            "Lock `#interface` so the button panel stays at the top.\n\n"
            "**Defaults for new VCs**\n"
            "`,voicemaster default name {user.name}'s vc`\n"
            "`,voicemaster default bitrate (8-384)`\n"
            "`,voicemaster default region (region)`\n"
            "`,voicemaster category (category)`\n\n"
            "**Member controls (interface buttons)**\n"
            "Lock/unlock · rename · limit · ghost · claim · kick · bitrate · region"
        ),
    ),
    GuidePage(
        name="Vanity Roles",
        docs=f"{DOCS_URL}/configuration/roles/vanity",
        title="Vanity Roles",
        category="server",
        body=(
            "Award roles when someone puts your server vanity in their status.\n\n"
            "**Requirements:** Server needs **Level 3** boosts for a custom vanity URL.\n\n"
            "**Enable vanity awards**\n"
            "`,vanity enable`\n\n"
            "**Add award roles**\n"
            "`,vanity role add (role)`\n\n"
            "**Notification channel**\n"
            "`,vanity channel (#channel)` - where claim messages are sent.\n\n"
            "**Custom claim message**\n"
            "`,vanity message (text)` - supports `{user.mention}`, embed code, etc."
        ),
    ),
    GuidePage(
        name="Welcome/Goodbye Messages",
        docs=f"{DOCS_URL}/configuration/messages/system",
        title="Welcome / Goodbye Messages",
        category="server",
        body=(
            "**Welcome messages**\n"
            "`,welcome channel (#channel)` - where join messages are sent.\n"
            "`,welcome message (message)` - text or embed code.\n"
            "`,welcome message view` · `,welcome message reset`\n\n"
            "**Goodbye messages**\n"
            "`,goodbye channel (#channel)`\n"
            "`,goodbye message (message)`\n\n"
            "**Variables**\n"
            "`{user.mention}` · `{user.name}` · `{guild.name}` · `{guild.member_count}`\n"
            f"Full list: <{DOCS_URL}/resources/scripting/variables>"
        ),
    ),
    GuidePage(
        name="Webhook Creation",
        docs=f"{DOCS_URL}/resources/scripting/embeds",
        title="Webhook Creation",
        category="server",
        body=(
            "Create webhooks to send messages as custom profiles.\n\n"
            "**Create a webhook**\n"
            "`,webhook create (name)`\n\n"
            "**List webhooks**\n"
            "`,webhook list`\n\n"
            "**Delete a webhook**\n"
            "`,webhook delete (name)`\n\n"
            "Useful for logging mirrors, announcements, or custom embed senders."
        ),
    ),
    GuidePage(
        name="Logging",
        docs=f"{DOCS_URL}/configuration/logging",
        title="Logging",
        category="server",
        body=(
            "Send server events to log channels, threads or forum posts.\n\n"
            "**Set up**\n"
            "`/logs menu`: every log group, with Add, Remove and Settings\n"
            "`/logs add (#channel)`: a new log group, then pick its events\n"
            "`/logs forum (#forum)`: one post per kind of log, Moderation included\n\n"
            "Settings ignore bots, roles, members and channels.\n"
            "Groups whose channel is deleted are removed automatically."
        ),
    ),
    # ── Misc ───────────────────────────────────────────────────────
    GuidePage(
        name="Spotify",
        docs=f"{DOCS_URL}/integrations/spotify",
        title="Spotify",
        category="misc",
        body=(
            "Control Spotify playback from Discord (Premium required for playback).\n\n"
            "**Connect your account**\n"
            "`,spotify login` - follow the link, authorize, then paste the code.\n"
            "`,spotify logout` - disconnect.\n\n"
            "**Playback**\n"
            "`,spotify play (query or member)` - play a track or what someone is listening to.\n"
            "`,spotify queue (query)` - add to queue.\n"
            "`,spotify pause` · `,spotify resume` · `,spotify skip` · `,spotify previous`\n\n"
            "**Now playing**\n"
            "`,spotify (user)` - show what a member is listening to."
        ),
    ),
    GuidePage(
        name="ChatGPT",
        docs=f"{DOCS_URL}/features/ai",
        title="ChatGPT / AI",
        category="misc",
        body=(
            "**Ask (Premium)**\n"
            "`,ask (question)` - get AI answers in chat.\n"
            "Reply to a voice message with `,ask` to transcribe & answer it.\n\n"
            "**Grok (Premium)**\n"
            "`,grok (question)` - Grok-powered responses.\n\n"
            "**Transcribe (Premium)**\n"
            "Reply to a voice message with `,transcribe`.\n\n"
            "**Background remover (Premium)**\n"
            "`,removebg (image)` - remove image backgrounds."
        ),
    ),
    GuidePage(
        name="TikTok",
        docs=f"{DOCS_URL}/integrations/social-notifications",
        title="TikTok",
        category="misc",
        body=(
            "Download and preview TikTok content on demand.\n\n"
            "**Download a TikTok**\n"
            "`,tiktok (url)` - repost/download video from a link.\n\n"
            "**Note:** TikTok upload notifications were removed (IP rate limits). "
            "On-demand lookup/download still works."
        ),
    ),
    GuidePage(
        name="YouTube",
        docs=f"{DOCS_URL}/integrations/social-notifications",
        title="YouTube",
        category="misc",
        body=(
            "**Search / lookup**\n"
            "`,youtube (query or url)`\n\n"
            "**Upload notifications (Premium)**\n"
            "`,youtube add (#channel) (youtube channel/url)`\n"
            "`,youtube remove (#channel) (target)`\n"
            "`,youtube list`\n\n"
            "**Custom notification message**\n"
            "`,youtube message (target) (message) --mention`\n"
            "`,youtube message view (target)`"
        ),
    ),
    GuidePage(
        name="Instagram",
        docs=f"{DOCS_URL}/integrations/social-notifications",
        title="Instagram",
        category="misc",
        body=(
            "Look up Instagram profiles, stories, and highlights on demand.\n\n"
            "**Profile lookup**\n"
            "`,instagram (username)` - profile info & recent posts.\n"
            "Aliases: `,ig` · `,insta`\n\n"
            "**Stories**\n"
            "`,instagram story (username)` - view active stories.\n\n"
            "**Highlights**\n"
            "`,instagram highlight (username)` - view highlight reels.\n\n"
            "**Note:** Instagram upload notifications were removed. On-demand commands still work."
        ),
    ),
]


CATEGORY_ORDER = ("important", "security", "server", "misc")
CATEGORY_TITLES = {
    "important": "Important Information",
    "security": "Security Setup",
    "server": "Server Setup",
    "misc": "Miscellaneous",
}


class Guide(commands.Cog):
    """Post the bloob setup directory into a channel (developers only)."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_check(self, ctx: commands.Context) -> bool:
        return await self.bot.is_owner(ctx.author)

    def _page_embeds(self, page: GuidePage) -> list[discord.Embed]:
        chunks = _chunk_text(page.body)
        result: list[discord.Embed] = []
        for i, chunk in enumerate(chunks):
            embed = discord.Embed(
                title=page.title if i == 0 else f"{page.title} (cont.)",
                description=chunk,
                color=color.default,
            )
            if i == 0:
                embed.set_author(name="bloob docs", icon_url=BLOOB_LOGO_URL)
                embed.set_footer(text="bloob setup guide")
            result.append(embed)
        return result

    async def _create_thread(
        self,
        channel: discord.TextChannel,
        page: GuidePage,
    ) -> discord.Thread:
        starter = await channel.send(f"📖 **{page.name}**")
        thread = await starter.create_thread(name=page.name[:100])
        page_embeds = self._page_embeds(page)
        for i, embed in enumerate(page_embeds):
            items = embed_items(embed)
            if i == len(page_embeds) - 1:
                button = discord.ui.Button(label="Open Docs", style=discord.ButtonStyle.link, url=page.docs)
                items += [discord.ui.Separator(), discord.ui.ActionRow(button)]
            await thread.send(view=layout_view(*items), allowed_mentions=ALLOWED_MENTIONS)
        return thread

    def _directory_embed(self, guild_id: int, threads_by_name: dict[str, discord.Thread]) -> discord.Embed:
        fields: dict[str, list[str]] = {k: [] for k in CATEGORY_ORDER}
        for page in GUIDE_PAGES:
            thread = threads_by_name.get(page.name)
            if not thread:
                continue
            jump = f"https://discord.com/channels/{guild_id}/{thread.id}"
            fields[page.category].append(f"> [{page.name}]({jump})")

        directory = discord.Embed(color=color.default)
        directory.set_author(name="Server Setup Directory", icon_url=BLOOB_LOGO_URL)
        for key in CATEGORY_ORDER:
            lines = fields[key]
            if not lines:
                continue
            chunks = _chunk_lines(lines)
            for i, chunk in enumerate(chunks):
                name = CATEGORY_TITLES[key] if i == 0 else f"{CATEGORY_TITLES[key]} (cont.)"
                directory.add_field(name=name, value=chunk, inline=False)
        return directory

    @hybrid.command(
        name="guide",
        description="Post the server setup directory + doc threads (developers only)",
        syntax="/guide (channel id)",
        example="/guide 123456789012345678",
        permission="Developer",
    )
    @app_commands.guilds(DEV_GUILD_ID)
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(channel_id="Target text channel ID")
    @commands.is_owner()
    async def guide(self, ctx: commands.Context, channel_id: str):
        if not channel_id or not channel_id.isdigit():
            return await embeds.warn(ctx, "Provide a **channel id** - `,guide (channel id)`")

        target = self.bot.get_channel(int(channel_id))
        if target is None:
            try:
                target = await self.bot.fetch_channel(int(channel_id))
            except discord.HTTPException:
                return await embeds.warn(ctx, "Couldn't find that **channel**")

        if not isinstance(target, discord.TextChannel):
            return await embeds.warn(ctx, "Channel must be a **text channel**")

        status = await embeds.default(ctx, f"Building guide in {target.mention}… this may take a minute")

        threads_by_name: dict[str, discord.Thread] = {}
        for page in GUIDE_PAGES:
            try:
                thread = await self._create_thread(target, page)
                threads_by_name[page.name] = thread
            except discord.HTTPException as exc:
                await embeds.warn(
                    ctx,
                    f"Failed creating thread **{page.name}**: `{exc}`",
                    message=status,
                )
                return
            await asyncio.sleep(0.6)

        await target.send(
            view=layout_view(*embed_items(self._directory_embed(target.guild.id, threads_by_name))),
            allowed_mentions=ALLOWED_MENTIONS,
        )
        return await embeds.success(
            ctx,
            f"Guide posted in {target.mention} with **{len(threads_by_name)}** threads",
            message=status,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(Guide(bot), guild=discord.Object(id=DEV_GUILD_ID))
