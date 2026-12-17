"""Unit tests for the dashboard's Levels internal API (adore/api/routes/levels.py)."""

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

from api.routes import levels as levels_api  # noqa: E402


class FakeRole:
    def __init__(self, rid: int, name: str, position: int, *, managed: bool = False, default: bool = False):
        self.id = rid
        self.name = name
        self.position = position
        self.managed = managed
        self._default = default
        self.colour = SimpleNamespace(value=0x5865F2)

    def is_default(self) -> bool:
        return self._default

    def __ge__(self, other):
        return self.position >= other.position

    def __lt__(self, other):
        return self.position < other.position


class FakeTextChannel(discord.TextChannel):
    def __init__(self, cid: int, name: str, *, send: bool = True):
        self.id = cid
        self.name = name
        self.position = 0
        self._perms = SimpleNamespace(send_messages=send, send_messages_in_threads=send)

    @property
    def category(self):
        return None

    def permissions_for(self, _member):
        return self._perms


class FakeMember:
    def __init__(self, uid: int, name: str, *, bot: bool = False, roles: list[FakeRole] | None = None):
        self.id = uid
        self.name = name
        self.bot = bot
        self.avatar = None
        self.roles: list[FakeRole] = list(roles or [])
        self.added: list[FakeRole] = []

    async def add_roles(self, *roles, reason: str = ""):
        for r in roles:
            if r not in self.roles:
                self.roles.append(r)
                self.added.append(r)


class FakeGuild:
    def __init__(
        self, gid: int = 100, roles: list[FakeRole] | None = None, channels: list[FakeTextChannel] | None = None
    ):
        self.id = gid
        self.chunked = True
        self.roles = roles or []
        self.text_channels = channels or []
        self.threads = []
        self._channels = {c.id: c for c in self.text_channels}
        self._roles = {r.id: r for r in self.roles}
        self._members: dict[int, FakeMember] = {}
        self.me = SimpleNamespace(
            id=999,
            top_role=FakeRole(999, "bloob", 50),
            guild_permissions=SimpleNamespace(manage_roles=True),
        )

    @property
    def members(self):
        return list(self._members.values())

    def get_role(self, rid: int):
        return self._roles.get(rid)

    def get_channel_or_thread(self, cid: int):
        return self._channels.get(cid)

    def get_member(self, uid: int):
        return self._members.get(uid)


class FakeGuildsDB:
    def __init__(self):
        self.leveling = {
            "enabled": True,
            "multiplier": 2,
            "message_mode": "context",
            "level_up_message": "{user.mention} has reached level **{level}**!",
            "channel_id": None,
            "stack_roles": True,
            "leaderboard_title": None,
        }
        self.rewards: list[dict] = []

    async def get_leveling(self, guild_id: str):
        return dict(self.leveling)

    async def set_leveling(self, guild_id: str, **kwargs):
        self.leveling.update(kwargs)
        return True

    async def get_level_rewards(self, guild_id: str):
        return sorted(self.rewards, key=lambda r: r["level"])

    async def add_level_reward(self, guild_id: str, role_id: str, level: int):
        self.rewards = [r for r in self.rewards if r["level"] != level]
        self.rewards.append({"role_id": role_id, "level": level})
        return True

    async def remove_level_reward(self, guild_id: str, level: int):
        before = len(self.rewards)
        self.rewards = [r for r in self.rewards if r["level"] != level]
        return len(self.rewards) < before


class FakeUsersDB:
    def __init__(self):
        self.xp: dict[str, int] = {"10": 90, "20": 400}

    async def get_xp(self, user_id: str, guild_id: str) -> int:
        return self.xp.get(user_id, 0)

    async def set_xp(self, user_id: str, guild_id: str, xp: int) -> bool:
        self.xp[user_id] = xp
        return True

    async def get_leaderboard(self, guild_id: str, limit: int = 250):
        items = [{"user_id": uid, "xp": v} for uid, v in self.xp.items() if v > 0]
        return sorted(items, key=lambda x: x["xp"], reverse=True)[:limit]

    async def reset_guild_xp(self, guild_id: str) -> int:
        n = len(self.xp)
        self.xp.clear()
        return n


class FakePG:
    def __init__(self, usersdb: FakeUsersDB):
        self.usersdb = usersdb

    async def fetch(self, query: str, *args):
        if "xp > 0" in query:
            rows = [{"user_id": int(uid), "xp": xp} for uid, xp in self.usersdb.xp.items() if xp > 0]
            return sorted(rows, key=lambda r: r["xp"], reverse=True)
        return [{"user_id": int(uid)} for uid in self.usersdb.xp]


class FakeRedis:
    enabled = True

    def __init__(self):
        self.deleted: list[str] = []

    async def delete(self, key: str):
        self.deleted.append(key)


class FakeEmbedParser:
    def __init__(self):
        self.sent: list[tuple] = []

    async def send(self, target, text, member):
        self.sent.append((target.id, text))
        return SimpleNamespace(id=1)


class FakeCog:
    def __init__(self):
        self.awarded: list[tuple[int, int]] = []

    async def _award_level_roles(self, guild, member, level: int):
        self.awarded.append((member.id, level))


