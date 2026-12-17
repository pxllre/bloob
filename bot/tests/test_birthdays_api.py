"""Unit tests for the dashboard's Birthdays internal API (adore/api/routes/birthdays.py)."""

from __future__ import annotations

import pathlib
import sys
from datetime import date
from types import SimpleNamespace

import discord
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
for _path in (ROOT / "adore", ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from api.routes import birthdays as bday_api  # noqa: E402


class FakeRole:
    def __init__(
        self,
        rid: int,
        name: str,
        position: int = 5,
        *,
        default: bool = False,
        managed: bool = False,
        color: int = 0,
    ):
        self.id = rid
        self.name = name
        self.position = position
        self.mention = f"<@&{rid}>"
        self._default = default
        self.managed = managed
        self.colour = SimpleNamespace(value=color)

    def is_default(self) -> bool:
        return self._default

    def __ge__(self, other: FakeRole) -> bool:
        return self.position >= other.position


class FakeChannel:
    def __init__(
        self,
        cid: int,
        name: str,
        *,
        can_send: bool = True,
        can_embed: bool = True,
        position: int = 0,
        is_thread: bool = False,
    ):
        self.id = cid
        self.name = name
        self.mention = f"<#{cid}>"
        self.can_send = can_send
        self.can_embed = can_embed
        self.position = position
        self.category = None
        self.is_thread = is_thread
        self.archived = False
        self.type = discord.ChannelType.public_thread if is_thread else discord.ChannelType.text


class FakeMember:
    def __init__(self, uid: int, guild, *, can_dm: bool = True, roles: list[FakeRole] | None = None):
        self.id = uid
        self.guild = guild
        self.name = f"user{uid}"
        self.mention = f"<@{uid}>"
        self.can_dm = can_dm
        self.roles = list(roles or [])
        self.sent: list[dict] = []
        self.removed_roles: list[int] = []

    async def send(self, content=None, **kwargs):
        if not self.can_dm:
            raise discord.Forbidden(
                SimpleNamespace(status=403, reason="Forbidden"), "Cannot send messages to this user"
            )
        self.sent.append({"content": content, **kwargs})
        return SimpleNamespace(id=1)

    async def remove_roles(self, *roles, reason: str | None = None):
        for role in roles:
            self.removed_roles.append(role.id)
            if role in self.roles:
                self.roles.remove(role)


class FakeGuild:
    def __init__(
        self,
        gid: int = 100,
        *,
        manage_roles: bool = True,
        bot_top_pos: int = 10,
        channels: dict[int, FakeChannel] | None = None,
        roles: dict[int, FakeRole] | None = None,
    ):
        self.id = gid
        self.name = "Test Server"
        self.me = SimpleNamespace(
            id=999,
            guild_permissions=SimpleNamespace(manage_roles=manage_roles),
            top_role=FakeRole(999, "bloob", position=bot_top_pos),
        )
        self._channels = channels or {}
        self._roles = roles or {}
        self._members: dict[int, FakeMember] = {}

    @property
    def text_channels(self):
        return [c for c in self._channels.values() if not c.is_thread]

    @property
    def threads(self):
        return [c for c in self._channels.values() if c.is_thread]

    @property
    def roles(self):
        return list(self._roles.values())

    def get_channel(self, cid: int):
        return self._channels.get(cid)

    def get_channel_or_thread(self, cid: int):
        return self._channels.get(cid)

    def get_role(self, rid: int):
        return self._roles.get(rid)

    def get_member(self, uid: int):
        return self._members.get(uid)

    async def fetch_member(self, uid: int):
        m = self._members.get(uid)
        if m is None:
            raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "Unknown Member")
        return m


class FakeFind:
    async def resolve_message_channel(self, guild: FakeGuild, cid: int):
        return guild.get_channel_or_thread(cid)

    def message_channel_perms(self, channel: FakeChannel, _member):
        return channel.can_send, channel.can_embed


