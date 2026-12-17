"""Canonical command categories shared by the Discord bot and the website.

This module uses only the Python standard library so both runtime cogs
(``utils/modules.py``, ``commands/information/help.py``) and static scripts
(``scripts/cmds.py``) can import it without requiring ``discord.py``.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class CategoryDef:
    id: str
    title: str
    section: str
    desc: str


SECTIONS: tuple[tuple[str, tuple[CategoryDef, ...]], ...] = (
    (
        "Server Management",
        (
            CategoryDef(
                id="server_setup",
                title="Server Setup",
                section="Server Management",
                desc="Server configuration, triggers, logs, greetings, backups, and customization.",
            ),
            CategoryDef(
                id="roles",
                title="Roles",
                section="Server Management",
                desc="Auto-roles, booster roles, button roles, dropdown roles, and reaction roles.",
            ),
            CategoryDef(
                id="community",
                title="Community",
                section="Server Management",
                desc="Confessions, giveaways, levels, starboards, polls, suggestions, and tags.",
            ),
            CategoryDef(
                id="tickets",
                title="Tickets",
                section="Server Management",
                desc="Support ticket panels, channels, and staff workflows.",
            ),
            CategoryDef(
                id="voicemaster",
                title="VoiceMaster",
                section="Server Management",
                desc="Temporary voice channels with owner controls and permissions.",
            ),
        ),
    ),
    (
        "Moderation & Security",
        (
            CategoryDef(
                id="moderation",
                title="Moderation",
                section="Moderation & Security",
                desc="Bans, kicks, timeouts, jails, purges, channel locks, and case history.",
            ),
            CategoryDef(
                id="security",
                title="Security",
                section="Moderation & Security",
                desc="Antinuke, antiraid, fake permissions, and module/command access controls.",
            ),
        ),
    ),
    (
        "Music",
        (
            CategoryDef(
                id="music",
                title="Music",
                section="Music",
                desc="Play tracks, manage queues, lyrics, and voice playback controls.",
            ),
            CategoryDef(
                id="lastfm",
                title="Last.fm",
                section="Music",
                desc="Last.fm scrobbling, now playing, leaderboards, and music stats.",
            ),
        ),
    ),
    (
        "Integrations",
        (
            CategoryDef(
                id="social_feeds",
                title="Social Feeds",
                section="Integrations",
                desc="TikTok, social reposts, and cross-server phone integrations.",
            ),
            CategoryDef(
                id="search_lookup",
                title="Search & Lookup",
                section="Integrations",
                desc="Web search, AI ask, dictionaries, weather, crypto, GitHub, Roblox, and Valorant.",
            ),
        ),
    ),
    (
        "Fun & Utility",
        (
            CategoryDef(
                id="fun_games",
                title="Fun & Games",
                section="Fun & Utility",
                desc="Economy, businesses, games, family, marriage, and roleplay commands.",
            ),
            CategoryDef(
                id="media",
                title="Media",
                section="Fun & Utility",
                desc="Image tools, emojis, stickers, screenshots, and colour utilities.",
            ),
            CategoryDef(
                id="info",
                title="Info",
                section="Fun & Utility",
                desc="Server info, user info, invites, permissions, ping, and help.",
            ),
            CategoryDef(
                id="personal",
                title="Personal",
                section="Fun & Utility",
                desc="AFK status, avatars, banners, timezones, reminders, and personal prefixes.",
            ),
            CategoryDef(
                id="utility",
                title="Utility",
                section="Fun & Utility",
                desc="Snipes, calculators, and everyday server helpers.",
            ),
        ),
    ),
)

ALL_CATEGORIES: tuple[CategoryDef, ...] = tuple(cat for _, cats in SECTIONS for cat in cats)
CATEGORY_BY_ID: dict[str, CategoryDef] = {cat.id: cat for cat in ALL_CATEGORIES}

# Map (source folder, module/file stem) -> canonical category id.
# Checked in order: (folder, stem), (folder, package), then folder fallback.
_BY_FILE: dict[tuple[str, str], str] = {
    # Server Management -> Server Setup
    ("customize", "customize"): "server_setup",
    ("server", "antiselfreact"): "server_setup",
    ("server", "autoreact"): "server_setup",
    ("server", "autoresponder"): "server_setup",
    ("server", "backup"): "server_setup",
    ("server", "buttonresponse"): "server_setup",
    ("server", "filter"): "server_setup",
    ("server", "firstmessage"): "server_setup",
    ("server", "greet"): "server_setup",
    ("server", "guild"): "server_setup",
    ("server", "honeypot"): "server_setup",
    ("server", "imgonly"): "server_setup",
    ("server", "logs"): "server_setup",
    ("server", "prefix"): "server_setup",
    ("server", "reaction"): "server_setup",
    ("server", "stats"): "server_setup",
    ("server", "stickymessage"): "server_setup",
    ("utility", "alias"): "server_setup",
    ("utility", "embeds"): "server_setup",
    ("utility", "topcommand"): "server_setup",
    # Server Management -> Roles
    ("server", "autorole"): "roles",
    ("server", "badge"): "roles",
    ("server", "boosterrole"): "roles",
    ("server", "boostlost"): "roles",
    ("server", "buttonrole"): "roles",
    ("server", "dropdownrole"): "roles",
    ("server", "reactionrole"): "roles",
    ("server", "role"): "roles",
    # Server Management -> Community
    ("fun", "confession"): "community",
    ("information", "birthday"): "community",
    ("server", "bumpreminder"): "community",
    ("server", "clownboard"): "community",
    ("server", "giveaways"): "community",
    ("server", "levels"): "community",
    ("server", "revive"): "community",
    ("server", "starboard"): "community",
    ("utility", "poll"): "community",
    ("utility", "spotlight"): "community",
    ("utility", "suggest"): "community",
    ("utility", "tag"): "community",
    # Server Management -> Tickets
    ("server", "ticket"): "tickets",
    # Server Management -> VoiceMaster
    ("server", "voicemaster"): "voicemaster",
    # Music -> Music / Last.fm
    ("music", "shazam"): "music",
    ("utility", "lyrics"): "music",
    ("social", "lastfm"): "lastfm",
    # Integrations -> Social Feeds / Search & Lookup
    ("social", "tiktok"): "social_feeds",
    ("fun", "phone"): "social_feeds",
    ("information", "ask"): "search_lookup",
    ("social", "github"): "search_lookup",
    ("social", "roblox"): "search_lookup",
    ("social", "valorant"): "search_lookup",
    ("utility", "crypto"): "search_lookup",
    ("utility", "define"): "search_lookup",
    ("utility", "google"): "search_lookup",
    ("utility", "image"): "search_lookup",
    ("utility", "urban"): "search_lookup",
    ("utility", "weather"): "search_lookup",
    # Fun & Utility -> Fun & Games
    ("fun", "economy"): "fun_games",
    ("fun", "family"): "fun_games",
    ("fun", "games"): "fun_games",
    ("fun", "marry"): "fun_games",
    ("fun", "roleplay"): "fun_games",
    ("fun", "truthdare"): "fun_games",
    ("utility", "useful"): "fun_games",
    # Fun & Utility -> Media
    ("media", "klipy"): "media",
    ("media", "media"): "media",
    ("utility", "color"): "media",
    ("utility", "emoji"): "media",
    ("utility", "hex"): "media",
    ("utility", "screenshot"): "media",
    ("utility", "steal"): "media",
    ("utility", "sticker"): "media",
    ("utility", "transparent"): "media",
    ("utility", "yoink"): "media",
    # Fun & Utility -> Info
    ("information", "gnames"): "info",
    ("information", "guildbanner"): "info",
    ("information", "guildicon"): "info",
    ("information", "guildsplash"): "info",
    ("information", "help"): "info",
    ("information", "information"): "info",
    ("information", "invites"): "info",
    ("information", "joined"): "info",
    ("information", "permissions"): "info",
    ("information", "whois"): "info",
    # Fun & Utility -> Personal
    ("information", "afk"): "personal",
    ("information", "names"): "personal",
    ("information", "profile"): "personal",
    ("information", "timezone"): "personal",
    ("server", "selfprefix"): "personal",
    ("utility", "remind"): "personal",
    ("utility", "selfalias"): "personal",
    # Fun & Utility -> Utility
    ("utility", "calculate"): "utility",
    ("utility", "snipe"): "utility",
}

_BY_FOLDER: dict[str, str] = {
    "customize": "server_setup",
    "server": "server_setup",
    "moderation": "moderation",
    "security": "security",
    "music": "music",
    "social": "social_feeds",
    "fun": "fun_games",
    "media": "media",
    "information": "info",
    "utility": "utility",
}

# Friendly normalized aliases accepted by /disablemodule and /enablemodule.
CATEGORY_ALIASES: dict[str, str] = {
    "serversetup": "server_setup",
    "roles": "roles",
    "community": "community",
    "tickets": "tickets",
    "voicemaster": "voicemaster",
    "moderation": "moderation",
    "security": "security",
    "music": "music",
    "lastfm": "lastfm",
    "socialfeeds": "social_feeds",
    "searchlookup": "search_lookup",
    "searchandlookup": "search_lookup",
    "fungames": "fun_games",
    "funandgames": "fun_games",
    "media": "media",
    "info": "info",
    "personal": "personal",
    "utility": "utility",
}


def category_for(folder: str, stem: str, package: str | None = None) -> CategoryDef:
    """Resolve a command's source location to its canonical CategoryDef."""
    f = (folder or "").lower()
    s = (stem or "").lower()
    p = (package or "").lower() if package else ""

    cat_id = _BY_FILE.get((f, s))
    if not cat_id and p:
        cat_id = _BY_FILE.get((f, p))
    if not cat_id:
        cat_id = _BY_FOLDER.get(f, "utility")
    return CATEGORY_BY_ID[cat_id]
