# Slash command status

Last updated 2026-11-25. Naming follows bleed.bot's slash list (read from the data file its `/commands`
page loads: about 1,000 commands under **93** top-level names).

## How bleed decides top level vs grouped

| Rule | Bleed examples | What it means for us |
|---|---|---|
| Things people type many times a day are single words | `/ban` `/kick` `/play` `/skip` `/fm` `/avatar` `/userinfo` `/translate` `/confess` `/help` `/ping` | Keep these short. Never hide them in a group. |
| A feature with settings gets its own noun, with the same verbs underneath | `/starboard set\|emoji\|threshold\|lock\|unlock\|reset\|clear\|config`, `/levels add\|remove\|list\|sync\|config` | One top-level slot per feature. Verbs: `add` `remove` `list` `view` `set` `clear` `reset` `lock` `unlock`. |
| Moderation actions on a member are noun groups when there is more than "do it" | `/timeout add\|remove\|list`, `/mute add\|remove\|list\|setup`, `/jail add\|remove\|list`, `/warn add\|list`, `/unban user\|all` | Already done this way. |
| Rare or one-off tools go into a few catch-all buckets | `/utility` `/lookup` `/search` `/media` `/automation` `/game` `/access` `/settings` `/config` | Use `/utility` `/lookup` `/search` `/media` `/game` `/access` `/settings` for leftovers. |
| Each feature's settings screen is `/<feature> config` | `/antinuke config`, `/starboard config`, `/confessions config`, `/logs menu`, `/voicemaster menu` | **We use `/<feature> menu`** whenever bleed uses `config` or `menu`. |
| Permissions are named per command, and only the one that action needs | `ban` → Ban Members, `purge` → Manage Messages, `emoji add` → Manage Expressions | Every command now declares its own `bot=` permission (see below). |

## How bleed's config panels behave (tried live, 2026-11-25)

Tried `/antinuke config`, `/antiraid config` and `/confessions config` on a test server.

- **One panel per feature, no feature switcher.** Heading with the feature's icon, an on/off toggle on the right when the feature has one.
- **Rows:** `**Label**: value` with a short grey line under it when useful ("The server owner can see who posted", "Needs 1 role"). Separators group related rows.
- **Three kinds of row button:**
  - ✏️ edits. Simple values open a **pop-up form** (modal): each field has a label and a one-line hint ("How many it takes to trip it, from 1 to 100"), using dropdowns for choices, number boxes for numbers, and checkboxes with a description per option.
  - ✏️ on a channel or member list sends a **private card** (title, one line of explanation, a picker already filled with the current value). Clear it with the ×; for lists, changing the selection is the whole edit, no separate add/remove.
  - **View** sends a private numbered list (whitelist, admins, honeypot). No editing there.
- **Many sub-modules (antinuke: 7):** one "Modules" line of small on/off icons with names, then a single **"Edit a module"** dropdown whose options show their state as the description ("On • Strip Staff at 3"). Picking one opens its form: Status, Punishment, Threshold, plus a "Command Detection" checkbox.
- **Few sub-modules (antiraid: 3):** one row each, with the on/off icon in front of the name and the settings summarized under it ("Under 1 day old • New members only").
- **Rule for bloob:** copy how these work (row buttons, pop-up forms, pre-filled pickers, View cards, the Edit-a-module menu), not bleed's own settings. Panels only show settings bloob already has, and no empty placeholder boxes.
- **Old panels stop responding** after a while; clicking does nothing.

## Done

