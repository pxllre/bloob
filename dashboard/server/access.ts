import type { Context } from 'hono'
import { getSession } from './auth.ts'
import { pool } from './db.ts'
import { BOT_TOKEN, botGuildIds, discord, isAdmin, userGuilds } from './guilds.ts'
import { forgetKeys } from './redis.ts'

// Access: the bot's /access commands (commands/security/fakepermissions.py, restrictcommand.py, disablecommand.py,
// disablemodule.py). Same rules: fake permissions are the owner's (and the fake owner's); restrictions and disabled
// commands and modules need Administrator. Each save drops the bot's Redis copy so it applies at once.

// FakePermission in fakepermissions.py
const FAKE = ['administrator', 'manage_guild', 'manage_channels', 'manage_messages', 'manage_expressions', 'moderate_members', 'manage_nicknames', 'manage_roles', 'ban_members', 'kick_members']
// the channels /access command disable takes (discord.TextChannel: text and announcement)
const CHANNEL_TYPES = new Set([0, 5])

const BOT_API = process.env.BOT_API_URL || 'http://adore:8080'
const API_TOKEN = process.env.INTERNAL_API_TOKEN || ''
type Catalog = { commands: { name: string; description: string }[]; roots: { key: string; name: string }[]; modules: { name: string; count: number }[] }
let catalog: { at: number; data: Catalog } | null = null
// bloob's commands and modules, named as /access stores them (adore/api/routes/access.py); kept 10 minutes
async function getCatalog(): Promise<Catalog | null> {
  if (catalog && Date.now() - catalog.at < 600_000) return catalog.data
  const res = await fetch(`${BOT_API}/internal/access/catalog`, { headers: { authorization: `Bearer ${API_TOKEN}` }, signal: AbortSignal.timeout(8000) }).catch(() => null)
  if (!res?.ok) return catalog?.data ?? null
  catalog = { at: Date.now(), data: (await res.json()) as Catalog }
  return catalog.data
}

async function access(c: Context) {
  const session = getSession(c)
  if (!session) return { error: c.json({ error: 'logged_out' }, 401) }
  const id = c.req.param('id') ?? ''
  const [mine, bots] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
  const g = mine.find((x) => x.id === id)
  if (!g || !bots.has(id)) return { error: c.json({ error: 'not_found' }, 404) }
  const fakeOwner = (await pool.query<{ f: string | null }>('SELECT fakeowner::text AS f FROM guilds WHERE guild_id = $1', [id])).rows[0]?.f
  const owner = g.owner || fakeOwner === session.id
  const admin = isAdmin(g)
  if (!owner && !admin) return { error: c.json({ error: 'not_found' }, 404) }
  return { id, owner, admin }
}

type Scope = { everywhere: boolean; channels: string[]; roles: string[] }
function scopes(rows: { name: string; scope: string; scope_id: string | null }[]) {
  const out = new Map<string, Scope>()
  for (const r of rows) {
    const s = out.get(r.name) ?? { everywhere: false, channels: [], roles: [] }
    if (r.scope === 'global') s.everywhere = true
    else if (r.scope === 'channel' && r.scope_id) s.channels.push(r.scope_id)
    else if (r.scope === 'role' && r.scope_id) s.roles.push(r.scope_id)
    out.set(r.name, s)
  }
  return [...out].map(([name, s]) => ({ name, ...s })).sort((a, b) => a.name.localeCompare(b.name))
}
const grouped = (rows: { key: string; value: string }[]) => {
  const out = new Map<string, string[]>()
  for (const r of rows) out.set(r.key, [...(out.get(r.key) ?? []), r.value])
  return [...out].map(([key, values]) => ({ key, values }))
}

