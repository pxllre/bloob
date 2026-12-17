# Working on bloob

Bloob is a discord.py 2.7 bot (Python 3.11, Postgres, Redis). This repo has two parts: `bot/` (the bot) and
`dashboard/` (the web dashboard, see `dashboard/README.md`). The bot code lives in `bot/adore/` and runs with
`bot/adore/` as its working directory (imports are `from utils...`, not `from adore.utils...`).
`notes/CODEBASE_INDEX.md` maps the code.

## Read first

- **`notes/COMMANDS_STATUS.md`**: which commands are done and which are left, the target slash name for every remaining
  module, bleed.bot's naming rules, how bleed's config panels behave, and the bot permission each command needs.
  Update it whenever you finish something.
- **`notes/MESSAGE_CONTENT_PLAN.md`**: why everything is moving to slash commands (Discord's message content intent),
  and what was cut.

## How the user wants work done

- **One feature at a time.** Finish one command group or panel, test it, report back, then ask before starting the
  next. Don't batch several features into one pass.
- **Copy bleed's UI, not bleed's features.** bleed.bot is the reference for naming and for *how* panels work
  (buttons, pop-up forms, select menus). Never add a setting, row or database column just because bleed has it.
  Use only settings bloob already stores and uses.
- **No empty boxes.** Don't add placeholder text such as "Nobody yet" or rows for settings that don't exist.
- **Study bleed live before building.** bleed is in the maintainer's test server (the link is in the private
  notes, not this repo; needs Claude in Chrome). Run its `/<feature> config` and open its forms, then press **Cancel**. Don't save or toggle bleed's settings.
  Their full slash list is at https://bucket.bleed.bot/commands_slash.json.

## Slash commands

- Discord allows **100** top-level slash commands; the user's cap is **99**. 80 are in use (2026-12-18: 79 slash + 1 Activity Entry Point command preserved by `sync_global` in `events/ready.py`) and the
  planned layout in `notes/COMMANDS_STATUS.md` uses about 95. Don't add a top-level command without checking that budget:
  `uv run pytest -s tests/test_slash_budget.py` prints the count and fails above 99. Put new commands in an existing group or a catch-all
  (`/utility`, `/lookup`, `/search`, `/media`, `/game`).
- Naming follows bleed: commands used many times a day are single words (`/ban`, `/play`, `/avatar`); a feature
  with settings is one noun with the same verbs under it (`add`, `remove`, `list`, `view`, `set`, `clear`,
  `reset`, `lock`, `unlock`).
- Commands from different files share a group through `utils/slash.py` (`slash.mount(...)`; groups are listed in
  `GROUPS`). Old names keep working in `/help` and in disable/enable/restrict through `extras["legacy_name"]`.
- Add a module to `SLASH_ONLY` in `utils/modules.py` once its commands are converted.
- Discord can't run a slash group itself. If a hybrid group's own callback does real work (a manager view, a default
  action) and no subcommand already does the same, give it `fallback="<verb>"` and add it to
  `tests/test_slash_fallbacks.py`.
