import type { Context } from 'hono'
import { getSession } from './auth.ts'
import { pool } from './db.ts'
import { BOT_TOKEN, botGuildIds, canManage, discord, lookup, userGuilds } from './guilds.ts'
import { forgetGuildRow, forgetKeys } from './redis.ts'

// Birthdays: /birthday menu, /birthday enable|disable, /birthday channel, /birthday role, /birthday message,
// /birthday list, /birthday view, and /birthday set|remove (adore/commands/information/profile/birthday.py,
// commands/security/overview.py -> BirthdayPanel, services/birthday.py).
// Same rules as the bot: Manage Server for server config; the logged-in user can also set/remove their own birthday.
const BOT_API = process.env.BOT_API_URL || 'http://adore:8080'
const BOT_API_TOKEN = process.env.INTERNAL_API_TOKEN || ''
const TEXT = 0, NEWS = 5, PUBLIC_THREAD = 11
const SNOWFLAKE = /^\d{17,20}$/
const MAX_MESSAGE = 2000
const DAYS_IN_MONTH = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]

export const DEFAULT_MESSAGE = 'everyone wish {user.mention} a very happy birthday!!'

type ChannelOut = { id: string; name: string; thread: boolean; canSend?: boolean; canEmbed?: boolean }
type RoleOut = {
  id: string
  name: string
  color: number
  assignable?: boolean
  reason?: string | null
  dangerousPerms?: string[]
}
type BotMeta = {
  canManageRoles: boolean
  channels: ChannelOut[]
  roles: RoleOut[]
}

function validTimezone(tz: string | null): string | null {
  if (!tz) return null
  try {
    new Intl.DateTimeFormat('en-US', { timeZone: tz })
    return tz
  } catch {
    return null
  }
}

async function memberAccess(c: Context) {
  const session = getSession(c)
  if (!session) return { error: c.json({ error: 'logged_out' }, 401) }
  const id = c.req.param('id') ?? ''
  const [mine, bot] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
  const g = mine.find((x) => x.id === id)
  if (!g || !bot.has(id)) return { error: c.json({ error: 'not_found' }, 404) }
  return { id, userId: session.id, manage: canManage(g) }
}

async function access(c: Context) {
  const a = await memberAccess(c)
  if ('error' in a) return a
  if (!a.manage) return { error: c.json({ error: 'not_found' }, 404) }
  return { id: a.id, userId: a.userId }
}

type Channel = { id: string; name: string; type: number; position: number }
async function guildChannels(guildId: string): Promise<ChannelOut[]> {
  const [list, active] = await Promise.all([
    discord<Channel[]>(`/guilds/${guildId}/channels`, `Bot ${BOT_TOKEN}`),
    discord<{ threads: Channel[] }>(`/guilds/${guildId}/threads/active`, `Bot ${BOT_TOKEN}`).catch(() => ({ threads: [] }))
  ])
  const text = list.filter((ch) => ch.type === TEXT || ch.type === NEWS).sort((x, y) => x.position - y.position)
  const threads = active.threads.filter((t) => t.type === PUBLIC_THREAD)
  return [...text, ...threads].map((ch) => ({ id: ch.id, name: ch.name, thread: ch.type === PUBLIC_THREAD }))
}

// Fallback when bot internal API is unreachable: roles excluding @everyone and managed roles
async function guildRoles(guildId: string): Promise<RoleOut[]> {
  const list = await discord<{ id: string; name: string; color: number; position: number; managed: boolean }[]>(`/guilds/${guildId}/roles`, `Bot ${BOT_TOKEN}`)
  return list
    .filter((r) => r.id !== guildId && !r.managed)
    .sort((x, y) => y.position - x.position)
    .map(({ id, name, color }) => ({ id, name, color }))
}

async function fetchBotMeta(guildId: string): Promise<BotMeta | null> {
  if (!BOT_API_TOKEN) return null
  const res = await fetch(`${BOT_API}/internal/birthdays/${guildId}/meta`, {
    headers: { authorization: `Bearer ${BOT_API_TOKEN}` },
    signal: AbortSignal.timeout(5_000)
  }).catch(() => null)
  if (!res?.ok) return null
  const json = (await res.json().catch(() => null)) as (BotMeta & { ok?: boolean }) | null
  if (!json?.ok) return null
  return { canManageRoles: !!json.canManageRoles, channels: json.channels ?? [], roles: json.roles ?? [] }
}

async function emitSettingsLog(guildId: string, userId: string, lines: string[]) {
  if (!BOT_API_TOKEN || !lines.length) return
  await fetch(`${BOT_API}/internal/birthdays/${guildId}/log`, {
    method: 'POST',
    headers: { authorization: `Bearer ${BOT_API_TOKEN}`, 'content-type': 'application/json' },
    body: JSON.stringify({ user: userId, lines }),
    signal: AbortSignal.timeout(4_000)
  }).catch(() => null)
}