### `/<feature> menu` settings panels (bleed's `config` / `menu`)
- Each feature's `menu` subcommand opens a Components v2 panel in the user's layout: `### <icon> Title` with an emoji-only grey on/off toggle, a separator, one row per setting with a pencil button, then a separator and an optional menu (Birthdays: "Preview a message"). `/overview <feature>` opens the same panels; a bare `/overview` shows the read-only Server summary (owner, fake owner, jail/mute/booster base roles) with an "Open a feature" menu. Errors show as warn embeds. On/off uses bloob's own enabled/disabled emojis.
- Each ✏️ only asks for what that setting needs: a channel picker, a member picker, or a one-field form. The panel redraws after every change. Only the person who opened it can click it; it times out after 5 minutes.
- Each panel sets who can open it (`Panel.permission`), checked the same way as commands (fake owner and fake permissions count). Nothing extra is needed from the bot.
- Panels done:
  - **Birthdays** (`/birthday menu`, Manage Server): toggle (refuses to turn on without a channel); **Channel** (channel card, needs Send Messages there), **Role** (role card, must be below the bot's top role), **Message** ("Default"/"Custom"; pop-up form with the text and a Ping Yes/No). No info lines under the rows. "Preview a message" shows the message to you privately with your name filled in. 17 components. bleed's "Celebrating" row was left out: bloob has no such setting.
  - **Confessions** (`/confession menu`, Manage Server; the user's layout, 2026-11-28): on/off toggle; **Channel**, **Reports**, **Message** (script with `{confession.number}` `{confession.text}` `{confession.date}` `{guild.name}` `{guild.id}` `{guild.count}` `{guild.icon}`; a button labelled Report reports the confession) and **Anonymous** (toggle; note says whether the owner can see who posted); then **Cooldown** (0-1440 minutes), **Who Can Post** (required role + days in the server), **Allowed** (checkboxes: Attachments, Links and Invites, Mentions), **Blocked Words**, **Blocked**. Every ✏️ opens a pop-up form (pickers start filled in). "Preview a message" shows a sample confession privately. Color was removed. 36 components.
  - **Antinuke** (reworked to bleed's layout): on/off toggle; a "Modules" line with an on/off icon per module; one **Edit a module** menu (each option shows "On · Strip Staff at 3" / "Off") that opens a pop-up form with Status, Punishment and Threshold (1–10; Vanity has no threshold); **Whitelist** and **Admins** rows with **View**. View opens a private numbered list with a member picker already filled in; changing the selection is the edit. Only the owner/fake owner gets the picker for Admins. Open to the server owner, fake owner and security admins. 14 components (was 38).
  - **Antiraid** (reworked to bleed's layout): one row each for **New Accounts**, **Default Avatars** and **Bots**, with the on/off icon in front and the rule and punishment underneath ("Under 7 days old · Kick"). ✏️ opens a pop-up form: Status, Punishment (Kick/Ban), and for New Accounts an **Account Age In Days** box (1–9999; uses the existing `antiraid_join_threshold` setting, which had no command before). Then **Honeypot** (View: private list of channels, punishment and how many it caught; changed with the `honeypot` commands) and **Whitelist** (View, no bots). No Admins row, like bleed; admins are on the antinuke panel. Same access as antinuke. 19 components.
  - **VoiceMaster** (`/voicemaster menu`, Administrator; the user's own layout): no header toggle (setup/reset turn it on and off); a `-#` line with the Join to Create and Interface channels (or "Not set up yet"); **Join Role** and **Lock Role** (role cards; Lock Role clears back to @everyone); **Name** (form, `{user}` / `{user.display_name}` template), **Region** (form with a region dropdown), **Bitrate** (form, 8 to the server's limit); **Interface Panel** with a toggle instead of a pencil (whether new channels get the interface in their chat). A **Resend Interface** button sits under the panel, outside its box (`Panel.outside_items`). These six settings were added to `guild_voicemaster` on 2026-11-27 because the user asked for them; category rows and bleed's "Random Room" were left out on purpose. 26 components.
  - **Calls** (`/call menu`, a personal panel: works in DMs, no permission to open): **Caller ID** (read-only), **Username** (form, 4-12 letters/numbers, can be changed now), **User Calls** toggle; for members with Manage Channels in a server also **Server Calls** toggle and **Phone Channel** (channel card, clearing it turns server calls off); **Blocked** opens a form with the blocked caller ids one per line (delete a line to unblock, add one to block). Replaced `call user-enable/user-disable/server-enable/server-disable/channel/id/username/block/unblock/blocks` on 2026-11-27. `/call` is now `user`, `end`, `server`, `menu`, `report`, and since 2026-11-28 shows in the bot's DMs too (user calls run there; `/call server` answers that it needs a server); developer `caller` commands unchanged. Random `/call user` matches people active (message or command) in the last 15 minutes, because the bot runs without the presences intent. 22 components. The ring (2026-12-04) shows the caller's Caller ID (in a server, that of whoever ran `/call server`) with **Accept**, **Reject** and **Disable** (turns off the clicker's User Calls in DMs, or Server Calls in a server, which needs Manage Channels); an unanswered server ring is deleted instead of saying it timed out.
  - **Presence** (`/presence edit`, 2026-11-30, personal and private: your bloob.lol status). The on/off toggle, an **activity type** menu (Playing, Listening to, Watching, Competing in), then **Activity content** (form: title (line 1), line 2, line 3, the same for every type), **Activity thumbnail** / **Activity sub thumbnail** (form with a file upload and a link; the sub thumbnail also has hover text. The big picture's hover text is always "rpc powered by bloob.lol", set by the status site (`hoverText` in `tools/status/shared/activity.ts`); Listening / Competing get none, because Discord prints it there as a visible line), **Activity buttons** (two texts and links), then a picture of the live preset as Discord shows it (drawn by the status site, `tools/status/server/src/card.ts`) and a footer pointing to bloob.lol for everything else (timer, device, presets, rotation). 23 components. Code: `adore/commands/utility/presence.py` (`PresencePanel`, `PresenceView` adds the picture as an attachment and redraws it).
  - **Levels** (`/levels menu`, Administrator; 2026-12-03, from bleed's `/levels config` screenshot in its docs): on/off toggle; **Level Up Messages** (Same Channel, a channel, By DM or Off, with Default/Custom message under it; pop-up form with Send To, Channel and Message), **XP Rate** (form, 1x to 10x); **Level Roles** (View: bleed-style list, 10 a page, with Add (role + level form) and Remove; `/levels roles` shows the same list, with Add/Remove only for admins), **Stack Roles** (toggle), **Leaderboard Name** (form, empty = default). "Preview a message" shows you the level up message for your next level. bleed's "No XP" row was left out: bloob has no such setting. 24 components.
  - **Tickets** (`/ticket menu`, Manage Server; 2026-12-03, part 1 of `notes/TICKETS_PLAN.md`): no toggle; a `-#` line with open / closed / total; **Staff Role** (role card), **Transcripts** and **Logs** (channel cards, check the bot can post there), **Blacklist** (View: private numbered list with a member-and-role picker already filled in, changing the selection is the edit; `/ticket blacklist` with no target opens the same card); one row per ticket panel (Buttons/Dropdown, its option count and where it's posted) whose ✏️ opens bleed's panel screen for it privately; then **Panels**, **Options** and **Forms** buttons that open bleed's `/tickets panels | options | forms` screens privately. 31 components with 3 panels.
- `birthday menu`, `confession menu`, `antinuke menu`, `antiraid menu`, `voicemaster menu`, `call menu`, `levels menu`, `logs menu`, `music menu`, `filter menu`, `filter names menu` and `ticket menu` open these panels.
- Code: `adore/commands/security/overview.py`. Add a feature with a `Panel` subclass, list it in `PANELS`, and call `open_panel(ctx, Panel)` from its `menu` subcommand.
- Fixed: `security_admin` commands (all of antinuke/antiraid, their panels) refused the server owner and fake owner. They now pass.

### `/presence` (2026-11-30)
- `/presence status enable|disable`, `/presence rotation enable|disable|interval [minutes]` (no minutes on slash: a form with the choices), `/presence edit` (the panel above), `/presence presets` (menu of the first 10 presets with a picture of the one picked and a green **Activate** button; public on bloob presence, private on bloob) and `/presence doctor` (sends the status again, waits for Discord, then lists every check from `tools/status/shared/diagnose.ts` with what to do, and the servers where Discord shows or hides it). All `permission="none"`, `bot="none"`, in servers, DMs and as a user app. People who never logged in to bloob.lol are told to set it up there.
- `/presence share [preset]` posts a share code (with a picture and a bloob.lol/p/ link) for your live or chosen preset; `/presence import (code)` adds it to your presets and makes it live. `/presence doctor` is always private. `/presence fix` (2026-11-30) shows pictures of the three Discord settings (Content & Social) in a media gallery; the pictures are `v2/public/fix/*.png`, drawn from `v2/public/fix/draw.html` (redraw with `render.mjs`), and bloob.lol's Activity check shows them too. Slash only (`presence` is in `SLASH_ONLY`).
- Only on the **bloob presence** bot (`adore/presence_bot.py`), as a user app (DMs, group chats, any server). The main bot skips this cog since 2026-11-30.
- It works through the status site's private door for the bot (`/internal/v2/<user id>`, `STATUS_INTERNAL_URL` + `STATUS_INTERNAL_KEY`, `adore/services/status_site.py`), so the rules are the site's.

### `/wrap` (2026-12-04, everyone)
- Your year in this server as up to 10 Spotify Wrapped-style story slides (1080x1920) in one Components V2 card with a media gallery: messages, home channel, voice, level, "off the record" (mod actions, cases against you, giveaways, old names, favourite roleplay move, days here), the server's totals, top chatters and voice, the server's mood (reactions, top commands), and a summary card with a "type". A slide is skipped when you have nothing for it.
- Dated stats count from January 1st of this year (data starts 2026-11-27); channels, level and roleplay are all-time. Charts show a bar a day up to two weeks, then a bar a week, then a bar a month.
- Code: `adore/commands/fun/wrap.py` (query and card), `adore/services/wrap_slides.py` + `wrap.css` (the slides' HTML). The status site draws them (`/internal/wrap` in `tools/status/server/src/internal.ts`, `htmlImage` in `og.ts`).

### Bot permissions are explicit on every command
- All 795 command decorators now say which bot permission they need (`bot="..."`). 321 were added in this pass; most are `bot="none"` because they only reply.
- The only two without one are pure app commands (`/confess`, `/fm`) that never run the permission check.
- Slash commands no longer ask the bot for **Send Messages** / **Embed Links**: replies go through the interaction, which needs neither. A command that posts somewhere else declares it (for example `giveaways start` declares Send Messages + Embed Links).
- Full list of commands that need something is in the appendix.

### Already slash (from earlier work)
| Area | Commands |
|---|---|
| customize | `/customize avatar\|banner\|bio\|name\|color` |
| information | `/help` `/ask` `/afk` `/ping` `/uptime` `/userinfo` `/avatar` `/banner` `/serveravatar` `/serverbanner` `/joined` `/names view\|clear` `/birthday …` `/timezone …` `/serverinfo` `/roleinfo` `/membercount` `/server icon\|banner\|splash\|names\|clearnames\|permissions\|invites …` |
| moderation | `/ban` `/softban` `/hardban` `/hardbans` `/kick` `/purge chat\|bots` `/stfu` `/unstfu` `/modstats` `/modhistory` `/invoke message\|dm` `/rename` `/forcenickname` `/unban user\|all\|cancel` `/timeout add\|remove\|list` `/mute add\|remove\|list\|image add\|remove\|list\|reaction add\|remove\|list` `/jail add\|remove\|list` `/warn add\|list\|clear` `/case list\|view\|remove\|removeall\|reason\|recentbans\|notes menu\|add\|remove\|proof menu\|add\|remove` `/lockdown channel\|unlock\|all\|unlockall\|role\|clear\|ignore add\|remove\|list` `/forcenickname set\|remove\|list` `/drag` `/channel hide\|unhide\|topic\|slowmode\|naughty\|nuke\|pin\|unpin\|info` (plus `/role stripstaff`) |
| economy | `/balance` `/daily` `/coinflip` `/slots` `/dice` `/blackjack` `/mines` `/economy …` `/work …` `/business …` (`/business claim` collects revenue; businesses and the Business License are bought only through `/store`; `/business buy` and `/business license` were removed) `/store …` |
| fun | `/roleplay action\|emotion` `/game truth\|dare\|nhie\|paranoia\|wyr` `/marry` `/divorce` `/partner` `/edaters` `/family adopt\|disown\|runaway\|abandon\|relationship\|parent\|children\|siblings\|tree` |
| server | `/greet welcome\|leave\|boost …` `/role …\|stripstaff` |
| utility | `/steal` `/snipe message\|edit\|reaction\|clear` `/embed create\|copy` |
| context menus | Create Quote, Transcribe, Identify Song, Translate, OCR, Convert MP4 to GIF, Convert Image to GIF, Steal, Copy Embed (private reply, works as a user app too) |
| dashboard | `/dashboard` (2026-12-18): opens bloob's Activity with the whole dashboard instead of the player. It leaves a 2-minute Redis note `activity:dashboard:<guild>:<user>` that the Activity takes through `/activity/mode`; without it (`/play`, Open player, App Launcher) the Activity is the player. Discord pictures go through the `/cdn` → `cdn.discordapp.com` URL mapping |
| activity entry point | Launch (`PRIMARY_ENTRY_POINT`, type 4, created by Discord when Activities are enabled; preserved across global syncs by `sync_global` in `adore/events/ready.py` and counted in `tests/test_slash_budget.py`) |

### Small renames still needed in the done set (frees 6 slots)
| Now | Change to | Why (bleed) |
|---|---|---|
| `/lock` `/unlock` | `/lockdown channel\|unlock\|all\|unlockall\|role\|clear\|ignore …` (done 2026-12-03; lock role and ignored channels in `guilds.lockdown_role` / `lockdown_ignore`) | bleed groups them under `lockdown` |
| `/coinflip` `/slots` `/dice` `/blackjack` `/mines` | `/gamble coinflip\|slots\|dice\|blackjack\|mines` | 5 slots for one feature |
| `/uptime` | show uptime in `/ping` | bleed only has `/ping` |
| `/joined` | a field in `/userinfo` | tiny |

### Removed (2026-11-25)
- **NSFW:** the 9 NSFW roleplay commands, the R rating on truth/dare/nhie/paranoia/wyr, and `settings safety` (the NSFW bypass). Old NSFW counts are hidden from `rpstats`. `/channel naughty` (marks a channel age-restricted) stays.
- **Fishing:** `/fish` and all its subcommands, its database model and catalog, its 31 entries in the economy AI's knowledge base, its emojis and its tables in `scheme.sql` (existing tables are not dropped).
- **Fun:** akinator, blacktea, cards, quips (joke, roast, yomama, insult, fact, compliment, pickup, advice), text, tts.
- Files moved to `archive/removed-2026-11-25/` (that folder was deleted on 2026-11-27; restore with `git checkout 191c148 -- archive`).

### Store layout
- `/store` is a compact Components v2 card (`#8b8d92`): "Today's store", a separator, one numbered row per item (`1. <name>`) with a grey button showing the item's emoji and formatted price (`40,000`, `50,000`, etc.), and `-# Resets <t:...:R>` at the bottom. Clicking a price opens a private (ephemeral) `ItemDetailView` embed with the item's full details and `buy` / `sell` / `use` buttons. `/store buy` was removed so purchases go through the store browser. Anyone without a Business License still sees it pinned above today's six items. 22–25 components.

### Leaderboard layout (2026-11-27)
- Every ranked list (`/levels leaderboard`, `/server invites leaderboard`, `/voicemaster leaderboard`, `/economy leaderboard`, `/utility topcommand`) uses `embeds.leaderboard(...)`: one Components v2 container with `### <leaderboard emote> <Feature> leaderboard` and ten numbered rows (`` `1` **name** … ``, names escaped), `-# 1/15 (150 entries)` (economy adds `• Your position: #n`), then a separator and snipe's left / right / page / cancel buttons (`embeds.views.PagedCard`). The separator and buttons only show when there's more than one page. A custom `/levels leaderboard name` title still replaces "Level leaderboard". 9 components.

### Security is slash-only (2026-11-25)
`security` is in `SLASH_ONLY`. 4 top-level commands (`/antinuke` `/antiraid` `/access` `/settings`) replace 9
(`antinuke` `antiraid` `security` `disablecommand` `enablecommand` `disablemodule` `enablemodule` `restrictcommand`
`fakepermissions` `settings` were prefix; `/setup` and `/setupmute` were top-level slash). Old names still work in
`/help` and in disable/restrict through `extras["legacy_name"]`.
- **`/antinuke`** `menu`, `whitelist add|remove|list`, `admin add|remove|list` (security admins, server owner
  only; replaces `security admin|admins`, `security.py` deleted), `role` `channel` `kick` `ban` `webhook` `everyone`
  `permissions` `vanity`. Each protection takes `state` (on/off), `limit` (1–10, not on vanity) and `punishment`
  (strip/kick/ban) as options instead of `--limit`/`--punishment`. Options left out keep their current value
  (before, turning one on reset limit and punishment to 3/strip). No options shows the current setting.
- **`/antiraid`** `menu`, `newaccount` `avatar` `botadd` (`state`, `punishment` kick/ban), `whitelist add|remove|list`.
- **`/access`** `command disable|enable|list`, `module disable|enable|list` (leave out the channel for the whole
  server; enable with no channel turns it back on everywhere), `restrict add|remove|list|reset`,
  `fakepermissions add|remove|list|reset` (one permission per call, picked from a list). Command and module options
  autocomplete. `/access` itself can't be disabled or restricted (`PROTECTED_COMMANDS` includes `access`).
- **`/settings`** `fakeowner` `baserole` `jail` (was `/setup`) `mute` (was `/setupmute`).
- Whitelist and admin toggles became separate `add`/`remove` commands.

### Economy balance (2026-11-25)
- **`/business work`:** the 40-minute cooldown now starts when the shift menu opens (it used to start only when a minigame ended, so several menus could be opened and all paid). One open shift per person; each shift pays once. If no minigame is picked before the menu times out, the shift is handed back.
- **`/economy raid`:** takes 5-7% of the vault solo, +1% per extra raider, capped at 10% (was 40-70%). Solo raids get away 35% of the time, +10% per extra raider, capped at 80%; otherwise the alarm trips at a random moment and the crew is fined like a defended raid. Cashing out before the alarm still escapes with what was taken. The lobby shows the success chance. Joiners on raid cooldown can't join. Fixed: when the raid or `/economy rob` timer ran out, the payout was cancelled.
- **Gambling XP:** every coinflip, slots, dice, blackjack or mines bet gives 10 business XP (`XP_GAMBLE`), granted when the bet is placed. A level-up is announced about 3s later, naming anything it unlocks. Helpers live in `commands/fun/economy/_level.py`.
- **Level gates:** `/economy rob` (starting or joining) needs level 5, `/economy raid` (starting or joining) needs level 10, and buying the Business License needs level 10 (`ROB_LEVEL`, `RAID_LEVEL`, `LICENSE_LEVEL`). Licenses people already own are unaffected.
- **Level wage bonus:** +1% shift wage per business level above 1, up to +25% (`MAX_LEVEL_WAGE_BONUS`). The shift menu and `/economy level` show it.
- **`/economy level`:** global business level (one per user, table `user_business_level`). Shifts give 30 XP (15 on partial pay), revenue claims give 10 XP to everyone paid. Level L to L+1 takes 50 + 5 x (L-1)² XP, the same growing shape as `/levels`: at 10 XP a bet, level 2 after 5 bets, 3 after 11, 4 after 18, 5 after 27, 10 after 147. Shown as an image card in the same style as the `/levels` card (`utils/stat_card.py`): username, Level, Exp, Wage Bonus, then **Business** (the tier's emoji icon and "Level 3"; no business name, which can be long) and Earned (Partner Share for partners) when they have a business. Icons come from Discord's emoji CDN and are cached. No rank, since the level is global. Shift replies show XP gained or a level-up line.
- **Level cards** (`/levels` and `/economy level`) show the **username**, not the display name, and both draw a visible EXP bar along the bottom.

### Aliases lost in slash
Slash commands have no aliases, so `business claim` (an alias of `collect`) had disappeared. It's now the real name (`/business claim`). Other aliases that only work as prefix text and have no slash name: `daily` → claim, `economy pick` → beg, `economy transfer` → give/pay, `economy raid` → bankrob/heist, `work shift` → do, `store inventory` → bag.

## Left

**77** top-level slash commands are in use (2026-12-03) (the cap is **99**; Discord's global limit is 100). The full target layout below uses about 95. ✂ = cut (needs message content or duplicate, see `MESSAGE_CONTENT_PLAN.md`).

### Security
| Module | Target |
|---|---|
| honeypot | lives in `server/honeypot.py` (server module): `/antiraid honeypot add\|remove` or its own group (bleed also has `massjoin`, which we don't have) |

### Server
| Module | Target |
|---|---|
| autorole, buttonrole, dropdownrole, reactionrole | `/autorole add\|remove\|list\|reset`, `/autorole buttonrole …`, `/autorole dropdownrole …`, `/autorole reactionrole …` |
| reaction, autoreact (channel part), antiselfreact | `/reaction add\|remove\|list\|clear`, `/reaction messages set\|remove\|list`, `/reaction noselfreact …` |
| backup | `/backup create\|load\|list\|remove` |
| badge | `/badge role add\|remove\|list`, `set` `channel` `sync` `clear` |
| boosterrole, boostlost | done 2026-12-02 (bleed's slash list): `/boosterrole color [name]` (makes the role if there's none; colours come only from Discord's Color Picker form, component 28 from discord-api-docs PR 8780, with a second optional picker when the server has gradients: `pick_role_color` in `utils/role_colors.py`, also the only way `/role color set (role)` picks; `/role color gradient` was removed, 2026-12-18), `create [name]` (bloob's own, back 2026-12-03), `dominant`, `random`, `rename`, `icon (emoji or image link)`, `remove`, `clear base\|icon`, `link (member) (role)`, `menu` (bleed's Booster Roles list, 10 a page, Add = New Booster Role form, Remove unlinks, Filter = Filtered Words list with Add / Back / Remove; was `list`), `filter add\|remove (word)` (up to 100, `guilds.boosterrole_filter`, checked on new names and renames), `share set\|remove (role)\|list`, `request (member)` (asks the booster, who accepts or declines; 10 min cooldown, only spent when the request is sent), plus bloob's own `base`, `premium`, `limit`, `cleanup`. boostlost is `/utility boosters` |
| bumpreminder | `/bumpreminder on\|off\|channel\|message\|autolock\|autoclean\|clear` (fix Disboard detection) |
| filter | done 2026-12-03 (bleed's slash list, all on Discord AutoMod, `services/filter.py`): `/filter word add\|remove\|menu\|reset` (menu = bleed's Filtered Words list with Add / Remove; `word migrate` left out: bloob's words were always in AutoMod), `/filter set (type) (on\|off) [channel] [threshold] [punishment] [duration]` for words, invites, links, spam, massmention, caps (capitals in a row), emoji, spoilers (one AutoMod rule each, named `Bloob … Filter`; a channel only turns a filter off there = the rule's exempt channels), `/filter clear (type) [channel]`, `/filter menu [type]` (Filter panel, also `/overview filter`: status line + "Edit a filter" → that filter's screen with toggle, Threshold, Punishment, Off In), `/filter points member\|clear` (every blocked message = 1 point, `guild_filter_points`; punishment delete/timeout/kick/ban runs on every blocked message, it doesn't escalate), `/filter names menu\|cleanup` (bot renames on join and name change: filtered words → replacement name, leading hoist characters stripped; skips forced nicknames), plus bloob's own `/filter exempt (role or member)` across every filter. Settings in `guilds.filter_config` |
| firstmessage | `/channel firstmessage` |
| giveaways | done 2026-12-03, part 2 (bleed parity, an exception to "don't copy bleed's settings"; plan `notes/GIVEAWAYS_PLAN.md`): `/giveaways start [duration] [prize] [winners] [channel] [preset] [message] [end_message] [emoji] [entry] [win_message]` (preset fills what isn't given; no duration or prize: bleed's New Giveaway form), `end`, `cancel`, `reroll`, `menu`. Menu: Entry default (reaction until changed, `guild_giveaway_settings`), running giveaways (pencil) and ended ones (Reroll form), Start / Presets / End. Giveaway screen: Prize, Winners (+ win message), Ends, Hide Winners, Message (emoji, end message), Look, Hosts, Requirements (min/max level, account age, server stay, required roles), Bypass Roles, Award Roles. Presets (`guild_giveaway_presets`, 10 a server, Add / Back / Remove) have the same rows plus Name, Duration and an Entry choice. Entry by reaction (the bot reacts; `on_raw_reaction_add/remove` record entrants, running reaction giveaways cached in `_reaction_ids`) or button (`<emoji> <count>` + Participants, persistent ids `bloob:giveaway:enter` / `bloob:giveaway:participants`, legacy `cupi:giveaway:enter`). Message / end message are embed or container scripts with `{giveaway.*}` variables; win message is DMed to each winner; winners are announced as `<mentions> won **<prize>**`; award roles are given on end and reroll. Heading emoji `emote.giveaways`. `giveaway` autocompletes by prize, `preset` by name. `list`, `edit …`, `level`, `role` are gone (the menu) |
| greet | `/greet welcome add\|remove\|view\|list`, `/greet goodbye …`, `/greet boost …` |
| guild | `/server set icon\|banner\|splash` |
| levels | done 2026-12-03 (bleed's slash list): `/levels leaderboard view`, `roles` (was `list`: the Level Roles list), `menu` (the Levels panel), `sync`, `cleanup`, `reset`, `setxp`, `setlevel`, plus `/level [member]` (top-level, bleed's `rank`). `enable`, `disable`, `setrate`, `messagemode`, `message`, `channel`, `stackroles`, `leaderboard name`, `add` and `remove` are in the panel now. bleed's `messages` and `removexp` left out: bloob has neither |
| logs | done 2026-12-02 (bleed's `/logs menu`): `/logs menu` (Server Logs panel: any number of log groups, 10 a page, dropped when their channel is deleted, several may share a channel, each a channel or thread with Status, Channel, Name and its events picked one category at a time, plus Add / Remove / Settings; Settings = Ignore Bots, Ignored Roles, Ignored Members and Channels), `/logs add [channel]` (no channel: the New Log Group card), `/logs forum (channel) [events]` (one forum post and group per category, named and described like bleed's; "all" is bleed's seven plus Moderation, added 2026-12-05). Cards copy bleed's wording and its log icons (`emote.log_*`, in the bloob server). 139 events in 20 categories (`services/logs.py`), listeners in `events/logs.py`; features log their own events with `logs.post` / `logs.role_change` (Cases, Filters, Tickets, VoiceMaster, Role Features, Lockdown/Unlockdown/Nuke, added 2026-12-04; bleed's Temp Ban, Hard Ban Removed, Jail cells, Notes Clear, Cases Reset, Points Escalated, Sticky Role, Autoresponder Role, Leaderboard Winner and No Self React are left out because bloob has no such feature); config in `guilds.logs` as `groups` (old `mod/member/message/server` keys are read as groups). Mod log = bleed's case card with Edit Reason / Provide Evidence / User History. `/logs remove` and `/logs list` are gone (the panel's Remove and the list itself). Not done: `/logs message`, `/logs ignore …` (the Settings screen covers ignores). On dash.bloob.lol (2026-12-08): Server Logs page (groups, events, forum posts, ignores) |
| revive | `/revive …` |
| role | `/role add\|remove\|create\|delete\|edit\|color …\|icon\|hoist\|mentionable\|humans …\|bots …\|restore` |
| stats | `/counter add\|set\|remove\|list` |
| stickymessage | `/stickymessage add\|view\|remove\|list` |
| ticket | part 1 done 2026-12-03 (bleed's `/tickets` list, `notes/TICKETS_PLAN.md` has every bleed feature and what's left): `/ticket menu` (Tickets panel), `panels [name]` (with one panel it opens that panel; Back goes to the list), `options` (with one panel it opens that panel's options), `forms [name]`, `resend (channel)` (posts the panel that lives in that channel, or asks which), `blacklist [target]`, `list`, `stats [member]`, `claim` `unclaim` `close` `reopen` `delete` `transcript` `[channel]` (+ `reason`), `reason (action) (reason) [channel] [id]`, `rename (name) [channel]` (ticket variables work; any channel with Manage Channels), `move [channel] [reason]` (menu of options, or a category picker for a normal channel), `allow add\|list`, `deny (target) [channel]`, `trainee grant\|revoke (target) [permissions] [channel]` (`speak`/`claim`/`close`/`all`; grants now count for claim and close), `trainee list`. Removed: `panel …`, `option …`, `form …` (their screens), `logs` and `staff` (overview rows), `transcript #channel` as a setting, `add`/`remove` (`allow add`/`deny`). Panel messages can be `{embed}`, `{container}` or plain text (only `{embed}` worked). Part 2 done 2026-12-03 (every panel and option setting of bleed's except timers: Delete Delay, staff limit bypass, auto-pin, claims on/off, case padding, dropdown placeholder, modes keep their own options and Convert, reason pop-ups for all four buttons, Ticket Permissions, Close Behavior, claim visibility, Greeting/Close/Reopen DMs, Allowed Mentions Roles; `/ticket delete` no longer asks). Part 3 done 2026-12-03: `closerequest [channel] [time] [reason]` replaces `remind` (Close / Keep Open buttons, the creator's reply stops the timer), and the Inactivity, Auto-Close and Auto-Delete timers run (every 30 s from `services/expiry.py` through `ticket/_timers.py`), with Auto-Delete On Auto-Close, the Keep Open button and the panel's Auto-Delete Message. Part 4 done 2026-12-03: bleed's form fields (Key, Required, Description, per-type Settings, `select` fields), Filtering Enabled (AutoMod keyword rules), answer snapshots, `{if}` blocks, `{controls}` placement, `{ticket.duration}`, the panel's Log Message, logs in a thread; open tickets' buttons are now Close, Claim, Rename, Delete. Part 5 done 2026-12-03: `notes [channel] [member] [id]` (private card, Add / Remove, 50 per ticket, never shown to the creator; `{ticket.notes}` variables on the panel's Log Message), `profile` and `profiles` (claim profiles: the claimer's own claim category, rename and message; admins switch them off server-wide and edit anyone's), `stats [window] [member]`, `transcript [channel] [id]` (a gone ticket's saved transcript link), drag-and-drop moves. Part 8 done 2026-12-09: bleed's Thread Mode (an option's tickets open as private threads in a channel of its own; Behavior › Thread Mode, with a missing-permissions check and Fix Permissions). 24 of `/ticket`'s 25 subcommand slots are used |
| voicemaster | `/voicemaster …` (done: menu, setup, panel, reset, moderator, name, limit, status, bitrate, region, nsfw, claim, lock, unlock, hide, unhide, allow, remove, transfer, leaderboard; `cleanup` deleted, the leaderboard hides people who left and shows them again if they rejoin). On dash.bloob.lol (2026-12-08): VoiceMaster page (setup, reset, resend, menu settings, moderators, leaderboard) |
| starboard | `/starboard set\|emoji\|threshold\|color\|selfstar\|ignore …\|lock\|unlock\|reset\|clear` |
| clownboard ✂ | duplicate of starboard |
| autoresponder, buttonresponse, imgonly, prefix, selfprefix ✂ | need message content / prefix only |

### Fun
| Module | Target |
|---|---|
| tictactoe, truthdare | `/game tictactoe\|truth\|dare\|wyr\|nhie\|paranoia` (PG only, the R rating is gone) |
| confession | done: `/confession menu\|block\|unblock\|author` (author: real server owner only, not for confessions posted while Anonymous was on). Members confess with `/confess` or the **Confess** button under the newest confession; **Report** sends a form, and the report card in the Reports channel has Remove / Block Author / Dismiss (Manage Server). |
| phone, 8ball ✂ | need message content / novelty |

### Music, media, social
| Module | Target |
|---|---|
| music | done 2026-11-28 (the standalone bloop bot's player): `/play` `/skip` `/volume` `/disconnect` `/queue view\|empty\|shuffle\|remove\|move\|repeat\|pause\|resume\|fastforward\|rewind` `/music menu` (DJ Role, Volume, Autoplay, Max Bitrate, Everyone Controls: anyone in the voice channel may use every control and the DJ role is ignored) `/music player` (opens the music Activity; `/play`'s reply has an Open player button). `/play user:@someone` (or `/play @someone`) plays the song that member has on Spotify, and autoplay carries on from it. While nothing is queued, the Player lists the next 3 autoplay songs (2026-12-11). With a DJ role set, skipping, volume and queue edits need the role or Manage Server, unless you're alone with the bot. Playing over the current song and clearing the queue (Player, `/queue empty`) need admin, the VoiceMaster owner, a VoiceMaster moderator or the DJ role. When bloob plays elsewhere, a free music worker joins. `/shazam [attachment] [url]` plus the Identify Song menu, and `/lyrics [query]` (empty = the song that's playing) |
| media, transparent, screenshot | `/media caption\|transparent\|screenshot` |
| klipy | `/search gif` |
| lastfm | everything under `/lastfm` (24 of the 25 entries Discord allows), plus `/fm` (the same card as `/lastfm now`), bleed's names, .fmbot's library caching (`_library.py`). Part 1 done 2026-11-30: `account login\|logout\|update\|whois`, `now`, `recent`, `top artists\|albums\|tracks\|tenalbums\|tentracks`, `plays artist\|album\|track\|all\|total`. Part 2 done 2026-11-30: `whoknows artist\|album\|track`, `global whoknows\|whoknowsalbum\|whoknowstrack`, `board crowns\|mostcrowns`, `account update claim_crowns` (crowns: .fmbot rules, 30+ plays, `_crowns.py`). Part 3 done 2026-11-30: `config color\|url\|react\|customreactions`, `mode set\|view\|clear` (layout = text or `{embed}`/`{container}` script with `{track.name}` … through `bot.embedparser`), `hide add\|remove\|menu`, `vote`, `board server\|global` (votes on `now` posts). `custom …` ✂: bleed's custom now playing command is a typed trigger word, which needs message content. Part 4 done 2026-11-30: `collage` `taste` `streak` (.fmbot: plays in a row) `score` `overview` `lyrics` (lrclib) `link` `recommendation` `favorites` `recentfor` `playing` `milestone`. **Complete**: 49 commands, 24 entries under `/lastfm`. |
| github, roblox, valorant, tiktok fyp | `/lookup github\|roblox\|valorant`, `/lookup tiktok` |
| repost ✂ | deleted 2026-11-28 |

### Utility
| Module | Target |
|---|---|
| define, weather, google, image | single words (bleed keeps all of these top level); `/lyrics` is done, see Music |
| crypto | `/crypto price\|chart\|convert\|top` |
| calculate, color/hex, note | `/utility calculate\|color\|note` |
| embeds | `/embed create\|edit\|code\|preview\|list\|delete` |
| emoji, yoink | `/emoji add\|remove\|rename\|stats` |
| sticker | `/sticker add\|remove\|rename\|tag\|cleanup` |
| remind | `/remind add\|list\|remove` |
| suggest | `/suggest create\|approve\|deny\|…` |
| tag | `/tags use\|add\|remove\|edit\|list\|search` |
| urban | `/search urbandictionary` |
| alias, selfalias, poll, spotlight, topcommand, useful ✂ | prefix-only / needs content / novelty |

### Overview panels left
Each feature with settings gets a panel instead of its own `config` command. Order of value:
1. ~~antinuke, antiraid~~ (done)
2. ~~levels~~ (done), starboard, ~~logs~~ (done), greet (welcome / goodbye / boost)
3. bumpreminder, ~~ticket~~ (done, part 1), boosterrole, ~~voicemaster~~, ~~birthday~~ (done)
4. giveaways defaults, suggest, ~~filter~~ (done), badge, revive, stickymessage

Each panel shows only the settings that feature already has.

## Appendix: commands that need a bot permission

Every other command needs nothing (`bot="none"`): it only replies.

| File | Command: permission |
|---|---|
| fun/economy/core.py | blackjack: add reactions, read message history (it's played with 👊 / 🛑 reactions) |
| fun/economy/store.py | item: attach files · use: manage nicknames |
| fun/family.py | tree: attach files |
| fun/marry.py | partner: attach files |
| fun/wrap.py | wrap: attach files |
| information/profile/birthday.py | role: manage roles |
| music/music.py | play: connect, speak, send messages (the now-playing card) · Max Bitrate (panel): manage channels, only used when it's on |
| media/media.py | media, caption: attach files |
| moderation/actions/ban.py | ban, softban, unban, hardban, unbanall: ban members |
| moderation/actions/channel.py | lock, unlock, hide, unhide, lockall, unlockall: manage channels, manage roles · topic, slowmode: manage channels |
| moderation/actions/drag.py | drag: move members |
| moderation/actions/forcenick.py, nickname.py | forcenickname, rename: manage nicknames |
| moderation/actions/jail.py | jail, unjail: manage roles |
| moderation/actions/kick.py | kick: kick members |
| moderation/actions/mute.py | mute, unmute, imute, iunmute, rmute, runmute: manage roles · timeout, untimeout: moderate members |
| moderation/actions/naughty.py, nuke.py | naughty, nuke: manage channels |
| moderation/actions/pin.py | pin, unpin: manage messages, read message history |
| moderation/actions/purge.py | purge, botclear: manage messages, read message history |
| moderation/actions/stripstaff.py | stripstaff: manage roles |
| moderation/history/history.py | reason: read message history |
| security/setup.py | settings jail, settings mute: manage roles, manage channels |
| server/backup.py | load: manage roles, manage channels |
| server/badge.py | sync: manage roles |
| server/boosterrole.py | create, color, dominant, random, icon, rename, remove, clear, link, menu, cleanup, share, request: manage roles |
| server/buttonrole.py, dropdownrole.py, firstmessage.py | add, remove, …: read message history |
| server/filter.py | word, set, clear, menu: manage server · exempt: manage server, manage roles · names cleanup and the Name Filter: manage nicknames · a filter's punishment: moderate members (timeout), kick members or ban members, checked when it's set |
| server/giveaways.py | start: send messages, embed links, add reactions · end, reroll: send messages (award roles use manage roles when the bot has it) · menu: send messages, embed links |
| server/greet.py | boosts award (and the dashboard's Boosts page): manage roles |
| server/guild.py | seticon, setbanner, setsplash: manage server |
| server/honeypot.py | honeypot, add: ban members |
| server/levels.py | sync, setlevel, setxp: manage roles |
| server/logs.py | add: manage webhooks (in the log channel) · forum: send messages, manage webhooks · every log event needs Manage Webhooks in its channel; anything with a moderator also needs View Audit Log |
| server/reactionrole.py | add: read message history, add reactions · remove, removeall: read message history, manage messages |
| server/role.py | all: manage roles |
| server/stats.py | server, user: attach files |
| server/ticket/ticket.py | resend, closerequest: send messages, embed links · transcript: attach files · close, reopen, allow add, deny, trainee grant, trainee revoke: manage channels, manage roles · rename, delete, move: manage channels · Thread Mode options: view channel, create private threads, send messages in threads, manage threads in the thread channel (checked when the option is saved) |
| server/voicemaster.py | setup, reset, name, limit, status, bitrate, region, nsfw: manage channels · lock, unlock, hide, unhide, allow, moderator: manage channels, manage roles · remove: + move members · panel: send messages · Join Role (menu): manage roles |
| social/lastfm | collage: attach files · now: add reactions when reactions are set (posts without them otherwise) |
| social/tiktok/tiktok.py | fyp: attach files |
| utility/emoji.py | add, remove, removeall: manage expressions · enlarge: attach files |
| utility/yoink.py, sticker.py | manage expressions |
| utility/steal.py | steal: manage expressions, read message history (message link / reply) |
| utility/screenshot.py, transparent.py | attach files |
| utility/embeds.py, hex.py | read message history (only for the reply-to-a-message form) |

Commands that will be cut (phone, poll, snipe) still carry their declarations until they're removed.

The invite link still asks for Administrator (`permissions=8`, same as bleed). Per-command checks don't depend on it.
