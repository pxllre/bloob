-- ============================================================================
-- Bloob Bot - PostgreSQL Indexes
-- Optimized for the 3-bounded-context schema
-- ============================================================================

-- ============================================================================
-- SYSTEM CONTEXT
-- ============================================================================

-- Fast blacklist checks (partial index - only blacklisted users)
CREATE INDEX IF NOT EXISTS idx_system_users_blacklisted
    ON system_users(user_id) WHERE is_blacklisted = TRUE;

-- Donators (user-based premium) lookup
CREATE INDEX IF NOT EXISTS idx_user_premium_user
    ON user_premium(user_id);
CREATE INDEX IF NOT EXISTS idx_user_premium_expiry
    ON user_premium(expires_at) WHERE expires_at IS NOT NULL;

-- User premium (server-based premium) lookup
CREATE INDEX IF NOT EXISTS idx_blocked_guilds_guild
    ON blocked_guilds(guild_id);

-- ============================================================================
-- USER CONTEXT
-- ============================================================================

-- Reminder expiry scheduler (O(log n) scan)
CREATE INDEX IF NOT EXISTS idx_user_reminders_expires
    ON user_reminders(expires_at);
CREATE INDEX IF NOT EXISTS idx_user_reminders_user
    ON user_reminders(user_id);

-- Level data per guild (leaderboard queries)
CREATE INDEX IF NOT EXISTS idx_user_level_data_guild
    ON user_level_data(guild_id);
CREATE INDEX IF NOT EXISTS idx_user_level_data_guild_xp
    ON user_level_data(guild_id, xp DESC);

-- Last.fm linked accounts (whoknows / guild scans)
CREATE INDEX IF NOT EXISTS idx_users_lastfm
    ON users(user_id) WHERE lastfm IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_users_lastfm_username
    ON users(lastfm) WHERE lastfm IS NOT NULL;
-- Drives the background "which accounts are stale?" sweep.
CREATE INDEX IF NOT EXISTS idx_users_lastfm_synced_at
    ON users(lastfm_synced_at NULLS FIRST) WHERE lastfm IS NOT NULL;

-- AFK lookups
CREATE INDEX IF NOT EXISTS idx_user_afk_enabled
    ON user_afk(user_id) WHERE enabled = TRUE;

-- Website verification lookups (dashboard access + email search)
CREATE INDEX IF NOT EXISTS idx_user_verifications_email
    ON user_verifications(email) WHERE email IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_user_verifications_dashboard
    ON user_verifications(user_id) WHERE dashboard_access = TRUE;

-- AFK mentions cleanup

-- Spotlight keyword lookups
CREATE INDEX IF NOT EXISTS idx_user_spotlights_user
    ON user_spotlights(user_id);
CREATE INDEX IF NOT EXISTS idx_user_spotlights_guild_keyword
    ON user_spotlights(guild_id, keyword);
CREATE INDEX IF NOT EXISTS idx_user_spotlight_ignores_user
    ON user_spotlight_ignores(user_id);

-- Name history by user
CREATE INDEX IF NOT EXISTS idx_user_name_history_user
    ON user_name_history(user_id);

-- Family lookups (marriage)
CREATE INDEX IF NOT EXISTS idx_user_family_user
    ON user_family(user_id);
CREATE INDEX IF NOT EXISTS idx_user_family_partner
    ON user_family(partner_id);

-- Family parentage / adoption lookups
CREATE INDEX IF NOT EXISTS idx_user_parents_child
    ON user_parents(child_id);
CREATE INDEX IF NOT EXISTS idx_user_parents_parent
    ON user_parents(parent_id);

-- Roleplay stats lookups
CREATE INDEX IF NOT EXISTS idx_user_roleplay_user
    ON user_roleplay_stats(user_id);

-- Gambling economy leaderboard (for richest users query)
CREATE INDEX IF NOT EXISTS idx_user_gambling_economy_total
    ON user_gambling_economy((wallet + bank) DESC) WHERE (wallet + bank) > 0;

-- Gambling cooldowns by user
CREATE INDEX IF NOT EXISTS idx_user_gambling_cooldowns_user
    ON user_gambling_cooldowns(user_id);

-- Gambling daily by user
CREATE INDEX IF NOT EXISTS idx_user_gambling_daily_user
    ON user_gambling_daily(user_id);

-- Gambling items by user

-- XP cooldown checks (last_xp_at for 60-second cooldown)
CREATE INDEX IF NOT EXISTS idx_user_level_data_last_xp
    ON user_level_data(last_xp_at) WHERE last_xp_at IS NOT NULL;

