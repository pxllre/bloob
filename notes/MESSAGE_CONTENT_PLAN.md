# Plan: running Bloob without the Message Content intent

Status: **customize, economy, information and moderation are slash-only** (see "Slash layout" below).
Everything else is still prefix/hybrid and waiting on the KEEP / CUT / YOUR CALL decisions.

## What Discord actually changed (researched 2026-11-25)

Official (Discord change log, 10 June 2026 "Changes to Privileged Intent Access for Discord Apps", and the
"You might not need a privileged intent" guide):
- The review threshold moved from **100 servers** to **10,000 users**. Under 10k users you can still toggle the
  intent in the Developer Portal; past 10k you must apply.
- Apps that already have access must **re-apply once a year**.
- App Verification and Privileged Intent review are now two separate processes.
- Without the intent, `content`, `embeds`, `attachments`, `components` and `poll` arrive empty, except for: messages
  the app sends, DMs to the app, messages that @mention the app, and replies to the app's own (non-interaction)
  messages when the user has "ping on reply" on.
- Discord's guide lists prefix commands as the first thing to migrate, and names slash commands, message context
  menus, components and modals as the replacements. It also says that providing what AutoMod already does is not a
  compelling reason for access.
- The official pages give **no fixed shutdown date** for prefix commands, and don't explicitly say prefix commands
  get an application rejected.

Third-party reports (not confirmed by Discord):
- A developer blog (zikeji.com) quotes Discord staff: an app that also has prefix commands will be rejected
  "because there is an alternative to prefix commands". The same blog reports 90 days to submit after crossing
  10k users, and four rejections that pointed at slash commands before access was granted.
- Bleed (a large bot) is removing prefix commands on 21 December because of this policy. Circle bot says Discord
  told it to remove text prefix commands and that this applies to all large bots relying on Message Content.

Application command limits (Discord docs): **100** global slash commands; **15** user and **15** message
context menus (raised from 5 in March 2026); 25 subcommands/groups per level, nesting at most
`/group subgroup command`; 25 options; names 1–32 characters, descriptions 1–100; 8000 characters of
names/descriptions/choices per command; 200 command creates per day per guild.

## Slash layout (done)

`utils/slash.py` mounts commands from different files under shared groups; `utils/modules.SLASH_ONLY` lists
the converted modules (prefix use there gets a "use `/…`" hint). Old names still work in `/help`, disablecommand,
enablecommand and restrictcommand, and existing disabled/restricted rows saved under old names still apply.

Names follow bleed.bot's slash conventions: a feature noun at the top, the same verbs (add, remove, list,
clear, view) underneath, and everyday commands as single words.

| Top level | Contents |
|---|---|
| `/customize` | avatar, banner (link or upload), bio, name, color |
| `/balance` `/daily` `/coinflip` `/slots` `/dice` `/blackjack` `/mines` | single words |
| `/economy` | deposit, withdraw, transfer, leaderboard, history, earn, crime, rob, raid, pick, pray |
| `/work` `/fish` `/business` `/store` | their own groups (`/store` holds buy, sell, use, item, inventory, server) |
| `/help` `/ask` `/afk` `/ping` `/uptime` | single words |
| `/userinfo` `/avatar` `/banner` `/serveravatar` `/serverbanner` `/joined` | single words |
| `/names` | view, clear |
| `/birthday` `/timezone` | view (default), set, remove, plus birthday's server settings |
| `/serverinfo` `/roleinfo` `/membercount` | single words |
| `/server` | icon, banner, splash, names, clearnames, permissions, invites … |
| `/ban` `/kick` `/purge` `/lock` `/unlock` `/rename` `/forcenickname` | single words / own group |
| `/unban` | user, all |
| `/timeout` | add, remove |
| `/mute` | add, remove, image add/remove, reaction add/remove |
| `/jail` | add, remove |
| `/warn` | add, list, clear |
| `/case` | list, view, remove, removeall, reason |
| `/channel` | info, hide, unhide, lockall, unlockall, topic, slowmode, naughty, pin, unpin, nuke now/view/add/remove/list |
| `/mod` | softban, hardban, hardbans, stripstaff, stfu, unstfu, botclear, stats, actions, invoke message/dm |
| `/roleplay` | action (19), emotion (3) |

Right-click (message) commands: **Create Quote**, **Transcribe**, **Identify Song** (shazam). Their prefix
versions are gone.

