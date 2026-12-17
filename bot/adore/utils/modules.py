"""
Command module resolution.

A "module" in bloob is the source file a command lives in - the same value the
help command puts in its footer (``Module: Avatar``) and the website uses for
its browse tabs. Modules nest, so one command answers to up to three names,
from most to least specific:

    commands/fun/economy/balance.py
        balance   <- file stem       (the module itself)
        economy   <- package folder  (feature bundle)
        fun       <- category folder

Private files (``_player.py``, ``_extra.py``) are implementation details that
hang their commands off another cog, so they resolve to the package or category
around them instead of to the underscore name.

Disabling a module therefore disables every command that answers to that name,
which lets an admin turn off one file (``roleplay``), one bundle (``economy``)
or a whole category (``fun``) with the same command.
"""

from discord.ext import commands
from utils.categories import CATEGORY_ALIASES, category_for

# Dotted prefix every command extension is loaded under (see main.loadextensions).
COMMAND_ROOT = "commands"

# Categories that are not offered as modules. Developer commands are owner-only
# and already invisible to guild admins, so listing them would just be noise.
EXCLUDED_CATEGORIES = ("developer",)

# A module holding any of these cannot be disabled, otherwise the admin would
# lock themselves out of the very commands that undo the change.
PROTECTED_COMMANDS = (
    "access",
    "disablemodule",
    "enablemodule",
    "disablecommand",
    "enablecommand",
)

# Modules whose commands only run as slash commands. Message content is a
# privileged intent, so prefix commands are being phased out category by
# category; add a module name here once its commands are converted.
SLASH_ONLY = (
    "backup",
    "badge",
    "boosterrole",
    "confession",
    "customize",
    "economy",
    "family",
    "filter",
    "giveaways",
    "information",
    "levels",
    "logs",
    "marry",
    "moderation",
    "music",
    "phone",
    "presence",
    "role",
    "security",
    "snipe",
    "social",
    "steal",
    "ticket",
    "voicemaster",
)

# Friendly names shown on the website that differ from the file stem or category id.
ALIASES = {
    **CATEGORY_ALIASES,
    "customization": "customize",
    "ai": "ask",
}


def normalize(query: str) -> str:
    """Lowercase a user-supplied module name and drop punctuation.

    Module names are plain alphanumeric file/folder names, so stripping the
    rest lets ``Last.fm``, ``last fm`` and ``anti-nuke`` all land on target.
    """
    if not query:
        return ""
    return "".join(ch for ch in query.lower() if ch.isalnum())


def _path_parts(cmd: commands.Command) -> list[str] | None:
    """Split a command's source file into dotted path parts, if it is a cog command."""
    callback = getattr(cmd, "callback", None)
    dotted = getattr(callback, "__module__", "") or ""
    parts = dotted.split(".")

    # Expect at least commands.<category>.<file>
    if len(parts) < 3 or parts[0] != COMMAND_ROOT:
        return None
    if parts[1] in EXCLUDED_CATEGORIES:
        return None
    return parts


def module_names(cmd: commands.Command) -> tuple[str, ...]:
    """Every module name a command belongs to, most specific first."""
    parts = _path_parts(cmd)
    if not parts:
        return ()

    category = parts[1]
    stem = parts[-1]
    package = parts[-2] if len(parts) > 3 else None
    canonical = category_for(category, stem, package).id

    candidates = []
    if not stem.startswith("_"):
        candidates.append(stem)
    if package and not package.startswith("_"):
        candidates.append(package)
    candidates.append(canonical)
    candidates.append(category)

    ordered: list[str] = []
    for name in candidates:
        name = name.lower()
        if name not in ordered:
            ordered.append(name)
    return tuple(ordered)


def category_name(cmd: commands.Command) -> str:
    """Display title of the canonical category a command belongs to (e.g. 'Server Setup')."""
    parts = _path_parts(cmd)
    if not parts:
        return "Utility"
    category = parts[1]
    stem = parts[-1]
    package = parts[-2] if len(parts) > 3 else None
    return category_for(category, stem, package).title


def registry(bot: commands.Bot) -> dict[str, list[commands.Command]]:
    """Map every module name to the commands it covers (subcommands included)."""
    modules: dict[str, list[commands.Command]] = {}
    for cmd in bot.walk_commands():
        for name in module_names(cmd):
            modules.setdefault(name, []).append(cmd)
    return modules


def all_names(bot: commands.Bot) -> list[str]:
    """Sorted list of every valid module name."""
    return sorted(registry(bot))


def resolve(bot: commands.Bot, query: str) -> str | None:
    """Resolve user input to a real module name, or None when it does not exist."""
    normalized = normalize(query)
    if not normalized:
        return None

    modules = registry(bot)
    normalized = ALIASES.get(normalized, normalized)

    if normalized in modules:
        return normalized

    # Module names can contain characters normalize() strips, so compare normalized.
    for name in modules:
        if normalize(name) == normalized:
            return name
    return None


def commands_in(bot: commands.Bot, module: str) -> list[commands.Command]:
    """Every command covered by a module name."""
    return registry(bot).get(module.lower(), [])


def is_slash_only(cmd: commands.Command) -> bool:
    """True when the command may only be run as a slash command, not with a prefix."""
    current = cmd
    while current is not None:
        if (getattr(current, "extras", None) or {}).get("slash_only"):
            return True
        current = current.parent
    return any(name in SLASH_ONLY for name in module_names(cmd))


def is_protected(bot: commands.Bot, module: str) -> bool:
    """True when disabling this module would remove the ability to re-enable it."""
    for cmd in commands_in(bot, module):
        root = cmd
        while root.parent:
            root = root.parent
        if root.name.lower() in PROTECTED_COMMANDS:
            return True
    return False
