"""
Bot Constants - Emotes, Colors, and Utilities
"""

from __future__ import annotations

import discord
from handlers.decorators import command, group, hybrid, slash  # noqa: F401


class emote:
    # Status emotes. Each one goes with a colour in `color` below:
    # bloob/info/cooldown/wait have no colour, deny is red, warn is yellow, approve is green.
    approve = "<:fixed:1577978461861970022>"
    warn = "<:warning:1577978486058917980>"
    deny = "<:deny:1577978490165137428>"
    info = "<:information:1578341178695352370>"
    cooldown = "<:cooldown:1578345185174229065>"
    wait = cooldown
    bloob = "<:blob:1578341162136113263>"

    # New set (bloob server emojis)
    new = "<:new:1577978465867530331>"
    announce = "<:announce:1577978453586747392>"
    premium = "<:Premium:1577978457521127425>"
    tag = "<:tag:1577978493818642513>"
    security = "<:security:1577978469936009327>"
    update = "<:update:1577978481734717522>"
    bloob_ai = "<:bloobAI:1578335207444971591>"

    beg = "<:beg:1578347067137327196>"
    bloobcoins = "<:bloobcoin:1578347063140286467>"
    # /help menu and the "thanks for adding" message
    category = "<:tools:1577978475455848579>"
    reminder = "<:reminder:1578341184047292527>"
    giveaways = "<:gift:1578341172630265976>"

    # On/off state of a feature or module (status lines, panel toggles).
    enabled = "<:enabled:1577984004211212360>"
    disabled = "<:disabled:1577984008325828708>"
    # Settings panels (/<feature> menu): the header toggle and row edit buttons.
    toggle_on = enabled
    toggle_off = disabled
    pencil = "<:pencil:1565862047386832937>"
    # Snipe cards: heading icon and the page controls
    snipe = "<:target:1578341188606627922>"
    nav_left = "<:left:1575977234315874454>"
    nav_right = "<:right:1575977251055345664>"
    nav_page = "<:page:1575977275323588880>"
    nav_cancel = "<:cancel:1575977290389790771>"
    # Heading icon of every ranked list (levels, invites, voice, economy, top commands)
    leaderboard = "<:trophy:1578341181249683517>"
    # Link button to a bloob.lol template (events/template_feed.py)
    visit = "<:share:1578009516161896458>"
    # Heading icon of every settings panel (/<feature> menu)
    overview = bloob
    # Server log card headings (bleed's log icons, in the bloob server)
    log_message = "<:log_message:1577975798856548373>"
    log_member = "<:log_member:1577975802903924786>"
    log_channel = "<:log_channel:1577975805940596846>"
    log_invite = "<:log_invite:1577975808910172272>"
    log_emoji = "<:log_emoji:1577975811871346692>"
    log_voice = "<:log_voice:1577975815189172324>"
    # bloob's own logs (logs server 1577757758479143075; also in scripts/logcard.py)
    log_join = "<:log_join:1580890400577552396>"
    log_leave = "<:log_leave:1580890403861958696>"
    log_stats = "<:log_stats:1580890397276774520>"

    # Music (music player cards and controls)
    music = "<:music:1576266809269813300>"
    music_rewind = "<:rewind:1576266839632126073>"
    music_pause = "<:pause:1576267011330281623>"
    music_resume = "<:play:1576266978564378654>"
    music_forward = "<:fastforward:1576266855461425292>"
    music_skip = "<:skip:1576266877792157787>"
    music_loop = "<:loop:1576266900474831193>"
    music_skipto = nav_page
    music_history = "<:history:1576266942388371829>"
    music_trash = "<:bin:1576266922822078574>"

    # VoiceMaster panel emotes (Bloob Application Emojis)
    vm_unlocked = "<:unlock:1575857169755017236>"
    vm_locked = "<:lock:1575857152290066562>"
    vm_rename = "<:rename:1575857373019508949>"
    vm_ghost = "<:hide:1575857353679708231>"
    vm_unghost = "<:unhide:1575857243105271898>"
    vm_claim = "<:claim:1575857393441574993>"
    vm_increase = "<:increase:1575857410168328333>"
    vm_decrease = "<:decrease:1575857425007779913>"
    vm_delete = "<:delete:1575857440208195584>"

    # AFK emotes
    sleep = "<:sleep:1578341169983787090>"
    wave = "\U0001f44b"

    # Family & marriage
    heartbreak = "<:heartbreak:1578341175457484801>"
    unanswered = "<:unanswered:1578341191039328351>"
    child = "<:child:1578341164518744177>"
    family = "<:family:1578341167458820116>"


