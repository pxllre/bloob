"""
Slash command layout.

Discord caps a bot at 100 top-level slash commands, so related commands that
live in different files are mounted under shared top-level groups
(``/mute image add``, ``/channel lock``, ``/economy deposit``) instead of each
taking a slot of their own.

Mount in a cog file's ``setup()``, after the cog is instantiated (discord.py
copies commands per cog instance) and before ``add_cog`` (so the commands are
never registered at the top level)::

    async def setup(bot):
        cog = Profile(bot)
        slash.mount(bot, cog, "user", {"avatar": None, "serveravatar": None})
        await bot.add_cog(cog)

A value of ``None`` keeps the command's name; a string renames it
(``{"warnings": "list"}`` becomes ``/warn list``). The old name is kept in
``extras["legacy_name"]`` so ``help`` and the "moved to slash" hint can still
find it. Groups with their own subcommands (``birthday``, ``nuke``) mount the
same way and become subcommand groups.
"""

from discord import app_commands
from discord.ext import commands
from handlers.decorators import CustomHybridGroup

# Every shared group, with the description Discord shows for it. A key with a
# space ("mute image") is a subcommand group inside the first word's group.
# Names follow bleed.bot's conventions: feature nouns at the top, the same few
# verbs (add, remove, list, clear, view) underneath.
GROUPS: dict[str, str] = {
    "server": "View this server's images, name history, invites and permissions",
    "user": "View a member's server avatar and banner",
    "user server": "View a member's server avatar and banner",
    "names": "View or clear name history and rename members",
    "economy": "Bank, transfer and earn coins",
    "bet": "Gamble coins on blackjack, coinflip, dice, slots and mines",
    "family": "Manage and view your family tree and marriage",
    "hardban": "Permanently ban users and view hardbans",
    "mod": "View moderation statistics and history",
    "unban": "Unban users from this server",
    "timeout": "Time out members",
    "mute": "Mute members with the muted role",
    "mute image": "Stop members from sending images",
    "mute reaction": "Stop members from adding reactions",
    "jail": "Jail members",
    "warn": "Warn members and manage their warnings",
    "channel": "Manage channels",
    "lockdown": "Lock and unlock channels",
    "game": "Play party games",
    "snipe": "View recently deleted or edited messages and removed reactions",
    "setup": "Configure welcome, goodbye, boosts, server appearance, bot customization and more",
    "embed": "Create or copy custom embeds and containers",
    "action": "Roleplay actions and emotions",
    "access": "Control which commands and modules can be used, and by whom",
    "access command": "Turn single commands off or back on",
    "access module": "Turn whole modules off or back on",
    "overview": "Server settings, one-click setups and feature overview panels",
    "antiraid": "Protect your server against raids and spam",
    "bump": "Manage Disboard bump reminders",
    "automation": "Manage autoroles, button roles, reaction roles and autoresponders",
    "utility": "Color, emojis, stickers, reminders, weather, search and more",
    "social": "Look up social profiles",
    "call": "Make anonymous server or user phone calls",
}

# Top-level groups that also work as a user-installed app and in DMs (Discord
# only reads install/context settings from top-level commands). Subcommands that
# need a server are mounted with guild_only=True.
USER_INSTALLABLE = {"action", "game", "embed", "user"}


def group(bot: commands.Bot, name: str) -> CustomHybridGroup:
    """Return the shared group ``name`` ("mute" or "mute image"), creating it on first use."""
    if name not in GROUPS:
        raise KeyError(f"Unknown shared slash group {name!r}, add it to utils.slash.GROUPS")

    parent_name, _, child_name = name.rpartition(" ")
    parent = group(bot, parent_name) if parent_name else None

    existing = parent.get_command(child_name) if parent else bot.get_command(name)
    if existing is not None:
        if not isinstance(existing, commands.HybridGroup):
            raise RuntimeError(f"/{name} is already a regular command, it can't be a shared group")
        return existing

    async def callback(ctx: commands.Context):
        await ctx.invoke(ctx.bot.get_command("help"), command=name)

    callback.__name__ = f"slash_group_{name.replace(' ', '_')}"

    kwargs = dict(
        name=child_name,
        description=GROUPS[name],
        invoke_without_command=True,
        syntax=f"/{name} (subcommand)",
        permission=None,
    )
    if parent is not None:
        kwargs["parent"] = parent
    shared = CustomHybridGroup(callback, **kwargs)
    shared.extras["slash_only"] = True

    if parent is not None:
        parent.add_command(shared)
        return shared

    if name in USER_INSTALLABLE and shared.app_command is not None:
        shared.app_command.allowed_installs = app_commands.AppInstallationType(guild=True, user=True)
        shared.app_command.allowed_contexts = app_commands.AppCommandContext(
            guild=True, dm_channel=True, private_channel=True
        )
    bot.add_command(shared)
    return shared


