import { Hono, type Context } from 'hono'
import { CLIENT_ID, exchangeActivityToken, getSession } from './auth.ts'
import { takeKey } from './redis.ts'

// Discord's Activity proxy blocks requests to external hosts, so covers and avatars go through /activity/img.
// Only exact music artwork CDNs and Discord's CDN are allowed over https, with no redirects off the allowlist.
export const ALLOWED_IMG_HOSTS = new Set([
  'c.saavncdn.com',
  'i.scdn.co',
  'i1.sndcdn.com',
  'i2.sndcdn.com',
  'i3.sndcdn.com',
  'i4.sndcdn.com',
  'cdn.discordapp.com'
])

const ALLOWED_IMG_TYPES = /^image\/(jpeg|jpg|png|webp|gif|avif)\b/i
const MAX_IMG_BYTES = 5 * 1024 * 1024
const MAX_REDIRECTS = 3
const CACHE_MAX_ITEMS = 200
const CACHE_MAX_BYTES = 32 * 1024 * 1024

type CachedImage = { body: Uint8Array; type: string }
const cache = new Map<string, CachedImage>()
let cacheBytes = 0

function cacheGet(url: string): CachedImage | null {
  const hit = cache.get(url)
  if (!hit) return null
  cache.delete(url)
  cache.set(url, hit)
  return hit
}

function cacheSet(url: string, img: CachedImage) {
  if (img.body.byteLength > MAX_IMG_BYTES) return
  const prev = cache.get(url)
  if (prev) {
    cacheBytes -= prev.body.byteLength
    cache.delete(url)
  }
  while (cache.size >= CACHE_MAX_ITEMS || cacheBytes + img.body.byteLength > CACHE_MAX_BYTES) {
    const oldest = cache.keys().next().value
    if (!oldest) break
    const dropped = cache.get(oldest)!
    cacheBytes -= dropped.body.byteLength
    cache.delete(oldest)
  }
  cache.set(url, img)
  cacheBytes += img.body.byteLength
}

export function parseAllowedImageUrl(raw: string): URL | null {
  if (!raw || raw.length > 2048) return null
  let url: URL
  try {
    url = new URL(raw)
  } catch {
    return null
  }
  if (url.protocol !== 'https:') return null
  if (url.username || url.password || url.port) return null
  if (!ALLOWED_IMG_HOSTS.has(url.hostname.toLowerCase())) return null
  return url
}

async function readLimited(res: Response, maxBytes: number): Promise<Uint8Array | null> {
  const declared = Number(res.headers.get('content-length') ?? 0)
  if (declared > maxBytes) return null
  if (!res.body) return null
  const reader = res.body.getReader()
  const chunks: Uint8Array[] = []
  let total = 0
  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      total += value.byteLength
      if (total > maxBytes) {
        await reader.cancel().catch(() => {})
        return null
      }
      chunks.push(value)
    }
  } catch {
    return null
  }
  const out = new Uint8Array(total)
  let offset = 0
  for (const chunk of chunks) {
    out.set(chunk, offset)
    offset += chunk.byteLength
  }
  return out
}

export async function fetchAllowedImage(
  raw: string,
  fetcher: typeof fetch = fetch
): Promise<{ status: 200; body: Uint8Array; type: string } | { status: 400 | 502; error: string }> {
  let url = parseAllowedImageUrl(raw)
  if (!url) return { status: 400, error: 'disallowed_url' }

  const key = url.href
  const hit = cacheGet(key)
  if (hit) return { status: 200, ...hit }

  for (let hop = 0; hop <= MAX_REDIRECTS; hop++) {
    const res = await fetcher(url, {
      redirect: 'manual',
      signal: AbortSignal.timeout(8000),
      headers: { 'user-agent': 'bloob activity (https://activity.bloob.lol)' }
    }).catch(() => null)
    if (!res) return { status: 502, error: 'fetch_failed' }

    if (res.status >= 300 && res.status < 400) {
      const loc = res.headers.get('location')
      if (!loc || hop === MAX_REDIRECTS) return { status: 502, error: 'bad_redirect' }
      let next: URL
      try {
        next = new URL(loc, url)
      } catch {
        return { status: 400, error: 'disallowed_redirect' }
      }
      const allowedNext = parseAllowedImageUrl(next.href)
      if (!allowedNext) return { status: 400, error: 'disallowed_redirect' }
      url = allowedNext
      continue
    }

    if (!res.ok) return { status: 502, error: 'upstream_error' }
    const type = (res.headers.get('content-type') ?? '').split(';')[0]?.trim().toLowerCase() ?? ''
    if (!ALLOWED_IMG_TYPES.test(type)) return { status: 502, error: 'not_an_image' }
    const body = await readLimited(res, MAX_IMG_BYTES)
    if (!body) return { status: 502, error: 'too_large' }

    const img = { body, type }
    cacheSet(key, img)
    return { status: 200, ...img }
  }

  return { status: 502, error: 'too_many_redirects' }
}

export const activity = new Hono()

activity.get('/config', (c) => c.json({ clientId: CLIENT_ID }))

activity.post('/token', exchangeActivityToken)

// /dashboard leaves a note for whoever ran it; with it the Activity shows the whole dashboard, without it the player
activity.get('/mode', async (c) => {
  const session = getSession(c)
  const guild = c.req.query('guild') ?? ''
  if (!session || !/^\d+$/.test(guild)) return c.json({ dashboard: false })
  return c.json({ dashboard: await takeKey(`activity:dashboard:${guild}:${session.id}`) })
})

export async function serveImage(c: Context, raw: string) {
  const result = await fetchAllowedImage(raw)
  if (result.status !== 200) return c.json({ error: result.error }, result.status)
  return c.body(new Uint8Array(result.body).buffer, 200, {
    'Content-Type': result.type,
    'Cache-Control': 'public, max-age=86400',
    'X-Content-Type-Options': 'nosniff'
  })
}

activity.get('/img', (c) => serveImage(c, c.req.query('u') ?? ''))
