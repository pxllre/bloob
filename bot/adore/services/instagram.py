"""Instagram profile fetching."""

from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path
from urllib.parse import quote

import aiohttp

log = logging.getLogger("bloob.instagram")

try:
    from curl_cffi.requests import AsyncSession as CurlAsyncSession

    HAS_CURL_CFFI = True
except ImportError:
    HAS_CURL_CFFI = False

IG_APP_ID = "936619743392459"
REPO_ROOT = Path(__file__).resolve().parents[2]
API_HOSTS = (
    "https://i.instagram.com",
    "https://www.instagram.com",
)
PROFILE_CACHE_TTL = 600
_profile_cache: dict[str, tuple[float, dict]] = {}


def resolve_cookies_dir() -> Path:
    env_dir = os.getenv("COOKIES_DIR")
    if env_dir:
        path = Path(env_dir)
        if not path.is_absolute():
            path = REPO_ROOT / path
        return path

    candidates = [
        REPO_ROOT / "adore-asset" / "cookies",
        Path.home() / "bloob.py" / "adore-asset" / "cookies",
    ]
    for path in candidates:
        if path.exists():
            return path
    return candidates[0]


def parse_cookies_file(filepath: Path, domain: str) -> str:
    try:
        content = filepath.read_text()
    except OSError:
        return ""

    cookies = []
    for line in content.splitlines():
        if line.startswith("#") or not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) >= 7 and domain in parts[0]:
            cookies.append(f"{parts[5]}={parts[6]}")
    return "; ".join(cookies)


def cookie_value(cookie_header: str, name: str) -> str:
    prefix = f"{name}="
    for part in cookie_header.split("; "):
        if part.startswith(prefix):
            return part[len(prefix) :]
    return ""


def normalize_username(username: str) -> str:
    username = username.strip().lstrip("@")
    username = username.split("?")[0].strip("/")
    if "instagram.com/" in username:
        match = re.search(r"instagram\.com/([^/?#]+)", username)
        if match:
            username = match.group(1)
    return username.lower()


def _extract_user(raw: dict) -> dict:
    user = raw.get("data", {}).get("user") or raw.get("user") or raw
    if not user:
        raise ValueError("Profile not found")
    return user


def _normalize_user(raw: dict) -> dict:
    user = _extract_user(raw)
    return {
        "username": user.get("username", ""),
        "full_name": user.get("full_name", ""),
        "biography": user.get("biography", ""),
        "verified": bool(user.get("is_verified")),
        "private": bool(user.get("is_private")),
        "followers": (user.get("edge_followed_by") or {}).get("count", 0),
        "following": (user.get("edge_follow") or {}).get("count", 0),
        "posts": (user.get("edge_owner_to_timeline_media") or {}).get("count", 0),
        "avatar": user.get("profile_pic_url_hd") or user.get("profile_pic_url") or "",
    }


def cookie_status() -> dict[str, object]:
    cookie_file = resolve_cookies_dir() / "instagram.txt"
    cookie_header = parse_cookies_file(cookie_file, "instagram.com")
    names = [part.split("=", 1)[0].strip() for part in cookie_header.split("; ") if part.strip()]
    return {
        "dir": str(resolve_cookies_dir()),
        "file": str(cookie_file),
        "exists": cookie_file.exists(),
        "count": len(names),
        "has_sessionid": "sessionid" in names,
        "has_csrftoken": "csrftoken" in names,
    }


def _build_headers(username: str) -> dict[str, str]:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "x-ig-app-id": IG_APP_ID,
        "x-asbd-id": "129477",
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": f"https://www.instagram.com/{username}/",
        "Origin": "https://www.instagram.com",
        "x-requested-with": "XMLHttpRequest",
        "sec-fetch-site": "same-origin",
        "sec-fetch-mode": "cors",
        "sec-fetch-dest": "empty",
    }
    cookie_file = resolve_cookies_dir() / "instagram.txt"
    cookie_header = parse_cookies_file(cookie_file, "instagram.com")
    if cookie_header:
        headers["Cookie"] = cookie_header
        csrftoken = cookie_value(cookie_header, "csrftoken")
        if csrftoken:
            headers["x-csrftoken"] = csrftoken
    return headers


def _parse_api_response(username: str, status: int, text: str, data: dict | None) -> dict:
    if status == 404:
        raise ValueError(f"Profile **@{username}** not found")
    if status != 200:
        if "not found" in text.lower():
            raise ValueError(f"Profile **@{username}** not found")
        raise RuntimeError(f"Instagram API returned {status}")

    if not data:
        raise RuntimeError(f"Instagram API returned {status}")

    user = data.get("data", {}).get("user")
    if not user:
        raise ValueError(f"Profile **@{username}** not found")

    return _extract_user(data)


