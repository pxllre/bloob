"""/wrap's slides (services/wrap_slides.py): a member with almost nothing still gets a Wrapped, with no
slide for what they don't have."""

from __future__ import annotations

import sys
from datetime import UTC, date, datetime

from test_slash_budget import BOT_DIR

if str(BOT_DIR) not in sys.path:
    sys.path.insert(0, str(BOT_DIR))

from services.wrap_slides import build  # noqa: E402

AVATAR = "https://cdn.discordapp.com/embed/avatars/0.png"


def _info(**extra):
    info = {
        "guild": {"name": "Test <b>", "icon": None},
        "me": {
            "id": "1",
            "name": "me & co",
            "username": "me",
            "avatar": AVATAR,
            "joined": datetime(2026, 1, 1, tzinfo=UTC),
        },
        "users": {},
        "channels": {},
        "commands": [],
        "start": date(2026, 11, 27),
        "end": date(2026, 11, 27),
    }
    info.update(extra)
    return info


def _stats(me: dict, server: dict | None = None):
    base_me = dict.fromkeys(
        (
            "msg",
            "msg_days",
            "vc",
            "vc_days",
            "rx",
            "xp",
            "channels",
            "cases_got",
            "cases_gave",
            "names",
            "rp_top",
            "rp_target",
        )
    )
    base_me.update(members_with_xp=0, channel_total=None, gw_entered=0, gw_won=0, gw_hosted=0)
    base_server = dict.fromkeys(
        (
            "messages",
            "voice_seconds",
            "reactions",
            "top_vc",
            "top_channels",
            "channel_total",
            "top_emojis",
            "emoji_total",
            "cases",
        )
    )
    base_server.update(
        days_msg=[{"d": "2026-11-27", "n": 3}], chatters=1, voice_people=0, joins=0, boosts=0, confessions=0
    )
    base_server.update(top_chat=[{"id": "1", "n": 3}], messages=3)
    base_server.update(server or {})
    base_me.update(me)
    return {"server": base_server, "me": base_me}


def test_sparse_member():
    pages = build(_stats({"msg": {"n": 3, "rk": 1}, "msg_days": [{"d": "2026-11-27", "n": 3}]}), _info())
    # cover, messages, off the record, server, loudest people, summary
    assert len(pages) == 6
    assert all('class="slide' in p for p in pages)
    assert "Test &lt;b&gt;" in pages[0] and "me &amp; co" in pages[0]
    assert "in voice" not in "".join(pages)


def test_full_member_stays_within_ten():
    days = [{"d": f"2026-11-{d}", "n": d} for d in range(1, 31)]
    me = {
        "msg": {"n": 465, "rk": 2},
        "msg_days": days,
        "vc": {"s": 7200, "rk": 1},
        "vc_days": [{"d": "2026-11-03", "s": 7200}],
        "rx": {"n": 5, "rk": 1},
        "xp": {"xp": 815, "rk": 3},
        "members_with_xp": 10,
        "channels": [{"id": "9", "n": 400}, {"id": "8", "n": 65}],
        "channel_total": 465,
        "cases_gave": {"ban": 2},
        "names": ["old"],
        "rp_top": {"action": "hug", "n": 2},
        "rp_target": {"id": "2", "n": 2},
        "gw_entered": 1,
        "gw_won": 1,
    }
    server = {
        "days_msg": days,
        "messages": 465,
        "top_emojis": [{"e": "<:x:123>", "n": 4}, {"e": "😭", "n": 1}],
        "emoji_total": 5,
    }
    info = _info(
        channels={"9": "・chats", "8": "memes"},
        users={"2": {"name": "two", "avatar": AVATAR}},
        start=date(2026, 11, 1),
        end=date(2026, 11, 30),
    )
    pages = build(_stats(me, server), info)
    assert len(pages) == 10
    assert "#chats" in pages[2]
    assert "cdn.discordapp.com/emojis/123.png" in pages[8]
