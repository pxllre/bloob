"""/wrap's story slides (commands/fun/wrap.py): up to ten 1080x1920 pages, drawn by the status site.

``build`` turns the command's numbers into one HTML page per slide. A slide is left out when the person
has nothing for it (no voice time, no level, ...).
"""

import base64
import html
import math
import random
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from utils.leveling import progress

HERE = Path(__file__).resolve().parent
CSS = (HERE / "wrap.css").read_text()
_LOGO_FILE = HERE.parents[1] / "adore-asset" / "media" / "logo.png"
LOGO = f"data:image/png;base64,{base64.b64encode(_LOGO_FILE.read_bytes()).decode()}" if _LOGO_FILE.exists() else ""
FONTS = (
    '<link href="https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wdth,wght@12..96,75..100,200..800'
    '&family=Space+Mono:wght@700&display=swap" rel="stylesheet">'
)
# The status site waits for `__ready` (og.ts): fonts and pictures loaded.
READY = (
    "<script>Promise.all([document.fonts.ready,...[...document.images].map(i=>i.complete?0:"
    "new Promise(r=>i.onload=i.onerror=r))]).then(()=>window.__ready=true)</script>"
)
CUSTOM_EMOJI = re.compile(r"<a?:\w+:(\d+)>")


def e(text) -> str:
    return html.escape(str(text))


def n(x) -> str:
    return f"{int(x):,}"


def hm(sec) -> str:
    h, m = divmod(int(sec) // 60, 60)
    return f"{h}h {m}m" if h else f"{m}m"


def hours(sec) -> str:
    return f"{sec / 3600:,.1f}h"


def plural(count: int, word: str) -> str:
    return f"{count:,} {word}{'' if count == 1 else 's'}"


def nice_day(iso: str) -> str:
    x = date.fromisoformat(iso)
    return f"{x:%A} {x:%b} {x.day}"


def pct(rank: int, of: int) -> str:
    return f"top {max(1, math.ceil(rank / max(of, 1) * 100))}%"


def chan(name: str) -> str:
    """`#name` without the decoration in front (`・chats` is `#chats`)."""
    return f"#{re.sub(r'^[^0-9A-Za-z]+', '', name) or name}"


def emoji(text: str) -> str:
    m = CUSTOM_EMOJI.fullmatch(text)
    return f'<img src="https://cdn.discordapp.com/emojis/{m[1]}.png?size=256">' if m else e(text)


def best(series: dict[str, int]) -> tuple[str, int]:
    """The busiest day of a {iso date: value} series."""
    return max(series.items(), key=lambda kv: kv[1])


def buckets(series: dict[str, int], start: date, end: date) -> tuple[list[str], list[int]]:
    """The chart's bars: one a day for two weeks or less, then one a week, then one a month."""
    days = [start + timedelta(i) for i in range((end - start).days + 1)]
    if len(days) <= 14:
        return [f"{d:%a}"[:2] for d in days], [series.get(d.isoformat(), 0) for d in days]
    if len(days) <= 98:
        weeks = [days[i : i + 7] for i in range(0, len(days), 7)]
        return [str(w[0].day) for w in weeks], [sum(series.get(d.isoformat(), 0) for d in w) for w in weeks]
    months: dict[str, int] = {}
    for d in days:
        months[f"{d:%b}"] = months.get(f"{d:%b}", 0) + series.get(d.isoformat(), 0)
    return list(months), list(months.values())


def burst(cx, cy, r1, r2, points=14) -> str:
    pts = []
    for i in range(points * 2):
        a = math.pi * i / points - math.pi / 2
        r = r1 if i % 2 == 0 else r2
        pts.append(f"{cx + r * math.cos(a):.1f},{cy + r * math.sin(a):.1f}")
    return " ".join(pts)


def bars(values, labels, w=912, h=420, on="#111", off="rgba(0,0,0,.18)", text="#111", fmt=n) -> str:
    hi = values.index(max(values))
    k = len(values)
    gap = 22 if k <= 14 else 12
    bw = (w - gap * (k - 1)) / k
    top = max(values) or 1
    out = [f'<svg width="{w}" height="{h + 70}" viewBox="0 0 {w} {h + 70}">']
    for i, (v, lab) in enumerate(zip(values, labels, strict=True)):
        bh = max(14, (h - 70) * v / top)
        x = i * (bw + gap)
        y = h - bh
        out.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="18" fill="{on if i == hi else off}"/>'
        )
        if i == hi:
            out.append(
                f'<text x="{x + bw / 2:.1f}" y="{y - 20:.1f}" text-anchor="middle" font-size="38" font-weight="800" fill="{text}">{e(fmt(v))}</text>'
            )
        out.append(
            f'<text x="{x + bw / 2:.1f}" y="{h + 52}" text-anchor="middle" font-size="30" font-family="Space Mono" fill="{text}" opacity="{1 if i == hi else 0.6}">{e(lab)}</text>'
        )
    out.append("</svg>")
    return "".join(out)


