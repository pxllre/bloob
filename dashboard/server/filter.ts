import type { Context } from 'hono'
import { getSession } from './auth.ts'
import { pool } from './db.ts'
import { BOT_TOKEN, botGuildIds, canManage, discord, guildMeta, lookup, userGuilds } from './guilds.ts'
import { forgetGuildRow } from './redis.ts'

// The Filter page: every /filter command (adore/commands/server/filter.py) on the website. Like the bot, each filter is
// one Discord AutoMod rule bloob finds by its name; guilds.filter_config keeps the punishment, timeout, threshold and the
// Name Filter (services/filter.py). The page needs Manage Server (the Name Filter: Manage Nicknames).

const API = 'https://discord.com/api/v10'
const BOT_ID = process.env.STATUS_DISCORD_CLIENT_ID ?? ''
const KEYWORD = 1, SPAM = 3, MENTION_SPAM = 5
const EMOJI = String.raw`(?:<a?:\w+:\d+>|\p{Extended_Pictographic})`
type Type = { key: string; name: string; rule: string; trigger: number; pattern?: string; limit?: [number, number, number] }
const TYPES: Type[] = [
  { key: 'words', name: 'Words', rule: 'Bloob Word Filter', trigger: KEYWORD },
  { key: 'invites', name: 'Invites', rule: 'Bloob Invite Filter', trigger: KEYWORD, pattern: String.raw`(?i)(?:discord(?:app)?\.(?:gg|com/invite|me)|dsc\.gg)/[a-z0-9-]+` },
  { key: 'links', name: 'Links', rule: 'Bloob Link Filter', trigger: KEYWORD, pattern: String.raw`(?i)https?://\S+` },
  { key: 'spam', name: 'Spam', rule: 'Bloob Spam Filter', trigger: SPAM },
  { key: 'massmention', name: 'Mass Mention', rule: 'Bloob Mention Filter', trigger: MENTION_SPAM, limit: [1, 50, 5] },
  { key: 'caps', name: 'Caps', rule: 'Bloob Caps Filter', trigger: KEYWORD, pattern: '(?:[A-Z][^a-z]*){n}', limit: [5, 50, 15] },
  { key: 'emoji', name: 'Emoji', rule: 'Bloob Emoji Filter', trigger: KEYWORD, pattern: `(?s)(?:${EMOJI}.*?){n}`, limit: [3, 20, 8] },
  { key: 'spoilers', name: 'Spoilers', rule: 'Bloob Spoiler Filter', trigger: KEYWORD, pattern: String.raw`(?s)(?:\|\|.+?\|\|.*?){n}`, limit: [2, 20, 5] },
  // the server's own patterns, kept on the rule (Regex tab)
  { key: 'regex', name: 'Regex', rule: 'Bloob Regex Filter', trigger: KEYWORD }
]
const PUNISHMENTS = ['delete', 'timeout', 'kick', 'ban']
// the bot permission each punishment past deleting needs
const PUNISHMENT_PERMS: Record<string, bigint> = { timeout: 1n << 40n, kick: 1n << 1n, ban: 1n << 2n }
const DEFAULT_TIMEOUT = 600, MAX_TIMEOUT = 28 * 86400
const MAX_WORDS = 1000, MAX_OFF_CHANNELS = 50, MAX_EXEMPT_ROLES = 20, MAX_PATTERNS = 10, MAX_ALLOWED = 100
// services/filter.py STRIKE_DEFAULT: strikes on, at most 100, never expire, no levels
const STRIKE_DEFAULT = { enabled: true, max: 100, expire: 0, levels: [] as Level[] }
type Level = { at: number; action: string; duration?: number }
const STRIKE_ACTIONS = ['timeout', 'kick', 'ban']
const NAME_DEFAULT = { enabled: false, words: true, dehoist: true, name: 'Moderated Nickname' }
const EXEMPT_ROLE_NAME = 'bloob filter exempt'
const ADMINISTRATOR = 1n << 3n, MANAGE_ROLES = 1n << 28n, MANAGE_NICKNAMES = 1n << 27n

