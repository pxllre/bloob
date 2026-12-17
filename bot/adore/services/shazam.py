"""Shazam song recognition via ShazamIO."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import tempfile
from pathlib import Path

import aiohttp
from shazamio import Shazam

log = logging.getLogger("bloob.shazam")

AUDIO_EXTENSIONS = {".mp3", ".mp4", ".m4a", ".wav", ".ogg", ".opus", ".webm", ".flac", ".aac", ".mov"}


def is_audio_attachment(filename: str | None, content_type: str | None) -> bool:
    if content_type and content_type.startswith(("audio/", "video/")):
        return True
    if filename:
        return Path(filename).suffix.lower() in AUDIO_EXTENSIONS
    return False


def _extract_album(track: dict) -> str | None:
    for section in track.get("sections") or []:
        if section.get("type") != "SONG":
            continue
        for meta in section.get("metadata") or []:
            if (meta.get("title") or "").lower() == "album":
                return meta.get("text")
    return None


def _extract_stream_links(hub: dict) -> tuple[str | None, str | None]:
    spotify_url = None
    apple_url = None
    for action in hub.get("actions") or []:
        uri = action.get("uri") or ""
        if uri.startswith("spotify:track:"):
            spotify_id = uri.rsplit(":", 1)[-1]
            spotify_url = f"https://open.spotify.com/track/{spotify_id}"
        if action.get("type") == "applemusicplay" and uri:
            apple_url = uri
    for provider in hub.get("providers") or []:
        for action in provider.get("actions") or []:
            uri = action.get("uri") or ""
            if "open.spotify.com/track/" in uri:
                spotify_url = uri
    return spotify_url, apple_url


def parse_recognition(result: dict) -> dict:
    track = result.get("track") or {}
    if not track:
        raise ValueError("No song match found - try a clearer clip")

    images = track.get("images") or {}
    share = track.get("share") or {}
    hub = track.get("hub") or {}
    spotify_url, apple_url = _extract_stream_links(hub)

    return {
        "title": track.get("title") or "Unknown track",
        "artist": track.get("subtitle") or "Unknown artist",
        "album": _extract_album(track),
        "genre": (track.get("genres") or {}).get("primary"),
        "url": track.get("url") or share.get("href"),
        "cover": images.get("coverart") or images.get("background"),
        "shazam_id": track.get("key"),
        "spotify_url": spotify_url,
        "apple_url": apple_url,
    }


async def _to_wav(src: str) -> str | None:
    """The clip's audio as mono 16 kHz WAV (what Shazam fingerprints), first minute only. ShazamIO's own
    decoder fails on some audio, like the HE-AAC in phone and TikTok videos ("aac too complex"), so
    ffmpeg reads it first. None when ffmpeg isn't installed."""
    if not shutil.which("ffmpeg"):
        return None
    out = src + ".wav"
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-i",
        src,
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-t",
        "60",
        out,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, err = await asyncio.wait_for(proc.communicate(), timeout=60)
    if proc.returncode != 0 or not os.path.exists(out) or os.path.getsize(out) < 1024:
        if os.path.exists(out):
            os.unlink(out)
        log.info("shazam ffmpeg couldn't read the audio: %s", (err or b"").decode(errors="replace")[:200])
        raise ValueError("That file has no audio bloob can read")
    return out


async def recognize_url(url: str, filename: str) -> dict:
    suffix = Path(filename or "clip.mp3").suffix.lower()
    if suffix not in AUDIO_EXTENSIONS:
        suffix = ".mp3"

    tmp_path = wav_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp_path = tmp.name

        timeout = aiohttp.ClientTimeout(total=60)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"Could not download audio (HTTP {resp.status})")
                data = await resp.read()
                if len(data) < 1024:
                    raise ValueError("Audio file is too small to recognize")
                Path(tmp_path).write_bytes(data)

        log.info("shazam recognizing file=%s bytes=%s", suffix, len(data))
        wav_path = await _to_wav(tmp_path)
        shazam = Shazam()
        result = await shazam.recognize(wav_path or tmp_path)
        return parse_recognition(result)
    finally:
        for path in (tmp_path, wav_path):
            if path and os.path.exists(path):
                os.unlink(path)
