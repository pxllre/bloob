import type { Context } from 'hono'
import { getSession } from './auth.ts'
import { pool } from './db.ts'
import { forgetGuildRow } from './redis.ts'
import { securityAccess } from './security.ts'

const API = 'https://discord.com/api/v10'
export const BOT_TOKEN = process.env.BLOOB_TOKEN ?? ''
const CLIENT_ID = process.env.STATUS_DISCORD_CLIENT_ID ?? ''
if (!BOT_TOKEN) throw new Error('BLOOB_TOKEN must be set')

// what bloob's commands use (never Administrator)
const INVITE_PERMISSIONS = [
  0, 1, 2, 4, 5, 6, 7, 10, 11, 13, 14, 15, 16, 17, 18, 20, 21, 24, 27, 28, 29, 30, 34, 38, 40, 48
].reduce((sum, bit) => sum | (1n << BigInt(bit)), 0n)
const ADMINISTRATOR = 1n << 3n
const MANAGE_GUILD = 1n << 5n

export type DiscordGuild = { id: string; name: string; icon: string | null; banner: string | null; owner: boolean; permissions: string }
// bloob's highest role position in a server (its booster base role has to sit below it)
async function botTop(guildId: string, guild: DiscordGuildFull) {
  const me = await discord<{ roles: string[] }>(`/guilds/${guildId}/members/${CLIENT_ID}`, `Bot ${BOT_TOKEN}`).catch(() => ({ roles: [] as string[] }))
  return Math.max(0, ...guild.roles.filter((r) => me.roles.includes(r.id)).map((r) => r.position ?? 0))
}

type DiscordGuildFull = {
  id: string
  name: string
  icon: string | null
  banner: string | null
  splash: string | null
  vanity_url_code?: string | null
  owner_id: string
  roles: (Role & { position?: number; managed?: boolean })[]
  approximate_member_count: number
  approximate_presence_count: number
}

// Discord limits /users/@me/guilds hard: deduplicate concurrent calls, cache 5 min, and fall back to stale cache on 429/errors
const userCache = new Map<string, { at: number; guilds: DiscordGuild[] }>()
const userInflight = new Map<string, Promise<DiscordGuild[]>>()
let botCache: { at: number; ids: Set<string> } | null = null
let botInflight: Promise<Set<string>> | null = null
const guildCache = new Map<string, { at: number; guild: DiscordGuildFull }>()
const guildInflight = new Map<string, Promise<DiscordGuildFull>>()
const TTL = 5 * 60_000
const STALE_TTL = 30 * 60_000
const GUILD_TTL = 2 * 60_000

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

export async function discord<T>(path: string, auth: string, retries = 3): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    const res = await fetch(`${API}${path}`, { headers: { Authorization: auth } })
    if (res.status === 429 && attempt < retries) {
      const header = Number(res.headers.get('retry-after'))
      const body = await res.json().catch(() => null) as { retry_after?: number } | null
      const waitSec = Number.isFinite(body?.retry_after) ? body!.retry_after! : Number.isFinite(header) ? header : 1
      await sleep(Math.min(Math.max(waitSec * 1000, 350), 4500) + 120)
      continue
    }
    if (!res.ok) throw new Error(`${path} ${res.status}`)
    return (await res.json()) as T
  }
}

export async function botGuildIds(): Promise<Set<string>> {
  const now = Date.now()
  if (botCache && now - botCache.at < TTL) return botCache.ids
  if (botInflight) return botInflight
  const run = (async () => {
    try {
      const ids = new Set<string>()
      let after = '0'
      for (;;) {
        const page = await discord<{ id: string }[]>(`/users/@me/guilds?limit=200&after=${after}`, `Bot ${BOT_TOKEN}`)
        for (const g of page) ids.add(g.id)
        if (page.length < 200) break
        after = page[page.length - 1].id
      }
      botCache = { at: Date.now(), ids }
      return ids
    } catch (err) {
      if (botCache && Date.now() - botCache.at < STALE_TTL) return botCache.ids
      throw err
    } finally {
      botInflight = null
    }
  })()
  botInflight = run
  return run
}

export async function userGuilds(userId: string, token: string): Promise<DiscordGuild[]> {
  const hit = userCache.get(userId)
  if (hit && Date.now() - hit.at < TTL) return hit.guilds
  const pending = userInflight.get(userId)
  if (pending) return pending
  const run = (async () => {
    try {
      const guilds = await discord<DiscordGuild[]>('/users/@me/guilds', `Bearer ${token}`)
      userCache.set(userId, { at: Date.now(), guilds })
      return guilds
    } catch (err) {
      if (hit && Date.now() - hit.at < STALE_TTL) return hit.guilds
      throw err
    } finally {
      userInflight.delete(userId)
    }
  })()
  userInflight.set(userId, run)
  return run
}

export async function guildMeta(guildId: string): Promise<DiscordGuildFull> {
  const hit = guildCache.get(guildId)
  if (hit && Date.now() - hit.at < GUILD_TTL) return hit.guild
  const pending = guildInflight.get(guildId)
  if (pending) return pending
  const run = (async () => {
    try {
      const guild = await discord<DiscordGuildFull>(`/guilds/${guildId}?with_counts=true`, `Bot ${BOT_TOKEN}`)
      guildCache.set(guildId, { at: Date.now(), guild })
      return guild
    } catch (err) {
      if (hit && Date.now() - hit.at < STALE_TTL) return hit.guild
      throw err
    } finally {
      guildInflight.delete(guildId)
    }
  })()
  guildInflight.set(guildId, run)
  return run
}

// with a server, Discord's page is locked to it; without one, people pick the server there
export function inviteUrl(guildId?: string): string {
  const url = new URL('https://discord.com/oauth2/authorize')
  url.search = new URLSearchParams({
    client_id: CLIENT_ID,
    scope: 'bot applications.commands',
    permissions: INVITE_PERMISSIONS.toString(),
    ...(guildId ? { guild_id: guildId, disable_guild_select: 'true' } : {})
  }).toString()
  return url.toString()
}

export const isAdmin = (g: DiscordGuild) => g.owner || (BigInt(g.permissions) & ADMINISTRATOR) !== 0n
export const canManage = (g: DiscordGuild) => g.owner || (BigInt(g.permissions) & (ADMINISTRATOR | MANAGE_GUILD)) !== 0n

// who may open a server's Activity page, from its Server settings. Each level lets in everyone above it too
export const VISIBILITY = ['everyone', 'member', 'moderator', 'owner'] as const
export type Visibility = (typeof VISIBILITY)[number]
// moderators: Kick, Ban, Manage Messages or Timeout members, or anyone who can manage the server
const MODERATE = (1n << 1n) | (1n << 2n) | (1n << 13n) | (1n << 40n) | ADMINISTRATOR | MANAGE_GUILD

async function settings(guildId: string) {
  const row = (
    await pool.query<{
      fakeowner: string | null
      boosterrole_baserole: string | null
      activity_visibility: string | null
      appeals_enabled: boolean | null
      jail_role: string | null
      mute_role: string | null
    }>(
      'SELECT fakeowner::text, boosterrole_baserole::text, activity_visibility, appeals_enabled, jail_role::text, mute_role::text FROM guilds WHERE guild_id = $1',
      [guildId]
    )
  ).rows[0]
  const visibility = (VISIBILITY as readonly string[]).includes(row?.activity_visibility ?? '') ? (row!.activity_visibility as Visibility) : 'everyone'
  return { fakeOwner: row?.fakeowner ?? null, boosterBaseRole: row?.boosterrole_baserole ?? null, visibility, appealsEnabled: row?.appeals_enabled !== false, jailRole: row?.jail_role ?? null, muteRole: row?.mute_role ?? null }
}

// when they joined the server, kept ten minutes
const joins = new Map<string, { at: number; joined: number | null }>()
async function joinedAt(guildId: string, userId: string) {
  const hit = joins.get(`${guildId}:${userId}`)
  if (hit && Date.now() - hit.at < 10 * 60_000) return hit.joined
  const m = await discord<{ joined_at: string | null }>(`/guilds/${guildId}/members/${userId}`, `Bot ${BOT_TOKEN}`).catch(() => null)
  const joined = m?.joined_at ? Date.parse(m.joined_at) : null
  joins.set(`${guildId}:${userId}`, { at: Date.now(), joined })
  return joined
}

async function canSeeActivity(g: DiscordGuild, userId: string, visibility: Visibility, fakeOwner: string | null) {
  if (g.owner || fakeOwner === userId) return true
  if (visibility === 'owner') return false
  if ((BigInt(g.permissions) & MODERATE) !== 0n) return true
  if (visibility === 'moderator') return false
  if (visibility === 'everyone') return true
  const joined = await joinedAt(g.id, userId)
  return joined !== null && Date.now() - joined >= 7 * 86_400_000
}

