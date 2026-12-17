<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { setTint, tintOf } from '../accent.ts'
import { keep, peek } from '../cache.ts'
import { toast } from '../toast.ts'
import Tabs from './Tabs.vue'

type Person = { id: string; name: string; avatar: string | null }
type Song = { title: string; artist: string; duration: number; artwork: string | null; link?: string | null; page: string | null; source?: string | null }
type Track = Song & { autoplay: boolean; requester: Person | null }
type Voice = { id: string; name: string }
type State = {
  channel: Voice | null
  yourChannel: Voice | null
  control: true | string | null
  dj: boolean // may play over the current song and clear the queue
  volume: number
  maxVolume: number
  autoplay: boolean
  repeat: 'off' | 'track' | 'queue'
  current: (Track & { position: number; paused: boolean }) | null
  queue: Track[]
  queued: number
  loading?: boolean
  suggestions?: Track[] // the next autoplay songs, while nothing is queued
}
type Played = Song & { id: string; requester: Person | null; at: string }
type Lyrics = { synced: { at: number; text: string }[] | null; plain: string | null }

const props = defineProps<{
  guild: { id: string; name?: string }
  embedded?: boolean
  channel?: string | null
  channelName?: string | null
  token?: string | null
  pip?: boolean
  pipButtons?: boolean // Discord's interactive picture-in-picture (desktop and web): the mini player with buttons
}>()
const emit = defineEmits<{
  denied: [reason: 'no_bot' | 'forbidden' | 'logged_out']
  song: [song: { title: string; artist: string; artwork: string | null; duration: number; position: number; paused: boolean } | null]
}>()
const base = computed(() => `/api/guilds/${props.guild.id}/music`)
// in the Activity: the player of the voice channel it's open in (several bots may play in one server)
const here = computed(() => (props.channel ? `?channel=${props.channel}` : ''))

// Resolve fetch on every call (never bind a copy) so Discord's patchUrlMappings intercepts it.
function apiFetch(input: string, init?: RequestInit) {
  const headers = new Headers(init?.headers)
  if (props.token) headers.set('authorization', `Bearer ${props.token}`)
  return fetch(input, { ...init, headers })
}

// In the Discord Activity, external CDNs are blocked by Discord's proxy, so images go through /activity/img.
const imgUrl = (url: string | null | undefined) => {
  if (!url) return ''
  if (!props.embedded || url.startsWith('/') || url.startsWith('data:')) return url
  return `/activity/img?u=${encodeURIComponent(url)}`
}

// -- the player, asked every few seconds while the page is open --------------------------------
const state = ref<State | null>(null)
const offline = ref(false)
const fetchedAt = ref(0)
const now = ref(Date.now())
let poll = 0
let tick = 0

async function load() {
  const res = await apiFetch(base.value + here.value).catch(() => null)
  if (res?.ok) {
    state.value = await res.json()
    fetchedAt.value = Date.now()
    offline.value = false
    const c = state.value?.current
    emit('song', c ? { title: c.title, artist: c.artist, artwork: c.artwork, duration: c.duration, position: c.position, paused: c.paused } : null)
    return
  }
  if (props.embedded && res) {
    if (res.status === 401) {
      emit('denied', 'logged_out')
      return
    }
    if (res.status === 403) {
      emit('denied', 'forbidden')
      return
    }
    if (res.status === 404) {
      emit('denied', 'no_bot')
      return
    }
  }
  offline.value = true
}
function visible() {
  if (document.visibilityState === 'visible') load()
}
onMounted(() => {
  load()
  loadHistory()
  let polls = 0
  poll = window.setInterval(() => {
    if (document.visibilityState !== 'visible') return
    load()
    if (++polls % 10 === 0) loadHistory() // who's in the voice channel changes the history
  }, 3000)
  tick = window.setInterval(() => (now.value = Date.now()), 250)
  document.addEventListener('visibilitychange', visible)
})
onBeforeUnmount(() => {
  clearInterval(poll)
  clearInterval(tick)
  document.removeEventListener('visibilitychange', visible)
})

const cur = computed(() => state.value?.current ?? null)
const can = computed(() => state.value?.control === true)
const blocked = computed(() => (typeof state.value?.control === 'string' ? state.value.control : null))
const dj = computed(() => !cur.value || state.value?.dj === true)
// the song keeps moving between polls
const position = computed(() => {
  const c = cur.value
  if (!c) return 0
  const run = c.paused ? 0 : (now.value - fetchedAt.value) / 1000
  return Math.min(c.position + run, c.duration || Infinity)
})
const scrub = ref<number | null>(null)
const shown = computed(() => scrub.value ?? position.value)

