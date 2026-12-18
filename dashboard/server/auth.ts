import { createCipheriv, createDecipheriv, createHash, randomBytes } from 'node:crypto'
import { Hono, type Context } from 'hono'
import { deleteCookie, getCookie, setCookie } from 'hono/cookie'
import { takeKey } from './redis.ts'

// bloob's bot app, the same one bloob.lol logs in with; it's a public client, so the login uses PKCE, not a secret
export const CLIENT_ID = process.env.STATUS_DISCORD_CLIENT_ID ?? ''
// optional: only used if an Activity token exchange omits PKCE code_verifier
const CLIENT_SECRET = (process.env.DASHBOARD_CLIENT_SECRET || process.env.STATUS_DISCORD_CLIENT_SECRET || '').trim()
// the bloob presence app runs the same Activity; its page says which app it was opened from
export const PRESENCE_APP_ID = (process.env.PRESENCE_APP_ID || '1576877882322583704').trim()
const ACTIVITY_SECRETS: Record<string, string> = {
  [CLIENT_ID]: CLIENT_SECRET,
  [PRESENCE_APP_ID]: (process.env.PRESENCE_CLIENT_SECRET || '').trim()
}
// the session lives in the cookie (or Activity Bearer token) itself, encrypted with this key (64 hex characters)
const KEY = Buffer.from(process.env.DASHBOARD_SESSION_KEY ?? '', 'hex')
if (!CLIENT_ID || KEY.length !== 32) throw new Error('STATUS_DISCORD_CLIENT_ID and DASHBOARD_SESSION_KEY (64 hex) must be set')

// the address people open; Discord sends them back to <it>/auth/callback
export const BASE_URL = (process.env.DASHBOARD_URL || 'http://localhost:5180').replace(/\/$/, '')
const REDIRECT_URI = `${BASE_URL}/auth/callback`
const SECURE = BASE_URL.startsWith('https://')
const SESSION = 'bloob_dash'
const STATE = 'bloob_dash_state'
const API = 'https://discord.com/api/v10'
// bloob's support server; the login page's "Join the bloob support server" adds people with guilds.join
const SUPPORT_GUILD = '1313076608285933608'
const BOT_TOKEN = process.env.BLOOB_TOKEN ?? ''

export type Session = { id: string; username: string; name: string | null; avatar: string | null; token: string; exp: number }

// someone who logged in on an appeal page (bloob.lol/appeal/<slug>); only who they are, no Discord token
export type AppealUser = { id: string; username: string; avatar: string | null; exp: number }
const APPEAL = 'bloob_appeal'
export const SLUG = /^[a-z0-9][a-z0-9-]{0,30}[a-z0-9]$/

export function seal(session: Session | AppealUser): string {
  const iv = randomBytes(12)
  const cipher = createCipheriv('aes-256-gcm', KEY, iv)
  const body = Buffer.concat([cipher.update(JSON.stringify(session), 'utf8'), cipher.final()])
  return Buffer.concat([iv, cipher.getAuthTag(), body]).toString('base64url')
}

export function unseal<T extends { exp: number } = Session>(value: string): T | null {
  try {
    const raw = Buffer.from(value, 'base64url')
    const decipher = createDecipheriv('aes-256-gcm', KEY, raw.subarray(0, 12))
    decipher.setAuthTag(raw.subarray(12, 28))
    const session = JSON.parse(Buffer.concat([decipher.update(raw.subarray(28)), decipher.final()]).toString('utf8')) as T
    return session.exp > Date.now() ? session : null
  } catch {
    return null
  }
}

export function getSession(c: Context): Session | null {
  const authHeader = c.req.header('authorization')
  if (authHeader?.startsWith('Bearer ')) {
    const token = authHeader.slice(7).trim()
    return token ? unseal(token) : null
  }
  const value = getCookie(c, SESSION)
  return value ? unseal(value) : null
}

export function getAppealUser(c: Context): AppealUser | null {
  const value = getCookie(c, APPEAL)
  return value ? unseal<AppealUser>(value) : null
}

export const auth = new Hono()

