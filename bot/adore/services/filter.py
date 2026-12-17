"""bloob's filters, all run by Discord AutoMod (bloob doesn't read messages).

Each filter is one AutoMod rule bloob makes and finds again by its name. The rule
holds whether the filter is on, the channels it's off in and its exempt roles.
``guilds.filter_config`` keeps what AutoMod can't: the punishment bloob adds
after a blocked message, the timeout length, the threshold, and the Name Filter.
Every blocked message also gives the member a strike (``guild_filter_points``), and
``filter_config["strikes"]`` holds the strike settings and levels (what happens at N strikes).
The Links filter's allowed sites and the Regex filter's patterns live on their AutoMod rules.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import timedelta

import discord
from database.models._sql import decode_json
from utils.duration import format_duration

WORD_RULE = "Bloob Word Filter"
MAX_WORDS = 1000
MAX_OFF_CHANNELS = 50
MAX_EXEMPT_ROLES = 20
MAX_PATTERNS = 10  # Discord's limit of regex patterns on one rule
MAX_ALLOWED = 100  # Discord's limit of allow-list entries on a keyword rule

PUNISHMENTS = {"delete": "Delete", "timeout": "Timeout", "kick": "Kick", "ban": "Ban"}
# The Discord permission bloob needs for each punishment past deleting the message.
PUNISHMENT_PERMS = {"timeout": "moderate_members", "kick": "kick_members", "ban": "ban_members"}
DEFAULT_TIMEOUT = 600
MAX_TIMEOUT = int(timedelta(days=28).total_seconds())

EMOJI = r"(?:<a?:\w+:\d+>|\p{Extended_Pictographic})"


@dataclass(frozen=True)
class FilterType:
    key: str
    name: str
    rule: str
    trigger: discord.AutoModRuleTriggerType
    pattern: str | None = None  # regex; {n} becomes {threshold}
    limit: tuple[int, int, int] | None = None  # low, high, default
    limit_hint: str | None = None


KEYWORD = discord.AutoModRuleTriggerType.keyword

TYPES: dict[str, FilterType] = {
    t.key: t
    for t in (
        FilterType("words", "Words", WORD_RULE, KEYWORD),
        FilterType(
            "invites",
            "Invites",
            "Bloob Invite Filter",
            KEYWORD,
            r"(?i)(?:discord(?:app)?\.(?:gg|com/invite|me)|dsc\.gg)/[a-z0-9-]+",
        ),
        FilterType("links", "Links", "Bloob Link Filter", KEYWORD, r"(?i)https?://\S+"),
        FilterType("spam", "Spam", "Bloob Spam Filter", discord.AutoModRuleTriggerType.spam),
        FilterType(
            "massmention",
            "Mass Mention",
            "Bloob Mention Filter",
            discord.AutoModRuleTriggerType.mention_spam,
            limit=(1, 50, 5),
            limit_hint="Mentions allowed in one message",
        ),
        FilterType(
            "caps",
            "Caps",
            "Bloob Caps Filter",
            KEYWORD,
            r"(?:[A-Z][^a-z]*){n}",
            limit=(5, 50, 15),
            limit_hint="Capital letters in a row it takes",
        ),
        FilterType(
            "emoji",
            "Emoji",
            "Bloob Emoji Filter",
            KEYWORD,
            r"(?s)(?:" + EMOJI + r".*?){n}",
            limit=(3, 20, 8),
            limit_hint="Emoji in one message it takes",
        ),
        FilterType(
            "spoilers",
            "Spoilers",
            "Bloob Spoiler Filter",
            KEYWORD,
            r"(?s)(?:\|\|.+?\|\|.*?){n}",
            limit=(2, 20, 5),
            limit_hint="Spoilers in one message it takes",
        ),
        # The server's own patterns, added on the dashboard
        FilterType("regex", "Regex", "Bloob Regex Filter", KEYWORD),
    )
}
RULE_TYPES = {t.rule: t.key for t in TYPES.values()}

NAME_DEFAULT = {"enabled": False, "words": True, "dehoist": True, "name": "Moderated Nickname"}
# Characters in front of a name that push it to the top of the member list.
HOIST = re.compile(r"^[^\w]+")


def type_config(data: dict, key: str) -> dict:
    ftype = TYPES[key]
    stored = (decode_json(data.get("filter_config"), {}) or {}).get(key) or {}
    config = {"punishment": "delete", "duration": DEFAULT_TIMEOUT, **stored}
    if ftype.limit:
        config.setdefault("limit", ftype.limit[2])
    return config


def name_config(data: dict) -> dict:
    return {**NAME_DEFAULT, **((decode_json(data.get("filter_config"), {}) or {}).get("names") or {})}


async def save_config(bot, guild_id: int, key: str, **changes) -> None:
    data = await bot.guildsdb.get(str(guild_id)) or {}
    config = decode_json(data.get("filter_config"), {}) or {}
    config[key] = {**(config.get(key) or {}), **changes}
    await bot.guildsdb.update(str(guild_id), filter_config=config)


def punishment_text(config: dict) -> str:
    name = PUNISHMENTS.get(config.get("punishment"), "Delete")
    if config.get("punishment") == "timeout":
        return f"{name} {format_duration(timedelta(seconds=int(config.get('duration') or DEFAULT_TIMEOUT)))}"
    return name


def describe_type(key: str, rule: discord.AutoModRule | None, config: dict) -> str:
    """One line for a filter: Off, or On with its threshold and punishment."""
    if rule is None or not rule.enabled:
        return "Off"
    ftype = TYPES[key]
    parts = ["On"]
    if ftype.limit:
        parts.append(f"threshold {config['limit']}")
    parts.append(punishment_text(config))
    if rule.exempt_channel_ids:
        count = len(rule.exempt_channel_ids)
        parts.append(f"off in {count} channel{'s' if count != 1 else ''}")
    return " · ".join(parts)


def trigger(
    ftype: FilterType, limit: int | None, words: list[str] | None = None, allow: list[str] | None = None
) -> discord.AutoModTrigger:
    """``allow`` is the rule's allow list (the Links filter's allowed sites), kept when the trigger is rebuilt."""
    if ftype.key == "words":
        return discord.AutoModTrigger(type=KEYWORD, keyword_filter=words or [])
    if ftype.trigger == discord.AutoModRuleTriggerType.mention_spam:
        return discord.AutoModTrigger(type=ftype.trigger, mention_limit=limit, mention_raid_protection=False)
    if ftype.pattern:
        return discord.AutoModTrigger(
            type=KEYWORD, regex_patterns=[ftype.pattern.replace("{n}", f"{{{limit}}}")], allow_list=allow or []
        )
    return discord.AutoModTrigger(type=ftype.trigger)


async def bloob_rules(guild: discord.Guild) -> dict[str, discord.AutoModRule]:
    """bloob's filter rules in this server, by filter key."""
    rules = await guild.fetch_automod_rules()
    return {RULE_TYPES[rule.name]: rule for rule in rules if rule.name in RULE_TYPES}


