import discord

USER_FLAG_BADGES = (
    ("staff", "Discord Staff", "🛡️"),
    ("partner", "Partnered Server Owner", "🤝"),
    ("hypesquad", "HypeSquad Events", "🎪"),
    ("hypesquad_bravery", "HypeSquad Bravery", "💜"),
    ("hypesquad_brilliance", "HypeSquad Brilliance", "💛"),
    ("hypesquad_balance", "HypeSquad Balance", "💚"),
    ("bug_hunter", "Bug Hunter", "🐛"),
    ("bug_hunter_level_2", "Bug Hunter Gold", "🐛"),
    ("early_supporter", "Early Supporter", "⭐"),
    ("team_user", "Team User", "👥"),
    ("verified_bot", "Verified Bot", "✅"),
    ("early_verified_bot_developer", "Early Verified Bot Developer", "🤖"),
    ("discord_certified_moderator", "Moderator Programs Alumni", "🛡️"),
    ("bot_http_interactions", "HTTP Bot", "🔗"),
    ("active_developer", "Active Developer", "🔧"),
)


def format_ordinal(position: int) -> str:
    try:
        pos_int = int(position)
    except (ValueError, TypeError):
        return str(position)
    if 11 <= (pos_int % 100) <= 13:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(pos_int % 10, "th")
    return f"{pos_int:,}{suffix}"


def get_join_position(member: discord.Member) -> tuple[str, str]:
    if not getattr(member, "guild", None) or not member.joined_at:
        return "N/A", "N/A"

    members = sorted(
        [m for m in member.guild.members if m.joined_at],
        key=lambda m: (m.joined_at, m.id),
    )
    try:
        position = members.index(member) + 1
    except ValueError:
        position = sum(1 for m in member.guild.members if m.joined_at and m.joined_at <= member.joined_at)
    return str(position), format_ordinal(position)


def format_user_badges(user: discord.abc.User, icons: bool = False) -> str:
    flags = getattr(user, "public_flags", None)
    if not flags:
        return "N/A"

    items = []
    for attr, label, icon in USER_FLAG_BADGES:
        if getattr(flags, attr, False):
            items.append(icon if icons else label)

    return " ".join(items) if items else "N/A"


def apply_variable_map(content: str, variables: dict[str, str]) -> str:
    for var in sorted(variables, key=len, reverse=True):
        content = content.replace(var, variables[var])
    return content


def get_user_nick(user: discord.abc.User) -> str:
    nick = getattr(user, "nick", None)
    if nick:
        return nick
    global_name = getattr(user, "global_name", None)
    if global_name:
        return global_name
    return user.name


def resolve_embed_user(
    guild: discord.Guild | None,
    user: discord.Member | discord.User | None,
) -> discord.Member | discord.User | None:
    if not user or not guild:
        return user
    if isinstance(user, discord.Member):
        return user
    return guild.get_member(user.id) or user
