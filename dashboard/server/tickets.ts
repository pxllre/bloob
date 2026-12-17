import type { Context } from 'hono'
import { getSession } from './auth.ts'
import { pool } from './db.ts'
import { BOT_TOKEN, botGuildIds, canManage, discord, isAdmin, lookup, userGuilds } from './guilds.ts'
import { forgetGuildRow, forgetKeys } from './redis.ts'

// Tickets: complete mapping of /ticket (menu, panels, options, forms, resend, blacklist, list, stats,
// profile, profiles, claim, unclaim, close, closerequest, reopen, delete, reason, transcript, rename,
// move, allow, deny, trainee, notes).
const BOT_API = process.env.BOT_API_URL || 'http://adore:8080'
const BOT_API_TOKEN = process.env.INTERNAL_API_TOKEN || ''
const TEXT = 0, CATEGORY = 4, NEWS = 5, NEWS_THREAD = 10, PUBLIC_THREAD = 11, PRIVATE_THREAD = 12
const SNOWFLAKE = /^\d{17,20}$/

const MAX_PANELS = 15
const MAX_ACTIVE_OPTIONS = 10
const MAX_STANDBY_OPTIONS = 10
const MAX_GUILD_ACTIVE_OPTIONS = 150
const MAX_FORMS = 25
const MAX_FORM_FIELDS = 5
const MAX_SELECT_OPTIONS = 25
const MAX_MESSAGE = 4000
const MAX_DELETE_DELAY = 3600
const MAX_TIMER_SECONDS = 30 * 86400
const MIN_CLOSE_REQUEST_SECONDS = 10 * 60
const PAGE_SIZE = 50

const BUTTON_STYLES = new Set(['primary', 'secondary', 'success', 'danger'])
const TICKET_PERMS = new Set([
  'embed_links',
  'attach_files',
  'add_reactions',
  'use_external_emojis',
  'use_external_stickers',
  'send_voice_messages'
])
const PING_KINDS = new Set([
  'greeting',
  'claim',
  'move',
  'close',
  'closerequest',
  'reopen',
  'autoclose',
  'autodelete',
  'inactivity'
])
const FIELD_TYPES = new Set(['short', 'long', 'checkbox', 'select', 'role_select', 'user_select', 'channel_select'])
const REASON_COLUMNS: Record<string, string> = {
  claim: 'claim_reason',
  close: 'close_reason',
  reopen: 'reopen_reason',
  delete: 'delete_reason',
  move: 'migrate_reason'
}

export const DEFAULT_MESSAGES = {
  panel:
    '{embed}$v{author: Server Support && {guild.icon}}$v{description: Choose an option from the buttons below to open a ticket.\nPlease make sure to have everything ready before opening a ticket.}',
  log: '{embed}$v{title: Ticket #{ticket.case} Closed}$v{description: Closed by {ticket.closer.mention}\nReason: {ticket.reason.closed}\nTranscript: {ticket.transcript.url}}',
  greeting:
    '{embed}$v{author: Ticket Created && {guild.icon}}$v{description: Thanks for opening a ticket. Please describe your issue and/or question in detail and wait for a response.}$v{field: Case: && -# #{ticket.case} && inline}$v{field: Creator: && -# {ticket.author.name} && inline}$v{field: Panel: && -# {ticket.panel.name} && inline}',
  close:
    '{embed}$v{author: Ticket Closed && {guild.icon}}$v{description: This ticket has been closed.}$v{field: Closer: && -# {ticket.closer.name} && inline}$v{field: Reason: && -# {ticket.reason.closed} && inline}',
  reopen:
    '{embed}$v{author: Ticket Reopened && {guild.icon}}$v{description: This ticket has been reopened.}$v{field: By: && -# {ticket.reopener.name} && inline}$v{field: Reason: && -# {ticket.reason.reopened} && inline}',
  claim:
    '{embed}$v{author: Ticket Claimed && {guild.icon}}$v{description: This ticket has been claimed by a staff member.}$v{field: Claimer: && -# {ticket.claimer.name} && inline}$v{field: Reason: && -# {ticket.reason.claimed} && inline}',
  autoclose:
    '{embed}$v{author: Ticket Closed Automatically && {guild.icon}}$v{description: This ticket has been closed automatically due to inactivity.}$v{field: Creator: && -# {ticket.author.name} && inline}$v{field: Auto Close After: && -# {ticket.option.auto_close_after.human} && inline}$v{field: Closed At: && -# {ticket.closed_at} && inline}',
  autodelete:
    '{embed}$v{author: Ticket Scheduled For Deletion && {guild.icon}}$v{description: This ticket will be deleted if it stays closed.}$v{field: Creator: && -# {ticket.author.name} && inline}$v{field: Deletes In: && -# {ticket.auto_delete_after_close.human} && inline}',
  inactivity:
    "{embed}$v{author: Awaiting Your Response && {guild.icon}}$v{description: We haven't heard from you in a while. Send a message to continue this ticket, otherwise it will be closed for inactivity.}$v{field: Creator: && -# {ticket.author.name} && inline}$v{field: Last Message: && -# {ticket.last_author_message_at} && inline}",
  move: '{embed}$v{author: Ticket Moved && {guild.icon}}$v{description: This ticket has been moved.}$v{field: Panel: && -# {ticket.panel.name} && inline}$v{field: Option: && -# {ticket.opened_label} && inline}',
  reqroles:
    "{embed}$v{author: Missing Roles && {guild.icon}}$v{description: You don't have the required roles to open a ticket.}$v{field: Required Roles: && -# {ticket.option.required_roles.mentions} && inline}$v{field: Match: && -# {ticket.option.required_roles.mode} && inline}",
  closerequest:
    "{embed}$v{author: Can We Close This Ticket? && {guild.icon}}$v{description: {ticket.requester.mention} asked to close this ticket. Press Close if you're all set, or Keep Open if you still need help.}$v{field: Reason: && -# {ticket.reason.requested} && inline}$v{field: Closes: && -# {ticket.closes_at} && inline}"
}

export const DEFAULT_BUTTONS = {
  claim: { label: 'Claim', emoji: '📥', style: 'secondary', reasonPopup: true },
  close: { label: 'Close', emoji: '🔒', style: 'secondary', reasonPopup: true },
  delete: { label: 'Delete', emoji: '⛔', style: 'secondary', reasonPopup: false },
  keep_open: { label: 'Keep Open', emoji: '🔓', style: 'secondary' },
  reopen: { label: 'Reopen', emoji: '🔓', style: 'secondary', reasonPopup: true }
}

type Access = { id: string; userId: string; isOwner: boolean; isAdmin: boolean }

async function access(c: Context): Promise<Access | { error: Response }> {
  const session = getSession(c)
  if (!session) return { error: c.json({ error: 'logged_out' }, 401) }
  const id = c.req.param('id') ?? ''
  const [mine, bot] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
  const g = mine.find((x) => x.id === id)
  if (!g || !bot.has(id) || !canManage(g)) return { error: c.json({ error: 'not_found' }, 404) }
  return { id, userId: session.id, isOwner: g.owner, isAdmin: isAdmin(g) }
}

type DiscordChannel = { id: string; name: string; type: number; position: number; parent_id?: string | null }

async function guildChannels(guildId: string) {
  const [list, active] = await Promise.all([
    discord<DiscordChannel[]>(`/guilds/${guildId}/channels`, `Bot ${BOT_TOKEN}`),
    discord<{ threads: DiscordChannel[] }>(`/guilds/${guildId}/threads/active`, `Bot ${BOT_TOKEN}`).catch(() => ({ threads: [] }))
  ])
  const text = list.filter((ch) => ch.type === TEXT || ch.type === NEWS).sort((x, y) => x.position - y.position)
  const categories = list.filter((ch) => ch.type === CATEGORY).sort((x, y) => x.position - y.position)
  const threads = active.threads.filter((t) => t.type === PUBLIC_THREAD || t.type === PRIVATE_THREAD || t.type === NEWS_THREAD)
  return {
    channels: text.map((ch) => ({ id: ch.id, name: ch.name, news: ch.type === NEWS })),
    categories: categories.map((ch) => ({ id: ch.id, name: ch.name })),
    logChannels: [...text, ...threads].map((ch) => ({
      id: ch.id,
      name: ch.name,
      thread: ch.type === PUBLIC_THREAD || ch.type === PRIVATE_THREAD || ch.type === NEWS_THREAD
    }))
  }
}

async function guildRoles(guildId: string) {
  const list = await discord<{ id: string; name: string; color: number; position: number }[]>(`/guilds/${guildId}/roles`, `Bot ${BOT_TOKEN}`)
  return list
    .filter((r) => r.id !== guildId)
    .sort((x, y) => y.position - x.position)
    .map(({ id, name, color }) => ({ id, name, color }))
}

async function ensureGuildRow(guildId: string) {
  const created = await pool.query('INSERT INTO guilds (guild_id) VALUES ($1) ON CONFLICT (guild_id) DO NOTHING', [guildId])
  if (created.rowCount) await forgetGuildRow(guildId)
}

async function ensureTicketConfig(guildId: string) {
  await ensureGuildRow(guildId)
  await pool.query('INSERT INTO ticket_config (guild_id) VALUES ($1) ON CONFLICT (guild_id) DO NOTHING', [guildId])
}

async function botCall(a: Access, c: Context, path: string, body: Record<string, unknown>, timeout = 25_000) {
  if (!BOT_API_TOKEN) return c.json({ error: 'offline' }, 503)
  const res = await fetch(`${BOT_API}/internal/tickets/${a.id}/${path}`, {
    method: 'POST',
    headers: { authorization: `Bearer ${BOT_API_TOKEN}`, 'content-type': 'application/json' },
    body: JSON.stringify({ ...body, user: a.userId }),
    signal: AbortSignal.timeout(timeout)
  }).catch(() => null)
  if (!res) return c.json({ error: 'offline' }, 503)
  return c.json(await res.json().catch(() => ({})), res.status as 200)
}

function decodeJson<T>(val: unknown, fallback: T): T {
  if (val === null || val === undefined) return fallback
  if (typeof val === 'string') {
    try {
      const parsed = JSON.parse(val)
      return typeof parsed === 'string' ? (JSON.parse(parsed) as T) : (parsed as T)
    } catch {
      return fallback
    }
  }
  return val as T
}

export function parseDurationSeconds(raw: string): number | null {
  const s = raw.trim().toLowerCase()
  if (!s) return null
  if (/^\d+$/.test(s)) return Number(s)
  const units: Record<string, number> = { s: 1, m: 60, h: 3600, d: 86400, w: 604800 }
  let total = 0
  let consumed = 0
  for (const m of s.matchAll(/(\d+)\s*([smhdw])/g)) {
    total += Number(m[1]) * units[m[2]]
    consumed += m[0].length
  }
  if (consumed !== s.replace(/\s+/g, '').length) return null
  return total
}

function cleanSnowflake(v: unknown): string | null | undefined {
  if (v === undefined) return undefined
  if (v === null || v === '') return null
  if (typeof v === 'string' && SNOWFLAKE.test(v)) return v
  return undefined
}

function cleanRoleList(v: unknown, max = 10): string[] | null {
  if (!Array.isArray(v)) return null
  const out = [...new Set(v.filter((x): x is string => typeof x === 'string' && SNOWFLAKE.test(x)))].slice(0, max)
  return out
}

function cleanPermList(v: unknown): string[] | null {
  if (!Array.isArray(v)) return null
  return [...new Set(v.filter((x): x is string => typeof x === 'string' && TICKET_PERMS.has(x)))]
}

function cleanText(v: unknown, max: number): string | null | undefined {
  if (v === undefined) return undefined
  if (v === null) return null
  if (typeof v !== 'string') return undefined
  const t = v.trim()
  if (t.length > max) return undefined
  return t || null
}

function slugify(label: string): string {
  const key = label.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '')
  return (key || 'field').slice(0, 50)
}