class FakeGuildsDB:
    def __init__(self, config: dict | None = None, grants: dict[int, dict] | None = None):
        self.config = dict(config or {})
        self.grants = dict(grants or {})

    async def get_birthday_config(self, _guild_id: str):
        return dict(self.config) if self.config else None

    async def set_birthday_enabled(self, _guild_id: str, enabled: bool):
        self.config["enabled"] = enabled
        return True

    async def set_birthday_channel(self, _guild_id: str, channel_id: int | None):
        self.config["channel_id"] = channel_id
        return True

    async def set_birthday_role(self, _guild_id: str, role_id: int | None):
        self.config["role_id"] = role_id
        return True

    async def get_birthday_role_grant(self, guild_id: str, grant_id: int):
        grant = self.grants.get(grant_id)
        if grant and str(grant["guild_id"]) == str(guild_id):
            return dict(grant)
        return None

    async def remove_birthday_role_grant(self, grant_id: int):
        return self.grants.pop(grant_id, None) is not None


class FakeUsersDB:
    def __init__(self, birthdays: dict[str, date] | None = None):
        self.birthdays = birthdays or {}

    async def get(self, user_id: str):
        b = self.birthdays.get(user_id)
        return {"birthday": b} if b else None


class FakeEmbedParser:
    def __init__(self):
        self.sent: list[tuple] = []

    def replacevariables(self, text: str, fake_ctx) -> str:
        return text.replace("{user.mention}", fake_ctx.author.mention).replace("{guild.name}", fake_ctx.guild.name)

    def parse(self, text: str, fake_ctx, allow_mention_flag: bool = False):
        if text.startswith("{container}"):
            return ("CONTAINER_VIEW", None, None, None)
        return ("EMBED_OBJ", "VIEW_OBJ", "EMBED_CONTENT", None)

    async def send(self, channel, message: str, member, allow_mention_flag: bool = False):
        self.sent.append((channel.id, message, member.id, allow_mention_flag))
        return SimpleNamespace(id=555)


class FakePerms:
    def __init__(self, dangerous: dict[int, list[str]] | None = None):
        self.dangerous = dangerous or {}

    def has_dangerous_perms(self, role: FakeRole) -> list[str]:
        return self.dangerous.get(role.id, [])


def make_bot(
    guild: FakeGuild | None = None,
    *,
    config: dict | None = None,
    grants: dict[int, dict] | None = None,
    dangerous: dict[int, list[str]] | None = None,
    birthdays: dict[str, date] | None = None,
):
    g = guild or FakeGuild()
    return SimpleNamespace(
        get_guild=lambda gid: g if gid == g.id else None,
        find=FakeFind(),
        guildsdb=FakeGuildsDB(config, grants),
        usersdb=FakeUsersDB(birthdays),
        embedparser=FakeEmbedParser(),
        perms=FakePerms(dangerous),
    )


@pytest.mark.asyncio
async def test_guild_meta_reports_channel_perms_and_role_assignability():
    ch_ok = FakeChannel(200, "birthdays", can_send=True, can_embed=True, position=0)
    ch_no_embed = FakeChannel(201, "plain-only", can_send=True, can_embed=False, position=1)
    th = FakeChannel(202, "party-thread", can_send=False, can_embed=False, is_thread=True)
    r_default = FakeRole(100, "@everyone", position=0, default=True)
    r_ok = FakeRole(300, "Birthday Star", position=5, color=0xFF8800)
    r_high = FakeRole(301, "Admin", position=15)
    r_managed = FakeRole(302, "Booster", position=4, managed=True)
    r_danger = FakeRole(303, "Mod", position=3)
    guild = FakeGuild(
        manage_roles=True,
        channels={200: ch_ok, 201: ch_no_embed, 202: th},
        roles={100: r_default, 300: r_ok, 301: r_high, 302: r_managed, 303: r_danger},
    )
    bot = make_bot(guild, dangerous={303: ["ban_members"]})

    meta = await bday_api.guild_meta(bot, 100)
    assert meta["ok"] is True
    assert meta["canManageRoles"] is True
    assert [c["id"] for c in meta["channels"]] == ["200", "201", "202"]
    assert meta["channels"][1]["canEmbed"] is False
    assert meta["channels"][2]["thread"] is True
    assert meta["channels"][2]["canSend"] is False

    # Excludes @everyone and managed roles; flags too_high and dangerous
    roles_by_id = {r["id"]: r for r in meta["roles"]}
    assert set(roles_by_id) == {"300", "301", "303"}
    assert roles_by_id["300"]["assignable"] is True
    assert roles_by_id["300"]["reason"] is None
    assert roles_by_id["301"]["assignable"] is False
    assert roles_by_id["301"]["reason"] == "too_high"
    assert roles_by_id["303"]["assignable"] is False
    assert roles_by_id["303"]["reason"] == "dangerous"
    assert roles_by_id["303"]["dangerousPerms"] == ["ban members"]


