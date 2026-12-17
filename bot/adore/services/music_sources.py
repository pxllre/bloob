"""Song lookup for the music player (services/music_player.py).

Ported from the standalone bloop music bot (sources.py).

Turns what a user typed (free text or almost any link) into playable Tracks:

- Free text            -> best match on JioSaavn (official audio, 320 kbps),
                          falling back to SoundCloud
- Spotify links        -> track / album / playlist metadata from Spotify's public
                          embed page, then matched as above (Spotify audio is DRM)
- YouTube / YT Music   -> title + channel, then matched as above (YouTube blocks
                          audio downloads from this server's IP)
- Apple Music, Deezer  -> title + artist from the page / public API, then matched
- JioSaavn, SoundCloud -> played directly (SoundCloud DRM/preview -> matched instead)
- Any other link       -> played directly if yt-dlp finds audio, otherwise its page
                          title is searched

Matching scores every candidate on title, artist and duration and penalises
remixes / slowed / covers / live etc. unless the request asked for them.

Autoplay uses JioSaavn's song radio seeded from the last played song.
"""

import html
import json
import logging
import math
import random
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import yt_dlp

log = logging.getLogger("bloob.music")

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
TARGET_LUFS = -14.0
PLAYLIST_LIMIT = 100
YTDL_OPTS = {
    "format": "bestaudio/best",
    "quiet": True,
    "no_warnings": True,
    "noplaylist": True,
}


@dataclass
class Wanted:
    """A song we know the name of but haven't found audio for yet."""

    title: str
    artist: str = ""
    duration: float = 0.0  # seconds, 0 if unknown

    @property
    def query(self):
        return f"{self.title} {self.artist}".strip()