function mapPanel(r: Record<string, unknown>) {
  return {
    id: Number(r.id),
    name: String(r.name),
    channelId: (r.channel_id as string | null) ?? null,
    messageId: (r.message_id as string | null) ?? null,
    mode: (r.mode as 'button' | 'dropdown') || 'button',
    deleteDelay: Number(r.delete_delay ?? 0),
    maximumOpen: Number(r.maximum_open ?? 5),
    autoPinControls: Boolean(r.auto_pin_controls ?? true),
    claimsEnabled: Boolean(r.claims_enabled ?? true),
    staffBypassLimit: Boolean(r.staff_bypass_limit ?? false),
    defaultCategoryId: (r.default_category_id as string | null) ?? null,
    overflowCategoryId: (r.overflow_category_id as string | null) ?? null,
    channelNameFormat: String(r.channel_name_format || 'case'),
    casePadding: Number(r.case_padding ?? 4),
    dropdownPlaceholder: (r.dropdown_placeholder as string | null) ?? null,
    logChannelId: (r.log_channel_id as string | null) ?? null,
    panelMessage: (r.panel_message as string | null) ?? null,
    autoDeleteMessage: (r.auto_delete_message as string | null) ?? null,
    logMessage: (r.log_message as string | null) ?? null,
    logPingRoles: Boolean(r.log_ping_roles ?? false),
    createdAt: r.created_at
  }
}

function mapOption(r: Record<string, unknown>) {
  const greetingDm = (r.greeting_dm as string | null) ?? null
  const closeDm = (r.close_dm as string | null) ?? null
  const reopenDm = (r.reopen_dm as string | null) ?? null
  return {
    id: Number(r.id),
    panelId: Number(r.panel_id),
    label: String(r.label),
    emoji: (r.emoji as string | null) ?? null,
    description: (r.description as string | null) ?? null,
    style: String(r.style || 'secondary'),
    disabled: Boolean(r.disabled ?? false),
    active: Boolean(r.active ?? true),
    position: Number(r.position ?? 0),
    formId: r.form_id != null ? Number(r.form_id) : null,
    categoryId: (r.category_id as string | null) ?? null,
    claimCategoryId: (r.claim_category_id as string | null) ?? null,
    closeCategoryId: (r.close_category_id as string | null) ?? null,
    channelNameFormat: (r.channel_name_format as string | null) ?? null,
    claimRenameTemplate: (r.claim_rename_template as string | null) ?? null,
    closeRenameTemplate: (r.close_rename_template as string | null) ?? null,
    threadMode: Boolean(r.thread_mode ?? false),
    threadChannelId: r.thread_channel_id != null ? String(r.thread_channel_id) : null,
    inactivityTime: r.inactivity_time != null ? Number(r.inactivity_time) : null,
    autoCloseAfter: r.auto_close_after != null ? Number(r.auto_close_after) : null,
    autoDeleteAfterClose: r.auto_delete_after_close != null ? Number(r.auto_delete_after_close) : null,
    requiredRoles: (r.required_roles as string[] | null) ?? [],
    requireAllRoles: Boolean(r.require_all_roles ?? false),
    creatorCanClose: Boolean(r.creator_can_close ?? true),
    memberPermissions: (r.member_permissions as string[] | null) ?? ['attach_files', 'embed_links'],
    closeOnLeave: Boolean(r.close_on_leave ?? true),
    keepCreatorVisible: Boolean(r.keep_creator_visible ?? false),
    keepGreeting: Boolean(r.keep_greeting ?? false),
    autoDeleteOnAutoClose: Boolean(r.auto_delete_on_auto_close ?? false),
    supportRoles: (r.support_roles as string[] | null) ?? [],
    keepStaffVisible: Boolean(r.keep_staff_visible ?? false),
    staffCanSpeakClaimed: Boolean(r.staff_can_speak_claimed ?? true),
    allowClaimTakeover: Boolean(r.allow_claim_takeover ?? false),
    supportPermissions: (r.support_permissions as string[] | null) ?? ['attach_files', 'embed_links'],
    traineeRoles: (r.trainee_roles as string[] | null) ?? [],
    traineesCanClaim: Boolean(r.trainees_can_claim ?? false),
    traineesCanClose: Boolean(r.trainees_can_close ?? false),
    traineesCanSpeak: Boolean(r.trainees_can_speak ?? true),
    keepTraineesVisible: Boolean(r.keep_trainees_visible ?? true),
    traineePermissions: (r.trainee_permissions as string[] | null) ?? [],
    buttons: {
      claim: {
        label: (r.claim_button_label as string | null) || DEFAULT_BUTTONS.claim.label,
        emoji: (r.claim_button_emoji as string | null) ?? DEFAULT_BUTTONS.claim.emoji,
        style: (r.claim_button_style as string | null) || DEFAULT_BUTTONS.claim.style,
        reasonPopup: Boolean(r.claim_reason_popup ?? true)
      },
      close: {
        label: (r.close_button_label as string | null) || DEFAULT_BUTTONS.close.label,
        emoji: (r.close_button_emoji as string | null) ?? DEFAULT_BUTTONS.close.emoji,
        style: (r.close_button_style as string | null) || DEFAULT_BUTTONS.close.style,
        reasonPopup: Boolean(r.close_reason_popup ?? true)
      },
      delete: {
        label: (r.delete_button_label as string | null) || DEFAULT_BUTTONS.delete.label,
        emoji: (r.delete_button_emoji as string | null) ?? DEFAULT_BUTTONS.delete.emoji,
        style: (r.delete_button_style as string | null) || DEFAULT_BUTTONS.delete.style,
        reasonPopup: Boolean(r.delete_reason_popup ?? false)
      },
      keep_open: {
        label: (r.keep_open_button_label as string | null) || DEFAULT_BUTTONS.keep_open.label,
        emoji: (r.keep_open_button_emoji as string | null) ?? DEFAULT_BUTTONS.keep_open.emoji,
        style: (r.keep_open_button_style as string | null) || DEFAULT_BUTTONS.keep_open.style
      },
      reopen: {
        label: (r.reopen_button_label as string | null) || DEFAULT_BUTTONS.reopen.label,
        emoji: (r.reopen_button_emoji as string | null) ?? DEFAULT_BUTTONS.reopen.emoji,
        style: (r.reopen_button_style as string | null) || DEFAULT_BUTTONS.reopen.style,
        reasonPopup: Boolean(r.reopen_reason_popup ?? true)
      }
    },
    messages: {
      greeting: (r.greeting_message as string | null) ?? null,
      greetingDm,
      greetingDmSend: r.greeting_dm_send === null || r.greeting_dm_send === undefined ? Boolean(greetingDm) : Boolean(r.greeting_dm_send),
      claim: (r.claim_message as string | null) ?? null,
      move: (r.move_message as string | null) ?? null,
      close: (r.close_message as string | null) ?? null,
      closeDm,
      closeDmSend: r.close_dm_send === null || r.close_dm_send === undefined ? Boolean(closeDm) : Boolean(r.close_dm_send),
      reopen: (r.reopen_message as string | null) ?? null,
      reopenDm,
      reopenDmSend: r.reopen_dm_send === null || r.reopen_dm_send === undefined ? Boolean(reopenDm) : Boolean(r.reopen_dm_send),
      closerequest: (r.close_request_message as string | null) ?? null,
      autoclose: (r.auto_close_message as string | null) ?? null,
      autocloseEnabled: Boolean(r.autoclose_enabled ?? false),
      autocloseOnce: Boolean(r.autoclose_once ?? false),
      autodelete: (r.auto_delete_message as string | null) ?? null,
      autodeleteEnabled: Boolean(r.autodelete_enabled ?? false),
      inactivity: (r.inactivity_message as string | null) ?? null,
      inactivityEnabled: Boolean(r.inactivity_enabled ?? false),
      inactivityOnce: Boolean(r.inactivity_once ?? false),
      reqroles: (r.required_roles_message as string | null) ?? null,
      reqrolesEnabled: Boolean(r.reqroles_enabled ?? false),
      pingRoles: (r.ping_roles as string[] | null) ?? []
    }
  }
}

// =============================================================================
// Bootstrap GET /api/guilds/:id/tickets
// =============================================================================

