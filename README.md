<div align="center">

<img src="bot/adore-asset/media/logo.png" alt="Bloob" width="128" />

# Bloob

A multipurpose Discord bot for moderation, server security, community features and fun, built on discord.py,
and its web dashboard.

[![CI](https://github.com/pxllre/bloob/actions/workflows/ci.yml/badge.svg)](https://github.com/pxllre/bloob/actions/workflows/ci.yml)
[![Python 3.11](https://img.shields.io/badge/python-3.11-3776AB?logo=python&logoColor=white)](https://www.python.org)
[![discord.py](https://img.shields.io/badge/discord.py-2.7-5865F2?logo=discord&logoColor=white)](https://github.com/Rapptz/discord.py)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Discord](https://img.shields.io/badge/support-Discord-5865F2?logo=discord&logoColor=white)](https://discord.gg/cupi)

</div>

## Features

Bloob runs on slash commands and right-click (context menu) commands. Every command declares the permission it
needs from the member and from the bot, and features with settings open an interactive `/<feature> menu` panel.

| Area | What it covers |
|---|---|
| **Moderation** | Ban, kick, timeout, mute, jail and warn; cases and moderation history; purge; channel lock, hide, slowmode and nuke; forced nicknames |
| **Security** | Anti-nuke and anti-raid with whitelists, honeypot channels, fake permissions, and per-command or per-module disable and restrict |
| **Server** | Levels, tickets, starboard, reaction / button / dropdown roles, auto roles, booster roles, welcome messages, auto responders, sticky messages, giveaways, logs, backups, VoiceMaster, bump reminders |
| **Economy & fun** | Balance, daily, work, businesses and a store; coin flip, slots, dice, blackjack and mines; marriage and family trees; roleplay; truth or dare and party games; anonymous confessions |
| **Music** | Music player with a queue, now-playing card, DJ role and lyrics; song identification from a message |
| **Social** | Instagram, TikTok, X, Twitch, GitHub, Roblox and Valorant profiles |
| **Utility** | Embed builder, reminders, polls, translation, OCR, voice message transcription, weather, dictionary and Urban Dictionary, lyrics, emoji and sticker tools |
| **AI** | `/ask` for answers from a language model |
| **Customisation** | Per-server bot avatar, banner, bio, name and embed colour |

## Running Bloob

### Docker

Requires Docker Engine 24+ with the Compose plugin.

```bash
cp .env.example .env          # fill in BLOOB_TOKEN, POSTGRES_PASSWORD and the IDs you use
docker compose up -d --build
docker compose logs -f bot
```

| Service | Description |
|---|---|
| `postgres` | PostgreSQL 16 (volume `postgres-data`) |
| `redis` | Redis 8 cache (volume `redis-data`) |
| `bot` | The bot (`bot/`) |
| `dashboard` | The web dashboard on http://localhost:3001 (`dashboard/`) |

The bot creates and updates its database tables on startup (`USE_AUTO_SYNC=1`). Instagram and TikTok cookies are not
kept in git: put them in `bot/adore-asset/cookies/`, which is mounted into the container read-only.

For the dashboard, set `STATUS_DISCORD_CLIENT_ID` / `STATUS_DISCORD_CLIENT_SECRET` to your bot's application, add
`<DASHBOARD_URL>/auth/callback` to its OAuth2 redirects in the Discord Developer Portal, set `DASHBOARD_SESSION_KEY`
to a long random string, and set `INTERNAL_API_TOKEN` so it can talk to the bot.

### Local development

The bot needs [uv](https://docs.astral.sh/uv/), PostgreSQL 14+ and, optionally, Redis.

```bash
cp .env.example .env
cd bot
uv sync                       # creates .venv with Python 3.11 and every dependency
cd adore && uv run python main.py
```

The dashboard needs Node 22:

```bash
cd dashboard
npm install
npm run dev                   # http://localhost:5180
```

Before pushing, run the same checks as CI:

```bash
cd bot && uv run ruff check . && uv run ruff format --check . && uv run pytest
cd dashboard && npm run typecheck && npm run build
```

## Configuration

All settings come from one `.env` at the repo root; [`.env.example`](.env.example) lists each one.

- **Required:** `BLOOB_TOKEN` and the `POSTGRES_*` connection settings.
- **Optional:** Redis (strongly recommended), the internal API token, log channel IDs, and API keys for the media,
  music and AI features. A feature whose key is left empty is turned off.

## Project layout

| Path | Contents |
|---|---|
| [`bot/adore/`](bot/adore) | The bot: commands, events, handlers, services and the database layer (`database/scheme.sql`) |
| [`bot/tests/`](bot/tests) | Pytest suite, including an import check for every module and the slash command budget |
| [`bot/adore-asset/`](bot/adore-asset) | The logo and runtime assets |
| [`dashboard/`](dashboard) | The web dashboard: Hono server (`server/`) and Vue app (`web/`); see its [README](dashboard/README.md) |
| [`notes/`](notes) | Codebase index, command status and the slash command plan |

The bloob.lol status site lives in its own repo, [bloob-status](https://github.com/pxllre/bloob-status).

## Contributing

Issues and pull requests are welcome. Please keep changes focused, make sure the checks above pass, and describe what
you tested.

## License

Bloob is released under the [MIT License](LICENSE).