-- ============================================================================
-- GUILD CONTEXT - Feature tables
-- ============================================================================

-- Autoresponders by guild
CREATE INDEX IF NOT EXISTS idx_guild_autoresponders_guild
    ON guild_autoresponders(guild_id);

-- Autoresponder trigger text search (requires pg_trgm extension)
-- Uncomment after running: CREATE EXTENSION IF NOT EXISTS pg_trgm;
-- CREATE INDEX IF NOT EXISTS idx_guild_autoresponders_trigger_gin
--     ON guild_autoresponders USING gin(trigger_text gin_trgm_ops);

-- Autoreacts by guild
CREATE INDEX IF NOT EXISTS idx_guild_autoreacts_guild
    ON guild_autoreacts(guild_id);

-- Welcomes by guild
CREATE INDEX IF NOT EXISTS idx_guild_welcomes_guild
    ON guild_welcomes(guild_id);

-- Leaves by guild
CREATE INDEX IF NOT EXISTS idx_guild_leaves_guild
    ON guild_leaves(guild_id);

-- Boosts by guild
CREATE INDEX IF NOT EXISTS idx_guild_boosts_guild
    ON guild_boosts(guild_id);

-- Booster roles by guild
CREATE INDEX IF NOT EXISTS idx_guild_booster_roles_guild
    ON guild_booster_roles(guild_id);

-- Reaction roles by message (for fast event lookups)
CREATE INDEX IF NOT EXISTS idx_guild_reaction_roles_message
    ON guild_reaction_roles(message_id);
CREATE INDEX IF NOT EXISTS idx_guild_reaction_roles_guild
    ON guild_reaction_roles(guild_id);

-- Button roles by message
CREATE INDEX IF NOT EXISTS idx_guild_button_roles_message
    ON guild_button_roles(message_id);

-- Dropdown roles by message and guild
CREATE INDEX IF NOT EXISTS idx_guild_dropdown_roles_message
    ON guild_dropdown_roles(message_id);
CREATE INDEX IF NOT EXISTS idx_guild_dropdown_roles_guild
    ON guild_dropdown_roles(guild_id);

-- Dropdown settings by message
CREATE INDEX IF NOT EXISTS idx_guild_dropdown_settings_message
    ON guild_dropdown_settings(message_id);

-- Sticky messages by channel (for message event lookups)
CREATE INDEX IF NOT EXISTS idx_guild_sticky_messages_channel
    ON guild_sticky_messages(channel_id);

-- Channel reactions by channel
CREATE INDEX IF NOT EXISTS idx_guild_channel_reactions_channel
    ON guild_channel_reactions(channel_id);

-- POJ channels by guild
CREATE INDEX IF NOT EXISTS idx_guild_poj_channels_guild
    ON guild_poj_channels(guild_id);

-- Voicemaster channels by channel (for voice event lookups)
CREATE INDEX IF NOT EXISTS idx_guild_voicemaster_channels_channel
    ON guild_voicemaster_channels(channel_id);

-- Level rewards by guild
CREATE INDEX IF NOT EXISTS idx_guild_level_rewards_guild
    ON guild_level_rewards(guild_id);

-- ============================================================================
-- GUILD CONTEXT - Moderation
-- ============================================================================

-- Cases per guild (for case list queries)
CREATE INDEX IF NOT EXISTS idx_guild_cases_guild
    ON guild_cases(guild_id);
CREATE INDEX IF NOT EXISTS idx_guild_cases_target
    ON guild_cases(guild_id, target_id);

-- Mutes expiry (for scheduler)
CREATE INDEX IF NOT EXISTS idx_guild_mutes_expires
    ON guild_mutes(expires_at) WHERE expires_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_guild_mutes_guild_user
    ON guild_mutes(guild_id, user_id);

-- Jails expiry (for scheduler)
CREATE INDEX IF NOT EXISTS idx_guild_jails_expires
    ON guild_jails(expires_at) WHERE expires_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_guild_jails_guild_user
    ON guild_jails(guild_id, user_id);

-- Hardbans lookup
CREATE INDEX IF NOT EXISTS idx_guild_invokes_guild
    ON guild_invokes(guild_id);
CREATE INDEX IF NOT EXISTS idx_guild_invokes_guild_action
    ON guild_invokes(guild_id, action);

CREATE INDEX IF NOT EXISTS idx_guild_social_notifications_platform
    ON guild_social_notifications(platform);