- Status replies (`embeds.success`, `warn`, `deny`, `info`, `wait`, `cooldown`, `default`, `custom`, `interaction_respond`) are colourless Components V2 cards; one that brings its own classic View stays a colourless embed, so give buttons a LayoutView instead (`ConfirmView` is one: the helpers fill its text through `prompt()`). Every bot message is a card (2026-12-04); `embeds.components.embed_items(embed)` turns a built embed into card items, and `interaction_card` is the card form of `interaction_embed`. Only user-written `{embed}` scripts stay embeds. Every `color.*` palette entry is None: cards only take a server's /customize colour (`getcolor`) or a colour that belongs to the content (roles, hex).
- Slash commands get a synthetic `ctx.message` (no reference, no embeds, can't be reacted to or deleted). Reply with an
  embed instead of a reaction, and answer every slash invocation even when the action posts elsewhere.
- Decorators come from `handlers/decorators.py` (`hybrid.command`, `hybrid.group`, `command`, `group`) and take
  `permission=`, `bot=`, `syntax=` and `example=` for the help system.

## Permissions: be explicit

- Every command declares **`permission=`** (what the user needs) and **`bot=`** (what the bot needs).
- `bot=` names only the Discord permission that command's action uses: `ban_members` for ban, `attach_files` when
  it uploads a file, `manage_roles` when it gives roles. Use `bot="none"` when it only replies.
  Never require `administrator` of the bot.
- Plain `commands.command` / `commands.group` (not bloob's decorators) take it as `extras={"bot": "..."}`.
- Slash replies need no channel permissions, so `check_bot` in `handlers/permission.py` skips Send Messages and
  Embed Links for slash commands. If a command also posts somewhere else (another channel, a panel), declare
  `send_messages,embed_links` yourself.
- Add new non-`none` permissions to the appendix table in `notes/COMMANDS_STATUS.md`.

## Settings panels (`bot/adore/commands/security/overview.py`)

Like bleed's `/<feature> config`, each feature has its own `/<feature> menu` panel. `/overview <feature>`
opens the same panels, and a bare `/overview` shows a read-only server summary with an "Open a feature" menu.

- **Adding a feature:** write a `Panel` subclass with `key`, `title`, `emoji`, `description`, `permission`
  (who can open it, checked with `bot.perms.resolve`), and `load()`, which fills `enabled` (header toggle, or
  `None` for no toggle) and `groups` (lists of `Setting` rows). Add it to `PANELS`, and make the feature's `menu` subcommand
  call `open_panel(ctx, YourPanel)` (see `birthday_overview`).
- **No info lines under rows** (the user removed them: everyone knows what Channel or Role is). Only use
  `Setting.note` when it carries a value, like antiraid's rule summary.
- **Errors are warn embeds:** use `warn(interaction, text)` in `overview.py`, never plain `⚠ text` messages.
- **Look** (from the user's layout): heading `### <feature emoji> Title` with an emoji-only grey toggle
  (`emote.toggle_on` / `emote.toggle_off`), a separator, rows with the `emote.pencil` button, then a separator
  and any `Panel.bottom_items()` such as a "Preview a message" select (see `BirthdayPanel`).
- **Row patterns** (all copied from bleed):
  - ✏️ on a simple value opens a pop-up form (`discord.ui.Modal` with `discord.ui.Label` fields, each with a
    one-line description). Examples: `ModuleForm` (dropdowns and number boxes), `TextForm`.
  - ✏️ on a channel opens a private `ChannelCard`; on a role, a `RoleCard`; on a list of people, a private
    `PeopleCard`. All start with the picker filled in, and changing the selection is the edit.
  - `Setting(button="View")` opens a private read-only list (see `view_honeypot`).
  - A feature with many sub-modules shows one status line plus an "Edit a module" select through
    `Panel.top_items()` (see `AntinukePanel`) instead of a row per module.
- After saving, every editor calls `view.refresh()`, which reloads and redraws the panel.
- **Limit:** a message can hold **40** components, nested ones included. Check `view.total_children_count`.
  Confessions uses 36, Antinuke 14, Antiraid 19, Birthdays 17, Server Logs 40 at 7 groups a page (its summary line sits in the heading to fit).

## Database

- The schema is `bot/adore/database/scheme.sql`, with `schema.dbml` documenting it. With `USE_AUTO_SYNC=1` (the
  default), startup adds missing tables and columns. Nothing gets dropped automatically.
- Don't add columns to imitate bleed (see above).
- Gotchas:
  - Antinuke's "Everyone Pings" protection is stored in the `anti_emoji_delete` column.
  - The antinuke and antiraid whitelists are the same list.
  - New-account age is `antiraid_join_threshold`.
  - Case proof isn't stored in the database: it is the pictures and files on the case's mod log card. `guild_cases.entries`
    lists each card (`[channel or thread id, message id]`) so `/case proof` can edit it through the "bloob logs" webhook.
  - The pools register a json/jsonb codec: pass dicts/lists to JSONB parameters, never `json.dumps(...)` (that stores a
    JSON string). Older rows may still be double-encoded, so read them with `decode_json` from `database/models/_sql.py`.
  - Setters that turn `**kwargs` keys into column names must go through `checked_columns(...)` (same file).

## Testing

You can't run the bot, and discord.py isn't installed globally.

- Python commands run from `bot/`. Dependencies are managed with **uv** (`bot/pyproject.toml` + `bot/uv.lock`). `uv sync` builds `.venv` with everything,
  including dev tools. After changing dependencies run `uv lock` and commit `uv.lock`.
- Panels and forms: build them against small fake `bot` / `guildsdb` / `guild` objects, call `load()`, then
  `json.dumps(view.to_components())` and check the component count.
- `python -m compileall -q adore/commands adore/handlers`
- `uv run pytest` (all tests must pass). It includes `test_imports.py` (every module imports) and
  `test_slash_budget.py` (loads every cog, enforces the slash cap).
- CI (`.github/workflows/ci.yml`) runs lint, format, `uv lock --check`, the tests, a Docker image build and the
  dashboard checks on every push and PR. Dependabot opens grouped weekly update PRs (`.github/dependabot.yml`).
- `uv run ruff check .` and `uv run ruff format --check .` must both be clean. Bare `except:` is not allowed;
  use `except Exception:`.
- Dashboard checks: `npm run typecheck` and `npm run build` in `dashboard/` (CI runs both).
- Say plainly what you could not test, for example that nothing was run in Discord.


## Repo state

- `main` on https://github.com/pxllre/bloob (public). The status site (bloob.lol), the presence bot's site side, the docs
  site and the server's deploy and backup scripts are in https://github.com/pxllre/bloob-status.
- **Pushing to `main` deploys** bloob's own instance: the server rebuilds the bot and dashboard once CI passes.
- Bot features that use bloob.lol (`/presence`, the `/family partner` card, template feed and review, forum sync,
  status role and watch, the stats card) talk to it through `services/status_site.py` or its `bloob_status` tables.
  They do nothing unless `STATUS_INTERNAL_URL` / `STATUS_INTERNAL_KEY` are set or the bot is in bloob's own servers
  (IDs in `utils/constants.py`).
- Music (`services/music_sources.py`, `services/music_player.py`, `commands/music/music.py`): settings in
  `guild_music`. davey is pinned below 0.2 in `pyproject.toml` (davey 0.2 makes E2EE voice silent with this
  discord.py). Extra voice-only "music worker" bots come from `MUSIC_WORKER_TOKENS` (comma-separated).
- discord.py is pinned to commit `026a882` (context menu limit 15), newer than 2.7.1. Switch to the PyPI release
  once one includes it.
- bloob's custom emojis (`utils/constants.py`, `utils/emojis.py`, `data/emojis.json`) are uploaded to bloob's own
  servers and app; a self-hosted copy shows them only if it uses the same bot application.
- `emote.enabled` / `emote.disabled` are bloob's own on/off emojis and are what the panel toggle uses.
- The `security_admin` permission also lets the server owner and fake owner through.
- Instagram and TikTok cookies are never in git: they go in `bot/adore-asset/cookies/`, which compose mounts.
