"""Spotify API and metadata resolution service for Bloob."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import time
from typing import Any

import aiohttp

log = logging.getLogger("bloob.spotify")

SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"
SPOTIFY_API_BASE = "https://api.spotify.com/v1"

# Public fallback headers for scraping embeds if client credentials don't permit playlist reads
EMBED_USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"


class SpotifyService:
    """Async Spotify API client supporting track, album, artist, playlist lookups and searches."""

    _instance: SpotifyService | None = None

    def __init__(
        self,
        client_id: str | None = None,
        client_secret: str | None = None,
    ):
        self.client_id = (client_id or os.getenv("SPOTIFY_CLIENT_ID") or "").strip()
        self.client_secret = (client_secret or os.getenv("SPOTIFY_CLIENT_SECRET") or "").strip()

        self._token: str | None = None
        self._token_expires_at: float = 0.0
        self._lock = asyncio.Lock()
        self._session: aiohttp.ClientSession | None = None

    @classmethod
    def get_instance(cls) -> SpotifyService:
        if cls._instance is None:
            cls._instance = SpotifyService()
        return cls._instance

    @property
    def is_configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def get_token(self) -> str | None:
        """Fetch or refresh Spotify access token via client credentials grant."""
        if not self.is_configured:
            return None

        now = time.time()
        if self._token and now < (self._token_expires_at - 60):
            return self._token

        async with self._lock:
            # Check again inside lock
            if self._token and time.time() < (self._token_expires_at - 60):
                return self._token

            session = await self._get_session()
            auth_str = f"{self.client_id}:{self.client_secret}"
            b64_auth = base64.b64encode(auth_str.encode()).decode()
            headers = {
                "Authorization": f"Basic {b64_auth}",
                "Content-Type": "application/x-www-form-urlencoded",
            }
            data = {"grant_type": "client_credentials"}

            try:
                async with session.post(
                    SPOTIFY_TOKEN_URL,
                    data=data,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as resp:
                    if resp.status == 200:
                        payload = await resp.json()
                        self._token = payload.get("access_token")
                        expires_in = payload.get("expires_in", 3600)
                        self._token_expires_at = time.time() + expires_in
                        log.debug("Refreshed Spotify client credentials token (expires in %ds)", expires_in)
                        return self._token
                    else:
                        err_text = await resp.text()
                        log.error("Spotify token request failed [%s]: %s", resp.status, err_text)
            except Exception as e:
                log.error("Failed to authenticate with Spotify: %s", e)

            return None

    async def _api_get(self, endpoint: str, params: dict[str, Any] | None = None) -> dict | None:
        token = await self.get_token()
        if not token:
            return None

        url = f"{SPOTIFY_API_BASE}/{endpoint.lstrip('/')}"
        headers = {"Authorization": f"Bearer {token}"}
        session = await self._get_session()

        for attempt in range(2):
            try:
                async with session.get(
                    url,
                    headers=headers,
                    params=params,
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as resp:
                    if resp.status == 200:
                        return await resp.json()
                    elif resp.status == 401 and attempt == 0:
                        # Token expired prematurely, clear and retry
                        self._token = None
                        token = await self.get_token()
                        if token:
                            headers["Authorization"] = f"Bearer {token}"
                            continue
                    elif resp.status == 429:
                        retry_after = int(resp.headers.get("Retry-After", 1))
                        log.warning("Spotify rate limit hit, retry after %d s", retry_after)
                        return None
                    else:
                        log.debug("Spotify API GET %s returned %d", endpoint, resp.status)
                        return None
            except Exception as e:
                log.warning("Spotify API GET %s failed: %s", endpoint, e)
                return None

        return None

    # ----------------------------------------------------------- Tracks
    async def get_track(self, track_id: str) -> dict | None:
        """Fetch track details by Spotify ID."""
        return await self._api_get(f"tracks/{track_id}")

    async def search_tracks(
        self,
        query: str,
        search_type: str = "track",
        limit: int = 1,
    ) -> list[dict]:
        """Search Spotify for items of the given type (track, album, artist, playlist)."""
        data = await self._api_get("search", params={"q": query, "type": search_type, "limit": limit})
        if not data:
            return []
        key = f"{search_type}s" if not search_type.endswith("s") else search_type
        items = data.get(key, {}).get("items", [])
        return [item for item in items if item is not None]

    # ----------------------------------------------------------- Albums
    async def get_album(self, album_id: str) -> dict | None:
        """Fetch album details by Spotify ID."""
        return await self._api_get(f"albums/{album_id}")

    async def get_album_tracks(self, album_id: str, offset: int = 0, limit: int = 50) -> list[dict]:
        """Fetch album tracks with pagination."""
        data = await self._api_get(f"albums/{album_id}/tracks", params={"offset": offset, "limit": limit})
        if not data:
            return []
        items = data.get("items", [])
        return [item for item in items if item is not None]

    # ----------------------------------------------------------- Artists
    async def get_artist(self, artist_id: str) -> dict | None:
        """Fetch artist details by Spotify ID."""
        return await self._api_get(f"artists/{artist_id}")

    async def get_artist_top_tracks(self, artist_id: str, market: str = "US") -> list[dict]:
        """Fetch top tracks for an artist (falling back to search if endpoint restricted)."""
        data = await self._api_get(f"artists/{artist_id}/top-tracks", params={"market": market})
        if data and data.get("tracks"):
            return [item for item in data["tracks"] if item is not None]

        # Fallback: search for top tracks by this artist
        artist = await self.get_artist(artist_id)
        if artist and artist.get("name"):
            name = artist["name"]
            results = await self.search_tracks(f'artist:"{name}"', search_type="track", limit=10)
            if results:
                return results
            return await self.search_tracks(name, search_type="track", limit=10)

        return []

    # ----------------------------------------------------------- Playlists
    async def get_playlist(self, playlist_id: str) -> dict | None:
        """Fetch playlist metadata and tracks.

        First attempts Spotify Web API. If client credentials are not permitted (404/403 post-2024 policy),
        falls back to scraping the public embed page which contains the track list.
        """
        # Try official API first
        data = await self._api_get(f"playlists/{playlist_id}")
        cover_url = None
        if data and data.get("name"):
            images = data.get("images") or []
            cover_url = images[0].get("url") if images else None
            tracks = []
            tracks_obj = data.get("tracks") if isinstance(data.get("tracks"), dict) else {}
            for item in tracks_obj.get("items") or []:
                t = item.get("track") or item.get("item")
                if not t or not t.get("name"):
                    continue
                artists = ", ".join(a["name"] for a in t.get("artists", []))
                album_imgs = t.get("album", {}).get("images") or []
                thumb = album_imgs[0].get("url") if album_imgs else cover_url
                tracks.append(
                    {
                        "id": t.get("id"),
                        "title": t.get("name"),
                        "artist": artists or "Unknown",
                        "duration_ms": t.get("duration_ms"),
                        "thumbnail": thumb,
                        "url": t.get("external_urls", {}).get("spotify")
                        or f"https://open.spotify.com/track/{t.get('id')}",
                    }
                )
            if tracks:
                return {
                    "name": data.get("name"),
                    "thumbnail": cover_url,
                    "tracks": tracks,
                }

        # Fallback to embed page scraping for public playlists
        scraped = await self._scrape_playlist_embed(playlist_id)
        if scraped:
            if data and data.get("name"):
                scraped["name"] = data["name"]
            if cover_url and not scraped.get("thumbnail"):
                scraped["thumbnail"] = cover_url
            return scraped
        return None

    async def _scrape_playlist_embed(self, playlist_id: str) -> dict | None:
        """Extract public playlist tracks from the embed endpoint."""
        url = f"https://open.spotify.com/embed/playlist/{playlist_id}"
        headers = {"User-Agent": EMBED_USER_AGENT}
        session = await self._get_session()

        try:
            async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    return None
                text = await resp.text()

            match = re.search(r"<script id=\"__NEXT_DATA__\"[^>]*>(.*?)</script>", text)
            if not match:
                return None

            payload = json.loads(match.group(1))
            entity = payload.get("props", {}).get("pageProps", {}).get("state", {}).get("data", {}).get("entity", {})
            if not entity:
                return None

            name = entity.get("title") or entity.get("name") or "Spotify Playlist"
            sources = entity.get("coverArt", {}).get("sources", [])
            cover_url = sources[0].get("url") if sources else None

            tracks = []
            for item in entity.get("trackList", []):
                uri = item.get("uri") or ""
                track_id = uri.split(":")[-1] if ":" in uri else None
                title = item.get("title")
                if not title:
                    continue
                raw_artist = item.get("subtitle") or "Unknown"
                artist = raw_artist.replace("\xa0", " ").strip()
                tracks.append(
                    {
                        "id": track_id,
                        "title": title,
                        "artist": artist or "Unknown",
                        "duration_ms": item.get("duration"),
                        "thumbnail": cover_url,
                        "url": f"https://open.spotify.com/track/{track_id}" if track_id else None,
                    }
                )

            return {
                "name": name,
                "thumbnail": cover_url,
                "tracks": tracks,
            }
        except Exception as e:
            log.warning("Spotify playlist embed scraping failed for %s: %s", playlist_id, e)
            return None


_default_service: SpotifyService | None = None


def get_spotify_service() -> SpotifyService:
    global _default_service
    if _default_service is None:
        _default_service = SpotifyService()
    return _default_service
