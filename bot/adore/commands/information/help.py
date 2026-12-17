import re

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds import components as cv2
from handlers.permission import command_permission
from utils import modules, slash
from utils.constants import SUPPORT_INVITE_URL, WEBSITE_URL
from utils.setup import color, emote, hybrid

MAX_SELECT_OPTIONS = 25
MAX_SELECT_MENUS = 2


async def help_autocomplete(interaction: discord.Interaction, current: str):
    """Suggest every visible command name for /help, best matches first."""
    query = " ".join((current or "").lower().lstrip("/").split())
    ranked = []
    for cmd in interaction.client.walk_commands():
        if getattr(cmd, "hidden", False):
            continue
        name = cmd.qualified_name
        legacy = slash.legacy_path(cmd)
        if not query:
            rank = 0
        elif name.startswith(query) or legacy.startswith(query):
            rank = 0
        elif any(word.startswith(query) for word in name.split()):
            rank = 1
        elif query in name or query in legacy:
            rank = 2
        else:
            continue
        ranked.append((rank, name.count(" "), name))

    ranked.sort()
    return [app_commands.Choice(name=name, value=name) for _, _, name in ranked[:25]]


def getorderedsubcmds(cmd):
    """Subcommands in the order they are written in the code (commands from other files after, in load order)."""
    subs = list(dict.fromkeys(cmd.all_commands.values()))
    files = list(dict.fromkeys(sub.callback.__code__.co_filename for sub in subs))
    return sorted(
        subs, key=lambda sub: (files.index(sub.callback.__code__.co_filename), sub.callback.__code__.co_firstlineno)
    )


def describe(cmd) -> str:
    return cmd.description or cmd.help or cmd.short_doc or "No description"


def permission_text(cmd) -> str:
    value = command_permission(cmd) or "none"
    return ", ".join(part.strip().replace("_", " ").title() for part in re.split(r"[,+&]", value) if part.strip())


def cooldown_text(cmd) -> str | None:
    cooldown = cmd.cooldown
    if cooldown is None:
        return None
    seconds = f"{cooldown.per:g} second" + ("" if cooldown.per == 1 else "s")
    return seconds if cooldown.rate == 1 else f"{cooldown.rate} uses per {seconds}"


class HelpSelect(discord.ui.Select):
    """Jump to one of `group`'s subcommands, or Back to `back`."""

    def __init__(self, ctx, prefix, accent, group, back, options, placeholder):
        super().__init__(placeholder=placeholder, options=options)
        self.ctx = ctx
        self.prefix = prefix
        self.accent = accent
        self.group = group
        self.back = back

    async def callback(self, interaction: discord.Interaction):
        target = self.back if self.values[0] == "__back__" else self.group.get_command(self.values[0])
        if target is None:
            await interaction.response.defer()
            return
        layout = build_help(self.ctx, target, self.prefix, self.accent)
        await interaction.response.edit_message(view=layout, allowed_mentions=cv2.ALLOWED_MENTIONS)


def build_selects(ctx, prefix, accent, group, back):
    """Up to two select menus of `group`'s subcommands, with Back first when there is a parent."""
    options = []
    if back is not None:
        options.append(
            discord.SelectOption(
                label="Back",
                description=f"Go back to /{back.qualified_name}"[:100],
                value="__back__",
                emoji=discord.PartialEmoji.from_str(emote.nav_left),
            )
        )
    for sub in getorderedsubcmds(group):
        options.append(
            discord.SelectOption(
                label=f"/{sub.qualified_name}"[:100],
                description=describe(sub)[:100],
                value=sub.name,
                emoji=discord.PartialEmoji.from_str(emote.category),
            )
        )

    limit = MAX_SELECT_OPTIONS * MAX_SELECT_MENUS
    rows = []
    for index in range(0, min(len(options), limit), MAX_SELECT_OPTIONS):
        placeholder = f"Select a {group.name} subcommand" if index == 0 else f"More {group.name} subcommands"
        chunk = options[index : index + MAX_SELECT_OPTIONS]
        rows.append(discord.ui.ActionRow(HelpSelect(ctx, prefix, accent, group, back, chunk, placeholder)))
    return rows, len(options) > limit


def build_help(ctx, cmd, prefix, accent) -> discord.ui.LayoutView:
    is_group = isinstance(cmd, commands.Group)
    lead = "/" if modules.is_slash_only(cmd) else prefix

    syntax = getattr(cmd, "syntax", None) or getattr(cmd.callback, "_syntax", None)
    if syntax:
        syntax = slash.rewrite_usage(syntax, cmd, prefix).replace("(subcommand)", "<subcommand>")
    elif is_group:
        syntax = f"{lead}{cmd.qualified_name} <subcommand>"
    else:
        syntax = f"{lead}{cmd.qualified_name}" + (f" {cmd.signature}" if cmd.signature else "")

    example = getattr(cmd, "example", None) or getattr(cmd.callback, "_example", None)
    if example:
        example = slash.rewrite_usage(example, cmd, prefix)

    lines = [f"**Permission**: {permission_text(cmd)}"]
    cooldown = cooldown_text(cmd)
    if cooldown:
        lines.append(f"**Cooldown**: {cooldown}")
    if not is_group:
        lines.append("")
    lines.append(f"**Syntax**: `{syntax}`")
    if example:
        lines.append(f"**Example**: `{example}`")

    if is_group:
        subcmds = getorderedsubcmds(cmd)
        if subcmds:
            lines += ["", "**Subcommands**"]
            lines += [f"`/{sub.qualified_name}`: {describe(sub)}" for sub in subcmds]
        rows, overflow = build_selects(ctx, prefix, accent, cmd, cmd.parent)
    elif cmd.parent is not None:
        rows, overflow = build_selects(ctx, prefix, accent, cmd.parent, cmd.parent)
    else:
        rows, overflow = [], False

    kind = "Group" if is_group else "Command"
    children = [
        cv2.text(f"### {kind}: /{cmd.qualified_name}\n-# {describe(cmd)}"),
        cv2.separator(),
        cv2.text("\n".join(lines)),
        *rows,
    ]
    if overflow:
        group = cmd if is_group else cmd.parent
        children.append(cv2.text(f"-# [View all commands]({WEBSITE_URL}/commands#{group.name}) on bloob.lol"))

    layout = discord.ui.LayoutView()
    kwargs = {"accent_colour": accent} if accent is not None else {}
    layout.add_item(discord.ui.Container(*children, **kwargs))
    return layout


class HelpCommand(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.bot.remove_command("help")

    @hybrid.command(
        name="help",
        aliases=["h"],
        description="View extended help for commands",
        syntax="/help [command]",
        example="/help ask",
        permission="none",
        bot="none",
    )
    @app_commands.describe(command="The command to view help for")
    @app_commands.autocomplete(command=help_autocomplete)
    async def help(self, ctx: commands.Context, *, command: str = None):
        prefix = await self.bot.guildsdb.getprefix(str(ctx.guild.id)) if ctx.guild else self.bot.config.prefix
        embed_color = await embeds.getcolor_for_guild(self.bot, ctx.guild.id) if ctx.guild else color.default

        if not command:
            message = f"See <{WEBSITE_URL}/commands> and join the [discord server]({SUPPORT_INVITE_URL}) for support"
            await ctx.send(message)
            return

        cmd = slash.resolve(self.bot, command)

        if not cmd:
            return await embeds.warn(ctx, f"Command `{command}` does not exist")

        await cv2.send(ctx, build_help(ctx, cmd, prefix, embed_color))


async def setup(bot: commands.Bot):
    await bot.add_cog(HelpCommand(bot))
