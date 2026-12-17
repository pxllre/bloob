# Bloob - Codebase Index

Multi-purpose Discord bot built with **discord.py** (Python 3.11+), PostgreSQL (asyncpg), Redis, and FastAPI. Monorepo with two deployables: the `bloob` bot and an Astro marketing site. The bot runs on Docker Compose (Postgres 16, Redis 8, Cloudflare Tunnel).

## Top-level layout

| Path | Purpose |
|---|---|
| `adore/` | Main bot package (~730 Python files total in repo) |
| `docs/` | Mintlify documentation site (MDX) |
| `adore-asset/` | Logo (`media/logo.png`, the white bloob, is the source) and runtime assets (fun, `cookies/` mounted into the bot for scraping) |
| `tools/bloop/` | bloop, the animated avatar studio (Vue + Vite, based on bloub, MIT). `bloop.html` is a prebuilt single file. Not part of the bot image |
| `notes/` | Internal planning notes: this index, `COMMANDS_STATUS.md`, `MESSAGE_CONTENT_PLAN.md` |
| `Dockerfile` / `docker-compose.yml` | Two-stage Python 3.11-slim image (uv builder, slim runtime with only `adore/` + `adore-asset/`); services: `postgres`, `redis`, `adore`, `status`, `cloudflared` |

Tooling: uv (`pyproject.toml` + `uv.lock`, Python pinned in `.python-version`), ruff lint/format, pytest, pre-commit. Environment template: `.env.example`.

## Main bot - `adore/`

### Entry point - `main.py`
- `commands.AutoShardedBot` subclass; prefix + slash commands; intents: message_content, members, presences, voice_states. Shard count from `SHARD_COUNT` env (default 2).
- Global rate limiting: token bucket (3 cmds/5s per user) + per-command 3s anti-spam via `add_check`.
- `on_message` is a no-op on the Bot class - `events/message.py` cog calls `process_commands`.
- `setup_hook()` sequence: `BotConfig` → Postgres connect (shard-aware pooling) → optional schema auto-sync (`USE_AUTO_SYNC`, `SKIP_DB=1` escape hatch) → DB models as bot attrs (`bot.usersdb`, `bot.guildsdb`, `bot.economydb`, `bot.familydb`, …) → Redis connect + warming → services → FastAPI thread → `loadextensions()`.
- `loadextensions()` auto-discovers every `.py` under `events/`, `handlers/` (except `decorators.py`), and `commands/` recursively; `_`-prefixed files are skipped. Each module exposes `async def setup(bot)`.
- Internal FastAPI (`api/app.py:create_app`) runs in a daemon thread; Bearer-token auth (`INTERNAL_API_TOKEN`); disabled if no token. Serves the website/dashboard (e.g. `POST /internal/verifications`).
- Telemetry via PostHog (no-op without key); graceful `close()` flushes stats/telemetry/markov.

### `handlers/` (loaded as cogs)
`aliashandler` (command aliases), `embedparser` (user embed JSON/YAML), `errorhandler` (global error handling, throttled), `finder` (member/user converters), `parser` (duration parsing), `permission` (permission checks), `replybutton` (`{button: reply && ...}` templates). `decorators.py` is imported, not auto-loaded - `@hybrid.command(...)` factories from `utils/setup.py` carrying `name/aliases/description/syntax/example/permission` metadata for the custom help system.

### `events/` (cogs, grouped)
- **Lifecycle:** `ready`, `guildjoin`, `guildupdate`, `presence` (status rotation), `message` (main listener + XP buffer), `interaction` (ticket modals/UI).
- **Logging:** `logs` (every server log event, mod case card buttons; events and groups in `services/logs.py`), `auditlog` (outside bans/kicks/timeouts as mod cases, boosts), `usagelog`, `devlog`, `commandstats`, `webhookcache`.
- **Moderation/security:** `antinuke`, `memberjoin` (greeting + antiraid), `memberleave`, `honeypot`, `invitetracker`, `user` (name tracking), `imgonly`, `voicemaster` (voice-time loop).
- **Social/boards:** `_board` (shared base, not loaded), `starboard`, `clownboard`, `spotlight`, `reaction` (reaction roles), `autoreact`, `channelreact`, `badge`.
- **Misc:** `phone` (cross-server phone relay).

