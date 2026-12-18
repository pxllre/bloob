<script setup lang="ts">
import { Common, DiscordSDK, Events, Orientation, patchUrlMappings, type EventPayloadData } from '@discord/embedded-app-sdk'
import { identify, track } from './posthog.ts'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { RouterView, useRouter } from 'vue-router'
import Player from '../components/Player.vue'
import { loadMe } from '../session.ts'

type Status = 'loading' | 'ready' | 'dashboard' | 'no_guild' | 'forbidden' | 'auth_error'

const DASHBOARD_URL = 'https://dash.bloob.lol'
// the bloob presence app always opens the dashboard; bloob's own opens the player unless /dashboard was run
const PRESENCE_APP_ID = '1576877882322583704'

const status = ref<Status>('loading')
const detail = ref('')
const guildId = ref<string | null>(null)
const channelId = ref<string | null>(null)
const channelName = ref<string | null>(null)
// Sealed bloob session token — kept strictly in memory, never localStorage.
const bearer = ref<string | null>(null)
const isPip = ref(false)
// picture-in-picture, Discord's grid tile, or a window too small for the full player: the mini player
const small = ref(false)
const measure = () => (small.value = window.innerWidth < 440 || window.innerHeight < 340)
const mini = computed(() => isPip.value || small.value)
// Discord's picture-in-picture on desktop and web can be clicked (setConfig use_interactive_pip): it keeps the buttons
const pipClicks = ref(false)
const pipButtons = computed(() => isPip.value && pipClicks.value)
const isPortrait = ref(false)
const previewMode = ref(false)
// who's signed in, shown at the top right
const me = ref<{ name: string; avatar: string } | null>(null)

let sdk: DiscordSDK | null = null
// Discord has finished signing this page in: its profile status and channel name work from then on
let signedIn = false
let onLayout: ((ev: EventPayloadData<Events.ACTIVITY_LAYOUT_MODE_UPDATE>) => void) | null = null
let onOrientation: ((ev: EventPayloadData<Events.ORIENTATION_UPDATE>) => void) | null = null
let restoreFetch: typeof fetch | null = null
const router = useRouter()

// whether /dashboard was just run here (its note, taken once)
async function wantsDashboard(): Promise<boolean> {
  if (!bearer.value || !guildId.value || previewMode.value) return false
  const mode = (await fetch(`/activity/mode?guild=${guildId.value}`, {
    headers: { Authorization: `Bearer ${bearer.value}` },
    signal: AbortSignal.timeout(8000)
  })
    .then((r) => r.json())
    .catch(() => null)) as { dashboard?: boolean } | null
  return !!mode?.dashboard
}

// /dashboard while the player is already open only brings it back into view, so look again then
async function recheck() {
  if (status.value === 'ready' && (await wantsDashboard())) openFullDashboard(bearer.value!, guildId.value!)
}

// the whole dashboard (from /dashboard or the presence app; outside a server, the server list): its requests carry the
// Activity's token, Discord's pictures come through the /cdn URL mapping (Developer Portal), and links to other sites
// open through Discord's "leaving Discord" prompt
function openFullDashboard(token: string, guild: string | null) {
  patchUrlMappings([{ prefix: '/cdn', target: 'cdn.discordapp.com' }], { patchSrcAttributes: true })
  const patched = window.fetch.bind(window)
  window.fetch = ((input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
    if (!url.startsWith('/')) return patched(input, init)
    const headers = new Headers(init?.headers ?? (input instanceof Request ? input.headers : undefined))
    headers.set('Authorization', `Bearer ${token}`)
    return patched(input, { ...init, headers })
  }) as typeof fetch
  loadMe() // the server list shows nothing until it knows who's signed in
  document.addEventListener('click', (ev) => {
    const a = (ev.target as Element | null)?.closest?.('a[href]') as HTMLAnchorElement | null
    if (!a || a.origin === location.origin) return
    ev.preventDefault()
    sdk?.commands.openExternalLink({ url: a.href }).catch(() => {})
  })
  router.push(guild ? `/server/${guild}` : '/')
  status.value = 'dashboard'
}