// what each button changes on screen right away, before bloob answers
function guess(action: string, extra: Record<string, unknown>) {
  const s = state.value
  const c = s?.current
  if (!s) return
  if (c && (action === 'pause' || action === 'resume')) {
    c.position = position.value
    fetchedAt.value = Date.now()
    c.paused = action === 'pause'
  } else if (c && action === 'seek') {
    c.position = Number(extra.position) || 0
    fetchedAt.value = Date.now()
  } else if (action === 'repeat') s.repeat = extra.mode as State['repeat']
  else if (action === 'remove') {
    s.queue.splice(Number(extra.index) - 1, 1)
    s.queued = Math.max(0, s.queued - 1)
  } else if (action === 'clear') {
    s.queue = []
    s.queued = 0
  } else if (action === 'play' && !extra.now && extra.track) {
    s.queue.push({ ...(extra.track as Song), autoplay: false, requester: null })
    s.queued += 1
  }
}

async function act(action: string, extra: Record<string, unknown> = {}) {
  guess(action, extra)
  const res = await apiFetch(base.value, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ action, ...extra }) }).catch(() => null)
  const body = res ? await res.json().catch(() => ({})) : {}
  if (!res?.ok) {
    const said = body.error && !['offline', 'not_found', 'bad_request', 'forbidden', 'logged_out'].includes(body.error)
    toast.error(said ? body.error : "Couldn't reach bloob", said ? undefined : 'Try again in a moment.')
    await load()
    return false
  }
  await load()
  return true
}

const chan = (name: string) => name.replace(/^[^\p{L}\p{N}]+/u, '') || name
const time = (s: number) => {
  s = Math.max(0, Math.floor(s))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}
function seekTo(e: Event) {
  const v = Number((e.target as HTMLInputElement).value)
  scrub.value = null
  act('seek', { position: v })
}
const REPEAT_NEXT = { off: 'queue', queue: 'track', track: 'off' } as const
const REPEAT_LABEL = { off: 'Repeat is off', queue: 'Repeating the queue', track: 'Repeating this song' }

// volume: saved when let go
const volume = ref(100)
watch(
  () => state.value?.volume,
  (v) => {
    if (v !== undefined && !draggingVolume.value) volume.value = v
  }
)
const draggingVolume = ref(false)
function setVolume() {
  draggingVolume.value = false
  act('volume', { volume: volume.value })
}

