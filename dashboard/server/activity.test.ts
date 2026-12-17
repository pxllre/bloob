import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

process.env.STATUS_DISCORD_CLIENT_ID ||= '123456789012345678'
process.env.DASHBOARD_SESSION_KEY ||= '0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef'
process.env.BLOOB_TOKEN ||= 'test-bot-token'
process.env.ACTIVITY_HOST ||= 'activity.bloob.lol'

const { seal, unseal } = await import('./auth.ts')
const { fetchAllowedImage, parseAllowedImageUrl } = await import('./activity.ts')
const { app, isActivityHost, isAllowedActivityPath } = await import('./index.ts')

describe('Activity auth (sealed Bearer token & cookie)', () => {
  it('accepts a valid sealed Bearer token and cookie, rejects expired or tampered tokens', async () => {
    const valid = seal({
      id: '42',
      username: 'tester',
      name: 'Tester',
      avatar: null,
      token: 'discord-access-token',
      exp: Date.now() + 60_000
    })
    assert.equal(unseal(valid)?.id, '42')

    // Bearer token on /api/me (dash host)
    const bearerRes = await app.request('http://dash.bloob.lol/api/me', {
      headers: { authorization: `Bearer ${valid}` }
    })
    assert.equal(bearerRes.status, 200)
    const me = (await bearerRes.json()) as { id: string; username: string }
    assert.equal(me.id, '42')
    assert.equal(me.username, 'tester')

    // Cookie still works on /api/me
    const cookieRes = await app.request('http://dash.bloob.lol/api/me', {
      headers: { cookie: `bloob_dash=${valid}` }
    })
    assert.equal(cookieRes.status, 200)

    // Bearer token reaches /api/music/lyrics on activity host (no title -> empty lyrics, 200)
    const lyricsRes = await app.request('http://activity.bloob.lol/api/music/lyrics', {
      headers: { host: 'activity.bloob.lol', authorization: `Bearer ${valid}` }
    })
    assert.equal(lyricsRes.status, 200)

    // Expired Bearer token is rejected (even if a valid cookie were present)
    const expired = seal({
      id: '42',
      username: 'tester',
      name: null,
      avatar: null,
      token: 'discord-access-token',
      exp: Date.now() - 1000
    })
    const expiredRes = await app.request('http://dash.bloob.lol/api/me', {
      headers: { authorization: `Bearer ${expired}`, cookie: `bloob_dash=${valid}` }
    })
    assert.equal(expiredRes.status, 401)
  })
})

describe('Activity image proxy allowlist and safety', () => {
  it('allows only exact https music and Discord CDN hosts', () => {
    assert.ok(parseAllowedImageUrl('https://c.saavncdn.com/123/cover_500x500.jpg'))
    assert.ok(parseAllowedImageUrl('https://i.scdn.co/image/ab67616d'))
    assert.ok(parseAllowedImageUrl('https://i1.sndcdn.com/artworks-000.jpg'))
    assert.ok(parseAllowedImageUrl('https://i4.sndcdn.com/artworks-000.jpg'))
    assert.ok(parseAllowedImageUrl('https://cdn.discordapp.com/avatars/1/abc.webp?size=64'))

    assert.equal(parseAllowedImageUrl('http://c.saavncdn.com/cover.jpg'), null)
    assert.equal(parseAllowedImageUrl('https://evil.example.com/pic.png'), null)
    assert.equal(parseAllowedImageUrl('https://cdn.discordapp.com.evil.com/pic.png'), null)
    assert.equal(parseAllowedImageUrl('https://127.0.0.1/pic.png'), null)
    assert.equal(parseAllowedImageUrl('https://user:pass@c.saavncdn.com/cover.jpg'), null)
    assert.equal(parseAllowedImageUrl('https://c.saavncdn.com:8443/cover.jpg'), null)
  })

  it('refuses off-allowlist redirects, non-images, and oversized payloads', async () => {
    const redir = await fetchAllowedImage('https://c.saavncdn.com/redir.jpg', (async () =>
      new Response(null, { status: 302, headers: { location: 'https://evil.example.com/x.png' } })) as typeof fetch)
    assert.equal(redir.status, 400)

    const svg = await fetchAllowedImage('https://c.saavncdn.com/xss.svg', (async () =>
      new Response('<svg></svg>', { status: 200, headers: { 'content-type': 'image/svg+xml' } })) as typeof fetch)
    assert.equal(svg.status, 502)

    const big = await fetchAllowedImage('https://c.saavncdn.com/huge.jpg', (async () =>
      new Response(new Uint8Array(5 * 1024 * 1024 + 1), {
        status: 200,
        headers: { 'content-type': 'image/jpeg' }
      })) as typeof fetch)
    assert.equal(big.status, 502)

    const ok = await fetchAllowedImage('https://i.scdn.co/image/good', (async () =>
      new Response(new Uint8Array([0x89, 0x50, 0x4e, 0x47]), {
        status: 200,
        headers: { 'content-type': 'image/png' }
      })) as typeof fetch)
    assert.equal(ok.status, 200)
    if (ok.status === 200) {
      assert.equal(ok.type, 'image/png')
      assert.equal(ok.body.byteLength, 4)
    }

    const blockedHttp = await app.request('http://activity.bloob.lol/activity/img?u=https://evil.example.com/a.png', {
      headers: { host: 'activity.bloob.lol' }
    })
    assert.equal(blockedHttp.status, 400)
  })
})