CREATE INDEX IF NOT EXISTS idx_guild_social_notifications_guild
    ON guild_social_notifications(guild_id, platform);

CREATE INDEX IF NOT EXISTS idx_guild_hardbans_guild_user
    ON guild_hardbans(guild_id, user_id);

-- Forcenicks lookup
CREATE INDEX IF NOT EXISTS idx_guild_forcenicks_guild_user
    ON guild_forcenicks(guild_id, user_id);

-- Scheduled nukes (for scheduler)
CREATE INDEX IF NOT EXISTS idx_guild_scheduled_nukes_next
    ON guild_scheduled_nukes(next_nuke_at);

-- ============================================================================
-- GUILD CONTEXT - Misc
-- ============================================================================

-- Left members lookup (for role restore on rejoin)
CREATE INDEX IF NOT EXISTS idx_guild_left_members_guild_user
    ON guild_left_members(guild_id, user_id);

-- Guild name history
CREATE INDEX IF NOT EXISTS idx_guild_name_history_guild
    ON guild_name_history(guild_id);

-- Text transform by guild
CREATE INDEX IF NOT EXISTS idx_guild_text_transform_guild_user
    ON guild_text_transform(guild_id, user_id);

-- Security admins/whitelist by guild
CREATE INDEX IF NOT EXISTS idx_guild_security_admins_guild
    ON guild_security_admins(guild_id);
CREATE INDEX IF NOT EXISTS idx_guild_security_whitelist_guild
    ON guild_security_whitelist(guild_id);

-- Disabled commands by guild
CREATE INDEX IF NOT EXISTS idx_guild_disabled_commands_guild
    ON guild_disabled_commands(guild_id);

-- Disabled modules by guild
CREATE INDEX IF NOT EXISTS idx_guild_disabled_modules_guild
    ON guild_disabled_modules(guild_id);

-- Guild aliases by guild
CREATE INDEX IF NOT EXISTS idx_guild_aliases_guild
    ON guild_aliases(guild_id);

-- Starboard lookups
CREATE INDEX IF NOT EXISTS idx_guild_starboard_messages_guild
    ON guild_starboard_messages(guild_id);
CREATE INDEX IF NOT EXISTS idx_guild_starboard_messages_original
    ON guild_starboard_messages(guild_id, original_message_id);
CREATE INDEX IF NOT EXISTS idx_guild_starboard_ignores_guild
    ON guild_starboard_ignores(guild_id);

-- ============================================================================
-- ADDITIONAL PERFORMANCE INDEXES
-- ============================================================================

-- Guild prefix lookups (very frequent - every command)
CREATE INDEX IF NOT EXISTS idx_guilds_prefix
    ON guilds(guild_id, prefix);

-- System user blacklist lookups (security checks on every command)
CREATE INDEX IF NOT EXISTS idx_system_users_blacklist_check
    ON system_users(user_id, is_blacklisted);

-- User AFK lookups by user_id (message events)
CREATE INDEX IF NOT EXISTS idx_user_afk_user
    ON user_afk(user_id);

-- XP cooldown checks (last_xp_at for 60-second cooldown)
CREATE INDEX IF NOT EXISTS idx_user_level_data_last_xp
    ON user_level_data(last_xp_at) WHERE last_xp_at IS NOT NULL;

-- Autoresponder trigger text search (requires pg_trgm extension)
-- Uncomment after running: CREATE EXTENSION IF NOT EXISTS pg_trgm;
-- CREATE INDEX IF NOT EXISTS idx_guild_autoresponders_trigger_gin
--     ON guild_autoresponders USING gin(trigger_text gin_trgm_ops);

-- Button roles by button_id (for interaction lookups)
CREATE INDEX IF NOT EXISTS idx_guild_button_roles_button
    ON guild_button_roles(guild_id, button_id);

-- Button responders by button_id (for interaction lookups)
CREATE INDEX IF NOT EXISTS idx_guild_button_responders_button
    ON guild_button_responders(guild_id, button_id);

-- Reaction roles by emoji (for reaction event lookups)
CREATE INDEX IF NOT EXISTS idx_guild_reaction_roles_emoji
    ON guild_reaction_roles(guild_id, emoji);

-- Guild config lookups (customization queries)
CREATE INDEX IF NOT EXISTS idx_guild_config_guild
    ON guild_config(guild_id);