async def _fetch_profile_api_curl(username: str, headers: dict[str, str]) -> dict:
    path = f"/api/v1/users/web_profile_info/?username={username}"
    last_error: Exception | None = None

    async with CurlAsyncSession() as session:
        for host in API_HOSTS:
            url = f"{host}{path}"
            try:
                resp = await session.get(
                    url,
                    headers=headers,
                    impersonate="chrome120",
                    timeout=15,
                )
                text = resp.text
                data = None
                try:
                    data = resp.json()
                except Exception:
                    log.exception("_fetch_profile_api_curl failed")
                log.info(
                    "instagram API %s for @%s: status=%s transport=curl_cffi",
                    host,
                    username,
                    resp.status_code,
                )
                if resp.status_code != 200:
                    log.warning(
                        "instagram API %s for @%s: body=%s",
                        host,
                        username,
                        text[:300],
                    )
                return _parse_api_response(username, resp.status_code, text, data)
            except ValueError:
                raise
            except Exception as exc:
                last_error = exc
                log.warning("instagram API %s for @%s failed: %s", host, username, exc)

    if last_error:
        raise last_error
    raise RuntimeError("Instagram API request failed")


async def _fetch_profile_api_aiohttp(
    session: aiohttp.ClientSession,
    username: str,
    headers: dict[str, str],
) -> dict:
    path = f"/api/v1/users/web_profile_info/?username={username}"
    last_error: Exception | None = None

    for host in API_HOSTS:
        url = f"{host}{path}"
        try:
            async with session.get(
                url,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                text = await resp.text()
                data = None
                try:
                    data = await resp.json()
                except Exception:
                    log.exception("_fetch_profile_api_aiohttp failed")
                log.info(
                    "instagram API %s for @%s: status=%s transport=aiohttp",
                    host,
                    username,
                    resp.status,
                )
                if resp.status != 200:
                    log.warning(
                        "instagram API %s for @%s: body=%s",
                        host,
                        username,
                        text[:300],
                    )
                return _parse_api_response(username, resp.status, text, data)
        except ValueError:
            raise
        except Exception as exc:
            last_error = exc
            log.warning("instagram API %s for @%s failed: %s", host, username, exc)

    if last_error:
        raise last_error
    raise RuntimeError("Instagram API request failed")


async def _fetch_profile_raw(username: str, *, use_cache: bool = True) -> dict:
    """Fetch raw Instagram user object from web_profile_info."""
    username = normalize_username(username)
    if not username or username in {"p", "reel", "reels", "stories", "explore"}:
        raise ValueError("Please provide a valid **Instagram username**")

    if use_cache:
        cached = _profile_cache.get(username)
        if cached and time.monotonic() - cached[0] < PROFILE_CACHE_TTL:
            log.info("instagram @%s served from cache", username)
            return cached[1]

    headers = _build_headers(username)
    cookies = cookie_status()
    log.info(
        "instagram fetch @%s cookies file=%s exists=%s count=%s sessionid=%s curl_cffi=%s",
        username,
        cookies["file"],
        cookies["exists"],
        cookies["count"],
        cookies["has_sessionid"],
        HAS_CURL_CFFI,
    )
    if not cookies["exists"]:
        log.warning(
            "instagram cookies missing at %s - export Netscape cookies to instagram.txt",
            cookies["file"],
        )
    elif not cookies["has_sessionid"]:
        log.warning("instagram cookies loaded but sessionid is missing - login may fail")

    try:
        if HAS_CURL_CFFI:
            profile = await _fetch_profile_api_curl(username, headers)
        else:
            async with aiohttp.ClientSession() as session:
                profile = await _fetch_profile_api_aiohttp(session, username, headers)
    except RuntimeError as exc:
        if "429" in str(exc):
            raise ValueError("Instagram is **rate limiting** this server - try again later") from exc
        raise

    _profile_cache[username] = (time.monotonic(), profile)
    return profile


async def fetch_profile_user(username: str, *, use_cache: bool = True) -> dict:
    """Fetch raw Instagram user object (includes timeline media)."""
    return await _fetch_profile_raw(username, use_cache=use_cache)


async def fetch_profile(username: str) -> dict:
    """Fetch an Instagram profile."""
    user = await _fetch_profile_raw(username)
    profile = _normalize_user({"user": user})
    log.info(
        "instagram @%s followers=%s private=%s",
        profile.get("username"),
        profile.get("followers"),
        profile.get("private"),
    )
    return profile


def _extract_user_id(data: dict) -> str:
    user = data.get("data", {}).get("user") or data.get("user") or {}
    return str(user.get("id") or user.get("pk") or "")


async def _get_json(url: str, headers: dict[str, str]) -> tuple[int, dict | None, str]:
    """GET a URL and return (status, json, text) using curl_cffi or aiohttp."""
    if HAS_CURL_CFFI:
        async with CurlAsyncSession() as session:
            resp = await session.get(url, headers=headers, impersonate="chrome120", timeout=15)
            text = resp.text
            data = None
            try:
                data = resp.json()
            except Exception:
                log.exception("_get_json failed")
            return resp.status_code, data, text

    async with aiohttp.ClientSession() as session:
        async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            text = await resp.text()
            data = None
            try:
                data = await resp.json()
            except Exception:
                log.exception("_get_json failed")
            return resp.status, data, text


def _parse_story_items(data: dict) -> list[dict]:
    """Extract story media items from a reels_media API response."""
    reels = data.get("reels_media")
    if not reels:
        reels_map = data.get("reels") or {}
        reels = list(reels_map.values()) if isinstance(reels_map, dict) else []
    if not reels:
        return []

    raw_items = reels[0].get("items", []) if reels else []
    items: list[dict] = []
    for item in raw_items:
        story_id = str(item.get("id") or item.get("pk") or item.get("strong_id__") or "")
        taken_at = item.get("taken_at")
        if not story_id and taken_at is not None:
            story_id = str(taken_at)

        thumbnail = "N/A"
        candidates = (item.get("image_versions2") or {}).get("candidates") or []
        if candidates:
            thumbnail = candidates[0].get("url") or thumbnail

        media_type = item.get("media_type")
        if media_type == 2:
            versions = item.get("video_versions") or []
            url = versions[0].get("url") if versions else None
            items.append(
                {
                    "id": story_id,
                    "pk": story_id,
                    "type": "video",
                    "url": url,
                    "ext": "mp4",
                    "taken_at": taken_at,
                    "thumbnail_url": thumbnail,
                    "display_url": thumbnail,
                }
            )
        else:
            url = thumbnail if thumbnail != "N/A" else None
            if not url and candidates:
                url = candidates[0].get("url")
            items.append(
                {
                    "id": story_id,
                    "pk": story_id,
                    "type": "image",
                    "url": url,
                    "ext": "jpg",
                    "taken_at": taken_at,
                    "thumbnail_url": thumbnail,
                    "display_url": url or thumbnail,
                }
            )
    return [i for i in items if i["url"]]


async def fetch_stories(username: str) -> dict:
    """Fetch all active stories for an Instagram user.

    Returns {"username", "id", "items": [{type, url, ext, taken_at}]}.
    Raises ValueError for user-facing errors (not found, private, no stories).
    """
    username = normalize_username(username)
    if not username or username in {"p", "reel", "reels", "stories", "explore"}:
        raise ValueError("Please provide a valid **Instagram username**")

    cookies = cookie_status()
    if not cookies["has_sessionid"]:
        raise ValueError("Stories require an authenticated Instagram session and none is configured")

    headers = _build_headers(username)

    # Resolve the numeric user id via web_profile_info
    profile_url = f"{API_HOSTS[1]}/api/v1/users/web_profile_info/?username={username}"
    status, data, text = await _get_json(profile_url, headers)
    if status == 404 or (data and not (data.get("data", {}).get("user"))):
        raise ValueError(f"Profile **@{username}** not found")
    if status == 429:
        raise ValueError("Instagram is **rate limiting** this server - try again later")
    if status != 200 or not data:
        raise RuntimeError(f"Instagram API returned {status}")

    user = data.get("data", {}).get("user") or {}
    user_id = _extract_user_id(data)
    if not user_id:
        raise RuntimeError("Could not resolve Instagram user id")

    if user.get("is_private") and not user.get("followed_by_viewer"):
        raise ValueError(f"**@{username}** is private and you don't follow them")

    # Fetch the story reel
    last_error: Exception | None = None
    for host in API_HOSTS:
        reel_url = f"{host}/api/v1/feed/reels_media/?reel_ids={user_id}"
        try:
            r_status, r_data, r_text = await _get_json(reel_url, headers)
            log.info("instagram stories %s @%s status=%s", host, username, r_status)
            if r_status == 200 and r_data is not None:
                items = _parse_story_items(r_data)
                return {"username": username, "id": user_id, "items": items}
            if r_status in (401, 403):
                raise ValueError("Instagram rejected the request - the session may be expired")
            last_error = RuntimeError(f"Instagram API returned {r_status}")
        except ValueError:
            raise
        except Exception as exc:
            last_error = exc
            log.warning("instagram stories %s @%s failed: %s", host, username, exc)

    if last_error:
        raise last_error
    raise RuntimeError("Instagram stories request failed")


def _parse_highlight_cover(tray_item: dict) -> str:
    cover = tray_item.get("cover_media") or {}
    cropped = cover.get("cropped_image_version") or {}
    if cropped.get("url"):
        return cropped["url"]
    candidates = (cover.get("image_versions2") or {}).get("candidates") or []
    if candidates:
        return candidates[0].get("url") or "N/A"
    return "N/A"


async def fetch_highlights(username: str) -> dict:
    """Fetch highlight reels for an Instagram user.

    Returns {"username", "id", "highlights": [{id, title, cover_url, url, items}]}.
    """
    username = normalize_username(username)
    if not username or username in {"p", "reel", "reels", "stories", "explore"}:
        raise ValueError("Please provide a valid **Instagram username**")

    cookies = cookie_status()
    if not cookies["has_sessionid"]:
        raise ValueError("Highlights require an authenticated Instagram session and none is configured")

    user = await fetch_profile_user(username)
    user_id = user.get("id")
    if not user_id:
        raise RuntimeError("Could not resolve Instagram user id")

    if user.get("is_private") and not user.get("followed_by_viewer"):
        raise ValueError(f"**@{username}** is private and you don't follow them")

    headers = _build_headers(username)
    tray_url = f"{API_HOSTS[1]}/api/v1/highlights/{user_id}/highlights_tray/"
    status, data, _text = await _get_json(tray_url, headers)
    if status == 404:
        raise ValueError(f"Profile **@{username}** not found")
    if status == 429:
        raise ValueError("Instagram is **rate limiting** this server - try again later")
    if status != 200 or not data:
        raise RuntimeError(f"Instagram API returned {status}")

    tray = data.get("tray") or []
    highlights: list[dict] = []
    for reel in tray:
        reel_id = reel.get("id") or reel.get("strong_id__")
        if not reel_id:
            continue

        items: list[dict] = []
        last_error: Exception | None = None
        for host in API_HOSTS:
            media_url = f"{host}/api/v1/feed/reels_media/?reel_ids={quote(str(reel_id))}"
            try:
                r_status, r_data, _r_text = await _get_json(media_url, headers)
                if r_status == 200 and r_data is not None:
                    items = _parse_story_items(r_data)
                    break
                if r_status in (401, 403):
                    raise ValueError("Instagram rejected the request - the session may be expired")
                last_error = RuntimeError(f"Instagram API returned {r_status}")
            except ValueError:
                raise
            except Exception as exc:
                last_error = exc

        if not items and last_error:
            log.warning("instagram highlight %s @%s failed: %s", reel_id, username, last_error)
            continue

        highlight_id = str(reel_id).removeprefix("highlight:")
        highlights.append(
            {
                "id": highlight_id,
                "title": reel.get("title") or "Highlight",
                "cover_url": _parse_highlight_cover(reel),
                "url": f"https://www.instagram.com/stories/highlights/{highlight_id}/",
                "items": items,
            }
        )

    return {"username": username, "id": user_id, "highlights": highlights}


async def download_media_bytes(url: str) -> bytes | None:
    """Download raw bytes for a story media URL."""
    if not url:
        return None

    headers = _build_headers("instagram")
    try:
        if HAS_CURL_CFFI:
            async with CurlAsyncSession() as session:
                resp = await session.get(url, headers=headers, impersonate="chrome120", timeout=30)
                if resp.status_code == 200 and resp.content:
                    return resp.content
                log.warning("instagram story media status=%s url=%s", resp.status_code, url[:120])
        else:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                    if resp.status == 200:
                        content = await resp.read()
                        if content:
                            return content
                    log.warning("instagram story media status=%s url=%s", resp.status, url[:120])
    except Exception as exc:
        log.warning("instagram story media download failed: %s", exc)
        return None
    return None


async def fetch_avatar_bytes(url: str) -> bytes | None:
    if not url:
        return None

    headers = _build_headers("instagram")
    try:
        if HAS_CURL_CFFI:
            async with CurlAsyncSession() as session:
                resp = await session.get(
                    url,
                    headers=headers,
                    impersonate="chrome120",
                    timeout=15,
                )
                if resp.status_code == 200 and resp.content:
                    log.debug("instagram avatar downloaded (%s bytes)", len(resp.content))
                    return resp.content
                log.warning("instagram avatar fetch status=%s url=%s", resp.status_code, url[:120])
        else:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    url,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    if resp.status == 200:
                        data = await resp.read()
                        if data:
                            log.debug("instagram avatar downloaded (%s bytes)", len(data))
                            return data
                    log.warning("instagram avatar fetch status=%s url=%s", resp.status, url[:120])
    except Exception as exc:
        log.warning("instagram avatar fetch failed: %s", exc)
        return None
    return None