type Rule = {
  id: string
  name: string
  enabled: boolean
  trigger_metadata: { keyword_filter?: string[]; regex_patterns?: string[]; allow_list?: string[] }
  exempt_roles: string[]
  exempt_channels: string[]
}
export type GuildRole = { id: string; name: string; color: number; position: number; managed: boolean; permissions: string }

// a bot call that returns Discord's own words when it says no (the bot shows "Discord refused the AutoMod rule: ...")
export class Refused extends Error {}
export async function bot<T>(method: string, path: string, body?: unknown, reason = 'bloob dashboard'): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    const res = await fetch(`${API}${path}`, {
      method,
      headers: { Authorization: `Bot ${BOT_TOKEN}`, 'Content-Type': 'application/json', 'X-Audit-Log-Reason': encodeURIComponent(reason) },
      body: body === undefined ? undefined : JSON.stringify(body)
    })
    if (res.status === 429 && attempt < 5) {
      const wait = Number(((await res.json().catch(() => null)) as { retry_after?: number } | null)?.retry_after ?? 1)
      await new Promise((r) => setTimeout(r, Math.min(wait * 1000, 10_000) + 100))
      continue
    }
    if (!res.ok) {
      const err = (await res.json().catch(() => null)) as { message?: string; errors?: unknown } | null
      throw new Refused(err?.message ? `${err.message}${err.errors ? ` ${JSON.stringify(err.errors).slice(0, 200)}` : ''}` : `${res.status}`)
    }
    return (res.status === 204 ? null : await res.json()) as T
  }
}

// bloob's rules by filter key, or null when bloob can't read AutoMod (no Manage Server)
async function bloobRules(guildId: string): Promise<Record<string, Rule> | null> {
  const rules = await bot<Rule[]>('GET', `/guilds/${guildId}/auto-moderation/rules`).catch(() => null)
  if (!rules) return null
  const out: Record<string, Rule> = {}
  for (const r of rules) {
    const t = TYPES.find((t) => t.rule === r.name)
    if (t) out[t.key] = r
  }
  return out
}

// allow: the rule's allow list (the Links filter's allowed sites), kept when the trigger is rebuilt
function trigger(t: Type, limit: number | undefined, words?: string[], allow?: string[]) {
  if (t.key === 'words') return { keyword_filter: words ?? [] }
  if (t.trigger === MENTION_SPAM) return { mention_total_limit: limit, mention_raid_protection_enabled: false }
  if (t.pattern) return { regex_patterns: [t.pattern.replace('{n}', `{${limit}}`)], allow_list: allow ?? [] }
  return undefined
}

// older rows may hold the JSON as a string
const json = (v: unknown): Record<string, unknown> => {
  if (typeof v === 'string') {
    try {
      return json(JSON.parse(v))
    } catch {
      return {}
    }
  }
  return v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : {}
}
async function row(guildId: string) {
  const r = (await pool.query('SELECT filter_config, filter_exempt_users, filter_exempt_role_id::text FROM guilds WHERE guild_id = $1', [guildId])).rows[0] ?? {}
  const users = typeof r.filter_exempt_users === 'string' ? JSON.parse(r.filter_exempt_users) : r.filter_exempt_users
  return { config: json(r.filter_config), exemptUsers: (Array.isArray(users) ? users : []).map(String) as string[], exemptRoleId: (r.filter_exempt_role_id as string | null) ?? null }
}
function typeConfig(config: Record<string, unknown>, t: Type) {
  const stored = json(config[t.key])
  const c = { punishment: 'delete', duration: DEFAULT_TIMEOUT, ...stored } as { punishment: string; duration: number; limit?: number }
  if (t.limit) c.limit = Number(c.limit) || t.limit[2]
  return c
}
async function saveColumns(guildId: string, set: Record<string, unknown>) {
  const cols = Object.keys(set)
  await pool.query(
    `INSERT INTO guilds (guild_id, ${cols.join(', ')}) VALUES ($1, ${cols.map((_, i) => `$${i + 2}`).join(', ')})
     ON CONFLICT (guild_id) DO UPDATE SET ${cols.map((k) => `${k} = EXCLUDED.${k}`).join(', ')}`,
    [guildId, ...Object.values(set)]
  )
  await forgetGuildRow(guildId)
}
// services/filter.py save_config: merge into one filter's part of filter_config
async function saveConfig(guildId: string, key: string, changes: Record<string, unknown>) {
  const { config } = await row(guildId)
  config[key] = { ...json(config[key]), ...changes }
  await saveColumns(guildId, { filter_config: config })
}

