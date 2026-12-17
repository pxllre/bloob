"""Unit tests for the dashboard's Confessions internal API (adore/api/routes/confessions.py)."""

from __future__ import annotations

import pathlib
import sys
from types import SimpleNamespace

import discord
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
for _path in (ROOT / "adore", ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from api.routes import confessions as conf_api  # noqa: E402


class FakeChannel:
    def __init__(self, cid: int, name: str, *, send: bool = True, embed: bool = True, is_text: bool = True):
        self.id = cid
        self.name = name
        self._perms = SimpleNamespace(send_messages=send, embed_links=embed)
        self.deleted_ids: list[int] = []
        self._is_text = is_text

    def permissions_for(self, _member):
        return self._perms

    def get_partial_message(self, mid: int):
        channel = self

        class _Partial:
            async def delete(self):
                channel.deleted_ids.append(mid)

        return _Partial()


class FakeTextChannel(discord.TextChannel):
    def __init__(self, cid: int, name: str, *, send: bool = True, embed: bool = True):
        self.id = cid
        self.name = name
        self._perms = SimpleNamespace(send_messages=send, embed_links=embed)
        self.deleted_ids: list[int] = []

    def permissions_for(self, _member):
        return self._perms

    def get_partial_message(self, mid: int):
        channel = self

        class _Partial:
            async def delete(self):
                channel.deleted_ids.append(mid)

        return _Partial()


class FakeGuild:
    def __init__(self, gid: int = 100, owner_id: int = 1, channels: dict[int, FakeTextChannel] | None = None):
        self.id = gid
        self.owner_id = owner_id
        self.me = SimpleNamespace(id=999)
        self._channels = channels or {}
        self._members: dict[int, object] = {}

    def get_channel(self, cid: int):
        return self._channels.get(cid)

    def get_channel_or_thread(self, cid: int):
        return self._channels.get(cid)

    def get_member(self, uid: int):
        return self._members.get(uid)


class FakePG:
    def __init__(self):
        self.executed: list[tuple[str, tuple]] = []
        self.next_number = 7

    async def fetchval(self, query: str, *args, **kwargs):
        return self.next_number

    async def execute(self, query: str, *args, **kwargs):
        self.executed.append((query, args))


class FakeCog:
    def __init__(self):
        self.config = {
            "channel_id": 200,
            "logs_channel_id": None,
            "message": None,
            "is_enabled": True,
            "anonymous": False,
            "cooldown_minutes": 0,
            "required_role_id": None,
            "min_member_days": 0,
            "allow_attachments": True,
            "allow_links": True,
            "allow_mentions": False,
            "active_button_message_id": None,
        }
        self.blocked: set[int] = set()
        self.confessions: dict[int, dict] = {
            42: {"id": 42, "channel_id": 200, "message_id": 8888, "author_id": 55, "anonymous": True},
        }
        self.logs: list[tuple] = []
        self.panel_sent = 0
        self.moved = 0

    async def get_config(self, guild_id: int):
        return dict(self.config)

    async def set_config(self, guild_id: int, **values):
        self.config.update(values)

    async def set_channel(self, guild, channel):
        self.config["channel_id"] = channel.id
        self.config["is_enabled"] = True
        self.panel_sent += 1
        return None

    async def send_panel(self, channel):
        self.panel_sent += 1
        return SimpleNamespace(id=777)

    async def move_submit_button(self, guild, channel, msg):
        self.moved += 1

    async def get_confession(self, guild_id: int, number: int):
        return self.confessions.get(number)

    async def is_blocked(self, guild_id: int, user_id: int):
        return user_id in self.blocked

    def block_problem(self, guild, user_id: int):
        if user_id == guild.owner_id:
            return "You can't block the server owner"
        return None

    async def block_user(self, guild_id: int, user_id: int, blocked_by: int):
        self.blocked.add(user_id)
        self.logs.append(("confession_block", blocked_by))

    async def log(self, guild, event: str, title: str, *blocks: str, user_id=None):
        self.logs.append((event, user_id))

    def build_message(self, guild, config, number, text, when):
        return {"content": f"#{number}: {text}"}


class FakeUser:
    def __init__(self, uid: int):
        self.id = uid
        self.sent: list[dict] = []

    async def send(self, **kwargs):
        self.sent.append(kwargs)


class FakeBot:
    def __init__(self, guild: FakeGuild, cog: FakeCog):
        self._guild = guild
        self._cog = cog
        self.pg = FakePG()
        self._users: dict[int, FakeUser] = {}

    def get_guild(self, gid: int):
        return self._guild if gid == self._guild.id else None

    def get_cog(self, name: str):
        return self._cog if name == "Confession" else None

    def get_user(self, uid: int):
        return self._users.get(uid)


@pytest.mark.asyncio
async def test_set_channel_and_reports_and_resend():
    ch = FakeTextChannel(200, "confessions")
    rep = FakeTextChannel(201, "reports")
    no_perm = FakeTextChannel(202, "locked", send=False)
    guild = FakeGuild(channels={200: ch, 201: rep, 202: no_perm})
    cog = FakeCog()
    bot = FakeBot(guild, cog)

    out = await conf_api.set_channel(bot, 100, 200)
    assert out == {"ok": True, "channelId": "200", "channel": "confessions"}
    assert cog.panel_sent == 1

    out = await conf_api.set_reports(bot, 100, 202)
    assert "Send Messages" in out["error"]

    out = await conf_api.set_reports(bot, 100, 201)
    assert out == {"ok": True, "logsChannelId": "201", "channel": "reports"}

    out = await conf_api.resend_panel(bot, 100)
    assert out == {"ok": True, "channel": "confessions"}
    assert cog.panel_sent == 2
    assert cog.moved == 1


@pytest.mark.asyncio
async def test_block_by_number_hides_author_and_checks_rules():
    guild = FakeGuild(owner_id=1)
    cog = FakeCog()
    bot = FakeBot(guild, cog)

    # Can't block self
    self_res = await conf_api.block_target(bot, 100, actor_id=55, user_id=55, number=None)
    assert "yourself" in self_res["error"]

    # Can't block owner
    owner_res = await conf_api.block_target(bot, 100, actor_id=10, user_id=1, number=None)
    assert "owner" in owner_res["error"]

    # Block by confession number succeeds without returning author_id
    num_res = await conf_api.block_target(bot, 100, actor_id=10, user_id=None, number=42)
    assert num_res == {"ok": True, "byNumber": True, "number": 42}
    assert "userId" not in num_res
    assert 55 in cog.blocked

    # Duplicate block rejected
    dup_res = await conf_api.block_target(bot, 100, actor_id=10, user_id=None, number=42)
    assert "already blocked" in dup_res["error"]


@pytest.mark.asyncio
async def test_remove_confession_deletes_message_and_logs():
    ch = FakeTextChannel(200, "confessions")
    guild = FakeGuild(channels={200: ch})
    cog = FakeCog()
    bot = FakeBot(guild, cog)

    out = await conf_api.remove_confession(bot, 100, actor_id=10, number=42)
    assert out == {"ok": True, "deleted": True}
    assert ch.deleted_ids == [8888]
    assert ("confession_remove", 10) in cog.logs
    assert any("message_id = NULL" in q for q, _ in bot.pg.executed)


@pytest.mark.asyncio
async def test_preview_message_dms_user():
    guild = FakeGuild()
    cog = FakeCog()
    bot = FakeBot(guild, cog)
    user = FakeUser(10)
    bot._users[10] = user

    out = await conf_api.preview_message(bot, 100, user_id=10, message="Custom {confession.text}")
    assert out == {"ok": True}
    assert len(user.sent) == 1
    assert "#7:" in user.sent[0]["content"]
