"""The bloob.lol status site, used as one of its users by the /presence commands.

Requests go to the site's private door for the bot (``/internal/v2/<user id>/...`` on
STATUS_INTERNAL_URL, guarded by STATUS_INTERNAL_KEY), which runs the site's own API
(tools/status/server/src/v2.ts) as that person, so the same rules apply as on bloob.lol.
Off unless both are set.
"""

from __future__ import annotations

import asyncio
import base64
import os
import re

import aiohttp


class NotLinked(Exception):
    """The person has never logged in to bloob.lol, so there's nothing to change."""


class SiteError(Exception):
    """The site said no. The message is the site's own, written for the user."""


WAIT = re.compile(r"Wait (\d+)s")


class StatusSite:
    def __init__(self) -> None:
        self.base = os.getenv("STATUS_INTERNAL_URL", "").rstrip("/")
        self.key = os.getenv("STATUS_INTERNAL_KEY", "")
        self._session: aiohttp.ClientSession | None = None

    @property
    def enabled(self) -> bool:
        return bool(self.base and self.key)

    def _http(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                headers={"Authorization": f"Bearer {self.key}"},
                timeout=aiohttp.ClientTimeout(total=20),
            )
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def _call(self, user_id: int, method: str, path: str, *, json=None, data: bytes | None = None, raw=False):
        url = f"{self.base}/internal/v2/{user_id}{path}"
        headers = {"Content-Type": "application/octet-stream"} if data is not None else None
        try:
            async with self._http().request(method, url, json=json, data=data, headers=headers) as resp:
                if raw and resp.status == 200:
                    return await resp.read()
                body = await resp.json(content_type=None) if resp.content_length != 0 else {}
                body = body if isinstance(body, dict) else {}
                if resp.status == 404 and body.get("error") == "not_linked":
                    raise NotLinked
                if resp.status >= 400 or body.get("ok") is False:
                    message = (body.get("data") or {}).get("message")
                    raise SiteError(message or f"bloob.lol couldn't do that right now ({resp.status})")
                return body
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            raise SiteError("bloob.lol didn't answer. Try again in a moment") from e

    async def state(self, user_id: int) -> dict:
        """Presets, which one is live, on/off and rotation."""
        return await self._call(user_id, "GET", "/state")

    async def save_preset(self, user_id: int, preset: dict) -> dict:
        return (await self._call(user_id, "POST", "/presets", json=preset))["preset"]

    async def go_live(self, user_id: int, preset_id: str) -> None:
        """Shows the preset on Discord (and switches the status on). Waits out Discord's short
        limit on status changes once instead of failing."""
        try:
            await self._call(user_id, "POST", "/live", json={"id": preset_id})
        except SiteError as e:
            wait = WAIT.search(str(e))
            if not wait or int(wait.group(1)) > 15:
                raise
            await asyncio.sleep(int(wait.group(1)) + 0.5)
            await self._call(user_id, "POST", "/live", json={"id": preset_id})

    async def stop(self, user_id: int) -> None:
        await self._call(user_id, "POST", "/stop", json={})

    async def settings(self, user_id: int, **fields) -> None:
        """``mode`` ("rotate" or "always") and/or ``rotEvery`` (5, 10, 30 or 60 minutes)."""
        await self._call(user_id, "POST", "/settings", json=fields)

    async def upload(self, user_id: int, data: bytes) -> str:
        """Stores a picture on bloob.lol and returns its link."""
        return (await self._call(user_id, "POST", "/upload", data=data))["url"]

    async def check(self, user_id: int, *, push: bool = False) -> dict:
        """Why the status is or isn't showing: ``{"facts": ..., "diagnosis": ...}`` (the site's
        shared/diagnose.ts). ``push`` sends the status to Discord again first."""
        return await self._call(user_id, "POST" if push else "GET", "/check-visibility", json={} if push else None)

    async def share(self, user_id: int, preset_id: str) -> str:
        """A short share code for the saved preset (the same preset gets the same code)."""
        return (await self._call(user_id, "POST", f"/presets/{preset_id}/share", json={}))["code"]

    async def read_share(self, user_id: int, code: str) -> dict:
        """The preset behind a share code."""
        return (await self._call(user_id, "GET", f"/share/{code}"))["preset"]

    async def template(self, user_id: int, template_id: str) -> dict:
        """A bloob.lol template as a preset (``label`` is its name), counted as one of its uses."""
        return (await self._call(user_id, "POST", f"/templates/{template_id}/use", json={}))["preset"]

    async def template_picture(self, author_id: int, template_id: str) -> bytes | None:
        """A PNG of a template as Discord shows it on its author's profile (like ``picture``)."""
        try:
            png = await self._call(author_id, "GET", f"/templates/{template_id}/picture", raw=True)
        except SiteError:
            return None
        return png if isinstance(png, bytes) else None

    async def _feed(self, method: str, path: str, json=None) -> dict:
        try:
            async with self._http().request(method, f"{self.base}/internal/template-feed{path}", json=json) as resp:
                resp.raise_for_status()
                return await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            raise SiteError("bloob.lol didn't answer") from e

    async def next_template_post(self) -> dict | None:
        """The oldest template not posted in the templates channel yet: id, user_id, username, global_name."""
        return (await self._feed("GET", "/next")).get("template")

    async def template_posted(self, template_id: str, message_id: int) -> None:
        await self._feed("POST", f"/{template_id}", json={"message_id": str(message_id)})

    async def next_welcome(self) -> int | None:
        """The next new account to welcome in DMs (events/welcome_dm.py). The site gives out each one only once."""
        url = f"{self.base}/internal/welcome/next"
        try:
            async with self._http().post(url) as resp:
                resp.raise_for_status()
                user_id = (await resp.json(content_type=None)).get("user_id")
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            raise SiteError("bloob.lol didn't answer") from e
        return int(user_id) if user_id else None

    async def review_template(self, template_id: str, approve: bool, by: int) -> tuple[int, dict]:
        """The review channel's Approve / Reject: (HTTP status, body). 403 = not on the team, 409 = already decided."""
        url = f"{self.base}/internal/template-review/{template_id}"
        try:
            async with self._http().post(url, json={"approve": approve, "by": str(by)}) as resp:
                body = await resp.json(content_type=None)
                return resp.status, body if isinstance(body, dict) else {}
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            raise SiteError("bloob.lol didn't answer") from e

    async def forum(self, kind: str, body: dict) -> None:
        """Hands bloob.lol's Forum a message written in #ask or its threads ("message"), or a deletion there ("delete")."""
        try:
            async with self._http().post(f"{self.base}/internal/forum/{kind}", json=body) as resp:
                resp.raise_for_status()
        except (aiohttp.ClientError, TimeoutError) as e:
            raise SiteError("bloob.lol didn't answer") from e

    async def lastfm_start(self, user_id: int) -> str:
        """Last.fm's approve screen; finish with lastfm_finish once they've approved."""
        return (await self._call(user_id, "POST", "/lastfm/start", json={}))["url"]

    async def lastfm_finish(self, user_id: int) -> str:
        """Saves the Last.fm account they just approved (status, lastfm preset, scrobbling); its username."""
        return (await self._call(user_id, "POST", "/lastfm/finish", json={}))["user"]

    async def lastfm_disconnect(self, user_id: int) -> None:
        """Disconnects Last.fm on bloob.lol (its lastfm preset goes too)."""
        await self._call(user_id, "POST", "/lastfm/disconnect", json={})

    async def lastfm(self, kind: str, user_ids: list[int], track: dict) -> int:
        """Tells Last.fm what these listeners hear through bloob's music: ``kind`` "nowplaying" or
        "scrobble"; ``track`` has artist, track and optionally album, duration, timestamp. Only people
        who connected Last.fm on bloob.lol get it. Returns how many Last.fm took; never raises."""
        if not self.enabled or not user_ids:
            return 0
        body = {"kind": kind, "user_ids": [str(u) for u in user_ids], **track}
        try:
            async with self._http().post(f"{self.base}/internal/lastfm", json=body) as resp:
                data = await resp.json(content_type=None) if resp.status == 200 else {}
                return int((data or {}).get("sent") or 0)
        except (aiohttp.ClientError, TimeoutError, ValueError):
            return 0

    async def marriage_card(self, couple: dict) -> bytes | None:
        """A PNG of /family partner's card, one of six designs at random (server/src/marriage.ts):
        ``couple`` is ``{a, b: {name, handle, avatar}, since: unix seconds, ring: store ring id or None,
        actions: [{label, count}] (their top 3 on each other)}``.
        None when it can't be drawn; never raises."""
        if not self.enabled:
            return None
        try:
            async with self._http().post(f"{self.base}/internal/marriage-card", json=couple) as resp:
                return await resp.read() if resp.status == 200 else None
        except (aiohttp.ClientError, TimeoutError):
            return None

    async def ask_context(self, question: str) -> str | None:
        """What the docs assistant knows that matches ``question`` (commands, docs, changelog) for /ask.
        None when the site can't say; never raises."""
        if not self.enabled:
            return None
        try:
            async with self._http().post(
                f"{self.base}/internal/ask-context", json={"question": question}, timeout=aiohttp.ClientTimeout(total=5)
            ) as resp:
                return (await resp.json()).get("context") if resp.status == 200 else None
        except (aiohttp.ClientError, TimeoutError, ValueError):
            return None

    async def wrap_slides(self, pages: list[str]) -> list[bytes] | None:
        """PNGs of /wrap's slides (services/wrap_slides.py), one per HTML page, in order. None when they
        can't be drawn; never raises."""
        if not self.enabled:
            return None
        try:
            async with self._http().post(
                f"{self.base}/internal/wrap", json={"slides": pages}, timeout=aiohttp.ClientTimeout(total=90)
            ) as resp:
                if resp.status != 200:
                    return None
                return [base64.b64decode(s) for s in (await resp.json())["slides"]]
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError):
            return None

    async def picture(self, user_id: int, preset_id: str) -> bytes | None:
        """A PNG of the preset as Discord shows it; None when it can't be drawn."""
        try:
            png = await self._call(user_id, "GET", f"/presets/{preset_id}/picture", raw=True)
        except SiteError:
            return None
        return png if isinstance(png, bytes) else None