class FakeBot:
    def __init__(self, guild: FakeGuild, *, dangerous_roles: set[int] | None = None):
        self._guild = guild
        self.guildsdb = FakeGuildsDB()
        self.usersdb = FakeUsersDB()
        self.pg = FakePG(self.usersdb)
        self.redis = FakeRedis()
        self.embedparser = FakeEmbedParser()
        self._cog = FakeCog()
        self._dangerous = dangerous_roles or set()
        self.perms = SimpleNamespace(
            has_dangerous_perms=lambda role: ["administrator"] if role.id in self._dangerous else []
        )

    def get_guild(self, gid: int):
        return self._guild if gid == self._guild.id else None

    def get_cog(self, name: str):
        return self._cog if name == "Levels" else None

    def get_user(self, uid: int):
        return None


@pytest.mark.asyncio
async def test_settings_validation_and_save():
    ch_ok = FakeTextChannel(200, "levels", send=True)
    ch_no = FakeTextChannel(201, "locked", send=False)
    guild = FakeGuild(channels=[ch_ok, ch_no])
    bot = FakeBot(guild)

    # Multiplier out of range
    res = await levels_api.save_settings(bot, 100, {"multiplier": 15})
    assert "1x and 10x" in res["error"]

    # Channel mode without send perms
    res = await levels_api.save_settings(bot, 100, {"messageMode": "channel", "channelId": "201"})
    assert "Send Messages" in res["error"]

    # Valid update
    res = await levels_api.save_settings(
        bot,
        100,
        {
            "multiplier": 5,
            "stackRoles": False,
            "leaderboardTitle": "Top Chatters",
            "messageMode": "channel",
            "channelId": "200",
        },
    )
    assert res == {"ok": True}
    assert bot.guildsdb.leveling["multiplier"] == 5
    assert bot.guildsdb.leveling["stack_roles"] is False
    assert bot.guildsdb.leveling["leaderboard_title"] == "Top Chatters"
    assert bot.guildsdb.leveling["channel_id"] == "200"


@pytest.mark.asyncio
async def test_manage_roles_enforces_hierarchy_and_dangerous_perms():
    r_ok = FakeRole(1, "Level 5", 10)
    r_high = FakeRole(2, "Admin", 60)
    r_danger = FakeRole(3, "Mod", 20)
    r_managed = FakeRole(4, "Booster", 15, managed=True)
    guild = FakeGuild(roles=[r_ok, r_high, r_danger, r_managed])
    bot = FakeBot(guild, dangerous_roles={3})

    assert "highest role" in (await levels_api.manage_roles(bot, 100, "add", 2, 5))["error"]
    assert "dangerous permissions" in (await levels_api.manage_roles(bot, 100, "add", 3, 5))["error"]
    assert "can't be given out" in (await levels_api.manage_roles(bot, 100, "add", 4, 5))["error"]

    ok = await levels_api.manage_roles(bot, 100, "add", 1, 5)
    assert ok == {"ok": True, "role": "Level 5", "level": 5}

    # Duplicate level and duplicate role rejected
    assert "already has a role" in (await levels_api.manage_roles(bot, 100, "add", 1, 5))["error"]
    assert "already the role" in (await levels_api.manage_roles(bot, 100, "add", 1, 10))["error"]

    assert await levels_api.manage_roles(bot, 100, "remove", None, 5) == {"ok": True}


@pytest.mark.asyncio
async def test_member_progress_sync_cleanup_and_reset():
    r_lvl3 = FakeRole(1, "Lvl 3", 10)
    m1 = FakeMember(10, "alice")
    m_bot = FakeMember(30, "botuser", bot=True)
    guild = FakeGuild(roles=[r_lvl3])
    guild._members = {10: m1, 30: m_bot}
    bot = FakeBot(guild)
    await bot.guildsdb.add_level_reward("100", "1", 3)

    # Bot rejected
    assert "bots" in (await levels_api.set_member_progress(bot, 100, 30, 5, None))["error"]

    # Set level updates XP and calls _award_level_roles
    res = await levels_api.set_member_progress(bot, 100, 10, 5, None)
    assert res == {"ok": True, "userId": "10", "name": "alice", "xp": 250, "level": 5}
    assert bot._cog.awarded == [(10, 5)]

    # Sync roles grants eligible role to m1
    sync_res = await levels_api.sync_roles(bot, 100)
    assert sync_res == {"ok": True, "synced": 1}
    assert r_lvl3 in m1.roles

    # Cleanup removes absent member 20 (not in guild._members) and invalidates Redis leaderboard
    clean_res = await levels_api.cleanup_absent(bot, 100)
    assert clean_res == {"ok": True, "removed": 1}
    assert bot.usersdb.xp["20"] == 0
    assert "leaderboard:xp:100" in bot.redis.deleted

    # Preview renders level variables and DMs member
    prev = await levels_api.preview_message(bot, 100, 10, "Congrats {level} ({xp} XP, #{level.new_rank})")
    assert prev == {"ok": True}
    assert bot.embedparser.sent == [(10, "Congrats 6 (360 XP, #1)")]

    # Reset clears all XP and invalidates Redis
    bot.redis.deleted.clear()
    reset_res = await levels_api.reset_all(bot, 100)
    assert reset_res["ok"] is True
    assert bot.usersdb.xp == {}
    assert "leaderboard:xp:100" in bot.redis.deleted
