<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { keep, peek } from '../cache.ts'
import { copy } from '../copy.ts'
import { toast } from '../toast.ts'
import Icon from './Icon.vue'
import Modal from './Modal.vue'
import Pick, { type PickOption } from './Pick.vue'
import Tabs from './Tabs.vue'

// /confession menu, /confession block, /confession unblock and /confession author
// (adore/commands/fun/confession.py, commands/security/overview.py -> ConfessionsPanel).
type User = { id: string; name: string; avatar: string | null }
type Channel = { id: string; name: string; thread: boolean }
type ReportChannel = { id: string; name: string }
type Role = { id: string; name: string; color: number }
type BlockedRow = { user: User; blockedBy: User | null; at: string }
type Config = {
  enabled: boolean
  channelId: string | null
  logsChannelId: string | null
  message: string | null
  defaultMessage: string
  anonymous: boolean
  cooldownMinutes: number
  requiredRoleId: string | null
  minMemberDays: number
  allowAttachments: boolean
  allowLinks: boolean
  allowMentions: boolean
}
type Data = {
  config: Config
  stats: { total: number }
  words: string[]
  blocked: BlockedRow[]
  channels: Channel[]
  reportChannels: ReportChannel[]
  roles: Role[]
  isOwner: boolean
}
type ConfessionEntry = {
  id: number
  channelId: string
  messageId: string | null
  content: string
  anonymous: boolean
  at: string
}

const props = defineProps<{ guild: { id: string; name: string } }>()
const url = computed(() => `/api/guilds/${props.guild.id}/confessions`)
const data = ref<Data | null>(peek<Data>(url.value))
const failed = ref(false)

const MAX_MESSAGE = 2000
const VARIABLES = [
  'confession.number',
  'confession.text',
  'confession.date',
  'guild.name',
  'guild.id',
  'guild.count',
  'guild.icon'
]
const KNOWN_VARS = new Set(VARIABLES)

const WHY: Record<string, string> = {
  no_channel: 'Set a confession channel first.',
  bad_channel: "bloob can't find that channel anymore.",
  bad_role: "bloob can't find that role anymore.",
  bad_cooldown: 'Cooldown has to be a number from 0 to 1,440 minutes.',
  bad_days: 'Time in the server has to be a number from 0 to 9,999 days.',
  too_long: 'Messages can be up to 2,000 characters.',
  no_word: 'Type at least one word to block.',
  word_long: 'Words can be up to 100 characters.',
  word_there: 'Those words are already blocked.',
  not_blocked: "They aren't blocked.",
  no_confession: "There's no confession with that number in this server.",
  bad_number: 'Enter a valid confession number.',
  owner_only: 'Only the server owner can view confession authors.',
  anonymous: 'That confession was posted while Anonymous was on, so nobody can see who posted it.'
}
const OFFLINE = "bloob isn't answering. Try again in a moment."
const reason = (out: { error?: string } | null) =>
  WHY[out?.error ?? ''] ?? (out?.error && out.error.includes(' ') ? out.error : OFFLINE)

async function load() {
  const res = await fetch(url.value).catch(() => null)
  if (res?.ok) {
    data.value = keep(url.value, (await res.json()) as Data)
    failed.value = false
  } else failed.value = !data.value
}
load()
const remember = () => data.value && keep(url.value, data.value)

