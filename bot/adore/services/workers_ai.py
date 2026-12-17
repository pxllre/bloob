"""Cloudflare Workers AI: chat for /ask and speech to text."""

import base64
import os

import aiohttp

API_URL = "https://api.cloudflare.com/client/v4/accounts/{account}/ai/{path}"
# About 3 neurons a reply (13 at most), so the free 10,000 a day covers 750+ questions
CHAT_MODEL = "@cf/google/gemma-4-26b-a4b-it"
SPEECH_MODEL = "@cf/openai/whisper-large-v3-turbo"
MAX_AUDIO_BYTES = 25 * 1024 * 1024


class RateLimited(Exception):
    """Workers AI refused the request: too many at once, or the day's free allowance is used up."""


async def _post(session: aiohttp.ClientSession, path: str, payload: dict) -> dict:
    account = os.getenv("CLOUDFLARE_ACCOUNT_ID")
    token = os.getenv("CLOUDFLARE_AI_TOKEN")
    if not account or not token:
        raise RuntimeError("CLOUDFLARE_ACCOUNT_ID or CLOUDFLARE_AI_TOKEN is not set")

    url = API_URL.format(account=account, path=path)
    async with session.post(url, headers={"Authorization": f"Bearer {token}"}, json=payload) as resp:
        if resp.status == 429:
            raise RateLimited(await resp.text())
        if resp.status != 200:
            raise RuntimeError(f"Workers AI {resp.status}: {(await resp.text())[:200]}")
        return await resp.json()


async def chat(messages: list[dict], max_tokens: int, temperature: float = 0.7) -> str:
    payload = {
        "model": CHAT_MODEL,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        # Thinking would use up the reply's tokens
        "chat_template_kwargs": {"enable_thinking": False},
    }
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
        data = await _post(session, "v1/chat/completions", payload)
    return (data["choices"][0]["message"].get("content") or "").strip()


async def transcribe(audio_url: str) -> str:
    """Text spoken in an audio or video file."""
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as session:
        async with session.get(audio_url) as resp:
            resp.raise_for_status()
            if (resp.content_length or 0) > MAX_AUDIO_BYTES:
                raise RuntimeError("file is too large to transcribe")
            audio = await resp.read()
        data = await _post(session, f"run/{SPEECH_MODEL}", {"audio": base64.b64encode(audio).decode()})
    return (data["result"].get("text") or "").strip()