// a step that hangs (a dropped connection on a phone) ends in an error with a Try again button, not an endless spinner
function within<T>(p: Promise<T>, ms: number, what: string): Promise<T> {
  return Promise.race([p, new Promise<never>((_, no) => setTimeout(() => no(new Error(`${what} took too long. Try again.`)), ms))])
}

function base64Url(bytes: Uint8Array): string {
  let s = ''
  for (const b of bytes) s += String.fromCharCode(b)
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

async function createPkce(): Promise<{ verifier: string; challenge: string }> {
  const bytes = new Uint8Array(32)
  crypto.getRandomValues(bytes)
  const verifier = base64Url(bytes)
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier))
  return { verifier, challenge: base64Url(new Uint8Array(digest)) }
}

async function resolveClientId(): Promise<string> {
  // Discord serves an Activity from <app id>.discordsays.com: bloob's or the bloob presence app's
  const fromHost = /^(\d{17,20})\.discordsays\.com$/.exec(location.hostname)?.[1]
  if (fromHost) return fromHost
  const meta = document.querySelector<HTMLMetaElement>('meta[name="discord-client-id"]')?.content?.trim()
  if (meta) return meta
  const res = await fetch('/activity/config').catch(() => null)
  if (!res?.ok) return ''
  const body = (await res.json().catch(() => null)) as { clientId?: string } | null
  return body?.clientId?.trim() ?? ''
}

function openDashboard() {
  if (sdk) {
    sdk.commands.openExternalLink({ url: DASHBOARD_URL }).catch(() => window.open(DASHBOARD_URL, '_blank', 'noopener'))
  } else {
    window.open(DASHBOARD_URL, '_blank', 'noopener')
  }
}

function onDenied(reason: 'no_bot' | 'forbidden' | 'logged_out') {
  if (reason === 'no_bot') status.value = 'no_guild'
  else if (reason === 'forbidden') status.value = 'forbidden'
  else {
    bearer.value = null
    detail.value = 'Your session expired. Try signing in again.'
    status.value = 'auth_error'
  }
}

function installPreviewStub() {
  previewMode.value = true
  const cover =
    'data:image/svg+xml;utf8,' +
    encodeURIComponent(
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 240"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#5865f2"/><stop offset="1" stop-color="#9b5de5"/></linearGradient></defs><rect width="240" height="240" fill="url(#g)"/><circle cx="120" cy="120" r="46" fill="rgba(255,255,255,.16)"/><path d="M108 98l40 22-40 22z" fill="#fff"/></svg>'
    )
  const state = {
    channel: { id: '2000', name: 'music-lounge' },
    yourChannel: { id: '2000', name: 'music-lounge' },
    control: true as true | string,
    volume: 85,
    maxVolume: 150,
    autoplay: true,
    repeat: 'off' as 'off' | 'queue' | 'track',
    current: {
      title: 'Starlight',
      artist: 'bloob radio',
      duration: 214,
      position: 42,
      paused: false,
      artwork: cover,
      page: 'https://www.jiosaavn.com/song/preview',
      autoplay: false,
      requester: { id: '1', name: 'preview', avatar: null }
    },
    queue: [
      { title: 'Midnight City', artist: 'M83', duration: 243, artwork: cover, page: 'https://www.jiosaavn.com/song/2', autoplay: false, requester: { id: '1', name: 'preview', avatar: null } }
    ],
    queued: 1
  }
  const history = [
    { id: '1', title: 'Resonance', artist: 'HOME', duration: 212, artwork: cover, page: 'https://www.jiosaavn.com/song/3', requester: null, at: new Date(Date.now() - 4 * 60_000).toISOString() }
  ]
  const lyrics = {
    synced: [
      { at: 2, text: 'Welcome to bloob music inside Discord' },
      { at: 38, text: 'Synced lyrics glide along with the song' },
      { at: 44, text: 'Tap any line to jump right there' },
      { at: 52, text: 'Works on desktop, mobile, and picture-in-picture' }
    ],
    plain: null
  }
  const orig = window.fetch.bind(window)
  restoreFetch = orig
  window.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
    if (url.includes('/api/music/lyrics')) return new Response(JSON.stringify(lyrics), { headers: { 'content-type': 'application/json' } })
    if (url.includes('/music/history')) return new Response(JSON.stringify({ history }), { headers: { 'content-type': 'application/json' } })
    if (url.includes('/music/search')) {
      return new Response(
        JSON.stringify({
          suggestions: ['starlight', 'starboy'],
          results: [{ title: 'Starlight (Preview)', artist: 'bloob radio', duration: 214, artwork: cover, page: 'https://www.jiosaavn.com/song/4' }]
        }),
        { headers: { 'content-type': 'application/json' } }
      )
    }
    if (url.includes('/music')) {
      if (init?.method === 'POST') {
        const body = JSON.parse(String(init.body || '{}')) as { action?: string; position?: number; volume?: number; mode?: 'off' | 'queue' | 'track' }
        if (body.action === 'pause') state.current.paused = true
        else if (body.action === 'resume') state.current.paused = false
        else if (body.action === 'seek' && typeof body.position === 'number') state.current.position = body.position
        else if (body.action === 'volume' && typeof body.volume === 'number') state.volume = body.volume
        else if (body.action === 'repeat' && body.mode) state.repeat = body.mode
        return new Response(JSON.stringify({ ok: true }), { headers: { 'content-type': 'application/json' } })
      }
      return new Response(JSON.stringify(state), { headers: { 'content-type': 'application/json' } })
    }
    return orig(input, init)
  }) as typeof fetch

  guildId.value = '1000'
  channelId.value = '2000'
  channelName.value = 'music-lounge'
  me.value = { name: 'preview', avatar: '' }
  bearer.value = 'preview-token'
  status.value = 'ready'
}

