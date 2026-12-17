import logging
import random
import re

import discord
import embeds.embed as embeds
from discord.ext import commands

log = logging.getLogger(__name__)

VALID_PERMISSIONS = {
    "administrator",
    "manage_guild",
    "manage_channels",
    "manage_roles",
    "manage_messages",
    "manage_webhooks",
    "manage_nicknames",
    "manage_expressions",
    "manage_events",
    "manage_threads",
    "kick_members",
    "ban_members",
    "moderate_members",
    "mention_everyone",
    "mute_members",
    "deafen_members",
    "move_members",
    "view_audit_log",
}

DANGEROUS_PERMS = (
    "administrator",
    "manage_guild",
    "manage_roles",
    "manage_channels",
    "kick_members",
    "ban_members",
    "manage_webhooks",
    "manage_messages",
    "mention_everyone",
    "moderate_members",
)

# Every guild command needs these to reply with embeds.
DEFAULT_BOT_PERMS = ("send_messages", "embed_links")

# Permissions we never require of the bot itself. Administrator is a blanket
# grant, so demanding it would lock a command out of every server that scopes
# the bot properly. Commands should declare the specific bits they need via
# ``bot=`` instead - the granular check still passes on admin bots, because
# Discord's permission resolution implies every bit from Administrator.
NEVER_REQUIRED_OF_BOT = frozenset({"administrator"})

# Every real Discord permission flag, used to reject typos in ``bot=`` before
# they turn into a phantom "I don't have Manage Rolez" warning.
REAL_PERMISSIONS = frozenset(discord.Permissions.VALID_FLAGS)

# Voice-only bits must not be checked against text channels - category/channel
# overwrites often deny Connect/Speak on text channels even when the bot can
# still join the author's voice channel (and Administrator is not set).
VOICE_PERMS = frozenset(
    {
        "connect",
        "speak",
        "stream",
        "use_voice_activation",
        "priority_speaker",
        "mute_members",
        "deafen_members",
        "move_members",
        "request_to_speak",
        "use_soundboard",
        "use_external_sounds",
    }
)


def _parse_perms(value: str) -> list[str]:
    return [p.strip().lower() for p in re.split(r"[,+&]", value) if p.strip()]


def _strip_never_required(perms: list[str]) -> list[str]:
    """Keep only real Discord flags the bot is allowed to be asked for.

    Drops the ``none`` sentinel, non-Discord permission names (``premium``,
    ``developer``, ...), anything in NEVER_REQUIRED_OF_BOT, and typos.
    """
    return [p for p in perms if p in REAL_PERMISSIONS and p not in NEVER_REQUIRED_OF_BOT]


def _with_defaults(perms: list[str]) -> list[str]:
    return list(dict.fromkeys([*DEFAULT_BOT_PERMS, *_strip_never_required(perms)]))


def _is_voice_channel(channel) -> bool:
    return isinstance(channel, (discord.VoiceChannel, discord.StageChannel))


def command_permission(command: commands.Command | None) -> str | None:
    """User permission for a command (walks parent groups)."""
    while command is not None:
        permission = (
            getattr(command, "permission", None)
            or getattr(command.callback, "_permission", None)
            or (command.extras.get("permission") if hasattr(command, "extras") else None)
        )
        if permission:
            return permission
        command = getattr(command, "parent", None)
    return None


def command_bot_perms(command: commands.Command | None, *, defaults: bool = True) -> list[str]:
    """Discord permissions the bot needs for a command.

    Always includes send/embed so the bot can reply. Adds ``bot=`` when set,
    otherwise Discord perms from ``permission=``. Public commands get the
    defaults only unless they declare ``bot=``.

    ``administrator`` is never required of the bot. A command gated behind
    ``permission="administrator"`` is describing what the *invoker* needs, not
    what the bot needs, so it is dropped from the inferred set.

    Declare ``bot="none"`` to opt out of inference entirely and require only
    DEFAULT_BOT_PERMS - use it for commands that only read or write the
    database and never call the Discord API.
    """
    current = command
    while current is not None:
        bot = (
            getattr(current, "bot_permission", None)
            or getattr(current.callback, "_bot_permission", None)
            or (current.extras.get("bot") if hasattr(current, "extras") else None)
        )
        if bot:
            perms = _parse_perms(bot)
            return _with_defaults(perms) if defaults else _strip_never_required(perms)

        permission = (
            getattr(current, "permission", None)
            or getattr(current.callback, "_permission", None)
            or (current.extras.get("permission") if hasattr(current, "extras") else None)
        )
        if permission:
            specific = _strip_never_required([p for p in _parse_perms(permission) if p in VALID_PERMISSIONS])
            if specific:
                return _with_defaults(specific) if defaults else specific
            # permission=none / developer / administrator / etc. - nothing the
            # bot can be asked for, so keep walking parents
            current = getattr(current, "parent", None)
            continue

        current = getattr(current, "parent", None)

    return list(DEFAULT_BOT_PERMS) if defaults else []


