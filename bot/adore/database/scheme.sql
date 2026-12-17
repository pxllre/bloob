-- ============================================================================
-- Bloob Bot - PostgreSQL Schema v2
-- 3-Bounded-Context Architecture: SYSTEM / GUILD / USER
-- ============================================================================

-- ============================================================================
-- 1. SYSTEM CONTEXT - Global platform state
-- ============================================================================

-- Global user identity (exists even without shared guilds)
CREATE TABLE IF NOT EXISTS system_users (
    user_id          BIGINT PRIMARY KEY,
    last_seen        TIMESTAMPTZ,
    is_blacklisted   BOOLEAN DEFAULT FALSE,
    blacklist_reason TEXT
);

-- User premium subscriptions
CREATE TABLE IF NOT EXISTS user_premium (
    id         SERIAL PRIMARY KEY,
    user_id    BIGINT NOT NULL REFERENCES system_users(user_id) ON DELETE CASCADE,
    tier       SMALLINT NOT NULL DEFAULT 1,
    expires_at TIMESTAMPTZ,
    source     TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Blocked guilds (bot will leave and refuse to stay)
CREATE TABLE IF NOT EXISTS blocked_guilds (
    guild_id   BIGINT PRIMARY KEY,
    reason     TEXT,
    blocked_by BIGINT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- ============================================================================
-- 2. USER CONTEXT - Per-member state & progression
-- ============================================================================

-- Core user state (Discord-facing)
CREATE TABLE IF NOT EXISTS users (
    user_id      BIGINT PRIMARY KEY REFERENCES system_users(user_id) ON DELETE CASCADE,
    email        VARCHAR(255),
    prefix       VARCHAR(10),
    self_prefix  VARCHAR(10),
    birthday     DATE,
    timezone     VARCHAR(50),
    lastfm       VARCHAR(50),
    lastfm_cc    VARCHAR(200),
    lastfm_mode  TEXT,
    lastfm_color VARCHAR(7),
    lastfm_reactions JSONB,
    lastfm_session VARCHAR(64),
    lastfm_synced_at TIMESTAMPTZ,
    lastfm_synced_plays INTEGER,
    spotify      JSONB,
    blacktea     JSONB DEFAULT '{}',
    tts_voice    VARCHAR(30),
    created_at   TIMESTAMPTZ DEFAULT NOW(),
    updated_at   TIMESTAMPTZ DEFAULT NOW()
);

-- Safe upgrades for existing users rows (CREATE TABLE IF NOT EXISTS won't add
-- columns). These must run before indexes.sql, which indexes lastfm_synced_at.
ALTER TABLE users ADD COLUMN IF NOT EXISTS lastfm_synced_at TIMESTAMPTZ;
ALTER TABLE users ADD COLUMN IF NOT EXISTS lastfm_synced_plays INTEGER;

-- Website OAuth verifications (bloob.lol /verify and /dashboard-verify flows).
-- Populated by the bot's internal API when a user completes Discord OAuth on the
-- website. Stores the profile data the site captures (incl. email for the
-- dashboard flow). Raw OAuth access/refresh tokens are intentionally NOT stored.
CREATE TABLE IF NOT EXISTS user_verifications (
    user_id           BIGINT PRIMARY KEY REFERENCES system_users(user_id) ON DELETE CASCADE,
    username          VARCHAR(255),
    global_name       VARCHAR(255),
    email             VARCHAR(255),
    email_verified    BOOLEAN,
    avatar            VARCHAR(255),
    locale            VARCHAR(20),
    verified          BOOLEAN DEFAULT FALSE,
    dashboard_access  BOOLEAN DEFAULT FALSE,
    last_flow         VARCHAR(20),
    last_role_id      BIGINT,
    last_scopes       TEXT,
    verify_count      INTEGER DEFAULT 0,
    first_verified_at TIMESTAMPTZ DEFAULT NOW(),
    last_verified_at  TIMESTAMPTZ DEFAULT NOW()
);

-- Safe if the table pre-existed without the column.

-- User AFK status (global, not per-guild)
CREATE TABLE IF NOT EXISTS user_afk (
    user_id BIGINT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    enabled BOOLEAN DEFAULT FALSE,
    reason  TEXT,
    since   TIMESTAMPTZ
);

-- User privacy preferences (tracking & third-party AI sharing)
CREATE TABLE IF NOT EXISTS user_privacy (
    user_id     BIGINT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    track_stats BOOLEAN NOT NULL DEFAULT TRUE,
    track_names BOOLEAN NOT NULL DEFAULT TRUE,
    ai_sharing  BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at  TIMESTAMPTZ DEFAULT NOW()
);

-- AFK mentions tracking

-- User reminders (expiry-based)
CREATE TABLE IF NOT EXISTS user_reminders (
    id            SERIAL PRIMARY KEY,
    user_id       BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    reminder_text TEXT NOT NULL,
    expires_at    TIMESTAMPTZ NOT NULL,
    channel_id    BIGINT,
    guild_id      BIGINT,
    message_id    BIGINT,
    created_at    TIMESTAMPTZ DEFAULT NOW()
);

-- Per-guild XP data (composite PK: user + guild)
CREATE TABLE IF NOT EXISTS user_level_data (
    user_id    BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    guild_id   BIGINT NOT NULL,
    xp         INTEGER DEFAULT 0,
    last_xp_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (user_id, guild_id)
);

-- User gambling cooldowns (normalized - replaces JSONB)
CREATE TABLE IF NOT EXISTS user_gambling_cooldowns (
    user_id        BIGINT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    last_worked    TIMESTAMPTZ,
    last_slut      TIMESTAMPTZ,
    beg_cooldown   TIMESTAMPTZ,
    rob_cooldown   TIMESTAMPTZ,
    robbed_cooldown TIMESTAMPTZ,
    padlock_expiry TIMESTAMPTZ
);

-- User gambling daily (normalized - replaces JSONB)
CREATE TABLE IF NOT EXISTS user_gambling_daily (
    user_id      BIGINT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    last_claimed TIMESTAMPTZ,
    streak       INTEGER DEFAULT 0
);

-- User roleplay action stats
CREATE TABLE IF NOT EXISTS user_roleplay_stats (
    id             SERIAL PRIMARY KEY,
    user_id        BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    action_name    VARCHAR(50) NOT NULL,
    target_user_id BIGINT,
    count          INTEGER DEFAULT 0,
    UNIQUE(user_id, action_name, target_user_id)
);

-- User self-aliases
CREATE TABLE IF NOT EXISTS user_aliases (
    id           SERIAL PRIMARY KEY,
    user_id      BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    alias_name   VARCHAR(50) NOT NULL,
    command_text TEXT NOT NULL,
    UNIQUE(user_id, alias_name)
);

-- User spotlight keywords (DM when a keyword is used in a server)
CREATE TABLE IF NOT EXISTS user_spotlights (
    id         SERIAL PRIMARY KEY,
    user_id    BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    guild_id   BIGINT NOT NULL,
    keyword    VARCHAR(50) NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(user_id, guild_id, keyword)
);

-- Spotlight ignore list (members, channels, or roles to skip)
CREATE TABLE IF NOT EXISTS user_spotlight_ignores (
    id          SERIAL PRIMARY KEY,
    user_id     BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    target_type VARCHAR(10) NOT NULL CHECK (target_type IN ('member', 'channel', 'role')),
    target_id   BIGINT NOT NULL,
    created_at  TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(user_id, target_type, target_id)
);

-- User name history (normalized from JSONB)
CREATE TABLE IF NOT EXISTS user_name_history (
    id         SERIAL PRIMARY KEY,
    user_id    BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    old_name   TEXT NOT NULL,
    changed_at TIMESTAMPTZ DEFAULT NOW()
);

-- User family / marriage (normalized from JSONB)
CREATE TABLE IF NOT EXISTS user_family (
    id         SERIAL PRIMARY KEY,
    user_id    BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    partner_id BIGINT NOT NULL,
    relation   VARCHAR(20) NOT NULL,
    married_at TIMESTAMPTZ DEFAULT NOW(),
    ring_id    VARCHAR(32),
    UNIQUE(user_id, partner_id)
);
ALTER TABLE user_family ADD COLUMN IF NOT EXISTS ring_id VARCHAR(32);

-- User parentage / adoption
CREATE TABLE IF NOT EXISTS user_parents (
    parent_id  BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    child_id   BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    adopted_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (parent_id, child_id),
    CHECK (parent_id <> child_id)
);

-- Economy inventory items (marriage rings, future pets/crates)
CREATE TABLE IF NOT EXISTS user_economy_items (
    user_id    BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    item_id    TEXT NOT NULL,
    quantity   INTEGER DEFAULT 1,
    equipped   BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (user_id, item_id)
);

CREATE INDEX IF NOT EXISTS idx_user_economy_items_user
    ON user_economy_items(user_id);

-- User blacktea stats (normalized from JSONB)

-- User tic-tac-toe stats
CREATE TABLE IF NOT EXISTS user_tictactoe (
    user_id BIGINT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    wins    INTEGER DEFAULT 0,
    losses  INTEGER DEFAULT 0,
    draws   INTEGER DEFAULT 0
);

-- ============================================================================
-- 3. GUILD CONTEXT - Per-server config & moderation
-- ============================================================================

-- Core guild identity + scalar config
CREATE TABLE IF NOT EXISTS guilds (
    guild_id             BIGINT PRIMARY KEY,
    prefix               VARCHAR(10) DEFAULT ',',
    fakeowner            BIGINT,
    logs                 JSONB DEFAULT '{}',
    nsfw_bypass          BOOLEAN DEFAULT FALSE,
    boosterrole_baserole BIGINT,
    boosterrole_premium  BIGINT,
    boosterrole_limit    INTEGER,
    boosterrole_share_max INTEGER,
    boosterrole_share_limit INTEGER,
    boosterrole_filter   JSONB DEFAULT '[]',
    lockdown_role        BIGINT,
    lockdown_ignore      JSONB DEFAULT '[]',
    antiraid_bot         BOOLEAN DEFAULT FALSE,
    antiraid_bot_config  JSONB DEFAULT '{"enabled": false, "punishment": "kick"}',
    antinuke_permissions JSONB DEFAULT '{}',
    antinuke_vanity      JSONB DEFAULT '{}',
    boost_award          TEXT,
    username_config      JSONB DEFAULT '{}',
    filter_exempt_users  JSONB DEFAULT '[]',
    filter_exempt_role_id BIGINT,
    filter_config        JSONB DEFAULT '{}',
    lastfm_hide          JSONB DEFAULT '[]',
    lastfm_reactions     JSONB,
    lastfm_cc_blacklist  JSONB DEFAULT '[]',
    vanity_code          VARCHAR(50),
    vanity_roles         BIGINT[],
    vanity_enabled       BOOLEAN DEFAULT FALSE,
    vanity_strict        BOOLEAN DEFAULT FALSE,
    vanity_channel       BIGINT,
    vanity_message       TEXT,
    joined_at            TIMESTAMPTZ DEFAULT NOW(),
    updated_at           TIMESTAMPTZ DEFAULT NOW()
);

-- Safe upgrades for existing guilds rows
ALTER TABLE guilds ADD COLUMN IF NOT EXISTS antinuke_vanity JSONB DEFAULT '{}';
ALTER TABLE guilds ADD COLUMN IF NOT EXISTS embed_color VARCHAR(7);
ALTER TABLE guilds ADD COLUMN IF NOT EXISTS lastfm_cc_blacklist JSONB DEFAULT '[]';
ALTER TABLE guilds ADD COLUMN IF NOT EXISTS boosterrole_premium BIGINT;
ALTER TABLE guilds ADD COLUMN IF NOT EXISTS boosterrole_limit INTEGER;
ALTER TABLE guilds ADD COLUMN IF NOT EXISTS boosterrole_share_max INTEGER;
ALTER TABLE guilds ADD COLUMN IF NOT EXISTS boosterrole_share_limit INTEGER;
ALTER TABLE guilds ADD COLUMN IF NOT EXISTS server_store_enabled BOOLEAN DEFAULT FALSE;
-- who may open the dashboard's Activity page: everyone, member (7+ days in the server), moderator, owner
ALTER TABLE guilds ADD COLUMN IF NOT EXISTS activity_visibility TEXT DEFAULT 'everyone';
-- dashboard: whether the server's appeal page (bloob.lol/appeal/<slug>) takes appeals
ALTER TABLE guilds ADD COLUMN IF NOT EXISTS appeals_enabled BOOLEAN DEFAULT TRUE;
-- dashboard: where new appeals get a card with Approve and Reject, and where appeals and decisions are logged
ALTER TABLE guilds ADD COLUMN IF NOT EXISTS appeal_review_channel BIGINT;
ALTER TABLE guilds ADD COLUMN IF NOT EXISTS appeal_log_channel BIGINT;
-- jail and mute roles picked on the dashboard; unset, the bot uses the roles named "jailed" and "muted"
ALTER TABLE guilds ADD COLUMN IF NOT EXISTS jail_role BIGINT;
ALTER TABLE guilds ADD COLUMN IF NOT EXISTS mute_role BIGINT;

-- ---------------------------------------------------------------------------
-- Reply button clicks and templates
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS reply_clicks (
    message_id BIGINT NOT NULL,
    user_id    BIGINT NOT NULL,
    clicked_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (message_id, user_id)
);

CREATE TABLE IF NOT EXISTS reply_templates (
    id         VARCHAR(16) PRIMARY KEY,
    options    JSONB NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Voice time tracking (per guild) - defined here so guilds() exists first
CREATE TABLE IF NOT EXISTS user_voice_time (
    id         SERIAL PRIMARY KEY,
    user_id    BIGINT NOT NULL REFERENCES system_users(user_id) ON DELETE CASCADE,
    guild_id   BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    total_time INTEGER DEFAULT 0,
    UNIQUE(user_id, guild_id)
);

CREATE INDEX IF NOT EXISTS idx_user_voice_time_guild ON user_voice_time(guild_id, total_time DESC);
CREATE INDEX IF NOT EXISTS idx_user_voice_time_user ON user_voice_time(user_id, guild_id);

-- Guild customization settings
CREATE TABLE IF NOT EXISTS guild_config (
    guild_id         BIGINT PRIMARY KEY REFERENCES guilds(guild_id) ON DELETE CASCADE,
    customize_avatar TEXT,
    customize_banner TEXT,
    customize_bio    TEXT,
    customize_name   TEXT,
    customize_color  VARCHAR(7),
    customize_admins BOOLEAN NOT NULL DEFAULT FALSE
);

-- Safe upgrade for existing installs (customize name was missing a column).
ALTER TABLE guild_config ADD COLUMN IF NOT EXISTS customize_name TEXT;
ALTER TABLE guild_config ADD COLUMN IF NOT EXISTS customize_admins BOOLEAN NOT NULL DEFAULT FALSE;

-- ----------------------------------------
-- Guild Feature Tables (one per feature)
-- ----------------------------------------

-- Autoroles
CREATE TABLE IF NOT EXISTS guild_autoroles (
    id       SERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    role_id  BIGINT NOT NULL,
    UNIQUE(guild_id, role_id)
);

-- Autoresponders
CREATE TABLE IF NOT EXISTS guild_autoresponders (
    id                    SERIAL PRIMARY KEY,
    guild_id              BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    trigger_text          TEXT NOT NULL,
    response              TEXT NOT NULL,
    not_strict            BOOLEAN DEFAULT FALSE,
    allowed_channel_ids   BIGINT[] DEFAULT '{}',
    allowed_role_ids      BIGINT[] DEFAULT '{}',
    ignore_role_id        BIGINT,
    cooldown_seconds      INTEGER,
    allow_mentions        BOOLEAN DEFAULT FALSE,
    reply_to_trigger      BOOLEAN DEFAULT FALSE,
    delete_trigger        BOOLEAN DEFAULT FALSE,
    self_destruct_seconds INTEGER,
    UNIQUE(guild_id, trigger_text)
);

-- Autoreacts
CREATE TABLE IF NOT EXISTS guild_autoreacts (
    id       SERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    trigger  TEXT NOT NULL,
    emojis   TEXT[] NOT NULL,
    UNIQUE(guild_id, trigger)
);

-- Welcome messages
CREATE TABLE IF NOT EXISTS guild_welcomes (
    id             SERIAL PRIMARY KEY,
    guild_id       BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id     BIGINT NOT NULL,
    message        TEXT NOT NULL,
    allow_mentions BOOLEAN DEFAULT FALSE,
    self_destruct  INTEGER,
    UNIQUE(guild_id, channel_id)
);

-- Leave messages
CREATE TABLE IF NOT EXISTS guild_leaves (
    id             SERIAL PRIMARY KEY,
    guild_id       BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id     BIGINT NOT NULL,
    message        TEXT NOT NULL,
    allow_mentions BOOLEAN DEFAULT FALSE,
    self_destruct  INTEGER,
    UNIQUE(guild_id, channel_id)
);

-- Boost messages
CREATE TABLE IF NOT EXISTS guild_boosts (
    id             SERIAL PRIMARY KEY,
    guild_id       BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id     BIGINT NOT NULL,
    message        TEXT NOT NULL,
    allow_mentions BOOLEAN DEFAULT FALSE,
    self_destruct  INTEGER,
    UNIQUE(guild_id, channel_id)
);

-- Boost award role

-- Booster custom roles (user → custom role mapping)
CREATE TABLE IF NOT EXISTS guild_booster_roles (
    id       SERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id  BIGINT NOT NULL,
    role_id  BIGINT NOT NULL,
    UNIQUE(guild_id, user_id)
);

-- Booster role shares (who has access to whose booster role)
CREATE TABLE IF NOT EXISTS guild_booster_role_shares (
    id            SERIAL PRIMARY KEY,
    guild_id      BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    owner_id      BIGINT NOT NULL,
    shared_with   BIGINT NOT NULL,
    UNIQUE(guild_id, owner_id, shared_with)
);

-- Booster role base config

-- Reaction roles
CREATE TABLE IF NOT EXISTS guild_reaction_roles (
    id         SERIAL PRIMARY KEY,
    guild_id   BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    message_id BIGINT NOT NULL,
    channel_id BIGINT NOT NULL,
    emoji      TEXT NOT NULL,
    role_id    BIGINT NOT NULL,
    UNIQUE(guild_id, message_id, emoji)
);

-- Button roles
CREATE TABLE IF NOT EXISTS guild_button_roles (
    id         SERIAL PRIMARY KEY,
    guild_id   BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    message_id BIGINT NOT NULL,
    channel_id BIGINT NOT NULL,
    button_id  VARCHAR(100) NOT NULL,
    label      VARCHAR(80),
    style      VARCHAR(20) DEFAULT 'secondary',
    emoji      TEXT,
    role_id    BIGINT NOT NULL,
    UNIQUE(guild_id, message_id, button_id)
);

-- Dropdown roles
CREATE TABLE IF NOT EXISTS guild_dropdown_roles (
    id          SERIAL PRIMARY KEY,
    guild_id    BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    message_id  BIGINT NOT NULL,
    channel_id  BIGINT NOT NULL,
    role_id     BIGINT NOT NULL,
    label       VARCHAR(100),
    description VARCHAR(100),
    emoji       TEXT,
    position    INT DEFAULT 0,
    UNIQUE(guild_id, message_id, role_id)
);

-- Dropdown settings
CREATE TABLE IF NOT EXISTS guild_dropdown_settings (
    id          SERIAL PRIMARY KEY,
    guild_id    BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    message_id  BIGINT NOT NULL,
    channel_id  BIGINT NOT NULL,
    placeholder VARCHAR(150),
    UNIQUE(guild_id, message_id)
);

-- Button responders
CREATE TABLE IF NOT EXISTS guild_button_responders (
    id        SERIAL PRIMARY KEY,
    guild_id  BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    button_id VARCHAR(100) NOT NULL,
    label     VARCHAR(80) NOT NULL,
    style     VARCHAR(20) DEFAULT 'secondary',
    emote     VARCHAR(100),
    response  TEXT NOT NULL,
    UNIQUE(guild_id, button_id)
);

-- Sticky messages
CREATE TABLE IF NOT EXISTS guild_sticky_messages (
    id               SERIAL PRIMARY KEY,
    guild_id         BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id       BIGINT NOT NULL,
    message          TEXT NOT NULL,
    last_message_id  BIGINT,
    UNIQUE(guild_id, channel_id)
);

-- Image-only channels (auto-delete text messages)
CREATE TABLE IF NOT EXISTS guild_imgonly_channels (
    id         SERIAL PRIMARY KEY,
    guild_id   BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id BIGINT NOT NULL,
    UNIQUE(guild_id, channel_id)
);

-- Honeypot bait channels (softban/kick/ban on message)
CREATE TABLE IF NOT EXISTS guild_honeypot_channels (
    id         SERIAL PRIMARY KEY,
    guild_id   BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id BIGINT NOT NULL,
    punishment TEXT NOT NULL DEFAULT 'softban',
    message_id BIGINT,
    kicks      INTEGER NOT NULL DEFAULT 0,
    UNIQUE(guild_id, channel_id)
);

-- Filter points: one per message a bloob filter blocked
CREATE TABLE IF NOT EXISTS guild_filter_points (
    guild_id BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id  BIGINT NOT NULL,
    points   INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ,  -- the last strike, for filter_config.strikes.expire
    PRIMARY KEY (guild_id, user_id)
);

-- Channel reactions (auto-react on every message in channel)
CREATE TABLE IF NOT EXISTS guild_channel_reactions (
    id         SERIAL PRIMARY KEY,
    guild_id   BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id BIGINT NOT NULL,
    emojis     TEXT[] NOT NULL,
    UNIQUE(guild_id, channel_id)
);

-- POJ (pin-on-join) channels
CREATE TABLE IF NOT EXISTS guild_poj_channels (
    id         SERIAL PRIMARY KEY,
    guild_id   BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id BIGINT NOT NULL,
    UNIQUE(guild_id, channel_id)
);

-- Voicemaster config
CREATE TABLE IF NOT EXISTS guild_voicemaster (
    guild_id         BIGINT PRIMARY KEY REFERENCES guilds(guild_id) ON DELETE CASCADE,
    enabled          BOOLEAN DEFAULT FALSE,
    category_id      BIGINT,
    jtc_channel_id   BIGINT,
    panel_channel_id BIGINT,
    panel_message_id BIGINT,
    join_role_id     BIGINT,              -- given while in a VoiceMaster channel
    lock_role_id     BIGINT,              -- shut out by lock/hide; NULL = @everyone
    default_name     TEXT,                -- new channel name template; NULL = display name + s channel
    default_region   TEXT,                -- new channel region; NULL = automatic
    default_bitrate  INTEGER,             -- new channel bitrate in kbps; NULL = Discord's 64
    send_interface   BOOLEAN DEFAULT TRUE -- post the interface in each new channel's chat
);

-- Voicemaster active channels
CREATE TABLE IF NOT EXISTS guild_voicemaster_channels (
    id         SERIAL PRIMARY KEY,
    guild_id   BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id BIGINT NOT NULL,
    owner_id   BIGINT NOT NULL,
    UNIQUE(guild_id, channel_id)
);

-- Voicemaster moderators
CREATE TABLE IF NOT EXISTS guild_voicemaster_moderators (
    id       SERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    role_id  BIGINT NOT NULL,
    UNIQUE(guild_id, role_id)
);

-- Leveling config
CREATE TABLE IF NOT EXISTS guild_leveling (
    guild_id         BIGINT PRIMARY KEY REFERENCES guilds(guild_id) ON DELETE CASCADE,
    enabled          BOOLEAN DEFAULT FALSE,
    multiplier       INTEGER DEFAULT 1,
    message_mode     VARCHAR(20) DEFAULT 'context',
    level_up_message TEXT DEFAULT '{user.mention} has reached level **{level}**!',
    channel_id       BIGINT,
    stack_roles      BOOLEAN DEFAULT TRUE,
    leaderboard_title VARCHAR(100)
);

-- Level reward roles
CREATE TABLE IF NOT EXISTS guild_level_rewards (
    id             SERIAL PRIMARY KEY,
    guild_id       BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    role_id        BIGINT NOT NULL,
    level_required INTEGER NOT NULL,
    UNIQUE(guild_id, level_required)
);

-- Server tag (badge) config
CREATE TABLE IF NOT EXISTS guild_badge (
    guild_id   BIGINT PRIMARY KEY REFERENCES guilds(guild_id) ON DELETE CASCADE,
    enabled    BOOLEAN DEFAULT FALSE,
    channel_id BIGINT,
    message    TEXT
);

-- Roles granted while a member displays this server's tag
CREATE TABLE IF NOT EXISTS guild_badge_roles (
    id       SERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    role_id  BIGINT NOT NULL,
    UNIQUE(guild_id, role_id)
);

-- ----------------------------------------
-- Guild Security
-- ----------------------------------------

-- Security configuration
CREATE TABLE IF NOT EXISTS guild_security (
    guild_id              BIGINT PRIMARY KEY REFERENCES guilds(guild_id) ON DELETE CASCADE,
    antinuke_enabled      BOOLEAN DEFAULT FALSE,
    anti_ban              JSONB DEFAULT '{}',
    anti_kick             JSONB DEFAULT '{}',
    anti_channel_create   JSONB DEFAULT '{}',
    anti_channel_delete   JSONB DEFAULT '{}',
    anti_role_create      JSONB DEFAULT '{}',
    anti_role_delete      JSONB DEFAULT '{}',
    anti_webhook_create   JSONB DEFAULT '{}',
    anti_emoji_delete     JSONB DEFAULT '{}',
    antiraid_newaccount   BOOLEAN DEFAULT FALSE,
    antiraid_avatar       BOOLEAN DEFAULT FALSE,
    antiraid_join_threshold INTEGER,
    antiraid_newaccount_config JSONB DEFAULT '{"enabled": false, "punishment": "kick"}',
    antiraid_avatar_config JSONB DEFAULT '{"enabled": false, "punishment": "kick"}'
);

-- Every antinuke and antiraid punishment, for the dashboard's Security › Logs (events/antinuke.py, events/memberjoin.py)
CREATE TABLE IF NOT EXISTS guild_security_log (
    id         BIGSERIAL PRIMARY KEY,
    guild_id   BIGINT NOT NULL,
    system     TEXT NOT NULL,
    module     TEXT NOT NULL,
    user_id    BIGINT NOT NULL,
    punishment TEXT NOT NULL,
    done       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_guild_security_log_guild ON guild_security_log(guild_id, created_at DESC);

-- Security admins
CREATE TABLE IF NOT EXISTS guild_security_admins (
    id       SERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id  BIGINT NOT NULL,
    UNIQUE(guild_id, user_id)
);

-- Security whitelist
CREATE TABLE IF NOT EXISTS guild_security_whitelist (
    id       SERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id  BIGINT NOT NULL,
    UNIQUE(guild_id, user_id)
);

-- Disabled commands
CREATE TABLE IF NOT EXISTS guild_disabled_commands (
    id           SERIAL PRIMARY KEY,
    guild_id     BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    scope        VARCHAR(10) NOT NULL,
    scope_id     BIGINT,
    command_name VARCHAR(50) NOT NULL,
    UNIQUE(guild_id, scope, scope_id, command_name)
);

-- Disabled modules (command files/folders, see utils/modules.py)
CREATE TABLE IF NOT EXISTS guild_disabled_modules (
    id          SERIAL PRIMARY KEY,
    guild_id    BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    scope       VARCHAR(10) NOT NULL,
    scope_id    BIGINT,
    module_name VARCHAR(50) NOT NULL,
    UNIQUE(guild_id, scope, scope_id, module_name)
);

-- Restricted commands (role-based command access)
CREATE TABLE IF NOT EXISTS guild_restricted_commands (
    id           SERIAL PRIMARY KEY,
    guild_id     BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    command_name VARCHAR(50) NOT NULL,
    role_id      BIGINT NOT NULL,
    UNIQUE(guild_id, command_name, role_id)
);

-- Fake permissions
CREATE TABLE IF NOT EXISTS guild_fake_permissions (
    id              SERIAL PRIMARY KEY,
    guild_id        BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    role_id         BIGINT NOT NULL,
    permission_name VARCHAR(50) NOT NULL,
    UNIQUE(guild_id, role_id, permission_name)
);

-- ----------------------------------------
-- Guild Moderation Data
-- ----------------------------------------

-- Mod cases (audit trail) - Per-server case numbering
CREATE TABLE IF NOT EXISTS guild_cases (
    guild_id     BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    case_id      INTEGER NOT NULL,
    action       VARCHAR(20) NOT NULL,
    target_id    BIGINT NOT NULL,
    moderator_id BIGINT NOT NULL,
    reason       TEXT,
    entries      JSONB DEFAULT '[]',
    created_at   TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (guild_id, case_id)
);

-- Appeals (dashboard): the server's appeal page bloob.lol/appeal/<slug>, picked once by the owner, and what
-- people sent through it. punishment is ban, timeout, jail or mute (older rows may be imute or rmute); answers is
-- the form's questions and answers ([{q, a}]; older rows {why, lift, extra}). review_* is its card in the review channel.
CREATE TABLE IF NOT EXISTS guild_appeal_pages (
    guild_id   BIGINT PRIMARY KEY REFERENCES guilds(guild_id) ON DELETE CASCADE,
    slug       VARCHAR(32) NOT NULL UNIQUE,
    created_by BIGINT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS guild_appeals (
    id          SERIAL PRIMARY KEY,
    guild_id    BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id     BIGINT NOT NULL,
    punishment  VARCHAR(10) NOT NULL,
    case_id     INTEGER,
    answers     JSONB NOT NULL,
    status      VARCHAR(10) NOT NULL DEFAULT 'pending',
    reviewer_id BIGINT,
    reviewed_at TIMESTAMPTZ,
    created_at  TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_guild_appeals_guild ON guild_appeals(guild_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_guild_appeals_user ON guild_appeals(guild_id, user_id);
ALTER TABLE guild_appeals ADD COLUMN IF NOT EXISTS review_channel_id BIGINT;
ALTER TABLE guild_appeals ADD COLUMN IF NOT EXISTS review_message_id BIGINT;
-- the appeal page's questions for one punishment ([{label, required}]); none, it asks the three standard ones
CREATE TABLE IF NOT EXISTS guild_appeal_forms (
    guild_id   BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    punishment VARCHAR(10) NOT NULL,
    questions  JSONB NOT NULL,
    PRIMARY KEY (guild_id, punishment)
);

-- Every command used in a server, for the dashboard's command log (events/commandstats.py; kept 90 days)
CREATE TABLE IF NOT EXISTS guild_command_log (
    id         BIGSERIAL PRIMARY KEY,
    guild_id   BIGINT NOT NULL,
    user_id    BIGINT NOT NULL,
    channel_id BIGINT,
    command    TEXT NOT NULL,
    slash      BOOLEAN DEFAULT TRUE,
    used_at    TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_guild_command_log_guild ON guild_command_log(guild_id, used_at DESC);
CREATE INDEX IF NOT EXISTS idx_guild_command_log_used ON guild_command_log(used_at);

-- Moderator notes on members (/case notes)
CREATE TABLE IF NOT EXISTS guild_member_notes (
    id           SERIAL PRIMARY KEY,
    guild_id     BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id      BIGINT NOT NULL,
    author_id    BIGINT NOT NULL,
    note         TEXT NOT NULL,
    created_at   TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_guild_member_notes ON guild_member_notes(guild_id, user_id);

CREATE INDEX IF NOT EXISTS idx_guild_cases_guild_id ON guild_cases(guild_id);
CREATE INDEX IF NOT EXISTS idx_guild_cases_target_id ON guild_cases(target_id);
CREATE INDEX IF NOT EXISTS idx_guild_cases_moderator_id ON guild_cases(moderator_id);

-- Mutes (expiry-based)
CREATE TABLE IF NOT EXISTS guild_mutes (
    id           SERIAL PRIMARY KEY,
    guild_id     BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id      BIGINT NOT NULL,
    mute_type    VARCHAR(10) NOT NULL,
    expires_at   TIMESTAMPTZ,
    moderator_id BIGINT,
    reason       TEXT,
    created_at   TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(guild_id, user_id, mute_type)
);

-- Jails (expiry-based)
CREATE TABLE IF NOT EXISTS guild_jails (
    id          SERIAL PRIMARY KEY,
    guild_id    BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id     BIGINT NOT NULL,
    expires_at  TIMESTAMPTZ,
    saved_roles BIGINT[],
    created_at  TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(guild_id, user_id)
);

-- Hardbans
CREATE TABLE IF NOT EXISTS guild_hardbans (
    id       SERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id  BIGINT NOT NULL,
    reason   TEXT,
    UNIQUE(guild_id, user_id)
);

-- Custom moderation invoke messages (channel response + DM per action)
CREATE TABLE IF NOT EXISTS guild_invokes (
    id           SERIAL PRIMARY KEY,
    guild_id     BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    action       VARCHAR(20) NOT NULL,
    message_type VARCHAR(10) NOT NULL,
    content      TEXT NOT NULL,
    UNIQUE(guild_id, action, message_type)
);

-- Social feed notifications (YouTube, Twitter, TikTok, etc.)
CREATE TABLE IF NOT EXISTS guild_social_notifications (
    id           SERIAL PRIMARY KEY,
    guild_id     BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    platform     VARCHAR(20) NOT NULL,
    target       VARCHAR(255) NOT NULL,
    channel_id   BIGINT NOT NULL,
    message      TEXT,
    pingable     BOOLEAN DEFAULT FALSE,
    options      JSONB DEFAULT '{}',
    created_at   TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(guild_id, platform, target, channel_id)
);

-- Forcenicks
CREATE TABLE IF NOT EXISTS guild_forcenicks (
    id         SERIAL PRIMARY KEY,
    guild_id   BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id    BIGINT NOT NULL,
    nickname   VARCHAR(32) NOT NULL,
    expires_at TIMESTAMPTZ,
    UNIQUE(guild_id, user_id)
);
ALTER TABLE guild_forcenicks ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ;

-- Scheduled channel nukes
CREATE TABLE IF NOT EXISTS guild_scheduled_nukes (
    id               SERIAL PRIMARY KEY,
    guild_id         BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id       BIGINT NOT NULL,
    next_nuke_at     TIMESTAMPTZ NOT NULL,
    interval_seconds INTEGER DEFAULT 86400,
    nuke_message     TEXT,
    UNIQUE(guild_id, channel_id)
);

-- ----------------------------------------
-- Guild Misc
-- ----------------------------------------

-- Server aliases
CREATE TABLE IF NOT EXISTS guild_aliases (
    id           SERIAL PRIMARY KEY,
    guild_id     BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    alias_name   VARCHAR(50) NOT NULL,
    command_text TEXT NOT NULL,
    UNIQUE(guild_id, alias_name)
);

-- Left members (role save on leave)
CREATE TABLE IF NOT EXISTS guild_left_members (
    id       SERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id  BIGINT NOT NULL,
    roles    BIGINT[],
    left_at  TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(guild_id, user_id)
);

-- Guild name history
CREATE TABLE IF NOT EXISTS guild_name_history (
    id         SERIAL PRIMARY KEY,
    guild_id   BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    old_name   TEXT NOT NULL,
    changed_at TIMESTAMPTZ DEFAULT NOW()
);

-- Text transform (uwu/freaky)
CREATE TABLE IF NOT EXISTS guild_text_transform (
    id             SERIAL PRIMARY KEY,
    guild_id       BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id        BIGINT NOT NULL,
    transform_type VARCHAR(10) NOT NULL,
    expires_at     TIMESTAMPTZ,
    UNIQUE(guild_id, user_id, transform_type)
);
ALTER TABLE guild_text_transform ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ;

-- Music player settings (/music menu)
CREATE TABLE IF NOT EXISTS guild_music (
    guild_id    BIGINT PRIMARY KEY REFERENCES guilds(guild_id) ON DELETE CASCADE,
    dj_role_id  BIGINT,                 -- needed to skip, change volume or edit the queue; NULL = anyone
    volume      INTEGER DEFAULT 100,    -- percent, 0-200
    autoplay    BOOLEAN DEFAULT TRUE,   -- keep playing similar songs when the queue runs out
    max_bitrate BOOLEAN DEFAULT FALSE,  -- raise the voice channel to the server's highest bitrate on join
    artists     JSONB DEFAULT '{}',     -- artist -> times requested here; nudges plain-text searches
    stay_channel_id BIGINT,             -- 24/7: the voice channel the bot stays in (and rejoins after restarts); NULL = off
    player_access VARCHAR(16) DEFAULT 'everyone',  -- who may open the dashboard's Player: everyone, member (7+ days), moderator, owner
    everyone_controls BOOLEAN DEFAULT FALSE  -- anyone in the voice channel may use every control; the DJ role is ignored
);

-- Songs the music player finished, newest kept (the dashboard's Music history); 200 per server
CREATE TABLE IF NOT EXISTS guild_music_history (
    id        BIGSERIAL PRIMARY KEY,
    guild_id  BIGINT NOT NULL,
    title     TEXT NOT NULL,
    artist    TEXT,
    duration  REAL DEFAULT 0,
    artwork   TEXT,
    page_url  TEXT,          -- JioSaavn / SoundCloud page the audio came from (plays it again)
    link      TEXT,          -- Spotify link, when found
    requester BIGINT,        -- who queued it (the bot's own id for autoplay)
    played_at TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_guild_music_history ON guild_music_history (guild_id, played_at DESC);

-- Starboard configuration
CREATE TABLE IF NOT EXISTS guild_starboard (
    guild_id   BIGINT PRIMARY KEY REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id BIGINT,
    threshold  INTEGER DEFAULT 5,
    emoji      TEXT DEFAULT '⭐'
);

-- Starboard messages (tracks which messages are on the starboard)
CREATE TABLE IF NOT EXISTS guild_starboard_messages (
    id                    SERIAL PRIMARY KEY,
    guild_id              BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    original_message_id   BIGINT NOT NULL,
    starboard_message_id  BIGINT NOT NULL,
    reaction_count        INTEGER DEFAULT 0,
    UNIQUE(guild_id, original_message_id)
);

-- Starboard ignored entities (channel, role, member)
CREATE TABLE IF NOT EXISTS guild_starboard_ignores (
    id          SERIAL PRIMARY KEY,
    guild_id    BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    target_type VARCHAR(10) NOT NULL,
    target_id   BIGINT NOT NULL,
    UNIQUE(guild_id, target_type, target_id)
);

-- Clownboard configuration
CREATE TABLE IF NOT EXISTS guild_clownboard (
    guild_id   BIGINT PRIMARY KEY REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id BIGINT,
    threshold  INTEGER DEFAULT 5,
    emoji      TEXT DEFAULT '🤡'
);

-- =========================================================================
-- Ticket System v2 - Comprehensive Ticket Management
-- =========================================================================

-- Server-wide ticket configuration
CREATE TABLE IF NOT EXISTS ticket_config (
    guild_id                BIGINT PRIMARY KEY REFERENCES guilds(guild_id) ON DELETE CASCADE,
    enabled                 BOOLEAN DEFAULT TRUE,
    staff_role_id           BIGINT,                          -- Global ticket staff role
    transcript_channel_id   BIGINT,                          -- Channel for ticket transcripts
    event_log_channel_id    BIGINT,                          -- Channel for ticket event logs
    log_channel_id          BIGINT,                          -- Deprecated alias; prefer transcript_channel_id
    profiles_enabled        BOOLEAN DEFAULT TRUE,            -- Server-wide claim profiles toggle (/ticket profiles)
    next_case_id            INTEGER DEFAULT 1,               -- Guild-wide ticket case counter
    created_at              TIMESTAMPTZ DEFAULT NOW()
);

ALTER TABLE ticket_config ADD COLUMN IF NOT EXISTS next_case_id INTEGER DEFAULT 1;

-- Ticket panels (up to 15 per server)
CREATE TABLE IF NOT EXISTS ticket_panels (
    id                      SERIAL PRIMARY KEY,
    guild_id                BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    name                    TEXT NOT NULL,                   -- Internal panel name
    channel_id              BIGINT,                          -- Channel where panel is posted
    message_id              BIGINT,                          -- Panel message ID
    mode                    TEXT DEFAULT 'button',           -- 'button' or 'dropdown'
    
    -- Behavior
    delete_delay            INTEGER DEFAULT 0,               -- Seconds before deleted ticket channel removed
    maximum_open            INTEGER DEFAULT 5,               -- Max open tickets per member on this panel
    auto_pin_controls       BOOLEAN DEFAULT TRUE,            -- Auto-pin ticket control message
    claims_enabled          BOOLEAN DEFAULT TRUE,            -- Whether staff can claim tickets
    staff_bypass_limit      BOOLEAN DEFAULT FALSE,           -- Global staff role can open past maximum_open
    
    -- Categories
    default_category_id     BIGINT,                          -- Primary category for tickets
    overflow_category_id    BIGINT,                          -- Fallback if default is full
    
    -- Display
    channel_name_format     TEXT DEFAULT 'case',             -- 'case', 'username', or custom template
    case_padding            INTEGER DEFAULT 4,               -- Pads case numbers (7 -> 0007)
    dropdown_placeholder    TEXT,                            -- Placeholder for dropdown mode
    next_case_id            INTEGER DEFAULT 1,               -- Next case number
    
    -- Logging
    log_channel_id          BIGINT,                          -- Panel-specific log channel (overrides global)
    
    -- Messages
    panel_message           TEXT,                            -- Panel message (supports embeds)
    auto_delete_message     TEXT,                            -- Message when auto-delete starts
    log_message             TEXT,                            -- Log of closes and deletes (empty: bloob's log embed)
    log_ping_roles          BOOLEAN DEFAULT FALSE,           -- Role mentions in the Log Message ping
    
    created_at              TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(guild_id, name)
);

CREATE INDEX IF NOT EXISTS idx_ticket_panels_guild ON ticket_panels(guild_id);
CREATE INDEX IF NOT EXISTS idx_ticket_panels_channel ON ticket_panels(channel_id);

-- Ticket options (up to 5 active + 5 standby per panel)
CREATE TABLE IF NOT EXISTS ticket_options (
    id                      SERIAL PRIMARY KEY,
    panel_id                INTEGER NOT NULL REFERENCES ticket_panels(id) ON DELETE CASCADE,
    guild_id                BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    
    -- Basic settings
    label                   TEXT NOT NULL,                   -- Option label
    emoji                   TEXT,                            -- Optional emoji
    description             TEXT,                            -- Dropdown description
    style                   TEXT DEFAULT 'secondary',        -- Button style
    disabled                BOOLEAN DEFAULT FALSE,           -- Prevents opening tickets
    active                  BOOLEAN DEFAULT TRUE,            -- In the panel's current mode (FALSE: saved for the other mode)
    position                INTEGER DEFAULT 0,               -- Order in panel
    
    -- Form
    form_id                 INTEGER,                         -- Optional attached form
    
    -- Categories (per-option overrides)
    category_id             BIGINT,                          -- Optional category override
    claim_category_id       BIGINT,                          -- Category when claimed
    close_category_id       BIGINT,                          -- Category when closed
    
    -- Naming
    channel_name_format     TEXT,                            -- Override panel naming
    claim_rename_template   TEXT,                            -- Rename on claim
    close_rename_template   TEXT,                            -- Rename on close
    
    -- Timers
    inactivity_time         INTEGER,                         -- Seconds before inactivity reminder
    auto_close_after        INTEGER,                         -- Seconds of inactivity before auto-close
    auto_delete_after_close INTEGER,                         -- Seconds after close before auto-delete
    
    -- Permissions - Member
    required_roles          BIGINT[] DEFAULT '{}',           -- Roles required to open
    require_all_roles       BOOLEAN DEFAULT FALSE,           -- Require ALL vs ANY role
    creator_can_close       BOOLEAN DEFAULT TRUE,            -- Creator can close their ticket
    member_permissions      TEXT[] DEFAULT '{attach_files,embed_links}', -- Extra channel permissions for the creator
    close_on_leave          BOOLEAN DEFAULT TRUE,            -- Close the ticket when its creator leaves
    keep_creator_visible    BOOLEAN DEFAULT FALSE,           -- Creator can still read a closed ticket
    keep_greeting           BOOLEAN DEFAULT FALSE,           -- Closing posts under the greeting instead of replacing it
    auto_delete_on_auto_close BOOLEAN DEFAULT FALSE,         -- The Auto-Delete timer also runs on tickets closed automatically
    
    -- Permissions - Support
    support_roles           BIGINT[] DEFAULT '{}',           -- Staff roles for this option
    keep_staff_visible      BOOLEAN DEFAULT FALSE,           -- Keep support visible on claim
    staff_can_speak_claimed BOOLEAN DEFAULT TRUE,            -- Support can speak in claimed tickets
    allow_claim_takeover    BOOLEAN DEFAULT FALSE,           -- Allow reclaiming from trainees
    support_permissions     TEXT[] DEFAULT '{attach_files,embed_links}', -- Extra channel permissions for support roles

    -- Permissions - Trainees
    trainee_roles           BIGINT[] DEFAULT '{}',           -- Trainee roles
    trainees_can_claim      BOOLEAN DEFAULT FALSE,
    trainees_can_close      BOOLEAN DEFAULT FALSE,
    trainees_can_speak      BOOLEAN DEFAULT TRUE,
    keep_trainees_visible   BOOLEAN DEFAULT TRUE,            -- Trainee roles keep seeing claimed tickets
    trainee_permissions     TEXT[] DEFAULT '{}',             -- Extra channel permissions for trainee roles

    -- Thread Mode: tickets open as private threads in thread_channel_id (kept when it's turned off)
    thread_mode             BOOLEAN DEFAULT FALSE,
    thread_channel_id       BIGINT,
    
    -- Button UX (per action)
    claim_button_label      TEXT DEFAULT 'Claim',
    claim_button_emoji      TEXT,
    claim_button_style      TEXT DEFAULT 'secondary',
    claim_reason_popup      BOOLEAN DEFAULT TRUE,
    
    close_button_label      TEXT DEFAULT 'Close',
    close_button_emoji      TEXT,
    close_button_style      TEXT DEFAULT 'secondary',
    close_reason_popup      BOOLEAN DEFAULT TRUE,
    
    reopen_button_label     TEXT DEFAULT 'Reopen',
    reopen_button_emoji     TEXT,
    reopen_button_style     TEXT DEFAULT 'secondary',
    reopen_reason_popup     BOOLEAN DEFAULT TRUE,
    
    delete_button_label     TEXT DEFAULT 'Delete',
    delete_button_emoji     TEXT,
    delete_button_style     TEXT DEFAULT 'secondary',
    keep_open_button_label  TEXT,                            -- Keep Open, on close requests
    keep_open_button_emoji  TEXT,
    keep_open_button_style  TEXT DEFAULT 'secondary',
    delete_reason_popup     BOOLEAN DEFAULT FALSE,
    
    -- Messages
    greeting_message        TEXT,                            -- Sent when ticket opens
    greeting_enabled        BOOLEAN DEFAULT TRUE,
    greeting_dm             TEXT,                            -- DM to the creator when the ticket opens
    greeting_dm_send        BOOLEAN,                         -- Send DM; blank DM reuses the greeting (NULL: send when written)
    claim_message           TEXT,
    claim_enabled           BOOLEAN DEFAULT TRUE,
    move_message            TEXT,
    move_enabled            BOOLEAN DEFAULT TRUE,
    close_message           TEXT,
    close_dm                TEXT,
    close_dm_send           BOOLEAN,                         -- Send DM; blank DM reuses the close message (NULL: send when written)
    close_enabled           BOOLEAN DEFAULT TRUE,
    reopen_message          TEXT,
    reopen_enabled          BOOLEAN DEFAULT TRUE,
    reopen_dm               TEXT,                            -- DM to the creator when the ticket is reopened
    reopen_dm_send          BOOLEAN,                         -- Send DM; blank DM reuses the reopen message (NULL: send when written)
    inactivity_message      TEXT,
    inactivity_enabled      BOOLEAN DEFAULT FALSE,
    inactivity_once         BOOLEAN DEFAULT FALSE,           -- Do Once: count from the opening, replies and reopens don't reset it
    auto_close_message      TEXT,
    autoclose_enabled       BOOLEAN DEFAULT FALSE,
    autoclose_once          BOOLEAN DEFAULT FALSE,           -- Do Once: count from the opening, replies and reopens don't reset it
    auto_delete_message     TEXT,
    autodelete_enabled      BOOLEAN DEFAULT FALSE,
    close_request_message   TEXT,                            -- Sent by /ticket closerequest
    required_roles_message  TEXT,                            -- Ephemeral denial message
    reqroles_enabled        BOOLEAN DEFAULT FALSE,
    ping_roles              TEXT[] DEFAULT '{}',             -- Messages whose role mentions ping (greeting, claim, ...)
    
    created_at              TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_ticket_options_panel ON ticket_options(panel_id);
CREATE INDEX IF NOT EXISTS idx_ticket_options_guild ON ticket_options(guild_id);

-- Ticket forms (up to 25 per server)
CREATE TABLE IF NOT EXISTS ticket_forms (
    id                      SERIAL PRIMARY KEY,
    guild_id                BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    name                    TEXT NOT NULL,                   -- Internal form name
    title                   TEXT NOT NULL,                   -- Modal title
    enabled                 BOOLEAN DEFAULT TRUE,
    filtering_enabled       BOOLEAN DEFAULT FALSE,           -- AutoMod keyword rules check the text answers first
    created_at              TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(guild_id, name)
);

ALTER TABLE ticket_forms ADD COLUMN IF NOT EXISTS enabled BOOLEAN DEFAULT TRUE;

CREATE INDEX IF NOT EXISTS idx_ticket_forms_guild ON ticket_forms(guild_id);

-- Form fields (up to 5 per form)
CREATE TABLE IF NOT EXISTS ticket_form_fields (
    id                      SERIAL PRIMARY KEY,
    form_id                 INTEGER NOT NULL REFERENCES ticket_forms(id) ON DELETE CASCADE,
    field_key               TEXT NOT NULL,                   -- Key for variables
    label                   TEXT NOT NULL,                   -- Display label
    field_type              TEXT NOT NULL,                   -- short_text, long_text, checkbox, select, role_select, user_select, channel_select
    required                BOOLEAN DEFAULT TRUE,
    position                INTEGER DEFAULT 0,
    
    -- Type-specific settings (stored as JSONB)
    settings                JSONB DEFAULT '{}',              -- description, placeholder, min/max length, options, etc.
    
    created_at              TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(form_id, field_key)
);

CREATE INDEX IF NOT EXISTS idx_ticket_form_fields_form ON ticket_form_fields(form_id);

-- Individual tickets
CREATE TABLE IF NOT EXISTS tickets (
    id                      SERIAL PRIMARY KEY,
    guild_id                BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id              BIGINT UNIQUE,                   -- Ticket channel (NULL if deleted)
    panel_id                INTEGER REFERENCES ticket_panels(id) ON DELETE SET NULL,
    option_id               INTEGER REFERENCES ticket_options(id) ON DELETE SET NULL,
    case_id                 INTEGER NOT NULL,                -- Case number
    
    -- Users
    creator_id              BIGINT NOT NULL,
    claimer_id              BIGINT,
    closer_id               BIGINT,
    reopener_id             BIGINT,
    deleter_id              BIGINT,
    
    -- Status
    status                  TEXT DEFAULT 'open',             -- open, closed, deleted
    
    -- Timestamps
    opened_at               TIMESTAMPTZ DEFAULT NOW(),
    claimed_at              TIMESTAMPTZ,
    migrated_at             TIMESTAMPTZ,
    closed_at               TIMESTAMPTZ,
    reopened_at             TIMESTAMPTZ,
    deleted_at              TIMESTAMPTZ,
    last_author_message_at  TIMESTAMPTZ,
    last_inactivity_notice_at TIMESTAMPTZ,
    auto_delete_at          TIMESTAMPTZ,                     -- Scheduled auto-delete time
    controls_message_id     BIGINT,                          -- The message carrying the ticket's buttons
    reopen_category_id      BIGINT,                          -- Category before closing moved it

    -- Close requests (/ticket closerequest; the columns keep the old reminder names)
    remind_count            INTEGER DEFAULT 0,               -- How many close requests were sent
    last_remind_at          TIMESTAMPTZ,                     -- When the last one was sent
    remind_close_at         TIMESTAMPTZ,                     -- When the open request closes the ticket (cleared when the creator replies)
    reminder_staff_id       BIGINT,                          -- Who sent the open request
    close_request_reason    TEXT,
    close_request_message_id BIGINT,                         -- The open request's message (its Close / Keep Open buttons)
    
    -- Reasons
    claim_reason            TEXT,
    migrate_reason          TEXT,
    close_reason            TEXT,
    reopen_reason           TEXT,
    delete_reason           TEXT,
    
    -- Flags
    closed_automatically    BOOLEAN DEFAULT FALSE,
    
    -- Form snapshot
    form_data               JSONB,                           -- Snapshot of submitted form answers
    form_meta               JSONB,                           -- The form and its fields as submitted (id, name, title, submitted_at, fields: label/type/required/raw)
    
    created_at              TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(guild_id, case_id)
);

-- Sync guild counters with existing tickets (runs after tickets exists) (case_id is unique per guild, not per panel)
UPDATE ticket_config tc
SET next_case_id = GREATEST(
    COALESCE(tc.next_case_id, 1),
    COALESCE((SELECT MAX(t.case_id) + 1 FROM tickets t WHERE t.guild_id = tc.guild_id), 1)
);

INSERT INTO ticket_config (guild_id, next_case_id)
SELECT t.guild_id, MAX(t.case_id) + 1
FROM tickets t
LEFT JOIN ticket_config tc ON tc.guild_id = t.guild_id
WHERE tc.guild_id IS NULL
GROUP BY t.guild_id
ON CONFLICT (guild_id) DO NOTHING;

CREATE INDEX IF NOT EXISTS idx_tickets_guild ON tickets(guild_id);
CREATE INDEX IF NOT EXISTS idx_tickets_channel ON tickets(channel_id);
CREATE INDEX IF NOT EXISTS idx_tickets_creator ON tickets(creator_id);
CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets(guild_id, status);
CREATE INDEX IF NOT EXISTS idx_tickets_auto_delete ON tickets(auto_delete_at) WHERE auto_delete_at IS NOT NULL;

-- Ticket messages for transcripts
CREATE TABLE IF NOT EXISTS ticket_messages (
    id                      SERIAL PRIMARY KEY,
    ticket_id               INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    message_id              BIGINT NOT NULL,
    author_id               BIGINT NOT NULL,
    author_name             TEXT NOT NULL,
    author_avatar           TEXT,
    content                 TEXT,
    attachments             JSONB DEFAULT '[]',
    embeds                  JSONB DEFAULT '[]',
    created_at              TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_ticket_messages_ticket ON ticket_messages(ticket_id);

-- Ticket transcripts
CREATE TABLE IF NOT EXISTS ticket_transcripts (
    id                      SERIAL PRIMARY KEY,
    ticket_id               INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    guild_id                BIGINT NOT NULL,
    case_id                 INTEGER NOT NULL,
    url                     TEXT,                            -- Hosted transcript URL
    created_at              TIMESTAMPTZ DEFAULT NOW(),
    expires_at              TIMESTAMPTZ,
    UNIQUE(ticket_id)
);

CREATE INDEX IF NOT EXISTS idx_ticket_transcripts_guild ON ticket_transcripts(guild_id, case_id);

-- Manual ticket access (allow/deny)
CREATE TABLE IF NOT EXISTS ticket_access (
    id                      SERIAL PRIMARY KEY,
    ticket_id               INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    target_id               BIGINT NOT NULL,                 -- User or role ID
    target_type             TEXT NOT NULL,                   -- 'user' or 'role'
    granted_by              BIGINT NOT NULL,
    granted_at              TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(ticket_id, target_id, target_type)
);

CREATE INDEX IF NOT EXISTS idx_ticket_access_ticket ON ticket_access(ticket_id);

-- Ticket blacklist
CREATE TABLE IF NOT EXISTS ticket_blacklist (
    id                      SERIAL PRIMARY KEY,
    guild_id                BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    target_id               BIGINT NOT NULL,                 -- User or role ID
    target_type             TEXT NOT NULL,                   -- 'user' or 'role'
    added_by                BIGINT NOT NULL,
    UNIQUE(guild_id, target_id, target_type)
);

CREATE INDEX IF NOT EXISTS idx_ticket_blacklist_guild ON ticket_blacklist(guild_id);

-- Per-ticket trainee permission overrides
CREATE TABLE IF NOT EXISTS ticket_trainee_overrides (
    id                      SERIAL PRIMARY KEY,
    ticket_id               INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    target_id               BIGINT NOT NULL,
    target_type             TEXT NOT NULL,                   -- 'user' or 'role'
    can_speak               BOOLEAN DEFAULT TRUE,
    can_claim               BOOLEAN DEFAULT FALSE,
    can_close               BOOLEAN DEFAULT FALSE,
    granted_by              BIGINT NOT NULL,
    granted_at              TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(ticket_id, target_id, target_type)
);

CREATE INDEX IF NOT EXISTS idx_ticket_trainee_overrides_ticket ON ticket_trainee_overrides(ticket_id);

-- Claim profiles (/ticket profile): a staff member's own claim category, rename and message.
-- A blank field uses the option's; ignored while ticket_config.profiles_enabled is off.
CREATE TABLE IF NOT EXISTS ticket_profiles (
    guild_id                BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id                 BIGINT NOT NULL,
    claim_category_id       BIGINT,
    claim_rename_template   TEXT,
    claim_message           TEXT,
    updated_at              TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (guild_id, user_id)
);

-- Private staff notes (/ticket notes): 50 per ticket, 1,000 characters each, kept after the ticket is deleted
CREATE TABLE IF NOT EXISTS ticket_notes (
    id                      SERIAL PRIMARY KEY,
    ticket_id               INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    author_id               BIGINT NOT NULL,
    content                 TEXT NOT NULL,
    created_at              TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_ticket_notes_ticket ON ticket_notes(ticket_id);

-- Safe upgrades for existing ticket_config rows (CREATE TABLE IF NOT EXISTS won't add columns)
ALTER TABLE ticket_config ADD COLUMN IF NOT EXISTS transcript_channel_id BIGINT;
ALTER TABLE ticket_config ADD COLUMN IF NOT EXISTS event_log_channel_id BIGINT;
ALTER TABLE ticket_config ADD COLUMN IF NOT EXISTS staff_role_id BIGINT;
-- Copy legacy log dest into transcript when transcript is unset
UPDATE ticket_config
SET transcript_channel_id = log_channel_id
WHERE transcript_channel_id IS NULL AND log_channel_id IS NOT NULL;

-- Safe upgrades for ticket reminders
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS remind_count INTEGER DEFAULT 0;
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS last_remind_at TIMESTAMPTZ;
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS remind_close_at TIMESTAMPTZ;
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS reminder_staff_id BIGINT;
CREATE INDEX IF NOT EXISTS idx_tickets_remind_close ON tickets(remind_close_at) WHERE remind_close_at IS NOT NULL;

-- Spotlight guild scoping upgrade (drop legacy global watches)
ALTER TABLE user_spotlights ADD COLUMN IF NOT EXISTS guild_id BIGINT;
DELETE FROM user_spotlights WHERE guild_id IS NULL;
ALTER TABLE user_spotlights DROP CONSTRAINT IF EXISTS user_spotlights_user_id_keyword_key;
ALTER TABLE user_spotlights DROP CONSTRAINT IF EXISTS user_spotlights_user_id_guild_id_keyword_key;
ALTER TABLE user_spotlights ADD CONSTRAINT user_spotlights_user_id_guild_id_keyword_key UNIQUE (user_id, guild_id, keyword);
ALTER TABLE user_spotlights ALTER COLUMN guild_id SET NOT NULL;

-- =========================================================================
-- Bump Reminder System
-- =========================================================================

CREATE TABLE IF NOT EXISTS guild_bump_reminder (
    guild_id                  BIGINT PRIMARY KEY REFERENCES guilds(guild_id) ON DELETE CASCADE,
    enabled                   BOOLEAN DEFAULT false,
    channel_id                BIGINT,
    thankyou_message          TEXT,
    thankyou_allow_mentions   BOOLEAN DEFAULT false,
    reminder_message          TEXT,
    reminder_allow_mentions   BOOLEAN DEFAULT false,
    last_bumper_id            BIGINT,
    last_bump_time            TIMESTAMPTZ,
    created_at                TIMESTAMPTZ DEFAULT NOW()
);

ALTER TABLE guild_bump_reminder ADD COLUMN IF NOT EXISTS thankyou_allow_mentions BOOLEAN DEFAULT false;
ALTER TABLE guild_bump_reminder ADD COLUMN IF NOT EXISTS reminder_allow_mentions BOOLEAN DEFAULT false;

-- =========================================================================
-- Chat Revive System
-- =========================================================================

-- =========================================================================
-- Server Backup System (User-Owned)
-- =========================================================================

CREATE TABLE IF NOT EXISTS user_backups (
    id          SERIAL PRIMARY KEY,
    user_id     BIGINT NOT NULL REFERENCES system_users(user_id) ON DELETE CASCADE,
    backup_id   TEXT NOT NULL UNIQUE,
    backup_data JSONB NOT NULL,
    created_at  TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(user_id, backup_id)
);

CREATE INDEX IF NOT EXISTS idx_user_backups_user ON user_backups(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_user_backups_id ON user_backups(backup_id);

-- =========================================================================
-- Activity Tracking System (Messages, Voice, Joins)
-- =========================================================================

-- User message activity per channel (for stats tracking)
CREATE TABLE IF NOT EXISTS user_message_activity (
    id               SERIAL PRIMARY KEY,
    user_id          BIGINT NOT NULL REFERENCES system_users(user_id) ON DELETE CASCADE,
    guild_id         BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id       BIGINT NOT NULL,
    message_count    INTEGER DEFAULT 0,
    last_message_at  TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT user_message_activity_unique UNIQUE(user_id, guild_id, channel_id)
);

CREATE INDEX IF NOT EXISTS idx_user_message_activity_guild ON user_message_activity(guild_id, last_message_at DESC);
CREATE INDEX IF NOT EXISTS idx_user_message_activity_user ON user_message_activity(user_id, guild_id);
CREATE INDEX IF NOT EXISTS idx_user_message_activity_channel ON user_message_activity(channel_id, message_count DESC);

-- User voice activity per channel (for stats tracking)
CREATE TABLE IF NOT EXISTS user_voice_activity (
    id             SERIAL PRIMARY KEY,
    user_id        BIGINT NOT NULL REFERENCES system_users(user_id) ON DELETE CASCADE,
    guild_id       BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id     BIGINT NOT NULL,
    total_time     INTEGER DEFAULT 0,
    last_active_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT user_voice_activity_unique UNIQUE(user_id, guild_id, channel_id)
);

CREATE INDEX IF NOT EXISTS idx_user_voice_activity_guild ON user_voice_activity(guild_id, last_active_at DESC);
CREATE INDEX IF NOT EXISTS idx_user_voice_activity_user ON user_voice_activity(user_id, guild_id);
CREATE INDEX IF NOT EXISTS idx_user_voice_activity_channel ON user_voice_activity(channel_id, total_time DESC);

-- Guild member joins (for stats tracking)
CREATE TABLE IF NOT EXISTS guild_member_joins (
    id        SERIAL PRIMARY KEY,
    user_id   BIGINT NOT NULL REFERENCES system_users(user_id) ON DELETE CASCADE,
    guild_id  BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    joined_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_guild_member_joins_guild ON guild_member_joins(guild_id, joined_at DESC);
CREATE INDEX IF NOT EXISTS idx_guild_member_joins_user ON guild_member_joins(user_id, guild_id);

-- Daily aggregated stats for messages
CREATE TABLE IF NOT EXISTS daily_message_activity (
    id             SERIAL PRIMARY KEY,
    guild_id       BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    activity_date  DATE NOT NULL,
    message_count  INTEGER DEFAULT 0,
    updated_at     TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT daily_message_activity_unique UNIQUE(guild_id, activity_date)
);

CREATE INDEX IF NOT EXISTS idx_daily_message_activity ON daily_message_activity(guild_id, activity_date DESC);

-- Hourly messages per user (UTC hour start), for busiest-hours stats
CREATE TABLE IF NOT EXISTS hourly_user_message_activity (
    id             SERIAL PRIMARY KEY,
    user_id        BIGINT NOT NULL REFERENCES system_users(user_id) ON DELETE CASCADE,
    guild_id       BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    activity_hour  TIMESTAMPTZ NOT NULL,
    message_count  INTEGER DEFAULT 0,
    CONSTRAINT hourly_user_message_activity_unique UNIQUE(user_id, guild_id, activity_hour)
);

CREATE INDEX IF NOT EXISTS idx_hourly_user_message_activity ON hourly_user_message_activity(guild_id, activity_hour DESC);

-- Daily aggregated stats for voice
CREATE TABLE IF NOT EXISTS daily_voice_activity (
    id            SERIAL PRIMARY KEY,
    guild_id      BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    activity_date DATE NOT NULL,
    total_seconds INTEGER DEFAULT 0,
    updated_at    TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT daily_voice_activity_unique UNIQUE(guild_id, activity_date)
);

CREATE INDEX IF NOT EXISTS idx_daily_voice_activity ON daily_voice_activity(guild_id, activity_date DESC);

-- Daily aggregated stats for joins
CREATE TABLE IF NOT EXISTS daily_join_activity (
    id            SERIAL PRIMARY KEY,
    guild_id      BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    activity_date DATE NOT NULL,
    join_count    INTEGER DEFAULT 0,
    updated_at    TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT daily_join_activity_unique UNIQUE(guild_id, activity_date)
);

CREATE INDEX IF NOT EXISTS idx_daily_join_activity ON daily_join_activity(guild_id, activity_date DESC);

-- Daily aggregated stats for reactions (guild total)
CREATE TABLE IF NOT EXISTS daily_reaction_activity (
    id             SERIAL PRIMARY KEY,
    guild_id       BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    activity_date  DATE NOT NULL,
    reaction_count INTEGER DEFAULT 0,
    updated_at     TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT daily_reaction_activity_unique UNIQUE(guild_id, activity_date)
);
CREATE INDEX IF NOT EXISTS idx_daily_reaction_activity ON daily_reaction_activity(guild_id, activity_date DESC);

-- Per-user daily reactions (for "top reactors")
CREATE TABLE IF NOT EXISTS daily_user_reaction_activity (
    id             SERIAL PRIMARY KEY,
    user_id        BIGINT NOT NULL REFERENCES system_users(user_id) ON DELETE CASCADE,
    guild_id       BIGINT NOT NULL,
    activity_date  DATE NOT NULL,
    reaction_count INTEGER DEFAULT 0,
    updated_at     TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT daily_user_reaction_activity_unique UNIQUE(user_id, guild_id, activity_date)
);
CREATE INDEX IF NOT EXISTS idx_daily_user_reaction_activity ON daily_user_reaction_activity(guild_id, activity_date DESC);

-- Per-emoji reaction usage (for "top reactions")
CREATE TABLE IF NOT EXISTS guild_reaction_usage (
    id         SERIAL PRIMARY KEY,
    guild_id   BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    emoji      TEXT NOT NULL,
    use_count  INTEGER DEFAULT 0,
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT guild_reaction_usage_unique UNIQUE(guild_id, emoji)
);
CREATE INDEX IF NOT EXISTS idx_guild_reaction_usage ON guild_reaction_usage(guild_id, use_count DESC);

-- Daily aggregated stats per user for messages
CREATE TABLE IF NOT EXISTS daily_user_message_activity (
    id             SERIAL PRIMARY KEY,
    user_id        BIGINT NOT NULL REFERENCES system_users(user_id) ON DELETE CASCADE,
    guild_id       BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    activity_date  DATE NOT NULL,
    message_count  INTEGER DEFAULT 0,
    updated_at     TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT daily_user_message_activity_unique UNIQUE(user_id, guild_id, activity_date)
);

CREATE INDEX IF NOT EXISTS idx_daily_user_message_activity ON daily_user_message_activity(user_id, guild_id, activity_date DESC);

-- Daily aggregated stats per user for voice
CREATE TABLE IF NOT EXISTS daily_user_voice_activity (
    id            SERIAL PRIMARY KEY,
    user_id       BIGINT NOT NULL REFERENCES system_users(user_id) ON DELETE CASCADE,
    guild_id      BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    activity_date DATE NOT NULL,
    total_seconds INTEGER DEFAULT 0,
    updated_at    TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT daily_user_voice_activity_unique UNIQUE(user_id, guild_id, activity_date)
);

CREATE INDEX IF NOT EXISTS idx_daily_user_voice_activity ON daily_user_voice_activity(user_id, guild_id, activity_date DESC);

-- =========================================================================
-- Invite Tracking System
-- =========================================================================

-- Guild invite tracking (snapshot of invites)
CREATE TABLE IF NOT EXISTS guild_invites (
    id         SERIAL PRIMARY KEY,
    guild_id   BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    invite_code TEXT NOT NULL,
    inviter_id BIGINT NOT NULL,
    uses       INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT guild_invites_unique UNIQUE(guild_id, invite_code)
);

CREATE INDEX IF NOT EXISTS idx_guild_invites_guild ON guild_invites(guild_id);
CREATE INDEX IF NOT EXISTS idx_guild_invites_inviter ON guild_invites(inviter_id);

-- Member invite tracking (who invited whom)
CREATE TABLE IF NOT EXISTS member_invites (
    id          SERIAL PRIMARY KEY,
    guild_id    BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id     BIGINT NOT NULL REFERENCES system_users(user_id) ON DELETE CASCADE,
    inviter_id  BIGINT NOT NULL,
    invite_code TEXT,
    joined_at   TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT member_invites_unique UNIQUE(guild_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_member_invites_guild ON member_invites(guild_id, joined_at DESC);
CREATE INDEX IF NOT EXISTS idx_member_invites_inviter ON member_invites(inviter_id, guild_id);
CREATE INDEX IF NOT EXISTS idx_member_invites_user ON member_invites(user_id, guild_id);

-- =========================================================================
-- Boost Tracking System
-- =========================================================================

-- Boost events tracking (gains and losses)
CREATE TABLE IF NOT EXISTS guild_boost_events (
    id         SERIAL PRIMARY KEY,
    guild_id   BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id    BIGINT NOT NULL REFERENCES system_users(user_id) ON DELETE CASCADE,
    event_type TEXT NOT NULL, -- 'gained' or 'lost'
    event_at   TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_guild_boost_events_guild ON guild_boost_events(guild_id, event_at DESC);
CREATE INDEX IF NOT EXISTS idx_guild_boost_events_user ON guild_boost_events(user_id, guild_id);
CREATE INDEX IF NOT EXISTS idx_guild_boost_events_type ON guild_boost_events(guild_id, event_type, event_at DESC);

-- =========================================================================
-- Birthday System
-- =========================================================================

CREATE TABLE IF NOT EXISTS guild_birthday (
    guild_id        BIGINT PRIMARY KEY REFERENCES guilds(guild_id) ON DELETE CASCADE,
    enabled         BOOLEAN DEFAULT false,
    role_id         BIGINT,
    channel_id      BIGINT,
    message         TEXT,
    allow_mentions  BOOLEAN DEFAULT false,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS birthday_dm_log (
    user_id       BIGINT NOT NULL REFERENCES system_users(user_id) ON DELETE CASCADE,
    celebrated_on DATE NOT NULL,
    PRIMARY KEY (user_id, celebrated_on)
);

CREATE TABLE IF NOT EXISTS birthday_guild_log (
    guild_id      BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id       BIGINT NOT NULL REFERENCES system_users(user_id) ON DELETE CASCADE,
    celebrated_on DATE NOT NULL,
    PRIMARY KEY (guild_id, user_id, celebrated_on)
);

CREATE TABLE IF NOT EXISTS birthday_role_grants (
    id         SERIAL PRIMARY KEY,
    guild_id   BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id    BIGINT NOT NULL REFERENCES system_users(user_id) ON DELETE CASCADE,
    role_id    BIGINT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_birthday_role_grants_expires
    ON birthday_role_grants(expires_at);
CREATE INDEX IF NOT EXISTS idx_guild_birthday_enabled
    ON guild_birthday(guild_id) WHERE enabled = TRUE;

-- =========================================================================
-- Phone System (anonymous user/server calls)
-- =========================================================================

CREATE TABLE IF NOT EXISTS phone_users (
    user_id       BIGINT PRIMARY KEY REFERENCES system_users(user_id) ON DELETE CASCADE,
    phone_id      INTEGER NOT NULL UNIQUE,
    username      VARCHAR(32),
    enabled       BOOLEAN DEFAULT TRUE,
    banned        BOOLEAN DEFAULT FALSE,
    ban_reason    TEXT,
    banned_at     TIMESTAMPTZ,
    banned_by     BIGINT,
    last_call_at  TIMESTAMPTZ,
    total_calls   INTEGER DEFAULT 0,
    total_hangups INTEGER DEFAULT 0,
    missed_call   BOOLEAN DEFAULT FALSE,
    created_at    TIMESTAMPTZ DEFAULT NOW(),
    updated_at    TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT phone_users_username_unique UNIQUE (username)
);

-- Backfill columns on existing phone_users tables (created before v2)
ALTER TABLE phone_users ADD COLUMN IF NOT EXISTS enabled BOOLEAN DEFAULT TRUE;
ALTER TABLE phone_users ADD COLUMN IF NOT EXISTS total_calls INTEGER DEFAULT 0;
ALTER TABLE phone_users ADD COLUMN IF NOT EXISTS total_hangups INTEGER DEFAULT 0;
ALTER TABLE phone_users ADD COLUMN IF NOT EXISTS missed_call BOOLEAN DEFAULT FALSE;
ALTER TABLE phone_users ALTER COLUMN enabled SET DEFAULT TRUE;
ALTER TABLE ticket_options ALTER COLUMN reopen_button_style SET DEFAULT 'secondary';
UPDATE phone_users SET total_calls = 0 WHERE total_calls IS NULL;
UPDATE phone_users SET total_hangups = 0 WHERE total_hangups IS NULL;

CREATE INDEX IF NOT EXISTS idx_phone_users_enabled
    ON phone_users(enabled) WHERE enabled = TRUE AND banned = FALSE;
CREATE INDEX IF NOT EXISTS idx_phone_users_banned
    ON phone_users(banned) WHERE banned = TRUE;

CREATE TABLE IF NOT EXISTS guild_phone (
    guild_id   BIGINT PRIMARY KEY REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id BIGINT,
    enabled    BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Backfill columns on existing guild_phone tables (created before v2)
ALTER TABLE guild_phone ADD COLUMN IF NOT EXISTS enabled BOOLEAN DEFAULT FALSE;
UPDATE guild_phone SET enabled = TRUE WHERE channel_id IS NOT NULL AND enabled IS DISTINCT FROM TRUE;

CREATE INDEX IF NOT EXISTS idx_guild_phone_channel
    ON guild_phone(channel_id) WHERE channel_id IS NOT NULL AND enabled = TRUE;

CREATE TABLE IF NOT EXISTS phone_blocks (
    blocker_id BIGINT NOT NULL REFERENCES system_users(user_id) ON DELETE CASCADE,
    blocked_id BIGINT NOT NULL REFERENCES system_users(user_id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (blocker_id, blocked_id),
    CONSTRAINT phone_blocks_no_self CHECK (blocker_id <> blocked_id)
);

CREATE INDEX IF NOT EXISTS idx_phone_blocks_blocked
    ON phone_blocks(blocked_id);

CREATE TABLE IF NOT EXISTS phone_warns (
    id         SERIAL PRIMARY KEY,
    user_id    BIGINT NOT NULL REFERENCES system_users(user_id) ON DELETE CASCADE,
    reason     TEXT NOT NULL,
    warned_by  BIGINT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_phone_warns_user
    ON phone_warns(user_id, created_at DESC);

-- =========================================================================
-- Suggestion System (Bloob support guild)
-- =========================================================================

CREATE TABLE IF NOT EXISTS suggestion_config (
    id               INTEGER PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    channel_id       BIGINT NOT NULL DEFAULT 1555289057779523805,
    threads_enabled  BOOLEAN DEFAULT TRUE,
    updated_at       TIMESTAMPTZ DEFAULT NOW()
);

INSERT INTO suggestion_config (id) VALUES (1) ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS suggestions (
    id               SERIAL PRIMARY KEY,
    author_id        BIGINT NOT NULL,
    command_name     TEXT NOT NULL,
    explanation      TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'pending',  -- pending, approved, rejected
    upvotes           INTEGER NOT NULL DEFAULT 0,
    downvotes         INTEGER NOT NULL DEFAULT 0,
    message_id       BIGINT,
    channel_id       BIGINT,
    reviewed_by      BIGINT,
    reviewed_at      TIMESTAMPTZ,
    created_at       TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_suggestions_status ON suggestions(status);
CREATE INDEX IF NOT EXISTS idx_suggestions_author ON suggestions(author_id);
CREATE INDEX IF NOT EXISTS idx_suggestions_message ON suggestions(message_id);

CREATE TABLE IF NOT EXISTS suggestion_votes (
    suggestion_id    INTEGER NOT NULL REFERENCES suggestions(id) ON DELETE CASCADE,
    user_id          BIGINT NOT NULL,
    vote             SMALLINT NOT NULL CHECK (vote IN (-1, 1)),
    created_at       TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (suggestion_id, user_id)
);

CREATE TABLE IF NOT EXISTS suggestion_blacklist (
    user_id          BIGINT PRIMARY KEY,
    suggestion_id    INTEGER REFERENCES suggestions(id) ON DELETE SET NULL,
    reason           TEXT,
    blacklisted_by   BIGINT,
    created_at       TIMESTAMPTZ DEFAULT NOW()
);

-- ============================================================================
-- ECONOMY INFRASTRUCTURE (ported from Cupi)
-- Gambling economy, inventory upgrades, buffs, bank cards, loans,
-- businesses, player stock market, and the black market.
-- All statements are additive and idempotent (CREATE TABLE / ADD COLUMN /
-- CREATE INDEX IF NOT EXISTS), safe to re-run on every boot.
-- ============================================================================

-- Work: each user's job and shift counters
CREATE TABLE IF NOT EXISTS user_jobs (
    user_id           BIGINT PRIMARY KEY,
    job_id            VARCHAR(50),
    total_shifts      INTEGER NOT NULL DEFAULT 0,
    daily_shifts      INTEGER NOT NULL DEFAULT 0,
    daily_fails       INTEGER NOT NULL DEFAULT 0,
    consecutive_fails INTEGER NOT NULL DEFAULT 0,
    promotions        INTEGER NOT NULL DEFAULT 0,
    work_stars        INTEGER NOT NULL DEFAULT 0,
    last_shift        TIMESTAMPTZ,
    last_fired        TIMESTAMPTZ,
    last_resigned     TIMESTAMPTZ,
    last_day          DATE DEFAULT CURRENT_DATE,
    created_at        TIMESTAMPTZ DEFAULT NOW(),
    updated_at        TIMESTAMPTZ DEFAULT NOW()
);

-- Gambling economy balances (wallet/bank). Referenced by bloob's gambling
-- helpers and the ported EconomyModel. Daily interest + level-reward ledger
-- live here. (This table was previously referenced but never defined.)
CREATE TABLE IF NOT EXISTS user_gambling_economy (
    user_id                BIGINT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    wallet                 BIGINT NOT NULL DEFAULT 0,
    bank                   BIGINT NOT NULL DEFAULT 0,
    bank_capacity          BIGINT NOT NULL DEFAULT 100000,
    created_at             TIMESTAMPTZ DEFAULT NOW(),
    updated_at             TIMESTAMPTZ DEFAULT NOW()
);

-- user_gambling_economy upgrades (idempotent; apply to pre-existing tables)
ALTER TABLE user_gambling_economy ADD COLUMN IF NOT EXISTS bank_capacity BIGINT NOT NULL DEFAULT 100000;
ALTER TABLE user_gambling_economy ALTER COLUMN bank_capacity SET DEFAULT 100000;
ALTER TABLE user_gambling_economy ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ DEFAULT NOW();
ALTER TABLE user_gambling_economy ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT NOW();

-- Economy inventory item updated_at (ported inventory model stamps updated_at)
ALTER TABLE user_economy_items ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT NOW();

-- Active effects & buffs (fake_id, robber_mask, padlock, landmine)
CREATE TABLE IF NOT EXISTS user_active_buffs (
    id         SERIAL PRIMARY KEY,
    user_id    BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    buff_type  VARCHAR(50) NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    target_id  BIGINT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE (user_id, buff_type)
);

-- Business system: licenses, businesses, partners, milestone tasks
CREATE TABLE IF NOT EXISTS user_business_licenses (
    user_id     BIGINT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS businesses (
    id                  SERIAL PRIMARY KEY,
    owner_id            BIGINT NOT NULL UNIQUE REFERENCES users(user_id) ON DELETE CASCADE,
    name                VARCHAR(32) NOT NULL DEFAULT 'My Business',
    has_custom_name     BOOLEAN NOT NULL DEFAULT FALSE,
    tier                VARCHAR(20) NOT NULL,
    level               INTEGER NOT NULL DEFAULT 1,
    total_invested      BIGINT NOT NULL DEFAULT 0,
    last_collected_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    lifetime_earnings   BIGINT NOT NULL DEFAULT 0,
    streak_days         INTEGER NOT NULL DEFAULT 0,
    last_streak_date    DATE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS business_partners (
    business_id         INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    user_id             BIGINT NOT NULL UNIQUE REFERENCES users(user_id) ON DELETE CASCADE,
    cut_percent         INTEGER NOT NULL DEFAULT 10,
    joined_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (business_id, user_id)
);

CREATE TABLE IF NOT EXISTS user_business_tasks (
    user_id             BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    task_id             VARCHAR(50) NOT NULL,
    reward              BIGINT NOT NULL,
    claimed_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, task_id)
);

CREATE TABLE IF NOT EXISTS user_business_work (
    user_id             BIGINT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    last_worked_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Global business level (XP from shifts and revenue claims)
CREATE TABLE IF NOT EXISTS user_business_level (
    user_id             BIGINT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    xp                  BIGINT NOT NULL DEFAULT 0,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Black market: shared item pool + per-user pity counter
CREATE TABLE IF NOT EXISTS market_pool (
    item_id    VARCHAR(50) PRIMARY KEY,
    quantity   INTEGER NOT NULL DEFAULT 0 CHECK (quantity >= 0),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS active_money_drops (
    channel_id BIGINT PRIMARY KEY,
    message_id BIGINT,
    amount     BIGINT NOT NULL,
    dropped_by BIGINT,
    is_manual  BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL
);

-- Guild chat corpus for Markov chain learning
CREATE TABLE IF NOT EXISTS guild_markov_corpus (
    id          BIGSERIAL PRIMARY KEY,
    guild_id    BIGINT NOT NULL,
    content     TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Markov auto-chatter configuration per guild
CREATE TABLE IF NOT EXISTS guild_markov_config (
    guild_id         BIGINT PRIMARY KEY,
    channel_id       BIGINT,
    enabled          BOOLEAN NOT NULL DEFAULT FALSE,
    cooldown_seconds INTEGER NOT NULL DEFAULT 1200,
    reply_enabled    BOOLEAN NOT NULL DEFAULT TRUE,
    reply_chance     DOUBLE PRECISION NOT NULL DEFAULT 0.30,
    last_message_at  TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE guild_markov_config ADD COLUMN IF NOT EXISTS reply_chance DOUBLE PRECISION DEFAULT 0.30;

-- Markov word filter blacklist per guild
CREATE TABLE IF NOT EXISTS guild_markov_filters (
    id         BIGSERIAL PRIMARY KEY,
    guild_id   BIGINT NOT NULL,
    word       VARCHAR(100) NOT NULL,
    added_by   BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(guild_id, word)
);

-- ---------------------------------------------------------------------------
-- Anonymous confessions: one destination per guild, blocks, and durable IDs.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS guild_confession_config (
    guild_id                 BIGINT PRIMARY KEY REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id               BIGINT,
    logs_channel_id          BIGINT,
    message                  TEXT,
    active_button_message_id BIGINT,
    is_enabled               BOOLEAN NOT NULL DEFAULT TRUE,
    anonymous                BOOLEAN NOT NULL DEFAULT FALSE,
    cooldown_minutes         INTEGER NOT NULL DEFAULT 0,
    required_role_id         BIGINT,
    min_member_days          INTEGER NOT NULL DEFAULT 0,
    allow_attachments        BOOLEAN NOT NULL DEFAULT TRUE,
    allow_links              BOOLEAN NOT NULL DEFAULT TRUE,
    allow_mentions           BOOLEAN NOT NULL DEFAULT FALSE,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at               TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS guild_confessions (
    id         BIGSERIAL PRIMARY KEY,
    guild_id   BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id BIGINT NOT NULL,
    message_id BIGINT UNIQUE,
    author_id  BIGINT NOT NULL,
    content    TEXT NOT NULL,
    -- Posted while Anonymous was on, so /confession author won't show who wrote it.
    anonymous  BOOLEAN NOT NULL DEFAULT FALSE,
    -- The number members see (#1, #2, ...), counted per server; id is the global row id.
    number     BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_guild_confessions_number ON guild_confessions(guild_id, number);

CREATE TABLE IF NOT EXISTS guild_confession_blocks (
    guild_id   BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id    BIGINT NOT NULL,
    blocked_by BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS guild_confession_blacklist (
    guild_id   BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    word       TEXT NOT NULL,
    added_by   BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (guild_id, word)
);

-- ---------------------------------------------------------------------------
-- Giveaways
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS guild_giveaways (
    message_id         BIGINT PRIMARY KEY,
    guild_id           BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id         BIGINT NOT NULL,
    host_id            BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    prize              TEXT NOT NULL,
    winners_count      INTEGER NOT NULL DEFAULT 1,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ends_at            TIMESTAMPTZ NOT NULL,
    ended              BOOLEAN NOT NULL DEFAULT FALSE,
    cancelled          BOOLEAN NOT NULL DEFAULT FALSE,
    color              VARCHAR(10),
    image_url          TEXT,
    thumbnail_url      TEXT,
    description        TEXT,
    required_role_ids  BIGINT[] DEFAULT '{}',
    allowed_role_ids   BIGINT[] DEFAULT '{}',
    min_level          INTEGER,
    max_level          INTEGER,
    winner_ids         BIGINT[] DEFAULT '{}',
    emoji              TEXT,
    entry              TEXT,
    message            TEXT,
    end_message        TEXT,
    win_message        TEXT,
    hide_winners       BOOLEAN NOT NULL DEFAULT FALSE,
    award_role_ids     BIGINT[] DEFAULT '{}',
    host_ids           BIGINT[] DEFAULT '{}',
    account_age_days   INTEGER,
    server_stay_days   INTEGER
);

-- The server-wide default for how members enter a giveaway (reaction or button).
CREATE TABLE IF NOT EXISTS guild_giveaway_settings (
    guild_id           BIGINT PRIMARY KEY REFERENCES guilds(guild_id) ON DELETE CASCADE,
    entry              TEXT NOT NULL DEFAULT 'reaction'
);

-- Giveaway presets (up to 10 per server): a giveaway's settings saved to start from.
CREATE TABLE IF NOT EXISTS guild_giveaway_presets (
    id                 SERIAL PRIMARY KEY,
    guild_id           BIGINT NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    name               TEXT NOT NULL,
    enabled            BOOLEAN NOT NULL DEFAULT TRUE,
    prize              TEXT,
    description        TEXT,
    winners            INTEGER NOT NULL DEFAULT 1,
    win_message        TEXT,
    duration           TEXT,
    hide_winners       BOOLEAN NOT NULL DEFAULT FALSE,
    emoji              TEXT,
    entry              TEXT NOT NULL DEFAULT 'default',
    message            TEXT,
    end_message        TEXT,
    color              VARCHAR(10),
    image_url          TEXT,
    thumbnail_url      TEXT,
    min_level          INTEGER,
    max_level          INTEGER,
    account_age_days   INTEGER,
    server_stay_days   INTEGER,
    required_role_ids  BIGINT[] DEFAULT '{}',
    award_role_ids     BIGINT[] DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_guild_giveaway_presets_guild ON guild_giveaway_presets(guild_id);

CREATE TABLE IF NOT EXISTS giveaway_entrants (
    message_id         BIGINT NOT NULL REFERENCES guild_giveaways(message_id) ON DELETE CASCADE,
    user_id            BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    entered_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (message_id, user_id)
);

-- ============================================================================
-- Economy History Ledger (BloobChain) - Immutable public win/loss log
-- ============================================================================
-- Each row is a "block" in a lightweight chain.  previous_hash links to the
-- prior block for the same user, creating a per-user merkle-like chain.
-- The global hash lets anyone verify the entire ledger hasn't been tampered
-- with.  This is a *conceptual* blockchain - no Proof-of-Work, just
-- cryptographic chaining for transparency and fun.
-- ============================================================================

CREATE TABLE IF NOT EXISTS economy_history (
    id              BIGSERIAL PRIMARY KEY,
    user_id         BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    event_type      VARCHAR(32) NOT NULL,
    -- e.g.  'coinflip', 'slots', 'blackjack', 'mines', 'dice',
    --       'work', 'beg', 'crime', 'daily', 'transfer_in', 'transfer_out'
    bet_amount      BIGINT NOT NULL DEFAULT 0,
    payout_amount   BIGINT NOT NULL DEFAULT 0,
    profit          BIGINT NOT NULL DEFAULT 0,
    -- positive = win, negative = loss, 0 = break-even / no-profit
    multiplier      NUMERIC(6, 2) DEFAULT 1.00,
    metadata        JSONB DEFAULT '{}',
    -- extra context:  game choices, mine count, card hands, etc.
    previous_hash   VARCHAR(64) DEFAULT NULL,
    -- SHA-256 of the previous row's block_hash for this user
    block_hash      VARCHAR(64) NOT NULL,
    -- SHA-256( user_id + event_type + payout + profit + timestamp + previous_hash )
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Short numeric transaction code published in BloobChain links (bloob.lol/hash/<code>).
-- It mirrors EconomyModel._tx_code_from_hash: the leading 16 hex chars of block_hash read
-- as an unsigned 64-bit integer, modulo 10^15, zero-padded to 15 digits.  Stored generated
-- so adding the column backfills every existing block and inserts stay index-friendly.
-- Rows whose block_hash is not hex get NULL, which would otherwise abort the ALTER.
ALTER TABLE economy_history ADD COLUMN IF NOT EXISTS tx_code VARCHAR(15)
    GENERATED ALWAYS AS (
        CASE WHEN block_hash ~ '^[0-9a-f]{16}' THEN
            lpad((mod(
                ('x' || substring(block_hash from 1 for 8))::bit(32)::bigint::numeric * 4294967296
              + ('x' || substring(block_hash from 9 for 8))::bit(32)::bigint::numeric,
                1000000000000000::numeric))::text, 15, '0')
        END
    ) STORED;

-- Speed indexes for the public history command
CREATE INDEX IF NOT EXISTS idx_economy_history_user_created
    ON economy_history(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_economy_history_created
    ON economy_history(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_economy_history_event_profit
    ON economy_history(event_type, profit DESC)
    WHERE profit > 0;
CREATE INDEX IF NOT EXISTS idx_economy_history_payout
    ON economy_history(payout_amount DESC)
    WHERE payout_amount > 0;
CREATE INDEX IF NOT EXISTS idx_economy_history_tx_code
    ON economy_history(tx_code);


-- /lastfm (commands/social/lastfm): each linked account and its library, kept the way .fmbot does it.
-- Linking on bloob.lol or with /link lastfm counts too (bloob_status.users.lastfm_user).
CREATE TABLE IF NOT EXISTS lastfm_users (
    user_id          BIGINT PRIMARY KEY,
    username         TEXT NOT NULL,
    playcount        BIGINT NOT NULL DEFAULT 0,
    registered_at    TIMESTAMPTZ,
    indexed_at       TIMESTAMPTZ,
    updated_at       TIMESTAMPTZ,
    last_scrobble_at TIMESTAMPTZ,
    used_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
-- play counts per artist / album / track; key is the lowercased name ("artist\x1fname" for albums and tracks)
CREATE TABLE IF NOT EXISTS lastfm_artists (
    user_id BIGINT NOT NULL REFERENCES lastfm_users(user_id) ON DELETE CASCADE,
    key     TEXT NOT NULL,
    name    TEXT NOT NULL,
    plays   INTEGER NOT NULL,
    PRIMARY KEY (user_id, key)
);
CREATE INDEX IF NOT EXISTS idx_lastfm_artists_key ON lastfm_artists(key, plays DESC);
CREATE TABLE IF NOT EXISTS lastfm_albums (
    user_id    BIGINT NOT NULL REFERENCES lastfm_users(user_id) ON DELETE CASCADE,
    key        TEXT NOT NULL,
    artist_key TEXT NOT NULL,
    artist     TEXT NOT NULL,
    name       TEXT NOT NULL,
    plays      INTEGER NOT NULL,
    PRIMARY KEY (user_id, key)
);
CREATE INDEX IF NOT EXISTS idx_lastfm_albums_artist ON lastfm_albums(user_id, artist_key, plays DESC);
CREATE TABLE IF NOT EXISTS lastfm_tracks (
    user_id    BIGINT NOT NULL REFERENCES lastfm_users(user_id) ON DELETE CASCADE,
    key        TEXT NOT NULL,
    artist_key TEXT NOT NULL,
    artist     TEXT NOT NULL,
    name       TEXT NOT NULL,
    plays      INTEGER NOT NULL,
    PRIMARY KEY (user_id, key)
);
CREATE INDEX IF NOT EXISTS idx_lastfm_tracks_artist ON lastfm_tracks(user_id, artist_key, plays DESC);
-- recent plays: new scrobbles are found by comparing with these
CREATE TABLE IF NOT EXISTS lastfm_plays (
    user_id   BIGINT NOT NULL REFERENCES lastfm_users(user_id) ON DELETE CASCADE,
    played_at TIMESTAMPTZ NOT NULL,
    artist    TEXT NOT NULL,
    album     TEXT NOT NULL DEFAULT '',
    track     TEXT NOT NULL,
    PRIMARY KEY (user_id, played_at)
);
-- /lastfm crowns: per server, each artist's top listener with 30+ plays (the .fmbot rules)
CREATE TABLE IF NOT EXISTS lastfm_crowns (
    id          BIGSERIAL PRIMARY KEY,
    guild_id    BIGINT NOT NULL,
    user_id     BIGINT NOT NULL,
    artist_key  TEXT NOT NULL,
    artist      TEXT NOT NULL,
    start_plays INTEGER NOT NULL,
    plays       INTEGER NOT NULL,
    active      BOOLEAN NOT NULL DEFAULT TRUE,
    seeded      BOOLEAN NOT NULL DEFAULT FALSE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_lastfm_crowns_active ON lastfm_crowns(guild_id, artist_key) WHERE active;
CREATE INDEX IF NOT EXISTS idx_lastfm_crowns_user ON lastfm_crowns(guild_id, user_id) WHERE active;
-- /lastfm config url + vote: album covers people submit (one each per album) and the votes on them
CREATE TABLE IF NOT EXISTS lastfm_artworks (
    id         BIGSERIAL PRIMARY KEY,
    album_key  TEXT NOT NULL,
    artist     TEXT NOT NULL,
    album      TEXT NOT NULL,
    url        TEXT NOT NULL,
    user_id    BIGINT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (album_key, user_id)
);
CREATE TABLE IF NOT EXISTS lastfm_artwork_votes (
    album_key  TEXT NOT NULL,
    user_id    BIGINT NOT NULL,
    artwork_id BIGINT NOT NULL REFERENCES lastfm_artworks(id) ON DELETE CASCADE,
    PRIMARY KEY (album_key, user_id)
);
-- /lastfm now posts with up/down reactions, for /lastfm board server|global
CREATE TABLE IF NOT EXISTS lastfm_np_posts (
    message_id BIGINT PRIMARY KEY,
    guild_id   BIGINT NOT NULL,
    user_id    BIGINT NOT NULL,
    up         TEXT NOT NULL,
    down       TEXT NOT NULL,
    upvotes    INTEGER NOT NULL DEFAULT 0,
    downvotes  INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_lastfm_np_posts_guild ON lastfm_np_posts(guild_id, user_id);