def mount(
    bot: commands.Bot,
    cog: commands.Cog,
    parent: str | commands.HybridGroup,
    names: dict[str, str | None],
    *,
    guild_only: bool = False,
) -> None:
    """Move top-level commands of ``cog`` under a shared group.

    ``guild_only`` adds a server-only check to the mounted commands (and their
    subcommands), for groups that can also be used in DMs.
    """
    target = group(bot, parent) if isinstance(parent, str) else parent
    top_level = {cmd.name: cmd for cmd in cog.get_commands()}

    for old_name, new_name in names.items():
        cmd = top_level.get(old_name)
        if cmd is None:
            raise KeyError(f"{type(cog).__name__} has no top-level command {old_name!r} to mount")
        if not isinstance(cmd, (commands.HybridCommand, commands.HybridGroup)):
            raise TypeError(f"{old_name!r} must be a hybrid command to live under /{target.name}")

        cmd.extras["legacy_name"] = cmd.qualified_name
        cmd.extras["legacy_aliases"] = list(cmd.aliases)
        # Aliases only exist for prefix commands and would collide inside the group.
        cmd.aliases = []

        if new_name and new_name != cmd.name:
            cmd.name = new_name
            if cmd.app_command is not None:
                cmd.app_command.name = new_name

        if guild_only:
            for sub in [cmd, *getattr(cmd, "walk_commands", lambda: [])()]:
                if _GUILD_ONLY not in sub.checks:
                    sub.checks.append(_GUILD_ONLY)

        # Reloading an extension mounts a fresh copy over the stale one.
        if target.get_command(cmd.name) is not None:
            target.remove_command(cmd.name)
        target.add_command(cmd)


def merge_group(bot: commands.Bot, cog: commands.Cog, group_name: str) -> None:
    """Merge a cog's own top-level HybridGroup into the shared ``group_name``.

    Makes load order between the main cog (e.g. ``antiraid.py`` or ``family.py``)
    and sibling cogs that mount into it (``honeypot.py``, ``marry.py``) irrelevant.
    """
    target = group(bot, group_name)
    local = next((c for c in cog.get_commands() if c.name == group_name), None)
    if local is None or not isinstance(local, commands.HybridGroup):
        raise KeyError(f"{type(cog).__name__} has no HybridGroup {group_name!r} to merge")

    for sub in list(local.commands):
        local.remove_command(sub.name)
        if target.get_command(sub.name) is not None:
            target.remove_command(sub.name)
        target.add_command(sub)

    cog.__cog_commands__ = tuple(c for c in cog.__cog_commands__ if c is not local)


_GUILD_ONLY = commands.guild_only().predicate


def find_legacy(bot: commands.Bot, name: str) -> commands.Command | None:
    """Find a command by the name (or alias) it had before it was mounted."""
    name = (name or "").lower().strip()
    if not name:
        return None
    for cmd in bot.walk_commands():
        extras = getattr(cmd, "extras", None) or {}
        legacy = extras.get("legacy_name")
        if not legacy:
            continue
        if legacy == name or name in extras.get("legacy_aliases", ()):
            return cmd
    return None


def path(cmd: commands.Command) -> str:
    """How a user types the command as a slash command, e.g. ``/warn list``."""
    return f"/{cmd.qualified_name}"


def legacy_path(cmd: commands.Command) -> str:
    """The command's qualified name before mounting (``birthday set`` for ``user birthday set``)."""
    parts = []
    current = cmd
    while current is not None:
        legacy = (getattr(current, "extras", None) or {}).get("legacy_name")
        if legacy:
            parts.insert(0, legacy)
            break
        parts.insert(0, current.name)
        current = current.parent
    return " ".join(parts)


def resolve(bot: commands.Bot, query: str) -> commands.Command | None:
    """Find a command by its current or pre-mount name (``avatar`` finds ``user avatar``)."""
    query = " ".join((query or "").lower().lstrip("/").split())
    if not query:
        return None
    cmd = bot.get_command(query) or find_legacy(bot, query)
    if cmd is not None:
        return cmd

    head, _, rest = query.partition(" ")
    moved = find_legacy(bot, head)
    if moved is None:
        return None
    if not rest:
        return moved
    if isinstance(moved, commands.Group):
        return moved.get_command(rest)
    return None


def rewrite_usage(text: str | None, cmd: commands.Command, prefix: str) -> str | None:
    """Turn a ``{prefix}old name ...`` syntax/example string into what the user types now."""
    if not text:
        return text
    from utils import modules  # local import: modules is imported by handlers too

    if not modules.is_slash_only(cmd):
        return text.replace("{prefix}", prefix)

    legacy = legacy_path(cmd)
    if legacy != cmd.qualified_name:
        text = text.replace("{prefix}" + legacy, path(cmd))
    return text.replace("{prefix}", "/")


async def command_autocomplete(interaction, current: str):
    """Suggest command names (as typed in slash) for a ``command`` option."""
    current = (current or "").lower().strip().lstrip("/")
    names = set()
    for cmd in interaction.client.walk_commands():
        if getattr(cmd, "hidden", False):
            continue
        names.add(cmd.qualified_name)
    matches = sorted(n for n in names if current in n)
    matches.sort(key=lambda n: (not n.startswith(current), len(n)))
    return [app_commands.Choice(name=n, value=n) for n in matches[:25]]


async def module_autocomplete(interaction, current: str):
    """Suggest module names for a ``module`` option."""
    from utils import modules  # local import: modules is imported by handlers too

    current = modules.normalize(current or "")
    names = sorted(modules.registry(interaction.client))
    matches = [n for n in names if current in modules.normalize(n)]
    matches.sort(key=lambda n: (not modules.normalize(n).startswith(current), len(n)))
    return [app_commands.Choice(name=n, value=n) for n in matches[:25]]
