import type { Context } from 'hono'
import { getSession } from './auth.ts'
import { pool } from './db.ts'
import { BOT_TOKEN, botGuildIds, canManage, discord, lookup, userGuilds } from './guilds.ts'
import { forgetGuildRow } from './redis.ts'

// Anonymous confessions: /confession menu, /confession block, /confession unblock and /confession author
// (adore/commands/fun/confession.py, commands/security/overview.py -> ConfessionsPanel).
// Same rules as the bot: Manage Server for settings/blocks/removals; real server owner ONLY for author lookup,
// and confessions posted while Anonymous was on never reveal their author.
const BOT_API = process.env.BOT_API_URL || 'http://adore:8080'
const BOT_API_TOKEN = process.env.INTERNAL_API_TOKEN || ''
const TEXT = 0, NEWS = 5, PUBLIC_THREAD = 11
const SNOWFLAKE = /^\d{17,20}$/
const MAX_MESSAGE = 2000
const MAX_WORD = 100
const MAX_COOLDOWN = 1440
const MAX_DAYS = 9999
const PAGE_SIZE = 50

export const DEFAULT_MESSAGE =
  '{container}$v{section: ### Confession #{confession.number} && button && secondary && Report}$v{text: {confession.text}}'

async function access(c: Context) {
  const session = getSession(c)
  if (!session) return { error: c.json({ error: 'logged_out' }, 401) }
  const id = c.req.param('id') ?? ''
  const [mine, bot] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
  const g = mine.find((x) => x.id === id)
  if (!g || !bot.has(id) || !canManage(g)) return { error: c.json({ error: 'not_found' }, 404) }
  return { id, userId: session.id, isOwner: g.owner }
}