def _bot_lacks(
    *perms: str,
    ctx: commands.Context = None,
    channel=None,
    guild: discord.Guild = None,
) -> list[str]:
    guild = guild or (ctx.guild if ctx else None)
    if not guild or not guild.me:
        return list(perms)

    if channel is None and ctx is not None:
        channel = getattr(ctx, "channel", None)

    if channel is not None and hasattr(channel, "permissions_for"):
        granted = channel.permissions_for(guild.me)
    else:
        granted = guild.me.guild_permissions

    return [p for p in perms if not getattr(granted, p, False)]


def _author_voice_channel(ctx: commands.Context = None):
    if ctx is None:
        return None
    author = getattr(ctx, "author", None)
    voice = getattr(author, "voice", None) if author else None
    return getattr(voice, "channel", None) if voice else None


def _missing_bot_perms(
    required: list[str],
    *,
    ctx: commands.Context = None,
    channel=None,
    guild: discord.Guild = None,
) -> list[str]:
    """Resolve missing bot perms, checking voice bits on a voice channel."""
    required = _strip_never_required(required or [])
    if not required:
        return []

    text_perms = [p for p in required if p not in VOICE_PERMS]
    voice_perms = [p for p in required if p in VOICE_PERMS]
    missing: list[str] = []

    if text_perms:
        text_channel = channel
        if text_channel is not None and _is_voice_channel(text_channel):
            text_channel = getattr(ctx, "channel", None) if ctx else None
        missing.extend(_bot_lacks(*text_perms, ctx=ctx, channel=text_channel, guild=guild))

    if voice_perms:
        voice_channel = channel if channel is not None and _is_voice_channel(channel) else None
        if voice_channel is None:
            voice_channel = _author_voice_channel(ctx)
        if voice_channel is not None:
            missing.extend(_bot_lacks(*voice_perms, ctx=ctx, channel=voice_channel, guild=guild))
        else:
            # No VC known - evaluate against guild-level permissions, never the text channel
            g = guild or (ctx.guild if ctx else None)
            if g and g.me:
                granted = g.me.guild_permissions
                missing.extend([p for p in voice_perms if not getattr(granted, p, False)])
            else:
                missing.extend(voice_perms)

    return list(dict.fromkeys(missing))


def _format_missing(perms: list[str], action: str) -> str:
    names = [f"**{p.replace('_', ' ').title()}**" for p in perms]
    if len(names) == 1:
        return f"I don't have {names[0]} permission to {action}"
    if len(names) == 2:
        return f"I don't have {names[0]} and {names[1]} permissions to {action}"
    return f"I don't have {', '.join(names[:-1])}, and {names[-1]} permissions to {action}"


def bot_missing(
    *args,
    ctx: commands.Context = None,
    channel=None,
    guild: discord.Guild = None,
    action: str = None,
) -> str:
    """Build: I don't have **Manage Channels** permission to lock

    Examples:
        bot_missing(ctx)
        bot_missing(ctx, "manage_roles")
        bot_missing("connect", "speak", ctx=ctx, channel=vc)
    """
    perms = []
    for arg in args:
        if isinstance(arg, commands.Context):
            ctx = arg
        else:
            perms.append(arg)

    command = ctx.command if ctx else None
    action = action or (command.name if command else "perform this action")
    required = _with_defaults(list(perms)) if perms else command_bot_perms(command)
    if channel is None and ctx is not None:
        channel = getattr(ctx, "channel", None)
    missing = _missing_bot_perms(required, ctx=ctx, channel=channel, guild=guild)

    if missing:
        return _format_missing(missing, action)
    # Forbidden was raised but channel/guild perms look fine (50001 access,
    # full channel, stage restrictions, stale cache, etc.)
    return f"I'm missing access to {action}"


