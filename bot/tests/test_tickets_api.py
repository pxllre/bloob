"""Unit tests for the dashboard's Tickets internal API (adore/api/routes/tickets.py)."""

from __future__ import annotations

import pathlib
import sys
from datetime import UTC, datetime
from types import SimpleNamespace

import discord
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
for _path in (ROOT / "adore", ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from api.routes import tickets as tickets_api  # noqa: E402


class FakeTextChannel(discord.TextChannel):
    def __init__(self, cid: int, name: str, *, send: bool = True, attach: bool = True, embed: bool = True):
        self.id = cid
        self.name = name
        self._perms = SimpleNamespace(
            send_messages=send,
            attach_files=attach,
            embed_links=embed,
            manage_channels=True,
            manage_roles=True,
        )
        self._ow: dict[int, discord.PermissionOverwrite] = {}

    def permissions_for(self, _member):
        return self._perms

    def overwrites_for(self, target):
        return self._ow.get(target.id, discord.PermissionOverwrite())

    async def set_permissions(self, target, *, overwrite=None, reason=None):
        if overwrite is None:
            self._ow.pop(target.id, None)
        else:
            self._ow[target.id] = overwrite


class FakeMember:
    def __init__(self, uid: int, name: str = "staff", *, admin: bool = False, roles: list[int] | None = None):
        self.id = uid
        self.name = name
        self.display_name = name
        self.mention = f"<@{uid}>"
        self.bot = False
        self.guild_permissions = SimpleNamespace(administrator=admin)
        self._roles = {r: SimpleNamespace(id=r, name=f"role-{r}", mention=f"<@&{r}>") for r in (roles or [])}
        self.roles = list(self._roles.values())
        self.sent: list[dict] = []

    def get_role(self, rid: int):
        return self._roles.get(rid)

    async def send(self, **kwargs):
        self.sent.append(kwargs)


class FakeGuild:
    def __init__(
        self,
        gid: int = 100,
        owner_id: int = 1,
        channels: dict[int, FakeTextChannel] | None = None,
        members: dict[int, FakeMember] | None = None,
        roles: dict[int, object] | None = None,
    ):
        self.id = gid
        self.name = "Test Server"
        self.owner_id = owner_id
        self.me = SimpleNamespace(id=999)
        self.system_channel = None
        self._channels = channels or {}
        self._members = members or {}
        self._roles = roles or {}

    def get_channel(self, cid: int):
        return self._channels.get(cid)

    def get_channel_or_thread(self, cid: int):
        return self._channels.get(cid)

    def get_member(self, uid: int):
        return self._members.get(uid)

    def get_role(self, rid: int):
        return self._roles.get(rid)


class FakeGuildsDB:
    def __init__(self):
        self.config = {
            "guild_id": 100,
            "staff_role_id": 500,
            "transcript_channel_id": None,
            "event_log_channel_id": None,
        }
        self.panels = {1: {"id": 1, "guild_id": 100, "name": "Support", "mode": "button", "channel_id": 200}}
        self.options = {10: {"id": 10, "guild_id": 100, "panel_id": 1, "label": "Help", "active": True}}
        self.tickets = {
            7: {
                "id": 7,
                "guild_id": 100,
                "case_id": 12,
                "channel_id": 300,
                "panel_id": 1,
                "option_id": 10,
                "creator_id": 50,
                "claimer_id": None,
                "status": "open",
                "opened_at": datetime.now(UTC),
            }
        }
        self.access: list[dict] = []
        self.trainees: list[dict] = []
        self.notes: list[dict] = []
        self._note_seq = 1

    async def get_ticket_config(self, _gid: str):
        return dict(self.config)

    async def update_ticket_config(self, _gid: str, **kwargs):
        self.config.update(kwargs)
        return True

    async def get_ticket_panel(self, pid: int):
        return self.panels.get(pid)

    async def get_ticket_option(self, oid: int):
        return self.options.get(oid)

    async def get_ticket(self, tid: int):
        return self.tickets.get(tid)

    async def get_ticket_access(self, tid: int):
        return [e for e in self.access if e["ticket_id"] == tid]

    async def add_ticket_access(self, tid: int, target_id: int, target_type: str, granted_by: int):
        self.access.append(
            {"ticket_id": tid, "target_id": target_id, "target_type": target_type, "granted_by": granted_by}
        )
        return True

    async def remove_ticket_access(self, tid: int, target_id: int, target_type: str):
        self.access = [
            e
            for e in self.access
            if not (e["ticket_id"] == tid and e["target_id"] == target_id and e["target_type"] == target_type)
        ]
        return True

    async def get_ticket_trainee_overrides(self, tid: int):
        return [e for e in self.trainees if e["ticket_id"] == tid]

    async def upsert_ticket_trainee_override(
        self, tid: int, target_id: int, target_type: str, granted_by: int, **perms
    ):
        self.trainees = [
            e
            for e in self.trainees
            if not (e["ticket_id"] == tid and e["target_id"] == target_id and e["target_type"] == target_type)
        ]
        self.trainees.append(
            {"ticket_id": tid, "target_id": target_id, "target_type": target_type, "granted_by": granted_by, **perms}
        )
        return True

    async def remove_ticket_trainee_override(self, tid: int, target_id: int, target_type: str):
        self.trainees = [
            e
            for e in self.trainees
            if not (e["ticket_id"] == tid and e["target_id"] == target_id and e["target_type"] == target_type)
        ]
        return True

    async def get_ticket_notes(self, tid: int):
        return [n for n in self.notes if n["ticket_id"] == tid]

    async def add_ticket_note(self, tid: int, author_id: int, content: str):
        if len([n for n in self.notes if n["ticket_id"] == tid]) >= 50:
            return None
        nid = self._note_seq
        self._note_seq += 1
        self.notes.append({"id": nid, "ticket_id": tid, "author_id": author_id, "content": content})
        return nid

    async def remove_ticket_note(self, tid: int, note_id: int):
        before = len(self.notes)
        self.notes = [n for n in self.notes if not (n["ticket_id"] == tid and n["id"] == note_id)]
        return len(self.notes) < before

    async def has_fake_permission(self, *_args):
        return False


class FakeBot:
    def __init__(self, guild: FakeGuild):
        self._guild = guild
        self.guildsdb = FakeGuildsDB()
        self.perms = SimpleNamespace(isfakeowner=self._false)

    async def _false(self, *_args):
        return False

    def get_guild(self, gid: int):
        return self._guild if gid == self._guild.id else None


@pytest.mark.asyncio
async def test_set_config_channel_validates_perms():
    no_attach = FakeTextChannel(201, "transcripts", send=True, attach=False)
    ok_ch = FakeTextChannel(202, "transcripts-ok", send=True, attach=True)
    guild = FakeGuild(channels={201: no_attach, 202: ok_ch})
    bot = FakeBot(guild)

    out = await tickets_api.set_config_channel(bot, 100, "transcript", 201)
    assert "Attach Files" in out["error"]
    assert bot.guildsdb.config["transcript_channel_id"] is None

    out = await tickets_api.set_config_channel(bot, 100, "transcript", 202)
    assert out == {"ok": True, "channelId": "202", "channel": "transcripts-ok"}
    assert bot.guildsdb.config["transcript_channel_id"] == 202

    out = await tickets_api.set_config_channel(bot, 100, "transcript", None)
    assert out == {"ok": True, "channelId": None}
    assert bot.guildsdb.config["transcript_channel_id"] is None


@pytest.mark.asyncio
async def test_ticket_access_allow_and_deny(monkeypatch):
    logged = []

    async def fake_server_log(*args, **kwargs):
        logged.append(args[4])

    monkeypatch.setattr(tickets_api, "server_log", fake_server_log)

    ch = FakeTextChannel(300, "ticket-0012")
    admin = FakeMember(1, "owner", admin=True)
    helper = FakeMember(60, "helper")
    creator = FakeMember(50, "creator")
    guild = FakeGuild(channels={300: ch}, members={1: admin, 60: helper, 50: creator})
    bot = FakeBot(guild)

    out = await tickets_api.ticket_access_action(bot, 100, 7, 1, "allow", 60, "user")
    assert out == {"ok": True}
    assert ch._ow[60].view_channel is True
    assert len(bot.guildsdb.access) == 1
    assert logged == ["ticket_member_add"]

    # Cannot deny the creator
    out = await tickets_api.ticket_access_action(bot, 100, 7, 1, "deny", 50, "user")
    assert "creator" in out["error"]

    out = await tickets_api.ticket_access_action(bot, 100, 7, 1, "deny", 60, "user")
    assert out == {"ok": True}
    assert ch._ow[60].view_channel is False
    assert bot.guildsdb.access == []
    assert logged == ["ticket_member_add", "ticket_member_remove"]


@pytest.mark.asyncio
async def test_ticket_trainee_grant_and_revoke():
    ch = FakeTextChannel(300, "ticket-0012")
    admin = FakeMember(1, "owner", admin=True)
    trainee = FakeMember(70, "trainee")
    guild = FakeGuild(channels={300: ch}, members={1: admin, 70: trainee})
    bot = FakeBot(guild)

    out = await tickets_api.ticket_trainee_action(bot, 100, 7, 1, "grant", 70, "user", "claim")
    assert out == {"ok": True, "perms": {"speak": False, "claim": True, "close": False}}
    assert ch._ow[70].view_channel is True
    assert ch._ow[70].send_messages is None

    out = await tickets_api.ticket_trainee_action(bot, 100, 7, 1, "grant", 70, "user", "speak")
    assert out == {"ok": True, "perms": {"speak": True, "claim": True, "close": False}}
    assert ch._ow[70].send_messages is True

    out = await tickets_api.ticket_trainee_action(bot, 100, 7, 1, "revoke", 70, "user", "all")
    assert out == {"ok": True, "perms": {"speak": False, "claim": False, "close": False}}
    assert 70 not in ch._ow
    assert bot.guildsdb.trainees == []


@pytest.mark.asyncio
async def test_ticket_notes_permissions_and_crud(monkeypatch):
    events = []

    async def fake_log_event(*args, **kwargs):
        events.append(args[4])

    monkeypatch.setattr(tickets_api, "log_ticket_event", fake_log_event)

    ch = FakeTextChannel(300, "ticket-0012")
    admin = FakeMember(1, "owner", admin=True)
    staff = FakeMember(2, "staff", roles=[500])
    creator = FakeMember(50, "creator", roles=[500])  # even with staff role, creator can't see notes
    guild = FakeGuild(channels={300: ch}, members={1: admin, 2: staff, 50: creator})
    bot = FakeBot(guild)

    # Creator is denied notes
    out = await tickets_api.ticket_notes_action(bot, 100, 7, 50, "add", content="secret")
    assert "permission" in out["error"]

    # Staff adds note
    out = await tickets_api.ticket_notes_action(bot, 100, 7, 2, "add", content="Verified user ID")
    assert out == {"ok": True, "id": 1}
    assert events == ["note_added"]

    # Admin adds note, staff cannot remove admin's note, admin can remove staff's note
    out = await tickets_api.ticket_notes_action(bot, 100, 7, 1, "add", content="Admin note")
    assert out == {"ok": True, "id": 2}

    out = await tickets_api.ticket_notes_action(bot, 100, 7, 2, "remove", note_id=2)
    assert "only remove notes you wrote" in out["error"]

    out = await tickets_api.ticket_notes_action(bot, 100, 7, 1, "remove", note_id=1)
    assert out == {"ok": True}
    assert len(bot.guildsdb.notes) == 1
    assert events == ["note_added", "note_added", "note_removed"]