async function call(path: string, method: string, body?: Record<string, unknown>) {
  const res = await fetch(url.value + path, {
    method,
    headers: body ? { 'content-type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined
  }).catch(() => null)
  const out = res ? await res.json().catch(() => null) : null
  return { ok: !!res?.ok, status: res?.status ?? 0, out }
}

const tab = ref<'settings' | 'message' | 'words' | 'blocked' | 'confessions'>('settings')
const TABS = computed(() => [
  { key: 'settings' as const, label: 'Settings' },
  { key: 'message' as const, label: 'Message' },
  { key: 'words' as const, label: 'Blocked words', count: data.value?.words.length || undefined },
  { key: 'blocked' as const, label: 'Blocked', count: data.value?.blocked.length || undefined },
  { key: 'confessions' as const, label: 'Confessions', count: data.value?.stats.total || undefined }
])

// ---- Settings tab ----
const active = computed(() => !!data.value?.config.enabled && !!data.value?.config.channelId)
const channelName = (id: string | null) => {
  if (!id) return ''
  return data.value?.channels.find((c) => c.id === id)?.name ?? 'deleted-channel'
}
const reportChannelName = (id: string | null) => {
  if (!id) return ''
  return data.value?.reportChannels.find((c) => c.id === id)?.name ?? 'deleted-channel'
}
const hex = (n: number) => (n ? `#${n.toString(16).padStart(6, '0')}` : undefined)

const channelId = ref('')
const logsChannelId = ref('')
const requiredRoleId = ref('')
const cooldown = ref('0')
const minDays = ref('0')
const syncing = ref(false)

watch(
  () => data.value?.config,
  (cfg) => {
    if (!cfg) return
    syncing.value = true
    channelId.value = cfg.channelId ?? ''
    logsChannelId.value = cfg.logsChannelId ?? ''
    requiredRoleId.value = cfg.requiredRoleId ?? ''
    cooldown.value = String(cfg.cooldownMinutes)
    minDays.value = String(cfg.minMemberDays)
    nextTick(() => (syncing.value = false))
  },
  { immediate: true, deep: true }
)

const channelOptions = computed<PickOption[]>(() => {
  const opts: PickOption[] = [
    { key: '', label: 'Not set' },
    ...(data.value?.channels ?? []).map((ch) => ({ key: ch.id, label: `#${ch.name}`, meta: ch.thread ? 'Thread' : undefined }))
  ]
  if (channelId.value && !opts.some((o) => o.key === channelId.value)) {
    opts.splice(1, 0, { key: channelId.value, label: 'Deleted channel' })
  }
  return opts
})
const reportOptions = computed<PickOption[]>(() => {
  const opts: PickOption[] = [
    { key: '', label: 'Not set' },
    ...(data.value?.reportChannels ?? []).map((ch) => ({ key: ch.id, label: `#${ch.name}` }))
  ]
  if (logsChannelId.value && !opts.some((o) => o.key === logsChannelId.value)) {
    opts.splice(1, 0, { key: logsChannelId.value, label: 'Deleted channel' })
  }
  return opts
})
const roleOptions = computed<PickOption[]>(() => {
  const opts: PickOption[] = [
    { key: '', label: 'Everyone' },
    ...(data.value?.roles ?? []).map((r) => ({ key: r.id, label: r.name, color: hex(r.color) }))
  ]
  if (requiredRoleId.value && !opts.some((o) => o.key === requiredRoleId.value)) {
    opts.splice(1, 0, { key: requiredRoleId.value, label: 'Deleted role' })
  }
  return opts
})

const savingChannel = ref(false)
watch(channelId, async (v) => {
  if (syncing.value || !data.value || v === (data.value.config.channelId ?? '')) return
  savingChannel.value = true
  const { ok, out } = await call('/channel', 'POST', { channel: v || null })
  savingChannel.value = false
  if (!ok) {
    syncing.value = true
    channelId.value = data.value.config.channelId ?? ''
    nextTick(() => (syncing.value = false))
    return toast.error("Couldn't save", reason(out))
  }
  data.value.config.channelId = v || null
  if (v) data.value.config.enabled = true
  remember()
  toast.success('Saved', v ? `Confessions go in #${out?.channel ?? channelName(v)} now. bloob posted the Confess button there.` : 'Confessions channel cleared.')
})

const savingReports = ref(false)
watch(logsChannelId, async (v) => {
  if (syncing.value || !data.value || v === (data.value.config.logsChannelId ?? '')) return
  savingReports.value = true
  const { ok, out } = await call('/reports', 'POST', { channel: v || null })
  savingReports.value = false
  if (!ok) {
    syncing.value = true
    logsChannelId.value = data.value.config.logsChannelId ?? ''
    nextTick(() => (syncing.value = false))
    return toast.error("Couldn't save", reason(out))
  }
  data.value.config.logsChannelId = v || null
  remember()
  toast.success('Saved', v ? `Reported confessions go to #${out?.channel ?? reportChannelName(v)} now.` : 'Reports turned off.')
})

const resending = ref(false)
async function resendButton() {
  if (!data.value?.config.channelId) return
  resending.value = true
  const { ok, out } = await call('/resend', 'POST', {})
  resending.value = false
  if (!ok) return toast.error("Couldn't resend", reason(out))
  toast.success('Sent', `Posted a fresh Confess button in #${out?.channel ?? channelName(data.value.config.channelId)}.`)
}

watch(requiredRoleId, async (v) => {
  if (syncing.value || !data.value || v === (data.value.config.requiredRoleId ?? '')) return
  const { ok, out } = await call('', 'PUT', { requiredRoleId: v || null })
  if (!ok) {
    syncing.value = true
    requiredRoleId.value = data.value.config.requiredRoleId ?? ''
    nextTick(() => (syncing.value = false))
    return toast.error("Couldn't save", reason(out))
  }
  data.value.config.requiredRoleId = v || null
  remember()
  const name = data.value.roles.find((r) => r.id === v)?.name
  toast.success('Saved', name ? `Members need @${name} to post confessions.` : 'Everyone can post confessions now.')
})

async function setSetting(patch: Partial<Config>, message: string) {
  const { ok, out } = await call('', 'PUT', patch as Record<string, unknown>)
  if (!ok) {
    toast.error("Couldn't save", reason(out))
    return false
  }
  Object.assign(data.value!.config, patch)
  remember()
  toast.success('Saved', message)
  return true
}

function saveCooldown() {
  const cfg = data.value?.config
  if (!cfg) return
  const raw = cooldown.value.trim()
  const n = raw === '' ? 0 : Number(raw)
  if (n === cfg.cooldownMinutes) {
    cooldown.value = String(cfg.cooldownMinutes)
    return
  }
  if (!Number.isInteger(n) || n < 0 || n > 1440) {
    cooldown.value = String(cfg.cooldownMinutes)
    return toast.error("Couldn't save", WHY.bad_cooldown)
  }
  cooldown.value = String(n)
  setSetting({ cooldownMinutes: n }, n ? `Members wait ${n} minute${n === 1 ? '' : 's'} between confessions.` : 'Cooldown turned off.')
}

function saveMinDays() {
  const cfg = data.value?.config
  if (!cfg) return
  const raw = minDays.value.trim()
  const n = raw === '' ? 0 : Number(raw)
  if (n === cfg.minMemberDays) {
    minDays.value = String(cfg.minMemberDays)
    return
  }
  if (!Number.isInteger(n) || n < 0 || n > 9999) {
    minDays.value = String(cfg.minMemberDays)
    return toast.error("Couldn't save", WHY.bad_days)
  }
  minDays.value = String(n)
  setSetting({ minMemberDays: n }, n ? `Members must be in the server for ${n} day${n === 1 ? '' : 's'} to post.` : 'No minimum time in the server.')
}

// ---- Message tab ----
const draftMessage = ref('')
let syncedMessage: string | null | undefined = undefined
watch(
  () => data.value?.config.message,
  (m) => {
    if (!data.value) return
    if (syncedMessage === undefined || (draftMessage.value.trim() || null) === syncedMessage) {
      draftMessage.value = m ?? ''
    }
    syncedMessage = m ?? null
  },
  { immediate: true }
)

const messageDirty = computed(() => (draftMessage.value.trim() || null) !== (data.value?.config.message ?? null))
const messageProblem = computed(() => (draftMessage.value.length > MAX_MESSAGE ? WHY.too_long : ''))
const effectiveScript = computed(() => draftMessage.value.trim() || data.value?.config.defaultMessage || '')
const messageType = computed(() => {
  const s = effectiveScript.value.trimStart()
  return s.startsWith('{embed}') ? { label: 'Embed', icon: 'square' } : s.startsWith('{container}') ? { label: 'Container', icon: 'square' } : { label: 'Text', icon: 'message' }
})
const unknownVariables = computed(() =>
  [...new Set([...draftMessage.value.matchAll(/\{([a-z_]+(?:\.[a-z_]+)+)\}/gi)].map((m) => m[1]))].filter((v) => !KNOWN_VARS.has(v)).slice(0, 3)
)
const braced = (v: string) => `{${v}}`

// variable autocomplete on `{`
const suggest = ref<{ el: HTMLTextAreaElement; start: number; items: string[]; index: number } | null>(null)
function onMessageType(e: Event) {
  const el = e.target as HTMLTextAreaElement
  const before = el.value.slice(0, el.selectionStart)
  const m = /\{([a-z_.]*)$/i.exec(before)
  if (!m) return (suggest.value = null)
  const q = m[1].toLowerCase()
  const items = VARIABLES.filter((v) => v.includes(q)).sort((a, b) => Number(!a.startsWith(q)) - Number(!b.startsWith(q)))
  suggest.value = items.length ? { el, start: before.length - m[0].length, items, index: 0 } : null
}
function onMessageKey(e: KeyboardEvent) {
  const s = suggest.value
  if (!s) return
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault()
    s.index = (s.index + (e.key === 'ArrowDown' ? 1 : -1) + s.items.length) % s.items.length
  } else if (e.key === 'Enter' || e.key === 'Tab') {
    e.preventDefault()
    insertVar(s.items[s.index])
  } else if (e.key === 'Escape') {
    e.stopPropagation()
    suggest.value = null
  }
}
function insertVar(name: string) {
  const s = suggest.value
  if (!s) return
  const end = s.el.selectionStart
  const text = `{${name}}`
  draftMessage.value = draftMessage.value.slice(0, s.start) + text + draftMessage.value.slice(end)
  suggest.value = null
  nextTick(() => {
    s.el.focus()
    s.el.setSelectionRange(s.start + text.length, s.start + text.length)
  })
}

const savingMessage = ref(false)
async function saveMessage() {
  if (messageProblem.value) return
  const next = draftMessage.value.trim() || null
  savingMessage.value = true
  const ok = await setSetting({ message: next }, next ? 'Custom confession message saved.' : 'Confessions use the default message again.')
  savingMessage.value = false
  if (ok) draftMessage.value = next ?? ''
}
async function useDefaultMessage() {
  savingMessage.value = true
  const ok = await setSetting({ message: null }, 'Confessions use the default message again.')
  savingMessage.value = false
  if (ok) draftMessage.value = ''
}
function discardMessage() {
  draftMessage.value = data.value?.config.message ?? ''
}
function loadDefaultIntoEditor() {
  if (data.value) draftMessage.value = data.value.config.defaultMessage
}

const previewing = ref(false)
async function previewMessage() {
  if (messageProblem.value) return
  previewing.value = true
  const { ok, out } = await call('/preview', 'POST', { message: draftMessage.value.trim() || null })
  previewing.value = false
  if (!ok) return toast.error("Couldn't send preview", reason(out))
  toast.success('Preview sent', 'Check your DMs from bloob.')
}

// ---- Blocked words tab ----
const wordSearch = ref('')
const shownWords = computed(() => {
  const q = wordSearch.value.trim().toLowerCase()
  return (data.value?.words ?? []).filter((w) => !q || w.includes(q))
})
const addingWords = ref<string | null>(null)
const busy = ref(false)

async function addWords() {
  const raw = addingWords.value ?? ''
  const list = [...new Set(raw.replace(/\n/g, ',').split(',').map((w) => w.trim().toLowerCase()).filter(Boolean))]
  if (!list.length) return toast.error("Couldn't save", WHY.no_word)
  if (list.some((w) => w.length > 100)) return toast.error("Couldn't save", WHY.word_long)
  busy.value = true
  const { ok, out } = await call('', 'PUT', { words: { add: list } })
  busy.value = false
  if (!ok) return toast.error("Couldn't save", reason(out))
  addingWords.value = null
  const added = Number(out?.added ?? list.length)
  toast.success('Saved', `Blocked ${added} word${added === 1 ? '' : 's'}.`)
  await load()
}
async function removeWord(word: string) {
  const { ok, out } = await call('', 'PUT', { word: { remove: word } })
  if (!ok) return toast.error("Couldn't save", reason(out))
  data.value!.words = data.value!.words.filter((w) => w !== word)
  remember()
  toast.success('Saved', `${word} isn't blocked anymore.`)
}
const resettingWords = ref(false)
let resetTimer = 0
async function resetWords() {
  if (!resettingWords.value) {
    resettingWords.value = true
    resetTimer = window.setTimeout(() => (resettingWords.value = false), 4000)
    return
  }
  clearTimeout(resetTimer)
  resettingWords.value = false
  const { ok, out } = await call('', 'PUT', { resetWords: true })
  if (!ok) return toast.error("Couldn't save", reason(out))
  data.value!.words = []
  remember()
  toast.success('Saved', 'Every blocked word was removed.')
}

// ---- Blocked members tab (/confession block, /confession unblock) ----
const blocking = ref<{ mode: 'member' | 'number'; user: User | null; number: string } | null>(null)
const unblockingByNumber = ref<string | null>(null)
const memberSearch = ref('')
const foundMembers = ref<User[]>([])
let memberTimer = 0
async function findMembers() {
  const q = memberSearch.value.trim()
  const res = await fetch(`/api/guilds/${props.guild.id}/members${q ? `?q=${encodeURIComponent(q)}` : ''}`).catch(() => null)
  const body = res?.ok ? ((await res.json()) as { members: { user: User; inServer: boolean }[] }) : null
  const have = new Set(data.value?.blocked.map((b) => b.user.id))
  foundMembers.value = (body?.members ?? []).filter((m) => m.inServer && !have.has(m.user.id)).slice(0, 6).map((m) => m.user)
}
watch(memberSearch, () => {
  clearTimeout(memberTimer)
  memberTimer = window.setTimeout(findMembers, 250)
})
function openBlockModal(mode: 'member' | 'number' = 'member') {
  blocking.value = { mode, user: null, number: '' }
  memberSearch.value = ''
  findMembers()
}
async function submitBlock() {
  const b = blocking.value
  if (!b) return
  let payload: Record<string, unknown>
  let label: string
  if (b.mode === 'member') {
    if (!b.user) return
    payload = { userId: b.user.id }
    label = b.user.name
  } else {
    const clean = b.number.trim().replace(/^#/, '')
    const num = Number(clean)
    if (!Number.isInteger(num) || num <= 0) return toast.error("Couldn't block", WHY.bad_number)
    payload = { number: num }
    label = `The author of confession #${num}`
  }
  busy.value = true
  const { ok, out } = await call('/block', 'POST', payload)
  busy.value = false
  if (!ok) return toast.error("Couldn't block", reason(out))
  blocking.value = null
  toast.success('Blocked', `${label} can't post confessions anymore.`)
  await load()
}
async function unblockUser(u: User) {
  const { ok, out } = await call('', 'PUT', { unblock: { userId: u.id } })
  if (!ok) return toast.error("Couldn't unblock", reason(out))
  data.value!.blocked = data.value!.blocked.filter((b) => b.user.id !== u.id)
  remember()
  toast.success('Unblocked', `${u.name} can post confessions again.`)
}
async function submitUnblockByNumber() {
  const clean = (unblockingByNumber.value ?? '').trim().replace(/^#/, '')
  const num = Number(clean)
  if (!Number.isInteger(num) || num <= 0) return toast.error("Couldn't unblock", WHY.bad_number)
  busy.value = true
  const { ok, out } = await call('', 'PUT', { unblock: { number: num } })
  busy.value = false
  if (!ok) return toast.error("Couldn't unblock", reason(out))
  unblockingByNumber.value = null
  toast.success('Unblocked', `The author of confession #${num} can post confessions again.`)
  await load()
}

// ---- Confessions list tab (recent confessions, /confession author, block author, remove) ----
const entries = ref<ConfessionEntry[] | null>(null)
const more = ref(false)
const loadingList = ref(false)
const listQuery = ref('')
let listTimer = 0
async function loadList(next = false) {
  loadingList.value = true
  const params = new URLSearchParams()
  if (listQuery.value.trim()) params.set('q', listQuery.value.trim())
  if (next && entries.value?.length) params.set('before', String(entries.value[entries.value.length - 1].id))
  const qs = params.toString()
  const res = await fetch(`${url.value}/list${qs ? `?${qs}` : ''}`).catch(() => null)
  loadingList.value = false
  if (!res?.ok) return toast.error("Couldn't load confessions", 'Refresh to try again.')
  const body = (await res.json()) as { entries: ConfessionEntry[]; more: boolean }
  entries.value = next ? [...(entries.value ?? []), ...body.entries] : body.entries
  more.value = body.more
}
watch(tab, (t) => {
  if (t === 'confessions' && entries.value === null) loadList()
})
watch(listQuery, () => {
  if (tab.value !== 'confessions') return
  clearTimeout(listTimer)
  listTimer = window.setTimeout(() => loadList(false), 250)
})

const authors = ref<Record<number, User>>({})
const revealing = ref<Record<number, boolean>>({})
async function viewAuthor(num: number) {
  revealing.value[num] = true
  const { ok, out } = await call(`/${num}/author`, 'GET')
  revealing.value[num] = false
  if (!ok) return toast.error("Couldn't view author", reason(out))
  authors.value[num] = out.author as User
}

const blockingEntry = ref<Record<number, boolean>>({})
async function blockConfessionAuthor(num: number) {
  blockingEntry.value[num] = true
  const { ok, out } = await call('/block', 'POST', { number: num })
  blockingEntry.value[num] = false
  if (!ok) return toast.error("Couldn't block", reason(out))
  toast.success('Blocked', `The author of confession #${num} can't post confessions anymore.`)
  await load()
}

const removingEntry = ref<ConfessionEntry | null>(null)
async function confirmRemove() {
  const e = removingEntry.value
  if (!e) return
  busy.value = true
  const { ok, out } = await call('/remove', 'POST', { number: e.id })
  busy.value = false
  if (!ok) return toast.error("Couldn't remove", reason(out))
  e.messageId = null
  removingEntry.value = null
  toast.success('Removed', `Confession #${e.id} was removed from Discord.`)
}

// ---- Formatting helpers ----
const avatar = (u: User) =>
  u.avatar ? `https://cdn.discordapp.com/avatars/${u.id}/${u.avatar}.webp?size=64` : `https://cdn.discordapp.com/embed/avatars/${Number((BigInt(u.id) >> 22n) % 6n)}.png`
const rel = new Intl.RelativeTimeFormat('en', { numeric: 'auto', style: 'short' })
function ago(at: string) {
  const s = (Date.parse(at) - Date.now()) / 1000
  const steps: [number, Intl.RelativeTimeFormatUnit, number][] = [
    [60, 'second', 1],
    [3600, 'minute', 60],
    [86400, 'hour', 3600],
    [604800, 'day', 86400],
    [Infinity, 'week', 604800]
  ]
  const [, unit, size] = steps.find(([limit]) => Math.abs(s) < limit)!
  return rel.format(Math.round(s / size), unit)
}
const fullDate = (at: string) => new Date(at).toLocaleString('en', { month: 'short', day: 'numeric', year: 'numeric', hour: '2-digit', minute: '2-digit' })
const count = new Intl.NumberFormat('en')
const jumpUrl = (e: ConfessionEntry) => `https://discord.com/channels/${props.guild.id}/${e.channelId}/${e.messageId}`
</script>

<template>
  <section class="intro">
    <div class="head">
      <div>
        <h1>Confessions</h1>
        <p class="m">Anonymous confessions channel, reports, custom message, posting rules and blocks.</p>
      </div>
      <Tabs v-model="tab" :options="TABS" />
    </div>
    <hr />
  </section>

  <p v-if="failed" class="err">Couldn't load Confessions. Refresh to try again.</p>
  <div v-else-if="!data" class="box sk sk-box" style="height: 320px" />

  <!-- Settings tab -->
  <template v-else-if="tab === 'settings'">
    <div class="box shero">
      <span class="sicon" :class="{ on: active }"><Icon name="square" /></span>
      <div class="stext">
        <strong>{{ !data.config.channelId ? "Confessions aren't set up" : data.config.enabled ? 'Confessions are on' : 'Confessions are off' }}</strong>
        <p class="m">
          {{
            !data.config.channelId
              ? 'Pick a channel below to post the Confess button and start taking confessions.'
              : data.config.enabled
                ? `Members can submit confessions in #${channelName(data.config.channelId)}.`
                : 'Posting is paused. Turn it back on anytime.'
          }}
        </p>
        <div class="schips">
          <span v-if="data.stats.total" class="cbadge soft">{{ count.format(data.stats.total) }} confession{{ data.stats.total === 1 ? '' : 's' }}</span>
          <span class="cbadge soft">{{ data.config.logsChannelId ? `Reports in #${reportChannelName(data.config.logsChannelId)}` : 'Reports off' }}</span>
          <span v-if="data.config.anonymous" class="cbadge soft">Anonymous</span>
        </div>
      </div>
      <button
        type="button"
        role="switch"
        class="switch"
        :aria-checked="data.config.enabled"
        aria-label="Enable confessions"
        @click="setSetting({ enabled: !data.config.enabled }, data.config.enabled ? 'Confessions turned off.' : 'Confessions turned on.')"
      />
    </div>

    <h2 class="shead csec">Channels</h2>
    <div class="box gcard gopen">
      <div class="grow">
        <div class="crowhead">
          <span>
            <b>Confession channel</b>
            <small>Where confessions are posted. Picking one posts the Confess button there and turns confessions on.</small>
          </span>
          <button v-if="data.config.channelId" type="button" class="pill sm" :disabled="resending || savingChannel" @click="resendButton">
            {{ resending ? 'Sending…' : 'Resend button' }}
          </button>
        </div>
        <Pick v-model="channelId" :options="channelOptions" placeholder="Not set" search="Search channels" label="Confession channel" class="gsel" :disabled="savingChannel" />
      </div>
      <div class="grow">
        <b>Reports channel</b>
        <small>Where reported confessions go with Remove, Block Author and Dismiss buttons. Clear it to turn reports off.</small>
        <Pick v-model="logsChannelId" :options="reportOptions" placeholder="Not set" search="Search channels" label="Reports channel" class="gsel" :disabled="savingReports" />
      </div>
    </div>

    <h2 class="shead csec">Privacy &amp; who can post</h2>
    <div class="box gcard gopen">
      <div class="grow gline">
        <span>
          <b>Anonymous</b>
          <small>{{ data.config.anonymous ? 'Nobody can see who posted, not even the server owner. Also hides /confess from the command log.' : 'The server owner can see who posted a confession.' }}</small>
        </span>
        <button
          type="button"
          role="switch"
          class="switch"
          :aria-checked="data.config.anonymous"
          aria-label="Anonymous mode"
          @click="
            setSetting(
              { anonymous: !data.config.anonymous },
              data.config.anonymous ? 'Anonymous mode off. The server owner can see authors of new confessions.' : 'Anonymous mode on. Nobody can see who posts new confessions.'
            )
          "
        />
      </div>
      <div class="grow">
        <b>Cooldown</b>
        <small>Minutes between a member's confessions, from 0 to 1,440. 0 turns it off.</small>
        <span class="gnum">
          <input
            v-model="cooldown"
            class="field"
            inputmode="numeric"
            maxlength="4"
            aria-label="Cooldown in minutes"
            @blur="saveCooldown"
            @keydown.enter="($event.target as HTMLInputElement).blur()"
          />
          minutes
        </span>
      </div>
      <div class="grow">
        <b>Required role</b>
        <small>Members need this role to post confessions. Pick Everyone to let anyone post.</small>
        <Pick v-model="requiredRoleId" :options="roleOptions" placeholder="Everyone" search="Search roles" label="Required role" class="gsel" />
      </div>
      <div class="grow">
        <b>Time in the server</b>
        <small>Days a member must have been in the server before posting. 0 lets new members post.</small>
        <span class="gnum">
          <input
            v-model="minDays"
            class="field"
            inputmode="numeric"
            maxlength="4"
            aria-label="Minimum days in server"
            @blur="saveMinDays"
            @keydown.enter="($event.target as HTMLInputElement).blur()"
          />
          days
        </span>
      </div>
    </div>

    <h2 class="shead csec">Allowed in confessions</h2>
    <div class="box gcard gopen">
      <div class="grow gline">
        <span>
          <b>Attachments</b>
          <small>Let members upload up to 10 files. Image metadata (EXIF/GPS) is stripped automatically.</small>
        </span>
        <button
          type="button"
          role="switch"
          class="switch"
          :aria-checked="data.config.allowAttachments"
          aria-label="Allow attachments"
          @click="setSetting({ allowAttachments: !data.config.allowAttachments }, data.config.allowAttachments ? 'Attachments disallowed in confessions.' : 'Attachments allowed in confessions.')"
        />
      </div>
      <div class="grow gline">
        <span>
          <b>Links</b>
          <small>Let confessions contain URLs and server invites.</small>
        </span>
        <button
          type="button"
          role="switch"
          class="switch"
          :aria-checked="data.config.allowLinks"
          aria-label="Allow links"
          @click="setSetting({ allowLinks: !data.config.allowLinks }, data.config.allowLinks ? 'Links disallowed in confessions.' : 'Links allowed in confessions.')"
        />
      </div>
      <div class="grow gline">
        <span>
          <b>Mentions</b>
          <small>Let confessions ping members and roles (never @everyone or @here).</small>
        </span>
        <button
          type="button"
          role="switch"
          class="switch"
          :aria-checked="data.config.allowMentions"
          aria-label="Allow mentions"
          @click="setSetting({ allowMentions: !data.config.allowMentions }, data.config.allowMentions ? 'Mentions disallowed in confessions.' : 'Mentions allowed in confessions.')"
        />
      </div>
    </div>
  </template>

  <!-- Message tab -->
  <template v-else-if="tab === 'message'">
    <p class="m slead">Customize how each confession is posted. Leave it empty to use the default card.</p>
    <div class="box gcard gopen cmsgbox">
      <div class="grow">
        <b>Confession message</b>
        <small>Supports <code>{container}</code>, <code>{embed}</code> or plain text. Type <code>{</code> for variables. A button labelled <code>Report</code> reports the confession; the Confess button is added automatically.</small>
        <div class="gwrite">
          <textarea
            v-model="draftMessage"
            class="gtext"
            :placeholder="data.config.defaultMessage"
            :maxlength="MAX_MESSAGE"
            rows="6"
            aria-label="Confession message script"
            spellcheck="false"
            @input="onMessageType"
            @click="onMessageType"
            @keydown="onMessageKey"
            @blur="suggest = null"
          />
          <Transition name="selmenu">
            <div v-if="suggest" class="selmenu gsuggest" role="listbox" aria-label="Confession variables">
              <button
                v-for="(v, i) in suggest.items"
                :key="v"
                type="button"
                class="selopt"
                role="option"
                :aria-selected="i === suggest.index"
                :class="{ focus: i === suggest.index }"
                @mousedown.prevent="insertVar(v)"
                @mouseenter="suggest.index = i"
              >
                <span class="selol">{{ braced(v) }}</span>
              </button>
            </div>
          </Transition>
        </div>
        <div class="gtools">
          <span class="gtype"><Icon :name="messageType.icon" />{{ messageType.label }}</span>
          <span class="m">{{ count.format(draftMessage.length) }}/{{ count.format(MAX_MESSAGE) }}</span>
          <button type="button" class="pill sm" @click="loadDefaultIntoEditor">Load default</button>
          <a class="pill sm" href="https://embed.bloob.lol" target="_blank" rel="noopener">Embed builder<Icon name="link" /></a>
        </div>
        <div class="cvars">
          <span class="m">Variables:</span>
          <code v-for="v in VARIABLES" :key="v" class="cvar">{{ braced(v) }}</code>
        </div>
        <p v-for="v in unknownVariables" :key="v" class="gwarn">
          <Icon name="alert" />
          <span><code>{{ braced(v) }}</code> isn't a confession variable, so it shows as plain text.</span>
        </p>
      </div>
      <div class="gfoot">
        <span v-if="messageProblem" class="gbad">{{ messageProblem }}</span>
        <span v-else class="m">{{ messageDirty ? 'Unsaved changes' : data.config.message ? 'Custom message' : 'Using default' }}</span>
        <button v-if="data.config.message" type="button" class="pill sm" :disabled="savingMessage" @click="useDefaultMessage">Use default</button>
        <button type="button" class="pill sm" :disabled="previewing || !!messageProblem" @click="previewMessage">{{ previewing ? 'Sending…' : 'Preview in DM' }}</button>
        <button type="button" class="pill sm" :disabled="savingMessage || !messageDirty" @click="discardMessage">Discard</button>
        <button type="button" class="pill sm glight" :disabled="savingMessage || !messageDirty || !!messageProblem" @click="saveMessage">{{ savingMessage ? 'Saving…' : 'Save changes' }}</button>
      </div>
    </div>
  </template>

  <!-- Blocked words tab -->
  <template v-else-if="tab === 'words'">
    <p class="m slead">Confessions containing these words are rejected. Plain words match whole words; words with symbols match anywhere.</p>
    <div class="shead spread">
      <h2>Blocked words <span class="hcount">{{ data.words.length }}</span></h2>
      <div class="sheadend">
        <button v-if="data.words.length" type="button" class="pill sm" @click="resetWords">{{ resettingWords ? 'Sure? Remove all' : 'Remove all' }}</button>
        <button type="button" class="pill sm light" @click="addingWords = ''"><Icon name="plus" />Add words</button>
      </div>
    </div>
    <div v-if="data.words.length" class="box stable">
      <div class="sthead fcols"><span>Word</span><span /></div>
      <input v-if="data.words.length > 10" v-model="wordSearch" class="field fsearch" placeholder="Search words" aria-label="Search words" />
      <div v-for="w in shownWords" :key="w" class="strow static fcols">
        <span><code class="ftag">{{ w }}</code></span>
        <span class="scell"><button type="button" class="rowx" :aria-label="`Remove ${w}`" @click="removeWord(w)">×</button></span>
      </div>
    </div>
    <div v-else class="box empty">
      <span class="eicon"><Icon name="chatx" /></span>
      <strong>No blocked words</strong>
      <p class="m">Add words that shouldn't be allowed in confessions.</p>
    </div>
  </template>

  <!-- Blocked members tab -->
  <template v-else-if="tab === 'blocked'">
    <p class="m slead">Blocked members can't submit confessions. You can block or unblock by member or by confession number.</p>
    <div class="shead spread">
      <h2>Blocked members <span class="hcount">{{ data.blocked.length }}</span></h2>
      <div class="sheadend">
        <button v-if="data.blocked.length" type="button" class="pill sm" @click="unblockingByNumber = ''">Unblock by #</button>
        <button type="button" class="pill sm light" @click="openBlockModal('member')"><Icon name="plus" />Block</button>
      </div>
    </div>
    <div v-if="data.blocked.length" class="box stable">
      <div class="sthead trustcols"><span>Member</span><span>User ID</span><span>Blocked by</span><span /></div>
      <div v-for="b in data.blocked" :key="b.user.id" class="strow static trustcols">
        <RouterLink :to="`/server/${guild.id}/members/${b.user.id}`" class="userlink"><img :src="avatar(b.user)" alt="" /><b>{{ b.user.name }}</b></RouterLink>
        <span><button type="button" class="pid" title="Copy user ID" @click="copy(b.user.id, `User ID ${b.user.id}`)">{{ b.user.id }}</button></span>
        <span class="scell">
          <RouterLink v-if="b.blockedBy" :to="`/server/${guild.id}/members/${b.blockedBy.id}`" class="userlink mutedlink">
            <img :src="avatar(b.blockedBy)" alt="" />{{ b.blockedBy.name }}
          </RouterLink>
          <span v-else class="m">—</span>
        </span>
        <span class="scell"><button type="button" class="rowx" :aria-label="`Unblock ${b.user.name}`" @click="unblockUser(b.user)">×</button></span>
      </div>
    </div>
    <div v-else class="box empty">
      <span class="eicon"><Icon name="user" /></span>
      <strong>Nobody is blocked</strong>
      <p class="m">Block a member or a confession's author to stop them from confessing.</p>
    </div>
  </template>

  <!-- Confessions tab -->
  <template v-else-if="tab === 'confessions'">
    <p v-if="data.isOwner" class="m slead">As the server owner, you can view the author of confessions posted while Anonymous was off.</p>
    <div class="filterbar">
      <label class="find search">
        <Icon name="search" />
        <input v-model="listQuery" placeholder="Search by #number or text" aria-label="Search confessions" @keydown.esc="listQuery = ''" />
      </label>
    </div>

    <div v-if="entries === null" class="box sk sk-box" style="height: 260px; margin-top: 14px" />
    <div v-else-if="entries.length" class="box modlist" :class="{ busy: loadingList }">
      <div v-for="e in entries" :key="e.id" class="mcase citem">
        <div class="mcasetop static">
          <span class="caseid">#{{ e.id }}</span>
          <span class="cbadge soft">#{{ channelName(e.channelId) }}</span>
          <span v-if="e.anonymous" class="cbadge soft">Anonymous</span>
          <span v-if="!e.messageId" class="cbadge hard">Removed</span>
          <span class="when cwhen" :title="fullDate(e.at)">{{ ago(e.at) }}</span>
          <a v-if="e.messageId" :href="jumpUrl(e)" target="_blank" rel="noopener" class="pill sm cjump">Jump<Icon name="link" /></a>
        </div>
        <div class="ccontent">{{ e.content }}</div>
        <div v-if="authors[e.id]" class="cauthor">
          <span class="rlbl">Author</span>
          <RouterLink :to="`/server/${guild.id}/members/${authors[e.id].id}`" class="userlink">
            <img :src="avatar(authors[e.id])" alt="" /><b>{{ authors[e.id].name }}</b>
          </RouterLink>
          <button type="button" class="pid" title="Copy user ID" @click="copy(authors[e.id].id, `User ID ${authors[e.id].id}`)">{{ authors[e.id].id }}</button>
        </div>
        <div class="cacts">
          <button
            v-if="data.isOwner && !e.anonymous && !authors[e.id]"
            type="button"
            class="pill sm"
            :disabled="revealing[e.id]"
            @click="viewAuthor(e.id)"
          >
            {{ revealing[e.id] ? 'Looking up…' : 'View author' }}
          </button>
          <button type="button" class="pill sm" :disabled="blockingEntry[e.id]" @click="blockConfessionAuthor(e.id)">
            {{ blockingEntry[e.id] ? 'Blocking…' : 'Block author' }}
          </button>
          <button v-if="e.messageId" type="button" class="pill sm dangerpill" @click="removingEntry = e">Remove</button>
        </div>
      </div>
      <div v-if="more" class="cpager">
        <button type="button" class="pill sm" :disabled="loadingList" @click="loadList(true)">{{ loadingList ? 'Loading…' : 'Load more' }}</button>
      </div>
    </div>
    <div v-else class="box empty" style="margin-top: 14px">
      <span class="eicon"><Icon name="square" /></span>
      <strong>{{ listQuery.trim() ? 'No matching confessions' : 'No confessions yet' }}</strong>
      <p class="m">{{ listQuery.trim() ? 'Try another confession number or phrase.' : 'Confessions posted in this server will appear here.' }}</p>
    </div>
  </template>

  <!-- Modals -->
  <Modal
    v-if="addingWords !== null"
    title="Add blocked words"
    sub="Confessions containing these words are rejected."
    action="Add words"
    :busy="busy"
    :disabled="!addingWords.trim()"
    @close="addingWords = null"
    @submit="addWords"
  >
    <span class="dlglabel">Words</span>
    <textarea
      v-model="addingWords"
      class="gtext"
      rows="4"
      maxlength="4000"
      placeholder="word, another word"
      aria-label="Blocked words"
      autofocus
    />
    <p class="m dlgnote">Separate multiple words with commas or new lines. Up to 100 characters each.</p>
  </Modal>

  <Modal
    v-if="blocking"
    title="Block from confessing"
    sub="Stop a member or a confession's author from submitting confessions."
    action="Block"
    :busy="busy"
    :disabled="blocking.mode === 'member' ? !blocking.user : !blocking.number.trim()"
    @close="blocking = null"
    @submit="submitBlock"
  >
    <Tabs
      v-model="blocking.mode"
      :options="[
        { key: 'member', label: 'Member' },
        { key: 'number', label: 'Confession #' }
      ]"
    />
    <template v-if="blocking.mode === 'member'">
      <span class="dlglabel">Member</span>
      <div v-if="blocking.user" class="dlgpicked">
        <span class="userlink"><img :src="avatar(blocking.user)" alt="" /><b>{{ blocking.user.name }}</b></span>
        <button type="button" class="rowx" aria-label="Pick someone else" @click="blocking.user = null">×</button>
      </div>
      <div v-else class="dlgfind">
        <label class="picksearch"><Icon name="search" /><input v-model="memberSearch" placeholder="Type a name or user ID to find a member" aria-label="Search members" autofocus /></label>
        <div class="dlgfound">
          <button v-for="u in foundMembers" :key="u.id" type="button" class="pickrow" @click="blocking.user = u"><img :src="avatar(u)" alt="" />{{ u.name }}</button>
          <p v-if="!foundMembers.length" class="m pnone">No members found.</p>
        </div>
      </div>
    </template>
    <template v-else>
      <span class="dlglabel">Confession number</span>
      <input v-model="blocking.number" class="field dlgsearch" inputmode="numeric" placeholder="e.g. 42" aria-label="Confession number" autofocus />
      <p class="m dlgnote">Blocks whoever wrote that confession without revealing who they are.</p>
    </template>
  </Modal>

  <Modal
    v-if="unblockingByNumber !== null"
    title="Unblock by confession #"
    sub="Let a confession's author submit confessions again."
    action="Unblock"
    :busy="busy"
    :disabled="!unblockingByNumber.trim()"
    @close="unblockingByNumber = null"
    @submit="submitUnblockByNumber"
  >
    <span class="dlglabel">Confession number</span>
    <input v-model="unblockingByNumber" class="field dlgsearch" inputmode="numeric" placeholder="e.g. 42" aria-label="Confession number" autofocus />
    <p class="m dlgnote">Unblocks the author without revealing who they are.</p>
  </Modal>

  <Modal
    v-if="removingEntry"
    :title="`Remove confession #${removingEntry.id}`"
    sub="Deletes the confession message from Discord and logs the removal."
    action="Remove confession"
    danger
    :busy="busy"
    @close="removingEntry = null"
    @submit="confirmRemove"
  >
    <p class="m cpreview">{{ removingEntry.content.slice(0, 240) }}{{ removingEntry.content.length > 240 ? '…' : '' }}</p>
  </Modal>
</template>

<style scoped>
.csec { margin-top: 26px; }
.cmsgbox { margin-top: 14px; }
.crowhead { display: flex; align-items: flex-start; justify-content: space-between; gap: 14px; }
.crowhead > span { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.crowhead .pill { flex-shrink: 0; }
.gcard { padding: 0 22px; }
.gopen { padding-bottom: 16px; }
.grow { display: flex; flex-direction: column; gap: 4px; padding: 18px 0; }
.grow + .grow { border-top: 1px solid rgb(255 255 255 / .06); }
.grow b { font-weight: 600; }
.grow small { color: var(--muted); font-size: 13px; line-height: 1.45; }
.grow code, .gwarn code { font: 12.5px ui-monospace, SFMono-Regular, Menlo, monospace; color: var(--ink2); }
.gline { flex-direction: row; align-items: center; justify-content: space-between; gap: 18px; }
.gline > span { display: flex; flex-direction: column; gap: 4px; }
.gsel { width: 100%; margin: 10px 0 0; }
.gsel :deep(.selbtn) { width: 100%; height: 44px; padding: 0 14px; border-radius: 14px; font-size: 14px; font-weight: 500; }
.gsel :deep(.sellab) { flex: 1; min-width: 0; text-align: left; overflow: hidden; text-overflow: ellipsis; }
.gsel :deep(.selmenu) { left: 0; right: 0; max-width: none; max-height: 320px; transform-origin: 50% 0; }
.gsel :deep(.selopt) { height: 40px; font-size: 14px; }
.gsel :deep(.picksearch) { height: 40px; border-radius: 12px; }
.gnum { display: flex; align-items: center; gap: 10px; margin-top: 10px; color: var(--ink2); font-size: 13.5px; }
.gnum .field { flex: none; width: 96px; height: 40px; border-radius: 12px; }
.gwrite { position: relative; }
.gtext { display: block; width: 100%; min-height: 112px; margin-top: 10px; padding: 12px 14px; resize: vertical; border: 0; border-radius: 14px; background: var(--fill); box-shadow: var(--ring-raised); color: var(--ink); font: 13.5px/1.5 ui-monospace, SFMono-Regular, Menlo, monospace; outline: none; }
.gtext:focus { box-shadow: var(--ring-focus); background: var(--fill-hover); }
.gsuggest { left: 0; right: auto; min-width: 240px; transform-origin: 0 0; }
.gsuggest .selol { font: 13px ui-monospace, SFMono-Regular, Menlo, monospace; }
.gtools { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; margin-top: 10px; font-size: 13px; }
.gtools .m { margin-right: auto; }
.gtools a { gap: 6px; text-decoration: none; color: var(--ink); }
.gtype { display: inline-flex; align-items: center; gap: 5px; height: 24px; padding: 0 8px; border-radius: 8px; background: var(--fill); box-shadow: var(--ring-raised); color: var(--ink2); font-size: 12.5px; flex-shrink: 0; }
.gtype .ic { width: 13px; height: 13px; }
.cvars { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 12px; font-size: 12.5px; }
.cvar { padding: 2px 7px; border-radius: 7px; background: var(--fill); box-shadow: var(--ring-raised); }
.gwarn { display: flex; align-items: center; gap: 10px; margin: 12px 0 0; color: var(--ink2); font-size: 13.5px; }
.gwarn .ic { width: 16px; height: 16px; flex-shrink: 0; color: #f0b232; }
.gfoot { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; padding-top: 14px; border-top: 1px solid rgb(255 255 255 / .06); }
.gfoot > span { margin-right: auto; font-size: 13.5px; }
.gbad { color: var(--red); }
.glight { background: var(--ink); color: var(--page); box-shadow: inset 0 1px 0 rgb(255 255 255 / .6); }
.glight:hover:not(:disabled) { background: #fff; }
.citem .cwhen { margin-left: auto; }
.cjump { gap: 5px; text-decoration: none; color: var(--ink2); }
.cjump:hover { color: var(--ink); }
.cjump .ic { width: 13px; height: 13px; }
.ccontent { padding: 10px 14px 12px; border-top: 1px solid rgb(255 255 255 / .05); font-size: 14px; line-height: 1.55; color: var(--ink); white-space: pre-wrap; overflow-wrap: anywhere; }
.cauthor { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; padding: 10px 14px; border-top: 1px solid rgb(255 255 255 / .05); }
.cacts { display: flex; flex-wrap: wrap; gap: 8px; padding: 10px 14px 12px; border-top: 1px solid rgb(255 255 255 / .05); }
.cpager { display: flex; justify-content: center; padding: 14px 0 4px; }
.cpreview { margin: 10px 0 0; padding: 12px 14px; border-radius: 14px; background: var(--fill); box-shadow: var(--ring-raised); font-size: 13.5px; line-height: 1.5; white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