def refused(error: discord.HTTPException) -> str:
    return f"Discord refused the AutoMod rule: {error.text or error}"


async def turn_on(guild: discord.Guild, key: str, limit: int | None, rules: dict) -> str | None:
    """Make or switch on the filter's rule. Returns a reason when Discord refuses."""
    ftype = TYPES[key]
    rule = rules.get(key)
    if rule is None and key == "regex":
        return "Add a regex pattern on the dashboard first"
    try:
        if rule is not None:
            changes = {"enabled": True}
            if ftype.limit or ftype.pattern:
                changes["trigger"] = trigger(ftype, limit, allow=rule.trigger.allow_list)
            await rule.edit(**changes, reason="bloob filter turned on")
            return None
        exempt: dict[int, discord.Object] = {}
        for other in rules.values():
            for role_id in other.exempt_role_ids:
                exempt[role_id] = discord.Object(role_id)
        await guild.create_automod_rule(
            name=ftype.rule,
            event_type=discord.AutoModRuleEventType.message_send,
            trigger=trigger(ftype, limit),
            actions=[discord.AutoModRuleAction(type=discord.AutoModRuleActionType.block_message)],
            enabled=True,
            exempt_roles=list(exempt.values())[:MAX_EXEMPT_ROLES],
            reason="bloob filter turned on",
        )
    except discord.HTTPException as error:
        return refused(error)
    return None


async def set_limit(rule: discord.AutoModRule | None, key: str, limit: int) -> str | None:
    if rule is None:
        return None
    try:
        await rule.edit(
            trigger=trigger(TYPES[key], limit, allow=rule.trigger.allow_list), reason="bloob filter threshold changed"
        )
    except discord.HTTPException as error:
        return refused(error)
    return None


# ----------------------------------------------------------------------
# Strikes
# ----------------------------------------------------------------------

# enabled: count strikes at all; max: the most a member holds; expire: hours without a new strike before they
# clear (0 keeps them); levels: [{"at": strikes, "action": timeout|kick|ban, "duration": seconds}]
STRIKE_DEFAULT = {"enabled": True, "max": 100, "expire": 0, "levels": []}
STRIKE_ACTIONS = ("timeout", "kick", "ban")


def strike_config(data: dict) -> dict:
    return {**STRIKE_DEFAULT, **((decode_json(data.get("filter_config"), {}) or {}).get("strikes") or {})}


# true while a member's strikes haven't expired ($3 is the expiry in hours)
LIVE = "($3 = 0 OR updated_at IS NULL OR updated_at > NOW() - make_interval(hours => $3))"