export async function getAccess(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const { id } = a
    const [fake, restricted, commands, modules, roles, channels, cat] = await Promise.all([
      pool.query<{ key: string; value: string }>('SELECT role_id::text AS key, permission_name AS value FROM guild_fake_permissions WHERE guild_id = $1 ORDER BY id', [id]),
      pool.query<{ key: string; value: string }>('SELECT command_name AS key, role_id::text AS value FROM guild_restricted_commands WHERE guild_id = $1 ORDER BY id', [id]),
      pool.query('SELECT command_name AS name, scope, scope_id::text FROM guild_disabled_commands WHERE guild_id = $1 ORDER BY id', [id]),
      pool.query('SELECT module_name AS name, scope, scope_id::text FROM guild_disabled_modules WHERE guild_id = $1 ORDER BY id', [id]),
      discord<{ id: string; name: string; color: number; position: number; managed: boolean }[]>(`/guilds/${id}/roles`, `Bot ${BOT_TOKEN}`),
      discord<{ id: string; name: string; type: number; position: number }[]>(`/guilds/${id}/channels`, `Bot ${BOT_TOKEN}`),
      getCatalog()
    ])
    return c.json({
      canFake: a.owner,
      canRules: a.admin,
      fake: grouped(fake.rows).map((r) => ({ role: r.key, perms: r.values })),
      restricted: grouped(restricted.rows).map((r) => ({ command: r.key, roles: r.values })),
      commands: scopes(commands.rows),
      modules: scopes(modules.rows),
      roles: roles
        .filter((r) => r.id !== id)
        .sort((x, y) => y.position - x.position)
        .map(({ id, name, color, managed }) => ({ id, name, color, managed })),
      channels: channels
        .filter((ch) => CHANNEL_TYPES.has(ch.type))
        .sort((x, y) => x.position - y.position)
        .map(({ id, name }) => ({ id, name })),
      catalog: cat
    })
  } catch (err) {
    console.error('[dashboard] access failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

const ids = (v: unknown) => Array.isArray(v) && v.every((x) => typeof x === 'string' && /^\d{17,20}$/.test(x))

// one change at a time, each giving the whole new state of one row:
// { fake: { role, perms } } | { restrict: { command, roles } } | { disable: { kind, name, everywhere, channels, roles } }
export async function saveAccess(c: Context) {
  const body = await c.req.json<Record<string, Record<string, unknown>>>().catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    const { id } = a
    const cat = await getCatalog()
    await pool.query('INSERT INTO guilds (guild_id) VALUES ($1) ON CONFLICT (guild_id) DO NOTHING', [id])

    if (body.fake) {
      if (!a.owner) return c.json({ error: 'owner_only' }, 403)
      const { role, perms } = body.fake
      if (!ids([role]) || role === id || !Array.isArray(perms) || !perms.every((p) => FAKE.includes(p as string))) return c.json({ error: 'bad_request' }, 400)
      await pool.query('DELETE FROM guild_fake_permissions WHERE guild_id = $1 AND role_id = $2', [id, role])
      for (const p of new Set(perms as string[])) {
        await pool.query('INSERT INTO guild_fake_permissions (guild_id, role_id, permission_name) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING', [id, role, p])
      }
      await forgetKeys(`fake_perms:${id}`)
      return c.json({ ok: true })
    }

    if (!a.admin) return c.json({ error: 'admin_only' }, 403)

    if (body.restrict) {
      const { command, roles } = body.restrict
      if (typeof command !== 'string' || !ids(roles)) return c.json({ error: 'bad_request' }, 400)
      // like /access restrict: only commands bloob has (removing an old one always works)
      if ((roles as string[]).length && !cat?.roots.some((r) => r.key === command)) return c.json({ error: cat ? 'no_command' : 'no_bot' }, 409)
      await pool.query('DELETE FROM guild_restricted_commands WHERE guild_id = $1 AND command_name = $2', [id, command])
      for (const r of new Set(roles as string[])) {
        await pool.query('INSERT INTO guild_restricted_commands (guild_id, command_name, role_id) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING', [id, command, r])
      }
      await forgetKeys(`cmd_restrictions:${id}`)
      return c.json({ ok: true })
    }

    if (body.disable) {
      const { kind, name, everywhere, channels, roles } = body.disable
      if ((kind !== 'command' && kind !== 'module') || typeof name !== 'string' || typeof everywhere !== 'boolean' || !ids(channels) || !ids(roles)) {
        return c.json({ error: 'bad_request' }, 400)
      }
      const on = everywhere || (channels as string[]).length > 0 || (roles as string[]).length > 0
      const known = kind === 'command' ? cat?.commands.some((x) => x.name === name) : cat?.modules.some((x) => x.name === name)
      if (on && !known) return c.json({ error: cat ? `no_${kind}` : 'no_bot' }, 409)
      const table = kind === 'command' ? 'guild_disabled_commands' : 'guild_disabled_modules'
      const column = kind === 'command' ? 'command_name' : 'module_name'
      await pool.query(`DELETE FROM ${table} WHERE guild_id = $1 AND ${column} = $2`, [id, name])
      const rows: [string, string | null][] = everywhere
        ? [['global', null]]
        : [...[...new Set(channels as string[])].map((x): [string, string] => ['channel', x]), ...[...new Set(roles as string[])].map((x): [string, string] => ['role', x])]
      for (const [scope, scopeId] of rows) {
        await pool.query(`INSERT INTO ${table} (guild_id, scope, scope_id, ${column}) VALUES ($1, $2, $3, $4) ON CONFLICT DO NOTHING`, [id, scope, scopeId, name])
      }
      await forgetKeys(kind === 'command' ? `disabled_cmds:${id}` : `disabled_mods:${id}`)
      return c.json({ ok: true })
    }
    return c.json({ error: 'bad_request' }, 400)
  } catch (err) {
    console.error('[dashboard] access save failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}