def forbidden_message(
    error: discord.Forbidden,
    *,
    ctx: commands.Context = None,
    channel=None,
    guild: discord.Guild = None,
    action: str = None,
) -> str:
    """User-facing text for a Discord Forbidden, based on real missing perms."""
    command = ctx.command if ctx else None
    action = action or (command.name if command else "perform this action")
    required = command_bot_perms(command) if command else list(DEFAULT_BOT_PERMS)
    if channel is None and ctx is not None:
        channel = getattr(ctx, "channel", None)
    missing = _missing_bot_perms(required, ctx=ctx, channel=channel, guild=guild)
    if missing:
        return _format_missing(missing, action)

    code = getattr(error, "code", None)
    if code == 50001:
        return f"I'm missing access to that channel or resource for **{action}**"
    if code == 50013:
        return f"I'm missing permissions to {action}"
    return f"I'm missing access to {action}"


async def check_bot(ctx: commands.Context, *perms: str, channel=None) -> bool:
    """Warn and return False if the bot is missing required permissions."""
    if not ctx.guild:
        return True

    if getattr(ctx, "interaction", None) is not None:
        # A slash command replies through its interaction, which needs no
        # channel permissions, so only ask for what the command itself declared.
        required = _strip_never_required(list(perms)) if perms else command_bot_perms(ctx.command, defaults=False)
    else:
        required = _with_defaults(list(perms)) if perms else command_bot_perms(ctx.command)
    if not required:
        return True

    if channel is None:
        channel = ctx.channel

    missing = _missing_bot_perms(required, ctx=ctx, channel=channel)
    if missing:
        action = ctx.command.name if ctx.command else "perform this action"
        await embeds.warn(ctx, _format_missing(missing, action))
        return False
    return True