// Discord's own sign-in, for the song on the person's profile and the voice channel's name
async function finishSignIn(discord: DiscordSDK, accessToken: string): Promise<boolean> {
  try {
    await within(discord.commands.authenticate({ access_token: accessToken }), 20_000, 'Signing in')
  } catch {
    return false
  }
  signedIn = true
  if (lastSong !== undefined) onSong(lastSong)
  if (discord.channelId) {
    discord.commands
      .getChannel({ channel_id: discord.channelId })
      .then((ch) => {
        if (ch?.name) channelName.value = ch.name
      })
      .catch(() => {})
  }
  return true
}

async function boot() {
  status.value = 'loading'
  detail.value = ''

  const params = new URLSearchParams(window.location.search)
  const inDiscord = params.has('frame_id')
  if (!inDiscord && params.get('preview') === '1') {
    installPreviewStub()
    return
  }
  // opened in a normal browser tab: only Discord can start the Activity (it adds frame_id), so use the dashboard's player
  if (!inDiscord) {
    location.replace(DASHBOARD_URL)
    return
  }

  const t0 = performance.now()
  const times: Record<string, number> = {}
  const mark = (step: string) => (times[step] = Math.round(performance.now() - t0))
  try {
    const clientId = await resolveClientId()
    if (!clientId) throw new Error('Activity client ID is not configured.')

    if (!sdk) {
      sdk = new DiscordSDK(clientId)
      await within(sdk.ready(), 20_000, 'Connecting to Discord').catch((err) => {
        sdk = null
        throw err
      })

      onLayout = ({ layout_mode }) => {
        isPip.value = layout_mode === Common.LayoutModeTypeObject.PIP || layout_mode === Common.LayoutModeTypeObject.GRID
        if (layout_mode === Common.LayoutModeTypeObject.FOCUSED) recheck()
        pipClicks.value = layout_mode === Common.LayoutModeTypeObject.PIP && sdk?.platform === 'desktop'
      }
      onOrientation = (ev) => {
        isPortrait.value =
          ev.screen_orientation === Common.OrientationTypeObject.PORTRAIT || ev.orientation === Orientation.PORTRAIT
      }
      sdk.subscribe(Events.ACTIVITY_LAYOUT_MODE_UPDATE, onLayout).catch(() => {})
      sdk.subscribe(Events.ORIENTATION_UPDATE, onOrientation).catch(() => {})
      sdk.commands.setConfig({ use_interactive_pip: true }).catch(() => {})
    }

    mark('ready')
    // fetched while Discord signs in, so /dashboard doesn't wait for it afterwards
    import('../pages/Server.vue').catch(() => {})
    const presence = clientId === PRESENCE_APP_ID
    if (!sdk.guildId && !presence) {
      status.value = 'no_guild'
      return
    }
    guildId.value = sdk.guildId
    channelId.value = sdk.channelId

    // Discord's code is single use: when the swap stalls or fails, ask Discord for a new one once
    type SignIn = { token?: string; access_token?: string; dashboard?: boolean; user?: { id: string; username: string; name: string | null; avatar: string | null } }
    let data: SignIn = {}
    for (let attempt = 0; attempt < 2 && !data.token; attempt++) {
      const { verifier, challenge } = await createPkce()
      // a minute: the first time, Discord asks the person for permission here
      const { code } = await within(
        sdk.commands.authorize({
          client_id: clientId,
          response_type: 'code',
          state: '',
          prompt: 'none',
          scope: ['identify', 'guilds', 'rpc.activities.write'],
          code_challenge: challenge,
          code_challenge_method: 'S256'
        }),
        60_000,
        "Discord's permission step"
      )

      mark('authorize')
      const res = await fetch('/activity/token', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ code, code_verifier: verifier, client_id: clientId, guild: sdk.guildId }),
        signal: AbortSignal.timeout(15_000)
      }).catch(() => null)
      mark('token')
      if (res?.ok) data = ((await res.json().catch(() => null)) ?? {}) as SignIn
    }
    if (!data.token || !data.access_token || !data.user) throw new Error('Could not complete Discord sign-in.')

    bearer.value = data.token
    const u = data.user
    const pic = u.avatar ? `https://cdn.discordapp.com/avatars/${u.id}/${u.avatar}.png?size=64` : `https://cdn.discordapp.com/embed/avatars/${Number((BigInt(u.id) >> 22n) % 6n)}.png`
    me.value = { name: u.name || u.username, avatar: `/activity/img?u=${encodeURIComponent(pic)}` }
    identify(u)

    // our own sign-in is enough to show everything; Discord's finishes behind it
    finishSignIn(sdk, data.access_token).then((ok) => {
      mark('signed_in')
      track('activity_boot', { ...times, platform: sdk?.platform, dashboard: presence || !!data.dashboard, signed_in_ok: ok })
    })
    if (presence || data.dashboard) openFullDashboard(data.token, sdk.guildId)
    else status.value = 'ready'
    mark('shown')
  } catch (err) {
    bearer.value = null
    detail.value = err instanceof Error ? err.message : 'Something went wrong while connecting to Discord.'
    status.value = 'auth_error'
  }
}