async function ensureGuildRow(guildId: string) {
  const created = await pool.query('INSERT INTO guilds (guild_id) VALUES ($1) ON CONFLICT (guild_id) DO NOTHING', [guildId])
  if (created.rowCount) await forgetGuildRow(guildId)
}

async function upsertConfig(guildId: string, values: Record<string, unknown>) {
  const cols = Object.keys(values)
  if (!cols.length) return
  await ensureGuildRow(guildId)
  const placeholders = cols.map((_, i) => `$${i + 2}`).join(', ')
  const updates = cols.map((col) => `${col} = EXCLUDED.${col}`).join(', ')
  await pool.query(
    `INSERT INTO guild_birthday (guild_id, ${cols.join(', ')})
     VALUES ($1, ${placeholders})
     ON CONFLICT (guild_id) DO UPDATE SET ${updates}`,
    [guildId, ...Object.values(values)]
  )
}

async function botCall(c: Context, path: string, body: Record<string, unknown>, timeout = 20_000) {
  const a = await access(c)
  if ('error' in a) return a.error
  if (!BOT_API_TOKEN) return c.json({ error: 'offline' }, 503)
  const res = await fetch(`${BOT_API}/internal/birthdays/${a.id}/${path}`, {
    method: 'POST',
    headers: { authorization: `Bearer ${BOT_API_TOKEN}`, 'content-type': 'application/json' },
    body: JSON.stringify({ ...body, user: a.userId }),
    signal: AbortSignal.timeout(timeout)
  }).catch(() => null)
  if (!res) return c.json({ error: 'offline' }, 503)
  return c.json(await res.json().catch(() => ({})), res.status as 200)
}