// an appeal page's login: bloob added to the person's own apps (Discord's "Add to My Apps": their username and
// picture, and bloob may DM them), so bloob can tell them the decision after they've left or been banned
auth.get('/appeal', (c) => {
  const slug = c.req.query('slug') ?? ''
  if (!SLUG.test(slug)) return c.redirect('/')
  if (c.req.header('host') !== new URL(BASE_URL).host) return c.redirect(`${BASE_URL}/auth/appeal?slug=${slug}`)
  const state = randomBytes(16).toString('base64url')
  const verifier = randomBytes(32).toString('base64url')
  setCookie(c, STATE, `${state}.${verifier}.${slug}`, { httpOnly: true, secure: SECURE, sameSite: 'Lax', path: '/auth', maxAge: 600 })
  const url = new URL('https://discord.com/oauth2/authorize')
  url.search = new URLSearchParams({
    client_id: CLIENT_ID,
    response_type: 'code',
    redirect_uri: REDIRECT_URI,
    scope: 'identify applications.commands',
    integration_type: '1',
    state,
    code_challenge: createHash('sha256').update(verifier).digest('base64url'),
    code_challenge_method: 'S256'
  }).toString()
  return c.redirect(url.toString())
})

auth.post('/appeal/logout', (c) => {
  deleteCookie(c, APPEAL, { path: '/' })
  return c.body(null, 204)
})

auth.get('/login', (c) => {
  // the state cookie has to sit on the host Discord sends people back to
  if (c.req.header('host') !== new URL(BASE_URL).host) return c.redirect(`${BASE_URL}/auth/login`)
  const state = randomBytes(16).toString('base64url')
  const verifier = randomBytes(32).toString('base64url')
  const join = c.req.query('join') === '1'
  setCookie(c, STATE, `${state}.${verifier}.${join ? '.join' : ''}`, { httpOnly: true, secure: SECURE, sameSite: 'Lax', path: '/auth', maxAge: 600 })
  const url = new URL('https://discord.com/oauth2/authorize')
  url.search = new URLSearchParams({
    client_id: CLIENT_ID,
    response_type: 'code',
    redirect_uri: REDIRECT_URI,
    scope: join ? 'identify guilds guilds.join' : 'identify guilds',
    state,
    code_challenge: createHash('sha256').update(verifier).digest('base64url'),
    code_challenge_method: 'S256',
    prompt: 'none'
  }).toString()
  return c.redirect(url.toString())
})