@dataclass
class Track:
    title: str
    artist: str = ""
    duration: float = 0.0
    page_url: str = ""  # a URL yt-dlp can extract audio from
    source: str = ""  # "JioSaavn", "SoundCloud", or a site name
    stream: str = ""
    resolved_at: float = 0.0
    gain_db: float = 0.0
    saavn_id: str = ""
    plays: int = 0  # JioSaavn play count (popularity tie-breaker)
    language: str = ""  # JioSaavn's language tag ("english", "hindi", ...)
    requester: int = 0  # user id of whoever queued it (the bot's own id for autoplay)
    start: float = 0.0  # resume position in seconds
    artwork: str = ""  # cover image URL
    link: str = ""  # Spotify link, filled in by the player when it finds the song there
    wanted: Wanted = None  # set while the track still needs looking up
    autoplay: bool = False
    via: str = ""  # autoplay reason: "trending" or "related"

    @property
    def display(self):
        if self.artist and self.artist.lower() not in self.title.lower():
            return f"{self.artist} – {self.title}"
        return self.title

    @property
    def ready(self):
        return bool(self.stream)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def http_get(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace"), r.geturl()


def saavn_api(params, ctx="web6dot0"):
    q = urllib.parse.urlencode({**params, "_format": "json", "_marker": "0", "api_version": "4", "ctx": ctx})
    body, _ = http_get("https://www.jiosaavn.com/api.php?" + q)
    return json.loads(body)


# Non-official versions. Only official studio versions are played unless the
# request itself asks for one of these words ("golden remix", "kesariya lofi").
# Words that are also common in real song titles ("Cover Me", "Live Forever")
# only count inside brackets or after a dash: "Song (Live)", "Song - Acoustic".
VARIANT_ANYWHERE = [
    "remix",
    "rmx",
    "slowed",
    "sped up",
    "speed up",
    "nightcore",
    "reverb",
    "8d audio",
    "bass boosted",
    "mashup",
    "daycore",
    "chopped and screwed",
    "ai cover",
]
VARIANT_LABELS = VARIANT_ANYWHERE + [
    "instrumental",
    "karaoke",
    "cover",
    "lofi",
    "lo-fi",
    "lo fi",
    "8d",
    "live",
    "acoustic",
    "extended",
    "1 hour",
    "loop",
    "flip",
    "dance mix",
    "unplugged",
    "bootleg",
    "rework",
    "vip",
    "edit",
    "re-edit",
    "jersey club",
    "phonk",
    "tiktok",
    "tribute",
    "piano version",
    "fan made",
    "concert",
    "session",
    "slow",
    "slower",
    "speed",
    "fast",
    "faster",
    "pitched",
    "hardstyle",
    "techno",
]
_MASHUP_RE = re.compile(r"\S\s+X\s+\S")  # "In Heat X BrooklynBloodPop!" (capital X)
_LABEL_RE = re.compile(r"[\(\[]([^)\]]*)[\)\]]|\s[-–|]\s(.*)$")


def _has_word(text, word):
    return re.search(rf"(?<![\w]){re.escape(word)}(?![\w])", text) is not None


def is_variant(title, asked=""):
    """True for remixes, slowed/sped-up, covers, live, lofi, etc. that the
    request didn't ask for."""
    low = html.unescape(title or "").lower()
    asked = (asked or "").lower()
    if any(_has_word(asked, word) for word in VARIANT_LABELS):
        return False  # the request asked for a version ("lofi", "remix"...): allow them
    if "mashup" not in asked and _MASHUP_RE.search(html.unescape(title or "")):
        return True
    labels = " ".join(a or b for a, b in _LABEL_RE.findall(low))
    for word in VARIANT_LABELS:
        if _has_word(labels, word) or (word in VARIANT_ANYWHERE and _has_word(low, word)):
            return True
    return False


_NOISE = re.compile(
    r"\((?:feat|ft|with|from)[^)]*\)|\[(?:feat|ft|from)[^\]]*\]|"
    r"[\(\[][^)\]]*(?:official|lyric|lyrics|audio|video|visuali[sz]er|m/?v|hd|4k|remaster)[^)\]]*[\)\]]|"
    r"\b(?:official (?:music )?video|official audio|lyrics?|m/v)\b",
    re.I,
)


def clean_title(title):
    """Drop (feat. …), [Official Video], (Lyrics) etc. for searching/matching."""
    t = _NOISE.sub(" ", html.unescape(title or ""))
    t = re.sub(r"\s+-\s+\d{4}\s+remaster.*$", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" -|·")


def tokens(text):
    text = html.unescape(text or "").lower().replace("&", " and ")
    return set(re.findall(r"[^\W_]+", text))


def score(want, title, artist, duration, rank):
    """How well a candidate matches what we want (higher is better)."""
    qt = tokens(clean_title(want.title))
    ct = tokens(clean_title(title))
    ca = tokens(artist)
    if want.artist:
        artists = [tokens(a) for a in re.split(r",|&|\band\b|\bx\b|feat\.?", want.artist) if a.strip()]
        title_sim = len(qt & ct) / max(len(qt), 1)
        artist_sim = max((len(a & (ca | ct)) / max(len(a), 1) for a in artists), default=0)
        s = 0.6 * title_sim + 0.4 * artist_sim
        extra = ct - qt - set().union(*artists) if artists else ct - qt
    else:
        s = len(qt & (ct | ca)) / max(len(qt), 1)
        extra = ct - qt
    s -= 0.15 * len(extra) / max(len(ct), 1)  # prefer the exact title over longer ones
    if is_variant(title, want.query):
        s -= 0.35
    if want.duration and duration:
        diff = abs(want.duration - duration)
        s += 0.2 if diff <= 3 else 0.1 if diff <= 10 else -0.3 if diff > 30 else 0
    return s - 0.02 * rank


def measure_gain(stream):
    """dB of gain that brings a track to TARGET_LUFS (static level match)."""
    try:
        r = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-nostats",
                "-t",
                "150",
                "-i",
                stream,
                "-af",
                "ebur128=framelog=quiet",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        found = re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)
        if found:
            return max(-12.0, min(18.0, TARGET_LUFS - float(found[-1])))
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        log.warning(f"Loudness measurement failed: {e!r}")
    return 0.0


# --------------------------------------------------------------------------
# audio extraction
# --------------------------------------------------------------------------


def _pick_stream(info):
    """Best full-length, DRM-free, audio-only stream URL from yt-dlp info."""
    formats = [
        f
        for f in info.get("formats") or []
        if f.get("url")
        and not f.get("has_drm")
        and f.get("vcodec") in (None, "none")
        and f.get("acodec") != "none"
        and "preview" not in str(f.get("format_id"))
    ]
    if formats:
        return max(formats, key=lambda f: f.get("abr") or f.get("tbr") or 0)["url"]
    if info.get("url") and not info.get("has_drm") and "preview" not in str(info.get("format_id")):
        return info["url"]
    return None


def extract(page_url):
    """yt-dlp info for a single item, or None (DRM, unsupported, blocked…)."""
    try:
        with yt_dlp.YoutubeDL(YTDL_OPTS) as ydl:
            return ydl.extract_info(page_url, download=False)
    except Exception as e:
        log.warning(f"extract failed for {page_url}: {str(e)[:160]}")
        return None