// bloob's permissions and highest role in the server, from its roles
export async function botMember(guildId: string, roles: GuildRole[]) {
  const me = await discord<{ roles: string[] }>(`/guilds/${guildId}/members/${BOT_ID}`, `Bot ${BOT_TOKEN}`)
  const mine = roles.filter((r) => r.id === guildId || me.roles.includes(r.id))
  const perms = mine.reduce((p, r) => p | BigInt(r.permissions), 0n)
  return { perms: perms & ADMINISTRATOR ? ~0n : perms, top: Math.max(0, ...mine.map((r) => r.position)) }
}

async function access(c: Context) {
  const session = getSession(c)
  if (!session) return { error: c.json({ error: 'logged_out' }, 401) }
  const id = c.req.param('id') ?? ''
  const [mine, bots] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
  const g = mine.find((x) => x.id === id)
  if (!g || !bots.has(id) || !canManage(g)) return { error: c.json({ error: 'not_found' }, 404) }
  const p = BigInt(g.permissions)
  return { id, userId: session.id, owner: g.owner, names: g.owner || !!(p & (ADMINISTRATOR | MANAGE_NICKNAMES)) }
}

const CHANNEL_TYPES = new Set([0, 2, 5, 13, 15, 16])
export async function getFilter(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const { id } = a
    const [rules, stored, guild, channels, points] = await Promise.all([
      bloobRules(id),
      row(id),
      guildMeta(id),
      discord<{ id: string; name: string; type: number; position: number }[]>(`/guilds/${id}/channels`, `Bot ${BOT_TOKEN}`).catch(() => []),
      // strikes that haven't expired (filter_config.strikes.expire hours since the last one)
      pool.query<{ id: string; points: number }>(
        `SELECT p.user_id::text AS id, p.points FROM guild_filter_points p LEFT JOIN guilds g ON g.guild_id = p.guild_id
         WHERE p.guild_id = $1 AND p.points > 0 AND (COALESCE((g.filter_config->'strikes'->>'expire')::int, 0) = 0 OR p.updated_at IS NULL
           OR p.updated_at > NOW() - make_interval(hours => (g.filter_config->'strikes'->>'expire')::int))
         ORDER BY p.points DESC LIMIT 100`,
        [id]
      )
    ])
    const roles = guild.roles as unknown as GuildRole[]
    const me = await botMember(id, roles)
    const all = rules ?? {}
    const exemptRoles = [...new Set(Object.values(all).flatMap((r) => r.exempt_roles))]
    const people = await lookup(id, [...stored.exemptUsers, ...points.rows.map((r) => r.id)])
    const role = (r: GuildRole) => ({ id: r.id, name: r.name, color: r.color })
    return c.json({
      automod: rules !== null,
      filters: TYPES.map((t) => {
        const cfg = typeConfig(stored.config, t)
        const r = all[t.key]
        return { key: t.key, name: t.name, enabled: !!r?.enabled, ...cfg, range: t.limit?.slice(0, 2) ?? null, off: r?.exempt_channels ?? [] }
      }),
      words: (all.words?.trigger_metadata.keyword_filter ?? []).slice().sort(),
      exemptRoles: roles.filter((r) => exemptRoles.includes(r.id)).sort((x, y) => y.position - x.position).map(role),
      exemptMembers: stored.exemptUsers.map((u) => people.get(u)!),
      // roles that can be exempt: anything but @everyone
      roles: roles.filter((r) => r.id !== id).sort((x, y) => y.position - x.position).map(role),
      channels: channels.filter((ch) => CHANNEL_TYPES.has(ch.type)).sort((x, y) => x.position - y.position).map((ch) => ({ id: ch.id, name: ch.name })),
      // the Links filter's allowed sites, without AutoMod's * wildcards
      links: (all.links?.trigger_metadata.allow_list ?? []).map((w) => w.replace(/^\*+|\*+$/g, '')).sort(),
      patterns: all.regex?.trigger_metadata.regex_patterns ?? [],
      strikes: strikeConfig(stored.config),
      points: points.rows.map((r) => ({ user: people.get(r.id)!, points: r.points })),
      names: a.names ? { ...NAME_DEFAULT, ...json(stored.config.names) } : null,
      can: {
        timeout: !!(me.perms & PUNISHMENT_PERMS.timeout),
        kick: !!(me.perms & PUNISHMENT_PERMS.kick),
        ban: !!(me.perms & PUNISHMENT_PERMS.ban),
        nicknames: !!(me.perms & MANAGE_NICKNAMES)
      }
    })
  } catch (err) {
    console.error('[dashboard] filter failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

type Change = {
  filter?: string
  enabled?: boolean
  limit?: number
  punishment?: string
  duration?: number
  off?: string[]
  word?: { add?: string; remove?: string }
  resetWords?: boolean
  exemptRole?: { add?: string; remove?: string }
  exemptMember?: { add?: string; remove?: string }
  names?: { enabled?: boolean; words?: boolean; dehoist?: boolean; name?: string }
  clearPoints?: string
  link?: { add?: string; remove?: string }
  pattern?: { add?: string; remove?: string }
  strikes?: { enabled?: boolean; max?: number; expire?: number }
  level?: Level
  removeLevel?: number
}
function strikeConfig(config: Record<string, unknown>) {
  const s = { ...STRIKE_DEFAULT, ...json(config.strikes) } as typeof STRIKE_DEFAULT
  return { ...s, levels: (Array.isArray(s.levels) ? s.levels : []).slice().sort((a, b) => a.at - b.at) }
}
// a site as AutoMod's allow list keeps it: the host, lowercased, no scheme, path or www
function site(v: unknown) {
  const host = String(v ?? '').trim().toLowerCase().replace(/^[a-z]+:\/\//, '').replace(/^www\./, '').split(/[/?#]/)[0]
  return /^([a-z0-9-]+\.)+[a-z]{2,}$/.test(host) && host.length <= 58 ? host : null
}
const snowflake = (v: unknown): v is string => typeof v === 'string' && /^\d{17,20}$/.test(v)
const fail = (c: Context, error: string, status: 400 | 403 = 400, text?: string) => c.json({ error, text }, status)

// one change at a time, each with the bot's own rules and messages
export async function saveFilter(c: Context) {
  const body = await c.req.json<Change>().catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const { id } = a

    // the Name Filter (/filter names menu) needs Manage Nicknames
    if (body.names) {
      if (!a.names) return fail(c, 'nicknames_only', 403)
      const n = body.names
      const changes: Record<string, unknown> = {}
      for (const k of ['enabled', 'words', 'dehoist'] as const) if (typeof n[k] === 'boolean') changes[k] = n[k]
      if (n.name !== undefined) {
        const name = String(n.name).trim()
        if (!name || name.length > 32) return fail(c, 'bad_name')
        changes.name = name
      }
      if (!Object.keys(changes).length) return c.json({ error: 'bad_request' }, 400)
      await saveConfig(id, 'names', changes)
      return c.json({ ok: true })
    }
    // /filter points clear
    if (body.clearPoints !== undefined) {
      if (!snowflake(body.clearPoints)) return c.json({ error: 'bad_request' }, 400)
      await pool.query('DELETE FROM guild_filter_points WHERE guild_id = $1 AND user_id = $2', [id, body.clearPoints])
      return c.json({ ok: true })
    }

    // strikes: services/filter.py strike_config, saved in filter_config.strikes
    if (body.strikes || body.level || body.removeLevel !== undefined) {
      const current = strikeConfig((await row(id)).config)
      const changes: Record<string, unknown> = {}
      if (body.strikes) {
        const { enabled, max, expire } = body.strikes
        if (typeof enabled === 'boolean') changes.enabled = enabled
        if (max !== undefined) {
          if (!Number.isInteger(max) || max < 1 || max > 100) return fail(c, 'bad_max')
          changes.max = max
        }
        if (expire !== undefined) {
          if (!Number.isInteger(expire) || expire < 0 || expire > 720) return fail(c, 'bad_expire')
          changes.expire = expire
        }
      }
      if (body.level) {
        const { at, action, duration } = body.level
        if (!Number.isInteger(at) || at < 1 || at > 100) return fail(c, 'bad_at')
        if (!STRIKE_ACTIONS.includes(action)) return c.json({ error: 'bad_request' }, 400)
        const need = PUNISHMENT_PERMS[action]
        const me = await botMember(id, (await guildMeta(id)).roles as unknown as GuildRole[])
        if (!(me.perms & need)) return fail(c, `bot_${action}`)
        const level: Level = { at, action }
        if (action === 'timeout') {
          if (!Number.isInteger(duration) || duration! < 60 || duration! > MAX_TIMEOUT) return fail(c, 'bad_duration')
          level.duration = duration
        }
        // a number that already has a level is replaced
        changes.levels = [...current.levels.filter((l) => l.at !== at), level].sort((a, b) => a.at - b.at)
      }
      if (body.removeLevel !== undefined) changes.levels = current.levels.filter((l) => l.at !== body.removeLevel)
      if (!Object.keys(changes).length) return c.json({ error: 'bad_request' }, 400)
      await saveConfig(id, 'strikes', changes)
      return c.json({ ok: true })
    }

    const rules = await bloobRules(id)
    if (!rules) return fail(c, 'no_automod')

    // Links tab: sites the Links filter lets through, on its rule's allow list (a new rule starts off)
    if (body.link) {
      const t = TYPES.find((x) => x.key === 'links')!
      const rule = rules.links
      const current = rule?.trigger_metadata.allow_list ?? []
      const host = site(body.link.add ?? body.link.remove)
      if (!host) return fail(c, 'bad_site')
      const entry = `*${host}*`
      let next: string[]
      if (body.link.add !== undefined) {
        if (current.includes(entry)) return fail(c, 'site_there')
        if (current.length >= MAX_ALLOWED) return fail(c, 'too_many_sites')
        next = [...current, entry]
      } else next = current.filter((w) => w !== entry)
      const meta = { ...trigger(t, undefined), allow_list: next }
      if (rule) await bot('PATCH', `/guilds/${id}/auto-moderation/rules/${rule.id}`, { trigger_metadata: meta }, 'bloob link filter')
      else {
        const exempt = [...new Set(Object.values(rules).flatMap((r) => r.exempt_roles))].slice(0, MAX_EXEMPT_ROLES)
        await bot('POST', `/guilds/${id}/auto-moderation/rules`, { name: t.rule, event_type: 1, trigger_type: KEYWORD, trigger_metadata: meta, actions: [{ type: 1 }], enabled: false, exempt_roles: exempt }, 'bloob link filter')
      }
      return c.json({ ok: true })
    }

    // Regex tab: the server's own patterns, on the Regex rule (the first one makes it, switched on, like words)
    if (body.pattern) {
      const t = TYPES.find((x) => x.key === 'regex')!
      const rule = rules.regex
      const current = rule?.trigger_metadata.regex_patterns ?? []
      let next: string[]
      if (body.pattern.add !== undefined) {
        const pattern = String(body.pattern.add).trim()
        if (!pattern) return fail(c, 'no_pattern')
        if (pattern.length > 260) return fail(c, 'pattern_long')
        if (current.includes(pattern)) return fail(c, 'pattern_there')
        if (current.length >= MAX_PATTERNS) return fail(c, 'too_many_patterns')
        next = [...current, pattern]
      } else {
        const pattern = String(body.pattern.remove ?? '')
        if (!current.includes(pattern)) return fail(c, 'pattern_missing')
        next = current.filter((p) => p !== pattern)
      }
      if (rule) await bot('PATCH', `/guilds/${id}/auto-moderation/rules/${rule.id}`, { trigger_metadata: { regex_patterns: next } }, 'bloob regex filter')
      else {
        const exempt = [...new Set(Object.values(rules).flatMap((r) => r.exempt_roles))].slice(0, MAX_EXEMPT_ROLES)
        await bot('POST', `/guilds/${id}/auto-moderation/rules`, { name: t.rule, event_type: 1, trigger_type: KEYWORD, trigger_metadata: { regex_patterns: next }, actions: [{ type: 1 }], enabled: true, exempt_roles: exempt }, 'bloob regex filter')
      }
      return c.json({ ok: true })
    }

    // /filter word add, remove and reset
    if (body.word || body.resetWords) {
      const rule = rules.words
      const current = rule?.trigger_metadata.keyword_filter ?? []
      let next: string[]
      if (body.resetWords) next = []
      else if (body.word!.add !== undefined) {
        const word = String(body.word!.add).toLowerCase().trim()
        if (!word) return fail(c, 'no_word')
        if (word.length > 60) return fail(c, 'word_long')
        if (current.includes(word)) return fail(c, 'word_there')
        if (current.length >= MAX_WORDS) return fail(c, 'too_many_words')
        next = [...current, word]
      } else {
        const word = String(body.word!.remove ?? '').toLowerCase().trim()
        if (!current.includes(word)) return fail(c, 'word_missing')
        next = current.filter((w) => w !== word)
      }
      const t = TYPES[0]
      if (rule) await bot('PATCH', `/guilds/${id}/auto-moderation/rules/${rule.id}`, { trigger_metadata: trigger(t, undefined, next) }, 'bloob word filter')
      else
        await bot(
          'POST',
          `/guilds/${id}/auto-moderation/rules`,
          { name: t.rule, event_type: 1, trigger_type: KEYWORD, trigger_metadata: trigger(t, undefined, next), actions: [{ type: 1 }], enabled: true },
          'bloob word filter'
        )
      return c.json({ ok: true })
    }

    // /filter exempt (role): on every one of bloob's rules
    if (body.exemptRole) {
      const add = body.exemptRole.add, roleId = add ?? body.exemptRole.remove
      if (!snowflake(roleId) || roleId === id) return c.json({ error: 'bad_request' }, 400)
      if (!Object.keys(rules).length) return fail(c, 'no_filters')
      for (const r of Object.values(rules)) {
        const roles = new Set(r.exempt_roles)
        if (add) {
          if (roles.has(roleId)) continue
          if (roles.size >= MAX_EXEMPT_ROLES) return fail(c, 'too_many_roles')
          roles.add(roleId)
        } else if (!roles.delete(roleId)) continue
        await bot('PATCH', `/guilds/${id}/auto-moderation/rules/${r.id}`, { exempt_roles: [...roles] }, 'bloob filter exemption')
      }
      return c.json({ ok: true })
    }

    // /filter exempt (member): bloob's "bloob filter exempt" role, exempt on every rule, given to them
    if (body.exemptMember) {
      return await exemptMember(c, a, rules, body.exemptMember)
    }

    // /filter set and /filter clear
    const t = TYPES.find((x) => x.key === body.filter)
    if (!t) return c.json({ error: 'bad_request' }, 400)
    const stored = typeConfig((await row(id)).config, t)
    const rule = rules[t.key]
    const changes: Record<string, unknown> = {}
    if (body.limit !== undefined) {
      if (!t.limit || !Number.isInteger(body.limit) || body.limit < t.limit[0] || body.limit > t.limit[1]) return fail(c, 'bad_limit')
      changes.limit = body.limit
    }
    if (body.punishment !== undefined) {
      if (!PUNISHMENTS.includes(body.punishment)) return c.json({ error: 'bad_request' }, 400)
      const need = PUNISHMENT_PERMS[body.punishment]
      if (need) {
        const me = await botMember(id, (await guildMeta(id)).roles as unknown as GuildRole[])
        if (!(me.perms & need)) return fail(c, `bot_${body.punishment}`)
      }
      changes.punishment = body.punishment
    }
    if (body.duration !== undefined) {
      if ((changes.punishment ?? stored.punishment) !== 'timeout') return fail(c, 'duration_timeout')
      if (!Number.isInteger(body.duration) || body.duration < 1 || body.duration > MAX_TIMEOUT) return fail(c, 'bad_duration')
      changes.duration = body.duration
    }
    const limit = (changes.limit as number | undefined) ?? stored.limit
    if (body.enabled === true) {
      if (!rule && t.key === 'regex') return fail(c, 'regex_first')
      if (rule) {
        const patch: Record<string, unknown> = { enabled: true }
        if (t.limit || t.pattern) patch.trigger_metadata = trigger(t, limit, undefined, rule.trigger_metadata.allow_list)
        await bot('PATCH', `/guilds/${id}/auto-moderation/rules/${rule.id}`, patch, 'bloob filter turned on')
      } else {
        // a new rule starts with the roles the other filters already exempt
        const exempt = [...new Set(Object.values(rules).flatMap((r) => r.exempt_roles))].slice(0, MAX_EXEMPT_ROLES)
        await bot(
          'POST',
          `/guilds/${id}/auto-moderation/rules`,
          { name: t.rule, event_type: 1, trigger_type: t.trigger, trigger_metadata: trigger(t, limit), actions: [{ type: 1 }], enabled: true, exempt_roles: exempt },
          'bloob filter turned on'
        )
      }
    } else if (body.enabled === false) {
      if (rule) await bot('PATCH', `/guilds/${id}/auto-moderation/rules/${rule.id}`, { enabled: false }, 'bloob filter turned off')
    } else if (changes.limit !== undefined && rule?.enabled) {
      await bot('PATCH', `/guilds/${id}/auto-moderation/rules/${rule.id}`, { trigger_metadata: trigger(t, limit, undefined, rule.trigger_metadata.allow_list) }, 'bloob filter threshold changed')
    }
    if (body.off !== undefined) {
      if (!rule?.enabled) return fail(c, 'turn_on_first')
      if (!Array.isArray(body.off) || !body.off.every(snowflake)) return c.json({ error: 'bad_request' }, 400)
      const off = [...new Set(body.off)]
      if (off.length > MAX_OFF_CHANNELS) return fail(c, 'too_many_channels')
      await bot('PATCH', `/guilds/${id}/auto-moderation/rules/${rule.id}`, { exempt_channels: off }, 'bloob filter channel setting')
    }
    if (Object.keys(changes).length) await saveConfig(id, t.key, changes)
    return c.json({ ok: true })
  } catch (err) {
    if (err instanceof Refused) return fail(c, 'refused', 400, err.message)
    console.error('[dashboard] filter save failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

// the member's highest role position (the owner is above everyone)
async function topOf(guildId: string, userId: string, roles: GuildRole[]) {
  const m = await discord<{ roles: string[] }>(`/guilds/${guildId}/members/${userId}`, `Bot ${BOT_TOKEN}`).catch(() => null)
  if (!m) return null
  return Math.max(0, ...roles.filter((r) => m.roles.includes(r.id)).map((r) => r.position))
}

async function exemptMember(c: Context, a: { id: string; userId: string; owner: boolean }, rules: Record<string, Rule>, change: { add?: string; remove?: string }) {
  const { id } = a
  const target = change.add ?? change.remove
  if (!snowflake(target)) return c.json({ error: 'bad_request' }, 400)
  const stored = await row(id)
  const guild = await guildMeta(id)
  const roles = guild.roles as unknown as GuildRole[]
  if (change.remove) {
    if (stored.exemptUsers.includes(target) && stored.exemptRoleId) {
      await bot('DELETE', `/guilds/${id}/members/${target}/roles/${stored.exemptRoleId}`, undefined, 'Filter exemption removed from the dashboard').catch(() => null)
    }
    await saveColumns(id, { filter_exempt_users: JSON.stringify(stored.exemptUsers.filter((u) => u !== target)) })
    return c.json({ ok: true })
  }
  if (!Object.keys(rules).length) return fail(c, 'no_filters')
  // like the bot's hierarchy check: only someone below you, unless you're the owner
  const theirs = await topOf(id, target, roles)
  if (theirs === null) return fail(c, 'not_member')
  if (target === guild.owner_id) return fail(c, 'hierarchy')
  if (!a.owner) {
    const mine = await topOf(id, a.userId, roles)
    if (mine === null || mine <= theirs) return fail(c, 'hierarchy')
  }
  const me = await botMember(id, roles)
  if (!(me.perms & MANAGE_ROLES)) return fail(c, 'bot_roles')
  let role = roles.find((r) => r.id === stored.exemptRoleId) ?? roles.find((r) => r.name === EXEMPT_ROLE_NAME)
  if (!role) role = await bot<GuildRole>('POST', `/guilds/${id}/roles`, { name: EXEMPT_ROLE_NAME }, 'bloob filter exemptions')
  if (role.id !== stored.exemptRoleId) await saveColumns(id, { filter_exempt_role_id: role.id })
  if (role.position >= me.top) return fail(c, 'role_high')
  for (const r of Object.values(rules)) {
    if (r.exempt_roles.includes(role.id)) continue
    if (r.exempt_roles.length >= MAX_EXEMPT_ROLES) return fail(c, 'too_many_roles')
    await bot('PATCH', `/guilds/${id}/auto-moderation/rules/${r.id}`, { exempt_roles: [...r.exempt_roles, role.id] }, 'bloob filter exemption')
  }
  await bot('PUT', `/guilds/${id}/members/${target}/roles/${role.id}`, undefined, 'Filter exemption added from the dashboard')
  if (!stored.exemptUsers.includes(target)) await saveColumns(id, { filter_exempt_users: JSON.stringify([...stored.exemptUsers, target]) })
  const [person] = (await lookup(id, [target])).values()
  return c.json({ ok: true, user: person })
}

// /filter names cleanup: renames everyone whose name has a filtered word or starts with a hoisting character
const HOIST = /^[^\p{L}\p{N}_]+/u
function cleanName(name: string, words: string[], config: typeof NAME_DEFAULT): string | null {
  if (config.words && words.some((w) => w && name.toLowerCase().includes(w))) return config.name || NAME_DEFAULT.name
  if (config.dehoist) {
    const stripped = name.replace(HOIST, '')
    if (stripped !== name) return stripped.slice(0, 32) || config.name || NAME_DEFAULT.name
  }
  return null
}
export async function cleanupNames(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    if (!a.names) return fail(c, 'nicknames_only', 403)
    const { id } = a
    const config = { ...NAME_DEFAULT, ...json((await row(id)).config.names) } as typeof NAME_DEFAULT
    if (!config.words && !config.dehoist) return fail(c, 'names_nothing')
    const guild = await guildMeta(id)
    const roles = guild.roles as unknown as GuildRole[]
    const me = await botMember(id, roles)
    if (!(me.perms & MANAGE_NICKNAMES)) return fail(c, 'bot_nicknames')
    const rules = await bloobRules(id)
    // AutoMod's * wildcards dropped, like keyword_words()
    const words = (rules?.words?.trigger_metadata.keyword_filter ?? []).map((w) => w.replace(/^\*+|\*+$/g, '').toLowerCase())
    const forced = new Set(
      (
        await pool.query<{ id: string }>(
          'SELECT user_id::text AS id FROM guild_forcenicks WHERE guild_id = $1 AND (expires_at IS NULL OR expires_at > NOW())',
          [id]
        )
      ).rows.map((r) => r.id)
    )
    let renamed = 0, skipped = 0, after = '0'
    for (;;) {
      const page = await discord<{ nick: string | null; roles: string[]; user: { id: string; username: string; global_name: string | null; bot?: boolean } }[]>(
        `/guilds/${id}/members?limit=1000&after=${after}`,
        `Bot ${BOT_TOKEN}`
      )
      for (const m of page) {
        if (m.user.bot || forced.has(m.user.id)) continue
        const shown = m.nick ?? m.user.global_name ?? m.user.username
        const name = cleanName(shown, words, config)
        if (name === null || name === shown) continue
        const top = Math.max(0, ...roles.filter((r) => m.roles.includes(r.id)).map((r) => r.position))
        if (m.user.id === guild.owner_id || top >= me.top) {
          skipped++
          continue
        }
        const ok = await bot('PATCH', `/guilds/${id}/members/${m.user.id}`, { nick: name }, 'Name Filter').then(() => true, () => false)
        if (ok) renamed++
        else skipped++
      }
      if (page.length < 1000) break
      after = page[page.length - 1].user.id
    }
    return c.json({ renamed, skipped })
  } catch (err) {
    console.error('[dashboard] name cleanup failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}
