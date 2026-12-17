import type { Context } from 'hono'
import { getSession } from './auth.ts'
import { pool } from './db.ts'
import { botGuildIds, canManage, canUsePlayer, lookup, userGuilds } from './guilds.ts'

// The Music page talks to the bot's player through bloob's internal API (adore/api/routes/music.py, guarded by
// INTERNAL_API_TOKEN). The bot checks who may play and control, like its slash commands; history comes from the database.
const BOT_API = process.env.BOT_API_URL || 'http://adore:8080'
const BOT_TOKEN = process.env.INTERNAL_API_TOKEN || ''

type AccessResult =
  | { ok: true; session: NonNullable<ReturnType<typeof getSession>>; id: string }
  | { ok: false; status: 401 | 403 | 404; error: 'logged_out' | 'forbidden' | 'not_found' }

// the Player: managers, and everyone guild_music.player_access lets in; the settings: managers only
async function access(c: Context, settings = false): Promise<AccessResult> {
  const session = getSession(c)
  if (!session) return { ok: false, status: 401, error: 'logged_out' }
  const id = c.req.param('id') ?? ''
  const [mine, bot] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
  const here = mine.find((g) => g.id === id)
  if (!here || !bot.has(id)) return { ok: false, status: 404, error: 'not_found' }
  if (settings ? !canManage(here) : !(await canUsePlayer(here, session.id))) {
    return { ok: false, status: 403, error: 'forbidden' }
  }
  return { ok: true, session, id }
}
const managed = (c: Context) => access(c, true)

async function bot(path: string, init?: RequestInit) {
  if (!BOT_TOKEN) return null
  return fetch(`${BOT_API}/internal/music${path}`, {
    ...init,
    headers: { authorization: `Bearer ${BOT_TOKEN}`, 'content-type': 'application/json' },
    signal: AbortSignal.timeout(20_000)
  }).catch(() => null)
}

export async function getMusic(c: Context) {
  const m = await access(c)
  if (!m.ok) return c.json({ error: m.error }, m.status)
  const channel = /^\d{15,22}$/.test(c.req.query('channel') ?? '') ? `&channel=${c.req.query('channel')}` : ''
  const res = await bot(`/${m.id}?user=${m.session.id}${channel}`)
  if (!res?.ok) return c.json({ error: 'offline' }, 503)
  return c.json(await res.json())
}

const SETTINGS_ACTIONS = ['settings', 'stay']

export async function musicAction(c: Context) {
  const body = await c.req.json().catch(() => null)
  if (!body || typeof body.action !== 'string') return c.json({ error: 'bad_request' }, 400)
  const m = await access(c, SETTINGS_ACTIONS.includes(body.action))
  if (!m.ok) return c.json({ error: m.error }, m.status)
  // a search, a link or a song takes a while to load; the bot answers once it's queued
  const res = await bot(`/${m.id}`, { method: 'POST', body: JSON.stringify({ ...body, user: m.session.id }) })
  if (!res) return c.json({ error: 'offline' }, 503)
  return c.json(await res.json().catch(() => ({})), res.status as 200)
}

export async function musicSettings(c: Context) {
  const m = await managed(c)
  if (!m.ok) return c.json({ error: m.error }, m.status)
  const res = await bot(`/${m.id}/settings`)
  if (!res?.ok) return c.json({ error: 'offline' }, 503)
  return c.json(await res.json())
}

export async function searchMusic(c: Context) {
  const m = await access(c)
  if (!m.ok) return c.json({ error: m.error }, m.status)
  const q = (c.req.query('q') ?? '').trim().slice(0, 200)
  if (!q) return c.json({ results: [], suggestions: [] })
  const res = await bot(`/search?q=${encodeURIComponent(q)}`)
  if (!res?.ok) return c.json({ error: 'offline' }, 503)
  return c.json(await res.json())
}

const avatarUrl = (guildId: string, p: { id: string; avatar: string | null; guildAvatar?: string | null }) =>
  p.guildAvatar
    ? `https://cdn.discordapp.com/guilds/${guildId}/users/${p.id}/avatars/${p.guildAvatar}.webp?size=64`
    : p.avatar
      ? `https://cdn.discordapp.com/avatars/${p.id}/${p.avatar}.webp?size=64`
      : null