// the Music Player follows guild_music.player_access the same way (managers always get it)
export async function canUsePlayer(g: DiscordGuild, userId: string) {
  if (canManage(g)) return true
  const { rows } = await pool.query<{ player_access: string | null; fakeowner: string | null }>(
    `SELECT m.player_access, g.fakeowner::text FROM guilds g LEFT JOIN guild_music m ON m.guild_id = g.guild_id WHERE g.guild_id = $1`,
    [g.id]
  )
  const access = (VISIBILITY as readonly string[]).includes(rows[0]?.player_access ?? '') ? (rows[0]!.player_access as Visibility) : 'everyone'
  return canSeeActivity(g, userId, access, rows[0]?.fakeowner ?? null)
}

// every server of theirs bloob is in, plus the ones they could add bloob to (owner, Administrator or Manage Server);
// bloob's first
export async function listGuilds(c: Context) {
  const session = getSession(c)
  if (!session) return c.json({ error: 'logged_out' }, 401)
  try {
    const [mine, bot] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
    const guilds = mine
      .filter((g) => bot.has(g.id) || canManage(g))
      .map((g) => {
        const added = bot.has(g.id)
        const manage = canManage(g)
        return { id: g.id, name: g.name, icon: g.icon, banner: g.banner, owner: g.owner, manage, added, invite: added ? null : inviteUrl(g.id) }
      })
      .sort((a, b) => Number(b.added) - Number(a.added) || a.name.localeCompare(b.name))
    return c.json(guilds)
  } catch (err) {
    console.error('[dashboard] guilds failed:', err)
    return c.json({ error: 'discord' }, 502)
  }
}

type User = { id: string; name: string; avatar: string | null }
type Role = { id: string; name: string; color: number }

async function user(id: string): Promise<User> {
  const u = await discord<{ id: string; username: string; avatar: string | null }>(`/users/${id}`, `Bot ${BOT_TOKEN}`)
  return { id: u.id, name: u.username, avatar: u.avatar }
}

// one server's summary: everyone in it gets its name, picture and counts and whether they may see its activity;
// people who can manage it also get the same rows as the bot's bare /overview and its settings
export async function getGuild(c: Context) {
  const session = getSession(c)
  if (!session) return c.json({ error: 'logged_out' }, 401)
  const id = c.req.param('id') ?? ''
  try {
    const [mine, bot] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
    const mineHere = mine.find((g) => g.id === id)
    if (!mineHere || !bot.has(id)) return c.json({ error: 'not_found' }, 404)

    const [guild, set] = await Promise.all([guildMeta(id), settings(id)])
    const base = {
      id: guild.id,
      name: guild.name,
      icon: guild.icon,
      banner: guild.banner,
      splash: guild.splash,
      members: guild.approximate_member_count,
      online: guild.approximate_presence_count,
      activity: await canSeeActivity(mineHere, session.id, set.visibility, set.fakeOwner),
      player: await canUsePlayer(mineHere, session.id),
      // the Security page: the owner, the fake owner or a security admin, like /antinuke menu
      security: (await securityAccess(mineHere, session.id)).allowed,
      activityVisibility: set.visibility
    }
    if (!canManage(mineHere)) return c.json({ ...base, manage: false })

    const role = (r: Role | undefined) => (r ? { id: r.id, name: r.name, color: r.color } : null)
    const [owner, fakeOwner, top] = await Promise.all([user(guild.owner_id), set.fakeOwner ? user(set.fakeOwner) : null, botTop(id, guild)])
    return c.json({
      ...base,
      manage: true,
      isOwner: mineHere.owner,
      admin: isAdmin(mineHere),
      appealsEnabled: set.appealsEnabled,
      // roles bloob can place booster roles under: below its own highest role, not @everyone or a bot's role
      roles: guild.roles
        .filter((r) => r.id !== id && !r.managed && (r.position ?? 0) < top)
        .sort((a, b) => (b.position ?? 0) - (a.position ?? 0))
        .map(role),
      owner,
      fakeOwner,
      // the role picked here, else the one named jailed / muted, like the bot (services/moderation.py role())
      jailRole: role(guild.roles.find((r) => r.id === set.jailRole) ?? guild.roles.find((r) => r.name === 'jailed')),
      muteRole: role(guild.roles.find((r) => r.id === set.muteRole) ?? guild.roles.find((r) => r.name === 'muted')),
      boosterBaseRole: role(guild.roles.find((r) => r.id === set.boosterBaseRole))
    })
  } catch (err) {
    console.error('[dashboard] guild failed:', err)
    return c.json({ error: 'discord' }, 502)
  }
}