Removed (moved to `archive/removed-2026-11-25/`, deleted on 2026-11-27, still in git history at `191c148`): markov (command + service), the `spotify` command, the
social media notification commands and their polling service. Their database tables are untouched.

Total registered: **90 / 100**.

## What the bot loses (and what it keeps)

Without `intents.message_content`, Discord sends **empty** `content`, `embeds`, `attachments`, `components` and `poll`
on other people's messages. Three exceptions still give full data:

- messages that **@mention the bot**
- **DMs** to the bot
- **message context-menu commands** (right-click a message → Apps → …): the clicked message arrives complete

Still available on every message: author, channel, `mentions` / `role_mentions` / `mention_everyone`, `reference`
(replies), `stickers`, `webhook_id`, `interaction_metadata`, reactions, timestamps. Edit/delete events still fire.
`channel.history()` and `fetch_message()` return the same empty fields, so re-fetching doesn't help.

### Consequences in this codebase

| Area | Effect |
|---|---|
| **Prefix commands** (`,ban`, ~200 of them, plus aliases, selfprefix, selfalias, `handlers/aliashandler.py`) | Stop working, except as `@Bloob ban …`. Only hybrid/slash commands keep working normally. Today roughly 2/3 of commands are prefix-only. |
| **Slash command cap** | Discord allows **100 global top-level slash commands**. Moving to slash-first means grouping (`/mod ban`, `/eco daily`), not one slash command per current prefix command. |
| `events/imgonly.py` | **Dangerous.** Attachments look empty, so every message looks text-only and gets deleted. Must be off before the intent is turned off. |
| `server/autoresponder.py`, `events/autoreact.py` (keyword triggers), `handlers/replybutton.py`, `server/buttonresponse.py` | Never match. |
| `server/markov.py` + `services/markov.py` | Learns nothing. |
| `events/spotlight.py`, `utility/spotlight.py` | Nothing to highlight. |
| `utility/snipe.py` (snipe / editsnipe) | Empty snipes. `reactionsnipe` still works. |
| `events/auditlog.py` message delete/edit logs, bulk-delete transcript, boost-count parsing | Log entries with no text/attachments. |
| `events/message.py` ticket message log, text transform (uwu/freaky lock), edit tracking | Empty / no-op. Leveling, AFK, stfu, sticky messages, honeypot keep working. |
| Ticket transcripts | User messages come out blank. Forms (modals) still work. |
| `events/_board.py` starboard / clownboard | Reposts have no text or images. |
| `bumpreminder` (reads the Disboard embed) | Breaks; fixable with `message.interaction_metadata` (command name `bump` + Disboard bot ID). |
| `fun/phone.py` + `services/phone.py` cross-server relay | Relays nothing. |
| `fun/blacktea.py`, fishing's typed `wait_for("message")` | Can't read answers. |
| `social/lastfm` custom "cc" trigger, `social/repost.py` auto-embed of links | Never trigger. `/repost <url>` still works. |
| Reply-based commands (`quote`, `translate`, `ocr`, `steal`, `yoink`, `copyembed`, `shazam`, `enlarge` on a reply, `transcribe`) | Need to become context-menu commands (`quote` and `transcribe` already have one). |
| `purge` content filters (contains / links / images / attachments) | Don't work. Purge by user / bots / count still does. |
| `filter` | The Discord AutoMod parts keep working; any filtering done in code doesn't. |

Unaffected: moderation actions, antinuke (everyone-ping uses `mention_everyone`), antiraid, roles / button / dropdown /
reaction roles, greet, voicemaster, music, notifications, giveaways, levels, backups, stats, tickets (minus transcripts).

## The disable-module command already exists

`security/disablemodule.py` + `enablemodule.py`, `utils/modules.py` and the `guild_disabled_modules` table are already
there, and `errorhandler.globalcheck` already enforces them. A module can be a file (`roleplay`), a folder (`economy`)
or a category (`fun`). It still has these gaps:

1. **Pure `@slash` commands skip the check.** `globalcheck` is a `commands` check, and there is no
   `CommandTree.interaction_check`, so app-only commands ignore disabled commands/modules, restrictions and blacklists.
   This matters more once everything is slash.
2. **Listeners ignore it.** Disabling `levels`, `autoreact`, `starboard` etc. blocks their *commands* but the
   `on_message` / reaction listeners keep running. We need a feature → module map and a cheap cached check in each listener.