def load_stream(track, measure=True):
    """Fill in track.stream (and loudness) from its page_url. True on success."""
    info = extract(track.page_url)
    if not info:
        return False
    stream = _pick_stream(info)
    if not stream:
        return False
    # SoundCloud's official uploads are often 30 s previews without an account.
    if track.source == "SoundCloud" and (info.get("duration") or 0) <= 31:
        return False
    track.stream = stream
    track.resolved_at = time.time()
    track.title = track.title or info.get("track") or info.get("title") or "Unknown"
    track.artist = track.artist or info.get("artist") or info.get("uploader") or ""
    track.duration = track.duration or info.get("duration") or 0
    track.artwork = track.artwork or info.get("thumbnail") or ""
    if measure:
        track.gain_db = measure_gain(stream)
    return True


# --------------------------------------------------------------------------
# search
# --------------------------------------------------------------------------


def _saavn_to_track(x):
    more = x.get("more_info") or {}
    primary = (more.get("artistMap") or {}).get("primary_artists") or []
    artist = ", ".join(html.unescape(a.get("name", "")) for a in primary[:2])
    return Track(
        title=html.unescape(x.get("title") or ""),
        artist=artist or html.unescape(x.get("subtitle") or "").split(" - ")[0],
        duration=float(more.get("duration") or 0),
        page_url=x.get("perma_url") or "",
        source="JioSaavn",
        saavn_id=x.get("id") or "",
        plays=int(x.get("play_count") or 0),
        language=x.get("language") or "",
        artwork=(x.get("image") or "").replace("150x150", "500x500"),
    )


YTM_SONGS_FILTER = "EgWKAQIIAWoQEAMQBBAJEAoQBRAREBAQFQ%3D%3D"


def _parse_duration(text):
    try:
        secs = 0
        for part in text.strip().split(":"):
            secs = secs * 60 + int(part)
        return float(secs)
    except ValueError:
        return 0.0