export async function getTickets(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const { id } = a

    const [cfgRes, panelsRes, optionsRes, formsRes, fieldsRes, blRes, statsRes, ch, roles] = await Promise.all([
      pool.query(
        `SELECT enabled, staff_role_id::text, transcript_channel_id::text, event_log_channel_id::text,
                profiles_enabled, next_case_id
         FROM ticket_config WHERE guild_id = $1`,
        [id]
      ),
      pool.query(
        `SELECT id, name, channel_id::text, message_id::text, mode,
                delete_delay, maximum_open, auto_pin_controls, claims_enabled, staff_bypass_limit,
                default_category_id::text, overflow_category_id::text,
                channel_name_format, case_padding, dropdown_placeholder,
                log_channel_id::text, panel_message, auto_delete_message, log_message, log_ping_roles, created_at
         FROM ticket_panels WHERE guild_id = $1 ORDER BY created_at ASC, id ASC`,
        [id]
      ),
      pool.query(
        `SELECT id, panel_id, label, emoji, description, style, disabled, active, position, form_id,
                category_id::text, claim_category_id::text, close_category_id::text,
                channel_name_format, claim_rename_template, close_rename_template,
                inactivity_time, auto_close_after, auto_delete_after_close,
                required_roles::text[], require_all_roles, creator_can_close, member_permissions,
                close_on_leave, keep_creator_visible, keep_greeting, auto_delete_on_auto_close,
                support_roles::text[], keep_staff_visible, staff_can_speak_claimed, allow_claim_takeover, support_permissions,
                trainee_roles::text[], trainees_can_claim, trainees_can_close, trainees_can_speak, keep_trainees_visible, trainee_permissions,
                claim_button_label, claim_button_emoji, claim_button_style, claim_reason_popup,
                close_button_label, close_button_emoji, close_button_style, close_reason_popup,
                reopen_button_label, reopen_button_emoji, reopen_button_style, reopen_reason_popup,
                delete_button_label, delete_button_emoji, delete_button_style, delete_reason_popup,
                keep_open_button_label, keep_open_button_emoji, keep_open_button_style,
                greeting_message, greeting_dm, greeting_dm_send,
                claim_message, move_message,
                close_message, close_dm, close_dm_send,
                reopen_message, reopen_dm, reopen_dm_send,
                inactivity_message, inactivity_enabled, inactivity_once,
                auto_close_message, autoclose_enabled, autoclose_once,
                auto_delete_message, autodelete_enabled,
                close_request_message, required_roles_message, reqroles_enabled, ping_roles
         FROM ticket_options WHERE guild_id = $1 ORDER BY position ASC, created_at ASC, id ASC`,
        [id]
      ),
      pool.query(
        `SELECT id, name, title, enabled, filtering_enabled, created_at
         FROM ticket_forms WHERE guild_id = $1 ORDER BY created_at ASC, id ASC`,
        [id]
      ),
      pool.query(
        `SELECT f.id, f.form_id, f.field_key, f.label, f.field_type, f.required, f.position, f.settings
         FROM ticket_form_fields f
         JOIN ticket_forms tf ON tf.id = f.form_id
         WHERE tf.guild_id = $1
         ORDER BY f.position ASC, f.id ASC`,
        [id]
      ),
      pool.query<{ id: number; target_id: string; target_type: 'user' | 'role'; added_by: string }>(
        `SELECT id, target_id::text, target_type, added_by::text
         FROM ticket_blacklist WHERE guild_id = $1 ORDER BY id DESC`,
        [id]
      ),
      pool.query<{ total: number; open: number; closed: number; deleted: number }>(
        `SELECT COUNT(*)::int AS total,
                COUNT(*) FILTER (WHERE status = 'open')::int AS open,
                COUNT(*) FILTER (WHERE status = 'closed' OR closed_at IS NOT NULL)::int AS closed,
                COUNT(*) FILTER (WHERE status = 'deleted')::int AS deleted
         FROM tickets WHERE guild_id = $1`,
        [id]
      ),
      guildChannels(id),
      guildRoles(id)
    ])

    const cfg = cfgRes.rows[0]
    const panels = panelsRes.rows.map(mapPanel)
    const options = optionsRes.rows.map(mapOption)

    const fieldsByForm: Record<number, unknown[]> = {}
    for (const r of fieldsRes.rows) {
      const fid = Number(r.form_id)
      ;(fieldsByForm[fid] ??= []).push({
        id: Number(r.id),
        formId: fid,
        fieldKey: String(r.field_key),
        label: String(r.label),
        fieldType: String(r.field_type || 'short'),
        required: Boolean(r.required ?? true),
        position: Number(r.position ?? 0),
        settings: decodeJson<Record<string, unknown>>(r.settings, {})
      })
    }

    const forms = formsRes.rows.map((r) => ({
      id: Number(r.id),
      name: String(r.name),
      title: String(r.title),
      enabled: Boolean(r.enabled ?? true),
      filteringEnabled: Boolean(r.filtering_enabled ?? false),
      fields: fieldsByForm[Number(r.id)] ?? [],
      createdAt: r.created_at
    }))

    const userIds = blRes.rows.flatMap((r) => (r.target_type === 'user' ? [r.target_id, r.added_by] : [r.added_by]))
    const people = userIds.length ? await lookup(id, [...new Set(userIds)]) : new Map()
    const roleMap = new Map(roles.map((r) => [r.id, r]))
    const userOf = (uid: string) => {
      const p = people.get(uid)
      return p ? { id: p.id, name: p.name, avatar: p.avatar } : { id: uid, name: 'Unknown member', avatar: null }
    }

    const blacklist = blRes.rows.map((r) => ({
      id: Number(r.id),
      targetId: r.target_id,
      targetType: r.target_type,
      user: r.target_type === 'user' ? userOf(r.target_id) : null,
      role: r.target_type === 'role' ? roleMap.get(r.target_id) ?? { id: r.target_id, name: 'Deleted role', color: 0 } : null,
      addedBy: userOf(r.added_by)
    }))

    return c.json({
      config: {
        enabled: cfg ? Boolean(cfg.enabled) : true,
        staffRoleId: cfg?.staff_role_id ?? null,
        transcriptChannelId: cfg?.transcript_channel_id ?? null,
        eventLogChannelId: cfg?.event_log_channel_id ?? null,
        profilesEnabled: cfg ? Boolean(cfg.profiles_enabled ?? true) : true,
        nextCaseId: cfg ? Number(cfg.next_case_id ?? 1) : 1
      },
      stats: statsRes.rows[0] ?? { total: 0, open: 0, closed: 0, deleted: 0 },
      panels,
      options,
      forms,
      blacklist,
      channels: ch.channels,
      categories: ch.categories,
      logChannels: ch.logChannels,
      roles,
      defaults: { messages: DEFAULT_MESSAGES, buttons: DEFAULT_BUTTONS },
      isAdmin: a.isAdmin,
      isOwner: a.isOwner,
      userId: a.userId
    })
  } catch (err) {
    console.error('[dashboard] tickets load failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

// =============================================================================
// Server Config & Blacklist
// =============================================================================

export async function saveTicketConfig(c: Context) {
  const body = await c.req.json<Record<string, unknown>>().catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const patch: Record<string, unknown> = {}

    if (typeof body.enabled === 'boolean') patch.enabled = body.enabled

    if (body.profilesEnabled !== undefined) {
      if (!a.isAdmin) return c.json({ error: 'admin_only' }, 403)
      if (typeof body.profilesEnabled !== 'boolean') return c.json({ error: 'bad_request' }, 400)
      patch.profiles_enabled = body.profilesEnabled
    }

    if (body.staffRoleId !== undefined) {
      const rid = cleanSnowflake(body.staffRoleId)
      if (rid === undefined) return c.json({ error: 'bad_role' }, 400)
      if (rid) {
        if (rid === a.id) return c.json({ error: 'bad_role' }, 400)
        const roles = await guildRoles(a.id)
        if (!roles.some((r) => r.id === rid)) return c.json({ error: 'bad_role' }, 400)
      }
      patch.staff_role_id = rid
    }

    const cols = Object.keys(patch)
    if (!cols.length) return c.json({ error: 'bad_request' }, 400)
    await ensureTicketConfig(a.id)
    const sets = cols.map((col, i) => `${col} = $${i + 2}`).join(', ')
    await pool.query(`UPDATE ticket_config SET ${sets} WHERE guild_id = $1`, [a.id, ...Object.values(patch)])
    return c.json({ ok: true })
  } catch (err) {
    console.error('[dashboard] ticket config save failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function setTicketConfigChannel(c: Context) {
  const body = await c.req.json<{ kind?: string; channel?: string | null }>().catch(() => null)
  if (!body || (body.kind !== 'transcript' && body.kind !== 'logs')) return c.json({ error: 'bad_request' }, 400)
  if (body.channel !== null && body.channel !== undefined && typeof body.channel !== 'string') {
    return c.json({ error: 'bad_request' }, 400)
  }
  const a = await access(c)
  if ('error' in a) return a.error
  if (!body.channel) {
    await ensureTicketConfig(a.id)
    const col = body.kind === 'transcript' ? 'transcript_channel_id' : 'event_log_channel_id'
    await pool.query(`UPDATE ticket_config SET ${col} = NULL WHERE guild_id = $1`, [a.id])
    return c.json({ ok: true, channelId: null })
  }
  if (!SNOWFLAKE.test(body.channel)) return c.json({ error: 'bad_channel' }, 400)
  return botCall(a, c, 'config/channel', { kind: body.kind, channel: body.channel })
}

export async function saveTicketBlacklist(c: Context) {
  const body = await c.req.json<Record<string, unknown>>().catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    if (body.add && typeof body.add === 'object') {
      const { targetId, targetType } = body.add as { targetId?: unknown; targetType?: unknown }
      if (typeof targetId !== 'string' || !SNOWFLAKE.test(targetId) || (targetType !== 'user' && targetType !== 'role')) {
        return c.json({ error: 'bad_request' }, 400)
      }
      if (targetType === 'role' && targetId === a.id) return c.json({ error: 'bad_role' }, 400)
      await ensureGuildRow(a.id)
      const res = await pool.query(
        `INSERT INTO ticket_blacklist (guild_id, target_id, target_type, added_by)
         VALUES ($1, $2, $3, $4) ON CONFLICT (guild_id, target_id, target_type) DO NOTHING`,
        [a.id, targetId, targetType, a.userId]
      )
      if (!res.rowCount) return c.json({ error: 'already_blacklisted' }, 409)
      return c.json({ ok: true })
    }
    if (body.remove && typeof body.remove === 'object') {
      const { targetId, targetType } = body.remove as { targetId?: unknown; targetType?: unknown }
      if (typeof targetId !== 'string' || !SNOWFLAKE.test(targetId) || (targetType !== 'user' && targetType !== 'role')) {
        return c.json({ error: 'bad_request' }, 400)
      }
      await pool.query('DELETE FROM ticket_blacklist WHERE guild_id = $1 AND target_id = $2 AND target_type = $3', [
        a.id,
        targetId,
        targetType
      ])
      return c.json({ ok: true })
    }
    return c.json({ error: 'bad_request' }, 400)
  } catch (err) {
    console.error('[dashboard] ticket blacklist save failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

// =============================================================================
// Panels CRUD + Send/Resend
// =============================================================================

export async function createTicketPanel(c: Context) {
  const body = await c.req.json<Record<string, unknown>>().catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const name = typeof body.name === 'string' ? body.name.trim() : ''
    if (!name || name.length > 100) return c.json({ error: 'bad_panel_name' }, 400)
    const mode = body.mode === 'dropdown' ? 'dropdown' : 'button'
    const channelId = cleanSnowflake(body.channelId)
    if (body.channelId !== undefined && channelId === undefined) return c.json({ error: 'bad_channel' }, 400)

    await ensureGuildRow(a.id)
    const [countRes, dupRes] = await Promise.all([
      pool.query<{ n: number }>('SELECT COUNT(*)::int AS n FROM ticket_panels WHERE guild_id = $1', [a.id]),
      pool.query('SELECT 1 FROM ticket_panels WHERE guild_id = $1 AND LOWER(name) = LOWER($2)', [a.id, name])
    ])
    if ((countRes.rows[0]?.n ?? 0) >= MAX_PANELS) return c.json({ error: 'panel_limit' }, 409)
    if (dupRes.rowCount) return c.json({ error: 'panel_exists' }, 409)

    const { rows } = await pool.query<{ id: number }>(
      `INSERT INTO ticket_panels (guild_id, name, mode, channel_id)
       VALUES ($1, $2, $3, $4) RETURNING id`,
      [a.id, name, mode, channelId ?? null]
    )
    return c.json({ ok: true, id: Number(rows[0].id) })
  } catch (err) {
    console.error('[dashboard] ticket panel create failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function updateTicketPanel(c: Context) {
  const body = await c.req.json<Record<string, unknown>>().catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const panelId = Number(c.req.param('panelId'))
    if (!Number.isInteger(panelId) || panelId <= 0) return c.json({ error: 'bad_request' }, 400)

    const existing = await pool.query<{ id: number; name: string; mode: string }>(
      'SELECT id, name, mode FROM ticket_panels WHERE id = $1 AND guild_id = $2',
      [panelId, a.id]
    )
    const cur = existing.rows[0]
    if (!cur) return c.json({ error: 'not_found' }, 404)

    const patch: Record<string, unknown> = {}

    if (body.name !== undefined) {
      const name = typeof body.name === 'string' ? body.name.trim() : ''
      if (!name || name.length > 100) return c.json({ error: 'bad_panel_name' }, 400)
      if (name.toLowerCase() !== cur.name.toLowerCase()) {
        const dup = await pool.query('SELECT 1 FROM ticket_panels WHERE guild_id = $1 AND LOWER(name) = LOWER($2) AND id <> $3', [
          a.id,
          name,
          panelId
        ])
        if (dup.rowCount) return c.json({ error: 'panel_exists' }, 409)
      }
      patch.name = name
    }

    if (body.mode !== undefined) {
      if (body.mode !== 'button' && body.mode !== 'dropdown') return c.json({ error: 'bad_request' }, 400)
      patch.mode = body.mode
    }

    if (body.deleteDelay !== undefined) {
      const secs =
        typeof body.deleteDelay === 'number'
          ? body.deleteDelay
          : typeof body.deleteDelay === 'string'
            ? parseDurationSeconds(body.deleteDelay)
            : null
      if (secs === null || !Number.isInteger(secs) || secs < 0 || secs > MAX_DELETE_DELAY) {
        return c.json({ error: 'bad_delete_delay' }, 400)
      }
      patch.delete_delay = secs
    }

    if (body.maximumOpen !== undefined) {
      const n = Number(body.maximumOpen)
      if (!Number.isInteger(n) || n < 1 || n > 25) return c.json({ error: 'bad_max_open' }, 400)
      patch.maximum_open = n
    }

    if (typeof body.autoPinControls === 'boolean') patch.auto_pin_controls = body.autoPinControls
    if (typeof body.claimsEnabled === 'boolean') patch.claims_enabled = body.claimsEnabled
    if (typeof body.staffBypassLimit === 'boolean') patch.staff_bypass_limit = body.staffBypassLimit

    for (const [k, col] of [
      ['defaultCategoryId', 'default_category_id'],
      ['overflowCategoryId', 'overflow_category_id'],
      ['logChannelId', 'log_channel_id'],
      ['channelId', 'channel_id']
    ] as const) {
      if (body[k] !== undefined) {
        const cid = cleanSnowflake(body[k])
        if (cid === undefined) return c.json({ error: 'bad_channel' }, 400)
        patch[col] = cid
      }
    }

    if (body.channelNameFormat !== undefined) {
      const fmt = cleanText(body.channelNameFormat, 100)
      if (fmt === undefined) return c.json({ error: 'too_long' }, 400)
      patch.channel_name_format = fmt || 'case'
    }

    if (body.casePadding !== undefined) {
      const n = Number(body.casePadding)
      if (!Number.isInteger(n) || n < 0 || n > 10) return c.json({ error: 'bad_padding' }, 400)
      patch.case_padding = n
    }

    if (body.dropdownPlaceholder !== undefined) {
      const ph = cleanText(body.dropdownPlaceholder, 150)
      if (ph === undefined) return c.json({ error: 'too_long' }, 400)
      patch.dropdown_placeholder = ph
    }

    if (body.panelMessage !== undefined) {
      const msg = cleanText(body.panelMessage, MAX_MESSAGE)
      if (msg === undefined) return c.json({ error: 'too_long' }, 400)
      patch.panel_message = msg && msg !== DEFAULT_MESSAGES.panel.trim() ? msg : null
    }

    if (body.logMessage !== undefined) {
      const msg = cleanText(body.logMessage, MAX_MESSAGE)
      if (msg === undefined) return c.json({ error: 'too_long' }, 400)
      patch.log_message = msg
    }

    if (body.autoDeleteMessage !== undefined) {
      const msg = cleanText(body.autoDeleteMessage, MAX_MESSAGE)
      if (msg === undefined) return c.json({ error: 'too_long' }, 400)
      patch.auto_delete_message = msg && msg !== DEFAULT_MESSAGES.autodelete.trim() ? msg : null
    }

    if (typeof body.logPingRoles === 'boolean') patch.log_ping_roles = body.logPingRoles

    const cols = Object.keys(patch)
    if (!cols.length) return c.json({ error: 'bad_request' }, 400)
    const sets = cols.map((col, i) => `${col} = $${i + 2}`).join(', ')
    await pool.query(`UPDATE ticket_panels SET ${sets} WHERE id = $1`, [panelId, ...Object.values(patch)])

    // Swap active/standby options when panel mode changes (matches PanelDisplayModal)
    const switched = patch.mode !== undefined && patch.mode !== cur.mode
    if (switched) {
      await pool.query('UPDATE ticket_options SET active = NOT active WHERE panel_id = $1', [panelId])
    }
    return c.json({ ok: true, modeSwitched: switched })
  } catch (err) {
    console.error('[dashboard] ticket panel update failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function deleteTicketPanel(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const panelId = Number(c.req.param('panelId'))
    if (!Number.isInteger(panelId) || panelId <= 0) return c.json({ error: 'bad_request' }, 400)
    const res = await pool.query('DELETE FROM ticket_panels WHERE id = $1 AND guild_id = $2', [panelId, a.id])
    if (!res.rowCount) return c.json({ error: 'not_found' }, 404)
    return c.json({ ok: true })
  } catch (err) {
    console.error('[dashboard] ticket panel delete failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function sendTicketPanel(c: Context) {
  const body = await c.req.json<{ channelId?: string }>().catch(() => null)
  const a = await access(c)
  if ('error' in a) return a.error
  const panelId = Number(c.req.param('panelId'))
  if (!Number.isInteger(panelId) || panelId <= 0) return c.json({ error: 'bad_request' }, 400)
  const ch = body?.channelId
  if (!ch || !SNOWFLAKE.test(ch)) return c.json({ error: 'bad_channel' }, 400)
  return botCall(a, c, `panels/${panelId}/send`, { channel: ch })
}

// =============================================================================
// Options CRUD, Convert & Reorder
// =============================================================================

export async function createTicketOption(c: Context) {
  const body = await c.req.json<Record<string, unknown>>().catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const panelId = Number(c.req.param('panelId'))
    if (!Number.isInteger(panelId) || panelId <= 0) return c.json({ error: 'bad_request' }, 400)

    const panelRes = await pool.query<{ id: number; mode: string }>(
      'SELECT id, mode FROM ticket_panels WHERE id = $1 AND guild_id = $2',
      [panelId, a.id]
    )
    if (!panelRes.rowCount) return c.json({ error: 'not_found' }, 404)

    const label = typeof body.label === 'string' ? body.label.trim() : ''
    if (!label || label.length > 80) return c.json({ error: 'bad_option_label' }, 400)
    const emoji = cleanText(body.emoji, 50)
    if (body.emoji !== undefined && emoji === undefined) return c.json({ error: 'too_long' }, 400)

    const [activeRes, guildActiveRes, posRes] = await Promise.all([
      pool.query<{ n: number }>('SELECT COUNT(*)::int AS n FROM ticket_options WHERE panel_id = $1 AND active = TRUE', [panelId]),
      pool.query<{ n: number }>('SELECT COUNT(*)::int AS n FROM ticket_options WHERE guild_id = $1 AND active = TRUE', [a.id]),
      pool.query<{ p: number }>('SELECT COALESCE(MAX(position), -1) + 1 AS p FROM ticket_options WHERE panel_id = $1', [panelId])
    ])
    if ((activeRes.rows[0]?.n ?? 0) >= MAX_ACTIVE_OPTIONS) return c.json({ error: 'option_limit' }, 409)
    if ((guildActiveRes.rows[0]?.n ?? 0) >= MAX_GUILD_ACTIVE_OPTIONS) return c.json({ error: 'guild_option_limit' }, 409)

    const { rows } = await pool.query<{ id: number }>(
      `INSERT INTO ticket_options (panel_id, guild_id, label, emoji, position, claim_button_style)
       VALUES ($1, $2, $3, $4, $5, 'secondary') RETURNING id`,
      [panelId, a.id, label, emoji && emoji.toLowerCase() !== 'none' ? emoji : null, posRes.rows[0]?.p ?? 0]
    )
    return c.json({ ok: true, id: Number(rows[0].id) })
  } catch (err) {
    console.error('[dashboard] ticket option create failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function updateTicketOption(c: Context) {
  const body = await c.req.json<Record<string, unknown>>().catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const optionId = Number(c.req.param('optionId'))
    if (!Number.isInteger(optionId) || optionId <= 0) return c.json({ error: 'bad_request' }, 400)

    const curRes = await pool.query<{ id: number; ping_roles: string[] | null; thread_channel_id: string | null }>(
      'SELECT id, ping_roles, thread_channel_id FROM ticket_options WHERE id = $1 AND guild_id = $2',
      [optionId, a.id]
    )
    if (!curRes.rowCount) return c.json({ error: 'not_found' }, 404)

    const patch: Record<string, unknown> = {}

    // Style & Form
    if (body.label !== undefined) {
      const label = typeof body.label === 'string' ? body.label.trim() : ''
      if (!label || label.length > 80) return c.json({ error: 'bad_option_label' }, 400)
      patch.label = label
    }
    if (body.emoji !== undefined) {
      const emoji = cleanText(body.emoji, 50)
      if (emoji === undefined) return c.json({ error: 'too_long' }, 400)
      patch.emoji = emoji && emoji.toLowerCase() !== 'none' ? emoji : null
    }
    if (body.description !== undefined) {
      const desc = cleanText(body.description, 100)
      if (desc === undefined) return c.json({ error: 'too_long' }, 400)
      patch.description = desc
    }
    if (body.style !== undefined) {
      if (typeof body.style !== 'string' || !BUTTON_STYLES.has(body.style)) return c.json({ error: 'bad_request' }, 400)
      patch.style = body.style
    }
    if (typeof body.disabled === 'boolean') patch.disabled = body.disabled

    if (body.formId !== undefined) {
      if (body.formId === null || body.formId === '') {
        patch.form_id = null
      } else {
        const fid = Number(body.formId)
        if (!Number.isInteger(fid) || fid <= 0) return c.json({ error: 'bad_request' }, 400)
        const f = await pool.query('SELECT 1 FROM ticket_forms WHERE id = $1 AND guild_id = $2', [fid, a.id])
        if (!f.rowCount) return c.json({ error: 'bad_form' }, 400)
        patch.form_id = fid
      }
    }

    // Categories
    for (const [k, col] of [
      ['categoryId', 'category_id'],
      ['claimCategoryId', 'claim_category_id'],
      ['closeCategoryId', 'close_category_id']
    ] as const) {
      if (body[k] !== undefined) {
        const cid = cleanSnowflake(body[k])
        if (cid === undefined) return c.json({ error: 'bad_channel' }, 400)
        patch[col] = cid
      }
    }

    // Thread Mode
    if (body.threadChannelId !== undefined) {
      const tid = cleanSnowflake(body.threadChannelId)
      if (tid === undefined) return c.json({ error: 'bad_channel' }, 400)
      if (tid !== null) {
        const list = await discord<DiscordChannel[]>(`/guilds/${a.id}/channels`, `Bot ${BOT_TOKEN}`)
        if (!list.some((ch) => ch.id === tid && ch.type === TEXT)) return c.json({ error: 'bad_channel' }, 400)
      }
      patch.thread_channel_id = tid
    }
    if (typeof body.threadMode === 'boolean') {
      patch.thread_mode = body.threadMode
      const channel = 'thread_channel_id' in patch ? patch.thread_channel_id : curRes.rows[0].thread_channel_id
      if (body.threadMode && !channel) return c.json({ error: 'thread_channel_required' }, 400)
    }

    // Naming
    for (const [k, col] of [
      ['channelNameFormat', 'channel_name_format'],
      ['claimRenameTemplate', 'claim_rename_template'],
      ['closeRenameTemplate', 'close_rename_template']
    ] as const) {
      if (body[k] !== undefined) {
        const txt = cleanText(body[k], 100)
        if (txt === undefined) return c.json({ error: 'too_long' }, 400)
        patch[col] = txt
      }
    }

    // Permissions - Member, Support, Trainees
    for (const [k, col] of [
      ['requiredRoles', 'required_roles'],
      ['supportRoles', 'support_roles'],
      ['traineeRoles', 'trainee_roles']
    ] as const) {
      if (body[k] !== undefined) {
        const list = cleanRoleList(body[k], 10)
        if (!list) return c.json({ error: 'bad_role' }, 400)
        patch[col] = list
      }
    }
    for (const [k, col] of [
      ['memberPermissions', 'member_permissions'],
      ['supportPermissions', 'support_permissions'],
      ['traineePermissions', 'trainee_permissions']
    ] as const) {
      if (body[k] !== undefined) {
        const list = cleanPermList(body[k])
        if (!list) return c.json({ error: 'bad_request' }, 400)
        patch[col] = list
      }
    }
    for (const [k, col] of [
      ['requireAllRoles', 'require_all_roles'],
      ['creatorCanClose', 'creator_can_close'],
      ['closeOnLeave', 'close_on_leave'],
      ['keepCreatorVisible', 'keep_creator_visible'],
      ['keepGreeting', 'keep_greeting'],
      ['autoDeleteOnAutoClose', 'auto_delete_on_auto_close'],
      ['keepStaffVisible', 'keep_staff_visible'],
      ['staffCanSpeakClaimed', 'staff_can_speak_claimed'],
      ['allowClaimTakeover', 'allow_claim_takeover'],
      ['traineesCanClaim', 'trainees_can_claim'],
      ['traineesCanClose', 'trainees_can_close'],
      ['traineesCanSpeak', 'trainees_can_speak'],
      ['keepTraineesVisible', 'keep_trainees_visible']
    ] as const) {
      if (typeof body[k] === 'boolean') patch[col] = body[k]
    }

    // Button UX
    if (body.buttons && typeof body.buttons === 'object') {
      const btns = body.buttons as Record<string, Record<string, unknown>>
      for (const action of ['claim', 'close', 'delete', 'keep_open', 'reopen'] as const) {
        const cfg = btns[action]
        if (!cfg || typeof cfg !== 'object') continue
        const def = DEFAULT_BUTTONS[action]
        if (cfg.label !== undefined) {
          const lbl = cleanText(cfg.label, 80)
          if (lbl === undefined) return c.json({ error: 'too_long' }, 400)
          patch[`${action}_button_label`] = lbl || def.label
        }
        if (cfg.emoji !== undefined) {
          const em = cleanText(cfg.emoji, 50)
          if (em === undefined) return c.json({ error: 'too_long' }, 400)
          patch[`${action}_button_emoji`] = em && em.toLowerCase() === 'none' ? 'none' : em || def.emoji
        }
        if (cfg.style !== undefined) {
          if (typeof cfg.style !== 'string' || !BUTTON_STYLES.has(cfg.style)) return c.json({ error: 'bad_request' }, 400)
          patch[`${action}_button_style`] = cfg.style
        }
        if (action !== 'keep_open' && typeof cfg.reasonPopup === 'boolean') {
          patch[`${action}_reason_popup`] = cfg.reasonPopup
        }
      }
    }

    // Timers (seconds or duration string)
    const parseOptTimer = (raw: unknown, min: number): number | null | 'bad' => {
      if (raw === null || raw === '') return null
      const secs = typeof raw === 'number' ? raw : typeof raw === 'string' ? parseDurationSeconds(raw) : null
      if (secs === null || !Number.isInteger(secs) || secs < min || secs > MAX_TIMER_SECONDS) return 'bad'
      return secs
    }
    if (body.autoCloseAfter !== undefined) {
      const secs = parseOptTimer(body.autoCloseAfter, 60)
      if (secs === 'bad') return c.json({ error: 'bad_timer_1m' }, 400)
      patch.auto_close_after = secs
    }
    if (body.autoDeleteAfterClose !== undefined) {
      const secs = parseOptTimer(body.autoDeleteAfterClose, 0)
      if (secs === 'bad') return c.json({ error: 'bad_timer_0s' }, 400)
      patch.auto_delete_after_close = secs
    }
    if (body.inactivityTime !== undefined) {
      const secs = parseOptTimer(body.inactivityTime, 60)
      if (secs === 'bad') return c.json({ error: 'bad_timer_1m' }, 400)
      patch.inactivity_time = secs
      // Matches TimerMessageModal: Inactivity has no Enable checkbox; blank turns it off
      patch.inactivity_enabled = secs !== null
    }

    // Messages & Automation flags
    if (body.messages && typeof body.messages === 'object') {
      const m = body.messages as Record<string, unknown>
      const msgCols: [string, string, string | null][] = [
        ['greeting', 'greeting_message', DEFAULT_MESSAGES.greeting],
        ['greetingDm', 'greeting_dm', null],
        ['claim', 'claim_message', DEFAULT_MESSAGES.claim],
        ['move', 'move_message', DEFAULT_MESSAGES.move],
        ['close', 'close_message', DEFAULT_MESSAGES.close],
        ['closeDm', 'close_dm', null],
        ['reopen', 'reopen_message', DEFAULT_MESSAGES.reopen],
        ['reopenDm', 'reopen_dm', null],
        ['closerequest', 'close_request_message', DEFAULT_MESSAGES.closerequest],
        ['autoclose', 'auto_close_message', DEFAULT_MESSAGES.autoclose],
        ['autodelete', 'auto_delete_message', DEFAULT_MESSAGES.autodelete],
        ['inactivity', 'inactivity_message', DEFAULT_MESSAGES.inactivity],
        ['reqroles', 'required_roles_message', DEFAULT_MESSAGES.reqroles]
      ]
      for (const [key, col, def] of msgCols) {
        if (m[key] !== undefined) {
          const txt = cleanText(m[key], MAX_MESSAGE)
          if (txt === undefined) return c.json({ error: 'too_long' }, 400)
          patch[col] = txt && (!def || txt !== def.trim()) ? txt : null
        }
      }
      for (const [key, col] of [
        ['greetingDmSend', 'greeting_dm_send'],
        ['closeDmSend', 'close_dm_send'],
        ['reopenDmSend', 'reopen_dm_send'],
        ['autocloseEnabled', 'autoclose_enabled'],
        ['autocloseOnce', 'autoclose_once'],
        ['autodeleteEnabled', 'autodelete_enabled'],
        ['inactivityOnce', 'inactivity_once'],
        ['reqrolesEnabled', 'reqroles_enabled']
      ] as const) {
        if (typeof m[key] === 'boolean') patch[col] = m[key]
      }
      if (Array.isArray(m.pingRoles)) {
        patch.ping_roles = [...new Set(m.pingRoles.filter((x): x is string => typeof x === 'string' && PING_KINDS.has(x)))]
      }
    }

    // Validate autoclose/autodelete enable requires a timer value
    if (patch.autoclose_enabled === true && patch.auto_close_after === null) {
      return c.json({ error: 'need_timer' }, 400)
    }
    if (patch.autodelete_enabled === true && patch.auto_delete_after_close === null) {
      return c.json({ error: 'need_timer' }, 400)
    }

    const cols = Object.keys(patch)
    if (!cols.length) return c.json({ error: 'bad_request' }, 400)
    const sets = cols.map((col, i) => `${col} = $${i + 2}`).join(', ')
    await pool.query(`UPDATE ticket_options SET ${sets} WHERE id = $1`, [optionId, ...Object.values(patch)])
    return c.json({ ok: true })
  } catch (err) {
    console.error('[dashboard] ticket option update failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function convertTicketOption(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const optionId = Number(c.req.param('optionId'))
    if (!Number.isInteger(optionId) || optionId <= 0) return c.json({ error: 'bad_request' }, 400)
    const res = await pool.query<{ id: number; panel_id: number; active: boolean }>(
      'SELECT id, panel_id, active FROM ticket_options WHERE id = $1 AND guild_id = $2',
      [optionId, a.id]
    )
    const opt = res.rows[0]
    if (!opt) return c.json({ error: 'not_found' }, 404)
    const toActive = !opt.active
    const limit = toActive ? MAX_ACTIVE_OPTIONS : MAX_STANDBY_OPTIONS
    const countRes = await pool.query<{ n: number }>(
      'SELECT COUNT(*)::int AS n FROM ticket_options WHERE panel_id = $1 AND active = $2 AND id <> $3',
      [opt.panel_id, toActive, optionId]
    )
    if ((countRes.rows[0]?.n ?? 0) >= limit) return c.json({ error: 'option_limit' }, 409)
    await pool.query('UPDATE ticket_options SET active = $2 WHERE id = $1', [optionId, toActive])
    return c.json({ ok: true, active: toActive })
  } catch (err) {
    console.error('[dashboard] ticket option convert failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function moveTicketOption(c: Context) {
  const body = await c.req.json<{ direction?: string }>().catch(() => null)
  if (!body || (body.direction !== 'up' && body.direction !== 'down')) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const optionId = Number(c.req.param('optionId'))
    if (!Number.isInteger(optionId) || optionId <= 0) return c.json({ error: 'bad_request' }, 400)

    const cur = await pool.query<{ id: number; panel_id: number; active: boolean }>(
      'SELECT id, panel_id, active FROM ticket_options WHERE id = $1 AND guild_id = $2',
      [optionId, a.id]
    )
    const opt = cur.rows[0]
    if (!opt) return c.json({ error: 'not_found' }, 404)

    const { rows } = await pool.query<{ id: number; position: number }>(
      'SELECT id, position FROM ticket_options WHERE panel_id = $1 AND active = $2 ORDER BY position ASC, created_at ASC, id ASC',
      [opt.panel_id, opt.active]
    )
    const idx = rows.findIndex((r) => Number(r.id) === optionId)
    const target = idx + (body.direction === 'up' ? -1 : 1)
    if (idx >= 0 && target >= 0 && target < rows.length) {
      ;[rows[idx], rows[target]] = [rows[target], rows[idx]]
      for (let i = 0; i < rows.length; i++) {
        await pool.query('UPDATE ticket_options SET position = $2 WHERE id = $1', [rows[i].id, i])
      }
    }
    return c.json({ ok: true })
  } catch (err) {
    console.error('[dashboard] ticket option move failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function deleteTicketOption(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const optionId = Number(c.req.param('optionId'))
    if (!Number.isInteger(optionId) || optionId <= 0) return c.json({ error: 'bad_request' }, 400)
    const res = await pool.query('DELETE FROM ticket_options WHERE id = $1 AND guild_id = $2', [optionId, a.id])
    if (!res.rowCount) return c.json({ error: 'not_found' }, 404)
    return c.json({ ok: true })
  } catch (err) {
    console.error('[dashboard] ticket option delete failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

// =============================================================================
// Forms & Form Fields CRUD
// =============================================================================

export async function createTicketForm(c: Context) {
  const body = await c.req.json<Record<string, unknown>>().catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const rawName = typeof body.name === 'string' ? body.name.trim().replace(/\s+/g, '_') : ''
    if (!rawName || rawName.length > 50) return c.json({ error: 'bad_form_name' }, 400)
    const title = (typeof body.title === 'string' ? body.title.trim() : '') || rawName
    if (title.length > 45) return c.json({ error: 'bad_form_title' }, 400)
    const filtering = Boolean(body.filteringEnabled)

    await ensureGuildRow(a.id)
    const [countRes, dupRes] = await Promise.all([
      pool.query<{ n: number }>('SELECT COUNT(*)::int AS n FROM ticket_forms WHERE guild_id = $1', [a.id]),
      pool.query('SELECT 1 FROM ticket_forms WHERE guild_id = $1 AND LOWER(name) = LOWER($2)', [a.id, rawName])
    ])
    if ((countRes.rows[0]?.n ?? 0) >= MAX_FORMS) return c.json({ error: 'form_limit' }, 409)
    if (dupRes.rowCount) return c.json({ error: 'form_exists' }, 409)

    const { rows } = await pool.query<{ id: number }>(
      `INSERT INTO ticket_forms (guild_id, name, title, enabled, filtering_enabled)
       VALUES ($1, $2, $3, TRUE, $4) RETURNING id`,
      [a.id, rawName, title, filtering]
    )
    return c.json({ ok: true, id: Number(rows[0].id) })
  } catch (err) {
    console.error('[dashboard] ticket form create failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function updateTicketForm(c: Context) {
  const body = await c.req.json<Record<string, unknown>>().catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const formId = Number(c.req.param('formId'))
    if (!Number.isInteger(formId) || formId <= 0) return c.json({ error: 'bad_request' }, 400)
    const cur = await pool.query<{ id: number; name: string }>('SELECT id, name FROM ticket_forms WHERE id = $1 AND guild_id = $2', [
      formId,
      a.id
    ])
    if (!cur.rowCount) return c.json({ error: 'not_found' }, 404)

    const patch: Record<string, unknown> = {}
    if (body.name !== undefined) {
      const name = typeof body.name === 'string' ? body.name.trim().replace(/\s+/g, '_') : ''
      if (!name || name.length > 50) return c.json({ error: 'bad_form_name' }, 400)
      if (name.toLowerCase() !== cur.rows[0].name.toLowerCase()) {
        const dup = await pool.query('SELECT 1 FROM ticket_forms WHERE guild_id = $1 AND LOWER(name) = LOWER($2) AND id <> $3', [
          a.id,
          name,
          formId
        ])
        if (dup.rowCount) return c.json({ error: 'form_exists' }, 409)
      }
      patch.name = name
    }
    if (body.title !== undefined) {
      const title = typeof body.title === 'string' ? body.title.trim() : ''
      if (!title || title.length > 45) return c.json({ error: 'bad_form_title' }, 400)
      patch.title = title
    }
    if (typeof body.enabled === 'boolean') patch.enabled = body.enabled
    if (typeof body.filteringEnabled === 'boolean') patch.filtering_enabled = body.filteringEnabled

    const cols = Object.keys(patch)
    if (!cols.length) return c.json({ error: 'bad_request' }, 400)
    const sets = cols.map((col, i) => `${col} = $${i + 2}`).join(', ')
    await pool.query(`UPDATE ticket_forms SET ${sets} WHERE id = $1`, [formId, ...Object.values(patch)])
    return c.json({ ok: true })
  } catch (err) {
    console.error('[dashboard] ticket form update failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function deleteTicketForm(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const formId = Number(c.req.param('formId'))
    if (!Number.isInteger(formId) || formId <= 0) return c.json({ error: 'bad_request' }, 400)
    await pool.query('UPDATE ticket_options SET form_id = NULL WHERE form_id = $1 AND guild_id = $2', [formId, a.id])
    const res = await pool.query('DELETE FROM ticket_forms WHERE id = $1 AND guild_id = $2', [formId, a.id])
    if (!res.rowCount) return c.json({ error: 'not_found' }, 404)
    return c.json({ ok: true })
  } catch (err) {
    console.error('[dashboard] ticket form delete failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

function validateFieldSettings(fieldType: string, raw: Record<string, unknown>): { settings?: Record<string, unknown>; error?: string } {
  const out: Record<string, unknown> = {}
  const desc = cleanText(raw.description, 100)
  if (raw.description !== undefined && desc === undefined) return { error: 'too_long' }
  if (desc) out.description = desc

  if (fieldType !== 'checkbox') {
    const ph = cleanText(raw.placeholder, 100)
    if (raw.placeholder !== undefined && ph === undefined) return { error: 'too_long' }
    if (ph) out.placeholder = ph
  }

  if (fieldType === 'short' || fieldType === 'long') {
    const parseLen = (v: unknown, lo: number, hi: number): number | null | 'bad' => {
      if (v === undefined || v === null || v === '') return null
      const n = Number(v)
      return Number.isInteger(n) && n >= lo && n <= hi ? n : 'bad'
    }
    const minL = parseLen(raw.min_length, 0, 4000)
    const maxL = parseLen(raw.max_length, 1, 4000)
    if (minL === 'bad' || maxL === 'bad') return { error: 'bad_field_length' }
    if (minL !== null && maxL !== null && minL > maxL) return { error: 'bad_field_length' }
    if (minL !== null) out.min_length = minL
    if (maxL !== null) out.max_length = maxL
  } else if (fieldType === 'checkbox') {
    const ck = cleanText(raw.checked_text, 100)
    const unck = cleanText(raw.unchecked_text, 100)
    if ((raw.checked_text !== undefined && ck === undefined) || (raw.unchecked_text !== undefined && unck === undefined)) {
      return { error: 'too_long' }
    }
    if (ck) out.checked_text = ck
    if (unck) out.unchecked_text = unck
  } else if (fieldType === 'select') {
    const options: { label: string; description: string | null }[] = []
    const seen = new Set<string>()
    if (Array.isArray(raw.options)) {
      for (const o of raw.options) {
        if (!o || typeof o !== 'object') continue
        const lbl = typeof (o as { label?: unknown }).label === 'string' ? (o as { label: string }).label.trim().slice(0, 100) : ''
        if (!lbl || seen.has(lbl.toLowerCase())) continue
        seen.add(lbl.toLowerCase())
        const d = typeof (o as { description?: unknown }).description === 'string' ? (o as { description: string }).description.trim().slice(0, 100) : ''
        options.push({ label: lbl, description: d || null })
      }
    }
    if (!options.length) return { error: 'select_needs_options' }
    if (options.length > MAX_SELECT_OPTIONS) return { error: 'select_option_limit' }
    const parseVals = (v: unknown, lo: number, hi: number): number | null | 'bad' => {
      if (v === undefined || v === null || v === '') return null
      const n = Number(v)
      return Number.isInteger(n) && n >= lo && n <= hi ? n : 'bad'
    }
    const minV = parseVals(raw.min_values, 0, 25)
    const maxV = parseVals(raw.max_values, 1, 25)
    if (minV === 'bad' || maxV === 'bad') return { error: 'bad_select_values' }
    if ((maxV ?? 1) > options.length || (minV ?? 0) > (maxV ?? 1)) {
      return { error: 'bad_select_values' }
    }
    out.options = options
    if (minV !== null) out.min_values = minV
    if (maxV !== null) out.max_values = maxV
  }
  return { settings: out }
}

export async function createTicketFormField(c: Context) {
  const body = await c.req.json<Record<string, unknown>>().catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const formId = Number(c.req.param('formId'))
    if (!Number.isInteger(formId) || formId <= 0) return c.json({ error: 'bad_request' }, 400)
    const formRes = await pool.query('SELECT id FROM ticket_forms WHERE id = $1 AND guild_id = $2', [formId, a.id])
    if (!formRes.rowCount) return c.json({ error: 'not_found' }, 404)

    const label = typeof body.label === 'string' ? body.label.trim() : ''
    if (!label || label.length > 45) return c.json({ error: 'bad_field_label' }, 400)
    const fieldType = typeof body.fieldType === 'string' && FIELD_TYPES.has(body.fieldType) ? body.fieldType : 'short'
    const required = body.required === undefined ? true : Boolean(body.required)

    const existing = await pool.query<{ id: number; field_key: string; position: number }>(
      'SELECT id, field_key, position FROM ticket_form_fields WHERE form_id = $1 ORDER BY position ASC, id ASC',
      [formId]
    )
    if (existing.rows.length >= MAX_FORM_FIELDS) return c.json({ error: 'field_limit' }, 409)
    const taken = new Set(existing.rows.map((r) => r.field_key))

    let key = typeof body.fieldKey === 'string' ? body.fieldKey.trim().toLowerCase().replace(/\s+/g, '_') : ''
    if (key) {
      if (!/^[a-z0-9_]{1,50}$/.test(key)) return c.json({ error: 'bad_field_key' }, 400)
      if (taken.has(key)) return c.json({ error: 'field_key_taken' }, 409)
    } else {
      const base = slugify(label)
      key = base
      let i = 2
      while (taken.has(key)) key = `${base}_${i++}`.slice(0, 50)
    }

    const validated = validateFieldSettings(fieldType, (body.settings as Record<string, unknown>) ?? {})
    if (validated.error) return c.json({ error: validated.error }, 400)

    const nextPos = existing.rows.length ? Math.max(...existing.rows.map((r) => Number(r.position))) + 1 : 0
    const { rows } = await pool.query<{ id: number }>(
      `INSERT INTO ticket_form_fields (form_id, field_key, label, field_type, required, position, settings)
       VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb) RETURNING id`,
      [formId, key, label, fieldType, required, nextPos, JSON.stringify(validated.settings ?? {})]
    )
    return c.json({ ok: true, id: Number(rows[0].id), fieldKey: key })
  } catch (err) {
    console.error('[dashboard] ticket form field create failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function updateTicketFormField(c: Context) {
  const body = await c.req.json<Record<string, unknown>>().catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const formId = Number(c.req.param('formId'))
    const fieldId = Number(c.req.param('fieldId'))
    if (!Number.isInteger(formId) || !Number.isInteger(fieldId)) return c.json({ error: 'bad_request' }, 400)

    const curRes = await pool.query<{ id: number; field_key: string; field_type: string; settings: unknown }>(
      `SELECT f.id, f.field_key, f.field_type, f.settings
       FROM ticket_form_fields f JOIN ticket_forms tf ON tf.id = f.form_id
       WHERE f.id = $1 AND f.form_id = $2 AND tf.guild_id = $3`,
      [fieldId, formId, a.id]
    )
    const cur = curRes.rows[0]
    if (!cur) return c.json({ error: 'not_found' }, 404)

    const label = typeof body.label === 'string' ? body.label.trim() : ''
    if (!label || label.length > 45) return c.json({ error: 'bad_field_label' }, 400)
    const fieldType = typeof body.fieldType === 'string' && FIELD_TYPES.has(body.fieldType) ? body.fieldType : cur.field_type
    const required = body.required === undefined ? true : Boolean(body.required)

    let key = typeof body.fieldKey === 'string' ? body.fieldKey.trim().toLowerCase().replace(/\s+/g, '_') : cur.field_key
    if (!key) key = slugify(label)
    if (!/^[a-z0-9_]{1,50}$/.test(key)) return c.json({ error: 'bad_field_key' }, 400)

    const dup = await pool.query('SELECT 1 FROM ticket_form_fields WHERE form_id = $1 AND field_key = $2 AND id <> $3', [
      formId,
      key,
      fieldId
    ])
    if (dup.rowCount) return c.json({ error: 'field_key_taken' }, 409)

    const rawSettings = (body.settings as Record<string, unknown>) ?? decodeJson<Record<string, unknown>>(cur.settings, {})
    const validated = validateFieldSettings(fieldType, rawSettings)
    if (validated.error) return c.json({ error: validated.error }, 400)

    await pool.query(
      `UPDATE ticket_form_fields
       SET field_key = $2, label = $3, field_type = $4, required = $5, settings = $6::jsonb
       WHERE id = $1`,
      [fieldId, key, label, fieldType, required, JSON.stringify(validated.settings ?? {})]
    )
    return c.json({ ok: true })
  } catch (err) {
    console.error('[dashboard] ticket form field update failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function moveTicketFormField(c: Context) {
  const body = await c.req.json<{ direction?: string }>().catch(() => null)
  if (!body || (body.direction !== 'up' && body.direction !== 'down')) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const formId = Number(c.req.param('formId'))
    const fieldId = Number(c.req.param('fieldId'))
    const formRes = await pool.query('SELECT id FROM ticket_forms WHERE id = $1 AND guild_id = $2', [formId, a.id])
    if (!formRes.rowCount) return c.json({ error: 'not_found' }, 404)

    const { rows } = await pool.query<{ id: number }>(
      'SELECT id FROM ticket_form_fields WHERE form_id = $1 ORDER BY position ASC, id ASC',
      [formId]
    )
    const idx = rows.findIndex((r) => Number(r.id) === fieldId)
    const target = idx + (body.direction === 'up' ? -1 : 1)
    if (idx >= 0 && target >= 0 && target < rows.length) {
      ;[rows[idx], rows[target]] = [rows[target], rows[idx]]
      for (let i = 0; i < rows.length; i++) {
        await pool.query('UPDATE ticket_form_fields SET position = $2 WHERE id = $1', [rows[i].id, i])
      }
    }
    return c.json({ ok: true })
  } catch (err) {
    console.error('[dashboard] ticket form field move failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function deleteTicketFormField(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const formId = Number(c.req.param('formId'))
    const fieldId = Number(c.req.param('fieldId'))
    const res = await pool.query(
      `DELETE FROM ticket_form_fields f USING ticket_forms tf
       WHERE f.id = $1 AND f.form_id = $2 AND tf.id = f.form_id AND tf.guild_id = $3`,
      [fieldId, formId, a.id]
    )
    if (!res.rowCount) return c.json({ error: 'not_found' }, 404)
    return c.json({ ok: true })
  } catch (err) {
    console.error('[dashboard] ticket form field delete failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

// =============================================================================
// Script Preview (DM via bot)
// =============================================================================

export async function previewTicketMessage(c: Context) {
  const body = await c.req.json<{ kind?: string; message?: string | null; panelId?: number; optionId?: number }>().catch(() => null)
  if (!body || typeof body.kind !== 'string') return c.json({ error: 'bad_request' }, 400)
  const a = await access(c)
  if ('error' in a) return a.error
  return botCall(a, c, 'preview', {
    kind: body.kind,
    message: body.message ?? null,
    panelId: body.panelId ?? null,
    optionId: body.optionId ?? null
  })
}

// =============================================================================
// Live & Historical Tickets List, Detail & Actions
// =============================================================================

export async function listTickets(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const status = c.req.query('status') || 'open'
    const panelIdRaw = c.req.query('panelId')
    const creatorIdRaw = c.req.query('creatorId')
    const q = (c.req.query('q') || '').trim()
    const beforeRaw = c.req.query('before')
    const before = beforeRaw && /^\d+$/.test(beforeRaw) ? Number(beforeRaw) : null

    const params: unknown[] = [a.id]
    const where = ['t.guild_id = $1']
    if (status === 'open' || status === 'closed' || status === 'deleted') {
      params.push(status)
      where.push(`t.status = $${params.length}`)
    }
    if (panelIdRaw && /^\d+$/.test(panelIdRaw)) {
      params.push(Number(panelIdRaw))
      where.push(`t.panel_id = $${params.length}`)
    }
    if (creatorIdRaw && SNOWFLAKE.test(creatorIdRaw)) {
      params.push(creatorIdRaw)
      where.push(`t.creator_id = $${params.length}`)
    }
    if (before) {
      params.push(before)
      where.push(`t.id < $${params.length}`)
    }
    if (q) {
      const stripped = q.replace(/^#/, '')
      if (/^\d+$/.test(stripped)) {
        if (stripped.length >= 17) {
          params.push(stripped)
          where.push(`(t.creator_id = $${params.length} OR t.claimer_id = $${params.length} OR t.channel_id = $${params.length})`)
        } else {
          params.push(Number(stripped))
          where.push(`t.case_id = $${params.length}`)
        }
      } else {
        params.push(`%${q}%`)
        where.push(`(p.name ILIKE $${params.length} OR o.label ILIKE $${params.length} OR t.close_reason ILIKE $${params.length} OR t.claim_reason ILIKE $${params.length})`)
      }
    }
    params.push(PAGE_SIZE + 1)

    const { rows } = await pool.query<{
      id: number
      case_id: number
      channel_id: string | null
      panel_id: number | null
      panel_name: string | null
      option_id: number | null
      option_label: string | null
      creator_id: string
      claimer_id: string | null
      status: string
      opened_at: Date
      closed_at: Date | null
      deleted_at: Date | null
      transcript_url: string | null
      note_count: number
    }>(
      `SELECT t.id, t.case_id, t.channel_id::text, t.panel_id, p.name AS panel_name,
              t.option_id, o.label AS option_label,
              t.creator_id::text, t.claimer_id::text, t.status,
              t.opened_at, t.closed_at, t.deleted_at,
              tr.url AS transcript_url,
              (SELECT COUNT(*)::int FROM ticket_notes n WHERE n.ticket_id = t.id) AS note_count
       FROM tickets t
       LEFT JOIN ticket_panels p ON p.id = t.panel_id
       LEFT JOIN ticket_options o ON o.id = t.option_id
       LEFT JOIN ticket_transcripts tr ON tr.ticket_id = t.id
       WHERE ${where.join(' AND ')}
       ORDER BY t.id DESC
       LIMIT $${params.length}`,
      params
    )

    const more = rows.length > PAGE_SIZE
    const slice = rows.slice(0, PAGE_SIZE)
    const ids = slice.flatMap((r) => (r.claimer_id ? [r.creator_id, r.claimer_id] : [r.creator_id]))
    const people = ids.length ? await lookup(a.id, [...new Set(ids)]) : new Map()
    const userOf = (uid: string | null) => {
      if (!uid) return null
      const p = people.get(uid)
      return p ? { id: p.id, name: p.name, avatar: p.avatar } : { id: uid, name: 'Unknown member', avatar: null }
    }

    return c.json({
      entries: slice.map((r) => ({
        id: Number(r.id),
        caseId: Number(r.case_id),
        channelId: r.channel_id,
        panelId: r.panel_id != null ? Number(r.panel_id) : null,
        panelName: r.panel_name,
        optionId: r.option_id != null ? Number(r.option_id) : null,
        optionLabel: r.option_label,
        creator: userOf(r.creator_id)!,
        claimer: userOf(r.claimer_id),
        status: r.status,
        openedAt: r.opened_at,
        closedAt: r.closed_at,
        deletedAt: r.deleted_at,
        transcriptUrl: r.transcript_url,
        noteCount: Number(r.note_count ?? 0)
      })),
      more
    })
  } catch (err) {
    console.error('[dashboard] tickets list failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function getTicketDetail(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const ticketId = Number(c.req.param('ticketId'))
    if (!Number.isInteger(ticketId) || ticketId <= 0) return c.json({ error: 'bad_request' }, 400)

    const [tRes, trRes, accRes, trnRes, notesRes, roles] = await Promise.all([
      pool.query(
        `SELECT t.id, t.case_id, t.channel_id::text, t.panel_id, p.name AS panel_name,
                t.option_id, o.label AS option_label,
                t.creator_id::text, t.claimer_id::text, t.closer_id::text, t.reopener_id::text,
                t.deleter_id::text, t.reminder_staff_id::text,
                t.status, t.opened_at, t.claimed_at, t.migrated_at, t.closed_at, t.reopened_at,
                t.deleted_at, t.auto_delete_at, t.remind_close_at, t.close_request_reason,
                t.claim_reason, t.migrate_reason, t.close_reason, t.reopen_reason, t.delete_reason,
                t.closed_automatically, t.form_data, t.form_meta
         FROM tickets t
         LEFT JOIN ticket_panels p ON p.id = t.panel_id
         LEFT JOIN ticket_options o ON o.id = t.option_id
         WHERE t.id = $1 AND t.guild_id = $2`,
        [ticketId, a.id]
      ),
      pool.query<{ url: string | null; created_at: Date }>('SELECT url, created_at FROM ticket_transcripts WHERE ticket_id = $1', [ticketId]),
      pool.query<{ id: number; target_id: string; target_type: 'user' | 'role'; granted_by: string; granted_at: Date }>(
        'SELECT id, target_id::text, target_type, granted_by::text, granted_at FROM ticket_access WHERE ticket_id = $1 ORDER BY granted_at ASC',
        [ticketId]
      ),
      pool.query<{
        id: number
        target_id: string
        target_type: 'user' | 'role'
        can_speak: boolean
        can_claim: boolean
        can_close: boolean
        granted_by: string
        granted_at: Date
      }>(
        `SELECT id, target_id::text, target_type, can_speak, can_claim, can_close, granted_by::text, granted_at
         FROM ticket_trainee_overrides WHERE ticket_id = $1 ORDER BY granted_at ASC`,
        [ticketId]
      ),
      pool.query<{ id: number; author_id: string; content: string; created_at: Date }>(
        'SELECT id, author_id::text, content, created_at FROM ticket_notes WHERE ticket_id = $1 ORDER BY created_at DESC, id DESC',
        [ticketId]
      ),
      guildRoles(a.id)
    ])

    const t = tRes.rows[0]
    if (!t) return c.json({ error: 'not_found' }, 404)

    // Never reveal private staff notes to the ticket's own creator (matches can_view_notes)
    const hideNotes = String(t.creator_id) === a.userId

    const userIds = new Set<string>()
    for (const col of ['creator_id', 'claimer_id', 'closer_id', 'reopener_id', 'deleter_id', 'reminder_staff_id']) {
      if (t[col]) userIds.add(String(t[col]))
    }
    for (const r of accRes.rows) {
      if (r.target_type === 'user') userIds.add(r.target_id)
      userIds.add(r.granted_by)
    }
    for (const r of trnRes.rows) {
      if (r.target_type === 'user') userIds.add(r.target_id)
      userIds.add(r.granted_by)
    }
    if (!hideNotes) {
      for (const n of notesRes.rows) userIds.add(n.author_id)
    }

    const people = userIds.size ? await lookup(a.id, [...userIds]) : new Map()
    const roleMap = new Map(roles.map((r) => [r.id, r]))
    const userOf = (uid: string | null) => {
      if (!uid) return null
      const p = people.get(uid)
      return p ? { id: p.id, name: p.name, avatar: p.avatar } : { id: uid, name: 'Unknown member', avatar: null }
    }
    const roleOf = (rid: string) => roleMap.get(rid) ?? { id: rid, name: 'Deleted role', color: 0 }

    return c.json({
      ticket: {
        id: Number(t.id),
        caseId: Number(t.case_id),
        channelId: t.channel_id ?? null,
        panelId: t.panel_id != null ? Number(t.panel_id) : null,
        panelName: t.panel_name ?? null,
        optionId: t.option_id != null ? Number(t.option_id) : null,
        optionLabel: t.option_label ?? null,
        status: t.status,
        creator: userOf(t.creator_id)!,
        claimer: userOf(t.claimer_id),
        closer: userOf(t.closer_id),
        reopener: userOf(t.reopener_id),
        deleter: userOf(t.deleter_id),
        requester: userOf(t.reminder_staff_id),
        openedAt: t.opened_at,
        claimedAt: t.claimed_at,
        migratedAt: t.migrated_at,
        closedAt: t.closed_at,
        reopenedAt: t.reopened_at,
        deletedAt: t.deleted_at,
        autoDeleteAt: t.auto_delete_at,
        remindCloseAt: t.remind_close_at,
        closeRequestReason: t.close_request_reason ?? null,
        closedAutomatically: Boolean(t.closed_automatically),
        reasons: {
          claim: t.claim_reason ?? null,
          move: t.migrate_reason ?? null,
          close: t.close_reason ?? null,
          reopen: t.reopen_reason ?? null,
          delete: t.delete_reason ?? null
        },
        formData: decodeJson<Record<string, unknown> | null>(t.form_data, null),
        formMeta: decodeJson<Record<string, unknown> | null>(t.form_meta, null),
        transcript: trRes.rows[0] ? { url: trRes.rows[0].url, createdAt: trRes.rows[0].created_at } : null
      },
      access: accRes.rows.map((r) => ({
        id: Number(r.id),
        targetId: r.target_id,
        targetType: r.target_type,
        user: r.target_type === 'user' ? userOf(r.target_id) : null,
        role: r.target_type === 'role' ? roleOf(r.target_id) : null,
        grantedBy: userOf(r.granted_by),
        grantedAt: r.granted_at
      })),
      trainees: trnRes.rows.map((r) => ({
        id: Number(r.id),
        targetId: r.target_id,
        targetType: r.target_type,
        user: r.target_type === 'user' ? userOf(r.target_id) : null,
        role: r.target_type === 'role' ? roleOf(r.target_id) : null,
        canSpeak: Boolean(r.can_speak),
        canClaim: Boolean(r.can_claim),
        canClose: Boolean(r.can_close),
        grantedBy: userOf(r.granted_by),
        grantedAt: r.granted_at
      })),
      notes: hideNotes
        ? []
        : notesRes.rows.map((n) => ({
            id: Number(n.id),
            author: userOf(n.author_id)!,
            content: n.content,
            createdAt: n.created_at
          })),
      notesHidden: hideNotes
    })
  } catch (err) {
    console.error('[dashboard] ticket detail failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function updateTicketReason(c: Context) {
  const body = await c.req.json<{ action?: string; reason?: string }>().catch(() => null)
  if (!body || typeof body.action !== 'string' || !REASON_COLUMNS[body.action]) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const ticketId = Number(c.req.param('ticketId'))
    if (!Number.isInteger(ticketId) || ticketId <= 0) return c.json({ error: 'bad_request' }, 400)
    const reason = cleanText(body.reason ?? '', 500)
    if (reason === undefined) return c.json({ error: 'too_long' }, 400)

    const col = REASON_COLUMNS[body.action]
    const res = await pool.query<{ channel_id: string | null }>(
      `UPDATE tickets SET ${col} = $3 WHERE id = $1 AND guild_id = $2 RETURNING channel_id::text`,
      [ticketId, a.id, reason]
    )
    if (!res.rowCount) return c.json({ error: 'not_found' }, 404)
    if (res.rows[0].channel_id) await forgetKeys(`ticket:channel:${res.rows[0].channel_id}`)
    return c.json({ ok: true })
  } catch (err) {
    console.error('[dashboard] ticket reason update failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function runTicketAction(c: Context) {
  const body = await c.req.json<Record<string, unknown>>().catch(() => null)
  if (!body || typeof body.action !== 'string') return c.json({ error: 'bad_request' }, 400)
  const a = await access(c)
  if ('error' in a) return a.error
  const ticketId = Number(c.req.param('ticketId'))
  if (!Number.isInteger(ticketId) || ticketId <= 0) return c.json({ error: 'bad_request' }, 400)

  const payload: Record<string, unknown> = { action: body.action }
  if (typeof body.reason === 'string') payload.reason = body.reason.slice(0, 500)
  if (body.action === 'closerequest' && body.time !== undefined && body.time !== null && body.time !== '') {
    const secs = typeof body.time === 'number' ? body.time : typeof body.time === 'string' ? parseDurationSeconds(body.time) : null
    if (secs === null || secs < MIN_CLOSE_REQUEST_SECONDS || secs > MAX_TIMER_SECONDS) {
      return c.json({ error: 'bad_closerequest_time' }, 400)
    }
    payload.seconds = secs
  }
  if (body.action === 'rename') {
    if (typeof body.name !== 'string' || !body.name.trim()) return c.json({ error: 'bad_request' }, 400)
    payload.name = body.name.trim().slice(0, 100)
  }
  if (body.action === 'move') {
    const optId = Number(body.optionId)
    if (!Number.isInteger(optId) || optId <= 0) return c.json({ error: 'bad_request' }, 400)
    payload.optionId = optId
  }
  return botCall(a, c, `tickets/${ticketId}/action`, payload)
}

export async function runTicketAccess(c: Context) {
  const body = await c.req.json<{ action?: string; targetId?: string; targetType?: string }>().catch(() => null)
  if (
    !body ||
    (body.action !== 'allow' && body.action !== 'deny') ||
    typeof body.targetId !== 'string' ||
    !SNOWFLAKE.test(body.targetId) ||
    (body.targetType !== 'user' && body.targetType !== 'role')
  ) {
    return c.json({ error: 'bad_request' }, 400)
  }
  const a = await access(c)
  if ('error' in a) return a.error
  const ticketId = Number(c.req.param('ticketId'))
  if (!Number.isInteger(ticketId) || ticketId <= 0) return c.json({ error: 'bad_request' }, 400)
  return botCall(a, c, `tickets/${ticketId}/access`, body)
}

export async function runTicketTrainee(c: Context) {
  const body = await c.req.json<{ action?: string; targetId?: string; targetType?: string; permissions?: string }>().catch(() => null)
  if (
    !body ||
    (body.action !== 'grant' && body.action !== 'revoke') ||
    typeof body.targetId !== 'string' ||
    !SNOWFLAKE.test(body.targetId) ||
    (body.targetType !== 'user' && body.targetType !== 'role')
  ) {
    return c.json({ error: 'bad_request' }, 400)
  }
  const perms = body.permissions || 'all'
  if (!['all', 'speak', 'claim', 'close'].includes(perms)) return c.json({ error: 'bad_request' }, 400)
  const a = await access(c)
  if ('error' in a) return a.error
  const ticketId = Number(c.req.param('ticketId'))
  if (!Number.isInteger(ticketId) || ticketId <= 0) return c.json({ error: 'bad_request' }, 400)
  return botCall(a, c, `tickets/${ticketId}/trainee`, {
    action: body.action,
    targetId: body.targetId,
    targetType: body.targetType,
    permissions: perms
  })
}

export async function runTicketNotes(c: Context) {
  const body = await c.req.json<{ action?: string; content?: string; noteId?: number }>().catch(() => null)
  if (!body || (body.action !== 'add' && body.action !== 'remove')) return c.json({ error: 'bad_request' }, 400)
  const a = await access(c)
  if ('error' in a) return a.error
  const ticketId = Number(c.req.param('ticketId'))
  if (!Number.isInteger(ticketId) || ticketId <= 0) return c.json({ error: 'bad_request' }, 400)
  return botCall(a, c, `tickets/${ticketId}/notes`, {
    action: body.action,
    content: body.content,
    noteId: body.noteId
  })
}

// =============================================================================
// Stats & Claim Profiles
// =============================================================================

export async function getTicketStats(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const rawWindow = (c.req.query('window') || 'all').trim().toLowerCase()
    const memberId = c.req.query('memberId')
    let since: Date | null = null
    if (rawWindow === 'today') {
      const now = new Date()
      since = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()))
    } else if (rawWindow !== 'all') {
      const secs = parseDurationSeconds(rawWindow)
      if (!secs || secs <= 0) return c.json({ error: 'bad_window' }, 400)
      since = new Date(Date.now() - secs * 1000)
    }

    const [totalsRes, staffRes] = await Promise.all([
      since
        ? pool.query<{ total: number; open: number; closed: number; deleted: number }>(
            `SELECT COUNT(*) FILTER (WHERE opened_at >= $2)::int AS total,
                    COUNT(*) FILTER (WHERE status = 'open')::int AS open,
                    COUNT(*) FILTER (WHERE closed_at >= $2)::int AS closed,
                    COUNT(*) FILTER (WHERE deleted_at >= $2)::int AS deleted
             FROM tickets WHERE guild_id = $1`,
            [a.id, since]
          )
        : pool.query<{ total: number; open: number; closed: number; deleted: number }>(
            `SELECT COUNT(*)::int AS total,
                    COUNT(*) FILTER (WHERE status = 'open')::int AS open,
                    COUNT(*) FILTER (WHERE status = 'closed' OR closed_at IS NOT NULL)::int AS closed,
                    COUNT(*) FILTER (WHERE status = 'deleted')::int AS deleted
             FROM tickets WHERE guild_id = $1`,
            [a.id]
          ),
      since
        ? pool.query<{ user_id: string; claimed: number; closed: number; handling: number }>(
            `WITH actors AS (
               SELECT claimer_id AS uid FROM tickets WHERE guild_id = $1 AND claimer_id IS NOT NULL
               UNION
               SELECT closer_id AS uid FROM tickets WHERE guild_id = $1 AND closer_id IS NOT NULL
             )
             SELECT a.uid::text AS user_id,
                    (SELECT COUNT(*)::int FROM tickets t WHERE t.guild_id = $1 AND t.claimer_id = a.uid AND t.claimed_at >= $2) AS claimed,
                    (SELECT COUNT(*)::int FROM tickets t WHERE t.guild_id = $1 AND t.closer_id = a.uid AND t.closed_at >= $2) AS closed,
                    (SELECT COUNT(*)::int FROM tickets t WHERE t.guild_id = $1 AND t.claimer_id = a.uid AND t.status = 'open') AS handling
             FROM actors a
             WHERE ($3::bigint IS NULL OR a.uid = $3)
             ORDER BY claimed DESC, closed DESC, handling DESC
             LIMIT 50`,
            [a.id, since, memberId && SNOWFLAKE.test(memberId) ? memberId : null]
          )
        : pool.query<{ user_id: string; claimed: number; closed: number; handling: number }>(
            `WITH actors AS (
               SELECT claimer_id AS uid FROM tickets WHERE guild_id = $1 AND claimer_id IS NOT NULL
               UNION
               SELECT closer_id AS uid FROM tickets WHERE guild_id = $1 AND closer_id IS NOT NULL
             )
             SELECT a.uid::text AS user_id,
                    (SELECT COUNT(*)::int FROM tickets t WHERE t.guild_id = $1 AND t.claimer_id = a.uid) AS claimed,
                    (SELECT COUNT(*)::int FROM tickets t WHERE t.guild_id = $1 AND t.closer_id = a.uid) AS closed,
                    (SELECT COUNT(*)::int FROM tickets t WHERE t.guild_id = $1 AND t.claimer_id = a.uid AND t.status = 'open') AS handling
             FROM actors a
             WHERE ($2::bigint IS NULL OR a.uid = $2)
             ORDER BY claimed DESC, closed DESC, handling DESC
             LIMIT 50`,
            [a.id, memberId && SNOWFLAKE.test(memberId) ? memberId : null]
          )
    ])

    const rows = staffRes.rows.filter((r) => r.claimed > 0 || r.closed > 0 || r.handling > 0 || (memberId && r.user_id === memberId))
    const ids = rows.map((r) => r.user_id)
    const people = ids.length ? await lookup(a.id, ids) : new Map()

    return c.json({
      window: rawWindow,
      totals: totalsRes.rows[0] ?? { total: 0, open: 0, closed: 0, deleted: 0 },
      staff: rows.map((r) => {
        const p = people.get(r.user_id)
        return {
          user: p ? { id: p.id, name: p.name, avatar: p.avatar } : { id: r.user_id, name: 'Unknown member', avatar: null },
          claimed: Number(r.claimed),
          closed: Number(r.closed),
          handling: Number(r.handling)
        }
      })
    })
  } catch (err) {
    console.error('[dashboard] ticket stats failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function getTicketProfiles(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const [cfgRes, profRes] = await Promise.all([
      pool.query<{ profiles_enabled: boolean }>('SELECT profiles_enabled FROM ticket_config WHERE guild_id = $1', [a.id]),
      a.isAdmin
        ? pool.query<{
            user_id: string
            claim_category_id: string | null
            claim_rename_template: string | null
            claim_message: string | null
            updated_at: Date
          }>(
            `SELECT user_id::text, claim_category_id::text, claim_rename_template, claim_message, updated_at
             FROM ticket_profiles WHERE guild_id = $1 ORDER BY updated_at DESC`,
            [a.id]
          )
        : pool.query<{
            user_id: string
            claim_category_id: string | null
            claim_rename_template: string | null
            claim_message: string | null
            updated_at: Date
          }>(
            `SELECT user_id::text, claim_category_id::text, claim_rename_template, claim_message, updated_at
             FROM ticket_profiles WHERE guild_id = $1 AND user_id = $2`,
            [a.id, a.userId]
          )
    ])

    const ids = profRes.rows.map((r) => r.user_id)
    const people = ids.length ? await lookup(a.id, ids) : new Map()
    const profiles = profRes.rows.map((r) => {
      const p = people.get(r.user_id)
      return {
        user: p ? { id: p.id, name: p.name, avatar: p.avatar } : { id: r.user_id, name: 'Unknown member', avatar: null },
        claimCategoryId: r.claim_category_id ?? null,
        claimRenameTemplate: r.claim_rename_template ?? null,
        claimMessage: r.claim_message ?? null,
        updatedAt: r.updated_at
      }
    })
    return c.json({
      profilesEnabled: cfgRes.rows[0] ? Boolean(cfgRes.rows[0].profiles_enabled) : true,
      profiles
    })
  } catch (err) {
    console.error('[dashboard] ticket profiles failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function saveTicketProfile(c: Context) {
  const body = await c.req.json<Record<string, unknown>>().catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const targetUserId = c.req.param('userId') ?? ''
    if (!SNOWFLAKE.test(targetUserId)) return c.json({ error: 'bad_request' }, 400)
    if (targetUserId !== a.userId && !a.isAdmin) return c.json({ error: 'admin_only' }, 403)

    const cat = cleanSnowflake(body.claimCategoryId)
    if (body.claimCategoryId !== undefined && cat === undefined) return c.json({ error: 'bad_channel' }, 400)
    const rename = cleanText(body.claimRenameTemplate, 100)
    if (body.claimRenameTemplate !== undefined && rename === undefined) return c.json({ error: 'too_long' }, 400)
    const msg = cleanText(body.claimMessage, MAX_MESSAGE)
    if (body.claimMessage !== undefined && msg === undefined) return c.json({ error: 'too_long' }, 400)

    const finalCat = cat ?? null
    const finalRename = rename ?? null
    const finalMsg = msg ?? null

    if (!finalCat && !finalRename && !finalMsg) {
      await pool.query('DELETE FROM ticket_profiles WHERE guild_id = $1 AND user_id = $2', [a.id, targetUserId])
      return c.json({ ok: true, cleared: true })
    }

    await ensureGuildRow(a.id)
    await pool.query(
      `INSERT INTO ticket_profiles (guild_id, user_id, claim_category_id, claim_rename_template, claim_message, updated_at)
       VALUES ($1, $2, $3, $4, $5, NOW())
       ON CONFLICT (guild_id, user_id) DO UPDATE SET
         claim_category_id = EXCLUDED.claim_category_id,
         claim_rename_template = EXCLUDED.claim_rename_template,
         claim_message = EXCLUDED.claim_message,
         updated_at = NOW()`,
      [a.id, targetUserId, finalCat, finalRename, finalMsg]
    )
    return c.json({ ok: true })
  } catch (err) {
    console.error('[dashboard] ticket profile save failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}