3. **Blocking is silent.** `globalcheck` returns `False`. On a slash command that turns into a check failure, which
   needs a clear ephemeral reply ("this command is disabled here").
4. **Role scope** exists in the DB (`disable_module_role`) but no command uses it. Add `disablemodule role @role economy`
   or drop it.
5. **No way to see what modules exist.** Add `disablemodule modules` (or autocomplete on the slash option) using
   `modules.all_names()`.
6. Module names come from file names, so the cuts and merges below will rename some. Clean up stale rows in
   `guild_disabled_modules` / `guild_disabled_commands` after the cut.

## Command triage

Picking rules: cut it if it can't work without message content, is a duplicate, is novelty with little use, or is an
App Directory/verification risk. Everything kept moves to slash (grouped) with a context menu where a reply was needed.

### CUT

| Module | Commands | Why |
|---|---|---|
| `fun/roleplay` NSFW set | anal, blowjob, cum, fuck, pussylick, solo, threesome, yaoi, yuri | Verification / App Directory risk |
| `fun/roleplay` SFW set | 22 actions + rpstats → **merge** into one `/roleplay action:<choice> user:` | 23 top-level commands for one feature |
| `fun/text` | uwu, uwuify, unuwuify, freaky (+ text-transform handler in `events/message.py`) | Needs content |
| `fun/blacktea` | blacktea | Typed word game |
| `fun/phone` | phone, userphone, serverphone, hangup (+ `services/phone*`, `events/phone.py`, `phonedb`) | Relays message text |
| `fun/pp`, `fun/quips` | pp, joke, roast, yomama, insult, fact, compliment, pickup, advice | Novelty |
| `fun/games` | 8ball (keep tictactoe) | Novelty |
| `fun/tts` | tts | Low use |
| `server/autoresponder`, `server/buttonresponse`, `handlers/replybutton` | autoresponder, buttonresponder | Needs content |
| `server/autoreact` keyword triggers | autoreact | Needs content (keep `channelreact`, which reacts to every message in a channel) |
| `server/markov` | markov (+ `services/markov.py`) | Needs content |
| `server/imgonly` | imgonly | Needs attachments; dangerous as-is |
| `utility/spotlight` + `events/spotlight` | spotlight | Needs content |
| `utility/snipe` | snipe, editsnipe | Needs content (keep reactionsnipe, clearsnipe) |
| `server/boards/clownboard` | clownboard | Duplicate of starboard |
| `server/prefix`, `server/selfprefix`, `utility/alias`, `utility/selfalias`, `handlers/aliashandler` | prefix, selfprefix, alias, selfalias | Prefix-only concepts |
| `utility/poll` | poll | Discord has native polls |
| `utility/useful` | gm, gn, cya | Novelty |
| `utility/topcommand` | topcommand | Low value |
| `utility/hex` / `utility/color` | **merge** into one `/color` | Duplicates |
| `media/klipy` / `media/gif` | keep one | Duplicates |
| `information/guild/*` | guildicon, guildbanner, guildsplash, gnames → **merge** into `/server icon|banner|splash|names` | 4 tiny files |
| `information/information` | latency, uptime → **merge** into `/botinfo` | Tiny |
| `information/joined` | joined → fold into `whois` | Tiny |
| `moderation/actions/mute` | imute, iunmute, rmute, runmute | Edge-case variants; keep mute/unmute + timeout/untimeout |
| `moderation/actions/ban` | hardban, hardbans | Overlaps ban + antinuke |
| `moderation/actions/naughty` | naughty | Low value |
| `moderation/actions/purge` | content filters (keep user / bots / count) | Needs content |
| `social/repost` | on_message auto-embed (keep `/repost url`) | Needs content |
| `social/lastfm` | custom "cc" trigger listener | Needs content |

### KEEP (move to grouped slash)

- **security:** antinuke, antiraid, disable/enable command + module, restrictcommand, fakepermissions, settings, setup,
  overview, leakcheck
- **moderation:** ban/unban/softban/unbanall, kick, mute/timeout, jail, warn, lock/unlock/hide/slowmode/topic, nuke,
  purge (reduced), stripstaff, forcenick, rename, pin, stfu, history/modstats, invoke
