"""bloob code (handlers/embedparser.py): old codes read as before, and the parts embed.bloob.lol writes.

embed.bloob.lol turns a message into bloob code (`web/src/embed/script.ts`) and reads it back; the
bot builds the same message from it. `test_site_codes` checks codes in the shape the site writes.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest
from test_slash_budget import BOT_DIR

if str(BOT_DIR) not in sys.path:
    sys.path.insert(0, str(BOT_DIR))

from handlers.embedparser import EmbedCodeError, EmbedParser, split_parts  # noqa: E402


@pytest.fixture
def parser():
    return EmbedParser(SimpleNamespace())


def components(view) -> list[dict]:
    return view.to_components()


def button_ids(view) -> list[str]:
    out = []

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == 2:
                out.append(node.get("custom_id") or node.get("url"))
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(components(view))
    return out


# ---- old codes ------------------------------------------------------------------------------------


def test_old_embed_code(parser):
    embed, view, content, _ = parser.parse(
        "{embed}$v{content: hi}$v{color: #ff0000}$v{title: Hello}$v{description: World}"
        "$v{field: A && 1 && true}$v{footer: f && https://x.io/i.png}$v{button: https://x.io && Open}"
    )
    assert content == "hi"
    assert embed.title == "Hello" and embed.description == "World"
    assert embed.color.value == 0xFF0000
    assert embed.fields[0].inline is True
    assert embed.footer.icon_url == "https://x.io/i.png"
    assert button_ids(view) == ["https://x.io"]


def test_old_container_code(parser):
    view, _, _, _ = parser.parse(
        "{container}$v{color: #5865f2}$v{text: hi}$v{separator:large}$v{section: side && https://x.io/t.png}"
        "$v{image: https://x.io/a.png}$v{button: primary && Go}"
    )
    (container,) = components(view)
    assert container["type"] == 17 and container["accent_color"] == 0x5865F2
    kinds = [c["type"] for c in container["components"]]
    assert kinds == [10, 14, 9, 12, 1]
    assert container["components"][1]["spacing"] == 2


def test_description_may_end_with_a_brace(parser):
    embed, _, _, _ = parser.parse("{embed}$v{description: hello {user}}")
    assert embed.description == "hello {user}"


def test_style_button_is_acknowledged(parser):
    _, view, _, _ = parser.parse("{embed}$v{title: t}$v{button: green && Yes && /e && enabled}")
    (custom_id,) = button_ids(view)
    assert custom_id.startswith("bloob:none:")


# ---- new parts ------------------------------------------------------------------------------------


def test_several_embeds_poll_and_flags(parser):
    out = parser.build(
        "{embed}$v{content: top}$v{title: One}$v{url: https://x.io}$v{timestamp: 1733130000}"
        "$v{embed}$v{color: #00ff00}$v{description: Two}"
        "$v{poll: Lunch? && Pizza | 🍕 && Pasta}$v{poll_hours: 4}$v{poll_multi}$v{silent}$v{nopreviews}"
    )
    first, second = out["embeds"]
    assert out["content"] == "top"
    assert first.title == "One" and first.url == "https://x.io"
    assert int(first.timestamp.timestamp()) == 1733130000
    assert second.description == "Two" and second.color.value == 0x00FF00
    poll = out["poll"]
    assert poll.question == "Lunch?" and [a.text for a in poll.answers] == ["Pizza", "Pasta"]
    assert str(poll.answers[0].emoji) == "🍕"
    assert poll.multiple is True and poll.duration.total_seconds() == 4 * 3600
    assert out["silent"] is True and out["suppress_embeds"] is True


def test_old_callers_get_the_first_embed(parser):
    embed, _, _, _ = parser.parse("{embed}$v{title: One}$v{embed}$v{title: Two}")
    assert embed.title == "One"


def test_empty_embeds_are_left_out(parser):
    out = parser.build("{embed}$v{content: just text}$v{color: #ff0000}")
    assert out == {"content": "just text"}


def test_plain_text_is_text(parser):
    assert parser.build("thanks!") == {"content": "thanks!"}


def test_disabled_and_private_buttons(parser):
    out = parser.build(
        "{embed}$v{title: t}$v{button: https://x.io && Site && /e && disabled}"
        "$v{button: private && Only you see this && Secret && 🔒 && danger}"
    )
    link, private = components(out["view"])[0]["components"]
    assert link["disabled"] is True
    assert private["custom_id"].startswith("bloob:private:p") and private["style"] == 4
    assert private["label"] == "Secret" and private["emoji"]["name"] == "🔒"


def test_private_reply_can_be_code(parser):
    # the reply's own $v and && are written with a backslash in front
    out = parser.build(r"{embed}$v{title: t}$v{button: private && {embed}\$v{title: Hi}\$v{field: a \&& b} && Show}")
    (button,) = components(out["view"])[0]["components"]
    assert button["label"] == "Show"
    parts = split_parts(r"$v{button: private && {embed}\$v{title: Hi} && Show}")
    assert parts == ["button: private && {embed}$v{title: Hi} && Show"]


def test_role_buttons_need_someone_who_may_give_it(parser):
    # anywhere but /embed create they're left out
    out = parser.build("{embed}$v{title: t}$v{button: role && 123456789012345678 && Get it}")
    assert "view" not in out

    guild = SimpleNamespace(owner_id=1, get_role=lambda i: None, me=None)
    mod = SimpleNamespace(id=2, guild=guild)
    with pytest.raises(EmbedCodeError):
        parser.build("{embed}$v{title: t}$v{button: role && 999999999999999999 && Get it}", roles_by=mod)


def test_role_button_for_the_owner(parser, monkeypatch):
    role = SimpleNamespace(id=123456789012345678, mention="@r")
    guild = SimpleNamespace(owner_id=1, get_role=lambda i: role if i == role.id else None, me=None)
    owner = SimpleNamespace(id=1, guild=guild)
    monkeypatch.setattr(EmbedParser, "can_hand_out", staticmethod(lambda member, r: member.id == 1))
    out = parser.build(
        "{embed}$v{title: t}$v{button: role && <@&123456789012345678> && Get it && && success}", roles_by=owner
    )
    (button,) = components(out["view"])[0]["components"]
    assert button["custom_id"] == "bloob:role:123456789012345678" and button["style"] == 3


def test_containers_and_blocks_outside(parser):
    out = parser.build(
        "{container}$v{/container}$v{text: above}"
        "$v{container}$v{color: #ff0000}$v{spoiler}$v{text: in one}$v{separator: small && hidden}"
        "$v{section: a && b && c && https://x.io/t.png}$v{gallery: https://x.io/1.png | first && https://x.io/2.png | spoiler}"
        "$v{/container}$v{separator: large}$v{button: https://x.io && Out}$v{row}$v{button: blue && Two}"
        "$v{container}$v{text: second}$v{section: s && button && private && psst && Tell}$v{silent}"
    )
    top = components(out["view"])
    assert [c["type"] for c in top] == [10, 17, 14, 1, 1, 17]
    first = top[1]
    assert first["accent_color"] == 0xFF0000 and first["spoiler"] is True
    sep = first["components"][1]
    assert sep["divider"] is False and sep["spacing"] == 1
    section = first["components"][2]
    assert [t["content"] for t in section["components"]] == ["a", "b", "c"]
    assert section["accessory"]["media"]["url"] == "https://x.io/t.png"
    gallery = first["components"][3]["items"]
    assert gallery[0]["description"] == "first" and gallery[1]["spoiler"] is True
    assert top[2]["spacing"] == 2
    accessory = top[5]["components"][1]["accessory"]
    assert accessory["custom_id"].startswith("bloob:private:")
    assert out["silent"] is True


def test_site_codes(parser):
    """Codes in the exact shape embed.bloob.lol writes (see web/src/embed/script.test.ts)."""
    classic = (
        "{embed}\n$v{content: Hello && welcome \\$v}\n$v{color: #5865f2}\n$v{author: Me && https://x.io/a.png && https://x.io}"
        "\n$v{title: Title}\n$v{url: https://x.io/t}\n$v{description: Line one\nLine two}\n$v{thumbnail: https://x.io/t.png}"
        "\n$v{image: https://x.io/i.png}\n$v{field: Name && Value && true}\n$v{footer: Foot && https://x.io/f.png}"
        "\n$v{timestamp: 1733130000}\n$v{button: https://x.io && Link && 🔗}\n$v{button: primary && Nothing}"
        "\n$v{row}\n$v{button: private && Thanks \\&& bye && Say && && success && disabled}"
    )
    out = parser.build(classic)
    (embed,) = out["embeds"]
    assert out["content"] == "Hello && welcome $v"
    assert embed.description == "Line one\nLine two"
    assert embed.author.url == "https://x.io"
    rows = components(out["view"])
    assert [len(r["components"]) for r in rows] == [2, 1]
    assert rows[1]["components"][0]["disabled"] is True and rows[1]["components"][0]["style"] == 3