// -- search -----------------------------------------------------------------------------------
const q = ref('')
const results = ref<Song[]>([])
const searching = ref(false)
const suggestions = ref<string[]>([])
const searchOpen = ref(false)
const adding = ref<string | null>(null)
const searchInput = ref<HTMLInputElement>()
let searchTimer = 0
let searchRun = 0
const isLink = computed(() => /^https?:\/\//i.test(q.value.trim()))
watch(q, () => {
  clearTimeout(searchTimer)
  const text = q.value.trim()
  if (!text || isLink.value) {
    results.value = []
    suggestions.value = []
    searching.value = false
    return
  }
  searching.value = true
  searchTimer = window.setTimeout(async () => {
    const run = ++searchRun
    const res = await apiFetch(`${base.value}/search?q=${encodeURIComponent(text)}`).catch(() => null)
    if (run !== searchRun) return
    const body = res?.ok ? ((await res.json()) as { results: Song[]; suggestions: string[] }) : null
    results.value = body?.results ?? []
    suggestions.value = body?.suggestions ?? []
    searching.value = false
  }, 250)
})
// ▶ plays a song right away, the queue icon adds it to the end
type Mode = 'now' | 'queue'
async function play(song: Song | null, mode: Mode = 'queue') {
  adding.value = song ? `${song.page}${mode}` : 'query'
  const ok = await act('play', { ...(song ? { track: song } : { query: q.value.trim() }), now: mode === 'now' })
  adding.value = null
  if (ok) {
    toast.success(mode === 'now' ? 'Playing now' : 'Added to the queue', song ? `${song.title}${song.artist ? ` · ${song.artist}` : ''}` : q.value.trim())
    if (mode === 'now') closeSearch()
    else if (song) {
      added.value = `${song.page}`
      setTimeout(() => added.value === `${song.page}` && (added.value = null), 1600)
    }
  }
}
const added = ref<string | null>(null) // the row whose queue button shows a tick for a moment
// the search opens as a pop-up over the page; / opens it, Escape closes it
async function openSearch() {
  searchOpen.value = true
  await nextTick()
  searchInput.value?.focus()
}
function closeSearch() {
  searchOpen.value = false
  q.value = ''
}
function pickSuggestion(text: string) {
  q.value = text
  searchInput.value?.focus()
}
function onKey(e: KeyboardEvent) {
  if (props.pip) return
  const typing = e.target instanceof HTMLElement && /INPUT|TEXTAREA|SELECT/.test(e.target.tagName)
  if (e.key === 'Escape' && searchOpen.value) closeSearch()
  else if (e.key === '/' && !typing && !searchOpen.value) {
    e.preventDefault()
    openSearch()
  }
}
onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
const bolded = (text: string) => {
  const typed = q.value.trim().toLowerCase()
  return text.toLowerCase().startsWith(typed) ? [text.slice(0, typed.length), text.slice(typed.length)] : ['', text]
}

// -- up next and history ------------------------------------------------------------------------
// the page under the player: Home (search, up next, recently played) or Lyrics
type View = 'home' | 'lyrics'
const view = ref<View>('home')
const VIEWS = [
  { key: 'home' as const, label: 'Home' },
  { key: 'lyrics' as const, label: 'Lyrics' }
]
const history = ref<Played[] | null>(null)
async function loadHistory() {
  const url = `${base.value}/history${here.value}`
  if (!props.embedded) history.value = peek<{ history: Played[] }>(url)?.history ?? history.value
  const res = await apiFetch(url).catch(() => null)
  if (res?.ok) {
    const data = (await res.json()) as { history: Played[] }
    history.value = props.embedded ? data.history : keep(url, data).history
  }
}
// a new song started: the one before it is in the history now
watch(
  () => cur.value?.title,
  () => setTimeout(loadHistory, 1500)
)
// a stable key per queued song (the same song twice gets #2), so rows animate instead of re-drawing
const qkeys = computed(() => {
  const seen = new Map<string, number>()
  return (state.value?.queue ?? []).map((t) => {
    const id = t.page || `${t.title}\n${t.artist}`
    const n = seen.get(id) ?? 0
    seen.set(id, n + 1)
    return `${id}#${n}`
  })
})
const ago = (at: string) => {
  const m = Math.round((Date.now() - new Date(at).getTime()) / 60000)
  if (m < 1) return 'now'
  if (m < 60) return `${m}m ago`
  if (m < 1440) return `${Math.round(m / 60)}h ago`
  return `${Math.round(m / 1440)}d ago`
}

// -- lyrics, synced like Apple Music ------------------------------------------------------------------
const lyrics = ref<Lyrics | null>(null)
const lyricsFor = ref('')
const lyricsBox = ref<HTMLElement>()
watch(
  cur,
  async (c) => {
    const key = c ? `${c.title}\n${c.artist}` : ''
    if (key === lyricsFor.value) return
    lyricsFor.value = key
    lyrics.value = null
    if (!c) return
    const params = new URLSearchParams({ title: c.title, artist: c.artist, duration: String(Math.round(c.duration)) })
    const res = await apiFetch(`/api/music/lyrics?${params}`).catch(() => null)
    if (lyricsFor.value === key) lyrics.value = res?.ok ? await res.json() : { synced: null, plain: null }
  },
  { immediate: true }
)
const line = computed(() => {
  const lines = lyrics.value?.synced
  if (!lines) return -1
  const at = shown.value + 0.3
  let i = -1
  for (let n = 0; n < lines.length && lines[n].at <= at; n++) i = n
  return i
})
// the lines glide up together, the sung line is bright and the rest dimmer the further they are; they don't scroll
const intro = computed(() => (lyrics.value?.synced?.[0]?.at ?? 0) > 4) // dots while the song starts
const shift = ref(0)
async function follow() {
  await nextTick()
  const box = lyricsBox.value
  const el = box?.querySelector<HTMLElement>(`[data-l="${line.value}"]`) ?? box?.querySelector<HTMLElement>('[data-l]')
  if (box && el) shift.value = box.clientHeight * 0.3 - el.offsetTop
}
watch([line, view, lyrics], follow)
onMounted(() => window.addEventListener('resize', follow))
onBeforeUnmount(() => window.removeEventListener('resize', follow))
// the mini player (picture-in-picture, a small tile) can't be clicked, so it shows the sung line
const lyricNow = computed(() => {
  const l = lyrics.value?.synced?.[line.value]
  return cur.value && l ? l.text || '♪' : ''
})
const lineStyle = (i: number) => ({ '--d': Math.min(Math.abs(i - line.value), 4) })
const art = (s: { artwork: string | null }) => imgUrl(s.artwork)
const coverBg = computed(() => (cur.value?.artwork ? `url(${imgUrl(cur.value.artwork)})` : ''))

// the whole page takes the song's colours while the Player is open: its glow and a soft blurred cover behind it
watch(
  () => cur.value?.artwork ?? null,
  async (url) => {
    const rgb = url ? await tintOf(imgUrl(url)) : null
    if (url === (cur.value?.artwork ?? null)) setTint('song', rgb)
  },
  { immediate: true }
)
onBeforeUnmount(() => setTint('song', null))
</script>

<template>
  <!-- Picture-in-picture mini player (Discord Activity floating tile) -->
  <div v-if="embedded && pip" class="mupip" :class="{ haslyric: lyricNow && !pipButtons, ctl: pipButtons }">
    <div v-if="coverBg" class="mulyricsbg" aria-hidden="true">
      <span :style="{ backgroundImage: coverBg }" /><span :style="{ backgroundImage: coverBg }" />
    </div>
    <div class="mupiphead">
      <div class="mupipcover">
        <img v-if="cur?.artwork" :src="art(cur)" alt="" />
        <svg v-else viewBox="0 0 24 24" aria-hidden="true"><path d="M20 3v14a4 4 0 1 1-2-3.46V6H9v11a4 4 0 1 1-2-3.46V3h13Z" /></svg>
      </div>
      <div class="mupipmeta">
        <b>{{ cur ? cur.title : state?.loading ? 'Loading…' : 'Nothing is playing' }}</b>
        <small>{{ cur ? cur.artist : channelName ? `#${channelName}` : 'bloob music' }}</small>
      </div>
    </div>
    <div v-if="pipButtons && state" class="mupipctl">
      <button type="button" class="muplay" :disabled="!can || !cur" :aria-label="cur?.paused ? 'Play' : 'Pause'" @click="act(cur?.paused ? 'resume' : 'pause')">
        <svg v-if="!cur || cur.paused" viewBox="0 0 24 24"><path d="M19.38 12.83 7.2 20.95A1 1 0 0 1 5.66 20.12V3.88a1 1 0 0 1 1.55-.83l12.18 8.12a1 1 0 0 1 0 1.66Z" /></svg>
        <svg v-else viewBox="0 0 24 24"><path d="M6 4.5A1.5 1.5 0 0 1 7.5 3h1A1.5 1.5 0 0 1 10 4.5v15A1.5 1.5 0 0 1 8.5 21h-1A1.5 1.5 0 0 1 6 19.5v-15Zm8 0A1.5 1.5 0 0 1 15.5 3h1A1.5 1.5 0 0 1 18 4.5v15a1.5 1.5 0 0 1-1.5 1.5h-1a1.5 1.5 0 0 1-1.5-1.5v-15Z" /></svg>
      </button>
      <button type="button" class="muic" :disabled="!can || !cur" aria-label="Skip" title="Skip" @click="act('skip')">
        <svg viewBox="0 0 24 24"><path d="M16 12.67 5.97 19.2a.5.5 0 0 1-.77-.42V5.22a.5.5 0 0 1 .77-.42L16 11.33V5a1 1 0 1 1 2 0v14a1 1 0 1 1-2 0v-6.33Z" /></svg>
      </button>
    </div>
    <Transition v-else name="mupipline" mode="out-in">
      <p v-if="lyricNow" :key="line" class="mupiplyric">{{ lyricNow }}</p>
    </Transition>
    <div v-if="cur?.duration" class="mupipbar" aria-hidden="true">
      <i :style="{ width: `${Math.min(100, (shown / cur.duration) * 100)}%` }" />
    </div>
  </div>

  <div v-else class="mu" :class="{ embedded }">
    <Transition v-if="embedded" name="mufade">
      <div v-if="coverBg" :key="cur!.artwork!" class="actbg" aria-hidden="true">
        <span :style="{ backgroundImage: coverBg }" /><span :style="{ backgroundImage: coverBg }" />
      </div>
    </Transition>

    <p v-if="offline && !state" class="err">bloob isn't answering right now. The page tries again every few seconds.</p>

    <button type="button" class="musearchbar mutrigger" @click="openSearch">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18.03 16.62 22.3 20.9l-1.41 1.41-4.28-4.28a9 9 0 1 1 1.41-1.41ZM11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14Z" /></svg>
      <span>Search songs or paste a link</span>
    </button>

    <Teleport to="body">
      <Transition v-if="!embedded" name="mufade">
        <div v-if="coverBg" :key="cur!.artwork!" class="mupagebg" aria-hidden="true">
          <span :style="{ backgroundImage: coverBg }" /><span :style="{ backgroundImage: coverBg }" />
        </div>
      </Transition>
      <Transition name="mumodal">
        <div v-if="searchOpen" class="mumodal" @pointerdown.self="closeSearch">
          <div class="mumodalbox" role="dialog" aria-label="Search songs">
            <form class="musearchbar" @submit.prevent="q.trim() && play(null)">
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18.03 16.62 22.3 20.9l-1.41 1.41-4.28-4.28a9 9 0 1 1 1.41-1.41ZM11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14Z" /></svg>
              <input ref="searchInput" v-model="q" placeholder="Search songs or paste a link" aria-label="Search songs" />
              <button v-if="q.trim()" type="submit" class="pill sm" :disabled="adding === 'query'">{{ adding === 'query' ? 'Adding…' : isLink ? 'Play link' : 'Add' }}</button>
            </form>
            <div class="mumodalbody">
              <p v-if="!q.trim()" class="m mupad">Type a song or an artist, or paste a Spotify, YouTube, Apple Music or SoundCloud link.</p>
              <p v-else-if="isLink" class="m mupad">Press Play link to play it.</p>
              <template v-else>
                <button v-for="sug in suggestions" :key="sug" type="button" class="musug" @click="pickSuggestion(sug)">
                  <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18.03 16.62 22.3 20.9l-1.41 1.41-4.28-4.28a9 9 0 1 1 1.41-1.41ZM11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14Z" /></svg>
                  <span><b>{{ bolded(sug)[0] }}</b>{{ bolded(sug)[1] }}</span>
                </button>
                <p v-if="results.length || searching" class="musec">Songs</p>
                <template v-if="searching && !results.length">
                  <div v-for="n in 4" :key="n" class="murow"><span class="muart sk" /><span class="sk sk-line" style="width: 180px" /></div>
                </template>
                <p v-else-if="!results.length && !suggestions.length" class="m mupad">No songs found. Press Add to search everywhere.</p>
                <div v-for="r in results" :key="r.page!" class="murow">
                  <img v-if="r.artwork" :src="art(r)" alt="" class="muart" />
                  <span v-else class="muart" />
                  <span class="mutext"><b>{{ r.title }}</b><small>{{ r.artist }}</small></span>
                  <span class="mudur">{{ time(r.duration) }}</span>
                  <button v-if="dj" type="button" class="muicbtn" :disabled="adding === `${r.page}now`" title="Play now" aria-label="Play now" @click="play(r, 'now')"><svg viewBox="0 0 24 24"><path d="M19.38 12.83 7.2 20.95A1 1 0 0 1 5.66 20.12V3.88a1 1 0 0 1 1.55-.83l12.18 8.12a1 1 0 0 1 0 1.66Z" /></svg></button>
                  <button type="button" class="muicbtn" :class="{ done: added === r.page }" :disabled="adding === `${r.page}queue`" title="Add to the queue" aria-label="Add to the queue" @click="play(r, 'queue')">
                    <Transition name="muswap" mode="out-in">
                      <svg v-if="added === r.page" key="done" viewBox="0 0 24 24"><path d="m10 15.17 9.19-9.19 1.42 1.42L10 18 3.64 11.64l1.41-1.41L10 15.17Z" /></svg>
                      <svg v-else key="add" viewBox="0 0 24 24"><path d="M2 18h10v2H2v-2Zm0-7h20v2H2v-2Zm0-7h20v2H2V4Zm16 14v-3h2v3h3v2h-3v3h-2v-3h-3v-2h3Z" /></svg>
                    </Transition>
                  </button>
                </div>
              </template>
            </div>
          </div>
        </div>
      </Transition>
    </Teleport>

    <!-- now playing -->
    <section v-if="state" class="muplayer" :class="{ empty: !cur }">
      <div v-if="coverBg" class="mulyricsbg" aria-hidden="true">
        <span :style="{ backgroundImage: coverBg }" /><span :style="{ backgroundImage: coverBg }" />
      </div>
      <div class="munow">
        <div class="mucover">
          <img v-if="cur?.artwork" :src="art(cur)" alt="" />
          <svg v-else viewBox="0 0 24 24" aria-hidden="true"><path d="M20 3v14a4 4 0 1 1-2-3.46V6H9v11a4 4 0 1 1-2-3.46V3h13Z" /></svg>
        </div>
        <div class="mumeta">
          <template v-if="cur">
            <h2>{{ cur.title }}</h2>
            <p class="muartist">{{ cur.artist }}</p>
            <p class="muby">
              <template v-if="cur.requester"><img v-if="cur.requester.avatar" :src="imgUrl(cur.requester.avatar)" alt="" />Added by {{ cur.requester.name }}</template>
              <template v-else-if="cur.autoplay">Autoplay</template>
            </p>
          </template>
          <template v-else>
            <h2>{{ state.loading ? 'Loading…' : 'Nothing is playing' }}</h2>
            <p class="muartist">{{ embedded ? 'Press play or search a song.' : state.yourChannel ? `Search for a song to play it in ${chan(state.yourChannel.name)}.` : 'Join a voice channel, then search for a song.' }}</p>
          </template>

          <div class="muprogress" :class="{ off: !cur || !can }">
            <input
              type="range"
              min="0"
              :max="Math.max(cur?.duration ?? 0, 1)"
              step="1"
              :value="shown"
              :disabled="!cur || !can"
              :style="{ '--p': `${cur?.duration ? (shown / cur.duration) * 100 : 0}%` }"
              aria-label="Seek"
              @input="scrub = Number(($event.target as HTMLInputElement).value)"
              @change="seekTo"
            />
            <div class="mutimes"><span>{{ time(shown) }}</span><span>{{ cur?.duration ? `-${time(cur.duration - shown)}` : '0:00' }}</span></div>
          </div>

          <div class="mucontrols">
            <button type="button" class="muic" :disabled="!can || !state.queued" aria-label="Shuffle the queue" title="Shuffle the queue" @click="act('shuffle').then((ok) => ok && toast.success('Shuffled', 'The queue is in a new order.'))">
              <svg viewBox="0 0 24 24"><path d="M18 17.88V16l5 3-5 3v-2.09a8 8 0 0 1-6.86-4.65l-.14-.29-.14.29A8 8 0 0 1 4 19.91H2v-2h2a6 6 0 0 0 5.21-3.03L9.88 13.5 9.2 12.12A6 6 0 0 0 4 9.09H2v-2h2a8 8 0 0 1 6.86 4.65l.14.29.14-.29A8 8 0 0 1 18 7.09V5l5 3-5 3V9.09a6 6 0 0 0-5.21 3.03l-.67 1.38.67 1.38A6 6 0 0 0 18 17.88Z" /></svg>
            </button>
            <button type="button" class="muic" :disabled="!can || !cur" aria-label="Previous" title="Previous" @click="act('back')">
              <svg viewBox="0 0 24 24"><path d="M8 11.33 18.03 4.8a.5.5 0 0 1 .77.42v13.56a.5.5 0 0 1-.77.42L8 12.67V19a1 1 0 1 1-2 0V5a1 1 0 1 1 2 0v6.33Z" /></svg>
            </button>
            <button type="button" class="muplay" :disabled="!can || !cur" :aria-label="cur?.paused ? 'Play' : 'Pause'" @click="act(cur?.paused ? 'resume' : 'pause')">
              <svg v-if="!cur || cur.paused" viewBox="0 0 24 24"><path d="M19.38 12.83 7.2 20.95A1 1 0 0 1 5.66 20.12V3.88a1 1 0 0 1 1.55-.83l12.18 8.12a1 1 0 0 1 0 1.66Z" /></svg>
              <svg v-else viewBox="0 0 24 24"><path d="M6 4.5A1.5 1.5 0 0 1 7.5 3h1A1.5 1.5 0 0 1 10 4.5v15A1.5 1.5 0 0 1 8.5 21h-1A1.5 1.5 0 0 1 6 19.5v-15Zm8 0A1.5 1.5 0 0 1 15.5 3h1A1.5 1.5 0 0 1 18 4.5v15a1.5 1.5 0 0 1-1.5 1.5h-1a1.5 1.5 0 0 1-1.5-1.5v-15Z" /></svg>
            </button>
            <button type="button" class="muic" :disabled="!can || !cur" aria-label="Skip" title="Skip" @click="act('skip')">
              <svg viewBox="0 0 24 24"><path d="M16 12.67 5.97 19.2a.5.5 0 0 1-.77-.42V5.22a.5.5 0 0 1 .77-.42L16 11.33V5a1 1 0 1 1 2 0v14a1 1 0 1 1-2 0v-6.33Z" /></svg>
            </button>
            <button type="button" class="muic" :class="{ on: state.repeat !== 'off' }" :disabled="!can" :aria-label="REPEAT_LABEL[state.repeat]" :title="REPEAT_LABEL[state.repeat]" @click="act('repeat', { mode: REPEAT_NEXT[state.repeat] })">
              <svg viewBox="0 0 24 24"><path d="M8 20v1.93a.5.5 0 0 1-.82.38l-4.12-3.43A.5.5 0 0 1 3.38 18H18a2 2 0 0 0 2-2V8h2v8a4 4 0 0 1-4 4H8Zm8-16V2.07a.5.5 0 0 1 .82-.38l4.12 3.43a.5.5 0 0 1-.32.88H6a2 2 0 0 0-2 2v8H2V8a4 4 0 0 1 4-4h10Z" /></svg>
              <i v-if="state.repeat === 'track'">1</i>
            </button>
          </div>

          <div class="mubottom">
            <p v-if="state.channel" class="m muwhere">Playing in {{ chan(state.channel.name) }}<button type="button" class="linkbtn" :disabled="!can" @click="act('leave').then((ok) => ok && toast.success('Left', 'bloob left the voice channel.'))">Leave</button></p>
            <span v-else />
            <div class="muvolume" :class="{ off: !can }">
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8.89 16H5a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1h3.89l5.3-4.34a.5.5 0 0 1 .81.39v15.9a.5.5 0 0 1-.81.39L8.89 16Zm9.97.92-1.42-1.42A4.98 4.98 0 0 0 19 12a5 5 0 0 0-2-4l1.43-1.43A6.98 6.98 0 0 1 21 12a6.98 6.98 0 0 1-2.14 4.92Z" /></svg>
              <input
                v-model.number="volume"
                type="range"
                min="0"
                :max="state.maxVolume"
                step="5"
                :disabled="!can"
                :style="{ '--p': `${(volume / state.maxVolume) * 100}%` }"
                aria-label="Volume"
                @pointerdown="draggingVolume = true"
                @change="setVolume"
              />
              <span>{{ volume }}%</span>
            </div>
          </div>
          <p v-if="blocked" class="m munote">{{ blocked }}.</p>
        </div>
      </div>

    </section>
    <section v-else-if="!offline" class="muplayer"><div class="munow"><span class="mucover sk" /><div class="mumeta"><span class="sk" style="width: 240px; height: 30px" /><span class="sk sk-line" style="width: 140px; margin-top: 12px" /></div></div></section>


    <template v-if="state">
      <div class="actbar mutabs"><Tabs v-model="view" :options="VIEWS" /></div>
      <template v-if="view === 'home'">
      <div class="mulist">
        <div class="muhead">
          <h3>Up next<span v-if="state.queued" class="m"> · {{ state.queued }}</span></h3>
          <button v-if="state.queued && dj" type="button" class="pill sm ghost" @click="act('clear')">Clear</button>
        </div>
        <p v-if="!state.queue.length" class="m mupad">{{ state.autoplay && cur && !state.suggestions?.length ? 'Nothing queued. Autoplay picks the next song.' : 'Nothing queued.' }}</p>
        <TransitionGroup name="muq">
        <div v-for="(t, i) in state.queue" :key="qkeys[i]" v-memo="[i, can, dj, t.title, t.artist, t.artwork, t.duration, t.requester?.name]" class="murow">
          <span class="muidx">{{ i + 1 }}</span>
          <img v-if="t.artwork" :src="art(t)" alt="" class="muart" />
          <span v-else class="muart" />
          <span class="mutext"><b>{{ t.title }}</b><small>{{ t.artist }}<template v-if="t.requester"> · {{ t.requester.name }}</template></small></span>
          <span class="mudur">{{ t.duration ? time(t.duration) : '' }}</span>
          <button v-if="dj" type="button" class="muicbtn" title="Play now" aria-label="Play now" @click="act('skipto', { index: i + 1 })"><svg viewBox="0 0 24 24"><path d="M19.38 12.83 7.2 20.95A1 1 0 0 1 5.66 20.12V3.88a1 1 0 0 1 1.55-.83l12.18 8.12a1 1 0 0 1 0 1.66Z" /></svg></button>
          <button type="button" class="mux" :disabled="!can" aria-label="Remove from the queue" @click="act('remove', { index: i + 1 })">×</button>
        </div>
        </TransitionGroup>
        <p v-if="state.queued > state.queue.length" class="m mupad">And {{ state.queued - state.queue.length }} more.</p>
      </div>

      <div v-if="state.suggestions?.length" class="mulist">
        <div class="muhead"><h3>Autoplay</h3></div>
        <div v-for="t in state.suggestions" :key="t.page ?? t.title" v-memo="[t.page, dj, adding === `${t.page}now`, adding === `${t.page}queue`]" class="murow">
          <img v-if="t.artwork" :src="art(t)" alt="" class="muart" />
          <span v-else class="muart" />
          <span class="mutext"><b>{{ t.title }}</b><small>{{ t.artist }}</small></span>
          <span class="mudur">{{ t.duration ? time(t.duration) : '' }}</span>
          <template v-if="t.page">
            <button v-if="dj" type="button" class="muicbtn" :disabled="adding === `${t.page}now`" title="Play now" aria-label="Play now" @click="play(t, 'now')"><svg viewBox="0 0 24 24"><path d="M19.38 12.83 7.2 20.95A1 1 0 0 1 5.66 20.12V3.88a1 1 0 0 1 1.55-.83l12.18 8.12a1 1 0 0 1 0 1.66Z" /></svg></button>
            <button type="button" class="muicbtn" :disabled="adding === `${t.page}queue`" title="Add to the queue" aria-label="Add to the queue" @click="play(t, 'queue')"><svg viewBox="0 0 24 24"><path d="M2 18h10v2H2v-2Zm0-7h20v2H2v-2Zm0-7h20v2H2V4Zm16 14v-3h2v3h3v2h-3v3h-2v-3h-3v-2h3Z" /></svg></button>
          </template>
        </div>
      </div>

      <div v-if="history?.length" class="mulist">
        <div class="muhead"><h3>Recently played</h3></div>
        <div v-for="h in history" :key="h.id" v-memo="[h.id, dj, adding === `${h.page}now`, adding === `${h.page}queue`, Math.floor(now / 60000)]" class="murow">
          <img v-if="h.artwork" :src="art(h)" alt="" class="muart" />
          <span v-else class="muart" />
          <span class="mutext"><b>{{ h.title }}</b><small>{{ h.artist }}<template v-if="h.requester"> · {{ h.requester.name }}</template><template v-else> · Autoplay</template></small></span>
          <span class="mudur">{{ ago(h.at) }}</span>
          <template v-if="h.page">
            <button v-if="dj" type="button" class="muicbtn" :disabled="adding === `${h.page}now`" title="Play now" aria-label="Play now" @click="play(h, 'now')"><svg viewBox="0 0 24 24"><path d="M19.38 12.83 7.2 20.95A1 1 0 0 1 5.66 20.12V3.88a1 1 0 0 1 1.55-.83l12.18 8.12a1 1 0 0 1 0 1.66Z" /></svg></button>
            <button type="button" class="muicbtn" :disabled="adding === `${h.page}queue`" title="Add to the queue" aria-label="Add to the queue" @click="play(h, 'queue')"><svg viewBox="0 0 24 24"><path d="M2 18h10v2H2v-2Zm0-7h20v2H2v-2Zm0-7h20v2H2V4Zm16 14v-3h2v3h3v2h-3v3h-2v-3h-3v-2h3Z" /></svg></button>
          </template>
        </div>
      </div>
      </template>
      <section v-else class="mulyricspage">
        <div v-if="coverBg" class="mulyricsbg" aria-hidden="true">
          <span :style="{ backgroundImage: coverBg }" /><span :style="{ backgroundImage: coverBg }" />
        </div>
        <div class="mulyrics">
          <div v-if="cur && lyrics?.synced" ref="lyricsBox" class="mulines wave">
            <div class="mutrack" :style="{ transform: `translateY(${shift}px)` }">
            <div v-if="intro" data-l="-1" class="muline dots" :class="{ on: line === -1 }" :style="lineStyle(-1)"><i /><i /><i /></div>
            <button
              v-for="(l, i) in lyrics.synced"
              :key="i"
              v-memo="[line, can, l.text]"
              type="button"
              :data-l="i"
              class="muline"
              :class="{ on: i === line, past: i < line, dots: !l.text }"
              :style="lineStyle(i)"
              :disabled="!can"
              @click="act('seek', { position: l.at })"
            >
              <template v-if="l.text">{{ l.text }}</template>
              <template v-else><i /><i /><i /></template>
            </button>
            </div>
          </div>
          <div v-else-if="cur && lyrics?.plain" class="mulines plain">{{ lyrics.plain }}</div>
          <p v-else-if="cur && lyrics" class="m mucenter">No lyrics for this song.</p>
          <p v-else-if="cur" class="m mucenter">Finding lyrics…</p>
          <p v-else class="m mucenter">Lyrics show here while a song plays.</p>
        </div>
      </section>
    </template>
  </div>
</template>