@pytest.mark.asyncio
async def test_set_channel_checks_send_messages_saves_and_disables_on_clear():
    ch_ok = FakeChannel(200, "birthdays", can_send=True, can_embed=True)
    ch_no = FakeChannel(201, "locked", can_send=False)
    guild = FakeGuild(channels={200: ch_ok, 201: ch_no})
    bot = make_bot(guild, config={"enabled": True})

    bad = await bday_api.set_channel(bot, 100, 201)
    assert "Send Messages" in bad["error"]
    assert bot.guildsdb.config.get("channel_id") is None

    missing = await bday_api.set_channel(bot, 100, 999)
    assert "can't find" in missing["error"]

    ok = await bday_api.set_channel(bot, 100, 200)
    assert ok == {"ok": True, "channelId": "200", "channel": "birthdays", "canEmbed": True}
    assert bot.guildsdb.config["channel_id"] == 200

    cleared = await bday_api.set_channel(bot, 100, None)
    assert cleared == {"ok": True, "channelId": None, "disabled": True}
    assert bot.guildsdb.config["channel_id"] is None
    assert bot.guildsdb.config["enabled"] is False


@pytest.mark.asyncio
async def test_set_role_checks_perms_hierarchy_managed_and_dangerous():
    r_ok = FakeRole(300, "Birthday Star", position=5)
    r_high = FakeRole(301, "Admin", position=15)
    r_managed = FakeRole(302, "Booster", position=4, managed=True)
    r_danger = FakeRole(303, "Mod", position=4)
    guild = FakeGuild(roles={300: r_ok, 301: r_high, 302: r_managed, 303: r_danger})
    bot = make_bot(guild, dangerous={303: ["ban_members", "manage_guild"]})

    res_high = await bday_api.set_role(bot, 100, 301)
    assert "above bloob's highest role" in res_high["error"]

    res_managed = await bday_api.set_role(bot, 100, 302)
    assert "can't be given out" in res_managed["error"]

    res_danger = await bday_api.set_role(bot, 100, 303)
    assert "dangerous permissions" in res_danger["error"]
    assert "ban members" in res_danger["error"]

    res_ok = await bday_api.set_role(bot, 100, 300)
    assert res_ok == {"ok": True, "roleId": "300", "role": "Birthday Star"}
    assert bot.guildsdb.config["role_id"] == 300

    # Missing Manage Roles
    guild_no_perm = FakeGuild(manage_roles=False, roles={300: r_ok})
    bot_no_perm = make_bot(guild_no_perm)
    res_no_perm = await bday_api.set_role(bot_no_perm, 100, 300)
    assert "Manage Roles" in res_no_perm["error"]


@pytest.mark.asyncio
async def test_revoke_grant_removes_role_and_deletes_row():
    role = FakeRole(300, "Birthday Star", position=5)
    guild = FakeGuild(roles={300: role})
    member = FakeMember(42, guild, roles=[role])
    guild._members[42] = member
    bot = make_bot(
        guild,
        grants={
            7: {"id": 7, "guild_id": 100, "user_id": 42, "role_id": 300},
            8: {"id": 8, "guild_id": 100, "user_id": 99, "role_id": 300},  # left server
        },
    )

    missing = await bday_api.revoke_grant(bot, 100, 999)
    assert "already expired" in missing["error"]

    res = await bday_api.revoke_grant(bot, 100, 7, actor_id=1)
    assert res == {"ok": True, "grantId": 7, "removedFromMember": True}
    assert 300 in member.removed_roles
    assert 7 not in bot.guildsdb.grants

    # Member left server -> still deletes DB grant cleanly
    res_left = await bday_api.revoke_grant(bot, 100, 8, actor_id=1)
    assert res_left == {"ok": True, "grantId": 8, "removedFromMember": False}
    assert 8 not in bot.guildsdb.grants