type Channel = { id: string; name: string; type: number; position: number }
async function guildChannels(guildId: string) {
  const [list, active] = await Promise.all([
    discord<Channel[]>(`/guilds/${guildId}/channels`, `Bot ${BOT_TOKEN}`),
    discord<{ threads: Channel[] }>(`/guilds/${guildId}/threads/active`, `Bot ${BOT_TOKEN}`).catch(() => ({ threads: [] }))
  ])
  const text = list.filter((ch) => ch.type === TEXT || ch.type === NEWS).sort((x, y) => x.position - y.position)
  const threads = active.threads.filter((t) => t.type === PUBLIC_THREAD)
  return {
    channels: [...text, ...threads].map((ch) => ({ id: ch.id, name: ch.name, thread: ch.type === PUBLIC_THREAD })),
    reportChannels: text.map((ch) => ({ id: ch.id, name: ch.name }))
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

async function upsertConfig(guildId: string, values: Record<string, unknown>) {
  const cols = Object.keys(values)
  if (!cols.length) return
  await ensureGuildRow(guildId)
  const placeholders = cols.map((_, i) => `$${i + 2}`).join(', ')
  const updates = cols.map((col) => `${col} = EXCLUDED.${col}`).join(', ')
  await pool.query(
    `INSERT INTO guild_confession_config (guild_id, ${cols.join(', ')})
     VALUES ($1, ${placeholders})
     ON CONFLICT (guild_id) DO UPDATE SET ${updates}, updated_at = NOW()`,
    [guildId, ...Object.values(values)]
  )
}

async function botCall(c: Context, path: string, body: Record<string, unknown>, timeout = 20_000) {
  const a = await access(c)
  if ('error' in a) return a.error
  if (!BOT_API_TOKEN) return c.json({ error: 'offline' }, 503)
  const res = await fetch(`${BOT_API}/internal/confessions/${a.id}/${path}`, {
    method: 'POST',
    headers: { authorization: `Bearer ${BOT_API_TOKEN}`, 'content-type': 'application/json' },
    body: JSON.stringify({ ...body, user: a.userId }),
    signal: AbortSignal.timeout(timeout)
  }).catch(() => null)
  if (!res) return c.json({ error: 'offline' }, 503)
  return c.json(await res.json().catch(() => ({})), res.status as 200)
}

export async function getConfessions(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const { id } = a
    const [cfgRow, wordsRes, blocksRes, countRes, ch, roles] = await Promise.all([
      pool
        .query<{
          channel_id: string | null
          logs_channel_id: string | null
          message: string | null
          is_enabled: boolean
          anonymous: boolean
          cooldown_minutes: number
          required_role_id: string | null
          min_member_days: number
          allow_attachments: boolean
          allow_links: boolean
          allow_mentions: boolean
        }>(
          `SELECT channel_id::text, logs_channel_id::text, message, is_enabled, anonymous, cooldown_minutes,
                  required_role_id::text, min_member_days, allow_attachments, allow_links, allow_mentions
           FROM guild_confession_config WHERE guild_id = $1`,
          [id]
        )
        .then((r) => r.rows[0] ?? null),
      pool.query<{ word: string }>('SELECT word FROM guild_confession_blacklist WHERE guild_id = $1 ORDER BY word ASC', [id]),
      // ORDER BY user_id matches ConfessionsPanel.get_blocked_ids (never leaks newest anonymous block order)
      pool.query<{ user_id: string; blocked_by: string | null; created_at: Date }>(
        'SELECT user_id::text, blocked_by::text, created_at FROM guild_confession_blocks WHERE guild_id = $1 ORDER BY user_id ASC',
        [id]
      ),
      pool.query<{ total: number }>('SELECT COUNT(*)::int AS total FROM guild_confessions WHERE guild_id = $1', [id]),
      guildChannels(id),
      guildRoles(id)
    ])

    const idsToLookup = blocksRes.rows.flatMap((r) => (r.blocked_by ? [r.user_id, r.blocked_by] : [r.user_id]))
    const people = idsToLookup.length ? await lookup(id, idsToLookup) : new Map()
    const userOf = (uid: string) => {
      const p = people.get(uid)
      return p ? { id: p.id, name: p.name, avatar: p.avatar } : { id: uid, name: 'Unknown member', avatar: null }
    }

    return c.json({
      config: {
        enabled: cfgRow ? cfgRow.is_enabled : true,
        channelId: cfgRow?.channel_id ?? null,
        logsChannelId: cfgRow?.logs_channel_id ?? null,
        message: cfgRow?.message ?? null,
        defaultMessage: DEFAULT_MESSAGE,
        anonymous: cfgRow ? cfgRow.anonymous : false,
        cooldownMinutes: cfgRow ? Number(cfgRow.cooldown_minutes) : 0,
        requiredRoleId: cfgRow?.required_role_id ?? null,
        minMemberDays: cfgRow ? Number(cfgRow.min_member_days) : 0,
        allowAttachments: cfgRow ? cfgRow.allow_attachments : true,
        allowLinks: cfgRow ? cfgRow.allow_links : true,
        allowMentions: cfgRow ? cfgRow.allow_mentions : false
      },
      stats: { total: countRes.rows[0]?.total ?? 0 },
      words: wordsRes.rows.map((r) => r.word),
      blocked: blocksRes.rows.map((r) => ({
        user: userOf(r.user_id),
        blockedBy: r.blocked_by ? userOf(r.blocked_by) : null,
        at: r.created_at
      })),
      channels: ch.channels,
      reportChannels: ch.reportChannels,
      roles,
      isOwner: a.isOwner
    })
  } catch (err) {
    console.error('[dashboard] confessions failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function saveConfessions(c: Context) {
  const body = await c.req.json<Record<string, unknown>>().catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const { id, userId } = a

    // ---- Blocked words ----
    if (body.words && typeof body.words === 'object') {
      const rawAdd = (body.words as { add?: unknown }).add
      if (!Array.isArray(rawAdd)) return c.json({ error: 'bad_request' }, 400)
      const clean = [...new Set(rawAdd.map((w) => (typeof w === 'string' ? w.trim().toLowerCase() : '')).filter(Boolean))]
      if (!clean.length) return c.json({ error: 'no_word' }, 400)
      if (clean.some((w) => w.length > MAX_WORD)) return c.json({ error: 'word_long' }, 400)
      await ensureGuildRow(id)
      let added = 0
      for (const word of clean) {
        const res = await pool.query(
          `INSERT INTO guild_confession_blacklist (guild_id, word, added_by, created_at)
           VALUES ($1, $2, $3, NOW()) ON CONFLICT (guild_id, word) DO NOTHING`,
          [id, word, userId]
        )
        if (res.rowCount) added++
      }
      if (!added) return c.json({ error: 'word_there' }, 409)
      return c.json({ ok: true, added })
    }

    if (body.word && typeof body.word === 'object') {
      const remove = (body.word as { remove?: unknown }).remove
      if (typeof remove !== 'string' || !remove.trim()) return c.json({ error: 'bad_request' }, 400)
      await pool.query('DELETE FROM guild_confession_blacklist WHERE guild_id = $1 AND word = $2', [id, remove.trim().toLowerCase()])
      return c.json({ ok: true })
    }

    if (body.resetWords === true) {
      await pool.query('DELETE FROM guild_confession_blacklist WHERE guild_id = $1', [id])
      return c.json({ ok: true })
    }

    // ---- Unblock by member ID or confession number ----
    if (body.unblock && typeof body.unblock === 'object') {
      const u = body.unblock as { userId?: unknown; number?: unknown }
      if (typeof u.userId === 'string' && SNOWFLAKE.test(u.userId)) {
        const res = await pool.query('DELETE FROM guild_confession_blocks WHERE guild_id = $1 AND user_id = $2', [id, u.userId])
        if (!res.rowCount) return c.json({ error: 'not_blocked' }, 404)
        return c.json({ ok: true, byNumber: false })
      }
      if (u.number !== undefined) {
        const num = Number(u.number)
        if (!Number.isInteger(num) || num <= 0) return c.json({ error: 'bad_number' }, 400)
        const row = await pool.query<{ author_id: string }>('SELECT author_id::text FROM guild_confessions WHERE guild_id = $1 AND number = $2', [id, num])
        if (!row.rows[0]) return c.json({ error: 'no_confession' }, 404)
        const res = await pool.query('DELETE FROM guild_confession_blocks WHERE guild_id = $1 AND user_id = $2', [id, row.rows[0].author_id])
        if (!res.rowCount) return c.json({ error: 'not_blocked' }, 404)
        return c.json({ ok: true, byNumber: true })
      }
      return c.json({ error: 'bad_request' }, 400)
    }

    // ---- Config settings ----
    const patch: Record<string, unknown> = {}

    if (typeof body.enabled === 'boolean') {
      if (body.enabled) {
        const current = await pool.query<{ channel_id: string | null }>('SELECT channel_id::text FROM guild_confession_config WHERE guild_id = $1', [id])
        if (!current.rows[0]?.channel_id) return c.json({ error: 'no_channel' }, 409)
      }
      patch.is_enabled = body.enabled
    }

    if (typeof body.anonymous === 'boolean') patch.anonymous = body.anonymous

    if (body.cooldownMinutes !== undefined) {
      const n = Number(body.cooldownMinutes)
      if (!Number.isInteger(n) || n < 0 || n > MAX_COOLDOWN) return c.json({ error: 'bad_cooldown' }, 400)
      patch.cooldown_minutes = n
    }

    if (body.minMemberDays !== undefined) {
      const n = Number(body.minMemberDays)
      if (!Number.isInteger(n) || n < 0 || n > MAX_DAYS) return c.json({ error: 'bad_days' }, 400)
      patch.min_member_days = n
    }

    if (body.requiredRoleId !== undefined) {
      if (body.requiredRoleId === null || body.requiredRoleId === '') {
        patch.required_role_id = null
      } else if (typeof body.requiredRoleId === 'string' && SNOWFLAKE.test(body.requiredRoleId) && body.requiredRoleId !== id) {
        const roles = await guildRoles(id)
        if (!roles.some((r) => r.id === body.requiredRoleId)) return c.json({ error: 'bad_role' }, 400)
        patch.required_role_id = body.requiredRoleId
      } else {
        return c.json({ error: 'bad_role' }, 400)
      }
    }

    if (typeof body.allowAttachments === 'boolean') patch.allow_attachments = body.allowAttachments
    if (typeof body.allowLinks === 'boolean') patch.allow_links = body.allowLinks
    if (typeof body.allowMentions === 'boolean') patch.allow_mentions = body.allowMentions

    if (body.message !== undefined) {
      if (body.message === null) {
        patch.message = null
      } else if (typeof body.message === 'string') {
        const trimmed = body.message.trim()
        if (trimmed.length > MAX_MESSAGE) return c.json({ error: 'too_long' }, 400)
        patch.message = trimmed || null
      } else {
        return c.json({ error: 'bad_request' }, 400)
      }
    }

    if (!Object.keys(patch).length) return c.json({ error: 'bad_request' }, 400)
    await upsertConfig(id, patch)
    return c.json({ ok: true })
  } catch (err) {
    console.error('[dashboard] confessions save failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

// Setting a confession channel goes through the bot (checks permissions + posts the Confess button panel).
// Clearing it (null) writes directly to Postgres so it works even if the bot is restarting.
export async function setConfessionChannel(c: Context) {
  const body = await c.req.json<{ channel?: string | null }>().catch(() => null)
  if (!body || (body.channel !== null && typeof body.channel !== 'string')) return c.json({ error: 'bad_request' }, 400)
  if (!body.channel) {
    const a = await access(c)
    if ('error' in a) return a.error
    await upsertConfig(a.id, { channel_id: null })
    return c.json({ ok: true, channelId: null })
  }
  if (!SNOWFLAKE.test(body.channel)) return c.json({ error: 'bad_channel' }, 400)
  return botCall(c, 'channel', { channel: body.channel })
}

export async function setConfessionReports(c: Context) {
  const body = await c.req.json<{ channel?: string | null }>().catch(() => null)
  if (!body || (body.channel !== null && typeof body.channel !== 'string')) return c.json({ error: 'bad_request' }, 400)
  if (!body.channel) {
    const a = await access(c)
    if ('error' in a) return a.error
    await upsertConfig(a.id, { logs_channel_id: null })
    return c.json({ ok: true, logsChannelId: null })
  }
  if (!SNOWFLAKE.test(body.channel)) return c.json({ error: 'bad_channel' }, 400)
  return botCall(c, 'reports', { channel: body.channel })
}

export async function resendConfessionPanel(c: Context) {
  return botCall(c, 'resend', {})
}

export async function previewConfessionMessage(c: Context) {
  const body = await c.req.json<{ message?: string | null }>().catch(() => null)
  if (!body || (body.message !== null && body.message !== undefined && typeof body.message !== 'string')) {
    return c.json({ error: 'bad_request' }, 400)
  }
  return botCall(c, 'preview', { message: body.message ?? null })
}

export async function blockConfessionTarget(c: Context) {
  const body = await c.req.json<{ userId?: string; number?: number }>().catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  const hasUser = typeof body.userId === 'string' && SNOWFLAKE.test(body.userId)
  const num = body.number !== undefined ? Number(body.number) : NaN
  const hasNumber = Number.isInteger(num) && num > 0
  if (!hasUser && !hasNumber) return c.json({ error: 'bad_request' }, 400)
  return botCall(c, 'block', hasNumber ? { number: num } : { userId: body.userId })
}

export async function removeConfession(c: Context) {
  const body = await c.req.json<{ number?: number }>().catch(() => null)
  const num = Number(body?.number)
  if (!Number.isInteger(num) || num <= 0) return c.json({ error: 'bad_request' }, 400)
  return botCall(c, 'remove', { number: num })
}

// Recent confessions (newest first, 50 at a time). NEVER selects or returns author_id!
export async function listConfessions(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const q = (c.req.query('q') ?? '').trim()
    const beforeRaw = c.req.query('before')
    const before = beforeRaw && /^\d+$/.test(beforeRaw) ? Number(beforeRaw) : null

    const params: unknown[] = [a.id]
    const where = ['guild_id = $1']
    if (before) {
      params.push(before)
      where.push(`number < $${params.length}`)
    }
    if (q) {
      const stripped = q.replace(/^#/, '')
      if (/^\d+$/.test(stripped)) {
        params.push(Number(stripped))
        params.push(`%${q}%`)
        where.push(`(number = $${params.length - 1} OR content ILIKE $${params.length})`)
      } else {
        params.push(`%${q}%`)
        where.push(`content ILIKE $${params.length}`)
      }
    }
    params.push(PAGE_SIZE + 1)

    const { rows } = await pool.query<{
      id: string
      channel_id: string
      message_id: string | null
      content: string
      anonymous: boolean
      created_at: Date
    }>(
      `SELECT number::text AS id, channel_id::text, message_id::text, content, anonymous, created_at
       FROM guild_confessions
       WHERE ${where.join(' AND ')}
       ORDER BY number DESC
       LIMIT $${params.length}`,
      params
    )

    const more = rows.length > PAGE_SIZE
    const entries = rows.slice(0, PAGE_SIZE).map((r) => ({
      id: Number(r.id),
      channelId: r.channel_id,
      messageId: r.message_id,
      content: r.content,
      anonymous: r.anonymous,
      at: r.created_at
    }))
    return c.json({ entries, more })
  } catch (err) {
    console.error('[dashboard] confessions list failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

// /confession author <number>: real server owner ONLY (never fake owner, never admin), and never when anonymous was on.
export async function getConfessionAuthor(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    if (!a.isOwner) return c.json({ error: 'owner_only' }, 403)
    const raw = c.req.param('number') ?? ''
    if (!/^\d+$/.test(raw)) return c.json({ error: 'bad_number' }, 400)
    const num = Number(raw)
    if (!Number.isSafeInteger(num) || num <= 0) return c.json({ error: 'bad_number' }, 400)

    const { rows } = await pool.query<{ id: string; author_id: string; anonymous: boolean }>(
      'SELECT number::text AS id, author_id::text, anonymous FROM guild_confessions WHERE guild_id = $1 AND number = $2',
      [a.id, num]
    )
    const row = rows[0]
    if (!row) return c.json({ error: 'not_found' }, 404)
    if (row.anonymous) return c.json({ error: 'anonymous' }, 403)

    const found = await lookup(a.id, [row.author_id])
    const p = found.get(row.author_id)
    const author = p ? { id: p.id, name: p.name, avatar: p.avatar } : { id: row.author_id, name: 'Unknown member', avatar: null }
    return c.json({ number: Number(row.id), author })
  } catch (err) {
    console.error('[dashboard] confession author failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}