def area(values, labels, w=912, h=360, stroke="#c6f432") -> str:
    top = max(values) * 1.1 or 1
    k = len(values)
    xs = [i * w / (k - 1) for i in range(k)]
    ys = [h - h * v / top for v in values]
    path = f"M{xs[0]},{ys[0]}"
    for i in range(1, k):
        cx = (xs[i - 1] + xs[i]) / 2
        path += f" C{cx},{ys[i - 1]} {cx},{ys[i]} {xs[i]},{ys[i]}"
    hi = values.index(max(values))
    out = [
        f'<svg width="{w}" height="{h + 60}" viewBox="-10 -40 {w + 20} {h + 100}" overflow="visible">',
        f'<defs><linearGradient id="ag" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{stroke}" stop-opacity=".55"/><stop offset="1" stop-color="{stroke}" stop-opacity="0"/></linearGradient></defs>',
        f'<path d="{path} L{w},{h} L0,{h} Z" fill="url(#ag)"/>',
        f'<path d="{path}" fill="none" stroke="{stroke}" stroke-width="8" stroke-linecap="round"/>',
    ]
    for i, (x, y) in enumerate(zip(xs, ys, strict=True)):
        out.append(
            f'<circle cx="{x}" cy="{y}" r="{16 if i == hi else 9}" fill="{stroke if i == hi else "#121212"}" stroke="{stroke}" stroke-width="6"/>'
        )
        out.append(
            f'<text x="{x}" y="{h + 50}" text-anchor="middle" font-size="28" font-family="Space Mono" fill="#fff4e0" opacity=".6">{e(labels[i])}</text>'
        )
    out.append("</svg>")
    return "".join(out)