export async function musicHistory(c: Context) {
  const m = await access(c)
  if (!m.ok) return c.json({ error: m.error }, m.status)
  // the songs the people in your voice channel played anywhere in this server; the server's own when nobody is
  const channel = /^\d{15,22}$/.test(c.req.query('channel') ?? '') ? `&channel=${c.req.query('channel')}` : ''
  const res = await bot(`/${m.id}/people?user=${m.session.id}${channel}`)
  const people: string[] = res?.ok ? ((await res.json()) as { people: string[] }).people : []
  const { rows } = await pool.query<{
    id: string
    title: string
    artist: string | null
    duration: number
    artwork: string | null
    page_url: string | null
    link: string | null
    requester: string | null
    played_at: string
  }>(
    `SELECT id, title, artist, duration, artwork, page_url, link, requester::text, played_at
       FROM guild_music_history WHERE guild_id = $1 AND (cardinality($2::bigint[]) = 0 OR requester = ANY($2::bigint[]))
       ORDER BY id DESC LIMIT 50`,
    [m.id, people]
  )
  const names = await lookup(m.id, rows.flatMap((r) => (r.requester ? [r.requester] : [])))
  return c.json({
    history: rows.map((r) => {
      const p = r.requester ? names.get(r.requester) : null
      return {
        id: r.id,
        title: r.title,
        artist: r.artist ?? '',
        duration: r.duration,
        artwork: r.artwork || null,
        page: r.page_url || null,
        link: r.link || null,
        requester: p ? { id: p.id, name: p.name, avatar: avatarUrl(m.id, p) } : null,
        at: r.played_at
      }
    })
  })
}

// time-synced lyrics from LRCLIB (lrclib.net, free and open), kept in memory
type Lyrics = { synced: { at: number; text: string }[] | null; plain: string | null }
const lyricsCache = new Map<string, Lyrics>()

function parseLrc(lrc: string) {
  const lines: { at: number; text: string }[] = []
  for (const raw of lrc.split('\n')) {
    const stamps = [...raw.matchAll(/\[(\d+):(\d+(?:\.\d+)?)\]/g)]
    const text = raw.replace(/\[[^\]]*\]/g, '').trim()
    for (const s of stamps) lines.push({ at: Number(s[1]) * 60 + Number(s[2]), text })
  }
  return lines.sort((a, b) => a.at - b.at)
}

export async function getLyrics(c: Context) {
  if (!getSession(c)) return c.json({ error: 'logged_out' }, 401)
  const title = (c.req.query('title') ?? '').trim().slice(0, 200)
  const artist = (c.req.query('artist') ?? '').trim().slice(0, 200)
  const duration = Math.round(Number(c.req.query('duration')) || 0)
  if (!title) return c.json({ synced: null, plain: null })
  const key = `${title}\n${artist}\n${duration}`.toLowerCase()
  const cached = lyricsCache.get(key)
  if (cached) return c.json(cached)

  const headers = { 'user-agent': 'bloob dashboard (https://dash.bloob.lol)' }
  const get = async (url: string) => {
    const res = await fetch(url, { headers, signal: AbortSignal.timeout(8000) }).catch(() => null)
    return res?.ok ? res.json().catch(() => null) : null
  }
  type Row = { syncedLyrics: string | null; plainLyrics: string | null; instrumental?: boolean }
  const params = new URLSearchParams({ track_name: title, artist_name: artist.split(',')[0] ?? '' })
  if (duration) params.set('duration', String(duration))
  let row: Row | null = artist ? await get(`https://lrclib.net/api/get?${params}`) : null
  if (!row?.syncedLyrics && !row?.plainLyrics) {
    const found: Row[] | null = await get(`https://lrclib.net/api/search?q=${encodeURIComponent(`${title} ${artist}`.trim())}`)
    row = found?.find((r) => r.syncedLyrics) ?? found?.find((r) => r.plainLyrics) ?? null
  }
  const out: Lyrics = { synced: row?.syncedLyrics ? parseLrc(row.syncedLyrics) : null, plain: row?.plainLyrics ?? null }
  if (lyricsCache.size > 300) lyricsCache.delete(lyricsCache.keys().next().value!)
  lyricsCache.set(key, out)
  return c.json(out)
}
