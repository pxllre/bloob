"""Embed/container templates for the phone system."""

from __future__ import annotations

import random

import discord
from discord.ext import commands


class _FakeCtx:
    def __init__(
        self,
        *,
        guild: discord.Guild | None,
        author: discord.abc.User,
        channel: discord.abc.Messageable,
    ):
        self.guild = guild
        self.author = author
        self.channel = channel


def _apply_extra_vars(template: str, extra: dict[str, str] | None) -> str:
    if not extra:
        return template
    for key, value in extra.items():
        template = template.replace(key, value)
    return template


async def send_template(
    bot: commands.Bot,
    destination: commands.Context | discord.abc.Messageable,
    template: str,
    *,
    user: discord.abc.User,
    guild: discord.Guild | None = None,
    extra: dict[str, str] | None = None,
) -> discord.Message | None:
    """Parse and send an embed/container template.

    Prefer ``ctx.send`` for command contexts so hybrid/slash interactions are
    acknowledged correctly (``channel.send`` can 50001 Missing Access).
    """
    if isinstance(destination, commands.Context):
        channel = destination.channel
        guild = guild or destination.guild
        send = destination.send
    else:
        channel = destination
        send = destination.send

    fake_ctx = _FakeCtx(guild=guild, author=user, channel=channel)
    content = _apply_extra_vars(template, extra)
    content = bot.embedparser.replacevariables(content, fake_ctx)
    parsed = bot.embedparser.parse(content, fake_ctx)

    if content.startswith("{container}"):
        view = parsed[0]
        return await send(view=view)

    embed, view, msg_content, _ = parsed
    kwargs = {"embed": embed}
    if view:
        kwargs["view"] = view
    if msg_content:
        kwargs["content"] = msg_content
    return await send(**kwargs)


async def respond_template(
    bot: commands.Bot,
    interaction: discord.Interaction,
    template: str,
    *,
    user: discord.abc.User,
    ephemeral: bool = True,
    extra: dict[str, str] | None = None,
) -> None:
    """Parse a template and reply on an interaction."""
    fake_ctx = _FakeCtx(
        guild=interaction.guild,
        author=user,
        channel=interaction.channel,
    )
    content = _apply_extra_vars(template, extra)
    content = bot.embedparser.replacevariables(content, fake_ctx)
    parsed = bot.embedparser.parse(content, fake_ctx)

    if content.startswith("{container}"):
        await interaction.response.send_message(view=parsed[0], ephemeral=ephemeral)
        return

    embed, view, msg_content, _ = parsed
    kwargs = {"embed": embed, "ephemeral": ephemeral}
    if view:
        kwargs["view"] = view
    if msg_content:
        kwargs["content"] = msg_content
    await interaction.response.send_message(**kwargs)


def phone_profile_container(
    *,
    name: str,
    user_id: int,
    phone_id,
    display: str,
    receiving: str,
    banned: str,
    calls: int,
    hangups: int,
    warns: int = 0,
    label: str = "",
) -> str:
    """Whois-style container used for staff report lookups."""
    header = f"**{name}**"
    if label:
        header = f"**{label}**\n{header}"
    body = f"**CallerID** `{phone_id}`\n**Display** {display}\n**Receiving** {receiving} ∙ **Banned** {banned}"
    footer = f"-# Calls {calls} ∙ Hangups {hangups}"
    if warns:
        footer += f" ∙ Warns {warns}"
    footer += f" ∙ `{user_id}`"
    return (
        "{container}$v"
        f"{{section: {header} && {{user.avatar}}}}$v"
        "{separator}$v"
        f"{{text: {body}}}$v"
        "{separator}$v"
        f"{{text: {footer}}}"
    )


def phone_lookup_embed(
    *,
    user_id: int,
    display: str,
    username: str,
    receiving: str,
    banned: str,
    calls: int,
    hangups: int,
    ban_reason: str,
) -> str:
    return (
        "{embed}$v"
        "{author: {user.name} && {user.avatar}}$v"
        "{title: Phone lookup}$v"
        f"{{field: User ID && `{user_id}` && true}}$v"
        f"{{field: Caller ID && {display} && true}}$v"
        f"{{field: Username && {username} && true}}$v"
        f"{{field: Receiving && {receiving} && true}}$v"
        f"{{field: Banned && {banned} && true}}$v"
        f"{{field: Ban reason && {ban_reason} && false}}$v"
        f"{{field: Phone Stats && **Calls**: {calls} ∙ **Disconnects**: {hangups} && false}}"
    )


def phone_hint(tip: str) -> str:
    return f"\n\n> **HINT:** {tip}"


def ringing_user_message(phone_id: int) -> str:
    return (
        f"`#{phone_id}` is trying to **call you** on bloob phone.\n"
        "Accept or reject below."
        f"{phone_hint('press **Accept** to connect, **Reject** to decline, or **Disable** to stop getting calls')}"
    )


def ringing_server_message(phone_id: int) -> str:
    return (
        f"`#{phone_id}` is trying to **call** this phone line from another server.\n"
        "Accept or reject below."
        f"{phone_hint('anyone here can **Accept** or **Reject** this call, **Disable** turns off server calls')}"
    )


def accepted_user_message() -> str:
    return f"You **accepted** the call.{phone_hint('use **/call end** or type **hangup** to end the call')}"


def accepted_server_message(accepter: discord.abc.User) -> str:
    return (
        f"Call **accepted** by {accepter.mention}."
        f"{phone_hint('use **/call end** or type **hangup** in this channel to disconnect')}"
    )


def rejected_call_message() -> str:
    return (
        f"The call was **rejected**.{phone_hint('use **/call user** or **/call server** when you want to try again')}"
    )


def disabled_call_message(user: discord.abc.User, server_call: bool) -> str:
    hint = phone_hint("turn them back on in **/call menu**")
    if server_call:
        return f"Server calls **turned off** by {user.mention}.{hint}"
    return f"Calls **turned off**. Nobody can call you now.{hint}"


def missed_call_message() -> str:
    return "The call **timed out**." + phone_hint("you won't get random calls until you make one with **/call user**")


def connected_user_message(display: str) -> str:
    return (
        f"You're **connected** as **{display}**."
        f"{phone_hint('use **/call end** or type **hangup** anytime to end an active call')}"
    )


def connected_server_message(*, accepter: discord.abc.User | None = None) -> str:
    if accepter is not None:
        text = (
            f"Servers are **connected**. Accepted by {accepter.mention}. "
            "Text and reactions are relayed in the phone channel."
        )
    else:
        text = "Servers are **connected**. Text and reactions are relayed in the phone channel."
    return text + phone_hint("use **/call end** or type **hangup** anytime to end the call")


_DISCONNECT_HINTS = (
    "turn **User Calls** off in **/call menu** to stop receiving DM calls",
    "block a caller id in **/call menu** to avoid matching them again",
    "use **/call report** with a caller id if someone is abusive",
    "use **/call end** or type **hangup** anytime to end an active call",
    "set a custom username for calls in **/call menu**",
    "server calls can be ended by anyone with **/call end** in the phone server",
)


def disconnect_hint() -> str:
    return phone_hint(random.choice(_DISCONNECT_HINTS))
