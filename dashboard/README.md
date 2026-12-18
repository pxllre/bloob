# bloob dashboard (dash.bloob.lol)

The web dashboard for bloob: a list of your servers, each server's activity, and bloob's settings for it.
Public at **https://dash.bloob.lol**. This file is for whoever works on it next (person or AI): what each part
does, where the data comes from, and how it is run and deployed.

## At a glance

| | |
| --- | --- |
| Stack | Hono on Node 22 (`server/`, TypeScript run directly by Node's type stripping, no build step) + Vue 3 / Vite / vue-router (`web/`) |
| Look | Copied from greed.best/dashboard: Satoshi (Fontshare), near-black surfaces, pill tabs, Remix Icon's **filled** icons (`web/src/components/Icon.vue`) |
| Data | bloob's own Postgres (the bot's tables, read directly) + Discord's REST API (bot token and the visitor's OAuth token) |
| Login | Discord OAuth2 with PKCE through bloob's bot app (public client, no secret), scopes `identify guilds` |
| Production | Compose service `dashboard` (container `adore-dashboard`), port 3001, Cloudflare Tunnel `bloob`: `dash.bloob.lol -> http://dashboard:3001` and `activity.bloob.lol -> http://dashboard:3001` |
| Dev | `docker compose -f dashboard/compose.dev.yml up -d`, hot reload on port 5180 (`DASHBOARD_URL` in the repo's `.env`) |

## Files

```
server/
  index.ts      routes; host-aware serving for dash.bloob.lol (index.html) and activity.bloob.lol (activity.html, player routes only)
  auth.ts       /auth/login, /auth/callback, /auth/logout, sealed session cookie & Activity Bearer token exchange
  activity.ts   /activity/config, /activity/token, and allowlisted /activity/img image proxy (5 MB cap, memory cache)
  guilds.ts     everything about servers: the list, one server, settings, activity, a member's activity, logs
  appeals.ts    appeals: the public appeal page's API and the managers' Appeals page
  filter.ts     the Filter page: every /filter command, through Discord's AutoMod API with the bot token
  access.ts     the Access page: /access's fake permissions, restrictions and disabled commands/modules (command list from the bot's /internal/access/catalog)
  confessions.ts the Confessions page: /confession menu, block, unblock, author and message preview/removals
  tickets.ts    the Tickets page: every /ticket command (settings, panels, options, forms, live tickets, staff profiles and stats)
  birthdays.ts  the Birthdays page: /birthday menu, enable/disable, channel, role, message, preview/test and personal birthday
  levels.ts     the Levels page: /levels menu, roles, sync, cleanup, reset, setlevel, setxp and leaderboard (through adore/api/routes/levels.py)
  security.ts   the Security page: antinuke and antiraid settings, whitelist and admins, and their log
  profile.ts    the Bot profile page: bloob's name, About me, name style, avatar and banner in one server (PATCH members/@me)
  panels.ts     the Server Logs and VoiceMaster pages: access checks, then bloob's internal API (adore/api/routes/settings.py)
  music.ts      the Music page: the bot's player through its internal API, history from the database, LRCLIB lyrics
  db.ts         the Postgres pool (POSTGRES_* like the bot)
  redis.ts      drops the bot's cached guilds row (Redis guild:<id>, 30 min) after every settings save, so the bot sees it at once
web/
  index.html    loads Satoshi
  activity.html second Vite entry for Discord's embedded Music Activity (no external CDN links; PostHog goes through `/ingest/*`, proxied by the server to PostHog US)
  public/fonts/ self-hosted Satoshi woff2 files (400, 500, 700, 900) used by the Activity entry
  src/main.ts   router (/, /server/:id/:page?, /login) and the root: <RouterView> + <Toasts>
  src/activity/ Activity.vue (Embedded App SDK bootstrap, PKCE auth, layout/orientation modes), main.ts, fonts.css, activity.css
  src/session.ts  the logged-in user (/api/me), avatar URL, logout
  src/toast.ts  the notice store: toast.success / toast.error / toast.info
  src/copy.ts   copy to the clipboard with a toast; falls back to execCommand on http pages (the dev server), where navigator.clipboard doesn't exist
  src/cache.ts  each API page's last answer in localStorage (per user, newest 60, cleared on logout): a reload paints from it at once, then the fresh answer replaces it
  src/styles.css  all the CSS (tokens at the top, then each part, then the phone rules)
  src/pages/    Home.vue (server list), Server.vue (sidebar + pages), Login.vue, Appeal.vue (public appeal page)
  src/components/
    Activity.vue        the server's activity (Overview shows it with `summary`, the Activity page in category tabs)
    MemberActivity.vue  public member activity view (non-managers on Activity page with ?member=<id>)
    Moderation.vue      dedicated searchable, filterable moderation logs page
    Members.vue         server member directory with activity and punishment counts
    Appeals.vue         managers' Appeals page: the appeal link (picked once by the owner) and pending/approved/denied appeals
    MemberProfile.vue   full manager member profile (activity, punishments, active sanctions, mod history, notes, commands)
    ServerLog.vue       Overview's moderation log and split command log
    Birthdays.vue       Overview's upcoming birthdays list (UTC/timezone-aware countdowns via birthday.ts)
    BirthdaySettings.vue the Birthdays page: Settings, Message, Upcoming and History tabs
    Select.vue          custom dropdown selector (v-model)
    Filter.vue          the Filter page: Filters, Words, Exempt, Points and Names tabs
    Confessions.vue     the Confessions page: Settings, Message, Blocked words, Blocked and Confessions tabs
    Tickets.vue         the Tickets page (with components/tickets/*): Settings, Panels, Options, Forms, Tickets and Staff & Stats tabs
    Levels.vue          the Levels page: Settings, Message, Roles and Leaderboard tabs
    Access.vue          the Access page: Fake permissions, Restrictions, Disabled commands and Disabled modules tabs
    Pick.vue            searchable dropdown for the pop-up forms, one value or several
    Security.vue        the Security page: Antinuke, Antiraid, Honeypot, Trusted and Logs tabs
    Modal.vue           a pop-up form like greed's: title, fields, Cancel and the action
    Logs.vue            the Server Logs page: log channels and what's ignored
    VoiceMaster.vue     the VoiceMaster page: setup, the menu's settings, moderator roles, leaderboard
    BotProfile.vue      the Bot profile page: identity, name style, avatar and banner, who can edit, live preview
    ServerSettings.vue  the Server page: fake owner, jail/mute setup, booster base role, appeals on/off, activity visibility
    Chart.vue           day-by-day bars (one series) or lines (several), dashed average line, hover readout
    AreaChart.vue       the small spark lines at the bottom of the total cards
    Ranking.vue         a top-10 table with inline share bars; rows can link somewhere (`to`)
    Tabs.vue            the sliding segmented control (v-model)
    Toasts.vue          the stacked notices, bottom right
    Icon.vue            Remix Icon paths by short name
Dockerfile, .dockerignore   the production image (builds web, then runs server/index.ts)
compose.dev.yml             the dev container (Vite + node --watch)
```

## Pages

- `/` **Your servers**: every server of yours that bloob is in (any permissions), plus servers you own or can
  manage that bloob isn't in yet, with an "Add bloob" invite (the permissions bloob's commands use, never
  Administrator). Each card has the server's banner (else its icon blurred, else the default grey gradient from
  `web/src/art.ts`) and the server's picture (else its initials on a grey gradient); a dashed **Add server** card ends the list.
- `/server/:id` **Overview** (managers only): greeting, four totals (messages, voice time, new members, reactions)
  for 7/30/90 days with changes against the period before, a link to Activity, the **moderation log**
  (bloob's cases, newest first, with counts per action) and the **command log** (top commands and the latest uses).
- `/server/:id/activity` **Activity**: members (joins), messages, voice, invites and reactions, each with
  numbers, a daily chart with its average, and top-10 tables with share donuts (members and channels, invites and
  inviters, reactors and emojis). Clicking a person opens **their page** (`?member=<id>`): rank by messages,
  totals, a daily chart per metric, and their channels.
- `/server/:id/settings` **Server** (managers only), with the bot's own rules: the owner (read-only); the
  **fake owner** (only the real owner sets or removes it, like `/fakeowner`: search a member, confirm); **Jail Role**
  and **Mute Role** (Administrator; `guilds.jail_role` / `mute_role`, which the bot uses through
  `ModerationService.role()`, falling back to the roles named `jailed` / `muted`); when one is missing there is also
  **Set up**, which does what `/setup` / `/setupmute` do (`POST /api/guilds/:id/setup/jail|mute`: the role(s), the
  same denied permissions on every channel, and #jailed); the **booster base role** (Administrator, like
  `/baserole`; only roles below bloob's highest); and **Who can see server activity**.
- `/server/:id/profile` **Bot profile** (the owner and fake owner, plus Administrators when the owner turns on
  "Administrators can edit", `guild_config.customize_admins`, which `/customize` follows too), laid out like greed's Bot
  profile page without its Persona/AutoPFP tabs or premium card: Display name and About me, the name style (Font, Effect,
  Colour, Reset), Avatar and Banner uploads (PNG/JPEG/WebP/GIF up to 8MB), and a live preview of the profile card. One
  save bar sends every change to Discord's `PATCH /guilds/<id>/members/@me` with the bot token. The name style isn't in
  Discord's docs: `display_name_font_id`, `display_name_effect_id` and `display_name_colors` work for bots, and Discord
  keeps a style only when all three are sent together (colours may be `[]`; all three `null` resets it). Fonts are
  Discord's ids (gg sans 11, Sakura 3, Jellybean 4, Modern 6, Medieval 7, 8Bit 8, Vampyre 10, Tempo 12, Monkey Bars 13,
  Mainframe 14, Headbang 15, Journal 16), effects 1-5 (Solid, Gradient, Neon, Toon, Pop); the preview draws them with
  Google Fonts' closest typefaces. Discord doesn't send a member's bio back, so About me is `guild_config.customize_bio`.
- `/server/:id/appeals` **Appeals** (managers only), three tabs. **Settings**: the owner picks the appeal link
  `bloob.lol/appeal/<slug>` once (it can't be changed; `guild_appeal_pages`); Accept appeals (`guilds.appeals_enabled`,
  on by default; off, the page says appeals are closed); the review channel (`guilds.appeal_review_channel`: each new
  appeal gets a card with Approve and Reject, answered by `adore/events/appeal_buttons.py`) and the log channel
  (`appeal_log_channel`: a line per appeal and decision). **Forms**: each punishment's questions (1-5, at least one
  required; `guild_appeal_forms`, none = the standard three). **Submissions**: Pending / Approved / Rejected, with Approve /
  Reject. Only bans, timeouts, jails and mutes can be appealed. Posting the card and deciding run in the bot
  (`adore/services/appeals.py`, through `POST /internal/settings/<id>/appeals`), so the card's buttons and the dashboard do
  the same thing; deciding needs bloob online. An approved ban DM has a "Join back" button (the vanity link, else a one-use 7-day invite;
  bloob needs Create Invite). Approving lifts the punishment: Discord's ban (and bloob's hardban row) and timeout directly,
  bloob's jail and mutes by setting `expires_at = now()` so the bot's expiry loop gives the roles back. Either way
  bloob DMs the person the decision.
- `/server/:id/player` **Player** (Music › Player; managers, plus whoever `guild_music.player_access` lets in, same
  choices as activity: everyone / 7+ day members / moderators / owner): the live player (cover, seek bar, back / play /
  skip, shuffle, repeat off/queue/track, volume, Leave), then two tabs. **Home**: search (JioSaavn, then SoundCloud;
  Play or Next) or a pasted link, Up next (play now, remove, clear) and Recently played (`guild_music_history`, the
  newest 200 songs per server; Play queues one again). **Lyrics**: time-synced lyrics from LRCLIB that follow the song
  (click a line to jump there). The page asks the bot every 3 seconds while it's visible. The bot applies its slash
  rules: you play from a voice channel and control the music from the bot's channel, with the DJ role when one is set.
- `/server/:id/music` **Music settings** (Music › Settings; managers): who can use the player, 24/7 (a voice channel
  bloob stays in alone and rejoins after restarts, `guild_music.stay_channel_id`), Autoplay, DJ Role, Volume and Max
  Bitrate (the same `guild_music` settings as /music menu). Saves go through the bot so the running player changes at
  once. The player lives in the bot, so `server/music.ts` calls bloob's internal API (`adore/api/routes/music.py` ->
  `services/music_web.py`, `http://adore:8080`, `INTERNAL_API_TOKEN`).
- `/appeal/:slug` **the public appeal page** (bloob.lol/appeal/<slug> redirects here from the status server). Its own
  login (`/auth/appeal`, cookie `bloob_appeal`, 7 days) adds bloob to the person's apps (scopes
  `identify applications.commands`, `integration_type=1`) so bloob can DM them after they're banned. It lists what is
  held against them in that server (Discord ban, timeout, bloob's jail, mute, image mute, reaction mute, each with its
  latest case), and one appeal per punishment case with three questions: why were you <punished>, why should it be
  lifted, anything else (optional).
- **Discord Activity (`activity.bloob.lol`)**: the Music › Player embedded inside Discord voice calls via `@discord/embedded-app-sdk` (same `Player.vue` component in `embedded` mode). Uses PKCE (`code_challenge`/`code_verifier`) with bloob's public client and exchanges the code at `POST /activity/token` for an in-memory 12-hour AES-GCM sealed Bearer token (`Authorization: Bearer`). Supports Focused, Portrait (`ORIENTATION_UPDATE`), and interactive Picture-in-Picture (`ACTIVITY_LAYOUT_MODE_UPDATE`) mini-player modes, proxies covers and avatars through `/activity/img?u=` (allowlist: `c.saavncdn.com`, `i.scdn.co`, `i1–i4.sndcdn.com`, `cdn.discordapp.com`), and serves self-hosted Satoshi woff2 fonts from `/fonts/`. On `activity.bloob.lol`, only `/`, `/activity/*`, `/api/guilds/:id/music` (plus `/search` and `/history`), `/api/music/lyrics`, and static assets are reachable; every other path returns 404. Preview locally at `/activity.html?preview=1`. The bloob presence app (`PRESENCE_APP_ID`, default 1576877882322583704) opens the same site but always shows the dashboard (the server it was opened in, or the server list in a DM), not the player: the page reads the app ID from its `<app id>.discordsays.com` address and sends it to `/activity/token`, which accepts only bloob's app and that one (`PRESENCE_CLIENT_SECRET` only if that app isn't a public client).
- `/server/:id/security` **Security** (the owner, the fake owner or a security admin, like `/antinuke menu`; it shows
  for them even without Manage Server), laid out like greed's antinuke page: a status card, a table, and a pop-up form
  (`Modal.vue`) per row. **Antinuke**: the on/off switch and "watching N of 8", how many it caught and when last, then
  each module (Mass bans, Mass kicks, Roles, Channels, Webhooks, Everyone pings, Permissions, Vanity); its pop-up has
  the switch, the threshold (1-10 in a minute, not Vanity) and the punishment. Turning a module on turns antinuke on,
  like the panel. **Antiraid**: New accounts (with the account age, 1-9999 days), Default avatars and Bots, each Kick or
  Ban; it has no switch of its own (it's on when a check is). **Honeypot** (`/honeypot`, changes need Administrator):
  up to 10 bait channels, each with Softban / Kick / Ban; adding one posts the same warning message the bot posts
  (`utils/honeypot.py`), a new punishment edits it, removing deletes it. **Trusted**: the shared whitelist and the
  security admins in one table, added through a pop-up (only the owner and fake owner add or remove admins).
  **Logs**: every punishment antinuke and antiraid handed out (`guild_security_log`), newest first, 50 at a time.
  Every save drops the bot's `guild:<id>` and `security:<id>` Redis keys; the bot caches honeypot channels 45 seconds.
- `/server/:id/filter` **Filter** (managers): every `/filter` command, each filter being bloob's AutoMod rule found by
  its name, like `services/filter.py` (the TS copies its rule names and regex patterns; keep them in step).
  **Filters** (`/filter set`, `/filter clear`): each of the 8 filters' switch, threshold, punishment (only the ones
  bloob has the permission for), timeout length, and the channels it's off in. **Words** (`/filter word add/remove/reset`).
  **Links**: sites the Links filter lets through (its rule's `allow_list`, as `*site*`).
  **Regex**: up to 10 of the server's own patterns on the "Bloob Regex Filter" rule (the first one makes it, switched
  on). **Exempt** (`/filter exempt`): roles go on every rule; members get the "bloob filter exempt" role (only members below
  you, unless you're the owner). **Strikes** (`/filter strikes member/clear`): every hit adds a strike
  (`guild_filter_points`); `filter_config.strikes` holds on/off, the most a member holds, hours until they clear after
  the last one (0 keeps them, `guild_filter_points.updated_at`) and levels (timeout, kick or ban at N strikes), which
  the bot applies in `on_automod_action`. **Names** (`/filter names menu` and
  `cleanup`; needs Manage Nicknames): the cleanup pages through every member with the bot token and renames them,
  without the bot's log posts. Discord's own refusals are shown as "Discord refused the AutoMod rule: ...".
- `/server/:id/logs` **Server Logs** (managers, like `/logs menu`), laid out like greed's Logging page:
  **Log channels** (bloob's log groups: Add opens a pop-up with the channel, an optional name and the events as category
  cards, each opening to its single events; picking a forum makes one post per category like `/logs forum`; each row
  has its switch, Edit and Remove) and **Ignored** (Ignore bots, then channels, members and roles, 25 of each). Every
  change goes through the bot (`services/settings_web.py`), which reuses `create_log_group`, `log_channel_problem` and
  `logs.create_forum_posts`.
- `/server/:id/voicemaster` **VoiceMaster** (Administrator, like `/voicemaster menu`): Set up / Reset (the commands'
  `setup_voicemaster` / `reset_voicemaster`), the interface's channel with Resend (`resend_interface`), Join Role, Lock
  Role, Name, Region, Bitrate, Interface Panel, moderator roles (`toggle_moderator`) and a Leaderboard tab. The
  commands people run on their own voice channel (lock, hide, limit, rename, transfer ...) stay in Discord.
- `/server/:id/access` **Access** (Administrator, the owner or the fake owner): the bot's `/access` on one page.
  **Fake permissions** (owner and fake owner only, like `/access fakepermissions`): a role and the bot permissions it
  counts as having (`guild_fake_permissions`). **Restrictions** (`/access restrict`): a command's allowed roles, stored
  on its old root name (`avatar` for `/user avatar`) in `guild_restricted_commands`. **Disabled commands** and
  **Disabled modules** (`/access command|module disable`): everywhere, or in some channels and/or for some roles
  (`guild_disabled_commands` / `guild_disabled_modules`, scopes `global`, `channel`, `role`; the bot's check reads all
  three). The command and module lists come from the bot (`adore/api/routes/access.py`, kept 10 minutes), so the names
  match what the bot stores. Each save drops the bot's `fake_perms:`, `cmd_restrictions:`, `disabled_cmds:` or
  `disabled_mods:<id>` Redis key.
- `/server/:id/confessions` **Confessions** (managers, like `/confession menu`, `/confession block`, `/confession unblock` and `/confession author`): five tabs. **Settings**: enable/disable switch, Confession channel (setting posts the Confess button through `adore/api/routes/confessions.py` + Resend button), Reports channel, Anonymous mode, Cooldown (0–1,440 min), Required role, Time in the server (0–9,999 days), and Allowed content switches (Attachments, Links, Mentions). **Message**: custom `{container}`/`{embed}`/text script editor (up to 2,000 chars) with `{` autocomplete and validation for the 7 confession variables, Use default, and Preview in DM. **Blocked words**: searchable list (`guild_confession_blacklist`) with comma/newline bulk add and Remove all. **Blocked**: blocked members list (`guild_confession_blocks`, ordered by `user_id`), Block by member or confession `#`, and Unblock by member or confession `#`. **Confessions**: searchable paginated history (never exposes `author_id`), Block author, Remove (deletes the Discord message and logs `confession_remove`), and **View author** for the real server owner only (refused for confessions posted while Anonymous was on).
- `/server/:id/tickets` **Tickets** (managers, mapping every `/ticket` command; toggling server-wide claim profiles and editing other members' profiles require Administrator, matching `/ticket profiles`): six tabs. **Settings**: enable/disable switch, Global Staff Role, Transcripts channel (`send_messages` + `attach_files` validated via `adore/api/routes/tickets.py`), Event logs channel (`send_messages` + `embed_links`), panels overview, and Ticket Blacklist (members & roles). **Panels**: up to 15 panels with Behavior (Delete Delay, Max Open, Auto-Pin Controls, Claims Enabled, Support Ticket Limit Bypass), Categories (Default & Overflow), Display (Name, Channel Name Format, Case Padding, Buttons/Dropdown mode swap, Dropdown Placeholder), Messages (Panel, Log + per-panel Log Channel & Role Pings, fallback Auto-Delete, all with DM Preview), and Send/Resend. **Options**: panel switcher, active + standby options (10 per side, 150 active/server) with Move Up/Down, Convert (button ↔ dropdown), Remove, Style & Form, Button UX (Claim, Close, Delete, Keep Open, Reopen with Label, Emoji, Color, Reason Popup), Categories & Naming, Permissions (Member, Support, Trainees with 6 extra channel permissions, Close Behavior, and Trainee Access), and all 10 Messages & Automations (Greeting/Close/Reopen with DM + Send DM, Claim, Move, Close Request, Auto-Close, Auto-Delete, Inactivity with Enable/Do Once/timers, Required Roles, Allowed Mentions Roles, `{` variable autocomplete, and DM Preview). **Forms**: up to 25 forms with Name, Title, Enabled, Filtering Enabled, linked options usage, up to 5 reorderable fields across all 7 types and per-type settings, and interactive modal Preview. **Tickets**: filterable/searchable paginated list (Open/Closed/Deleted/All) with Ticket Detail modal supporting live Claim/Unclaim, Close/Reopen, Close Request, Move, Rename, Delete, Transcript, stored Reasons editing (drops Redis `ticket:channel:<id>`), explicit Allow/Deny access, Trainee grant/revoke overrides, and private Staff Notes (hidden from the ticket's creator). **Staff & Stats**: server totals & staff leaderboard by time window (`all`, `today`, `24h`, `7d`, `14d`, `30d`, custom duration) and Claim Profiles (`/ticket profile` & `/ticket profiles`).
- `/server/:id/birthdays` **Birthdays** (everyone in the server can view **Upcoming** birthdays and set/remove their own birthday; **Settings**, **Message** and **History** require Manage Server, matching `/birthday`): backed by `adore/api/routes/birthdays.py` (including `settings_birthday` audit log emission). **Settings** (managers): enable/disable switch (requires an announcement channel; clearing the channel also disables celebrations), proactive bot permission warnings, Announcement channel (shows `Send Messages` / `Embed Links` status), 24-hour Birthday role (shows role assignability: `Manage Roles`, hierarchy, non-managed and dangerous permissions), Active birthday roles table (`birthday_role_grants`) with early **Remove** revoke, and Your birthday card (set/update/remove your own birthday in `users.birthday`, drop Redis `user:<id>`, and display your active timezone). **Message** (managers): custom `{container}`/`{embed}`/text script editor (up to 2,000 chars) with `{` autocomplete, clickable variable reference cards with live values, `--mention` flag normalization, inline live preview, Allow pings toggle (locked on when using default), Use default, Preview in DM, and Test in channel. **Upcoming** (all server members): searchable, month-filterable list of server birthdays with UTC/timezone-aware countdowns and active role badge (plus Your birthday card at the top for non-managers). **History** (managers): searchable recent server celebrations from `birthday_guild_log`.
- `/server/:id/levels` **Levels** (Administrator, like `/levels menu` and all admin `/levels` commands): four tabs backed by `adore/api/routes/levels.py` so `event_cache`, Redis leaderboards and role checks stay in sync. **Settings**: enable/disable switch, XP rate (`1x`–`10x`), Stack level roles, custom Leaderboard name, plus Maintenance actions (**Sync level roles**, **Clean up absent members**, **Reset all XP**). **Message**: delivery mode (`Same channel`, `Specific channel`, `By DM`, `Off`), channel picker, custom `{container}`/`{embed}`/text script editor with `{` autocomplete for level variables (`{level}`, `{xp}`, `{level.new_rank}`, `{level.user_xp}`) and standard variables, Use default, and Preview in DM. **Roles**: up to 25 level roles (levels `1`–`100`) enforcing hierarchy, non-managed and dangerous-permission checks, plus Sync roles. **Leaderboard**: searchable leaderboard with custom title, level progress bars, absent badges, and Set level (`0`–`100`) / Set XP (`0+`) modal that awards/updates level roles immediately.
- The other sidebar entries are greyed out until they are built (`BUILT` in
  `Server.vue`). Each will mirror its bot panel in `adore/commands/security/overview.py`.

## Who sees what

Checked on the server for every request (never trust the page):

| Who | Gets |
| --- | --- |
| Owner, Administrator or Manage Server (`canManage`) | everything: Overview, Activity, Server settings, saving settings, logs |
| Anyone else in the server | its name, picture and counts, Birthdays (upcoming list and setting their own birthday), and the Activity / Player pages if server settings let them in |

`activity_visibility` (default `everyone`): `everyone` | `member` (joined 7+ days ago, read from the member
object with the bot token) | `moderator` (Kick, Ban, Manage Messages or Timeout Members, or manage rights) |
`owner` (the owner, or bloob's fake owner `guilds.fakeowner`). Each level lets in everyone above it.

The settings rule copies the bot: its Server panel asks for Manage Server. bloob's own extra rules (fake
permissions, command restrictions) are **not** applied to the website's own permission checks.

## API (all JSON, all need the session cookie)

| Route | What |
| --- | --- |
| `GET /api/me` | the logged-in user |
| `GET /api/guilds` | the server list |
| `GET /api/guilds/:id` | one server; `manage` and `activity` say what the visitor may see |
| `PUT /api/guilds/:id/settings` | any of `{ activityVisibility, appealsEnabled }` (managers), `boosterBaseRole` (Administrator), `fakeOwner` (owner) |
| `POST /api/guilds/:id/setup/jail\|mute` | the bot's /setup or /setupmute; Administrator |
| `GET /api/guilds/:id/activity?days=7\|30\|90[&member=<id>]` | the server's activity, or one member's |
| `GET /api/guilds/:id/log?days=[&action=]` | moderation and command logs (`action` narrows the latest cases to one kind; `/confess` hidden when anonymous); managers only |
| `GET /api/guilds/:id/birthdays` | members of the server who set a birthday (with their IANA timezone if set) plus the caller's own `myBirthday` and `myTimezone`; any server member |
| `GET /api/guilds/:id/birthdays/config` | birthday config, bot permission/role metadata, active 24h role grants, recent celebrations (`birthday_guild_log`), celebration count, logged-in user's birthday & timezone, channels and roles; managers only |
| `PUT /api/guilds/:id/birthdays/config` | update `enabled` (requires channel), `message` (up to 2,000 chars or null; normalizes `--mention`) or `allowMentions`; emits `settings_birthday` log; managers only |
| `POST /api/guilds/:id/birthdays/channel\|role\|preview\|test` | bot-backed actions: set/clear announcement channel (clearing also disables) or 24h role with permission checks, DM a preview, or post a test announcement in the configured channel; managers only |
| `DELETE /api/guilds/:id/birthdays/grants/:grantId` | revoke an active 24h birthday role grant early via the bot; managers only |
| `PUT /api/guilds/:id/birthdays/me` | `{ month, day }` or `{ remove: true }`; sets or clears the logged-in user's own birthday (`users.birthday`, drops Redis `user:<id>`); any server member |
| `GET /api/guilds/:id/moderation` | detailed searchable, filterable, paginated moderation cases + active sanctions summary; managers only |
| `GET /api/guilds/:id/members` | member directory with 30d activity, punishment counts, mod counts and active sanctions; managers only |
| `GET /api/guilds/:id/members/:memberId` | full member profile (activity, punishment history, active sanctions, mod history, mod notes, commands, roles, birthday); managers only |
| `GET /api/guilds/:id/filter` | the filters, words, exempt roles and members, points, Name Filter, channels and roles; managers only |
| `PUT /api/guilds/:id/filter` | one change: `{ filter, enabled?, limit?, punishment?, duration?, off? }`, `{ word \| link \| pattern: { add \| remove } }`, `{ resetWords }`, `{ exemptRole \| exemptMember: { add \| remove } }`, `{ names }`, `{ strikes: { enabled?, max?, expire? } }`, `{ level: { at, action, duration? } }`, `{ removeLevel }`, `{ clearPoints }` |
| `POST /api/guilds/:id/filter/cleanup` | `/filter names cleanup`; `{ renamed, skipped }` |
| `GET /api/guilds/:id/security` | antinuke modules, antiraid rules, honeypot channels, whitelist and admins; owner, fake owner or security admin |
| `PUT /api/guilds/:id/security` | one change: `{ enabled }`, `{ module, config }`, `{ rule, config }`, `{ honeypot: { add \| set \| remove, punishment } }` (Administrator), `{ whitelist: { add \| remove } }` or `{ admins: { add \| remove } }` (admins: owner or fake owner) |
| `GET /api/guilds/:id/security/log?system=antinuke\|antiraid&before=<id>` | antinuke and antiraid punishments, 50 at a time |
| `GET /api/guilds/:id/access` | fake permissions, restrictions, disabled commands and modules, roles, text channels and the bot's command list; Administrator, owner or fake owner |
| `PUT /api/guilds/:id/access` | one row's whole new state: `{ fake: { role, perms } }` (owner), `{ restrict: { command, roles } }` or `{ disable: { kind: 'command' \| 'module', name, everywhere, channels, roles } }` (Administrator); empty removes it |
| `GET /api/guilds/:id/confessions` | confession config, stats, blocked words, blocked members, channels, report channels, roles and `isOwner`; managers only |
| `PUT /api/guilds/:id/confessions` | update config settings (`enabled`, `anonymous`, `cooldownMinutes`, `requiredRoleId`, `minMemberDays`, `allowAttachments`, `allowLinks`, `allowMentions`, `message`), manage blocked words (`words.add`, `word.remove`, `resetWords`), or `unblock` by `userId` or confession `number`; managers only |
| `POST /api/guilds/:id/confessions/channel\|reports\|resend\|preview\|block\|remove` | bot-backed actions: set/clear confession or reports channel, resend the Confess button, DM a message preview, block by member or confession `#`, or delete a confession message; managers only |
| `GET /api/guilds/:id/confessions/list?q=&before=` | searchable paginated confessions list (50 per page, never returns `author_id`); managers only |
| `GET /api/guilds/:id/confessions/:number/author` | look up a confession's author; real server owner only, refused if posted while Anonymous was on |
| `GET /api/guilds/:id/tickets` | ticket config, stats, panels, options, forms + fields, blacklist, channels, categories, roles and defaults; managers only |
| `PUT /api/guilds/:id/tickets/config` | update `enabled`, `staffRoleId`, or `profilesEnabled` (Administrator only) |
| `POST /api/guilds/:id/tickets/config/channel` | set/clear `transcript` or `logs` channel (setting validates bot channel perms via `adore/api/routes/tickets.py`) |
| `PUT /api/guilds/:id/tickets/blacklist` | `{ add \| remove: { targetId, targetType: 'user' \| 'role' } }` |
| `POST/PUT/DELETE /api/guilds/:id/tickets/panels[/:panelId]` | create/update/delete ticket panels (mode change swaps active/standby options) |
| `POST /api/guilds/:id/tickets/panels/:panelId/send` | send/resend panel message to a channel via the bot |
| `POST/PUT/DELETE /api/guilds/:id/tickets/(panels/:panelId/options\|options/:optionId)` | create/update/delete options (Style, Form, Button UX, Categories, Naming, Permissions, Messages & Timers) |
| `POST /api/guilds/:id/tickets/options/:optionId/convert\|move` | convert option between button/dropdown modes, or reorder position up/down |
| `POST/PUT/DELETE /api/guilds/:id/tickets/forms[/:formId][/fields[/:fieldId[/move]]]` | create/update/delete/reorder forms and their fields + type-specific JSONB settings |
| `POST /api/guilds/:id/tickets/preview` | DM a rendered preview of any panel/option/profile ticket message script via the bot |
| `GET /api/guilds/:id/tickets/list` | searchable, filterable, paginated ticket list (`status`, `panelId`, `creatorId`, `q`, `before`) |
| `GET /api/guilds/:id/tickets/item/:ticketId` | full ticket detail (form snapshot, transcript, reasons, access, trainee overrides, staff notes) |
| `PUT /api/guilds/:id/tickets/item/:ticketId/reason` | update stored `claim\|close\|reopen\|delete\|move` reason (drops Redis `ticket:channel:<id>`) |
| `POST /api/guilds/:id/tickets/item/:ticketId/action\|access\|trainee\|notes` | bot-backed live ticket lifecycle actions, allow/deny, trainee grant/revoke, and note add/remove |
| `GET /api/guilds/:id/tickets/stats?window=&memberId=` | server totals and staff leaderboard for a time window |
| `GET/PUT /api/guilds/:id/tickets/profiles[/:userId]` | list and edit claim profiles (self for managers; any member for Administrators) |
| `GET /api/guilds/:id/levels` | leveling config, level roles, stats (`ranked`, `absent`), channels, roles (`assignable`) and `canManageRoles`; Administrator only |
| `GET /api/guilds/:id/levels/leaderboard?q=&limit=` | searchable server leaderboard with level, progress and in-server status; Administrator only |
| `PUT /api/guilds/:id/levels` | update `enabled`, `multiplier` (1–10), `stackRoles`, `leaderboardTitle`, `messageMode`, `channelId` or `message`; Administrator only |
| `POST /api/guilds/:id/levels/preview\|roles\|sync\|member\|cleanup\|reset` | DM level-up preview, add/remove level roles, sync roles, set member level/XP, prune absent members, or reset all XP; Administrator only |
| `GET /api/guilds/:id/appeals?status=pending\|approved\|denied` | the appeal link, counts and appeals; managers only |
| `PUT /api/guilds/:id/appeals/page` | `{ slug }`; the owner only, once |
| `POST /api/guilds/:id/appeals/:appeal` | `{ decision: 'approve' \| 'deny' }`; managers only |
| `GET/PUT /api/guilds/:id/appeals/settings` | `{ enabled, review, log, channels, forms, kinds }`; PUT any of `{ enabled, review, log }` or `{ form: { kind, questions \| null } }`; managers only |
| `GET /api/guilds/:id/music` | the player through the bot (`control` is `true` or why you can't); Player access |
| `GET /api/guilds/:id/music/settings` | the music settings, roles and voice channels; managers only |
| `POST /api/guilds/:id/music` | `{ action: play\|pause\|resume\|skip\|back\|seek\|repeat\|shuffle\|volume\|remove\|move\|skipto\|clear\|leave, ... }` (Player access) or `settings` / `stay` (managers); the bot answers 409 with the reason when it says no |
| `GET /api/guilds/:id/music/search?q=` | songs to pick from |
| `GET /api/guilds/:id/music/history` | the last 100 songs played |
| `GET /api/music/lyrics?title=&artist=&duration=` | `{ synced: [{ at, text }] \| null, plain }` from LRCLIB, kept in memory |
| `GET /activity/config` | `{ clientId }` for the Activity page (production HTML also injects a `<meta name="discord-client-id">` tag) |
| `POST /activity/token` | `{ code, code_verifier }` → exchanges the Embedded App SDK OAuth code for `{ token, access_token, user }` (12 h sealed Bearer token) |
| `GET /activity/img?u=<url>` | server-side image proxy for the Activity; https only on `c.saavncdn.com`, `i.scdn.co`, `i1–i4.sndcdn.com`, `cdn.discordapp.com`, max 5 MB, no off-allowlist redirects |
| `GET/POST /api/appeal/:slug` | the public appeal page; uses the `bloob_appeal` cookie, not the dashboard session |
| `GET /api/invite` | redirects to bloob's invite with no server picked (the "Add server" card); no login needed |

The cookie is `SameSite=Lax`, so other sites can't send it with a `PUT`.

## Where the numbers come from

All tables are the bot's (`adore/database/scheme.sql`); the dashboard only reads them, except `guilds.activity_visibility`, the appeal tables (`guild_appeal_pages`,
`guild_appeals`), and what approving an appeal lifts.

| Shown | Table(s) | Notes |
| --- | --- | --- |
| messages, voice, joins, reactions per day | `daily_message_activity`, `daily_voice_activity`, `daily_join_activity`, `daily_reaction_activity` | tracking began 2026-11-27, so early days are empty |
| per member per day | `daily_user_message_activity`, `daily_user_voice_activity`, `daily_user_reaction_activity` | top lists, unique members, a member's page |
| per channel | `user_message_activity`, `user_voice_activity` | running totals only: counted since tracking began, over channels used in the period |
| invites | `member_invites` | who joined with which code; the vanity link has no inviter |
| emojis | `guild_reaction_usage` | running totals |
| moderation log | `guild_cases` | |
| antinuke / antiraid log | `guild_security_log` | written by `adore/events/antinuke.py` and `events/memberjoin.py` when they punish someone (`done` is false when Discord refused); started 2026-12-08 |
| command log | `guild_command_log` | written by `adore/events/commandstats.py` (buffered, flushed every minute, rows over 90 days deleted hourly); hybrid commands are logged once |
| names and pictures | Discord: `/guilds/:id/members/:user` (nickname, server avatar), `/guilds/:id/channels` + `/threads/active` | cached 10 minutes; at most 5 lookups at a time. Channels Discord no longer lists (deleted, VoiceMaster's temporary ones, old threads) are merged into one row |
| your servers | `/users/@me/guilds` with your token; bloob's servers with the bot token | cached 1 minute (Discord rate-limits this hard) |

Leaves and member count over time are **not** tracked, so they can't be shown.

## Look and behaviour rules

- Colours are tokens at the top of `styles.css` (`--page`, `--surface`, `--fill`, `--ink`, ...). Keep it dark and
  monochrome; green/red only for changes and status dots. Charts are white at low opacity; donut slices are greys.
- Every save, notice and error goes through `toast` (bottom-right stack, newest in front, the older ones peek out
  above it; hovering fans them out and holds the timers). Don't add inline "Saved" text or alerts.
- Phones (≤900px): the sidebar becomes a drawer, tables drop the Change column, every other date label hides.
- Names are Discord **usernames** everywhere (never display names or nicknames), like the bot.
- Icons: only Remix Icon fill/line paths (`Icon.vue`). Add new ones from the `remixicon` npm package's SVGs.

## Running it

Environment (from the repo's `.env`; production lists them in `docker-compose.yml`):
`POSTGRES_*` (+ `POSTGRES_HOST`), `BLOOB_TOKEN`, `STATUS_DISCORD_CLIENT_ID`, `DASHBOARD_SESSION_KEY` (64 hex),
`DASHBOARD_URL` (the public address; Discord sends people back to `<it>/auth/callback`), `ACTIVITY_HOST` (default `activity.bloob.lol`), `DASHBOARD_HOST` /
`DASHBOARD_API_PORT` (production: `0.0.0.0` / `3001`).

Every `DASHBOARD_URL` must be listed in bloob's app under **Developer Portal > OAuth2 > Redirects**
(`https://dash.bloob.lol/auth/callback` and your dev one). Discord's API can't add them.

- Checks: `npm run typecheck` and `npm run build` (run them in `node:22-alpine`: `node_modules` holds musl/arm64
  binaries).
- Deploy: push to `main`. bloob's server rebuilds `dashboard` when anything under `dashboard/` changes, once CI passes.
- New database columns go in `bot/adore/database/scheme.sql` (+ `schema.dbml`); the bot's auto-sync adds them when it
  restarts.

## Ideas not built yet

- Feature pages mirroring the bot's panels (Confessions, Birthdays, Levels, Tickets,
  VoiceMaster, Music, Server Logs), with the same permission each panel asks for.
- Editing the Server rows (fake owner, roles) instead of only showing them.
- A heatmap of messages by weekday and hour (needs an hourly table), and leaves / member count over time (needs a
  daily member-count snapshot).
- CSV export of any table; a filter by channel or member on the command log.
