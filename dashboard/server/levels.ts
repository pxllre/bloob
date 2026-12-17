import type { Context } from 'hono'
import { getSession } from './auth.ts'
import { botGuildIds, canManage, isAdmin, userGuilds } from './guilds.ts'

// Levels: /levels menu, roles, sync, cleanup, reset, setlevel, setxp and leaderboard (adore/commands/server/levels.py,
// commands/security/overview.py -> LevelsPanel). Same rule as /levels menu and every admin command: Administrator.
// Runs through bloob's internal API (adore/api/routes/levels.py) so event_cache, Redis leaderboards, role hierarchy
// and dangerous permission checks stay in lockstep with the bot.
const BOT_API = process.env.BOT_API_URL || 'http://adore:8080'
const BOT_API_TOKEN = process.env.INTERNAL_API_TOKEN || ''
const SNOWFLAKE = /^\d{17,20}$/

async function access(c: Context) {
  const session = getSession(c)
  if (!session) return { error: c.json({ error: 'logged_out' }, 401) }
  const id = c.req.param('id') ?? ''
  const [mine, bot] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
  const g = mine.find((x) => x.id === id)
  if (!g || !bot.has(id) || !canManage(g)) return { error: c.json({ error: 'not_found' }, 404) }
  if (!isAdmin(g)) return { error: c.json({ error: 'admin_only' }, 403) }
  return { id, userId: session.id }
}

async function botGet(c: Context, path: string, timeout = 20_000) {
  const a = await access(c)
  if ('error' in a) return a.error
  if (!BOT_API_TOKEN) return c.json({ error: 'offline' }, 503)
  const res = await fetch(`${BOT_API}/internal/levels/${a.id}${path}`, {
    headers: { authorization: `Bearer ${BOT_API_TOKEN}` },
    signal: AbortSignal.timeout(timeout)
  }).catch(() => null)
  if (!res) return c.json({ error: 'offline' }, 503)
  return c.json(await res.json().catch(() => ({})), res.status as 200)
}

async function botPost(c: Context, path: string, body: Record<string, unknown>, timeout = 20_000) {
  const a = await access(c)
  if ('error' in a) return a.error
  if (!BOT_API_TOKEN) return c.json({ error: 'offline' }, 503)
  const res = await fetch(`${BOT_API}/internal/levels/${a.id}${path}`, {
    method: 'POST',
    headers: { authorization: `Bearer ${BOT_API_TOKEN}`, 'content-type': 'application/json' },
    body: JSON.stringify({ ...body, user: a.userId }),
    signal: AbortSignal.timeout(timeout)
  }).catch(() => null)
  if (!res) return c.json({ error: 'offline' }, 503)
  return c.json(await res.json().catch(() => ({})), res.status as 200)
}

export const getLevels = (c: Context) => botGet(c, '')

export function getLevelsLeaderboard(c: Context) {
  const params = new URLSearchParams()
  const q = (c.req.query('q') ?? '').trim()
  if (q) params.set('q', q)
  const limit = Number(c.req.query('limit') ?? 100)
  if (Number.isInteger(limit) && limit > 0) params.set('limit', String(Math.min(limit, 250)))
  const qs = params.toString()
  return botGet(c, `/leaderboard${qs ? `?${qs}` : ''}`)
}

export async function saveLevelsSettings(c: Context) {
  const body = await c.req.json<Record<string, unknown>>().catch(() => null)
  if (!body || typeof body !== 'object') return c.json({ error: 'bad_request' }, 400)
  return botPost(c, '/settings', body)
}

export async function previewLevelMessage(c: Context) {
  const body = await c.req.json<{ message?: string | null }>().catch(() => null)
  if (!body || (body.message !== null && body.message !== undefined && typeof body.message !== 'string')) {
    return c.json({ error: 'bad_request' }, 400)
  }
  return botPost(c, '/preview', { message: body.message ?? null })
}

export async function manageLevelRoles(c: Context) {
  const body = await c.req.json<{ action?: string; roleId?: string; level?: number }>().catch(() => null)
  if (!body || (body.action !== 'add' && body.action !== 'remove')) return c.json({ error: 'bad_request' }, 400)
  const level = Number(body.level)
  if (!Number.isInteger(level) || level < 1 || level > 100) return c.json({ error: 'bad_level' }, 400)
  if (body.action === 'add' && (typeof body.roleId !== 'string' || !SNOWFLAKE.test(body.roleId))) {
    return c.json({ error: 'bad_role' }, 400)
  }
  return botPost(c, '/roles', { action: body.action, roleId: body.roleId ?? null, level })
}

export const syncLevelRoles = (c: Context) => botPost(c, '/sync', {}, 120_000)

export async function setMemberLevel(c: Context) {
  const body = await c.req.json<{ userId?: string; level?: number; xp?: number }>().catch(() => null)
  if (!body || typeof body.userId !== 'string' || !SNOWFLAKE.test(body.userId)) return c.json({ error: 'bad_request' }, 400)
  const hasLevel = body.level !== undefined && body.level !== null
  const hasXp = body.xp !== undefined && body.xp !== null
  if (hasLevel === hasXp) return c.json({ error: 'bad_request' }, 400)
  return botPost(c, '/member', { userId: body.userId, level: hasLevel ? Number(body.level) : null, xp: hasXp ? Number(body.xp) : null })
}

export const cleanupLevels = (c: Context) => botPost(c, '/cleanup', {}, 120_000)

export const resetLevels = (c: Context) => botPost(c, '/reset', {}, 30_000)