def _ytm(endpoint, payload, timeout=8):
    body = json.dumps(
        {
            "context": {"client": {"clientName": "WEB_REMIX", "clientVersion": "1.20250101.01.00", "hl": "en"}},
            **payload,
        }
    ).encode()
    req = urllib.request.Request(
        f"https://music.youtube.com/youtubei/v1/{endpoint}?prettyPrint=false",
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": UA, "Origin": "https://music.youtube.com"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _song_items(data, n, ids=False):
    """[(title, artist, duration)] from a YouTube Music search/playlist response
    (with ids=True: [(title, artist, duration, video id)])."""
    out = []

    def runs(col):
        return [x.get("text", "") for x in col["musicResponsiveListItemFlexColumnRenderer"]["text"].get("runs", [])]

    def walk(o):
        if len(out) >= n:
            return
        if isinstance(o, dict):
            item = o.get("musicResponsiveListItemRenderer")
            if item:
                cols = item.get("flexColumns") or []
                if len(cols) >= 2:
                    title = "".join(runs(cols[0])).strip()
                    meta = "".join(runs(cols[1])).split(" \u2022 ")
                    artist = meta[0].strip() if meta else ""
                    duration = _parse_duration(meta[-1]) if len(meta) >= 2 else 0.0
                    if title:
                        vid = (item.get("playlistItemData") or {}).get("videoId", "")
                        out.append((title, artist, duration, vid) if ids else (title, artist, duration))
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(data)
    return out


def ytm_search(query, n=5):
    """YouTube Music "Songs" search -> [(title, artist, duration)].

    YouTube Music ranks by what people are actually searching for and playing
    right now, so its top hit is usually the song a user means ("misery" ->
    pupsies, "golden" -> HUNTR/X). Search works from this server even though
    YouTube blocks audio downloads, so it's used to pick the song, not to play it.
    """
    return _song_items(_ytm("search", {"query": query, "params": YTM_SONGS_FILTER}), n)


def ytm_playlist(playlist_id, n=100):
    return _song_items(_ytm("browse", {"browseId": "VL" + playlist_id}, timeout=20), n)


def split_artists(artist):
    return [a.strip().lower() for a in re.split(r",|&|\bfeat\.?|\bft\.?|\bx\b", artist or "") if a.strip()]


def interpret(text, prefer_artists=()):
    """Plain-text request -> the specific song the user most likely means.

    Takes YouTube Music's ranking (trend-aware), keeps only results that are
    actually relevant to what was typed, and gives a nudge to artists this
    server plays a lot. Falls back to the raw text if YouTube Music fails.
    """
    key = (text.lower(), tuple(sorted(prefer_artists or ())))
    cached = _interpret_cache.get(key)
    if cached and time.time() - cached[0] < INTERPRET_TTL:
        w = cached[1]
        return Wanted(w.title, w.artist, w.duration)
    try:
        hits = ytm_search(text, 5)
    except Exception as e:
        log.warning(f"YouTube Music search failed ({e!r}); using plain search")
        return Wanted(text)
    asked = Wanted(text)
    prefer = set(prefer_artists or ())
    best = None
    for rank, (title, artist, duration) in enumerate(hits):
        if is_variant(title, text):  # official versions only, unless asked
            continue
        relevance = score(asked, title, artist, duration, 0)
        if relevance < 0.3:
            continue
        value = relevance * (1 - 0.12 * rank)  # trust YouTube Music's order
        if prefer and prefer.intersection(split_artists(artist)):
            value += 0.15
        if best is None or value > best[0]:
            best = (value, Wanted(title, artist, duration))
    if best:
        w = best[1]
        log.info(f"Interpreted {text!r} as {w.artist} – {w.title}")
        if len(_interpret_cache) > 2000:
            _interpret_cache.clear()
        _interpret_cache[key] = (time.time(), w)
        return Wanted(w.title, w.artist, w.duration)
    return asked


INTERPRET_TTL = 3600  # repeated requests skip the YouTube Music lookup for an hour
_interpret_cache = {}


def search_saavn(want, n=10):
    try:
        res = saavn_api({"__call": "search.getResults", "q": clean_title(want.query), "p": 1, "n": n})
        return [_saavn_to_track(x) for x in res.get("results") or [] if x.get("perma_url")]
    except Exception as e:
        log.warning(f"JioSaavn search failed: {e!r}")
        return []


def english_first(tracks):
    """English songs first; the rest keep their order after them."""
    return sorted(tracks, key=lambda t: t.language not in ("", "english"))


def search_soundcloud(want, n=8):
    try:
        with yt_dlp.YoutubeDL({**YTDL_OPTS, "extract_flat": True}) as ydl:
            res = ydl.extract_info(f"scsearch{n}:{clean_title(want.query)}", download=False)
    except Exception as e:
        log.warning(f"SoundCloud search failed: {e!r}")
        return []
    out = []
    for e in res.get("entries") or []:
        if not e or (e.get("duration") or 0) <= 31:
            continue
        out.append(
            Track(
                title=e.get("title") or "",
                artist=e.get("uploader") or "",
                duration=float(e.get("duration") or 0),
                page_url=e.get("url") or e.get("webpage_url") or "",
                source="SoundCloud",
            )
        )
    return out


GOOD_ENOUGH = 0.85  # includes the popularity bonus


def find(want, measure=True, strict=False):
    """Best playable Track for a Wanted song, or None.

    strict: only accept a confident official (JioSaavn) match. Used for
    autoplay picks, where a wrong fan upload is worse than skipping the song.
    """
    ranked = []
    for rank, t in enumerate(search_saavn(want)):
        if is_variant(t.title, want.query):  # official versions only, unless asked
            continue
        # popularity breaks ties between same-title songs (e.g. "Misery")
        pop = min(0.25, 0.04 * math.log10(t.plays + 1))
        ranked.append((score(want, t.title, t.artist, t.duration, rank) + pop, t))
    best = max((s for s, _ in ranked), default=-9)
    if strict:
        ranked = [(sc, t) for sc, t in ranked if sc >= 0.9]
    elif best < GOOD_ENOUGH:
        # Not on JioSaavn: last resort is a SoundCloud upload of the *same* song
        # (never a remix/edit, and it must name the artist when we know it).
        artist_words = set().union(*(tokens(a) for a in split_artists(want.artist))) if want.artist else set()
        for rank, t in enumerate(search_soundcloud(want)):
            if is_variant(t.title, want.query):
                continue
            if artist_words and not artist_words & (tokens(t.title) | tokens(t.artist)):
                continue
            ranked.append((score(want, t.title, t.artist, t.duration, rank) - 0.1, t))
    ranked.sort(key=lambda p: p[0], reverse=True)
    for s, t in ranked[:6]:
        if s < 0.2:
            break
        if load_stream(t, measure):
            log.info(f"Matched {want.query!r} -> {t.display!r} [{t.source}] score={s:.2f}")
            return t
    return None


def lookup(want):
    """The official JioSaavn match for a Wanted song (title, artist, cover, page) without loading its audio."""
    for rank, t in enumerate(search_saavn(want, 5)):
        if not is_variant(t.title, want.query) and score(want, t.title, t.artist, t.duration, rank) >= 0.9:
            return t
    return None


# --------------------------------------------------------------------------
# links
# --------------------------------------------------------------------------

URL_RE = re.compile(r"^<?(https?://\S+?)>?$|^(spotify:\w+:\w+)$", re.I)


def _spotify_entity(kind, sid):
    body, _ = http_get(f"https://open.spotify.com/embed/{kind}/{sid}")
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', body, re.S)
    return json.loads(m.group(1))["props"]["pageProps"]["state"]["data"]["entity"]


def _artist_str(subtitle):
    return ", ".join(a.strip() for a in (subtitle or "").replace("\xa0", " ").split(",")[:2])


def spotify(url):
    if url.startswith("spotify:"):
        _, kind, sid = url.split(":")
    else:
        if "spotify.link" in url or "spoti.fi" in url:
            _, url = http_get(url)  # short link -> follow redirect
        m = re.search(r"(track|album|playlist)/([A-Za-z0-9]+)", url)
        if not m:
            return [], None
        kind, sid = m.groups()
    ent = _spotify_entity(kind, sid)
    if kind == "track":
        artists = [a.get("name", "") for a in ent.get("artists") or []]
        return [Wanted(ent.get("name", ""), ", ".join(artists[:2]), (ent.get("duration") or 0) / 1000)], None
    items = [
        Wanted(x.get("title", ""), _artist_str(x.get("subtitle")), (x.get("duration") or 0) / 1000)
        for x in (ent.get("trackList") or [])[:PLAYLIST_LIMIT]
        if x.get("title")
    ]
    return items, ent.get("name") or kind


def _split_artist_title(title, channel):
    """'Artist - Song (Official Video)' + channel -> Wanted."""
    channel = re.sub(r"\s*-\s*Topic$|VEVO$|\s*Official$", "", channel or "", flags=re.I).strip()
    t = clean_title(title)
    if " - " in t:
        left, right = t.split(" - ", 1)
        return Wanted(right.strip(), left.strip())
    return Wanted(t, channel)


def youtube(url):
    parsed = urllib.parse.urlparse(url)
    qs = urllib.parse.parse_qs(parsed.query)
    is_playlist = "list" in qs and ("/playlist" in parsed.path or "v" not in qs)
    if is_playlist:
        try:
            with yt_dlp.YoutubeDL(
                {**YTDL_OPTS, "extract_flat": True, "noplaylist": False, "playlistend": PLAYLIST_LIMIT}
            ) as ydl:
                pl = ydl.extract_info(url, download=False)
            entries = [e for e in pl.get("entries") or [] if e and e.get("title")]
            items = [
                _split_artist_title(e.get("title") or "", e.get("channel") or e.get("uploader") or "") for e in entries
            ]
            for w, e in zip(items, entries, strict=True):
                w.duration = float(e.get("duration") or 0)
            return items, pl.get("title") or "YouTube playlist"
        except Exception as e:
            log.warning(f"YouTube playlist failed: {e!r}")
    vid_url = url
    if "music.youtube.com" in parsed.netloc and "v" in qs:
        vid_url = f"https://www.youtube.com/watch?v={qs['v'][0]}"
    body, _ = http_get("https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(vid_url, safe=""))
    data = json.loads(body)
    return [_split_artist_title(data.get("title", ""), data.get("author_name", ""))], None


def apple_music(url):
    body, _ = http_get(url)
    m = re.search(r'<meta (?:property|name)="og:title" content="([^"]+)"', body)
    if not m:
        return [], None
    t = html.unescape(m.group(1)).replace("\u200e", "").replace("\xa0", " ")
    # "Song by Artist on Apple Music" / "Song - Song by Artist - Apple Music"
    m2 = re.match(r"(.+?)\s+(?:-\s+Song\s+)?by\s+(.+?)(?:\s+-\s+Apple Music|\s+on Apple Music)?$", t)
    if m2:
        return [Wanted(m2.group(1).strip(), m2.group(2).strip())], None
    return [Wanted(t.replace(" - Apple Music", ""))], None


def deezer(url):
    if "page.link" in url or "link.deezer" in url:
        _, url = http_get(url)
    m = re.search(r"track/(\d+)", url)
    if not m:
        return [], None
    body, _ = http_get(f"https://api.deezer.com/track/{m.group(1)}")
    d = json.loads(body)
    return [Wanted(d.get("title", ""), (d.get("artist") or {}).get("name", ""), d.get("duration") or 0)], None


GENERIC_TITLES = re.compile(
    r"hear the world|^(soundcloud|youtube|spotify|apple music|deezer|jiosaavn|bandcamp|tidal)\b.{0,40}$|"
    r"page not found|not found|404|access denied|just a moment",
    re.I,
)


def _og_title(url):
    """Page title for links we can't play, or None if it's a site's generic title
    (dead links often return the homepage title, which would match junk)."""
    try:
        body, _ = http_get(url)
    except Exception:
        return None
    m = re.search(r'<meta (?:property|name)="og:title" content="([^"]+)"', body) or re.search(
        r"<title>([^<]+)</title>", body
    )
    if not m:
        return None
    title = html.unescape(m.group(1)).replace("\xa0", " ").strip()
    return None if GENERIC_TITLES.search(title) or len(tokens(title)) < 1 else title


def direct(url):
    """Links yt-dlp can play itself (SoundCloud, JioSaavn, Bandcamp, …)."""
    try:
        with yt_dlp.YoutubeDL(
            {**YTDL_OPTS, "extract_flat": "in_playlist", "noplaylist": False, "playlistend": PLAYLIST_LIMIT}
        ) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        log.warning(f"direct link failed: {str(e)[:160]}")
        info = None
    if not info:
        title = _og_title(url)
        return ([Wanted(clean_title(title))] if title else []), None
    site = info.get("extractor_key", "link").replace("Song", "").replace("Track", "")
    source = "SoundCloud" if "soundcloud" in site.lower() else "JioSaavn" if "saavn" in site.lower() else site
    entries = info.get("entries")
    if entries is not None:
        items = [
            Track(
                title=e.get("title") or "",
                artist=e.get("uploader") or "",
                duration=float(e.get("duration") or 0),
                page_url=e.get("url") or e.get("webpage_url"),
                source=source,
                wanted=Wanted(e.get("title") or "", e.get("uploader") or ""),
            )
            for e in entries
            if e and (e.get("url") or e.get("webpage_url"))
        ]
        return items, info.get("title") or "playlist"
    track = Track(
        title=info.get("track") or info.get("title") or "",
        artist=info.get("artist") or info.get("uploader") or "",
        duration=float(info.get("duration") or 0),
        page_url=info.get("webpage_url") or url,
        source=source,
        wanted=Wanted(info.get("track") or info.get("title") or "", info.get("artist") or info.get("uploader") or ""),
    )
    return [track], None


def resolve(text, prefer_artists=()):
    """What the user typed -> (items, playlist_name). Items are Tracks (ready or
    not) or Wanted songs; the first item is made ready so we can report it.

    prefer_artists: lowercase artist names this server plays a lot; they nudge
    which song a plain-text search is taken to mean."""
    m = URL_RE.match(text.strip())
    if not m:
        return [interpret(text.strip(), prefer_artists)], None
    url = m.group(1) or m.group(2)
    host = urllib.parse.urlparse(url).netloc.lower()
    try:
        if url.startswith("spotify:") or any(h in host for h in ("spotify.com", "spotify.link", "spoti.fi")):
            return spotify(url)
        if any(h in host for h in ("youtube.com", "youtu.be")):
            return youtube(url)
        if "music.apple.com" in host:
            return apple_music(url)
        if "deezer" in host:
            return deezer(url)
        return direct(url)
    except Exception as e:
        log.warning(f"Link lookup failed for {url}: {e!r}")
        title = _og_title(url)
        return ([Wanted(clean_title(title))] if title else []), None


def make_ready(item, measure=True, strict=False):
    """Wanted or not-yet-ready Track -> ready Track, or None."""
    if isinstance(item, Track):
        if item.ready:
            return item
        if item.page_url and load_stream(item, measure):
            item.wanted = None
            return item
        if item.wanted:  # DRM / preview / dead link: search for the song instead
            found = find(item.wanted, measure)
            if found:
                found.requester = item.requester
                found.autoplay = item.autoplay
            return found
        return None
    return find(item, measure, strict)


def as_placeholder(item, requester=0):
    """Wrap a Wanted so it can sit in the queue until it's played."""
    if isinstance(item, Track):
        item.requester = item.requester or requester
        return item
    return Track(title=item.title, artist=item.artist, duration=item.duration, wanted=item, requester=requester)


# --------------------------------------------------------------------------
# autoplay
# --------------------------------------------------------------------------


YTM_RADIO_TTL = 3600
_ytm_radio_cache = {}
SEED_WEIGHTS = (1.0, 0.5, 0.3, 0.2, 0.15)  # the newest play leads; older ones only tip the balance


def ytm_radio(seed, n=30):
    """YouTube Music's song radio for `seed` -> [(title, artist, duration)], cached an hour.

    It's built from what people play around that song worldwide, so it follows
    the song itself (an English pop song gets English pop), not a region.
    """
    key = track_key(seed)
    hit = _ytm_radio_cache.get(key)
    if hit and time.time() - hit[0] < YTM_RADIO_TTL:
        return hit[1]
    want = Wanted(seed.title, seed.artist, seed.duration)
    query = f"{seed.artist.split(',')[0]} {clean_title(seed.title)}".strip()
    vid = ""
    for rank, (title, artist, duration, v) in enumerate(
        _song_items(_ytm("search", {"query": query, "params": YTM_SONGS_FILTER}), 5, ids=True)
    ):
        if v and score(want, title, artist, duration, rank) >= 0.5:
            vid = v
            break
    out = []
    if vid:
        data = _ytm("next", {"videoId": vid, "playlistId": "RDAMVM" + vid, "isAudioOnly": True})

        def walk(o):
            if isinstance(o, dict):
                r = o.get("playlistPanelVideoRenderer")
                if r:
                    if r.get("videoId") != vid:
                        title = "".join(x.get("text", "") for x in (r.get("title") or {}).get("runs", []))
                        byline = "".join(x.get("text", "") for x in (r.get("longBylineText") or {}).get("runs", []))
                        length = ((r.get("lengthText") or {}).get("runs") or [{}])[0].get("text", "")
                        if title:
                            out.append((title, byline.split(" \u2022 ")[0].strip(), _parse_duration(length)))
                    return
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)

        walk(data)
    out = out[:n]
    if len(_ytm_radio_cache) > 500:
        _ytm_radio_cache.clear()
    _ytm_radio_cache[key] = (time.time(), out)
    return out


def recommend(seeds, avoid, n=8):
    """Songs that fit the recent plays (newest seed first), best first.

    Each recent song's YouTube Music radio is merged, weighted toward the newest
    play: a song that several recent songs lead to ranks higher, early radio
    positions count more, and the artist
    that just played is pushed down a little so one artist doesn't take over.
    """

    def get(seed):
        try:
            return ytm_radio(seed)
        except Exception as e:
            log.warning(f"YouTube Music radio failed: {e!r}")
            return []

    seeds = seeds[: len(SEED_WEIGHTS)]
    with ThreadPoolExecutor(len(seeds)) as pool:
        radios = list(pool.map(get, seeds))
    played = {title_key(s.title) for s in seeds}
    last_artists = set(split_artists(seeds[0].artist))
    picks = {}
    for weight, rows in zip(SEED_WEIGHTS, radios, strict=False):
        for rank, (title, artist, duration) in enumerate(rows):
            key = title_key(title)
            if not key or key in avoid or key in played or is_variant(title):
                continue
            pick = picks.setdefault(key, {"value": 0.0, "want": Wanted(title, artist, duration)})
            pick["value"] += weight * (1 - rank / (len(rows) * 1.5))
    for pick in picks.values():
        if last_artists & set(split_artists(pick["want"].artist)):
            pick["value"] -= 0.35
        pick["value"] += random.uniform(0, 0.1)  # don't play the exact same chain every time
    ranked = sorted(picks.values(), key=lambda p: p["value"], reverse=True)
    return [p["want"] for p in ranked[:n]]


def radio(seeds, avoid, n=10):
    """Songs related to the recent `seeds` (newest first) as one JioSaavn radio,
    skipping keys in `avoid`."""
    ids = []
    for i, seed in enumerate(seeds):
        sid = seed.saavn_id
        # Non-JioSaavn seeds (e.g. SoundCloud fan uploads): the "artist" may just be
        # the uploader, so also try the title alone as free text. Only the newest
        # two are looked up, to keep it quick.
        for want in (Wanted(seed.title, seed.artist), Wanted(clean_title(seed.title))):
            if sid or i > 1:
                break
            hits = search_saavn(want, n=5)
            scored = sorted(
                ((score(want, t.title, t.artist, t.duration, j), t) for j, t in enumerate(hits)),
                key=lambda p: p[0],
                reverse=True,
            )
            if scored and scored[0][0] >= 0.5:
                sid = scored[0][1].saavn_id
        if sid and sid not in ids:
            ids.append(sid)
    out = []
    if ids:
        try:
            st = saavn_api(
                {"__call": "webradio.createEntityStation", "entity_id": json.dumps(ids), "entity_type": "queue"},
                ctx="android",
            )
            if st.get("stationid"):
                songs = saavn_api(
                    {"__call": "webradio.getSong", "stationid": st["stationid"], "k": n, "next": 1}, ctx="android"
                )
                for v in songs.values():
                    if isinstance(v, dict) and v.get("song", {}).get("perma_url"):
                        out.append(_saavn_to_track(v["song"]))
        except Exception as e:
            log.warning(f"JioSaavn radio failed: {e!r}")
    seed = seeds[0]
    if not out and seed.artist and seed.source == "JioSaavn":  # no station: more by the same artist
        out = search_saavn(Wanted(seed.artist.split(",")[0]), n=n)
    return english_first([t for t in out if track_key(t) not in avoid and not is_variant(t.title)])


def track_key(t):
    return t.saavn_id or title_key(t.title)


def title_key(title):
    return " ".join(sorted(tokens(clean_title(title))))


# --------------------------------------------------------------------------
# trending
# --------------------------------------------------------------------------

# (label, kind, id). YouTube's charts follow this server's location (India) when
# browsed, so the fixed public chart playlists are used for global/US instead.
TRENDING_CHARTS = [
    ("YouTube Top 100 Global", "yt", "PL4fGSI1pDJn6puJdseH2Rt9sMvt9E2M4i"),
    ("YouTube Top 100 US", "yt", "PL4fGSI1pDJn6O1LS0XSdF3RyO0Rq_LDeI"),
    ("Apple Music Top 100 US", "apple", "us"),
    ("Apple Music Top 100 UK", "apple", "gb"),
]
TRENDING_TTL = 3 * 3600
_trending = {"at": 0.0, "songs": []}
_trending_lock = threading.Lock()


def _chart(kind, cid):
    if kind == "yt":
        return ytm_playlist(cid, 100)
    body, _ = _chart_get(f"https://rss.applemarketingtools.com/api/v2/{cid}/music/most-played/100/songs.json")
    return [(r["name"], r["artistName"], 0.0) for r in json.loads(body)["feed"]["results"]]


def _chart_get(url):
    return http_get(url, timeout=8)


def trending_pool():
    """Songs currently on the charts, merged across charts (cached 3 h).

    Each entry: {"title", "artist", "duration", "rank" (best position, 0-based),
    "charts" (how many charts it's on)}.
    """
    with _trending_lock:
        if _trending["songs"] and time.time() - _trending["at"] < TRENDING_TTL:
            return _trending["songs"]

        def fetch(chart):
            label, kind, cid = chart
            try:
                return _chart(kind, cid)
            except Exception as e:
                log.warning(f"Chart {label} failed: {e!r}")
                return None

        with ThreadPoolExecutor(len(TRENDING_CHARTS)) as pool:
            results = list(pool.map(fetch, TRENDING_CHARTS))
        merged = {}
        for rows in results:
            for rank, (title, artist, duration) in enumerate(rows or []):
                key = title_key(title)
                if not key:
                    continue
                entry = merged.setdefault(
                    key, {"title": title, "artist": artist, "duration": duration, "rank": rank, "charts": 0}
                )
                entry["rank"] = min(entry["rank"], rank)
                entry["charts"] += 1
        if merged:
            _trending["songs"] = list(merged.values())
            # if a chart failed, try again in 10 minutes instead of 3 hours
            _trending["at"] = time.time() - (TRENDING_TTL - 600 if None in results else 0)
            log.info(f"Trending pool refreshed: {len(merged)} songs")
        return _trending["songs"]


def trending_candidates(avoid, favorites=(), vibe_artists=(), n=6):
    """Trending songs ranked for this server: chart position, how many charts
    it's on, plus big boosts for artists the server likes or that fit what's
    playing (so a K-pop session gets the K-pop hits). Lightly shuffled."""
    favorites, vibe = set(favorites), set(vibe_artists)
    scored = []
    for song in trending_pool():
        if title_key(song["title"]) in avoid or is_variant(song["title"]):
            continue
        artists = set(split_artists(song["artist"]))
        value = 1 - song["rank"] / 100 + 0.1 * (song["charts"] - 1)
        if artists & favorites:
            value += 0.6
        if artists & vibe:
            value += 0.6
        value += random.uniform(0, 0.25)  # keep the order fresh
        scored.append((value, song))
    scored.sort(key=lambda p: p[0], reverse=True)
    return [Wanted(s["title"], s["artist"], s["duration"]) for _, s in scored[:n]]