@pytest.mark.asyncio
async def test_preview_message_applies_birthday_vars_strips_flag_and_handles_modes():
    ch = FakeChannel(200, "birthdays")
    role = FakeRole(300, "Birthday Star")
    guild = FakeGuild(channels={200: ch}, roles={300: role})
    member = FakeMember(42, guild)
    guild._members[42] = member
    bot = make_bot(
        guild,
        config={"channel_id": 200, "role_id": 300},
        birthdays={"42": date(2000, 10, 2)},
    )

    res = await bday_api.preview_message(
        bot,
        100,
        42,
        "Happy birthday {user.mention}! {birthday.date} in {birthday.channel} ({birthday.role.name}) --mention",
    )
    assert res == {"ok": True}
    assert len(member.sent) == 1
    assert "October 2" in member.sent[0]["content"]
    assert "<#200>" in member.sent[0]["content"]
    assert "Birthday Star" in member.sent[0]["content"]
    assert "--mention" not in member.sent[0]["content"]

    # Embed script
    res_embed = await bday_api.preview_message(bot, 100, 42, "{embed}$v{description: Happy {birthday.date}!}")
    assert res_embed == {"ok": True}
    assert member.sent[-1]["embed"] == "EMBED_OBJ"

    # Container script
    res_container = await bday_api.preview_message(bot, 100, 42, "{container}$v{text: Happy {birthday.date}!}")
    assert res_container == {"ok": True}
    assert member.sent[-1]["view"] == "CONTAINER_VIEW"

    # DMs closed
    member_closed = FakeMember(43, guild, can_dm=False)
    guild._members[43] = member_closed
    res_closed = await bday_api.preview_message(bot, 100, 43, None)
    assert "couldn't DM you" in res_closed["error"]


@pytest.mark.asyncio
async def test_test_message_posts_in_configured_channel_with_pings_and_embed_rules():
    ch = FakeChannel(200, "birthdays", can_send=True, can_embed=True)
    ch_no_embed = FakeChannel(201, "no-embeds", can_send=True, can_embed=False)
    guild = FakeGuild(channels={200: ch, 201: ch_no_embed})
    member = FakeMember(42, guild)
    guild._members[42] = member

    # No channel configured
    bot_unconfigured = make_bot(guild, config={})
    res_missing = await bday_api.test_message(bot_unconfigured, 100, 42, None)
    assert "Set a birthday channel first" in res_missing["error"]

    # Missing Embed Links for {embed}
    bot_no_embed = make_bot(guild, config={"channel_id": 201})
    res_no_embed = await bday_api.test_message(bot_no_embed, 100, 42, "{embed}$v{description: Hi!}")
    assert "Embed Links" in res_no_embed["error"]

    # Default message always pings
    bot = make_bot(guild, config={"channel_id": 200}, birthdays={"42": date(2000, 5, 10)})
    res_default = await bday_api.test_message(bot, 100, 42, None, allow_mentions=False)
    assert res_default == {"ok": True, "channel": "birthdays"}
    assert bot.embedparser.sent[-1][3] is True

    # Custom message respects allow_mentions
    res_custom = await bday_api.test_message(bot, 100, 42, "Happy {birthday.date}!", allow_mentions=False)
    assert res_custom == {"ok": True, "channel": "birthdays"}
    assert "May 10" in bot.embedparser.sent[-1][1]
    assert bot.embedparser.sent[-1][3] is False

    # --mention flag inside message strips flag and enables pings
    res_flag = await bday_api.test_message(
        bot, 100, 42, "@everyone Happy {birthday.date}! --mention", allow_mentions=False
    )
    assert res_flag == {"ok": True, "channel": "birthdays"}
    assert "--mention" not in bot.embedparser.sent[-1][1]
    assert bot.embedparser.sent[-1][3] is True