// the song on the person's Discord profile ("Listening to bloob"), changed only when the song, pause or position does
type Song = { title: string; artist: string; artwork: string | null; duration: number; position: number; paused: boolean }
let shownKey = ''
let shownStart = 0
let lastSong: Song | null | undefined // the latest one, shown once Discord has signed in
function onSong(song: Song | null) {
  lastSong = song
  if (!sdk || !signedIn || previewMode.value) return
  const key = song ? `${song.title}\n${song.artist}\n${song.paused}` : ''
  const start = song && !song.paused ? Date.now() - song.position * 1000 : 0
  if (key === shownKey && Math.abs(start - shownStart) < 3000) return
  shownKey = key
  shownStart = start
  const text = (t: string) => t.slice(0, 128)
  const base = song
    ? {
        details: text(song.title),
        state: text(song.artist || 'bloob music'),
        ...(start ? { timestamps: { start, ...(song.duration ? { end: start + song.duration * 1000 } : {}) } } : {})
      }
    : { details: 'Picking a song', state: 'bloob music' }
  const art = song?.artwork?.startsWith('https://') ? { assets: { large_image: song.artwork, large_text: text(song.title) } } : {}
  const tries = [{ type: 2, ...base, ...art }, { type: 2, ...base }, { type: 0, ...base }]
  const set = (i: number): unknown =>
    tries[i] && sdk!.commands.setActivity({ activity: tries[i] }).catch(() => set(i + 1))
  set(0)
}