WEBSITE_URL = "https://bloob.lol"
BLOOB_LOGO_URL = f"{WEBSITE_URL}/brand/bloob_logo.png"
DOCS_URL = "https://wiki.bloob.lol"
SUPPORT_INVITE_URL = "https://discord.gg/cupi"

# Bloob support guild + roles (used by premium sync / auto-assign on join)
# .env (BLOOB_GUILD_ID, PREMIUM_ROLE_ID, CUSTOMISER_ROLE_ID) overrides these defaults.
BLOOB_GUILD_ID = 1534940862159651018
DEV_GUILD_ID = 1534940862159651018
SUPPORT_GUILD_IDS = (1534940862159651018, 1544967374845906964)
# Boosting one of these servers (the owner's own) gives premium for as long as the boost lasts (services/system.py).
PREMIUM_BOOST_GUILD_IDS = (1313076608285933608,)
# The community server (discord.gg/cupi): bloob.lol users are added to it and get the status role there.
COMMUNITY_GUILD_ID = 1313076608285933608
PREMIUM_ROLE_ID = 1575845242647879760
# Every role that counts as premium: the current one plus the old support-server roles.
PREMIUM_ROLE_IDS = (1575845242647879760, 1546624464010350622, 1551974916763684954)
CUSTOMISER_ROLE_ID = 1575847094676230146
# Given in the community server to everyone who uses bloob.lol's status (events/status_role.py).
STATUS_ROLE_ID = 1580909718711443576
# Its name keeps the number of bloob.lol status accounts (events/status_count.py).
STATUS_COUNT_CHANNEL_ID = 1580895716539109476
# One stats card, edited every 10 minutes (events/stats_card.py; logs server)
STATS_CHANNEL_ID = 1580888299642552380
# Every bloob.lol template is posted here, one every 2 minutes (events/template_feed.py)
TEMPLATE_CHANNEL_ID = 1580951198083846166
# #ask in the community server, mirrored with bloob.lol's Forum (events/forum_sync.py; FORUM_CHANNEL_ID in tools/status/server/src/forum.ts)
FORUM_CHANNEL_ID = 1580999799610810509


def premium_role_ids(bot) -> set[int]:
    """Premium role IDs: PREMIUM_ROLE_ID from .env plus PREMIUM_ROLE_IDS."""
    configured = getattr(getattr(bot, "config", None), "premium_role_id", None)
    return {rid for rid in (configured, *PREMIUM_ROLE_IDS) if rid}


# Developer log channels (threads work too). .env overrides these defaults:
# ERROR_LOG_CHANNEL_ID, REPORT_LOG_CHANNEL_ID, GUILD_LOG_CHANNEL.
ERROR_LOG_CHANNEL_ID = 1575839488423501864  # traceback errors
REPORT_LOG_CHANNEL_ID = 1575846632937750608  # phone (/call) reports
GUILD_LOG_CHANNEL_ID = 1580887874746851368  # bloob added to / removed from a server (logs server)


class color:
    # bloob's cards have no colour. These names stay so older call sites keep working;
    # the only colours left are a server's own /customize colour and colours that belong to the content (roles, hex).
    default = None
    deny = None
    warn = None
    success = None
    timezone = None
    music = None
    spotify = None
    lastfm = None

    approve = success
    info = default
    cooldown = default
    wait = default
    loading = default
    cream = None
    crash = None
    guild_join = None
    guild_leave = None


async def safe_fetch_message(channel, message_id: int):
    """
    Safely fetch a message by ID with proper error handling.
    Returns the message if found, None otherwise.
    """
    try:
        return await channel.fetch_message(message_id)
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        return None


# Reply button configuration and options parser
REPLY_PREFIX = "bloob:reply:"
LIMIT_REPLY = 100 - len(REPLY_PREFIX)


def reply_options(text: str | None) -> list[str]:
    return [part.strip() for part in (text or "").split(",") if part.strip()]
