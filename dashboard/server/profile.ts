import type { Context } from 'hono'
import { getSession } from './auth.ts'
import { pool } from './db.ts'
import { BOT_TOKEN, botGuildIds, discord, isAdmin, userGuilds } from './guilds.ts'

// The Bot profile page: bloob's name, About me, name style, avatar and banner in one server, like /customize
// (adore/commands/customize/customize.py). Everything goes to Discord's PATCH /guilds/<id>/members/@me with the bot
// token. The name style isn't in Discord's docs: display_name_font_id, display_name_effect_id and display_name_colors
// work for bots, and Discord keeps a style only when all three are sent together (colours may be []).
// Who can edit: the owner and the fake owner, and Administrators when the owner turns that on
// (guild_config.customize_admins, which /customize follows too).
const API = 'https://discord.com/api/v10'
const MAX_NICK = 32
const MAX_BIO = 190
const MAX_IMAGE = 8 * 1024 * 1024
// Discord's in-app fonts (gg sans is 11) and the effects greed offers: Solid, Gradient, Neon, Toon, Pop
const FONTS = new Set([11, 3, 4, 6, 7, 8, 10, 12, 13, 14, 15, 16])
const EFFECTS = new Set([1, 2, 3, 4, 5])
const IMAGE = /^data:image\/(png|jpeg|webp|gif);base64,([A-Za-z0-9+/=]+)$/

type Member = {
  nick: string | null
  avatar: string | null
  banner: string | null
  joined_at: string
  display_name_styles: { font_id: number; effect_id: number; colors: number[] } | null
}
type BotUser = { id: string; username: string; global_name: string | null; avatar: string | null; banner: string | null }

// bloob's own account and its app's description (the About me shown when the server has none), kept ten minutes
let self: { at: number; user: BotUser; about: string } | null = null
async function bot() {
  if (self && Date.now() - self.at < 10 * 60_000) return self
  const [user, app] = await Promise.all([
    discord<BotUser>('/users/@me', `Bot ${BOT_TOKEN}`),
    discord<{ description?: string }>('/applications/@me', `Bot ${BOT_TOKEN}`).catch(() => ({ description: '' }))
  ])
  self = { at: Date.now(), user, about: app.description ?? '' }
  return self
}

async function access(c: Context) {
  const session = getSession(c)
  if (!session) return { error: c.json({ error: 'logged_out' }, 401) }
  const id = c.req.param('id') ?? ''
  const [mine, guilds] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
  const g = mine.find((x) => x.id === id)
  if (!g || !guilds.has(id)) return { error: c.json({ error: 'not_found' }, 404) }
  const row = (
    await pool.query<{ fakeowner: string | null; admins: boolean | null; bio: string | null }>(
      `SELECT (SELECT fakeowner::text FROM guilds WHERE guild_id = $1) AS fakeowner,
              (SELECT customize_admins FROM guild_config WHERE guild_id = $1) AS admins,
              (SELECT customize_bio FROM guild_config WHERE guild_id = $1) AS bio`,
      [id]
    )
  ).rows[0]
  const owner = g.owner || row?.fakeowner === session.id
  const adminsCanEdit = !!row?.admins
  return { id, userId: session.id, owner, adminsCanEdit, canEdit: owner || (adminsCanEdit && isAdmin(g)), bio: row?.bio ?? '' }
}

async function load(id: string, a: { owner: boolean; adminsCanEdit: boolean; canEdit: boolean; bio: string }) {
  const b = await bot()
  const m = await discord<Member>(`/guilds/${id}/members/${b.user.id}`, `Bot ${BOT_TOKEN}`)
  const s = m.display_name_styles
  return {
    canEdit: a.canEdit,
    isOwner: a.owner,
    adminsCanEdit: a.adminsCanEdit,
    bot: { id: b.user.id, username: b.user.username, name: b.user.global_name ?? b.user.username, avatar: b.user.avatar, banner: b.user.banner, about: b.about },
    profile: {
      nick: m.nick ?? '',
      // Discord doesn't send a member's bio back, so it's the one bloob saved (/customize bio and this page)
      bio: a.bio,
      avatar: m.avatar,
      banner: m.banner,
      joinedAt: m.joined_at,
      style: s ? { font: s.font_id, effect: s.effect_id, color: s.colors[0] ?? null } : null
    }
  }
}

