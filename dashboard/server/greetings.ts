import type { Context } from 'hono'
import { getSession } from './auth.ts'
import { pool } from './db.ts'
import { BOT_TOKEN, botGuildIds, canManage, discord, userGuilds } from './guilds.ts'
import { forgetGuildRow } from './redis.ts'

// Welcome, Goodbye and Boost messages: /welcome, /goodbye and /boosts (adore/commands/server/greet.py) on the website.
// Each kind is a list of messages, one per channel, up to 10; the bot reads the tables on every join, leave and boost
// (events/memberjoin.py, memberleave.py, auditlog.py), so a saved change applies at once. Same rule as the commands:
// Manage Server. The Boosts page also sets the boost award role (/boosts award): the bot saves it and gives or takes the
// role (adore/api/routes/greet.py), so that change goes through bloob's internal API like the Music page.
const BOT_API = process.env.BOT_API_URL || 'http://adore:8080'
const BOT_API_TOKEN = process.env.INTERNAL_API_TOKEN || ''
const TABLES = { welcome: 'guild_welcomes', goodbye: 'guild_leaves', boost: 'guild_boosts' } as const
type Kind = keyof typeof TABLES
const MAX = 10
const MAX_LENGTH = 2000
// the menu's form: Self Destruct is 3 to 60 seconds
const MIN_DELETE = 3, MAX_DELETE = 60
// text, announcement and public thread channels, like the form's channel picker
const TEXT = 0, NEWS = 5, PUBLIC_THREAD = 11

type Entry = { channel: string; message: string; pings: boolean; deleteAfter: number | null }

async function access(c: Context) {
  const session = getSession(c)
  if (!session) return { error: c.json({ error: 'logged_out' }, 401) }
  const id = c.req.param('id') ?? ''
  const [mine, bot] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
  const g = mine.find((x) => x.id === id)
  if (!g || !bot.has(id) || !canManage(g)) return { error: c.json({ error: 'not_found' }, 404) }
  return { id, userId: session.id }
}

type Channel = { id: string; name: string; type: number; position: number; parent_id?: string | null }
async function channels(guildId: string) {
  const [list, active] = await Promise.all([
    discord<Channel[]>(`/guilds/${guildId}/channels`, `Bot ${BOT_TOKEN}`),
    discord<{ threads: Channel[] }>(`/guilds/${guildId}/threads/active`, `Bot ${BOT_TOKEN}`).catch(() => ({ threads: [] }))
  ])
  const text = list.filter((ch) => ch.type === TEXT || ch.type === NEWS).sort((x, y) => x.position - y.position)
  const threads = active.threads.filter((t) => t.type === PUBLIC_THREAD)
  return [...text, ...threads].map((ch) => ({ id: ch.id, name: ch.name, thread: ch.type === PUBLIC_THREAD }))
}

// roles bloob could give: not @everyone and not run by an integration; the bot checks the rest when it's saved
async function roles(guildId: string) {
  const list = await discord<{ id: string; name: string; color: number; position: number; managed: boolean }[]>(`/guilds/${guildId}/roles`, `Bot ${BOT_TOKEN}`)
  return list
    .filter((r) => r.id !== guildId && !r.managed)
    .sort((x, y) => y.position - x.position)
    .map(({ id, name, color }) => ({ id, name, color }))
}

async function entries(guildId: string) {
  const out = {} as Record<Kind, Entry[]>
  for (const kind of Object.keys(TABLES) as Kind[]) {
    const { rows } = await pool.query<{ channel: string; message: string; pings: boolean | null; delete_after: number | null }>(
      `SELECT channel_id::text AS channel, message, allow_mentions AS pings, self_destruct AS delete_after FROM ${TABLES[kind]} WHERE guild_id = $1 ORDER BY id`,
      [guildId]
    )
    out[kind] = rows.map((r) => ({ channel: r.channel, message: r.message, pings: !!r.pings, deleteAfter: r.delete_after }))
  }
  return out
}