class PermissionHandler(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        bot.perms = self

    def isdeveloper(self, user_id: int) -> bool:
        return user_id in self.bot.config.developers

    async def ispremium(self, user_id: int) -> bool:
        from utils.constants import SUPPORT_GUILD_IDS, premium_role_ids

        target_role_ids = premium_role_ids(self.bot)

        # 1. Check system database
        if await self.bot.system.ispremium(str(user_id)):
            return True

        # 2. Check cached members across bot guilds
        for guild in self.bot.guilds:
            member = guild.get_member(user_id)
            if member and any(r.id in target_role_ids for r in member.roles):
                import asyncio

                asyncio.create_task(self._auto_grant_role_premium(user_id))
                return True

        # 3. Fallback: fetch member in support/main guilds if not cached
        for gid in SUPPORT_GUILD_IDS:
            guild = self.bot.get_guild(gid)
            if guild:
                try:
                    member = await guild.fetch_member(user_id)
                    if member and any(r.id in target_role_ids for r in member.roles):
                        import asyncio

                        asyncio.create_task(self._auto_grant_role_premium(user_id))
                        return True
                except (discord.NotFound, discord.HTTPException):
                    pass

        return False

    async def _auto_grant_role_premium(self, user_id: int):
        try:
            current = await self.bot.system.getpremium(str(user_id))
            if not current:
                await self.bot.system.addpremium(str(user_id), source="role", replace=False)
        except Exception:
            log.exception("_auto_grant_role_premium failed")

    async def isfakeowner(self, guild_id: int, user_id: int) -> bool:
        """Check if user is the fake owner of the guild."""
        guild_data = await self.bot.guildsdb.get(str(guild_id))
        fake_owner = guild_data.get("fakeowner")
        return fake_owner and int(fake_owner) == user_id

    async def isowner(self, ctx: commands.Context) -> bool:
        """Check if user is the server owner or fake owner."""
        if not ctx.guild:
            return False
        if ctx.author.id == ctx.guild.owner_id:
            return True
        return await self.isfakeowner(ctx.guild.id, ctx.author.id)

    async def isowner_id(self, guild: discord.Guild, user_id: int) -> bool:
        """ctx-free variant of isowner() (server owner or fake owner)."""
        if not guild:
            return False
        if user_id == guild.owner_id:
            return True
        return await self.isfakeowner(guild.id, user_id)

    async def _member_has_sub_perm(self, guild: discord.Guild, member: discord.Member, perm: str) -> bool:
        clean = perm.strip().lower().replace(" ", "_")
        if clean == "none":
            return True
        if clean == "developer":
            return self.isdeveloper(member.id)
        if clean == "premium":
            from utils.constants import premium_role_ids

            if member and hasattr(member, "roles") and any(r.id in premium_role_ids(self.bot) for r in member.roles):
                return True
            return await self.ispremium(member.id)
        if clean == "real_owner":
            return bool(guild and member.id == guild.owner_id)
        if clean in ("owner", "server_owner"):
            return bool(guild and await self.isowner_id(guild, member.id))
        if clean == "security_admin":
            # The owner and fake owner have every security admin power.
            if not guild:
                return False
            if await self.isowner_id(guild, member.id):
                return True
            return await self.issecurityadmin(guild.id, member.id)

        if guild and await self.isowner_id(guild, member.id):
            return True

        if clean in VALID_PERMISSIONS:
            member_perms = getattr(member, "guild_permissions", None)
            if member_perms and getattr(member_perms, clean, False):
                return True
            user_roles = [r.id for r in member.roles] if (guild and hasattr(member, "roles")) else []
            if user_roles and await self.bot.guildsdb.has_fake_permission(str(guild.id), user_roles, clean):
                return True

        return False

    async def resolve(self, guild: discord.Guild, member: discord.Member, permission: str) -> tuple[bool, str | None]:
        """
        Context-free permission resolution, used by the dashboard's internal API.

        Implements the same ladder as the has_permission() command check so both
        entry points share one source of truth:

          "none"                 -> public
          "developer"/"premium"  -> checked first, owner cannot bypass
          owner or fake owner    -> bypasses everything below
          "owner"/"server_owner" -> satisfied by that bypass
          "real_owner"           -> real guild owner ONLY (no fake-owner bypass)
          "security_admin"       -> security admin list
          a Discord permission   -> member.guild_permissions.<perm>

        Comma-separated permissions are OR'd. '+'- or '&'-separated permissions are AND'd.
        Returns (allowed, reason).
        """
        if not permission or not permission.strip():
            return True, None

        clauses = [c.strip() for c in permission.split(",") if c.strip()]
        if not clauses:
            return True, None

        for clause in clauses:
            sub_perms = [p.strip().lower() for p in re.split(r"[+&]", clause) if p.strip()]
            if not sub_perms:
                continue

            satisfied = True
            for sp in sub_perms:
                if not await self._member_has_sub_perm(guild, member, sp):
                    satisfied = False
                    break

            if satisfied:
                return True, None

        if len(clauses) == 1:
            sub_perms = [p.strip().lower() for p in re.split(r"[+&]", clauses[0]) if p.strip()]
            if sub_perms == ["developer"]:
                return False, "You're **missing** permission: `developer`"
            if sub_perms == ["premium"]:
                return False, "To use this command you need to **boost this server**"
            if sub_perms == ["real_owner"]:
                return False, "You're **missing** permission: `server owner`"

            missing = [sp for sp in sub_perms if not await self._member_has_sub_perm(guild, member, sp)]
            display = ["server owner" if sp == "real_owner" else sp.replace("_", " ") for sp in (missing or sub_perms)]
            formatted = " and ".join(f"`{p}`" for p in display)
            return False, f"You're **missing** permission: {formatted}"

        clause_displays = []
        for clause in clauses:
            sub_perms = [p.strip().lower() for p in re.split(r"[+&]", clause) if p.strip()]
            if len(sub_perms) == 1:
                sp = sub_perms[0]
                disp = "server owner" if sp == "real_owner" else sp.replace("_", " ")
                clause_displays.append(f"`{disp}`")
            else:
                disp_subs = ["server owner" if sp == "real_owner" else sp.replace("_", " ") for sp in sub_perms]
                clause_displays.append("(" + " and ".join(f"`{p}`" for p in disp_subs) + ")")

        formatted = " or ".join(clause_displays)
        return False, f"You're **missing** permission: {formatted}"

    async def issecurityadmin(self, guild_id: int, user_id: int) -> bool:
        """Check if user is a security admin of the guild."""
        return await self.bot.guildsdb.is_security_admin(str(guild_id), str(user_id))

    async def canhardban(self, ctx: commands.Context) -> bool:
        """Check if user can hardban/unhardban (owner, fake owner, or security admin)."""
        if await self.isowner(ctx):
            return True
        return await self.issecurityadmin(ctx.guild.id, ctx.author.id)

    async def iswhitelisted(self, guild_id: int, user_id: int) -> bool:
        """Check if user is whitelisted from antiraid/antinuke."""
        guild_id_str = str(guild_id)
        user_id_str = str(user_id)

        # Security admins are automatically whitelisted
        if await self.bot.guildsdb.is_security_admin(guild_id_str, user_id_str):
            return True

        # Check explicit whitelist (normalized table)
        return await self.bot.guildsdb.is_security_whitelisted(guild_id_str, user_id_str)

    async def check(
        self, ctx: commands.Context, target: discord.Member = None, permission: str = None, allow_self: bool = False
    ):
        if target:
            if ctx.author.id == target.id:
                if not allow_self:
                    await embeds.warn(ctx, "You **can't** target yourself")
                    return False
                return True

            if target.id == ctx.guild.owner_id:
                await embeds.warn(ctx, "You **can't** target the server owner")
                return False

            if ctx.author.id != ctx.guild.owner_id and await self.isfakeowner(ctx.guild.id, target.id):
                await embeds.warn(ctx, "You **can't** target the **fake owner**")
                return False

        if ctx.guild and await self.isowner(ctx):
            return True

        if permission:
            if permission.lower() == "developer":
                if not self.isdeveloper(ctx.author.id):
                    await embeds.warn(ctx, "You're **missing** permission: `developer`")
                    return False

            elif permission.lower() == "premium":
                if not await self.ispremium(ctx.author.id):
                    await embeds.warn(ctx, "To use this command you need to **boost this server**")
                    return False

        if target:
            if ctx.author.top_role <= target.top_role:
                await embeds.warn(ctx, f"You **can't** target {target.mention}, they have a higher or equal role")
                return False

            if ctx.guild.me.top_role <= target.top_role:
                await embeds.warn(ctx, f"I **can't** target {target.mention}, they have a higher or equal role than me")
                return False

        return True

    async def bot_permission_check(self, ctx: commands.Context) -> bool:
        """Global bot permission check for public / permission=none commands.

        Commands with a real user ``permission=`` run check_bot inside has_permission
        instead, so this skips those to avoid double-checking.
        """
        if not ctx.guild or not ctx.command:
            return True
        permission = command_permission(ctx.command)
        if permission and permission.lower() not in ("none", ""):
            # Still run bot check when permission is special-only (no Discord perms)
            # has_permission already calls check_bot on success for these.
            return True
        return await check_bot(ctx)

    def has_dangerous_perms(self, role: discord.Role) -> list:
        """Check if a role has dangerous/moderation permissions. Returns list of dangerous perms found."""
        return [p for p in DANGEROUS_PERMS if getattr(role.permissions, p, False)]

    async def check_dangerous_perms(self, ctx: commands.Context, role: discord.Role) -> bool:
        """Check if role has dangerous permissions and warn if so. Returns True if safe, False if dangerous."""
        has_dangerous = self.has_dangerous_perms(role)
        if has_dangerous:
            formatted = ", ".join([f"`{p.replace('_', ' ')}`" for p in has_dangerous])
            await embeds.warn(ctx, f"{role.mention} has **dangerous permissions**: {formatted}")
            return False
        return True

    async def checkhierarchy(
        self, ctx: commands.Context, target: discord.Member, action: str = "moderate", allow_self: bool = False
    ):
        """Check role hierarchy for moderation actions."""
        if target.id == ctx.author.id:
            await embeds.warn(ctx, f"You **can't** {action} yourself")
            return False

        if not allow_self and target.id == ctx.guild.me.id:
            await ctx.send(
                random.choice(
                    [
                        "leave me alone weirdo",
                        "go away creep",
                        "eww byee",
                        "get away from me creep",
                        "leave me alone",
                        "eww no",
                    ]
                )
            )
            return False

        if target.id == ctx.guild.owner_id:
            await embeds.warn(ctx, f"You **can't** {action} the server **owner**")
            return False

        # Protect fake owner from being moderated (except by real owner)
        if ctx.author.id != ctx.guild.owner_id and await self.isfakeowner(ctx.guild.id, target.id):
            await embeds.warn(ctx, f"You **can't** {action} the **fake owner**")
            return False

        # Protect users with administrator permission (except by server owner)
        # Only applies to mute-type actions, not ban/kick
        mute_actions = {"mute", "imute", "rmute", "timeout", "moderate"}
        target_perms = getattr(target, "guild_permissions", None)
        target_has_admin = getattr(target_perms, "administrator", False) if target_perms else False
        target_roles = [r.id for r in target.roles] if hasattr(target, "roles") else []
        target_fake_admin = (
            await self.bot.guildsdb.has_fake_permission(str(ctx.guild.id), target_roles, "administrator")
            if target_roles
            else False
        )
        if ctx.author.id != ctx.guild.owner_id and (target_has_admin or target_fake_admin) and action in mute_actions:
            await embeds.warn(ctx, f"You **can't** {action} someone with **administrator** permissions")
            return False

        is_author_owner = await self.isowner(ctx)
        if not is_author_owner and target.top_role >= ctx.author.top_role:
            await embeds.warn(ctx, f"You **can't** {action} someone with a **higher or equal** role")
            return False

        if target.top_role >= ctx.guild.me.top_role:
            await embeds.warn(ctx, f"I **can't** {action} someone with a **higher or equal** role than me")
            return False

        return True

    async def can_manage_role(self, ctx: commands.Context, role: discord.Role, member: discord.Member = None) -> bool:
        """
        Check if user can manage a role (for role assignment/editing).
        Returns True if allowed, False otherwise (with error message sent).

        Args:
            ctx: Command context
            role: The role to check
            member: Optional member to check if they're fake owner (for role assignment)
        """
        # Check if bot can manage the role
        if role >= ctx.guild.me.top_role:
            await embeds.warn(ctx, f"I **can't** manage {role.mention}, it's **higher or equal to my top role**")
            return False

        # Check if role is managed (bot/integration role)
        if role.managed:
            await embeds.warn(ctx, f"{role.mention} is a **managed role** and can't be assigned")
            return False

        # If assigning to a member, check if member is fake owner (only real owner can manage fake owner's roles)
        if (
            member
            and ctx.author.id != member.id
            and ctx.author.id != ctx.guild.owner_id
            and await self.isfakeowner(ctx.guild.id, member.id)
        ):
            await embeds.warn(ctx, "You **can't** manage roles for the **fake owner**")
            return False

        # Owner/fake owner can bypass role hierarchy
        is_owner = await self.isowner(ctx)
        if not is_owner and role >= ctx.author.top_role:
            await embeds.warn(ctx, f"You **can't** manage **{role.name}**, it's **higher or equal to your top role**")
            return False

        return True

    def check_role_manageable(
        self, ctx: commands.Context, role: discord.Role, member: discord.Member = None
    ) -> tuple[bool, str]:
        """
        Check if user can manage a role (for role assignment/editing) without sending messages.
        Returns (success: bool, error_message: str or None).

        Args:
            ctx: Command context
            role: The role to check
            member: Optional member to check if they're fake owner (for role assignment)
        """
        # Check if bot can manage the role
        if role >= ctx.guild.me.top_role:
            return False, f"I **can't** manage {role.mention}, it's **higher than my top role**"

        # Check if role is managed (bot/integration role)
        if role.managed:
            return False, f"{role.mention} is a **managed role** and can't be assigned"

        # If assigning to a member, check if member is fake owner (only real owner can manage fake owner's roles)
        # Note: This is a synchronous check, so we can't use async isfakeowner here
        # The caller must handle this check separately if needed

        # Owner can bypass role hierarchy (check synchronously)
        if ctx.author.id == ctx.guild.owner_id:
            return True, None

        # Check role hierarchy for non-owners
        if role >= ctx.author.top_role:
            return False, f"You **can't** manage **{role.name}**, it's **higher or equal to your top role**"

        return True, None


def has_permission():
    """
    A check decorator that uses the command's permission attribute
    and respects fake owner bypass.
    Supports comma-separated permissions (OR logic) and '+'- or '&'-separated permissions (AND logic).
    """

    async def predicate(ctx: commands.Context) -> bool:
        # Try multiple ways to get the permission
        permission = getattr(ctx.command, "permission", None)
        if permission is None:
            permission = getattr(ctx.command.callback, "_permission", None)
        if permission is None and hasattr(ctx.command, "extras"):
            permission = ctx.command.extras.get("permission", None)

        # Only allow None/empty permissions for truly public commands
        if not permission or permission == "":
            return await check_bot(ctx)

        clauses = [c.strip() for c in permission.split(",") if c.strip()]
        if not clauses:
            return await check_bot(ctx)

        async def _check_sub_perm(perm: str) -> bool:
            clean = perm.strip().lower().replace(" ", "_")
            if clean == "none":
                return True
            if clean == "developer":
                return ctx.bot.perms.isdeveloper(ctx.author.id)
            if clean == "premium":
                from utils.constants import premium_role_ids

                if (
                    ctx.guild
                    and hasattr(ctx.author, "roles")
                    and any(r.id in premium_role_ids(ctx.bot) for r in ctx.author.roles)
                ):
                    return True
                return await ctx.bot.perms.ispremium(ctx.author.id)
            if clean == "real_owner":
                return bool(ctx.guild and ctx.author.id == ctx.guild.owner_id)
            if clean in ("owner", "server_owner"):
                return bool(ctx.guild and await ctx.bot.perms.isowner(ctx))
            if clean == "security_admin":
                # The owner and fake owner have every security admin power.
                if not ctx.guild:
                    return False
                if await ctx.bot.perms.isowner(ctx):
                    return True
                return await ctx.bot.perms.issecurityadmin(ctx.guild.id, ctx.author.id)

            # Owner or fake owner bypass for regular permissions
            if ctx.guild and await ctx.bot.perms.isowner(ctx):
                return True

            if clean in VALID_PERMISSIONS:
                author_perms = getattr(ctx.author, "guild_permissions", None)
                if author_perms and getattr(author_perms, clean, False):
                    return True
                user_roles = [r.id for r in ctx.author.roles] if (ctx.guild and hasattr(ctx.author, "roles")) else []
                if user_roles and await ctx.bot.guildsdb.has_fake_permission(str(ctx.guild.id), user_roles, clean):
                    return True

            return False

        # Evaluate each clause (OR logic)
        for clause in clauses:
            sub_perms = [p.strip().lower() for p in re.split(r"[+&]", clause) if p.strip()]
            if not sub_perms:
                continue

            satisfied = True
            for sp in sub_perms:
                if not await _check_sub_perm(sp):
                    satisfied = False
                    break

            if satisfied:
                return await check_bot(ctx)

        # None of the clauses matched - send appropriate error
        if len(clauses) == 1:
            sub_perms = [p.strip().lower() for p in re.split(r"[+&]", clauses[0]) if p.strip()]
            if sub_perms == ["developer"]:
                return False
            if sub_perms == ["premium"]:
                await embeds.warn(ctx, "To use this command you need to **boost this server**")
                return False
            if sub_perms == ["real_owner"]:
                await embeds.warn(ctx, "You're **missing** permission: `server owner`")
                return False

            missing = [sp for sp in sub_perms if not await _check_sub_perm(sp)]
            display = ["server owner" if sp == "real_owner" else sp.replace("_", " ") for sp in (missing or sub_perms)]
            formatted = " and ".join(f"`{p}`" for p in display)
            await embeds.warn(ctx, f"You're **missing** permission: {formatted}")
            return False

        # Multiple clauses
        clause_displays = []
        for clause in clauses:
            sub_perms = [p.strip().lower() for p in re.split(r"[+&]", clause) if p.strip()]
            if len(sub_perms) == 1:
                sp = sub_perms[0]
                disp = "server owner" if sp == "real_owner" else sp.replace("_", " ")
                clause_displays.append(f"`{disp}`")
            else:
                disp_subs = ["server owner" if sp == "real_owner" else sp.replace("_", " ") for sp in sub_perms]
                clause_displays.append("(" + " and ".join(f"`{p}`" for p in disp_subs) + ")")

        formatted = " or ".join(clause_displays)
        await embeds.warn(ctx, f"You're **missing** permission: {formatted}")
        return False

    return commands.check(predicate)


async def setup(bot: commands.Bot):
    cog = PermissionHandler(bot)
    await bot.add_cog(cog)
    bot.add_check(cog.bot_permission_check)