- **server:** autorole, backup, badge, boosterrole, boosters, bumpreminder (fix detection), buttonrole, dropdownrole,
  reactionrole, reaction, filter (AutoMod only), firstmessage, greet (welcome/leave/boost), guild icon/banner, honeypot,
  levels, logs (message logs reduced), revive, role, stats, stickymessage, voicemaster, ticket (no user-message
  transcripts), starboard (repost with `Message.forward()` instead of copying text), antiselfreact
- **information:** help, ask, whois, serverinfo, roleinfo, channelinfo, membercount, invite, permissions, avatar/banner,
  afk, birthday, timezone, names
- **music:** all; shazam as context menu
- **notifications:** all
- **social:** lastfm (minus cc), spotify, repost (slash only)
- **utility:** calculate, color, crypto, define, embeds (createembed; copyembed as context menu), emoji / steal / yoink /
  sticker (as context menu "Steal emoji/sticker"), google, image, lyrics, note, ocr + translate (context menu), remind,
  screenshot, suggest, tag, transcribe, transparent, urban, weather
- **media:** caption/media, quote (context menu), one gif provider
- **customize:** customize

### YOUR CALL

| Module | Size | Note |
|---|---|---|
| **economy** (`fun/economy/*`) | ~14k lines | Already has duplicate commands: `balance`, `coinflip`, `work`, `daily` exist in both `core.py` and `balance.py` / `gamble.py` / `work.py` / `earn.py`. If kept: dedupe, put everything under `/eco`, swap fishing's typed answer for buttons. |
| **marry / family** | ~1.5k lines, ~17 commands | Works without content. If kept: `/marry …` and `/family …` groups. |
| **confession** | 1.5k lines | Works (modal + the bot's own messages). |
| **akinator, cards, tictactoe, truthdare** | | Button-based, so they work. Keep 1–2? |
| **social extras**: github, roblox, valorant, tiktok `fyp`, itunes, spotifytrack/album | | Scraper upkeep vs use |
| **notifications** platforms | | Scraper upkeep (instagram/twitter tend to break) |

## Phases

**Phase 0: make the cutover safe** (before turning the intent off in the Developer Portal)
- `main.py`: `intents.message_content = False`; `command_prefix = commands.when_mentioned` (or keep the custom
  prefix only for DMs, where content still arrives).
- Hard-disable imgonly, autoresponder, markov, spotlight, phone relay, text transform, lastfm cc, repost auto-embed
  and auditlog message-content logging, so they don't misfire on empty content.
- Fix bumpreminder with `interaction_metadata`.

**Phase 1: finish disable-module** (gaps 1–5 above)
- `bot.tree.interaction_check` running the same blacklist / restrict / disable logic as `globalcheck` (move it into
  one shared function).
- Ephemeral "disabled here" reply instead of a silent fail.
- Feature → module map plus a cached `is_feature_enabled(guild, channel, module)` used by every listener.
- `disablemodule modules` / slash autocomplete, and a role scope or drop it.

**Phase 2: delete the CUT list**
- Remove the files, their listeners, services, `bot.*db` attributes and help entries. Leave DB tables alone for now
  (auto-sync doesn't drop tables; drop them in one migration later).
- Run `scripts/cmds.py` to regenerate the command docs.

**Phase 3: slash-first conversion of KEEP**
- Turn prefix `@command` / `@group` into `@hybrid` grouped under ≤ ~25 top-level groups (`/mod`, `/server`, `/security`,
  `/eco`, `/music`, `/lastfm`, `/util` …) so the bot stays well under the 100 cap.
- Reply-based commands → `app_commands.context_menu` (Discord allows **5 message + 5 user** context menus; choose:
  Quote, Translate, Steal emoji/sticker, OCR/Transcribe, Copy embed).
- Update the help command and syntax strings (`{prefix}` → `/`).

**Phase 4: docs and website**
- `docs/` MDX pages, the website's module tabs (`utils/modules.ALIASES`), README.

**Phase 5: cleanup**
- Drop tables of removed features, clear stale disabled-command/module rows, remove unused services and deps
  (e.g. `uwuify`, markov deps).

## Open questions
1. Economy, marry/family: keep or cut? (Biggest single decision; about a quarter of the command code.)
2. Keep `@Bloob <command>` mention-prefix as a fallback, or go slash-only?
3. Delete cut code outright, or move it to an `archive/` folder first?