export async function getGreetings(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const [list, saved, roleList, award] = await Promise.all([
      channels(a.id),
      entries(a.id),
      roles(a.id),
      pool.query<{ award: string | null }>('SELECT boost_award AS award FROM guilds WHERE guild_id = $1', [a.id]).then((r) => r.rows[0]?.award ?? null)
    ])
    return c.json({ ...saved, channels: list, max: MAX, roles: roleList, award: award && roleList.some((r) => r.id === award) ? award : null })
  } catch (err) {
    console.error('[dashboard] greetings failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

// one message at a time: { kind, save: { channel, message, pings, deleteAfter }, from? } adds a message, or edits the one
// in `from` (picking another channel moves it, like the menu's form); { kind, remove: channel } deletes one
export async function saveGreeting(c: Context) {
  const body = await c.req.json<{ kind?: string; save?: Partial<Entry>; from?: string | null; remove?: string }>().catch(() => null)
  if (!body || !body.kind || !(body.kind in TABLES)) return c.json({ error: 'bad_request' }, 400)
  const table = TABLES[body.kind as Kind]
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const { id } = a

    if (typeof body.remove === 'string') {
      await pool.query(`DELETE FROM ${table} WHERE guild_id = $1 AND channel_id = $2`, [id, body.remove])
      return c.json({ ok: true })
    }

    const s = body.save
    if (!s || typeof s.channel !== 'string' || typeof s.message !== 'string') return c.json({ error: 'bad_request' }, 400)
    const message = s.message.trim()
    if (!message) return c.json({ error: 'no_message' }, 400)
    if (message.length > MAX_LENGTH) return c.json({ error: 'too_long' }, 400)
    let deleteAfter: number | null = null
    if (s.deleteAfter !== null && s.deleteAfter !== undefined) {
      const n = Number(s.deleteAfter)
      if (!Number.isInteger(n) || n < MIN_DELETE || n > MAX_DELETE) return c.json({ error: 'bad_delete' }, 400)
      deleteAfter = n
    }
    if (!(await channels(id)).some((ch) => ch.id === s.channel)) return c.json({ error: 'bad_channel' }, 400)

    const from = typeof body.from === 'string' ? body.from : null
    const { rows } = await pool.query<{ channel: string }>(`SELECT channel_id::text AS channel FROM ${table} WHERE guild_id = $1`, [id])
    const taken = rows.map((r) => r.channel)
    if (s.channel !== from && taken.includes(s.channel)) return c.json({ error: 'taken' }, 409)
    if (!from && taken.length >= MAX) return c.json({ error: 'too_many' }, 409)

    // the messages hang off the guilds row (the bot's ensure())
    const created = await pool.query('INSERT INTO guilds (guild_id) VALUES ($1) ON CONFLICT (guild_id) DO NOTHING', [id])
    if (created.rowCount) await forgetGuildRow(id)
    const client = await pool.connect()
    try {
      await client.query('BEGIN')
      if (from && from !== s.channel) await client.query(`DELETE FROM ${table} WHERE guild_id = $1 AND channel_id = $2`, [id, from])
      await client.query(
        `INSERT INTO ${table} (guild_id, channel_id, message, allow_mentions, self_destruct) VALUES ($1, $2, $3, $4, $5)
         ON CONFLICT (guild_id, channel_id) DO UPDATE SET message = $3, allow_mentions = $4, self_destruct = $5`,
        [id, s.channel, message, s.pings === true, deleteAfter]
      )
      await client.query('COMMIT')
    } catch (err) {
      await client.query('ROLLBACK')
      throw err
    } finally {
      client.release()
    }
    return c.json({ ok: true })
  } catch (err) {
    console.error('[dashboard] greeting save failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

// the bot's side of the page (adore/api/routes/greet.py); it answers with a plain sentence when it says no
async function botCall(c: Context, path: string, body: Record<string, unknown>, timeout: number) {
  const a = await access(c)
  if ('error' in a) return a.error
  if (!BOT_API_TOKEN) return c.json({ error: 'offline' }, 503)
  const res = await fetch(`${BOT_API}/internal/greet/${a.id}/${path}`, {
    method: 'POST',
    headers: { authorization: `Bearer ${BOT_API_TOKEN}`, 'content-type': 'application/json' },
    body: JSON.stringify({ ...body, user: a.userId }),
    signal: AbortSignal.timeout(timeout)
  }).catch(() => null)
  if (!res) return c.json({ error: 'offline' }, 503)
  return c.json(await res.json().catch(() => ({})), res.status as 200)
}

// { role: id | null }: the bot saves the award role and gives it to every booster (null clears it and takes it back);
// that takes a Discord call per booster
export async function saveAward(c: Context) {
  const body = await c.req.json<{ role?: string | null }>().catch(() => null)
  if (!body || (body.role !== null && typeof body.role !== 'string')) return c.json({ error: 'bad_request' }, 400)
  return botCall(c, 'award', { role: body.role }, 120_000)
}

// Test: the bot posts the message (saved or not) in its channel, as if the person testing had just joined or boosted
export async function testGreeting(c: Context) {
  const body = await c.req.json<Partial<Entry>>().catch(() => null)
  if (!body || typeof body.channel !== 'string' || typeof body.message !== 'string') return c.json({ error: 'bad_request' }, 400)
  return botCall(c, 'test', { channel: body.channel, message: body.message, pings: body.pings === true, deleteAfter: body.deleteAfter ?? null }, 20_000)
}
