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


class ColorPicker(discord.ui.Item):
    """Discord's Color Picker (component 28): modals only, inside a Label. discord.py doesn't have it yet."""

    def __init__(self, *, custom_id: str, default: int | None = None, required: bool = True) -> None:
        super().__init__()
        self.custom_id = custom_id
        self.default = default
        self.required = required
        self.value: int | None = default

    @property
    def type(self) -> discord.ComponentType:
        return discord.enums.try_enum(discord.ComponentType, 28)

    @property
    def width(self) -> int:
        return 5

    def to_component_dict(self) -> dict:
        payload = {"type": 28, "custom_id": self.custom_id, "required": self.required}
        if self.default is not None:
            payload["default"] = self.default
        return payload

    def _handle_submit(self, interaction, data, resolved) -> None:
        self.value = data.get("value")


class ColorForm(discord.ui.Modal):
    def __init__(self, role: discord.Role | None, gradient: bool) -> None:
        super().__init__(title="Role color", timeout=300)
        self.submitted: discord.Interaction | None = None
        color = role.color.value if role and role.color.value else None
        self.first = ColorPicker(custom_id="color", default=color)
        self.add_item(discord.ui.Label(text="Color", component=self.first))
        self.second = None
        if gradient:
            second = role.secondary_colour if role else None
            self.second = ColorPicker(custom_id="second", required=False, default=second.value if second else None)
            self.add_item(
                discord.ui.Label(
                    text="Second color", description="Leave empty for a solid color", component=self.second
                )
            )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.submitted = interaction
        await interaction.response.defer(thinking=True)
        self.stop()


async def pick_role_color(ctx, role: discord.Role | None) -> str | None:
    """Open Discord's colour picker for a slash command and return the picked colours as hex text.
    The command's reply then goes to the form's submit. ``None`` if the form couldn't open or wasn't sent;
    ``ctx.interaction.response.is_done()`` tells the two apart."""
    form = ColorForm(role, has_gradient_colors(ctx.guild))
    try:
        await ctx.interaction.response.send_modal(form)
    except discord.HTTPException:
        return None
    if await form.wait() or form.submitted is None or form.first.value is None:
        return None
    ctx.interaction = form.submitted
    second = form.second.value if form.second else None
    return f"#{form.first.value:06x}" + (f" #{second:06x}" if second is not None else "")
