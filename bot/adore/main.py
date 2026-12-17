import asyncio
import logging
import os
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

import discord
from database.models.business import BusinessModel
from database.models.economy import EconomyModel
from database.models.family import FamilyModel
from database.models.giveaway import GiveawayModel
from database.models.guild import GuildModel
from database.models.inventory import InventoryModel
from database.models.phone import PhoneModel
from database.models.user import UserModel
from database.postgres import PostgresDB
from database.redis import RedisManager
from discord.ext import commands
from services.birthday import BirthdayService
from services.cleanup import CleanupService
from services.expiry import ExpiryService
from services.moderation import ModerationService
from services.phone import PhoneService
from services.system import SystemService
from services.telemetry import TelemetryService
from services.user import UserService
from services.webhooks import WebhookStore
from utils.event_cache import EventCache
from utils.setup import BotConfig
from utils.simple_bucket import SimpleBucket
from utils.startup import StartupLogger


# Custom logging filter to suppress rate limit warnings
class RateLimitFilter(logging.Filter):
    def filter(self, record):
        # Suppress "We are being rate limited" warnings
        message = record.getMessage()
        if "rate limit" in message.lower() or "being rate limited" in message.lower():
            return False
        return True


# Configure logging: stdout always; file under adore/logs when writable.
# Docker mounts ./adore/logs as root-owned on many hosts, never crash the bot
# if the volume is not writable by uid 10001.
_LOG_DIR = Path(__file__).resolve().parent / "logs"
_LOG_FORMAT = logging.Formatter(
    "%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

_root = logging.getLogger()
_root.setLevel(logging.INFO)


def _attach_stream_handler():
    if any(isinstance(h, logging.StreamHandler) and not isinstance(h, RotatingFileHandler) for h in _root.handlers):
        return
    stream = logging.StreamHandler()
    stream.setFormatter(_LOG_FORMAT)
    _root.addHandler(stream)


def _attach_file_handler():
    if any(isinstance(h, RotatingFileHandler) for h in _root.handlers):
        return
    try:
        _LOG_DIR.mkdir(parents=True, exist_ok=True)
        path = _LOG_DIR / "bot.log"
        # Probe write access before attaching (PermissionError on open is fatal
        # if we let RotatingFileHandler raise during import).
        with open(path, "a", encoding="utf-8"):
            pass
        handler = RotatingFileHandler(
            path,
            maxBytes=10 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        handler.setFormatter(_LOG_FORMAT)
        _root.addHandler(handler)
    except OSError as exc:
        # Fall back to stdout-only (docker compose logs -f bloob)
        sys.stderr.write(
            f"[logging] File log disabled ({exc}). Using stdout only. Fix with: sudo chown -R 10001:10001 adore/logs\n"
        )


_attach_stream_handler()
_attach_file_handler()

# Suppress verbose Discord.py logs and rate limit warnings
discord_http_logger = logging.getLogger("discord.http")
discord_http_logger.setLevel(logging.ERROR)
discord_http_logger.addFilter(RateLimitFilter())

discord_gateway_logger = logging.getLogger("discord.gateway")
discord_gateway_logger.setLevel(logging.ERROR)
discord_gateway_logger.addFilter(RateLimitFilter())

logging.getLogger("discord.client").setLevel(logging.ERROR)

# Suppress sklearn warnings
import warnings  # noqa: E402

log = logging.getLogger(__name__)

warnings.filterwarnings("ignore", category=UserWarning, module="sklearn")
warnings.filterwarnings("ignore", message=".*Number of distinct clusters.*")


class Bot(commands.AutoShardedBot):
    def __init__(self, config: BotConfig):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True
        # Presences are on for status.bloob.lol's "hide when I'm offline"
        # (events/status_watch.py). They were off before because caching every member's
        # status and activities was the bulk of the bot's memory: watch memory after deploys.
        intents.presences = True
        intents.voice_states = True  # Required to see member voice channels

        allowed_mentions = discord.AllowedMentions(everyone=False, roles=False, users=True, replied_user=False)

        shard_count = int(os.getenv("SHARD_COUNT", "2"))

        super().__init__(
            command_prefix=config.prefix,
            quotes='"',
            intents=intents,
            # on_raw_presence_update fires even for members that aren't cached.
            enable_raw_presences=True,
            # One shared cache for the whole bot (not per channel). Keep it small;
            # fetch history from the API when a feature needs it. Note 0 would mean
            # "default 1000" in discord.py, None disables the cache entirely.
            max_messages=100,
            allowed_mentions=allowed_mentions,
            owner_ids=set(config.developers),
            shard_count=shard_count,
            tree_cls=discord.app_commands.CommandTree,
            allowed_installs=discord.app_commands.AppInstallationType(guild=True, user=False),
            allowed_contexts=discord.app_commands.AppCommandContext(
                guild=True, dm_channel=False, private_channel=False
            ),
        )

        self.config = config
        self.pg = PostgresDB(config.__dict__ if config else None)
        self.log = StartupLogger()

        # Brew-style Global Rate Limiter: max 3 commands per 5s across all commands per user
        self.global_cooldown = SimpleBucket(rate=3, per=5.0)

        # Throttling bucket for error handler messages (cooldown / missing arg spam)
        self.cooldown_error_bucket = SimpleBucket(rate=1, per=5.0)

        # Per-command fallback anti-spam: 1 use per 3 seconds per user *per command*.
        self._command_cooldowns: dict[tuple[int, str], commands.Cooldown] = {}
        self.add_check(self._global_cooldown_check, call_once=True)

        # Slash commands must be acknowledged within 3 seconds
        self.before_invoke(self._schedule_auto_defer)
        self.after_invoke(self._cancel_auto_defer)

        # Models (initialized in setup_hook)
        self.usersdb = None
        self.guildsdb = None
        # Economy infrastructure models (initialized in setup_hook, after usersdb)
        self.economydb = None
        self.inventorydb = None
        self.businessesdb = None
        self.giveawaysdb = None
        self.familydb = None
        self.event_cache = EventCache(ttl=45.0)

        # Redis (initialized in setup_hook)
        self.redis = None
        self.http_session = None

        # Services
        self.system = None
        # Log webhook credential cache. Created eagerly (no I/O in __init__) so
        # cogs can use it even before setup_hook finishes.
        self.webhooks = WebhookStore(self)
        self.moderation = None
        self.expiry = None
        self.user_service = None
        self.errors = {}

        # Telemetry (PostHog) - initialized eagerly, no-op when key absent
        self.telemetry = TelemetryService()

        # FastAPI thread (started in setup_hook)
        self._api_thread = None

        # Shutdown flag
        self.is_shutting_down = False

    async def _global_cooldown_check(self, ctx: commands.Context) -> bool:
        if ctx.command is None:
            return True

        # 1. Global Rate Limit Check (across all commands): max 3 commands per 5 seconds
        if not self.global_cooldown.update(ctx.author):
            # Exceeded global rate limit. Allow 1 reaction warning, then drop silently.
            if self.global_cooldown.allow_action(ctx.author):
                try:
                    from utils.constants import emote

                    reaction_str = ":".join(emote.cooldown.strip("<>").split(":")[-2:])
                    await ctx.message.add_reaction(reaction_str)
                except Exception:
                    log.exception("_global_cooldown_check failed")
                if hasattr(self, "telemetry") and self.telemetry:
                    self.telemetry.capture_rate_limit(
                        guild_id=ctx.guild.id if ctx.guild else None,
                        user_id=ctx.author.id,
                        command=ctx.command.qualified_name if ctx.command else "Unknown",
                    )
            return False

        # 2. Per-command anti-spam (3s per command)
        key = (ctx.author.id, ctx.command.qualified_name)
        bucket = self._command_cooldowns.get(key)
        if bucket is None:
            bucket = commands.Cooldown(1, 3.0)
            self._command_cooldowns[key] = bucket

        retry_after = bucket.update_rate_limit()
        if retry_after:
            raise commands.CommandOnCooldown(bucket, retry_after, commands.BucketType.user)
        return True

    async def _schedule_auto_defer(self, ctx: commands.Context) -> None:
        """Defer a slash invocation that hasn't answered after 2 seconds.

        Discord drops an interaction that isn't acknowledged within 3 seconds.
        Most commands answer well before that; slow ones (API calls, image
        rendering) get a "thinking..." state instead of "did not respond", and
        their later ctx.send() turns into a followup automatically.
        """
        interaction = ctx.interaction
        if interaction is None:
            return

        async def defer_later():
            await asyncio.sleep(2.0)
            if interaction.response.is_done():
                return
            try:
                await ctx.defer()
            except (discord.HTTPException, discord.InteractionResponded):
                pass

        ctx._auto_defer_task = asyncio.create_task(defer_later())

    async def _cancel_auto_defer(self, ctx: commands.Context) -> None:
        task = getattr(ctx, "_auto_defer_task", None)
        if task is not None:
            task.cancel()

    async def on_message(self, message):
        # Override default Bot.on_message which calls process_commands
        # The events/message.py cog listener handles process_commands instead
        pass

    async def setup_hook(self):
        log = self.log
        log.header()

        from utils.http_cache import create_http_session

        self.http_session = create_http_session()

        from discord.voice_client import has_nacl

        try:
            from discord.voice_state import has_dave
        except ImportError:
            has_dave = False

        if has_nacl:
            dave_str = " + DAVE E2EE" if has_dave else ""
            log.info(f"Voice support enabled (PyNaCl{dave_str})")
        else:
            log.warn("Voice DISABLED - PyNaCl missing (pip install discord.py[voice])")

        try:
            skip_db = os.getenv("SKIP_DB", "0") == "1"

            if skip_db:
                log.section("Database")
                log.info("Skipping database initialization (SKIP_DB=1)")
                log.blank()
            else:
                log.section("Database")

                # Shard-aware connection pooling (2 shards)
                shard_count = int(os.getenv("SHARD_COUNT", "2"))

                t = time.time()
                log.step(f"Connecting to PostgreSQL (shard_count={shard_count})")
                await self.pg.connect(shard_count=shard_count)
                log.done("Connected", t)

                # Auto-sync schema (can be disabled for production dbmate deployments)
                use_auto_sync = os.getenv("USE_AUTO_SYNC", "1") == "1"
                if use_auto_sync:
                    t = time.time()
                    log.step("Auto-syncing schema")
                    from database.sync import auto_sync

                    await auto_sync(self.pg.pool)
                    log.done("Schema synced", t)
                else:
                    log.info("Auto-sync disabled (USE_AUTO_SYNC=0, using dbmate)")

                log.blank()

                log.section("Models")
                t = time.time()
                self.usersdb = UserModel(self)
                self.guildsdb = GuildModel(self)
                self.phonedb = PhoneModel(self)
                # Economy infrastructure (depends on usersdb for parent rows)
                self.economydb = EconomyModel(self)
                self.inventorydb = InventoryModel(self)
                self.businessesdb = BusinessModel(self)
                self.giveawaysdb = GiveawayModel(self)
                self.familydb = FamilyModel(self)
                log.done("PostgreSQL models ready", t)
                log.blank()

                log.section("Redis")
                t = time.time()
                log.step("Connecting to Redis 8+")
                self.redis = RedisManager()
                await self.redis.connect()
                log.done("Redis initialized", t)

                # Start Redis warming if enabled
                if self.redis and self.redis.enabled:
                    t = time.time()
                    log.step("Starting Redis warming")
                    await self.redis.start_warming(self)
                    log.done("Redis warming started", t)

                log.blank()

                log.section("Services")

                t = time.time()
                self.system = SystemService(self)
                log.done("System service", t)

                t = time.time()
                self.moderation = ModerationService(self)
                log.done("Moderation service", t)

                t = time.time()
                self.expiry = ExpiryService(self)
                log.done("Expiry service", t)

                t = time.time()
                self.birthday = BirthdayService(self)
                log.done("Birthday service", t)

                t = time.time()
                self.cleanup = CleanupService(self)
                log.done("Cleanup service", t)

                t = time.time()
                self.user_service = UserService(self)
                log.done("User service", t)

                t = time.time()
                self.phone = PhoneService(self)
                log.done("Phone service", t)

                # FastAPI internal API (replaces aiohttp InternalAPIServer)
                t = time.time()
                self._start_api_server()
                log.done("Internal API (FastAPI)", t)
                log.blank()

            if not skip_db:
                log.section("Extensions")
                t = time.time()
                await self.loadextensions()
                log.blank()
            else:
                log.section("Extensions")
                log.info("Skipping extension loading (SKIP_DB=1)")
                log.blank()

            log.footer()

        except Exception as e:
            log.error(f"Setup failed: {e}")
            raise

    async def loadextensions(self):
        log = self.log
        extensions = ["jishaku"]

        # Collect extensions
        events = list(Path("events").glob("*.py"))
        handlers = [f for f in Path("handlers").glob("*.py") if f.stem != "decorators"]
        commands = list(Path("commands").rglob("*.py"))

        for f in events:
            if f.stem.startswith("_") or f.stem == "template_feed":  # posted by bloob presence (presence_bot.py)
                continue
            extensions.append(f"events.{f.stem}")
        for f in handlers:
            if f.stem.startswith("_"):
                continue
            extensions.append(f"handlers.{f.stem}")
        for f in commands:
            if f.stem.startswith("_"):
                continue
            rel = f.relative_to(Path("commands"))
            ext = "commands." + ".".join(rel.with_suffix("").parts)
            if ext == "commands.utility.presence":  # only on the bloob presence bot (presence_bot.py)
                continue
            extensions.append(ext)

        # Load extensions
        loaded, failed = 0, []
        t_start = time.time()

        for ext in extensions:
            try:
                await self.load_extension(ext)
                loaded += 1
            except Exception as e:
                failed.append((ext, str(e)))

        # Report results
        log.done(f"Loaded {loaded} extensions", t_start)
        log.info(f"  Events: {len(events)} | Handlers: {len(handlers)} | Commands: {len(commands)}")

        if failed:
            log.warn(f"{len(failed)} failed to load")
            for ext, err in failed[:3]:
                log.info(f"  └ {ext.split('.')[-1]}: {err[:35]}...")

            # Print full errors at the end
            log.blank()
            log.section("Failed Extensions (Full Errors)")
            for ext, err in failed:
                log.info(f"  {ext}")
                log.info(f"    → {err}")
            log.blank()

    def _start_api_server(self):
        """Start FastAPI + Uvicorn in a background daemon thread."""
        import uvicorn
        from api.app import create_app

        api_host = os.getenv("INTERNAL_API_HOST", "0.0.0.0")
        api_port = int(os.getenv("INTERNAL_API_PORT", "8080"))
        token = os.getenv("INTERNAL_API_TOKEN")

        if not token:
            logging.getLogger("bloob.api").info("Internal API disabled (INTERNAL_API_TOKEN not set)")
            return

        def _run():
            app = create_app(self)
            config = uvicorn.Config(
                app,
                host=api_host,
                port=api_port,
                log_level="warning",
            )
            server = uvicorn.Server(config)
            asyncio.run(server.serve())

        self._api_thread = threading.Thread(target=_run, daemon=True, name="bloob-api")
        self._api_thread.start()
        logging.getLogger("bloob.api").info("Internal API listening on %s:%s", api_host, api_port)

    async def close(self):
        self.is_shutting_down = True
        try:
            tracker = self.get_cog("CommandStatsTracker")
            if tracker:
                await tracker.flush_now()

            # Shutdown PostHog telemetry
            if self.telemetry:
                self.telemetry.shutdown()

            # Stop Redis warming
            if self.redis:
                await self.redis.stop_warming()

            # Disconnect voice clients
            for guild in self.guilds:
                if guild.voice_client:
                    try:
                        await guild.voice_client.disconnect()
                    except Exception:
                        log.exception("close failed")

            # Close Redis connection
            if self.redis:
                await self.redis.close()

            # Close shared HTTP session
            if self.http_session and not self.http_session.closed:
                await self.http_session.close()

            # Close database connections
            if self.pg:
                await self.pg.close()
        except Exception:
            log.exception("close failed")
        await super().close()


async def main():
    config = BotConfig()
    bot = Bot(config)

    try:
        await bot.start(config.token)
    except KeyboardInterrupt:
        pass
    except discord.LoginFailure:
        print("x invalid bot token")
        return
    except discord.HTTPException as e:
        if e.status == 429:
            print("x rate limited, waiting 60s before exit...")
            await asyncio.sleep(60)  # Wait before systemd restarts us
        else:
            print(f"x discord api error: {e}")
        return
    except Exception as e:
        print(f"x error: {e}")
        return
    finally:
        # Always ensure proper cleanup
        if not bot.is_closed():
            print("\nshutting down...")
            await bot.close()

        # Give aiohttp/SSL time to close gracefully
        await asyncio.sleep(0.5)

    # Cancel remaining tasks
    current_task = asyncio.current_task()
    tasks = [task for task in asyncio.all_tasks() if task != current_task and not task.done()]

    if tasks:
        for task in tasks:
            if not task.done():
                task.cancel()
        try:
            await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=5.0)
        except (TimeoutError, Exception):
            pass

    print("goodbye\n")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except Exception as e:
        print(f"x fatal: {e}")