export async function getProfile(c: Context) {
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    if (!a.canEdit) return c.json({ canEdit: false, isOwner: false, adminsCanEdit: a.adminsCanEdit })
    return c.json(await load(a.id, a))
  } catch (err) {
    console.error('[dashboard] profile failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

type Body = {
  nick?: string | null
  bio?: string | null
  avatar?: string | null
  banner?: string | null
  style?: { font: number; effect: number; color: number | null } | null
  adminsCanEdit?: boolean
}

const image = (v: unknown) => v === null || (typeof v === 'string' && IMAGE.test(v) && Buffer.byteLength(v.slice(v.indexOf(',') + 1), 'base64') <= MAX_IMAGE)

export async function saveProfile(c: Context) {
  const body = await c.req.json<Body>().catch(() => null)
  if (!body) return c.json({ error: 'bad_request' }, 400)
  const patch: Record<string, unknown> = {}
  if (body.nick !== undefined) {
    const nick = typeof body.nick === 'string' ? body.nick.trim() : null
    if (nick && [...nick].length > MAX_NICK) return c.json({ error: 'too_long' }, 400)
    patch.nick = nick || null
  }
  if (body.bio !== undefined) {
    const bio = typeof body.bio === 'string' ? body.bio.trim() : null
    if (bio && [...bio].length > MAX_BIO) return c.json({ error: 'too_long' }, 400)
    patch.bio = bio || null
  }
  for (const k of ['avatar', 'banner'] as const) {
    if (body[k] === undefined) continue
    if (!image(body[k])) return c.json({ error: 'bad_image' }, 400)
    patch[k] = body[k]
  }
  if (body.style !== undefined) {
    const s = body.style
    if (s === null) Object.assign(patch, { display_name_font_id: null, display_name_effect_id: null, display_name_colors: null })
    else {
      const color = s.color
      if (!FONTS.has(s.font) || !EFFECTS.has(s.effect) || (color !== null && !(Number.isInteger(color) && color >= 0 && color <= 0xffffff))) return c.json({ error: 'bad_request' }, 400)
      Object.assign(patch, { display_name_font_id: s.font, display_name_effect_id: s.effect, display_name_colors: color === null ? [] : [color] })
    }
  }
  try {
    const a = await access(c)
    if ('error' in a) return a.error
    if (!a.canEdit) return c.json({ error: 'owner_only' }, 403)
    if (body.adminsCanEdit !== undefined) {
      if (!a.owner) return c.json({ error: 'owner_only' }, 403)
      await pool.query('INSERT INTO guilds (guild_id) VALUES ($1) ON CONFLICT DO NOTHING', [a.id])
      await pool.query(
        `INSERT INTO guild_config (guild_id, customize_admins) VALUES ($1, $2)
         ON CONFLICT (guild_id) DO UPDATE SET customize_admins = EXCLUDED.customize_admins`,
        [a.id, body.adminsCanEdit === true]
      )
      a.adminsCanEdit = body.adminsCanEdit === true
    }
    if (Object.keys(patch).length) {
      const res = await fetch(`${API}/guilds/${a.id}/members/@me`, {
        method: 'PATCH',
        headers: { Authorization: `Bot ${BOT_TOKEN}`, 'Content-Type': 'application/json', 'X-Audit-Log-Reason': encodeURIComponent(`Bot profile changed on the dashboard by ${a.userId}`) },
        body: JSON.stringify(patch)
      })
      if (!res.ok) {
        const err = (await res.json().catch(() => null)) as { message?: string; retry_after?: number; errors?: unknown } | null
        console.error('[dashboard] profile patch refused:', res.status, JSON.stringify(err))
        // Discord's own words when it says why (an avatar changed too fast, a name it blocks)
        const detail = JSON.stringify(err?.errors ?? '').match(/"message":"([^"]+)"/)?.[1]
        return c.json({ error: res.status === 429 ? 'slow_down' : 'discord', message: detail ?? err?.message ?? null }, res.status === 429 ? 429 : 400)
      }
      if (patch.bio !== undefined) {
        await pool.query('INSERT INTO guilds (guild_id) VALUES ($1) ON CONFLICT DO NOTHING', [a.id])
        await pool.query(
          `INSERT INTO guild_config (guild_id, customize_bio) VALUES ($1, $2)
           ON CONFLICT (guild_id) DO UPDATE SET customize_bio = EXCLUDED.customize_bio`,
          [a.id, patch.bio]
        )
        a.bio = (patch.bio as string | null) ?? ''
      }
    }
    return c.json(await load(a.id, a))
  } catch (err) {
    console.error('[dashboard] profile save failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}