// Server settings, with the bot's own rules: Manage Server for activity and appeals (its Server panel), Administrator
// for the booster base role (/baserole), and only the real owner for the fake owner (/fakeowner)
export async function saveSettings(c: Context) {
  const session = getSession(c)
  if (!session) return c.json({ error: 'logged_out' }, 401)
  const id = c.req.param('id') ?? ''
  const body = await c.req
    .json<{ activityVisibility?: string; appealsEnabled?: boolean; boosterBaseRole?: string | null; jailRole?: string | null; muteRole?: string | null; fakeOwner?: string | null }>()
    .catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  const set: Record<string, unknown> = {}
  if (body.activityVisibility !== undefined) {
    if (!(VISIBILITY as readonly string[]).includes(body.activityVisibility)) return c.json({ error: 'bad_request' }, 400)
    set.activity_visibility = body.activityVisibility
  }
  if (body.appealsEnabled !== undefined) set.appeals_enabled = body.appealsEnabled === true
  const snowflake = (v: unknown) => v === null || (typeof v === 'string' && /^\d{17,20}$/.test(v))
  // roles set by Administrators, like /baserole, /setup and /setupmute; each has to sit below bloob's highest role
  const ROLE_FIELDS = { boosterBaseRole: 'boosterrole_baserole', jailRole: 'jail_role', muteRole: 'mute_role' } as const
  const roleFields = (Object.keys(ROLE_FIELDS) as (keyof typeof ROLE_FIELDS)[]).filter((k) => body[k] !== undefined)
  if (roleFields.some((k) => !snowflake(body[k]))) return c.json({ error: 'bad_request' }, 400)
  if (body.fakeOwner !== undefined && !snowflake(body.fakeOwner)) return c.json({ error: 'bad_request' }, 400)
  try {
    const [mine, bot] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
    const mineHere = mine.find((g) => g.id === id)
    if (!mineHere || !bot.has(id) || !canManage(mineHere)) return c.json({ error: 'not_found' }, 404)
    if (roleFields.length) {
      if (!isAdmin(mineHere)) return c.json({ error: 'admin_only' }, 403)
      const guild = await guildMeta(id)
      const top = await botTop(id, guild)
      for (const k of roleFields) {
        const value = body[k]
        if (value) {
          const r = guild.roles.find((x) => x.id === value)
          if (!r || r.managed || r.id === id || (r.position ?? 0) >= top) return c.json({ error: 'role_too_high' }, 400)
        }
        set[ROLE_FIELDS[k]] = value
      }
    }
    if (body.fakeOwner !== undefined) {
      if (!mineHere.owner) return c.json({ error: 'owner_only' }, 403)
      if (body.fakeOwner) {
        if (body.fakeOwner === session.id) return c.json({ error: 'self' }, 400)
        const m = await discord<{ user: { bot?: boolean } }>(`/guilds/${id}/members/${body.fakeOwner}`, `Bot ${BOT_TOKEN}`).catch(() => null)
        if (!m || m.user.bot) return c.json({ error: 'not_member' }, 400)
      }
      set.fakeowner = body.fakeOwner
    }
    const cols = Object.keys(set)
    if (!cols.length) return c.json({ error: 'bad_request' }, 400)
    await pool.query(
      `INSERT INTO guilds (guild_id, ${cols.join(', ')}) VALUES ($1, ${cols.map((_, i) => `$${i + 2}`).join(', ')})
       ON CONFLICT (guild_id) DO UPDATE SET ${cols.map((k) => `${k} = EXCLUDED.${k}`).join(', ')}`,
      [id, ...Object.values(set)]
    )
    guildCache.delete(id)
    await forgetGuildRow(id)
    return c.json({ ok: true, fakeOwner: body.fakeOwner ? await user(body.fakeOwner) : null })
  } catch (err) {
    console.error('[dashboard] settings failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

// /setup and /setupmute from the website: the role(s), the same channel overwrites as the bot, and #jailed for jail
const VIEW = 1n << 10n, SEND = 1n << 11n, HISTORY = 1n << 16n, EMBED = 1n << 14n, ATTACH = 1n << 15n
const REACT = 1n << 6n, SPEAK = 1n << 21n, EMOJIS = 1n << 18n, STICKERS = 1n << 37n
const SETUPS: Record<'jail' | 'mute', Record<string, bigint>> = {
  jail: { jailed: VIEW | SEND },
  mute: { muted: SEND | REACT | SPEAK, imuted: ATTACH | EMBED, rmuted: REACT | EMOJIS | STICKERS }
}

async function botWrite(method: string, path: string, body: unknown, reason: string): Promise<unknown> {
  for (let attempt = 0; ; attempt++) {
    const res = await fetch(`${API}${path}`, {
      method,
      headers: { Authorization: `Bot ${BOT_TOKEN}`, 'Content-Type': 'application/json', 'X-Audit-Log-Reason': encodeURIComponent(reason) },
      body: JSON.stringify(body)
    })
    if (res.status === 429 && attempt < 5) {
      const wait = Number(((await res.json().catch(() => null)) as { retry_after?: number } | null)?.retry_after ?? 1)
      await sleep(Math.min(wait * 1000, 10_000) + 100)
      continue
    }
    if (!res.ok) throw new Error(`${method} ${path} ${res.status}`)
    return res.status === 204 ? null : res.json()
  }
}

export async function runSetup(c: Context) {
  const session = getSession(c)
  if (!session) return c.json({ error: 'logged_out' }, 401)
  const id = c.req.param('id') ?? ''
  const kind = c.req.param('kind')
  if (kind !== 'jail' && kind !== 'mute') return c.json({ error: 'bad_request' }, 400)
  try {
    const [mine, bot] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
    const mineHere = mine.find((g) => g.id === id)
    if (!mineHere || !bot.has(id) || !canManage(mineHere)) return c.json({ error: 'not_found' }, 404)
    if (!isAdmin(mineHere)) return c.json({ error: 'admin_only' }, 403)
    const reason = `${kind === 'jail' ? 'Jail' : 'Mute'} setup by ${session.username} (dashboard)`
    const [guild, set] = await Promise.all([discord<DiscordGuildFull>(`/guilds/${id}`, `Bot ${BOT_TOKEN}`), settings(id)])
    const picked: Record<string, string | null> = { jailed: set.jailRole, muted: set.muteRole }
    type Overwrite = { id: string; type: number; allow: string; deny: string }
    const channels = await discord<{ id: string; type: number; name: string; permission_overwrites?: Overwrite[] }[]>(`/guilds/${id}/channels`, `Bot ${BOT_TOKEN}`)
    let skipped = 0
    const roles: Record<string, string> = {}
    for (const [name, bits] of Object.entries(SETUPS[kind])) {
      let role = guild.roles.find((r) => r.id === picked[name]) ?? guild.roles.find((r) => r.name === name)
      if (!role) role = (await botWrite('POST', `/guilds/${id}/roles`, { name, color: 0x2f3136 }, reason)) as Role
      roles[name] = role.id
      // like the bot: these permissions denied on every channel, the role's other overwrites kept
      for (const ch of channels) {
        const old = ch.permission_overwrites?.find((o) => o.id === role!.id)
        const allow = (old ? BigInt(old.allow) : 0n) & ~bits
        const deny = (old ? BigInt(old.deny) : 0n) | bits
        await botWrite('PUT', `/channels/${ch.id}/permissions/${role.id}`, { type: 0, allow: allow.toString(), deny: deny.toString() }, reason).catch(() => skipped++)
      }
    }
    if (kind === 'jail') {
      const jailed = roles.jailed
      const room = channels.find((ch) => ch.type === 0 && ch.name === 'jailed')
      const inside = (VIEW | SEND | HISTORY).toString()
      if (room) {
        await botWrite('PUT', `/channels/${room.id}/permissions/${jailed}`, { type: 0, allow: inside, deny: '0' }, reason).catch(() => skipped++)
        await botWrite('PUT', `/channels/${room.id}/permissions/${CLIENT_ID}`, { type: 1, allow: (VIEW | SEND | HISTORY | EMBED | ATTACH).toString(), deny: '0' }, reason).catch(() => skipped++)
      } else {
        await botWrite(
          'POST',
          `/guilds/${id}/channels`,
          {
            name: 'jailed',
            type: 0,
            permission_overwrites: [
              { id, type: 0, allow: '0', deny: VIEW.toString() },
              { id: CLIENT_ID, type: 1, allow: (VIEW | SEND).toString(), deny: '0' },
              { id: jailed, type: 0, allow: inside, deny: '0' }
            ]
          },
          reason
        )
      }
    }
    guildCache.delete(id)
    return c.json({ ok: true, skipped })
  } catch (err) {
    console.error('[dashboard] setup failed:', err)
    return c.json({ error: (err as Error).message.endsWith(' 403') ? 'missing_permissions' : 'failed' }, 502)
  }
}

// who is behind an ID in this server: their username and server avatar if they're still in it, else their account
const people = new Map<string, { at: number; ok: boolean; user: User & { guildAvatar?: string | null } }>()
const peopleInflight = new Map<string, Promise<User & { guildAvatar?: string | null }>>()
async function person(guildId: string, userId: string) {
  const key = `${guildId}:${userId}`
  const hit = people.get(key)
  if (hit && Date.now() - hit.at < (hit.ok ? 10 * 60_000 : 15_000)) return hit.user
  const pending = peopleInflight.get(key)
  if (pending) return pending
  const run = (async () => {
    let found: User & { guildAvatar?: string | null }
    let ok = true
    try {
      const m = await discord<{ avatar: string | null; user: { id: string; username: string; avatar: string | null } }>(
        `/guilds/${guildId}/members/${userId}`,
        `Bot ${BOT_TOKEN}`
      )
      found = { id: userId, name: m.user.username, avatar: m.user.avatar, guildAvatar: m.avatar }
    } catch {
      try {
        found = await user(userId)
      } catch {
        ok = false
        found = { id: userId, name: 'Unknown member', avatar: null }
      }
    }
    people.set(key, { at: Date.now(), ok, user: found })
    peopleInflight.delete(key)
    return found
  })()
  peopleInflight.set(key, run)
  return run
}

const RANGES = [7, 30, 90]

// the server's activity over the last 7, 30 or 90 days, from the daily stats the bot records, and the period before
// it for the change figures
// Discord member lookups, a few at a time so a page of top lists doesn't trip the rate limit
export async function lookup(guildId: string, ids: string[]) {
  const found = new Map<string, Awaited<ReturnType<typeof person>>>()
  const queue = [...new Set(ids)]
  await Promise.all(
    Array.from({ length: 5 }, async () => {
      for (let id = queue.shift(); id; id = queue.shift()) found.set(id, await person(guildId, id))
    })
  )
  return found
}

// the server's channel names, cached like the members
const channelCache = new Map<string, { at: number; names: Map<string, string> }>()
const channelInflight = new Map<string, Promise<Map<string, string>>>()
async function channelNames(guildId: string) {
  const hit = channelCache.get(guildId)
  if (hit && Date.now() - hit.at < 10 * 60_000) return hit.names
  const pending = channelInflight.get(guildId)
  if (pending) return pending
  const run = (async () => {
    try {
      const names = new Map<string, string>()
      const [list, active] = await Promise.all([
        discord<{ id: string; name: string }[]>(`/guilds/${guildId}/channels`, `Bot ${BOT_TOKEN}`).catch(() => []),
        discord<{ threads: { id: string; name: string }[] }>(`/guilds/${guildId}/threads/active`, `Bot ${BOT_TOKEN}`).catch(() => ({ threads: [] }))
      ])
      for (const ch of [...list, ...active.threads]) names.set(ch.id, ch.name)
      channelCache.set(guildId, { at: Date.now(), names })
      return names
    } finally {
      channelInflight.delete(guildId)
    }
  })()
  channelInflight.set(guildId, run)
  return run
}

type Row = { id: string; now: number; before: number }

// channels Discord no longer lists (deleted ones, VoiceMaster's temporary ones, old threads) count as one row
function mergeChannels(rows: { id: string; count: number }[], names: Map<string, string>) {
  const named = new Map<string, { id: string; name: string | null; count: number }>()
  for (const r of rows) {
    const name = names.get(r.id) ?? null
    const key = name ? r.id : 'gone'
    const row = named.get(key) ?? { id: key, name, count: 0 }
    row.count += r.count
    named.set(key, row)
  }
  return {
    rows: [...named.values()].sort((a, b) => b.count - a.count).slice(0, 10),
    total: rows.reduce((t, r) => t + r.count, 0),
    count: rows.length
  }
}

export async function getActivity(c: Context) {
  const session = getSession(c)
  if (!session) return c.json({ error: 'logged_out' }, 401)
  const id = c.req.param('id') ?? ''
  const days = RANGES.includes(Number(c.req.query('days'))) ? Number(c.req.query('days')) : 30
  try {
    const [mine, bot] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
    const mineHere = mine.find((g) => g.id === id)
    if (!mineHere || !bot.has(id)) return c.json({ error: 'not_found' }, 404)
    const set = await settings(id)
    if (!(await canSeeActivity(mineHere, session.id, set.visibility, set.fakeOwner))) return c.json({ error: 'hidden' }, 403)
    const member = c.req.query('member')
    if (member) return /^\d{15,21}$/.test(member) ? c.json(await memberActivity(id, days, member)) : c.json({ error: 'bad_request' }, 400)
    return c.json(await activity(id, days))
  } catch (err) {
    console.error('[dashboard] activity failed:', err)
    return c.json({ error: 'discord' }, 502)
  }
}

// everything the Overview page shows for one server over the last `days` days
export async function activity(id: string, days: number) {
  const q = async <T>(sql: string, args: unknown[] = [id, days]) => (await pool.query(sql, args)).rows as T[]

  // every day of this period and the one before it
  const series = await q<{ day: string; messages: number; voice: number; joins: number; reactions: number; invites: number }>(
    `SELECT d.day::text AS day,
            COALESCE(m.message_count, 0)::int AS messages, COALESCE(v.total_seconds, 0)::int AS voice,
            COALESCE(j.join_count, 0)::int AS joins, COALESCE(r.reaction_count, 0)::int AS reactions,
            (SELECT count(*) FROM member_invites i WHERE i.guild_id = $1 AND i.joined_at::date = d.day)::int AS invites
       FROM (SELECT g::date AS day FROM generate_series(current_date - ($2::int * 2 - 1), current_date, '1 day') AS g) AS d
       LEFT JOIN daily_message_activity m ON m.guild_id = $1 AND m.activity_date = d.day
       LEFT JOIN daily_voice_activity v ON v.guild_id = $1 AND v.activity_date = d.day
       LEFT JOIN daily_join_activity j ON j.guild_id = $1 AND j.activity_date = d.day
       LEFT JOIN daily_reaction_activity r ON r.guild_id = $1 AND r.activity_date = d.day
      ORDER BY d.day`
  )
  const before = series.slice(0, days)
  const now = series.slice(days)
  const sum = (rows: typeof now) => {
    const t = { messages: 0, voice: 0, joins: 0, reactions: 0, invites: 0 }
    for (const r of rows) for (const k of Object.keys(t) as (keyof typeof t)[]) t[k] += r[k]
    return t
  }

  // the top ten members of a per-day table, with their count in the period before
  const topMembers = (table: string, column: string) =>
    q<Row>(
      `SELECT user_id::text AS id,
              COALESCE(SUM(${column}) FILTER (WHERE activity_date > current_date - $2::int), 0)::int AS now,
              COALESCE(SUM(${column}) FILTER (WHERE activity_date <= current_date - $2::int), 0)::int AS before
         FROM ${table}
        WHERE guild_id = $1 AND activity_date > current_date - $2::int * 2
        GROUP BY user_id
       HAVING SUM(${column}) FILTER (WHERE activity_date > current_date - $2::int) > 0
        ORDER BY now DESC
        LIMIT 10`
    )
  // how many different members took part, now and before
  const unique = (table: string) =>
    q<{ now: number; before: number }>(
      `SELECT count(DISTINCT user_id) FILTER (WHERE activity_date > current_date - $2::int)::int AS now,
              count(DISTINCT user_id) FILTER (WHERE activity_date <= current_date - $2::int)::int AS before
         FROM ${table} WHERE guild_id = $1 AND activity_date > current_date - $2::int * 2`
    ).then((r) => r[0])
  // channels only keep a running total, so these count since tracking began, over channels used in the period
  const channelTotals = (table: string, column: string, at: string) =>
    q<{ id: string; count: number }>(
      `SELECT channel_id::text AS id, SUM(${column})::int AS count
         FROM ${table} WHERE guild_id = $1 AND ${at} > now() - make_interval(days => $2::int)
        GROUP BY channel_id`
    )

  const [msgTop, voiceTop, reactTop, msgUnique, voiceUnique, reactUnique, msgCh, voiceCh, emojis, codes, inviters, codeDays, since] = await Promise.all([
    topMembers('daily_user_message_activity', 'message_count'),
    topMembers('daily_user_voice_activity', 'total_seconds'),
    topMembers('daily_user_reaction_activity', 'reaction_count'),
    unique('daily_user_message_activity'),
    unique('daily_user_voice_activity'),
    unique('daily_user_reaction_activity'),
    channelTotals('user_message_activity', 'message_count', 'last_message_at'),
    channelTotals('user_voice_activity', 'total_time', 'last_active_at'),
    q<{ emoji: string; count: number; total: number }>(`SELECT emoji, use_count::int AS count, SUM(use_count) OVER ()::int AS total FROM guild_reaction_usage WHERE guild_id = $1 ORDER BY use_count DESC LIMIT 10`, [id]),
    q<Row & { inviter: string }>(
      `SELECT invite_code AS id, (array_agg(inviter_id::text))[1] AS inviter,
              count(*) FILTER (WHERE joined_at > now() - make_interval(days => $2::int))::int AS now,
              count(*) FILTER (WHERE joined_at <= now() - make_interval(days => $2::int))::int AS before
         FROM member_invites WHERE guild_id = $1 AND invite_code IS NOT NULL AND joined_at > now() - make_interval(days => $2::int * 2)
        GROUP BY invite_code HAVING count(*) FILTER (WHERE joined_at > now() - make_interval(days => $2::int)) > 0
        ORDER BY now DESC LIMIT 10`
    ),
    q<Row>(
      `SELECT inviter_id::text AS id,
              count(*) FILTER (WHERE joined_at > now() - make_interval(days => $2::int))::int AS now,
              count(*) FILTER (WHERE joined_at <= now() - make_interval(days => $2::int))::int AS before
         FROM member_invites WHERE guild_id = $1 AND inviter_id > 1000 AND joined_at > now() - make_interval(days => $2::int * 2)
        GROUP BY inviter_id HAVING count(*) FILTER (WHERE joined_at > now() - make_interval(days => $2::int)) > 0
        ORDER BY now DESC LIMIT 10`
    ),
    q<{ code: string; day: string; count: number }>(
      `SELECT invite_code AS code, joined_at::date::text AS day, count(*)::int AS count
         FROM member_invites WHERE guild_id = $1 AND invite_code IS NOT NULL AND joined_at::date > current_date - $2::int
        GROUP BY 1, 2`
    ),
    q<{ since: string | null }>(`SELECT min(activity_date)::text AS since FROM daily_message_activity WHERE guild_id = $1`, [id]).then((r) => r[0].since)
  ])

  const who = await lookup(id, [...msgTop, ...voiceTop, ...reactTop, ...inviters].map((r) => r.id).concat(codes.map((r) => r.inviter).filter((u) => u.length > 4)))
  const names = await channelNames(id)
  const members = (rows: Row[]) => rows.map((r) => ({ ...who.get(r.id)!, count: r.now, before: r.before }))
  const channels = (rows: typeof msgCh) => mergeChannels(rows, names)
  // the five busiest invites' joins per day, for the chart
  const days_ = now.map((d) => d.day)
  const codeSeries = codes.slice(0, 5).map((r) => ({
    code: r.id,
    values: days_.map((d) => codeDays.find((x) => x.code === r.id && x.day === d)?.count ?? 0)
  }))

  return {
    days,
    since,
    series: now,
    totals: sum(now),
    before: sum(before),
    messages: { members: members(msgTop), unique: msgUnique, channels: channels(msgCh) },
    voice: { members: members(voiceTop), unique: voiceUnique, channels: channels(voiceCh) },
    reactions: { members: members(reactTop), unique: reactUnique, emojis },
    invites: {
      codes: codes.map((r) => ({ code: r.id, inviter: who.get(r.inviter) ?? null, count: r.now, before: r.before })),
      inviters: members(inviters),
      series: codeSeries
    }
  }
}

// one member's activity: their days, totals and channels, the same shapes as the server's
export async function memberActivity(id: string, days: number, member: string) {
  const q = async <T>(sql: string) => (await pool.query(sql, [id, days, member])).rows as T[]
  const series = await q<{ day: string; messages: number; voice: number; reactions: number; invites: number }>(
    `SELECT d.day::text AS day,
            COALESCE(m.message_count, 0)::int AS messages, COALESCE(v.total_seconds, 0)::int AS voice,
            COALESCE(r.reaction_count, 0)::int AS reactions,
            (SELECT count(*) FROM member_invites i WHERE i.guild_id = $1 AND i.inviter_id = $3 AND i.joined_at::date = d.day)::int AS invites
       FROM (SELECT g::date AS day FROM generate_series(current_date - ($2::int * 2 - 1), current_date, '1 day') AS g) AS d
       LEFT JOIN daily_user_message_activity m ON m.guild_id = $1 AND m.user_id = $3 AND m.activity_date = d.day
       LEFT JOIN daily_user_voice_activity v ON v.guild_id = $1 AND v.user_id = $3 AND v.activity_date = d.day
       LEFT JOIN daily_user_reaction_activity r ON r.guild_id = $1 AND r.user_id = $3 AND r.activity_date = d.day
      ORDER BY d.day`
  )
  const before = series.slice(0, days)
  const now = series.slice(days)
  const sum = (rows: typeof now) => {
    const t = { messages: 0, voice: 0, reactions: 0, invites: 0 }
    for (const r of rows) for (const k of Object.keys(t) as (keyof typeof t)[]) t[k] += r[k]
    return t
  }
  // their channels, counted since tracking began (channels only keep a running total)
  const channelRows = (table: string, column: string) =>
    q<{ id: string; count: number }>(
      `SELECT channel_id::text AS id, ${column}::int AS count FROM ${table}
        WHERE guild_id = $1 AND user_id = $3 AND $2::int > 0 AND ${column} > 0`
    )
  const [msgCh, voiceCh, rank, names, who] = await Promise.all([
    channelRows('user_message_activity', 'message_count'),
    channelRows('user_voice_activity', 'total_time'),
    // where they place among everyone by messages in the period
    q<{ rank: number | null; of: number }>(
      `WITH ranked AS (
         SELECT user_id, rank() OVER (ORDER BY SUM(message_count) DESC)::int AS r
           FROM daily_user_message_activity
          WHERE guild_id = $1 AND activity_date > current_date - $2::int
          GROUP BY user_id)
       SELECT (SELECT r FROM ranked WHERE user_id = $3) AS rank, (SELECT count(*) FROM ranked)::int AS of`
    ).catch(() => [{ rank: null, of: 0 }]),
    channelNames(id),
    person(id, member)
  ])
  const named = (rows: typeof msgCh) => mergeChannels(rows, names)
  return { days, member: who, rank: rank[0], series: now, totals: sum(now), before: sum(before), channels: { messages: named(msgCh), voice: named(voiceCh) } }
}

// Overview's logs: bloob's moderation cases and the commands people used, for people who can manage the server
export async function getLog(c: Context) {
  const session = getSession(c)
  if (!session) return c.json({ error: 'logged_out' }, 401)
  const id = c.req.param('id') ?? ''
  const days = RANGES.includes(Number(c.req.query('days'))) ? Number(c.req.query('days')) : 30
  try {
    const [mine, bot] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
    const mineHere = mine.find((g) => g.id === id)
    if (!mineHere || !bot.has(id) || !canManage(mineHere)) return c.json({ error: 'not_found' }, 404)
    return c.json(await serverLog(id, days, c.req.query('action') ?? ''))
  } catch (err) {
    console.error('[dashboard] log failed:', err)
    return c.json({ error: 'discord' }, 502)
  }
}

// `action` narrows the latest cases to one kind (the counts always cover every kind)
export async function serverLog(id: string, days: number, action = '') {
  const q = async <T>(sql: string, args: unknown[] = [id, days]) => (await pool.query(sql, args)).rows as T[]
  const anonConfess = (
    await q<{ anonymous: boolean }>(`SELECT COALESCE((SELECT anonymous FROM guild_confession_config WHERE guild_id = $1), false) AS anonymous`, [id])
  )[0]?.anonymous ?? false
  const [actions, cases, commandTotal, topCommands, recentCommands] = await Promise.all([
    q<{ action: string; count: number }>(
      `SELECT action, count(*)::int AS count FROM guild_cases
        WHERE guild_id = $1 AND created_at > now() - make_interval(days => $2::int) GROUP BY action ORDER BY count DESC`
    ),
    q<{ case_id: number; action: string; target_id: string; moderator_id: string; reason: string | null; at: string }>(
      `SELECT case_id, action, target_id::text, moderator_id::text, reason, created_at AS at FROM guild_cases
        WHERE guild_id = $1 AND ($2 = '' OR action = $2) ORDER BY created_at DESC LIMIT 25`,
      [id, action]
    ),
    q<{ count: number; people: number }>(
      `SELECT count(*)::int AS count, count(DISTINCT user_id)::int AS people FROM guild_command_log
        WHERE guild_id = $1 AND used_at > now() - make_interval(days => $2::int) AND (NOT $3::bool OR command <> 'confess')`,
      [id, days, anonConfess]
    ),
    q<{ command: string; count: number }>(
      `SELECT command, count(*)::int AS count FROM guild_command_log
        WHERE guild_id = $1 AND used_at > now() - make_interval(days => $2::int) AND (NOT $3::bool OR command <> 'confess')
        GROUP BY command ORDER BY count DESC LIMIT 50`,
      [id, days, anonConfess]
    ),
    q<{ command: string; user_id: string; channel_id: string | null; slash: boolean; at: string }>(
      `SELECT command, user_id::text, channel_id::text, slash, used_at AS at FROM guild_command_log
        WHERE guild_id = $1 AND $2::int > 0 AND (NOT $3::bool OR command <> 'confess') ORDER BY used_at DESC LIMIT 30`,
      [id, days, anonConfess]
    )
  ])
  const ids = [...cases.flatMap((r) => [r.target_id, r.moderator_id]), ...recentCommands.map((r) => r.user_id)]
  const [who, names] = await Promise.all([lookup(id, ids), channelNames(id)])
  return {
    days,
    moderation: {
      actions,
      recent: cases.map((r) => ({ id: r.case_id, action: r.action, target: who.get(r.target_id)!, moderator: who.get(r.moderator_id)!, reason: r.reason, at: r.at }))
    },
    commands: {
      total: commandTotal[0]?.count ?? 0,
      people: commandTotal[0]?.people ?? 0,
      top: topCommands,
      recent: recentCommands.map((r) => ({ command: r.command, slash: r.slash, user: who.get(r.user_id)!, channel: r.channel_id ? (names.get(r.channel_id) ?? null) : null, at: r.at }))
    }
  }
}

type GuildMember = User & { guildAvatar?: string | null }
type RosterEntry = GuildMember & {
  joinedAt: string | null
  boostingSince: string | null
  timeoutUntil: string | null
  roleIds: string[]
  // username, display name and server nickname in lower case, for the member search
  search: string
}
type RawDiscordMember = {
  avatar: string | null
  nick?: string | null
  joined_at?: string | null
  premium_since?: string | null
  communication_disabled_until?: string | null
  roles?: string[]
  user: { id: string; username: string; global_name?: string | null; avatar: string | null; bot?: boolean }
}

const toRoster = (m: RawDiscordMember): RosterEntry => ({
  id: m.user.id,
  name: m.user.username,
  avatar: m.user.avatar,
  guildAvatar: m.avatar,
  joinedAt: m.joined_at ?? null,
  boostingSince: m.premium_since ?? null,
  timeoutUntil: m.communication_disabled_until && Date.parse(m.communication_disabled_until) > Date.now() ? m.communication_disabled_until : null,
  roleIds: m.roles ?? [],
  search: [m.user.username, m.user.global_name, m.nick].filter(Boolean).join('\n').toLowerCase()
})

// check if one user is currently a non-bot member of a guild, cached ten minutes
const memberCheck = new Map<string, { at: number; member: RosterEntry | null }>()
const memberInflight = new Map<string, Promise<RosterEntry | null>>()
async function guildMember(guildId: string, userId: string): Promise<RosterEntry | null> {
  const key = `${guildId}:${userId}`
  const hit = memberCheck.get(key)
  if (hit && Date.now() - hit.at < 10 * 60_000) return hit.member
  const pending = memberInflight.get(key)
  if (pending) return pending
  const run = (async () => {
    try {
      const m = await discord<RawDiscordMember>(`/guilds/${guildId}/members/${userId}`, `Bot ${BOT_TOKEN}`)
      const member = m.user.bot ? null : toRoster(m)
      memberCheck.set(key, { at: Date.now(), member })
      if (member) people.set(key, { at: Date.now(), ok: true, user: { id: member.id, name: member.name, avatar: member.avatar, guildAvatar: member.guildAvatar } })
      return member
    } catch (err) {
      if (err instanceof Error && err.message.endsWith(' 404')) {
        memberCheck.set(key, { at: Date.now(), member: null })
      }
      return null
    } finally {
      memberInflight.delete(key)
    }
  })()
  memberInflight.set(key, run)
  return run
}

// full member roster (1000 per call, cached ten minutes, deduplicated)
const rosterCache = new Map<string, { at: number; members: Map<string, RosterEntry> }>()
const rosterInflight = new Map<string, Promise<Map<string, RosterEntry>>>()
async function guildRoster(guildId: string): Promise<Map<string, RosterEntry>> {
  const hit = rosterCache.get(guildId)
  if (hit && Date.now() - hit.at < 10 * 60_000) return hit.members
  const pending = rosterInflight.get(guildId)
  if (pending) return pending
  const run = (async () => {
    try {
      const members = new Map<string, RosterEntry>()
      let after = '0'
      for (let page = 0; page < 15; page++) {
        const batch = await discord<RawDiscordMember[]>(`/guilds/${guildId}/members?limit=1000&after=${after}`, `Bot ${BOT_TOKEN}`)
        for (const m of batch) {
          if (m.user.bot) continue
          const entry = toRoster(m)
          members.set(entry.id, entry)
          people.set(`${guildId}:${entry.id}`, {
            at: Date.now(),
            ok: true,
            user: { id: entry.id, name: entry.name, avatar: entry.avatar, guildAvatar: entry.guildAvatar }
          })
          memberCheck.set(`${guildId}:${entry.id}`, { at: Date.now(), member: entry })
        }
        if (batch.length < 1000) break
        after = batch[batch.length - 1].user.id
      }
      rosterCache.set(guildId, { at: Date.now(), members })
      return members
    } catch (err) {
      if (hit && Date.now() - hit.at < STALE_TTL) return hit.members
      throw err
    } finally {
      rosterInflight.delete(guildId)
    }
  })()
  rosterInflight.set(guildId, run)
  return run
}

function validTimezone(tz: string | null): string | null {
  if (!tz) return null
  try {
    Intl.DateTimeFormat('en-US', { timeZone: tz })
    return tz
  } catch {
    return null
  }
}

// members of this server who set a birthday with bloob (plus their IANA timezone if set, and the caller's own birthday)
// Open to every member of the server, matching /birthday list and /birthday view.
export async function getBirthdays(c: Context) {
  const session = getSession(c)
  if (!session) return c.json({ error: 'logged_out' }, 401)
  const id = c.req.param('id') ?? ''
  try {
    const [mine, bot] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
    const mineHere = mine.find((g) => g.id === id)
    if (!mineHere || !bot.has(id)) return c.json({ error: 'not_found' }, 404)
    return c.json(await guildBirthdays(id, session.id))
  } catch (err) {
    console.error('[dashboard] birthdays failed:', err)
    return c.json({ error: 'discord' }, 502)
  }
}

export async function guildBirthdays(id: string, userId?: string) {
  const [rows, myTzRow] = await Promise.all([
    pool
      .query<{ id: string; month: number; day: number; timezone: string | null }>(
        `SELECT user_id::text AS id, EXTRACT(MONTH FROM birthday)::int AS month, EXTRACT(DAY FROM birthday)::int AS day, timezone
           FROM users WHERE birthday IS NOT NULL`
      )
      .then((r) => r.rows),
    userId
      ? pool
          .query<{ timezone: string | null }>('SELECT timezone FROM users WHERE user_id = $1', [userId])
          .then((r) => r.rows[0] ?? null)
      : Promise.resolve(null)
  ])
  const me = userId ? rows.find((r) => r.id === userId) : undefined
  const myTimezone = validTimezone(me?.timezone ?? myTzRow?.timezone ?? null)
  const myBirthday = me ? { month: me.month, day: me.day, timezone: myTimezone } : null
  if (!rows.length) {
    return {
      birthdays: [] as { user: GuildMember; month: number; day: number; timezone: string | null }[],
      myBirthday,
      myTimezone
    }
  }

  const found = new Map<string, GuildMember>()
  if (rows.length <= 20) {
    const queue = [...rows]
    await Promise.all(
      Array.from({ length: 5 }, async () => {
        for (let r = queue.shift(); r; r = queue.shift()) {
          const m = await guildMember(id, r.id)
          if (m) found.set(r.id, { id: m.id, name: m.name, avatar: m.avatar, guildAvatar: m.guildAvatar })
        }
      })
    )
  } else {
    const roster = await guildRoster(id)
    for (const r of rows) {
      const m = roster.get(r.id)
      if (m) found.set(r.id, { id: m.id, name: m.name, avatar: m.avatar, guildAvatar: m.guildAvatar })
    }
  }

  return {
    birthdays: rows
      .filter((r) => found.has(r.id))
      .map((r) => ({ user: found.get(r.id)!, month: r.month, day: r.day, timezone: validTimezone(r.timezone) })),
    myBirthday,
    myTimezone
  }
}

const MOD_RANGES = [0, 7, 30, 90]

// detailed moderation logs page: searchable, filterable by action/moderator/target/timeframe, paginated
export async function getModeration(c: Context) {
  const session = getSession(c)
  if (!session) return c.json({ error: 'logged_out' }, 401)
  const id = c.req.param('id') ?? ''
  const rawDays = Number(c.req.query('days') ?? 0)
  const days = MOD_RANGES.includes(rawDays) ? rawDays : 0
  const action = (c.req.query('action') ?? '').trim()
  const moderator = (c.req.query('moderator') ?? '').trim()
  const target = (c.req.query('target') ?? '').trim()
  const q = (c.req.query('q') ?? '').trim()
  const page = Math.max(1, Number(c.req.query('page') ?? 1) || 1)
  const limit = 25
  try {
    const [mine, bot] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
    const mineHere = mine.find((g) => g.id === id)
    if (!mineHere || !bot.has(id) || !canManage(mineHere)) return c.json({ error: 'not_found' }, 404)

    // if searching by text, also match usernames from the guild roster & cached people
    const matchedIds: string[] = []
    if (q) {
      const ql = q.toLowerCase()
      const roster = await guildRoster(id).catch(() => new Map<string, RosterEntry>())
      for (const m of roster.values()) {
        if (m.name.toLowerCase().includes(ql)) matchedIds.push(m.id)
      }
      for (const [key, val] of people.entries()) {
        if (key.startsWith(`${id}:`) && val.ok && val.user.name.toLowerCase().includes(ql) && !matchedIds.includes(val.user.id)) {
          matchedIds.push(val.user.id)
        }
      }
    }

    const caseIdQuery = /^#?\d+$/.test(q) ? Number(q.replace(/^#/, '')) : null
    const safeCaseId = caseIdQuery !== null && caseIdQuery <= 2_147_483_647 ? caseIdQuery : null

    const where: string[] = ['guild_id = $1']
    const args: unknown[] = [id]
    const push = (val: unknown) => {
      args.push(val)
      return `$${args.length}`
    }
    if (days > 0) where.push(`created_at > now() - make_interval(days => ${push(days)}::int)`)
    if (action) where.push(`action = ${push(action)}`)
    if (/^\d{15,21}$/.test(moderator)) where.push(`moderator_id = ${push(moderator)}::bigint`)
    if (/^\d{15,21}$/.test(target)) where.push(`target_id = ${push(target)}::bigint`)
    if (q) {
      const ors: string[] = []
      const like = push(`%${q}%`)
      ors.push(`COALESCE(reason, '') ILIKE ${like}`)
      ors.push(`target_id::text ILIKE ${like}`)
      ors.push(`moderator_id::text ILIKE ${like}`)
      if (safeCaseId !== null) ors.push(`case_id = ${push(safeCaseId)}::int`)
      if (matchedIds.length) {
        const arr = push(matchedIds.slice(0, 200))
        ors.push(`target_id::text = ANY(${arr}::text[])`)
        ors.push(`moderator_id::text = ANY(${arr}::text[])`)
      }
      where.push(`(${ors.join(' OR ')})`)
    }
    const whereSql = where.join(' AND ')
    const offset = (page - 1) * limit

    const timeSql = days > 0 ? 'AND created_at > now() - make_interval(days => $2::int)' : ''
    const timeArgs = days > 0 ? [id, days] : [id]

    const [summaryRows, actionRows, modRows, activeRows, countRows, caseRows] = await Promise.all([
      pool.query<{ total: number; targets: number; mods: number }>(
        `SELECT count(*)::int AS total, count(DISTINCT target_id)::int AS targets, count(DISTINCT moderator_id)::int AS mods
           FROM guild_cases WHERE guild_id = $1 ${timeSql}`,
        timeArgs
      ),
      pool.query<{ action: string; count: number }>(
        `SELECT action, count(*)::int AS count FROM guild_cases WHERE guild_id = $1 ${timeSql} GROUP BY action ORDER BY count DESC`,
        timeArgs
      ),
      pool.query<{ id: string; count: number }>(
        `SELECT moderator_id::text AS id, count(*)::int AS count FROM guild_cases WHERE guild_id = $1 ${timeSql}
          GROUP BY moderator_id ORDER BY count DESC LIMIT 25`,
        timeArgs
      ),
      pool.query<{ count: number }>(
        `SELECT (
           (SELECT count(*) FROM guild_mutes WHERE guild_id = $1 AND (expires_at IS NULL OR expires_at > now())) +
           (SELECT count(*) FROM guild_jails WHERE guild_id = $1 AND (expires_at IS NULL OR expires_at > now())) +
           (SELECT count(*) FROM guild_hardbans WHERE guild_id = $1)
         )::int AS count`,
        [id]
      ),
      pool.query<{ count: number }>(`SELECT count(*)::int AS count FROM guild_cases WHERE ${whereSql}`, args),
      pool.query<{ case_id: number; action: string; target_id: string; moderator_id: string; reason: string | null; at: string }>(
        `SELECT case_id, action, target_id::text, moderator_id::text, reason, created_at AS at
           FROM guild_cases WHERE ${whereSql} ORDER BY created_at DESC, case_id DESC LIMIT ${limit} OFFSET ${offset}`,
        args
      )
    ])

    const ids = [...caseRows.rows.flatMap((r) => [r.target_id, r.moderator_id]), ...modRows.rows.map((r) => r.id)]
    const who = await lookup(id, ids)
    const total = countRows.rows[0]?.count ?? 0
    return c.json({
      days,
      page,
      limit,
      total,
      pages: Math.max(1, Math.ceil(total / limit)),
      summary: {
        totalCases: summaryRows.rows[0]?.total ?? 0,
        uniqueTargets: summaryRows.rows[0]?.targets ?? 0,
        activeMods: summaryRows.rows[0]?.mods ?? 0,
        activePunishments: activeRows.rows[0]?.count ?? 0
      },
      actions: actionRows.rows,
      moderators: modRows.rows.map((r) => ({ user: who.get(r.id)!, count: r.count })),
      cases: caseRows.rows.map((r) => ({
        id: r.case_id,
        action: r.action,
        target: who.get(r.target_id)!,
        moderator: who.get(r.moderator_id)!,
        reason: r.reason,
        at: r.at
      }))
    })
  } catch (err) {
    console.error('[dashboard] moderation failed:', err)
    return c.json({ error: 'discord' }, 502)
  }
}

// member directory: every server member merged with 30d activity, punishment counts, mod counts and active punishments
export async function getMembers(c: Context) {
  const session = getSession(c)
  if (!session) return c.json({ error: 'logged_out' }, 401)
  const id = c.req.param('id') ?? ''
  const q = (c.req.query('q') ?? '').trim()
  const sort = (c.req.query('sort') ?? 'activity').trim()
  const page = Math.max(1, Number(c.req.query('page') ?? 1) || 1)
  const limit = 30
  try {
    const [mine, bot] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
    const mineHere = mine.find((g) => g.id === id)
    if (!mineHere || !bot.has(id) || !canManage(mineHere)) return c.json({ error: 'not_found' }, 404)

    const [roster, msgRows, voiceRows, targetRows, modRows, muteRows, jailRows, hardbanRows] = await Promise.all([
      guildRoster(id),
      pool.query<{ id: string; count: number }>(
        `SELECT user_id::text AS id, SUM(message_count)::int AS count FROM daily_user_message_activity
          WHERE guild_id = $1 AND activity_date > current_date - 30 GROUP BY user_id`,
        [id]
      ),
      pool.query<{ id: string; count: number }>(
        `SELECT user_id::text AS id, SUM(total_seconds)::int AS count FROM daily_user_voice_activity
          WHERE guild_id = $1 AND activity_date > current_date - 30 GROUP BY user_id`,
        [id]
      ),
      pool.query<{ id: string; count: number }>(
        `SELECT target_id::text AS id, count(*)::int AS count FROM guild_cases WHERE guild_id = $1 GROUP BY target_id`,
        [id]
      ),
      pool.query<{ id: string; count: number }>(
        `SELECT moderator_id::text AS id, count(*)::int AS count FROM guild_cases WHERE guild_id = $1 GROUP BY moderator_id`,
        [id]
      ),
      pool.query<{ id: string }>(
        `SELECT DISTINCT user_id::text AS id FROM guild_mutes WHERE guild_id = $1 AND (expires_at IS NULL OR expires_at > now())`,
        [id]
      ),
      pool.query<{ id: string }>(
        `SELECT DISTINCT user_id::text AS id FROM guild_jails WHERE guild_id = $1 AND (expires_at IS NULL OR expires_at > now())`,
        [id]
      ),
      pool.query<{ id: string }>(`SELECT DISTINCT user_id::text AS id FROM guild_hardbans WHERE guild_id = $1`, [id])
    ])

    const msgs = new Map(msgRows.rows.map((r) => [r.id, r.count]))
    const voice = new Map(voiceRows.rows.map((r) => [r.id, r.count]))
    const puns = new Map(targetRows.rows.map((r) => [r.id, r.count]))
    const mods = new Map(modRows.rows.map((r) => [r.id, r.count]))
    const muted = new Set(muteRows.rows.map((r) => r.id))
    const jailed = new Set(jailRows.rows.map((r) => r.id))
    const hardbanned = new Set(hardbanRows.rows.map((r) => r.id))

    const rows = [...roster.values()].map((m) => ({
      user: { id: m.id, name: m.name, avatar: m.avatar, guildAvatar: m.guildAvatar } as GuildMember,
      joinedAt: m.joinedAt,
      inServer: true,
      roles: m.roleIds.length,
      messages: msgs.get(m.id) ?? 0,
      voice: voice.get(m.id) ?? 0,
      punishments: puns.get(m.id) ?? 0,
      modActions: mods.get(m.id) ?? 0,
      active: {
        muted: muted.has(m.id),
        jailed: jailed.has(m.id),
        hardbanned: hardbanned.has(m.id),
        timedOut: Boolean(m.timeoutUntil && Date.parse(m.timeoutUntil) > Date.now())
      }
    }))

    // if searching by an exact user ID not in the guild (e.g. banned/left member), resolve them so managers can still open their profile
    let filtered = rows
    if (q) {
      const ql = q.toLowerCase()
      // username, display name, server nickname or user ID
      filtered = rows.filter((r) => (roster.get(r.user.id)?.search ?? r.user.name.toLowerCase()).includes(ql) || r.user.id.includes(ql))
      if (/^\d{15,21}$/.test(q) && !roster.has(q)) {
        const external = await person(id, q)
        filtered.unshift({
          user: external,
          joinedAt: null,
          inServer: false,
          roles: 0,
          messages: msgs.get(q) ?? 0,
          voice: voice.get(q) ?? 0,
          punishments: puns.get(q) ?? 0,
          modActions: mods.get(q) ?? 0,
          active: { muted: muted.has(q), jailed: jailed.has(q), hardbanned: hardbanned.has(q), timedOut: false }
        })
      }
    }

    filtered.sort((a, b) => {
      if (sort === 'punishments') return b.punishments - a.punishments || b.messages - a.messages || a.user.name.localeCompare(b.user.name)
      if (sort === 'mod') return b.modActions - a.modActions || b.messages - a.messages || a.user.name.localeCompare(b.user.name)
      if (sort === 'joined') return (Date.parse(b.joinedAt ?? '') || 0) - (Date.parse(a.joinedAt ?? '') || 0) || a.user.name.localeCompare(b.user.name)
      if (sort === 'name') return a.user.name.localeCompare(b.user.name)
      return b.messages - a.messages || b.voice - a.voice || b.punishments - a.punishments || a.user.name.localeCompare(b.user.name)
    })

    const total = filtered.length
    const pages = Math.max(1, Math.ceil(total / limit))
    const slice = filtered.slice((page - 1) * limit, page * limit)
    return c.json({ total, page, pages, members: slice })
  } catch (err) {
    console.error('[dashboard] members failed:', err)
    return c.json({ error: 'discord' }, 502)
  }
}

// full member profile for managers: activity, punishments, active sanctions, mod history, notes, commands, roles & birthday
export async function getMemberProfile(c: Context) {
  const session = getSession(c)
  if (!session) return c.json({ error: 'logged_out' }, 401)
  const id = c.req.param('id') ?? ''
  const memberId = c.req.param('memberId') ?? ''
  if (!/^\d{15,21}$/.test(memberId)) return c.json({ error: 'bad_request' }, 400)
  const days = RANGES.includes(Number(c.req.query('days'))) ? Number(c.req.query('days')) : 30
  try {
    const [mine, bot] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
    const mineHere = mine.find((g) => g.id === id)
    if (!mineHere || !bot.has(id) || !canManage(mineHere)) return c.json({ error: 'not_found' }, 404)

    const [
      act,
      rosterEntry,
      guild,
      userRow,
      levelRow,
      anonConfessRow,
      punishmentRows,
      modRows,
      muteRows,
      jailRows,
      hardbanRows,
      noteRows,
      cmdTotalRow,
      cmdRecentRows,
      names,
      look,
      premiumRow
    ] = await Promise.all([
      memberActivity(id, days, memberId),
      guildMember(id, memberId),
      guildMeta(id),
      pool.query<{ month: number | null; day: number | null; timezone: string | null }>(
        `SELECT EXTRACT(MONTH FROM birthday)::int AS month, EXTRACT(DAY FROM birthday)::int AS day, timezone FROM users WHERE user_id = $1`,
        [memberId]
      ),
      pool.query<{ xp: number }>(`SELECT xp::int AS xp FROM user_level_data WHERE guild_id = $1 AND user_id = $2`, [id, memberId]),
      pool.query<{ anonymous: boolean }>(`SELECT COALESCE((SELECT anonymous FROM guild_confession_config WHERE guild_id = $1), false) AS anonymous`, [id]),
      pool.query<{ case_id: number; action: string; moderator_id: string; reason: string | null; at: string }>(
        `SELECT case_id, action, moderator_id::text, reason, created_at AS at FROM guild_cases
          WHERE guild_id = $1 AND target_id = $2 ORDER BY created_at DESC, case_id DESC LIMIT 100`,
        [id, memberId]
      ),
      pool.query<{ case_id: number; action: string; target_id: string; reason: string | null; at: string }>(
        `SELECT case_id, action, target_id::text, reason, created_at AS at FROM guild_cases
          WHERE guild_id = $1 AND moderator_id = $2 ORDER BY created_at DESC, case_id DESC LIMIT 100`,
        [id, memberId]
      ),
      pool.query<{ mute_type: string; reason: string | null; expires_at: string | null; created_at: string }>(
        `SELECT mute_type, reason, expires_at, created_at FROM guild_mutes
          WHERE guild_id = $1 AND user_id = $2 AND (expires_at IS NULL OR expires_at > now()) ORDER BY created_at DESC`,
        [id, memberId]
      ),
      pool.query<{ expires_at: string | null; created_at: string }>(
        `SELECT expires_at, created_at FROM guild_jails
          WHERE guild_id = $1 AND user_id = $2 AND (expires_at IS NULL OR expires_at > now()) LIMIT 1`,
        [id, memberId]
      ),
      pool.query<{ reason: string | null }>(`SELECT reason FROM guild_hardbans WHERE guild_id = $1 AND user_id = $2 LIMIT 1`, [id, memberId]),
      pool.query<{ id: number; author_id: string; note: string; created_at: string }>(
        `SELECT id, author_id::text, note, created_at FROM guild_member_notes
          WHERE guild_id = $1 AND user_id = $2 ORDER BY created_at DESC LIMIT 50`,
        [id, memberId]
      ),
      pool.query<{ count: number }>(
        `SELECT count(*)::int AS count FROM guild_command_log
          WHERE guild_id = $1 AND user_id = $2 AND used_at > now() - make_interval(days => $3::int)
            AND (NOT COALESCE((SELECT anonymous FROM guild_confession_config WHERE guild_id = $1), false) OR command <> 'confess')`,
        [id, memberId, days]
      ),
      pool.query<{ command: string; channel_id: string | null; at: string }>(
        `SELECT command, channel_id::text, used_at AS at FROM guild_command_log
          WHERE guild_id = $1 AND user_id = $2
            AND (NOT COALESCE((SELECT anonymous FROM guild_confession_config WHERE guild_id = $1), false) OR command <> 'confess')
          ORDER BY used_at DESC LIMIT 30`,
        [id, memberId]
      ),
      channelNames(id),
      // their own Discord banner and profile colour, for the profile's cover
      discord<{ banner: string | null; accent_color: number | null }>(`/users/${memberId}`, `Bot ${BOT_TOKEN}`).catch(() => null),
      pool.query(`SELECT 1 FROM user_premium WHERE user_id = $1 AND (expires_at IS NULL OR expires_at > now()) LIMIT 1`, [memberId])
    ])
    void anonConfessRow

    const relatedIds = [
      ...punishmentRows.rows.map((r) => r.moderator_id),
      ...modRows.rows.map((r) => r.target_id),
      ...noteRows.rows.map((r) => r.author_id)
    ]
    const who = await lookup(id, relatedIds)

    const roleMap = new Map(guild.roles.map((r) => [r.id, r]))
    const roles = (rosterEntry?.roleIds ?? [])
      .map((rid) => roleMap.get(rid))
      .filter((r): r is Role & { position?: number } => Boolean(r))
      .sort((a, b) => (b.position ?? 0) - (a.position ?? 0))
      .map((r) => ({ id: r.id, name: r.name, color: r.color }))

    const countByAction = (rows: { action: string }[]) => {
      const m = new Map<string, number>()
      for (const r of rows) m.set(r.action, (m.get(r.action) ?? 0) + 1)
      return [...m.entries()].map(([action, count]) => ({ action, count })).sort((a, b) => b.count - a.count)
    }

    const uRow = userRow.rows[0]
    const xp = levelRow.rows[0]?.xp ?? 0
    const level = xp > 0 ? Math.floor(Math.sqrt(xp / 10)) : 0

    return c.json({
      days,
      member: {
        ...act.member,
        inServer: Boolean(rosterEntry),
        joinedAt: rosterEntry?.joinedAt ?? null,
        boostingSince: rosterEntry?.boostingSince ?? null,
        timeoutUntil: rosterEntry?.timeoutUntil ?? null,
        banner: look?.banner ?? null,
        accentColor: look?.accent_color ?? null,
        premium: premiumRow.rowCount! > 0,
        roles
      },
      profile: {
        birthday:
          uRow?.month && uRow?.day
            ? { month: uRow.month, day: uRow.day, timezone: validTimezone(uRow.timezone) }
            : null,
        xp,
        level
      },
      activity: {
        rank: act.rank,
        series: act.series,
        totals: act.totals,
        before: act.before,
        channels: act.channels,
        commands: {
          total: cmdTotalRow.rows[0]?.count ?? 0,
          recent: cmdRecentRows.rows.map((r) => ({
            command: r.command,
            channel: r.channel_id ? (names.get(r.channel_id) ?? null) : null,
            at: r.at
          }))
        }
      },
      punishments: {
        total: punishmentRows.rows.length,
        actions: countByAction(punishmentRows.rows),
        active: {
          timeoutUntil: rosterEntry?.timeoutUntil ?? null,
          mutes: muteRows.rows.map((m) => ({ type: m.mute_type, reason: m.reason, expiresAt: m.expires_at, at: m.created_at })),
          jail: jailRows.rows[0] ? { expiresAt: jailRows.rows[0].expires_at, at: jailRows.rows[0].created_at } : null,
          hardban: hardbanRows.rows[0] ? { reason: hardbanRows.rows[0].reason } : null
        },
        cases: punishmentRows.rows.map((r) => ({
          id: r.case_id,
          action: r.action,
          moderator: who.get(r.moderator_id)!,
          reason: r.reason,
          at: r.at
        })),
        notes: noteRows.rows.map((n) => ({
          id: n.id,
          author: who.get(n.author_id)!,
          note: n.note,
          at: n.created_at
        }))
      },
      moderation: {
        total: modRows.rows.length,
        actions: countByAction(modRows.rows),
        cases: modRows.rows.map((r) => ({
          id: r.case_id,
          action: r.action,
          target: who.get(r.target_id)!,
          reason: r.reason,
          at: r.at
        }))
      }
    })
  } catch (err) {
    console.error('[dashboard] member profile failed:', err)
    return c.json({ error: 'discord' }, 502)
  }
}