def build(stats: dict, info: dict) -> list[str]:
    """
    One HTML page per slide. ``stats`` is the /wrap query's ``{"server": ..., "me": ...}``; ``info`` has
    what comes from Discord: ``guild`` {name, icon}, ``me`` {id, name, username, avatar, joined},
    ``users`` {id: {name, avatar}}, ``channels`` {id: name}, ``commands`` [(name, uses)], and the
    period's ``start`` and ``end`` dates.
    """
    S, M = stats["server"], stats["me"]
    G, me, U, CH = info["guild"], info["me"], info["users"], info["channels"]
    start, end = info["start"], info["end"]
    period = f"{start:%b} {start.day} – {end:%b} {end.day}"
    span = (end - start).days + 1
    icon = G["icon"] or LOGO
    slides: list[tuple[str, str, str]] = []  # (theme, body, decoration)

    my_msg = (M["msg"] or {}).get("n", 0)
    my_rank = (M["msg"] or {}).get("rk", 0)
    chatters = S["chatters"] or 0
    my_ch = [(CH[c["id"]], c["n"]) for c in M["channels"] or [] if c["id"] in CH][:3]
    my_share = round(my_ch[0][1] / M["channel_total"] * 100) if my_ch and M["channel_total"] else 0
    vc = M["vc"]
    xp = M["xp"] if M["xp"] and M["xp"]["xp"] > 0 else None
    rx = M["rx"]
    gave = M["cases_gave"] or {}
    got = M["cases_got"] or {}
    gave_total, got_total = sum(gave.values()), sum(got.values())

    slides.append(
        (
            "t-cover",
            f"""
  <div class="cover-ring"><img src="{e(icon)}"></div>
  <p class="kicker center">{e(me["name"])},</p>
  <h1 class="cover-title">your {end.year} in<br><span class="hl">{e(G["name"])}</span><br>is wrapped.</h1>
  <p class="sub center">Every message, voice minute and level-up<br>bloob counted from {start:%b} {start.day} to {end:%b} {end.day}, {end.year}.</p>""",
            '<div class="blob b1"></div><div class="blob b2"></div><div class="blob b3"></div><div class="blob b4"></div>',
        )
    )

    if my_msg:
        series = {x["d"]: x["n"] for x in M["msg_days"] or []}
        labels, values = buckets(series, start, end)
        day, top = best(series)
        slides.append(
            (
                "t-lime",
                f"""
  <p class="kicker">You sent</p>
  <div class="huge">{n(my_msg)}</div>
  <p class="big">messages.</p>
  <div class="sticker s-pink"><svg viewBox="0 0 300 300"><polygon points="{burst(150, 150, 150, 124, 16)}"/></svg><span>{pct(my_rank, chatters).upper()}</span></div>
  <p class="line">That's <b>#{my_rank}</b> of {n(chatters)} people who talked.</p>
  <div class="chart">{bars(values, labels)}</div>
  <p class="line">{nice_day(day)} was your loudest day: <b>{n(top)}</b> messages.</p>""",
                "",
            )
        )

    if my_ch:
        rows = "".join(
            f'<div class="crow"><span class="cname">{e(chan(name))}</span><span class="cbar"><i style="width:{count / my_ch[0][1] * 100:.0f}%"></i></span><span class="cnum">{n(count)}</span></div>'
            for name, count in my_ch
        )
        slides.append(
            (
                "t-blue",
                f"""
  <p class="kicker">You basically lived in</p>
  <div class="chan-big">{e(chan(my_ch[0][0]))}</div>
  <div class="donut"><svg viewBox="0 0 420 420"><circle cx="210" cy="210" r="170" fill="none" stroke="rgba(255,244,224,.2)" stroke-width="56"/><circle cx="210" cy="210" r="170" fill="none" stroke="#c6f432" stroke-width="56" stroke-linecap="round" stroke-dasharray="{2 * math.pi * 170 * my_share / 100:.1f} 9999" transform="rotate(-90 210 210)"/></svg><div><b>{my_share}%</b><span>of everything<br>you said</span></div></div>
  <p class="kicker small">Your top channels</p>
  <div class="crows">{rows}</div>""",
                '<div class="ring r1"></div><div class="ring r2"></div>',
            )
        )

    if vc:
        series = {x["d"]: x["s"] for x in M["vc_days"] or []}
        labels, values = buckets(series, start, end)
        day, top = best(series)
        rnd = random.Random(7)
        wave = "".join(
            f'<rect x="{i * 24}" y="{120 - hgt / 2:.0f}" width="14" height="{hgt:.0f}" rx="7"/>'
            for i, hgt in enumerate([20 + 200 * abs(math.sin(i / 3.1)) * rnd.uniform(0.35, 1) for i in range(38)])
        )
        slides.append(
            (
                "t-pink",
                f"""
  <p class="kicker">You spent</p>
  <div class="huge">{hm(vc["s"])}</div>
  <p class="big">in voice.</p>
  <svg class="wave" viewBox="0 0 912 240">{wave}</svg>
  <p class="line">That puts you in the <b>{pct(vc["rk"], S["voice_people"])}</b> of {n(S["voice_people"])} people who joined voice.</p>
  <div class="chart">{bars(values, labels, h=360, fmt=hm)}</div>
  <p class="line">{nice_day(day)}: <b>{hm(top)}</b> in one day. A movie marathon, basically.</p>""",
                "",
            )
        )

    if xp:
        lvl, into, need = progress(xp["xp"])
        duo = f"<div><b>#{xp['rk']}</b><span>on the leaderboard<br>of {n(M['members_with_xp'])}</span></div>"
        if rx:
            duo += f"<div><b>{n(rx['n'])}</b><span>reactions you added<br>(#{rx['rk']} in the server)</span></div>"
        slides.append(
            (
                "t-orange",
                f"""
  <p class="kicker">You climbed to</p>
  <div class="lvl"><svg viewBox="0 0 640 640"><circle cx="320" cy="320" r="270" fill="none" stroke="rgba(0,0,0,.15)" stroke-width="60"/><circle cx="320" cy="320" r="270" fill="none" stroke="#111" stroke-width="60" stroke-linecap="round" stroke-dasharray="{2 * math.pi * 270 * into / need:.1f} 9999" transform="rotate(-90 320 320)"/></svg><div><span>LEVEL</span><b>{lvl}</b></div></div>
  <p class="line center">{n(xp["xp"])} XP · just <b>{n(need - into)} XP</b> away from level {lvl + 1}</p>
  <div class="duo">{duo}</div>""",
                f'<svg class="deco-burst" viewBox="0 0 600 600"><polygon points="{burst(300, 300, 300, 230, 12)}"/></svg>',
            )
        )

    def breakdown(cases: dict) -> str:
        return " · ".join(plural(v, k) for k, v in sorted(cases.items(), key=lambda kv: -kv[1]))

    facts = []
    if gave_total:
        facts.append(("🛡️", plural(gave_total, "mod action"), breakdown(gave)))
    if got_total:
        facts.append(("🚨", f"{plural(got_total, 'case')} against you", breakdown(got)))
    else:
        facts.append(("😇", "0 cases against you", "Clean record. Not a single warn."))
    entered, won, hosted = M["gw_entered"], M["gw_won"], M["gw_hosted"]
    if entered or hosted:
        title = "100% giveaway luck" if won and won == entered else plural(won, "giveaway win")
        facts.append(("🎉", title, f"{entered} entered · {won} won · {hosted} hosted"))
    if M["names"]:
        facts.append(("🪪", "Formerly known as", ", ".join(M["names"])))
    if M["rp_top"]:
        target = U.get((M["rp_target"] or {}).get("id"))
        facts.append(
            ("💋", f"Favourite move: {M['rp_top']['action']}", f"Mostly on {target['name']}." if target else "")
        )
    if me["joined"]:
        joined = me["joined"]
        here = (datetime.now(UTC) - joined).days
        facts.append(("🏡", f"{plural(here, 'day')} here", f"Since {joined:%B} {joined.day}, {joined.year}."))
    fact_html = "".join(
        f'<div class="fact" style="--r:{r}deg"><span class="fe">{icon_}</span><b>{e(title)}</b>'
        + (f"<span>{e(sub)}</span>" if sub else "")
        + "</div>"
        for (icon_, title, sub), r in zip(facts, [-2, 1.5, 1, -1.5, -1, 2], strict=False)
    )
    slides.append(("t-cream", f'<p class="kicker">Off the record</p><div class="facts">{fact_html}</div>', ""))

    if S["messages"]:
        series = {x["d"]: x["n"] for x in S["days_msg"] or []}
        labels, values = buckets(series, start, end)
        day, top = best(series)
        grid = [
            (S["chatters"], n(S["chatters"] or 0), "people talked"),
            (S["voice_seconds"], f"{(S['voice_seconds'] or 0) / 3600:,.0f}h", "spent in voice"),
            (S["reactions"], n(S["reactions"] or 0), "reactions"),
            (S["joins"], n(S["joins"]), "new joins"),
            (S["boosts"], n(S["boosts"]), "boosts"),
            (S["confessions"], n(S["confessions"]), "confessions"),
        ]
        grid_html = "".join(f"<div><b>{v}</b><span>{t}</span></div>" for raw, v, t in grid if raw)
        chart = f'<div class="chart">{area(values, labels)}</div>' if len(values) > 1 else ""
        slides.append(
            (
                "t-dark",
                f"""
  <p class="kicker">Meanwhile, {e(G["name"])} sent</p>
  <div class="huge lime">{n(S["messages"])}</div>
  <p class="big">messages in {plural(span, "day")}.</p>
  {chart}
  <p class="line">{nice_day(day)} peaked at <b class="lime">{n(top)}</b>. That's {top / 86400:.2f} messages a second.</p>
  <div class="grid6">{grid_html}</div>""",
                "",
            )
        )

    def person_row(rank, uid, val):
        you = " you" if uid == me["id"] else ""
        u = (
            me
            if you
            else U.get(uid) or {"name": "Unknown user", "avatar": "https://cdn.discordapp.com/embed/avatars/0.png"}
        )
        return f'<div class="prow{you}"><span class="pn">{rank}</span><img src="{e(u["avatar"])}"><span class="pname">{e(u["name"])}</span><span class="pval">{val}</span></div>'

    if S["top_chat"]:
        rows = "".join(person_row(i + 1, x["id"], n(x["n"])) for i, x in enumerate(S["top_chat"]))
        if my_msg and my_rank > len(S["top_chat"]):
            rows += person_row(my_rank, me["id"], n(my_msg))
        voice = ""
        if S["top_vc"]:
            vc_rows = "".join(person_row(i + 1, x["id"], hours(x["s"])) for i, x in enumerate(S["top_vc"]))
            voice = f'<p class="kicker">Lived in voice</p><div class="plist">{vc_rows}</div>'
        slides.append(
            ("t-violet", f'<p class="kicker">The loudest people</p><div class="plist">{rows}</div>{voice}', "")
        )

    if S["top_emojis"]:
        lead = S["top_emojis"][0]
        rest = "".join(
            f'<div><span class="em">{emoji(x["e"])}</span><span>{n(x["n"])}</span></div>' for x in S["top_emojis"][1:6]
        )
        cards = ""
        if info["commands"]:
            cmd_rows = "".join(f'<div class="cmd"><span>/{e(k)}</span><b>{n(v)}</b></div>' for k, v in info["commands"])
            cards += f'<div class="card"><p class="label">Most used commands</p>{cmd_rows}</div>'
        also = []
        top_channel = next((c for c in S["top_channels"] or [] if c["id"] in CH), None)
        if top_channel and S["channel_total"]:
            share = round(top_channel["n"] / S["channel_total"] * 100)
            also.append(f'<p class="mini"><b>{share}%</b> of messages went to {e(chan(CH[top_channel["id"]]))}</p>')
        cases = S["cases"] or {}
        if cases.get("ban") or cases.get("warn"):
            also.append(f'<p class="mini"><b>{cases.get("ban", 0)}</b> bans, <b>{cases.get("warn", 0)}</b> warns</p>')
        if also:
            cards += f'<div class="card"><p class="label">Also</p>{"".join(also)}</div>'
        slides.append(
            (
                "t-yellow",
                f"""
  <p class="kicker">The server's mood was</p>
  <div class="emoji-hero">{emoji(lead["e"])}</div>
  <p class="line center"><b>{n(lead["n"])}</b> reactions. {round(lead["n"] / max(S["emoji_total"] or 1, 1) * 100)}% of all of them.</p>
  {f'<div class="emo-row">{rest}</div>' if rest else ""}
  {f'<div class="two">{cards}</div>' if cards else ""}""",
                "",
            )
        )

    share = my_rank / chatters if my_msg and chatters else 1
    if share <= 0.05 and gave_total:
        persona, persona_line = (
            "The Sheriff",
            f"A top {math.ceil(share * 100)}% chatter who still found time to keep the peace.",
        )
    elif share <= 0.05:
        persona, persona_line = "The Main Character", "The chat moves when you do."
    elif share <= 0.5:
        persona, persona_line = "The Regular", "Always around, always part of it."
    else:
        persona, persona_line = "The Lurker", "Quiet, but always watching."
    summary = []
    if my_msg:
        summary.append(("Messages", n(my_msg), pct(my_rank, chatters)))
    if vc:
        summary.append(("Voice", hm(vc["s"]), pct(vc["rk"], S["voice_people"])))
    if xp:
        summary.append(("Level", str(progress(xp["xp"])[0]), f"#{xp['rk']} overall"))
    if my_ch:
        summary.append(("Home", chan(my_ch[0][0]), f"{my_share}% of your chat"))
    if gave_total:
        summary.append(("Mod actions", n(gave_total), "cases you handled"))
    if rx:
        summary.append(("Reactions", n(rx["n"]), f"#{rx['rk']} reactor"))
    sum_html = "".join(
        f'<div><span class="label">{a}</span><b>{e(b)}</b><span>{e(c)}</span></div>' for a, b, c in summary
    )
    slides.append(
        (
            "t-summary",
            f"""
  <div class="sum-card">
    <div class="sum-top"><img class="av" src="{e(me["avatar"])}"><div><p class="sname">{e(me["name"])}</p><p class="suser">@{e(me["username"])}</p></div></div>
    <div class="persona"><span class="label">Your type</span><b>{persona}</b><span>{e(persona_line)}</span></div>
    {f'<div class="sgrid">{sum_html}</div>' if sum_html else ""}
    <div class="sum-foot"><img src="{e(icon)}"><span>{e(G["name"])} Wrapped · {period}</span></div>
  </div>""",
            '<div class="blob b1"></div><div class="blob b2"></div><div class="blob b3"></div>',
        )
    )

    total = len(slides)
    pages = []
    for i, (theme, body, deco) in enumerate(slides, 1):
        segs = "".join(f'<i class="{"on" if k <= i else ""}"></i>' for k in range(1, total + 1))
        logo = f'<img src="{LOGO}">' if LOGO else ""
        pages.append(
            f'<!doctype html><html><head><meta charset="utf-8">{FONTS}<style>{CSS}</style></head><body>'
            f'<section class="slide {theme}">{deco}<div class="bars">{segs}</div>'
            f'<div class="head"><img src="{e(icon)}"><span>{e(G["name"])} Wrapped</span><span class="per">{period}</span></div>'
            f'<div class="body">{body}</div>'
            f'<div class="foot"><span>{logo}bloob</span><span>{i:02d} / {total}</span></div>'
            f"</section>{READY}</body></html>"
        )
    return pages