-- Security config lookups (antinuke checks)
CREATE INDEX IF NOT EXISTS idx_guild_security_guild
    ON guild_security(guild_id);

-- Leveling config lookups (XP gain events)
CREATE INDEX IF NOT EXISTS idx_guild_leveling_guild
    ON guild_leveling(guild_id);

-- Voicemaster config lookups (voice state events)
CREATE INDEX IF NOT EXISTS idx_guild_voicemaster_guild
    ON guild_voicemaster(guild_id);
CREATE INDEX IF NOT EXISTS idx_guild_voicemaster_moderators_guild
    ON guild_voicemaster_moderators(guild_id);

-- Ticket system lookups handled by indexes in scheme.sql (tickets table)

-- Bump reminder lookups
CREATE INDEX IF NOT EXISTS idx_guild_bump_reminder_guild
    ON guild_bump_reminder(guild_id);
CREATE INDEX IF NOT EXISTS idx_guild_bump_reminder_enabled
    ON guild_bump_reminder(guild_id) WHERE enabled = TRUE;

-- Birthday system lookups
CREATE INDEX IF NOT EXISTS idx_birthday_role_grants_expires
    ON birthday_role_grants(expires_at);
CREATE INDEX IF NOT EXISTS idx_guild_birthday_enabled
    ON guild_birthday(guild_id) WHERE enabled = TRUE;

-- ============================================================================
-- ACTIVITY TRACKING INDEXES
-- ============================================================================

-- User message activity indexes (already defined in scheme.sql)
-- CREATE INDEX IF NOT EXISTS idx_user_message_activity_guild ON user_message_activity(guild_id, last_message_at DESC);
-- CREATE INDEX IF NOT EXISTS idx_user_message_activity_user ON user_message_activity(user_id, guild_id);
-- CREATE INDEX IF NOT EXISTS idx_user_message_activity_channel ON user_message_activity(channel_id, message_count DESC);

-- User voice activity indexes (already defined in scheme.sql)
-- CREATE INDEX IF NOT EXISTS idx_user_voice_activity_guild ON user_voice_activity(guild_id, last_active_at DESC);
-- CREATE INDEX IF NOT EXISTS idx_user_voice_activity_user ON user_voice_activity(user_id, guild_id);
-- CREATE INDEX IF NOT EXISTS idx_user_voice_activity_channel ON user_voice_activity(channel_id, total_time DESC);

-- Guild member joins indexes (already defined in scheme.sql)
-- CREATE INDEX IF NOT EXISTS idx_guild_member_joins_guild ON guild_member_joins(guild_id, joined_at DESC);
-- CREATE INDEX IF NOT EXISTS idx_guild_member_joins_user ON guild_member_joins(user_id, guild_id);

-- Daily activity indexes (already defined in scheme.sql)
-- CREATE INDEX IF NOT EXISTS idx_daily_message_activity ON daily_message_activity(guild_id, activity_date DESC);
-- CREATE INDEX IF NOT EXISTS idx_daily_voice_activity ON daily_voice_activity(guild_id, activity_date DESC);
-- CREATE INDEX IF NOT EXISTS idx_daily_join_activity ON daily_join_activity(guild_id, activity_date DESC);

-- Invite tracking indexes (already defined in scheme.sql)
-- CREATE INDEX IF NOT EXISTS idx_guild_invites_guild ON guild_invites(guild_id);
-- CREATE INDEX IF NOT EXISTS idx_guild_invites_inviter ON guild_invites(inviter_id);
-- CREATE INDEX IF NOT EXISTS idx_member_invites_guild ON member_invites(guild_id, joined_at DESC);
-- CREATE INDEX IF NOT EXISTS idx_member_invites_inviter ON member_invites(inviter_id, guild_id);
-- CREATE INDEX IF NOT EXISTS idx_member_invites_user ON member_invites(user_id, guild_id);

-- Boost tracking indexes (already defined in scheme.sql)
-- CREATE INDEX IF NOT EXISTS idx_guild_boost_events_guild ON guild_boost_events(guild_id, event_at DESC);
-- CREATE INDEX IF NOT EXISTS idx_guild_boost_events_user ON guild_boost_events(user_id, guild_id);
-- CREATE INDEX IF NOT EXISTS idx_guild_boost_events_type ON guild_boost_events(guild_id, event_type, event_at DESC);

-- ============================================================================
-- ADDITIONAL RECOMMENDED INDEXES
-- ============================================================================

