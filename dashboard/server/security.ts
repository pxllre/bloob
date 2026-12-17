import type { Context } from 'hono'
import { getSession } from './auth.ts'
import { pool } from './db.ts'
import { Refused, bot, botMember, type GuildRole } from './filter.ts'
import { BOT_TOKEN, botGuildIds, discord, guildMeta, isAdmin, lookup, userGuilds, type DiscordGuild } from './guilds.ts'
import { forgetKeys } from './redis.ts'

// Security: the bot's /antinuke menu and /antiraid menu (commands/security/overview.py) on one page, plus the
// punishments both have handed out (guild_security_log). Same rule as those panels: the owner, the fake owner or a
// security admin; only the owner and fake owner change the admins.

type Config = { enabled: boolean; punishment: string; limit?: number }

// antinuke's modules as the bot stores them (AntinukePanel.MODULES): the first column is read, every column is written
const MODULES: Record<string, { columns: string[]; table: 'guild_security' | 'guilds'; limit: boolean }> = {
  kicks: { columns: ['anti_kick'], table: 'guild_security', limit: true },
  bans: { columns: ['anti_ban'], table: 'guild_security', limit: true },
  webhooks: { columns: ['anti_webhook_create'], table: 'guild_security', limit: true },
  channels: { columns: ['anti_channel_create', 'anti_channel_delete'], table: 'guild_security', limit: true },
  roles: { columns: ['anti_role_create', 'anti_role_delete'], table: 'guild_security', limit: true },
  // "Everyone Pings" lives in the anti_emoji_delete column
  everyone: { columns: ['anti_emoji_delete'], table: 'guild_security', limit: true },
  permissions: { columns: ['antinuke_permissions'], table: 'guilds', limit: true },
  vanity: { columns: ['antinuke_vanity'], table: 'guilds', limit: false }
}
const NUKE_PUNISHMENTS = ['strip', 'kick', 'ban']
// antiraid's three rules (AntiraidPanel.load)
const RULES: Record<string, { column: string; table: 'guild_security' | 'guilds' }> = {
  newAccounts: { column: 'antiraid_newaccount_config', table: 'guild_security' },
  avatars: { column: 'antiraid_avatar_config', table: 'guild_security' },
  bots: { column: 'antiraid_bot_config', table: 'guilds' }
}
const RAID_PUNISHMENTS = ['kick', 'ban']

// older rows may hold the JSON as a string
const json = (v: unknown): Record<string, unknown> => {
  if (typeof v === 'string') {
    try {
      return json(JSON.parse(v))
    } catch {
      return {}
    }
  }
  return v && typeof v === 'object' ? (v as Record<string, unknown>) : {}
}

async function access(c: Context) {
  const session = getSession(c)
  if (!session) return { error: c.json({ error: 'logged_out' }, 401) }
  const id = c.req.param('id') ?? ''
  const [mine, bot] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
  const mineHere = mine.find((g) => g.id === id)
  if (!mineHere || !bot.has(id)) return { error: c.json({ error: 'not_found' }, 404) }
  const who = await securityAccess(mineHere, session.id)
  if (!who.allowed) return { error: c.json({ error: 'not_found' }, 404) }
  // the honeypot is /honeypot's: Administrator
  return { id, userId: session.id, owner: who.owner, admin: isAdmin(mineHere) }
}

// the panels' "server_owner,security_admin": the owner, the fake owner, or someone on guild_security_admins
export async function securityAccess(g: DiscordGuild, userId: string) {
  const { rows } = await pool.query<{ fakeowner: string | null; admin: boolean }>(
    `SELECT (SELECT fakeowner::text FROM guilds WHERE guild_id = $1) AS fakeowner,
            EXISTS (SELECT 1 FROM guild_security_admins WHERE guild_id = $1 AND user_id = $2) AS admin`,
    [g.id, userId]
  )
  const owner = g.owner || rows[0]?.fakeowner === userId
  return { owner, allowed: owner || !!rows[0]?.admin }
}

async function ownerId(guildId: string) {
  const g = await discord<{ owner_id: string }>(`/guilds/${guildId}`, `Bot ${BOT_TOKEN}`)
  return g.owner_id
}