### `commands/` - 198 files, ~79k lines, ~163 loadable command cogs
| Category | Modules | Contents |
|---|---|---|
| `customize/` | 1 | avatar, banner, bio, name, color |
| `developer/` | 12 | `bot/` (fetch, guide, messaging, server, su, traceback), `system/` (alert, blacklist, caller, premium, userdata, whitelist) |
| `fun/` | 24 | confession, family, games, marry, phone, roleplay (~18 actions), truthdare; `economy/` (9): balance, business, core, drop, earn, gamble, store, work |
| `information/` | 15 | ask, help, information, invites, joined, permissions, whois; `guild/` (4), `profile/` (5: afk, birthday, names, profile, timezone) |
| `media/` | 4 | gif, klipy, media (caption), quote |
| `moderation/` | 16 | `actions/` (ban, kick, mute, warn, jail, nuke, purge, pin, stripstaff, …), `history/` (modstats/modhistory), `invoke` |
| `music/` | 2 | music (player commands, now-playing card, queue view), shazam (`/shazam` + Identify Song menu) |
| `notifications/` | 5 + `_notification` base | instagram, tiktok, twitch, twitter, youtube feed alerts |
| `security/` | 13 | antinuke, antiraid, disable/enable command/module, restrictcommand, fakepermissions, leakcheck, setup, settings |
| `server/` | ~44 | autoreact, autoresponder, autorole, backup, boosterrole, bumpreminder, buttonrole, dropdownrole, filter, giveaways, greet, honeypot, levels, logs, markov, prefix, reactionrole, revive, role, stats, stickymessage, voicemaster; `boards/` (starboard, clownboard), `ticket/` (ticket.py + 12 helpers) |
| `social/` | 6 cogs + 15 helpers | github, roblox, valorant, `lastfm/` (most complex: lastfm.py 1,884 lines + 10 helpers), `spotify/`, `tiktok/`, `twitch/`, `twitter/` helper packages |
| `utility/` | 29 | alias, calculate, color, crypto, define, embeds, emoji, google, image, lyrics, ocr, poll, remind, screenshot, snipe, spotlight, tag, transcribe, translate, urban, weather, … |

Largest modules: `fun/economy/store.py` (3,091), `fun/economy/business.py` (2,507), `fun/economy/earn.py` (2,406), `fun/economy/core.py` (2,026), `social/spotify/_spotify.py` (1,692), `fun/confession.py` (1,635).

### `database/`
- `postgres.py` - asyncpg wrapper; single pool or `ShardPoolManager` (`pool_manager.py`) routing per guild with fallback.
- `redis.py` - `redis.asyncio` hot caches (leaderboards, guild config, snipes); gzip JSON; background warming. Redis 8+ required.
- `sync.py` - `auto_sync` diffs live schema against `scheme.sql` (schema.dbml, indexes.sql alongside). No ORM - hand-written SQL.
- `models/` - one class per domain, mounted on the bot in `setup_hook`: `user.py` (3,067 lines), `guild.py` (5,613), `economy.py`, `business.py`, `phone.py`, `family.py`, `giveaway.py`, `inventory.py`, `system.py`.

### `services/` (plain classes stored as bot attrs)
`system` (premium/platform state), `moderation`, `expiry` (scheduled expirations), `social_notifications`, `birthday`, `cleanup`, `user`, `phone` (+`phone_templates`), `markov` (chat learning), `telemetry`, `webhooks`; feature clients: `spotify`, `spotify_search`, `music_sources` (song lookup, yt-dlp) + `music_player` (playback), `shazam`, `lyrics` (LRCLIB), `instagram`, `workers_ai` (Cloudflare Workers AI for `/ask` and Transcribe).

### Other directories
- `api/` - FastAPI internal API (`app.py`, `deps.py` auth, `routes/internal.py`).
- `embeds/` - shared UI: `embed.py`, `components.py` (Components v2), `views.py` (Confirm/Paginator), `paginator.py`, `stafflogs.py`.
- `utils/` - `setup.py` (`BotConfig`: root `.env`; `ADORE_TOKEN`, prefix `,`, `POSTGRES_*`, `DEVELOPERS`, Google/YouTube keys), `startup.py`, `constants.py`, `simple_bucket.py`, `event_cache.py`, `modules.py`, `imagegen.py`, `family_tree.py`, `leveling.py`, `emojis.py`, and more.
- `data/` - bundled JSON/npz (emojis, colornames, economy RAG knowledge + embeddings).
- `scripts/` - standalone CLI: `cmds.py` (AST command-doc generator).
- `logs/` - runtime output only (`bot.log`, `usage.log`).
- `assets/` - emoji, fonts, icons, overlays, shop images.

## Conventions
- Every loadable module (events, handlers, commands) ends with `async def setup(bot)` calling `bot.add_cog(...)`; the loader globs the filesystem - no manual extension list.
- Flat top-level imports (`from database.postgres import ...`) - the bot runs with `adore/` as its working directory.
- Commands use `@hybrid.command(...)`/`@hybrid.group(...)` decorator factories with rich metadata (`syntax`, `example`, `permission`) powering the custom help; `@app_commands.describe` for slash params.
- Subcommands live under category-named parent commands (`ticket panel create`, `economy store buy`).
- `_`-prefixed modules are private helpers, never loaded as cogs.
- Config via a single root `.env` (python-dotenv). Key vars: `ADORE_TOKEN`, `ADORE_PREFIX`, `POSTGRES_*`, `REDIS_HOST/PORT`, `SHARD_COUNT`, `SKIP_DB`, `USE_AUTO_SYNC`, `INTERNAL_API_HOST/PORT/TOKEN`, `DEVELOPERS`, `CLOUDFLARE_TUNNEL_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_AI_TOKEN`, plus Google/YouTube keys.