auth.get('/callback', async (c) => {
  const { code, state } = c.req.query()
  const [expected, verifier, slug, join] = (getCookie(c, STATE) ?? '').split('.')
  deleteCookie(c, STATE, { path: '/auth' })
  const failed = slug && SLUG.test(slug) ? `/appeal/${slug}?error=1` : '/login?error=1'
  if (!code || !state || !verifier || state !== expected) return c.redirect(failed)
  try {
    const tokenRes = await fetch(`${API}/oauth2/token`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: new URLSearchParams({
        grant_type: 'authorization_code',
        code,
        redirect_uri: REDIRECT_URI,
        client_id: CLIENT_ID,
        code_verifier: verifier
      })
    })
    if (!tokenRes.ok) throw new Error(`token ${tokenRes.status}`)
    const token = (await tokenRes.json()) as { access_token: string; expires_in: number }
    const meRes = await fetch(`${API}/users/@me`, { headers: { Authorization: `Bearer ${token.access_token}` } })
    if (!meRes.ok) throw new Error(`users/@me ${meRes.status}`)
    const user = (await meRes.json()) as { id: string; username: string; global_name: string | null; avatar: string | null }
    if (slug && SLUG.test(slug)) {
      const week = 7 * 86400
      const who: AppealUser = { id: user.id, username: user.username, avatar: user.avatar, exp: Date.now() + week * 1000 }
      setCookie(c, APPEAL, seal(who), { httpOnly: true, secure: SECURE, sameSite: 'Lax', path: '/', maxAge: week })
      return c.redirect(`/appeal/${slug}`)
    }
    const session = {
      id: user.id,
      username: user.username,
      name: user.global_name,
      avatar: user.avatar,
      token: token.access_token,
      exp: Date.now() + token.expires_in * 1000
    }
    if (join === 'join') {
      // adds them to the support server (Discord answers 204 when they're already in); a failure doesn't stop the login
      await fetch(`${API}/guilds/${SUPPORT_GUILD}/members/${user.id}`, {
        method: 'PUT',
        headers: { Authorization: `Bot ${BOT_TOKEN}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ access_token: token.access_token })
      }).catch((err) => console.error('[dashboard] support join failed:', err))
    }
    setCookie(c, SESSION, seal(session), { httpOnly: true, secure: SECURE, sameSite: 'Lax', path: '/', maxAge: token.expires_in })
    return c.redirect('/')
  } catch (err) {
    console.error('[dashboard] login failed:', err)
    return c.redirect(failed)
  }
})

auth.post('/logout', (c) => {
  deleteCookie(c, SESSION, { path: '/' })
  return c.body(null, 204)
})

const ACTIVITY_SESSION_SECONDS = 12 * 3600

// Discord Activity login: swaps the Embedded App SDK's OAuth code for a sealed Bearer token (12h)
export async function exchangeActivityToken(c: Context) {
  const body = await c.req.json<{ code?: unknown; code_verifier?: unknown; client_id?: unknown; guild?: unknown }>().catch(() => null)
  const code = typeof body?.code === 'string' ? body.code.trim() : ''
  const verifier = typeof body?.code_verifier === 'string' ? body.code_verifier.trim() : ''
  const clientId = typeof body?.client_id === 'string' && body.client_id ? body.client_id.trim() : CLIENT_ID
  if (!Object.hasOwn(ACTIVITY_SECRETS, clientId)) return c.json({ error: 'unknown_client' }, 400)
  const secret = ACTIVITY_SECRETS[clientId]
  if (!code) return c.json({ error: 'missing_code' }, 400)
  if (!verifier && !secret) return c.json({ error: 'missing_verifier' }, 400)

  try {
    const params = new URLSearchParams({
      grant_type: 'authorization_code',
      code,
      client_id: clientId
    })
    if (verifier) params.set('code_verifier', verifier)
    if (secret) params.set('client_secret', secret)

    const tokenRes = await fetch(`${API}/oauth2/token`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: params,
      signal: AbortSignal.timeout(10_000)
    })
    if (!tokenRes.ok) {
      console.error('[activity] token exchange failed:', tokenRes.status)
      return c.json({ error: 'token_exchange_failed' }, 401)
    }
    const token = (await tokenRes.json()) as { access_token: string; expires_in?: number }
    const meRes = await fetch(`${API}/users/@me`, {
      headers: { Authorization: `Bearer ${token.access_token}` },
      signal: AbortSignal.timeout(10_000)
    })
    if (!meRes.ok) {
      console.error('[activity] users/@me failed:', meRes.status)
      return c.json({ error: 'user_fetch_failed' }, 401)
    }
    const user = (await meRes.json()) as { id: string; username: string; global_name: string | null; avatar: string | null }
    const ttl = Math.min(ACTIVITY_SESSION_SECONDS, token.expires_in && token.expires_in > 0 ? token.expires_in : ACTIVITY_SESSION_SECONDS)
    const session: Session = {
      id: user.id,
      username: user.username,
      name: user.global_name,
      avatar: user.avatar,
      token: token.access_token,
      exp: Date.now() + ttl * 1000
    }
    // whether /dashboard was just run here (see /activity/mode), told now to save a trip
    const guild = typeof body?.guild === 'string' && /^\d{17,20}$/.test(body.guild) ? body.guild : ''
    const dashboard = !!guild && (await takeKey(`activity:dashboard:${guild}:${user.id}`))
    return c.json({
      token: seal(session),
      dashboard,
      access_token: token.access_token,
      user: { id: user.id, username: user.username, name: user.global_name, avatar: user.avatar }
    })
  } catch (err) {
    console.error('[activity] login failed:', err)
    return c.json({ error: 'auth_failed' }, 502)
  }
}
