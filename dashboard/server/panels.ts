import type { Context } from 'hono'
import { getSession } from './auth.ts'
import { botGuildIds, canManage, isAdmin, userGuilds } from './guilds.ts'

// The Server Logs and VoiceMaster pages. Like the Music page, they go through bloob's internal API
// (adore/api/routes/settings.py -> services/settings_web.py), so the bot does what /logs and /voicemaster do, with
// their checks. Who may open them follows the bot's panels: /logs menu needs Manage Server, /voicemaster menu Administrator.
const BOT_API = process.env.BOT_API_URL || 'http://adore:8080'
const BOT_TOKEN = process.env.INTERNAL_API_TOKEN || ''

type Page = 'logs' | 'voicemaster'

async function access(c: Context, page: Page) {
  const session = getSession(c)
  if (!session) return { error: c.json({ error: 'logged_out' }, 401) }
  const id = c.req.param('id') ?? ''
  const [mine, bot] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
  const g = mine.find((x) => x.id === id)
  if (!g || !bot.has(id) || !canManage(g)) return { error: c.json({ error: 'not_found' }, 404) }
  if (page === 'voicemaster' && !isAdmin(g)) return { error: c.json({ error: 'admin_only' }, 403) }
  return { id, userId: session.id }
}

export async function bot(path: string, init?: RequestInit) {
  if (!BOT_TOKEN) return null
  return fetch(`${BOT_API}/internal/settings${path}`, {
    ...init,
    headers: { authorization: `Bearer ${BOT_TOKEN}`, 'content-type': 'application/json' },
    // setting VoiceMaster up or making forum posts takes a few Discord calls
    signal: AbortSignal.timeout(30_000)
  }).catch(() => null)
}

const read = (page: Page, sub = '') => async (c: Context) => {
  const a = await access(c, page)
  if ('error' in a) return a.error
  const res = await bot(`/${a.id}/${page}${sub}`)
  if (!res?.ok) return c.json({ error: 'offline' }, 503)
  return c.json(await res.json())
}

const write = (page: Page) => async (c: Context) => {
  const body = await c.req.json().catch(() => null)
  if (!body || typeof body.action !== 'string') return c.json({ error: 'bad_request' }, 400)
  const a = await access(c, page)
  if ('error' in a) return a.error
  const res = await bot(`/${a.id}/${page}`, { method: 'POST', body: JSON.stringify({ ...body, user: a.userId }) })
  if (!res) return c.json({ error: 'offline' }, 503)
  return c.json(await res.json().catch(() => ({})), res.status as 200)
}

export const getLogs = read('logs')
export const logsAction = write('logs')
export const getVoicemaster = read('voicemaster')
export const voicemasterLeaderboard = read('voicemaster', '/leaderboard')
export const voicemasterAction = write('voicemaster')