-- Guild cases by created_at (for ORDER BY created_at DESC queries)
CREATE INDEX IF NOT EXISTS idx_guild_cases_created
    ON guild_cases(guild_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_guild_cases_target_created
    ON guild_cases(guild_id, target_id, created_at DESC);

-- Guild level rewards by level_required (for ORDER BY level_required queries)
CREATE INDEX IF NOT EXISTS idx_guild_level_rewards_level
    ON guild_level_rewards(guild_id, level_required);

-- Guild name history by changed_at (for ORDER BY changed_at DESC queries)
CREATE INDEX IF NOT EXISTS idx_guild_name_history_changed
    ON guild_name_history(guild_id, changed_at DESC);

-- Guild ticket status/message indexes handled by scheme.sql (tickets, ticket_messages)

-- User name history by changed_at (for ORDER BY changed_at DESC queries)
CREATE INDEX IF NOT EXISTS idx_user_name_history_changed
    ON user_name_history(user_id, changed_at DESC);

-- User reminders by expires_at (for scheduler and ORDER BY queries)
CREATE INDEX IF NOT EXISTS idx_user_reminders_user_expires
    ON user_reminders(user_id, expires_at);

-- User gambling economy total wealth (for leaderboard queries)
CREATE INDEX IF NOT EXISTS idx_user_gambling_economy_wealth
    ON user_gambling_economy((wallet + bank) DESC) WHERE (wallet + bank) > 0;

-- User backups by created_at (for ORDER BY created_at DESC queries)
CREATE INDEX IF NOT EXISTS idx_user_backups_created
    ON user_backups(user_id, created_at DESC);

-- Donations by tier (for ORDER BY tier DESC queries)
-- Note: Removed NOW() from predicate as it's not immutable. Filter in application layer instead.
CREATE INDEX IF NOT EXISTS idx_user_premium_tier
    ON user_premium(tier DESC);

-- User voice time leaderboard (for ORDER BY total_time DESC queries)
CREATE INDEX IF NOT EXISTS idx_user_voice_time_leaderboard
    ON user_voice_time(guild_id, total_time DESC) WHERE total_time > 0;

-- ============================================================================
-- ECONOMY INFRASTRUCTURE INDEXES (ported from Cupi)
-- ============================================================================

-- Inventory lookups
CREATE INDEX IF NOT EXISTS idx_user_economy_items_user
    ON user_economy_items(user_id);

-- Active buffs expiry sweeps
CREATE INDEX IF NOT EXISTS idx_user_active_buffs_expires
    ON user_active_buffs(expires_at);

-- Business ownership / membership lookups
CREATE INDEX IF NOT EXISTS idx_businesses_owner
    ON businesses(owner_id);
CREATE INDEX IF NOT EXISTS idx_business_partners_user
    ON business_partners(user_id);
CREATE INDEX IF NOT EXISTS idx_user_business_tasks_user
    ON user_business_tasks(user_id);

-- Black market in-stock pool items
CREATE INDEX IF NOT EXISTS idx_market_pool_quantity
    ON market_pool(quantity) WHERE quantity > 0;

-- Guild Markov corpus index
CREATE INDEX IF NOT EXISTS idx_guild_markov_corpus_guild
    ON guild_markov_corpus(guild_id, id DESC);

-- Guild Markov filter index
CREATE INDEX IF NOT EXISTS idx_guild_markov_filters_guild
    ON guild_markov_filters(guild_id);

-- Anonymous confessions
CREATE INDEX IF NOT EXISTS idx_guild_confessions_guild_id
    ON guild_confessions(guild_id);
CREATE INDEX IF NOT EXISTS idx_guild_confessions_author_id
    ON guild_confessions(guild_id, author_id);
CREATE INDEX IF NOT EXISTS idx_guild_confession_blocks_lookup
    ON guild_confession_blocks(guild_id, user_id);
CREATE INDEX IF NOT EXISTS idx_guild_confession_blacklist_guild_id
    ON guild_confession_blacklist(guild_id);

-- Giveaway active and expiration lookups
CREATE INDEX IF NOT EXISTS idx_guild_giveaways_active
    ON guild_giveaways (guild_id, ends_at ASC)
    WHERE ended = FALSE AND cancelled = FALSE;

CREATE INDEX IF NOT EXISTS idx_guild_giveaways_pending_end
    ON guild_giveaways (ends_at ASC)
    WHERE ended = FALSE AND cancelled = FALSE;

CREATE INDEX IF NOT EXISTS idx_giveaway_entrants_message_id
    ON giveaway_entrants (message_id);