export async function getBirthdayConfig(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const { id, userId } = a

    const [cfgRow, grantsRes, countRes, historyRes, meRow, botMeta] = await Promise.all([
      pool
        .query<{
          enabled: boolean | null
          channel_id: string | null
          role_id: string | null
          message: string | null
          allow_mentions: boolean | null
        }>(
          `SELECT enabled, channel_id::text, role_id::text, message, allow_mentions
           FROM guild_birthday WHERE guild_id = $1`,
          [id]
        )
        .then((r) => r.rows[0] ?? null),
      pool.query<{ id: number; user_id: string; role_id: string; expires_at: Date; created_at: Date }>(
        `SELECT id, user_id::text, role_id::text, expires_at, created_at
         FROM birthday_role_grants
         WHERE guild_id = $1 AND expires_at > NOW()
         ORDER BY expires_at ASC`,
        [id]
      ),
      pool.query<{ total: number }>('SELECT COUNT(*)::int AS total FROM birthday_guild_log WHERE guild_id = $1', [id]),
      pool.query<{ user_id: string; celebrated_on: string }>(
        `SELECT user_id::text, TO_CHAR(celebrated_on, 'YYYY-MM-DD') AS celebrated_on
         FROM birthday_guild_log
         WHERE guild_id = $1
         ORDER BY celebrated_on DESC, user_id DESC
         LIMIT 50`,
        [id]
      ),
      pool
        .query<{ month: number | null; day: number | null; timezone: string | null }>(
          `SELECT EXTRACT(MONTH FROM birthday)::int AS month, EXTRACT(DAY FROM birthday)::int AS day, timezone
           FROM users WHERE user_id = $1`,
          [userId]
        )
        .then((r) => r.rows[0] ?? null),
      fetchBotMeta(id)
    ])

    let channels: ChannelOut[]
    let roles: RoleOut[]
    if (botMeta) {
      channels = botMeta.channels
      roles = botMeta.roles
    } else {
      ;[channels, roles] = await Promise.all([guildChannels(id), guildRoles(id)])
    }

    const memberIds = [...new Set([...grantsRes.rows.map((r) => r.user_id), ...historyRes.rows.map((r) => r.user_id)])]
    const people = memberIds.length ? await lookup(id, memberIds) : new Map()
    const userOf = (uid: string) => {
      const p = people.get(uid)
      return p ? { id: p.id, name: p.name, avatar: p.avatar } : { id: uid, name: 'Unknown member', avatar: null }
    }

    const myTimezone = validTimezone(meRow?.timezone ?? null)

    return c.json({
      config: {
        enabled: !!cfgRow?.enabled,
        channelId: cfgRow?.channel_id ?? null,
        roleId: cfgRow?.role_id ?? null,
        message: cfgRow?.message ?? null,
        defaultMessage: DEFAULT_MESSAGE,
        allowMentions: !!cfgRow?.allow_mentions
      },
      bot: {
        online: !!botMeta,
        canManageRoles: botMeta ? botMeta.canManageRoles : null
      },
      stats: {
        celebrated: countRes.rows[0]?.total ?? 0
      },
      activeGrants: grantsRes.rows.map((r) => ({
        id: r.id,
        user: userOf(r.user_id),
        roleId: r.role_id,
        expiresAt: r.expires_at,
        createdAt: r.created_at
      })),
      recentCelebrations: historyRes.rows.map((r) => ({
        user: userOf(r.user_id),
        celebratedOn: r.celebrated_on
      })),
      myBirthday: meRow && meRow.month && meRow.day ? { month: meRow.month, day: meRow.day, timezone: myTimezone } : null,
      myTimezone,
      channels,
      roles
    })
  } catch (err) {
    console.error('[dashboard] birthday config failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function saveBirthdayConfig(c: Context) {
  const body = await c.req.json<Record<string, unknown>>().catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const { id, userId } = a

    const current = (
      await pool.query<{
        enabled: boolean | null
        channel_id: string | null
        message: string | null
        allow_mentions: boolean | null
      }>('SELECT enabled, channel_id::text, message, allow_mentions FROM guild_birthday WHERE guild_id = $1', [id])
    ).rows[0]

    const patch: Record<string, unknown> = {}
    let mentionFlagStripped = false

    if (typeof body.enabled === 'boolean') {
      if (body.enabled && !current?.channel_id) return c.json({ error: 'no_channel' }, 409)
      patch.enabled = body.enabled
    }

    if (body.message !== undefined) {
      if (body.message === null) {
        patch.message = null
      } else if (typeof body.message === 'string') {
        let text = body.message
        if (text.includes('--mention')) {
          mentionFlagStripped = true
          text = text.replaceAll('--mention', '')
        }
        const trimmed = text.trim()
        if (trimmed.length > MAX_MESSAGE) return c.json({ error: 'too_long' }, 400)
        patch.message = trimmed || null
      } else {
        return c.json({ error: 'bad_request' }, 400)
      }
    }

    if (typeof body.allowMentions === 'boolean') {
      patch.allow_mentions = body.allowMentions
    }
    if (mentionFlagStripped && patch.message) {
      patch.allow_mentions = true
    }

    if (!Object.keys(patch).length) return c.json({ error: 'bad_request' }, 400)
    await upsertConfig(id, patch)

    const logLines: string[] = []
    if (typeof patch.enabled === 'boolean' && patch.enabled !== !!current?.enabled) {
      logLines.push(`**Enabled:** ${current?.enabled ? 'On' : 'Off'} → ${patch.enabled ? 'On' : 'Off'}`)
    }
    if ('message' in patch && (patch.message ?? null) !== (current?.message ?? null)) {
      const before = current?.message ? 'Custom' : 'Default'
      const after = patch.message ? 'Custom' : 'Default'
      logLines.push(before === after ? '**Message:** Updated custom message' : `**Message:** ${before} → ${after}`)
    }
    if (typeof patch.allow_mentions === 'boolean' && patch.allow_mentions !== !!current?.allow_mentions) {
      logLines.push(`**Allow pings:** ${current?.allow_mentions ? 'On' : 'Off'} → ${patch.allow_mentions ? 'On' : 'Off'}`)
    }
    if (logLines.length) void emitSettingsLog(id, userId, logLines)

    return c.json({
      ok: true,
      message: 'message' in patch ? (patch.message as string | null) : undefined,
      allowMentions: 'allow_mentions' in patch ? Boolean(patch.allow_mentions) : undefined,
      mentionFlagStripped
    })
  } catch (err) {
    console.error('[dashboard] birthday save failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

// Setting a birthday channel goes through the bot (checks Send Messages / Send Messages in Threads).
// Clearing it (null) writes directly to Postgres and turns celebrations off so enabled never stays true without a channel.
export async function setBirthdayChannel(c: Context) {
  const body = await c.req.json<{ channel?: string | null }>().catch(() => null)
  if (!body || (body.channel !== null && typeof body.channel !== 'string')) return c.json({ error: 'bad_request' }, 400)
  if (!body.channel) {
    const a = await access(c)
    if ('error' in a) return a.error
    const cur = (
      await pool.query<{ channel_id: string | null; enabled: boolean | null }>(
        'SELECT channel_id::text, enabled FROM guild_birthday WHERE guild_id = $1',
        [a.id]
      )
    ).rows[0]
    const wasEnabled = !!cur?.enabled
    await upsertConfig(a.id, { channel_id: null, enabled: false })
    const logLines: string[] = []
    if (cur?.channel_id) logLines.push(`**Channel:** <#${cur.channel_id}> → Not set`)
    if (wasEnabled) logLines.push('**Enabled:** On → Off')
    if (logLines.length) void emitSettingsLog(a.id, a.userId, logLines)
    return c.json({ ok: true, channelId: null, disabled: wasEnabled })
  }
  if (!SNOWFLAKE.test(body.channel)) return c.json({ error: 'bad_channel' }, 400)
  return botCall(c, 'channel', { channel: body.channel })
}

// Setting a birthday role goes through the bot (checks Manage Roles, hierarchy, managed, and dangerous perms).
// Clearing it (null) writes directly to Postgres so it works even if the bot is restarting.
export async function setBirthdayRole(c: Context) {
  const body = await c.req.json<{ role?: string | null }>().catch(() => null)
  if (!body || (body.role !== null && typeof body.role !== 'string')) return c.json({ error: 'bad_request' }, 400)
  if (!body.role) {
    const a = await access(c)
    if ('error' in a) return a.error
    const cur = (
      await pool.query<{ role_id: string | null }>('SELECT role_id::text FROM guild_birthday WHERE guild_id = $1', [a.id])
    ).rows[0]
    await upsertConfig(a.id, { role_id: null })
    if (cur?.role_id) void emitSettingsLog(a.id, a.userId, [`**Role:** <@&${cur.role_id}> → Not set`])
    return c.json({ ok: true, roleId: null })
  }
  if (!SNOWFLAKE.test(body.role)) return c.json({ error: 'bad_role' }, 400)
  return botCall(c, 'role', { role: body.role })
}

export async function revokeBirthdayGrant(c: Context) {
  const grantId = Number(c.req.param('grantId'))
  if (!Number.isInteger(grantId) || grantId <= 0) return c.json({ error: 'bad_request' }, 400)
  return botCall(c, `grants/${grantId}/revoke`, {})
}

export async function previewBirthdayMessage(c: Context) {
  const body = await c.req.json<{ message?: string | null }>().catch(() => null)
  if (!body || (body.message !== null && body.message !== undefined && typeof body.message !== 'string')) {
    return c.json({ error: 'bad_request' }, 400)
  }
  return botCall(c, 'preview', { message: body.message ?? null })
}

export async function testBirthdayMessage(c: Context) {
  const body = await c.req.json<{ message?: string | null; allowMentions?: boolean }>().catch(() => null)
  if (!body || (body.message !== null && body.message !== undefined && typeof body.message !== 'string')) {
    return c.json({ error: 'bad_request' }, 400)
  }
  return botCall(c, 'test', {
    message: body.message ?? null,
    allowMentions: typeof body.allowMentions === 'boolean' ? body.allowMentions : undefined
  })
}

// /birthday set & /birthday remove for the logged-in user (users.birthday, invalidates Redis user:<id>)
// Open to every member of the server, matching the bot's permission="none".
export async function saveMyBirthday(c: Context) {
  const body = await c.req.json<{ month?: number; day?: number; remove?: boolean }>().catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await memberAccess(c)
    if ('error' in a) return a.error
    const { userId } = a

    if (body.remove === true) {
      await pool.query('UPDATE users SET birthday = NULL WHERE user_id = $1', [userId])
      await forgetKeys(`user:${userId}`)
      return c.json({ ok: true, birthday: null })
    }

    const month = Number(body.month)
    const day = Number(body.day)
    if (!Number.isInteger(month) || month < 1 || month > 12 || !Number.isInteger(day) || day < 1 || day > DAYS_IN_MONTH[month - 1]) {
      return c.json({ error: 'bad_date' }, 400)
    }

    // Store with leap year 2000 so Feb 29 is always valid (matches Birthday.birthday_set)
    const iso = `2000-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`
    await pool.query('INSERT INTO system_users (user_id) VALUES ($1) ON CONFLICT (user_id) DO UPDATE SET last_seen = NOW()', [userId])
    await pool.query(
      `INSERT INTO users (user_id, birthday) VALUES ($1, $2::date)
       ON CONFLICT (user_id) DO UPDATE SET birthday = EXCLUDED.birthday`,
      [userId, iso]
    )
    await forgetKeys(`user:${userId}`)
    const tzRow = await pool.query<{ timezone: string | null }>('SELECT timezone FROM users WHERE user_id = $1', [userId])
    const timezone = validTimezone(tzRow.rows[0]?.timezone ?? null)
    return c.json({ ok: true, birthday: { month, day, timezone }, myTimezone: timezone })
  } catch (err) {
    console.error('[dashboard] my birthday save failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}