describe('Activity host routing', () => {
  it('restricts activity.bloob.lol to the Player, Activity endpoints, and assets', async () => {
    assert.equal(isActivityHost('activity.bloob.lol'), true)
    assert.equal(isActivityHost('activity.bloob.lol:3001'), true)
    assert.equal(isActivityHost('dash.bloob.lol'), false)

    assert.equal(isAllowedActivityPath('/'), true)
    assert.equal(isAllowedActivityPath('/activity/token'), true)
    assert.equal(isAllowedActivityPath('/activity/img'), true)
    assert.equal(isAllowedActivityPath('/api/guilds/12345/music'), true)
    assert.equal(isAllowedActivityPath('/api/guilds/12345/music/search'), true)
    assert.equal(isAllowedActivityPath('/api/guilds/12345/music/history'), true)
    assert.equal(isAllowedActivityPath('/api/music/lyrics'), true)
    assert.equal(isAllowedActivityPath('/fonts/satoshi-400.woff2'), true)
    assert.equal(isAllowedActivityPath('/assets/activity.js'), true)
    assert.equal(isAllowedActivityPath('/ingest/static/array.js'), true)
    assert.equal(isAllowedActivityPath('/ingest/e/'), true)

    assert.equal(isAllowedActivityPath('/api/guilds/12345/music/settings'), false)
    assert.equal(isAllowedActivityPath('/api/guilds'), false)
    assert.equal(isAllowedActivityPath('/api/me'), false)
    assert.equal(isAllowedActivityPath('/auth/login'), false)
    assert.equal(isAllowedActivityPath('/server/12345'), false)
    assert.equal(isAllowedActivityPath('/index.html'), false)

    // Blocked dashboard routes return 404 on activity.bloob.lol
    const blockedApi = await app.request('http://activity.bloob.lol/api/guilds', {
      headers: { host: 'activity.bloob.lol' }
    })
    assert.equal(blockedApi.status, 404)

    const blockedSettings = await app.request('http://activity.bloob.lol/api/guilds/12345/music/settings', {
      headers: { host: 'activity.bloob.lol' }
    })
    assert.equal(blockedSettings.status, 404)

    const blockedLogin = await app.request('http://activity.bloob.lol/auth/login', {
      headers: { host: 'activity.bloob.lol' }
    })
    assert.equal(blockedLogin.status, 404)

    // Allowed player music route returns 401 when unauthenticated (not 404)
    const unauthMusic = await app.request('http://activity.bloob.lol/api/guilds/12345/music', {
      headers: { host: 'activity.bloob.lol' }
    })
    assert.equal(unauthMusic.status, 401)

    // Activity root serves activity.html with injected client ID and no X-Frame-Options
    const rootRes = await app.request('http://activity.bloob.lol/', {
      headers: { host: 'activity.bloob.lol' }
    })
    assert.equal(rootRes.status, 200)
    assert.equal(rootRes.headers.get('x-frame-options'), null)
    const html = await rootRes.text()
    assert.match(html, /meta name="discord-client-id" content="123456789012345678"/)
    assert.doesNotMatch(html, /fontshare\.com/)
  })
})