onMounted(() => {
  measure()
  window.addEventListener('resize', measure)
  document.addEventListener('visibilitychange', recheck)
  boot()
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', measure)
  document.removeEventListener('visibilitychange', recheck)
  if (sdk && onLayout) sdk.unsubscribe(Events.ACTIVITY_LAYOUT_MODE_UPDATE, onLayout).catch(() => {})
  if (sdk && onOrientation) sdk.unsubscribe(Events.ORIENTATION_UPDATE, onOrientation).catch(() => {})
  if (restoreFetch) window.fetch = restoreFetch
})
</script>

<template>
  <RouterView v-if="status === 'dashboard'" />
  <div v-else class="actroot" :class="{ pip: mini, portrait: isPortrait }">
    <div v-if="previewMode && !isPip" class="actpreviewbar">
      <span>Preview</span>
      <button type="button" :class="{ on: status === 'ready' && !isPip && !isPortrait }" @click="status = 'ready'; isPip = false; isPortrait = false">Focused</button>
      <button type="button" :class="{ on: status === 'ready' && isPortrait }" @click="status = 'ready'; isPip = false; isPortrait = true">Portrait</button>
      <button type="button" :class="{ on: isPip }" @click="status = 'ready'; isPip = true; pipClicks = true">PIP</button>
      <button type="button" :class="{ on: status === 'no_guild' }" @click="status = 'no_guild'">No server</button>
      <button type="button" :class="{ on: status === 'forbidden' }" @click="status = 'forbidden'">Restricted</button>
      <button type="button" :class="{ on: status === 'auth_error' }" @click="status = 'auth_error'; detail = 'Could not sign in.'">Auth error</button>
    </div>

    <template v-if="status === 'ready' && guildId">
      <button v-if="previewMode && isPip" type="button" class="pill sm" style="position: fixed; top: 8px; right: 8px; z-index: 10" @click="isPip = false">Exit PIP</button>
      <div :class="{ actwrap: !mini }">
        <header v-if="!mini" class="acthead">
          <span class="actbrand"><img src="/logo.png" alt="" />bloob</span>
          <span v-if="me" class="actme"><img v-if="me.avatar" :src="me.avatar" alt="" /><span>{{ me.name }}</span></span>
        </header>
        <Player :guild="{ id: guildId }" embedded :channel="channelId" :channel-name="channelName" :token="bearer" :pip="mini" :pip-buttons="pipButtons" @denied="onDenied" @song="onSong" />
      </div>
    </template>

    <div v-else-if="status === 'loading'" class="actstate">
      <div class="actcard">
        <img src="/logo.png" alt="" />
        <h1>Connecting to bloob…</h1>
      </div>
    </div>

    <div v-else-if="status === 'no_guild'" class="actstate">
      <div class="actcard">
        <img src="/logo.png" alt="" />
        <h1>bloob isn't in this server</h1>
        <p>Open bloob's music Activity from a voice channel in a server that has bloob.</p>
        <div class="actactions">
          <button type="button" class="pill" @click="openDashboard">Open bloob's dashboard instead</button>
        </div>
      </div>
    </div>

    <div v-else-if="status === 'forbidden'" class="actstate">
      <div class="actcard">
        <img src="/logo.png" alt="" />
        <h1>The player isn't open to you</h1>
        <p>This server's managers chose who can use bloob's music player.</p>
      </div>
    </div>

    <div v-else class="actstate">
      <div class="actcard">
        <img src="/logo.png" alt="" />
        <h1>Couldn't sign you in</h1>
        <p>{{ detail || 'Discord sign-in did not finish. Try again or use the web dashboard.' }}</p>
        <div class="actactions">
          <button type="button" class="pill" @click="boot">Try again</button>
          <button type="button" class="pill ghost" @click="openDashboard">Open bloob's dashboard instead</button>
        </div>
      </div>
    </div>
  </div>
</template>
