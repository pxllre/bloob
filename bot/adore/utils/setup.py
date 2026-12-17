"""
Bot Configuration and Setup
Loads configuration from .env file and re-exports constants
"""

import logging
import os

from dotenv import load_dotenv
from handlers.decorators import command, group, hybrid, slash  # noqa: F401

# Re-export constants for backward compatibility
from utils.constants import color, emote, safe_fetch_message  # noqa: F401

log = logging.getLogger(__name__)


class BotConfig:
    """Bot Configuration and Setup"""

    def __init__(
        self,
        token: str = None,
        prefix: str = None,
        database: str = None,
        name: str = None,
        postgres_host: str = None,
        postgres_port: int = None,
        postgres_user: str = None,
        postgres_password: str = None,
        postgres_ssl: str = None,
        developers: list = None,
    ):
        # Load the repo root .env (shared with the dashboard)
        from pathlib import Path

        root_env = Path(__file__).resolve().parents[3] / ".env"
        load_dotenv(root_env)

        self.name = name or "main"
        self.token = token or os.getenv("BLOOB_TOKEN") or os.getenv("ADORE_TOKEN")
        self.prefix = prefix or os.getenv("BLOOB_PREFIX") or os.getenv("ADORE_PREFIX", ",")

        # Database config - passed params take priority over env vars
        self.postgres_host = postgres_host or os.getenv("POSTGRES_HOST")
        self.postgres_port = postgres_port or int(os.getenv("POSTGRES_PORT", "5432"))
        self.postgres_db = database or os.getenv("POSTGRES_DB")
        self.postgres_user = postgres_user or os.getenv("POSTGRES_USER")
        self.postgres_password = postgres_password or os.getenv("POSTGRES_PASSWORD")
        self.postgres_ssl = postgres_ssl or os.getenv("POSTGRES_SSL", "require")

        # Developers - passed list takes priority
        if developers is not None:
            self.developers = [int(d) for d in developers]
        else:
            devs = os.getenv("DEVELOPERS", "")
            self.developers = [int(d.strip()) for d in devs.split(",") if d.strip()]

        # Bloob Guild ID (support server for premium role sync)
        from utils.constants import BLOOB_GUILD_ID

        bloob_guild = os.getenv("BLOOB_GUILD_ID")
        self.bloob_guild_id = int(bloob_guild) if bloob_guild else BLOOB_GUILD_ID

        # API Keys
        self.google_img = os.getenv("GOOGLE_IMG")
        self.google_search_engine_id = os.getenv("GOOGLE_SEARCH_ENGINE_ID")
        self.google_yt = os.getenv("GOOGLE_YT")
        self.youtube_api_key = os.getenv("YOUTUBE_API_KEY")
        self.bgremover = os.getenv("BGREMOVER")
        self.wolfram_appid = os.getenv("WOLFRAM_APPID")
        self.valorant_api_key = os.getenv("VALORANT_API_KEY")
        self.ocr_space_api_key = os.getenv("OCR_SPACE_API_KEY")
        self.github_token = os.getenv("GITHUB_TOKEN")
        self.leakcheck_api_key = os.getenv("LEAKCHECK_API_KEY")
        self.spotify_client_id = os.getenv("SPOTIFY_CLIENT_ID")
        self.spotify_client_secret = os.getenv("SPOTIFY_CLIENT_SECRET")
        self.klipy_api_key = os.getenv("KLIPY_API_KEY")
        self.topgg_token = os.getenv("TOP_GG_KEY")
        # Premium Discord role (default: support-server premium role)
        from utils.constants import (
            CUSTOMISER_ROLE_ID,
            ERROR_LOG_CHANNEL_ID,
            GUILD_LOG_CHANNEL_ID,
            PREMIUM_ROLE_ID,
            REPORT_LOG_CHANNEL_ID,
        )

        env_role = os.getenv("PREMIUM_ROLE_ID")
        self.premium_role_id = int(env_role) if env_role else PREMIUM_ROLE_ID

        env_customiser = os.getenv("CUSTOMISER_ROLE_ID")
        self.customiser_role_id = int(env_customiser) if env_customiser else CUSTOMISER_ROLE_ID

        env_err = os.getenv("ERROR_LOG_CHANNEL_ID")
        self.error_log_channel_id = int(env_err) if env_err else ERROR_LOG_CHANNEL_ID

        env_rep = os.getenv("REPORT_LOG_CHANNEL_ID")
        self.report_log_channel_id = int(env_rep) if env_rep else REPORT_LOG_CHANNEL_ID

        env_gld = os.getenv("GUILD_LOG_CHANNEL")
        self.guild_log_channel_id = int(env_gld) if env_gld else GUILD_LOG_CHANNEL_ID


async def resolve_usernames(
    bot,
    user_ids: list[int],
    guild=None,
    max_fetch: int = 15,
    timeout: float = 1.5,
) -> dict[int, str]:
    """
    Resolve Discord usernames for a list of user IDs with multi-tier caching:
    1. In-memory cache (guild member or bot cached user) - 0ms
    2. Redis cache (username:{uid}, TTL 7d) - 0.2ms
    3. Concurrent bounded fetch via Discord REST API (semaphore throttled, timeout bounded)
    4. Fallback to 'User {uid}' without ever stalling the bot
    """
    import asyncio

    names: dict[int, str] = {}
    missing: list[int] = []

    # 1. In-memory cache
    for uid in user_ids:
        if guild:
            m = guild.get_member(uid)
            if m:
                names[uid] = m.name
                continue
        u = bot.get_user(uid)
        if u:
            names[uid] = u.name
            continue
        missing.append(uid)

    if not missing:
        return names

    # 2. Redis cache
    if bot.redis and bot.redis.enabled:
        still_missing: list[int] = []
        for uid in missing:
            try:
                cached = await bot.redis.get(f"username:{uid}")
                if cached and isinstance(cached, str):
                    names[uid] = cached
                else:
                    still_missing.append(uid)
            except Exception:
                still_missing.append(uid)
        missing = still_missing

    if not missing:
        return names

    # 3. Concurrent bounded REST fetch for missing users with semaphore
    sem = asyncio.Semaphore(5)

    async def _fetch_single(uid: int):
        async with sem:
            try:
                user = await bot.fetch_user(uid)
                uname = user.name
                if bot.redis and bot.redis.enabled:
                    try:
                        await bot.redis.set(f"username:{uid}", uname, ttl=86400 * 7)
                    except Exception:
                        log.exception("_fetch_single failed")
                return uid, uname
            except Exception:
                fallback = f"User {uid}"
                if bot.redis and bot.redis.enabled:
                    try:
                        # Negative cache for 1 hour so we don't repeat failed API calls
                        await bot.redis.set(f"username:{uid}", fallback, ttl=3600)
                    except Exception:
                        log.exception("_fetch_single failed")
                return uid, fallback

    to_fetch = missing[:max_fetch]
    if to_fetch:
        try:
            results = await asyncio.wait_for(
                asyncio.gather(*[_fetch_single(uid) for uid in to_fetch], return_exceptions=True),
                timeout=timeout,
            )
            for r in results:
                if isinstance(r, tuple) and len(r) == 2:
                    names[r[0]] = r[1]
        except Exception:
            log.exception("resolve_usernames failed")

    # 4. Fill any remaining with fallback
    for uid in user_ids:
        if uid not in names:
            names[uid] = f"User {uid}"

    return names
