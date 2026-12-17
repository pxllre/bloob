"""Appeals sent through a server's bloob.lol appeal page (tools/dashboard/server/appeals.ts).

The dashboard stores each appeal in ``guild_appeals`` and calls the bot (api/routes/settings.py): ``posted`` puts a
review card with Approve and Reject buttons in the review channel and a line in the log channel (both picked on the
dashboard's Appeals page, ``guilds.appeal_review_channel`` / ``appeal_log_channel``); ``decide`` is the dashboard's
Approve / Reject. The card's buttons (events/appeal_buttons.py) decide the same way, so the logic lives here once.
"""

from __future__ import annotations

import logging
import time

import discord
from database.models._sql import decode_json
from discord.utils import escape_markdown
from utils.constants import emote

log = logging.getLogger(__name__)

# what can be appealed (the dashboard's KINDS): never kicks, warns, image or reaction mutes
KINDS = {"ban": "Ban", "timeout": "Timeout", "jail": "Jail", "mute": "Mute"}
PAST = {"ban": "banned", "timeout": "timed out", "jail": "jailed", "mute": "muted"}
LIFT = {
    "ban": "Why should you be unbanned?",
    "timeout": "Why should your timeout be removed?",
    "jail": "Why should you be unjailed?",
    "mute": "Why should you be unmuted?",
}
LIFTED = {
    "ban": "You're unbanned and can join again.",
    "timeout": "Your timeout has been removed.",
    "jail": "You're out of jail.",
    "mute": "You're unmuted.",
}


def answers_of(kind: str, raw) -> list[tuple[str, str]]:
    """Questions and answers; appeals sent before forms existed stored ``{why, lift, extra}``."""
    raw = decode_json(raw)
    if isinstance(raw, list):
        return [(str(x.get("q", "")), str(x.get("a", ""))) for x in raw if isinstance(x, dict) and x.get("a")]
    if isinstance(raw, dict):
        old = [
            (f"Why were you {PAST.get(kind, 'punished')}?", raw.get("why")),
            (LIFT.get(kind, "Why should it be lifted?"), raw.get("lift")),
            ("Is there anything else we should know?", raw.get("extra")),
        ]
        return [(q, str(a)) for q, a in old if a]
    return []


async def _channel(bot, guild: discord.Guild, column: str):
    channel_id = await bot.pg.fetchval(f"SELECT {column} FROM guilds WHERE guild_id = $1", guild.id)
    channel = guild.get_channel_or_thread(channel_id) if channel_id else None
    return channel if isinstance(channel, (discord.TextChannel, discord.Thread)) else None


def _card(row, user_text: str, footer: str | None = None) -> discord.ui.LayoutView:
    """The review card: who, which punishment, the reason and the answers; buttons while it's pending."""
    lines = [f"### {emote.bloob} {KINDS.get(row['punishment'], 'Punishment')} appeal", user_text]
    if row["case_id"]:
        lines.append(f"**Case**: #{row['case_id']}")
    if row["reason"]:
        lines.append(f"**Reason**: {escape_markdown(row['reason'])}")
    body = "\n\n".join(
        f"**{escape_markdown(q)}**\n" + "\n".join(f"> {line}" for line in a[:900].splitlines())
        for q, a in answers_of(row["punishment"], row["answers"])
    )
    items: list[discord.ui.Item] = [discord.ui.TextDisplay("\n".join(lines))]
    if body:
        items += [discord.ui.Separator(), discord.ui.TextDisplay(body[:3500])]
    if footer:
        items += [discord.ui.Separator(), discord.ui.TextDisplay(footer)]
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(*items))
    if not footer:
        view.add_item(
            discord.ui.ActionRow(
                discord.ui.Button(
                    label="Approve", style=discord.ButtonStyle.success, custom_id=f"bloob:appeal:approve:{row['id']}"
                ),
                discord.ui.Button(
                    label="Reject", style=discord.ButtonStyle.danger, custom_id=f"bloob:appeal:deny:{row['id']}"
                ),
            )
        )
    # answered by events/appeal_buttons.py's dynamic items, after restarts too
    view.stop()
    return view


async def _row(bot, guild_id: int, appeal_id: int):
    return await bot.pg.fetchrow(
        """SELECT a.id, a.user_id, a.punishment, a.case_id, a.answers, a.status, a.review_channel_id,
                  a.review_message_id, c.reason
           FROM guild_appeals a LEFT JOIN guild_cases c ON c.guild_id = a.guild_id AND c.case_id = a.case_id
           WHERE a.id = $1 AND a.guild_id = $2""",
        appeal_id,
        guild_id,
    )