export async function getSecurity(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const { id } = a
    const [sec, data, whitelist, admins, honeypot] = await Promise.all([
      pool.query('SELECT * FROM guild_security WHERE guild_id = $1', [id]).then((r) => r.rows[0] ?? {}),
      pool
        .query('SELECT antinuke_permissions, antinuke_vanity, antiraid_bot_config FROM guilds WHERE guild_id = $1', [id])
        .then((r) => r.rows[0] ?? {}),
      pool.query<{ id: string }>('SELECT user_id::text AS id FROM guild_security_whitelist WHERE guild_id = $1 ORDER BY id', [id]),
      pool.query<{ id: string }>('SELECT user_id::text AS id FROM guild_security_admins WHERE guild_id = $1 ORDER BY id', [id]),
      pool.query<{ channel: string; punishment: string; kicks: number }>(
        'SELECT channel_id::text AS channel, punishment, kicks FROM guild_honeypot_channels WHERE guild_id = $1 ORDER BY id',
        [id]
      )
    ])
    const modules: Record<string, Config> = {}
    for (const [key, m] of Object.entries(MODULES)) {
      const raw = json((m.table === 'guilds' ? data : sec)[m.columns[0]])
      const config: Config = { enabled: raw.enabled === true, punishment: NUKE_PUNISHMENTS.includes(String(raw.punishment)) ? String(raw.punishment) : 'strip' }
      if (m.limit) config.limit = Number(raw.limit) || 3
      modules[key] = config
    }
    const rules: Record<string, Config & { days?: number }> = {}
    for (const [key, r] of Object.entries(RULES)) {
      const raw = json((r.table === 'guilds' ? data : sec)[r.column])
      rules[key] = { enabled: raw.enabled === true, punishment: raw.punishment === 'ban' ? 'ban' : 'kick' }
    }
    rules.newAccounts.days = Number(sec.antiraid_join_threshold) || 7

    // how often each has caught someone, for the status cards (the bot makes the table when it restarts)
    const caught = await pool
      .query<{ system: string; count: number; last: Date }>(
        'SELECT system, COUNT(*)::int AS count, MAX(created_at) AS last FROM guild_security_log WHERE guild_id = $1 GROUP BY system',
        [id]
      )
      .then((r) => Object.fromEntries(r.rows.map((x) => [x.system, { count: x.count, last: x.last }])))
      .catch(() => ({}))
    const people = await lookup(id, [...whitelist.rows, ...admins.rows].map((r) => r.id))
    const names = await channelList(id)
    return c.json({
      enabled: sec.antinuke_enabled === true,
      modules,
      rules,
      // like the bot's honeypot list, only channels that still exist
      honeypot: honeypot.rows.filter((h) => names.has(h.channel)).map((h) => ({ ...h, name: names.get(h.channel)!.name })),
      // text and announcement channels a new honeypot can go in
      textChannels: a.admin ? [...names.values()].filter((ch) => (ch.type === 0 || ch.type === 5) && !honeypot.rows.some((h) => h.channel === ch.id)).map(({ id, name }) => ({ id, name })) : [],
      canHoneypot: a.admin,
      whitelist: whitelist.rows.map((r) => people.get(r.id)!),
      admins: admins.rows.map((r) => people.get(r.id)!),
      canEditAdmins: a.owner,
      caught
    })
  } catch (err) {
    console.error('[dashboard] security failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

async function channelList(guildId: string) {
  const list = await discord<{ id: string; name: string; type: number; position: number }[]>(`/guilds/${guildId}/channels`, `Bot ${BOT_TOKEN}`).catch(() => [])
  return new Map(list.sort((x, y) => x.position - y.position).map((ch) => [ch.id, ch]))
}

const isConfig = (v: unknown): v is Config =>
  !!v && typeof v === 'object' && typeof (v as Config).enabled === 'boolean' && typeof (v as Config).punishment === 'string'

// one change at a time, like the panel's forms: { enabled } | { module, config } | { rule, config } |
// { whitelist: { add | remove } } | { admins: { add | remove } }
export async function saveSecurity(c: Context) {
  const body = await c.req
    .json<{
      enabled?: boolean
      module?: string
      rule?: string
      config?: Config & { days?: number }
      whitelist?: { add?: string; remove?: string }
      admins?: { add?: string; remove?: string }
      honeypot?: { add?: string; set?: string; remove?: string; punishment?: string }
    }>()
    .catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const { id } = a
    const security: Record<string, unknown> = {}
    const guild: Record<string, unknown> = {}

    if (typeof body.enabled === 'boolean') security.antinuke_enabled = body.enabled
    else if (body.module) {
      const m = MODULES[body.module]
      const cfg = body.config
      if (!m || !isConfig(cfg) || !NUKE_PUNISHMENTS.includes(cfg.punishment)) return c.json({ error: 'bad_request' }, 400)
      const value: Config = { enabled: cfg.enabled, punishment: cfg.punishment }
      if (m.limit) {
        const limit = Number(cfg.limit)
        if (!Number.isInteger(limit) || limit < 1 || limit > 10) return c.json({ error: 'bad_limit' }, 400)
        value.limit = limit
      }
      for (const col of m.columns) (m.table === 'guilds' ? guild : security)[col] = value
      // turning a module on turns antinuke on, like the panel
      if (value.enabled) security.antinuke_enabled = true
    } else if (body.rule) {
      const r = RULES[body.rule]
      const cfg = body.config
      if (!r || !isConfig(cfg) || !RAID_PUNISHMENTS.includes(cfg.punishment)) return c.json({ error: 'bad_request' }, 400)
      ;(r.table === 'guilds' ? guild : security)[r.column] = { enabled: cfg.enabled, punishment: cfg.punishment }
      if (body.rule === 'newAccounts') {
        const days = Number(cfg.days)
        if (!Number.isInteger(days) || days < 1 || days > 9999) return c.json({ error: 'bad_days' }, 400)
        security.antiraid_join_threshold = days
      }
    } else if (body.honeypot) {
      if (!a.admin) return c.json({ error: 'admin_only' }, 403)
      return await saveHoneypot(c, id, body.honeypot)
    } else if (body.whitelist || body.admins) {
      return await savePeople(c, id, a.owner, body.whitelist ? 'whitelist' : 'admins', (body.whitelist ?? body.admins)!)
    } else return c.json({ error: 'bad_request' }, 400)

    await pool.query('INSERT INTO guilds (guild_id) VALUES ($1) ON CONFLICT (guild_id) DO NOTHING', [id])
    for (const [table, set] of [['guild_security', security], ['guilds', guild]] as const) {
      const cols = Object.keys(set)
      if (!cols.length) continue
      await pool.query(
        `INSERT INTO ${table} (guild_id, ${cols.join(', ')}) VALUES ($1, ${cols.map((_, i) => `$${i + 2}`).join(', ')})
         ON CONFLICT (guild_id) DO UPDATE SET ${cols.map((k) => `${k} = EXCLUDED.${k}`).join(', ')}`,
        [id, ...Object.values(set)]
      )
    }
    await forgetKeys(`guild:${id}`, `security:${id}`)
    return c.json({ ok: true })
  } catch (err) {
    if (err instanceof Refused) return c.json({ error: 'refused', text: err.message }, 400)
    console.error('[dashboard] security save failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

// the panel's whitelist and admin pickers, with their rules (SecurityPanel.view_whitelist / view_admins)
async function savePeople(c: Context, id: string, owner: boolean, list: 'whitelist' | 'admins', change: { add?: string; remove?: string }) {
  const table = list === 'whitelist' ? 'guild_security_whitelist' : 'guild_security_admins'
  if (list === 'admins' && !owner) return c.json({ error: 'owner_only' }, 403)
  const snowflake = (v: unknown): v is string => typeof v === 'string' && /^\d{17,20}$/.test(v)
  if (change.remove !== undefined) {
    if (!snowflake(change.remove)) return c.json({ error: 'bad_request' }, 400)
    await pool.query(`DELETE FROM ${table} WHERE guild_id = $1 AND user_id = $2`, [id, change.remove])
    return c.json({ ok: true })
  }
  if (!snowflake(change.add)) return c.json({ error: 'bad_request' }, 400)
  if (change.add === (await ownerId(id))) return c.json({ error: 'is_owner' }, 400)
  const m = await discord<{ user: { bot?: boolean } }>(`/guilds/${id}/members/${change.add}`, `Bot ${BOT_TOKEN}`).catch(() => null)
  if (!m) return c.json({ error: 'not_member' }, 400)
  if (list === 'admins' && m.user.bot) return c.json({ error: 'bot' }, 400)
  if (list === 'whitelist') {
    const { rowCount } = await pool.query('SELECT 1 FROM guild_security_admins WHERE guild_id = $1 AND user_id = $2', [id, change.add])
    if (rowCount) return c.json({ error: 'is_admin' }, 400)
  }
  await pool.query('INSERT INTO guilds (guild_id) VALUES ($1) ON CONFLICT (guild_id) DO NOTHING', [id])
  await pool.query(`INSERT INTO ${table} (guild_id, user_id) VALUES ($1, $2) ON CONFLICT DO NOTHING`, [id, change.add])
  const [person] = (await lookup(id, [change.add])).values()
  return c.json({ ok: true, user: person })
}

// what antinuke and antiraid did, newest first (guild_security_log, written by events/antinuke.py and memberjoin.py)
export async function securityLog(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const system = c.req.query('system')
    const before = Number(c.req.query('before')) || 0
    const { rows } = await pool.query<{ id: string; system: string; module: string; user: string; punishment: string; done: boolean; at: Date }>(
      `SELECT id::text, system, module, user_id::text AS user, punishment, done, created_at AS at FROM guild_security_log
        WHERE guild_id = $1 AND ($2::text IS NULL OR system = $2) AND ($3::bigint = 0 OR id < $3)
        ORDER BY id DESC LIMIT 50`,
      [a.id, system === 'antinuke' || system === 'antiraid' ? system : null, before]
    )
    const people = await lookup(a.id, rows.map((r) => r.user))
    return c.json({ entries: rows.map((r) => ({ ...r, user: people.get(r.user)! })), more: rows.length === 50 })
  } catch (err) {
    // the bot makes the table when it restarts; until then there's nothing to show
    if ((err as { code?: string }).code === '42P01') return c.json({ entries: [], more: false })
    console.error('[dashboard] security log failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

// /honeypot add, remove, and a new punishment, with the same bait message the bot posts (utils/honeypot.py)
const HONEYPOT_PUNISHMENTS = ['softban', 'kick', 'ban']
const KICK = 1n << 1n, BAN = 1n << 2n
function baitMessage(kicks: number, punishment: string) {
  const text =
    '## DO NOT SEND MESSAGES IN THIS CHANNEL\nThis channel is used to catch spam bots. Any messages sent here will result in ' +
    `**a ${punishment}**.`
  return {
    flags: 1 << 15,
    components: [
      {
        type: 17,
        components: [
          { type: 9, components: [{ type: 10, content: text }], accessory: { type: 11, media: { url: 'https://honeypot.riskymh.dev/honeypot.png' } } },
          { type: 1, components: [{ type: 2, style: 2, label: `Kicks: ${kicks}`, emoji: { name: '🍯' }, custom_id: 'honeypot_info' }] }
        ]
      }
    ]
  }
}
async function saveHoneypot(c: Context, id: string, change: { add?: string; set?: string; remove?: string; punishment?: string }) {
  const snowflake = (v: unknown): v is string => typeof v === 'string' && /^\d{17,20}$/.test(v)
  const channel = change.add ?? change.set ?? change.remove
  if (!snowflake(channel)) return c.json({ error: 'bad_request' }, 400)
  const row = (
    await pool.query<{ punishment: string; message_id: string | null; kicks: number }>(
      'SELECT punishment, message_id::text, kicks FROM guild_honeypot_channels WHERE guild_id = $1 AND channel_id = $2',
      [id, channel]
    )
  ).rows[0]
  if (change.remove) {
    if (row?.message_id) await bot('DELETE', `/channels/${channel}/messages/${row.message_id}`, undefined, 'Honeypot removed').catch(() => null)
    await pool.query('DELETE FROM guild_honeypot_channels WHERE guild_id = $1 AND channel_id = $2', [id, channel])
    return c.json({ ok: true })
  }
  const punishment = change.punishment ?? ''
  if (!HONEYPOT_PUNISHMENTS.includes(punishment)) return c.json({ error: 'bad_request' }, 400)
  const me = await botMember(id, (await guildMeta(id)).roles as unknown as GuildRole[])
  if (!(me.perms & (punishment === 'kick' ? KICK : BAN))) return c.json({ error: punishment === 'kick' ? 'bot_kick' : 'bot_ban' }, 400)
  if (change.set) {
    if (!row) return c.json({ error: 'not_honeypot' }, 400)
    await pool.query('UPDATE guild_honeypot_channels SET punishment = $3 WHERE guild_id = $1 AND channel_id = $2', [id, channel, punishment])
    // the bait message says what happens, so it changes too
    if (row.message_id) await bot('PATCH', `/channels/${channel}/messages/${row.message_id}`, baitMessage(row.kicks, punishment), 'Honeypot punishment changed').catch(() => null)
    return c.json({ ok: true })
  }
  if (row) return c.json({ error: 'already_honeypot' }, 400)
  const count = (await pool.query('SELECT 1 FROM guild_honeypot_channels WHERE guild_id = $1', [id])).rowCount ?? 0
  if (count >= 10) return c.json({ error: 'too_many_honeypots' }, 400)
  const bait = await bot<{ id: string }>('POST', `/channels/${channel}/messages`, baitMessage(0, punishment)).catch(() => null)
  if (!bait) return c.json({ error: 'cant_send' }, 400)
  await pool.query('INSERT INTO guilds (guild_id) VALUES ($1) ON CONFLICT (guild_id) DO NOTHING', [id])
  await pool.query(
    'INSERT INTO guild_honeypot_channels (guild_id, channel_id, punishment, message_id) VALUES ($1, $2, $3, $4) ON CONFLICT DO NOTHING',
    [id, channel, punishment, bait.id]
  )
  return c.json({ ok: true })
}
