from __future__ import annotations

import discord

ColorResult = tuple[object, object | None]


def has_gradient_colors(guild: discord.Guild) -> bool:
    return "ENHANCED_ROLE_COLORS" in guild.features


async def parse_role_colors(
    finder,
    color_input: str,
) -> tuple[ColorResult | None, str | None]:
    """Parse one or two colors from user input."""
    if not color_input or not color_input.strip():
        return None, "Invalid input"

    parts = color_input.split()
    if len(parts) >= 2:
        primary = await finder.color(parts[0])
        secondary = await finder.color(parts[1])
        if primary.found and secondary.found:
            return (primary, secondary), None

    result = await finder.color(color_input)
    if not result.found:
        return None, result.error
    return (result, None), None


async def apply_role_color(
    role: discord.Role,
    primary: int,
    secondary: int | None = None,
    *,
    reason: str,
) -> None:
    if secondary is not None:
        await role.edit(
            color=discord.Color(primary),
            secondary_colour=discord.Color(secondary),
            tertiary_colour=None,
            reason=reason,
        )
    else:
        await role.edit(
            color=discord.Color(primary),
            secondary_colour=None,
            tertiary_colour=None,
            reason=reason,
        )


def format_color_message(
    role: discord.Role,
    primary_hex: str,
    secondary_hex: str | None = None,
) -> str:
    if secondary_hex:
        return f"Successfully changed {role.mention} to a **gradient** (`#{primary_hex}` → `#{secondary_hex}`)"
    return f"Successfully changed {role.mention} color to **#{primary_hex}**"