async def _log(bot, guild: discord.Guild, text: str):
    channel = await _channel(bot, guild, "appeal_log_channel")
    if channel is None:
        return
    view = discord.ui.LayoutView()
    view.add_item(discord.ui.Container(discord.ui.TextDisplay(text)))
    try:
        await channel.send(view=view, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException as e:
        log.info("appeal log in %s failed: %s", guild.id, e)


def _who(user_id: int) -> str:
    return f"<@{user_id}> (`{user_id}`)"


async def posted(bot, guild_id: int, _user: int, data: dict):
    """A new appeal: the review card and the log line."""
    guild = bot.get_guild(guild_id)
    row = await _row(bot, guild_id, int(data.get("appeal") or 0)) if guild else None
    if row is None:
        return None, "not_found"
    label = KINDS.get(row["punishment"], "punishment").lower()
    channel = await _channel(bot, guild, "appeal_review_channel")
    if channel is not None:
        try:
            msg = await channel.send(
                view=_card(row, f"**From**: {_who(row['user_id'])}"), allowed_mentions=discord.AllowedMentions.none()
            )
            await bot.pg.execute(
                "UPDATE guild_appeals SET review_channel_id = $1, review_message_id = $2 WHERE id = $3",
                channel.id,
                msg.id,
                row["id"],
            )
        except discord.HTTPException as e:
            log.info("appeal review card in %s failed: %s", guild.id, e)
    await _log(bot, guild, f"{emote.bloob} {_who(row['user_id'])} sent a **{label}** appeal (#{row['id']}).")
    return {}, None


async def _lift(bot, guild: discord.Guild, user_id: int, kind: str, reason: str):
    """Discord's ban and timeout directly; jail and mutes end now, so the expiry loop gives the roles back."""
    if kind == "ban":
        try:
            await guild.unban(discord.Object(user_id), reason=reason)
        except discord.NotFound:
            pass
        await bot.pg.execute("DELETE FROM guild_hardbans WHERE guild_id = $1 AND user_id = $2", guild.id, user_id)
    elif kind == "timeout":
        member = guild.get_member(user_id)
        if member is None:
            try:
                member = await guild.fetch_member(user_id)
            except discord.NotFound:
                return
        await member.edit(timed_out_until=None, reason=reason)
    elif kind == "jail":
        await bot.pg.execute(
            "UPDATE guild_jails SET expires_at = now() WHERE guild_id = $1 AND user_id = $2", guild.id, user_id
        )
    else:
        await bot.pg.execute(
            "UPDATE guild_mutes SET expires_at = now() WHERE guild_id = $1 AND user_id = $2 AND mute_type = $3",
            guild.id,
            user_id,
            kind,
        )


async def _invite(guild: discord.Guild) -> str | None:
    """An approved ban's "Join back": the vanity link, else a one-use 7-day invite."""
    if guild.vanity_url_code:
        return f"https://discord.gg/{guild.vanity_url_code}"
    order = [guild.system_channel, *sorted(guild.text_channels, key=lambda c: c.position)]
    for channel in [c for i, c in enumerate(order) if c and c not in order[:i]][:4]:
        try:
            made = await channel.create_invite(max_age=604800, max_uses=1, unique=True, reason="Ban appeal approved")
            return made.url
        except discord.HTTPException:
            continue
    return None


async def _tell(bot, guild: discord.Guild, user_id: int, kind: str, approved: bool) -> bool:
    label = KINDS[kind].lower()
    text = (
        f"### {emote.bloob} Appeal approved\nYour {label} appeal in **{escape_markdown(guild.name)}** was approved. {LIFTED[kind]}"
        if approved
        else f"### {emote.bloob} Appeal rejected\nYour {label} appeal in **{escape_markdown(guild.name)}** was rejected."
    )
    items: list[discord.ui.Item] = [discord.ui.TextDisplay(text)]
    if approved and kind == "ban" and (invite := await _invite(guild)):
        items.append(discord.ui.ActionRow(discord.ui.Button(label="Join back", url=invite)))
    view = discord.ui.LayoutView()
    view.add_item(discord.ui.Container(*items))
    try:
        user = bot.get_user(user_id) or await bot.fetch_user(user_id)
        await user.send(view=view)
        return True
    except discord.HTTPException:
        return False


async def decide(bot, guild_id: int, reviewer_id: int, data: dict):
    """Approve (lifts the punishment) or reject; the user is DMed, the card loses its buttons, the log gets a line."""
    guild = bot.get_guild(guild_id)
    approve = data.get("decision") == "approve"
    if guild is None or (not approve and data.get("decision") != "deny"):
        return None, "not_found"
    row = await _row(bot, guild_id, int(data.get("appeal") or 0))
    if row is None or row["status"] != "pending" or row["punishment"] not in KINDS:
        return None, "gone"
    reviewer = guild.get_member(reviewer_id)
    if approve:
        try:
            await _lift(bot, guild, row["user_id"], row["punishment"], f"Appeal approved by {reviewer or reviewer_id}")
        except discord.HTTPException as e:
            log.info("appeal lift in %s failed: %s", guild.id, e)
            return None, "lift_failed"
    status = "approved" if approve else "denied"
    done = await bot.pg.execute(
        "UPDATE guild_appeals SET status = $1, reviewer_id = $2, reviewed_at = now() WHERE id = $3 AND status = 'pending'",
        status,
        reviewer_id,
        row["id"],
    )
    if done.endswith(" 0"):
        return None, "gone"
    word = "Approved" if approve else "Rejected"
    footer = f"{emote.approve if approve else emote.deny} **{word}** by <@{reviewer_id}> <t:{int(time.time())}:R>"
    if row["review_message_id"] and (channel := guild.get_channel_or_thread(row["review_channel_id"])):
        try:
            await channel.get_partial_message(row["review_message_id"]).edit(
                view=_card(row, f"**From**: {_who(row['user_id'])}", footer)
            )
        except discord.HTTPException:
            pass
    dm = await _tell(bot, guild, row["user_id"], row["punishment"], approve)
    label = KINDS[row["punishment"]].lower()
    await _log(
        bot,
        guild,
        f"{emote.bloob} <@{reviewer_id}> **{word.lower()}** {_who(row['user_id'])}'s {label} appeal (#{row['id']}).",
    )
    return {"status": status, "dm": dm}, None