async def add_point(bot, guild_id: int, user_id: int, config: dict) -> tuple[int, int]:
    """Give a strike, up to the most allowed. Returns the strikes before and after."""
    await bot.guildsdb.ensure(str(guild_id))
    expire = int(config.get("expire") or 0)
    before = await bot.pg.fetchval(
        f"SELECT points FROM guild_filter_points WHERE guild_id = $1 AND user_id = $2 AND {LIVE}",
        guild_id,
        user_id,
        expire,
    )
    before = int(before or 0)
    after = min(before + 1, max(int(config.get("max") or STRIKE_DEFAULT["max"]), 1))
    await bot.pg.execute(
        """INSERT INTO guild_filter_points (guild_id, user_id, points, updated_at) VALUES ($1, $2, $3, NOW())
           ON CONFLICT (guild_id, user_id) DO UPDATE SET points = $3, updated_at = NOW()""",
        guild_id,
        user_id,
        after,
    )
    return before, after


def strike_level(config: dict, before: int, after: int) -> dict | None:
    """The level a member just reached, if any."""
    if after <= before:
        return None
    return next((level for level in config.get("levels") or [] if level.get("at") == after), None)


async def get_points(bot, guild_id: int, user_id: int, expire: int = 0) -> int:
    value = await bot.pg.fetchval(
        f"SELECT points FROM guild_filter_points WHERE guild_id = $1 AND user_id = $2 AND {LIVE}",
        guild_id,
        user_id,
        int(expire or 0),
    )
    return int(value or 0)


async def clear_points(bot, guild_id: int, user_id: int, amount: int | None) -> int:
    """Remove ``amount`` strikes (all when None). Returns what's left."""
    if amount is None:
        await bot.pg.execute("DELETE FROM guild_filter_points WHERE guild_id = $1 AND user_id = $2", guild_id, user_id)
        return 0
    left = await bot.pg.fetchval(
        """UPDATE guild_filter_points SET points = GREATEST(points - $3, 0)
           WHERE guild_id = $1 AND user_id = $2 RETURNING points""",
        guild_id,
        user_id,
        amount,
    )
    return int(left or 0)


# ----------------------------------------------------------------------
# Name Filter
# ----------------------------------------------------------------------


def clean_name(name: str, words: list[str], config: dict) -> str | None:
    """The name to give someone called ``name``, or None when it's fine."""
    if config.get("words"):
        lowered = name.lower()
        if any(word and word in lowered for word in words):
            return config.get("name") or NAME_DEFAULT["name"]
    if config.get("dehoist"):
        stripped = HOIST.sub("", name)
        if stripped != name:
            return stripped[:32] or config.get("name") or NAME_DEFAULT["name"]
    return None


def keyword_words(rule: discord.AutoModRule | None) -> list[str]:
    """The word rule's keywords as plain text (AutoMod's ``*`` wildcards dropped)."""
    if rule is None:
        return []
    return [word.strip("*").lower() for word in rule.trigger.keyword_filter]


def _keyword_pattern(keyword: str) -> re.Pattern | None:
    """An AutoMod keyword as a regex: whole words, ``*`` at either end lets the word go on."""
    core = keyword.strip("*").strip()
    if not core:
        return None
    start = "" if keyword.startswith("*") else r"(?<!\w)"
    end = "" if keyword.endswith("*") else r"(?!\w)"
    return re.compile(start + re.escape(core) + end, re.IGNORECASE)


def _rule_blocks(rule: discord.AutoModRule, text: str) -> bool:
    trigger = rule.trigger
    allowed = [p for p in map(_keyword_pattern, trigger.allow_list or []) if p]
    for keyword in trigger.keyword_filter or []:
        pattern = _keyword_pattern(keyword)
        for match in pattern.finditer(text) if pattern else ():
            if not any(a.fullmatch(match.group()) for a in allowed):
                return True
    for regex in trigger.regex_patterns or []:
        try:
            if re.search(regex, text):
                return True
        except re.error:
            continue  # Rust regex Python can't read (\p{...}); Discord still checks real messages
    return False


async def automod_blocks(guild: discord.Guild, member: discord.Member, texts: list[str]) -> str | None:
    """The name of an AutoMod keyword rule that would block any of ``texts`` from ``member``, or None.

    Ticket forms use it (bleed's Filtering Enabled), since a bot's messages pass AutoMod. Needs
    Manage Server to read the rules; without it nothing is blocked.
    """
    texts = [t for t in texts if t]
    if not texts:
        return None
    try:
        rules = await guild.fetch_automod_rules()
    except discord.HTTPException:
        return None
    role_ids = {role.id for role in getattr(member, "roles", [])}
    for rule in rules:
        if not rule.enabled or rule.trigger.type != KEYWORD or role_ids & set(rule.exempt_role_ids):
            continue
        if any(_rule_blocks(rule, text) for text in texts):
            return rule.name
    return None
