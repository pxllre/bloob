<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { keep, peek } from '../cache.ts'
import { toast } from '../toast.ts'
import BASE_VARIABLES from '../variables.json'
import Icon from './Icon.vue'
import Modal from './Modal.vue'
import Pick, { type PickOption } from './Pick.vue'
import Select, { type SelectOption } from './Select.vue'
import Tabs from './Tabs.vue'

// /levels menu, roles, sync, cleanup, reset, setlevel, setxp and leaderboard
// (adore/commands/server/levels.py, commands/security/overview.py -> LevelsPanel).
type User = { id: string; name: string; avatar: string | null }
type Channel = { id: string; name: string; thread: boolean }
type Role = { id: string; name: string; color: number; assignable: boolean; reason: string | null }
type Reward = { level: number; roleId: string; roleName: string | null; roleColor: number; missing: boolean }
type Mode = 'context' | 'channel' | 'pm' | 'none'
type Config = {
  enabled: boolean
  multiplier: number
  messageMode: Mode
  message: string | null
  defaultMessage: string
  channelId: string | null
  stackRoles: boolean
  leaderboardTitle: string | null
}
type Data = {
  config: Config
  rewards: Reward[]
  maxRoles: number
  stats: { ranked: number; absent: number }
  channels: Channel[]
  roles: Role[]
  canManageRoles: boolean
}
type Entry = {
  rank: number
  user: User
  xp: number
  level: number
  xpInLevel: number
  xpNeeded: number
  inServer: boolean
}

const props = defineProps<{ guild: { id: string; name: string } }>()
const url = computed(() => `/api/guilds/${props.guild.id}/levels`)
const data = ref<Data | null>(peek<Data>(url.value))
const failed = ref(false)

const MAX_MESSAGE = 2000
const MAX_XP = 1_000_000_000
const LEVEL_VARS = ['level', 'xp', 'level.new_rank', 'level.user_xp']
const ALL_VARS = [...LEVEL_VARS, ...BASE_VARIABLES]
const KNOWN_DOTTED = new Set([...BASE_VARIABLES, 'level.new_rank', 'level.user_xp'])

const MODES: { key: Mode; label: string; desc: string }[] = [
  { key: 'context', label: 'Same channel', desc: 'Send in the channel where the member levelled up.' },
  { key: 'channel', label: 'Specific channel', desc: 'Send every level up message in one channel.' },
  { key: 'pm', label: 'By DM', desc: 'Direct message the member when they level up.' },
  { key: 'none', label: 'Off', desc: "Don't send level up messages." }
]
const MODE_LABELS: Record<Mode, string> = { context: 'Same channel', channel: 'Channel', pm: 'By DM', none: 'Messages off' }
const RATE_OPTIONS: SelectOption<number>[] = Array.from({ length: 10 }, (_, i) => ({ key: i + 1, label: `${i + 1}x` }))

const WHY: Record<string, string> = {
  admin_only: 'You need Administrator to change Levels.',
  bad_level: 'Level must be a number from 1 to 100.',
  bad_role: 'Pick a valid role first.'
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

const tab = ref<'settings' | 'message' | 'roles' | 'leaderboard'>('settings')
const TABS = computed(() => [
  { key: 'settings' as const, label: 'Settings' },
  { key: 'message' as const, label: 'Message' },
  { key: 'roles' as const, label: 'Roles', count: data.value?.rewards.length || undefined },
  { key: 'leaderboard' as const, label: 'Leaderboard', count: data.value?.stats.ranked || undefined }
])

// Level curve helpers (matches adore/utils/leveling.py: 10 * level^2)
const xpForLevel = (lvl: number) => (lvl <= 0 ? 0 : 10 * lvl * lvl)
const levelFromXp = (xp: number) => (xp <= 0 ? 0 : Math.floor(Math.sqrt(Math.floor(xp / 10))))

// ---- Settings tab ----
const channelName = (id: string | null) => {
  if (!id) return ''
  return data.value?.channels.find((c) => c.id === id)?.name ?? 'deleted-channel'
}
const hex = (n: number) => (n ? `#${n.toString(16).padStart(6, '0')}` : undefined)
const roleDotColor = (n: number) => (n ? `#${n.toString(16).padStart(6, '0')}` : 'var(--muted)')

const titleInput = ref('')
let syncedTitle: string | null | undefined = undefined
watch(
  () => data.value?.config.leaderboardTitle,
  (t) => {
    if (!data.value) return
    if (syncedTitle === undefined || (titleInput.value.trim() || null) === syncedTitle) {
      titleInput.value = t ?? ''
    }
    syncedTitle = t ?? null
  },
  { immediate: true }
)

async function saveSetting(patch: Record<string, unknown>, message: string) {
  const { ok, out } = await call('', 'PUT', patch)
  if (!ok) {
    toast.error("Couldn't save", reason(out))
    return false
  }
  await load()
  toast.success('Saved', message)
  return true
}

function saveTitle() {
  const cfg = data.value?.config
  if (!cfg) return
  const next = titleInput.value.trim() || null
  if (next === cfg.leaderboardTitle) {
    titleInput.value = cfg.leaderboardTitle ?? ''
    return
  }
  if (next && next.length > 100) {
    titleInput.value = cfg.leaderboardTitle ?? ''
    return toast.error("Couldn't save", 'Leaderboard name can be up to 100 characters.')
  }
  saveSetting({ leaderboardTitle: next }, next ? `Leaderboard renamed to "${next}".` : 'Leaderboard uses the default name again.')
}

// ---- Message tab ----
const draftMode = ref<Mode>('context')
const draftChannel = ref('')
const draftMessage = ref('')
let syncedMsg: { mode: Mode; channel: string; message: string } | null = null

watch(
  () => data.value?.config,
  (cfg) => {
    if (!cfg) return
    const unchanged =
      !syncedMsg ||
      (draftMode.value === syncedMsg.mode &&
        draftChannel.value === syncedMsg.channel &&
        draftMessage.value.trim() === syncedMsg.message)
    if (unchanged) {
      draftMode.value = cfg.messageMode
      draftChannel.value = cfg.channelId ?? ''
      draftMessage.value = cfg.message ?? ''
    }
    syncedMsg = { mode: cfg.messageMode, channel: cfg.channelId ?? '', message: cfg.message ?? '' }
  },
  { immediate: true, deep: true }
)

const messageDirty = computed(() => {
  const cfg = data.value?.config
  if (!cfg) return false
  return (
    draftMode.value !== cfg.messageMode ||
    (draftChannel.value || null) !== cfg.channelId ||
    (draftMessage.value.trim() || null) !== cfg.message
  )
})

const messageProblem = computed(() => {
  if (draftMode.value === 'channel' && !draftChannel.value) return 'Pick a channel for level up messages.'
  if (draftMessage.value.length > MAX_MESSAGE) return 'Messages can be up to 2,000 characters.'
  return ''
})

const effectiveScript = computed(() => draftMessage.value.trim() || data.value?.config.defaultMessage || '')
const messageType = computed(() => {
  const s = effectiveScript.value.trimStart()
  return s.startsWith('{embed}') ? { label: 'Embed', icon: 'square' } : s.startsWith('{container}') ? { label: 'Container', icon: 'square' } : { label: 'Text', icon: 'message' }
})
const unknownVariables = computed(() =>
  [...new Set([...draftMessage.value.matchAll(/\{([a-z_]+(?:\.[a-z_]+)+)\}/gi)].map((m) => m[1]))].filter((v) => !KNOWN_DOTTED.has(v)).slice(0, 3)
)
const braced = (v: string) => `{${v}}`

const channelOptions = computed<PickOption[]>(() => {
  const opts: PickOption[] = (data.value?.channels ?? []).map((ch) => ({
    key: ch.id,
    label: `#${ch.name}`,
    meta: ch.thread ? 'Thread' : undefined
  }))
  if (draftChannel.value && !opts.some((o) => o.key === draftChannel.value)) {
    opts.unshift({ key: draftChannel.value, label: 'Deleted channel' })
  }
  return opts
})

// Variable autocomplete on `{`
const messageBox = ref<HTMLTextAreaElement>()
const suggest = ref<{ el: HTMLTextAreaElement; start: number; items: string[]; index: number } | null>(null)
function onMessageType(e: Event) {
  const el = e.target as HTMLTextAreaElement
  const before = el.value.slice(0, el.selectionStart)
  const m = /\{([a-z_.]*)$/i.exec(before)
  if (!m) return (suggest.value = null)
  const q = m[1].toLowerCase()
  const items = ALL_VARS.filter((v) => v.includes(q)).sort((a, b) => Number(!a.startsWith(q)) - Number(!b.startsWith(q))).slice(0, 8)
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
function appendVar(name: string) {
  const el = messageBox.value
  const text = `{${name}}`
  if (!el) {
    draftMessage.value += text
    return
  }
  const start = el.selectionStart ?? draftMessage.value.length
  const end = el.selectionEnd ?? start
  draftMessage.value = draftMessage.value.slice(0, start) + text + draftMessage.value.slice(end)
  nextTick(() => {
    el.focus()
    el.setSelectionRange(start + text.length, start + text.length)
  })
}

const savingMessage = ref(false)
async function saveMessageConfig() {
  if (messageProblem.value) return
  savingMessage.value = true
  const ok = await saveSetting(
    {
      messageMode: draftMode.value,
      channelId: draftChannel.value || null,
      message: draftMessage.value.trim() || null
    },
    'Level up message settings saved.'
  )
  savingMessage.value = false
  if (ok && data.value) {
    draftMode.value = data.value.config.messageMode
    draftChannel.value = data.value.config.channelId ?? ''
    draftMessage.value = data.value.config.message ?? ''
  }
}
function discardMessage() {
  if (!data.value) return
  draftMode.value = data.value.config.messageMode
  draftChannel.value = data.value.config.channelId ?? ''
  draftMessage.value = data.value.config.message ?? ''
}
async function useDefaultMessage() {
  savingMessage.value = true
  const ok = await saveSetting({ message: null }, 'Level up messages use the default text again.')
  savingMessage.value = false
  if (ok) draftMessage.value = ''
}
function loadDefaultIntoEditor() {
  if (data.value) draftMessage.value = data.value.config.defaultMessage
}

const previewing = ref(false)
async function previewMessage() {
  if (draftMessage.value.length > MAX_MESSAGE) return
  previewing.value = true
  const { ok, out } = await call('/preview', 'POST', { message: draftMessage.value.trim() || null })
  previewing.value = false
  if (!ok) return toast.error("Couldn't send preview", reason(out))
  toast.success('Preview sent', 'Check your DMs from bloob.')
}

// ---- Level roles tab ----
const busy = ref(false)
const addingRole = ref<{ roleId: string; level: string } | null>(null)
const assignableRoleOptions = computed<PickOption[]>(() => {
  const used = new Set((data.value?.rewards ?? []).map((r) => r.roleId))
  return (data.value?.roles ?? [])
    .filter((r) => r.assignable && !used.has(r.id))
    .map((r) => ({ key: r.id, label: r.name, color: hex(r.color) }))
})
const hiddenRolesCount = computed(() => (data.value?.roles ?? []).filter((r) => !r.assignable).length)
const addingRoleLevelNum = computed(() => {
  const n = Number(addingRole.value?.level ?? '')
  return Number.isInteger(n) && n >= 1 && n <= 100 ? n : null
})

function openAddRole() {
  addingRole.value = { roleId: '', level: '' }
}
async function submitAddRole() {
  const f = addingRole.value
  if (!f || !f.roleId) return
  const lvl = Number(f.level.trim())
  if (!Number.isInteger(lvl) || lvl < 1 || lvl > 100) return toast.error("Couldn't add role", WHY.bad_level)
  busy.value = true
  const { ok, out } = await call('/roles', 'POST', { action: 'add', roleId: f.roleId, level: lvl })
  busy.value = false
  if (!ok) return toast.error("Couldn't add role", reason(out))
  addingRole.value = null
  toast.success('Saved', `@${out?.role ?? 'Role'} is awarded at Level ${lvl}.`)
  await load()
}
async function removeRole(r: Reward) {
  const { ok, out } = await call('/roles', 'POST', { action: 'remove', level: r.level })
  if (!ok) return toast.error("Couldn't remove role", reason(out))
  data.value!.rewards = data.value!.rewards.filter((x) => x.level !== r.level)
  remember()
  toast.success('Removed', `Level ${r.level} no longer gives a role.`)
}

// ---- Maintenance actions (/levels sync, /levels cleanup, /levels reset) ----
const syncingRoles = ref(false)
async function syncRoles() {
  syncingRoles.value = true
  toast.info('Syncing level roles', 'bloob is checking every member. This can take a moment.')
  const { ok, out } = await call('/sync', 'POST', {})
  syncingRoles.value = false
  if (!ok) return toast.error("Couldn't sync roles", reason(out))
  const n = Number(out?.synced ?? 0)
  toast.success('Synced', n ? `Updated level roles for ${n} member${n === 1 ? '' : 's'}.` : 'Everyone already has their level roles.')
}

const confirmingCleanup = ref(false)
async function runCleanup() {
  busy.value = true
  const { ok, out } = await call('/cleanup', 'POST', {})
  busy.value = false
  if (!ok) return toast.error("Couldn't clean up", reason(out))
  confirmingCleanup.value = false
  const n = Number(out?.removed ?? 0)
  toast.success('Cleaned up', n ? `Removed XP for ${n} member${n === 1 ? '' : 's'} who left.` : 'No absent members had XP to remove.')
  await load()
  if (entries.value !== null) loadLeaderboard()
}

const confirmingReset = ref(false)
async function runReset() {
  busy.value = true
  const { ok, out } = await call('/reset', 'POST', {})
  busy.value = false
  if (!ok) return toast.error("Couldn't reset", reason(out))
  confirmingReset.value = false
  const n = Number(out?.count ?? 0)
  toast.success('Reset', `Cleared leveling data for ${n} member${n === 1 ? '' : 's'}.`)
  await load()
  if (entries.value !== null) loadLeaderboard()
}

// ---- Leaderboard & setlevel / setxp ----
const entries = ref<Entry[] | null>(null)
const loadingBoard = ref(false)
const boardQuery = ref('')
let boardTimer = 0

async function loadLeaderboard() {
  loadingBoard.value = true
  const qs = boardQuery.value.trim() ? `?q=${encodeURIComponent(boardQuery.value.trim())}` : ''
  const res = await fetch(`${url.value}/leaderboard${qs}`).catch(() => null)
  loadingBoard.value = false
  if (!res?.ok) return toast.error("Couldn't load leaderboard", OFFLINE)
  const body = (await res.json()) as { entries: Entry[]; total: number; absent: number }
  entries.value = body.entries
  if (data.value) {
    data.value.stats = { ranked: body.total, absent: body.absent }
    remember()
  }
}
watch(tab, (t) => {
  if (t === 'leaderboard' && entries.value === null) loadLeaderboard()
})
watch(boardQuery, () => {
  if (tab.value !== 'leaderboard') return
  clearTimeout(boardTimer)
  boardTimer = window.setTimeout(loadLeaderboard, 250)
})

const editingMember = ref<{ user: User | null; locked: boolean; mode: 'level' | 'xp'; level: string; xp: string } | null>(null)
const memberSearch = ref('')
const foundMembers = ref<User[]>([])
let memberTimer = 0
async function findMembers() {
  const q = memberSearch.value.trim()
  const res = await fetch(`/api/guilds/${props.guild.id}/members${q ? `?q=${encodeURIComponent(q)}` : ''}`).catch(() => null)
  const body = res?.ok ? ((await res.json()) as { members: { user: User; inServer: boolean }[] }) : null
  foundMembers.value = (body?.members ?? []).filter((m) => m.inServer).slice(0, 6).map((m) => m.user)
}
watch(memberSearch, () => {
  clearTimeout(memberTimer)
  memberTimer = window.setTimeout(findMembers, 250)
})

function openSetMember(entry?: Entry) {
  if (entry) {
    editingMember.value = { user: entry.user, locked: true, mode: 'level', level: String(entry.level), xp: String(entry.xp) }
  } else {
    editingMember.value = { user: null, locked: false, mode: 'level', level: '1', xp: '10' }
    memberSearch.value = ''
    findMembers()
  }
}

const previewEdit = computed(() => {
  const m = editingMember.value
  if (!m) return ''
  if (m.mode === 'level') {
    const lvl = Number(m.level.trim())
    if (!m.level.trim() || !Number.isInteger(lvl) || lvl < 0 || lvl > 100) return 'Enter a level from 0 to 100.'
    return `Sets XP to ${count.format(xpForLevel(lvl))} and updates their level roles.`
  }
  const xp = Number(m.xp.trim())
  if (!m.xp.trim() || !Number.isInteger(xp) || xp < 0 || xp > MAX_XP) return `Enter an XP value from 0 to ${count.format(MAX_XP)}.`
  const lvl = levelFromXp(xp)
  const into = xp - xpForLevel(lvl)
  const need = xpForLevel(lvl + 1) - xpForLevel(lvl)
  return `Level ${lvl} (${count.format(into)} / ${count.format(need)} XP toward Level ${lvl + 1}). Updates their level roles.`
})

const canSubmitMember = computed(() => {
  const m = editingMember.value
  if (!m || !m.user) return false
  if (m.mode === 'level') {
    const n = Number(m.level.trim())
    return !!m.level.trim() && Number.isInteger(n) && n >= 0 && n <= 100
  }
  const n = Number(m.xp.trim())
  return !!m.xp.trim() && Number.isInteger(n) && n >= 0 && n <= MAX_XP
})

async function submitSetMember() {
  const m = editingMember.value
  if (!m || !m.user || !canSubmitMember.value) return
  const payload = m.mode === 'level' ? { userId: m.user.id, level: Number(m.level.trim()) } : { userId: m.user.id, xp: Number(m.xp.trim()) }
  busy.value = true
  const { ok, out } = await call('/member', 'POST', payload)
  busy.value = false
  if (!ok) return toast.error("Couldn't update member", reason(out))
  editingMember.value = null
  toast.success('Saved', `${out?.name ?? m.user.name} is now Level ${out?.level} (${count.format(Number(out?.xp ?? 0))} XP).`)
  await Promise.all([load(), loadLeaderboard()])
}

const avatar = (u: User) =>
  u.avatar ? `https://cdn.discordapp.com/avatars/${u.id}/${u.avatar}.webp?size=64` : `https://cdn.discordapp.com/embed/avatars/${Number((BigInt(u.id) >> 22n) % 6n)}.png`
const count = new Intl.NumberFormat('en')
</script>

<template>
  <section class="intro">
    <div class="head">
      <div>
        <h1>Levels</h1>
        <p class="m">Level up messages, XP rate, level roles and server leaderboard.</p>
      </div>
      <Tabs v-model="tab" :options="TABS" />
    </div>
    <hr />
  </section>

  <p v-if="failed" class="err">Couldn't load Levels. bloob might be offline — refresh to try again.</p>
  <div v-else-if="!data" class="box sk sk-box" style="height: 320px" />

  <!-- Settings tab -->
  <template v-else-if="tab === 'settings'">
    <div class="box shero">
      <span class="sicon" :class="{ on: data.config.enabled }"><Icon name="levels" /></span>
      <div class="stext">
        <strong>Leveling is {{ data.config.enabled ? 'on' : 'off' }}</strong>
        <p class="m">
          {{
            data.config.enabled
              ? `Members earn XP at ${data.config.multiplier}x rate by chatting.`
              : 'Turn it on to start tracking XP, levels and reward roles.'
          }}
        </p>
        <div class="schips">
          <span class="cbadge soft">{{ data.config.multiplier }}x XP</span>
          <span v-if="data.rewards.length" class="cbadge soft">{{ data.rewards.length }} level role{{ data.rewards.length === 1 ? '' : 's' }}</span>
          <span v-if="data.stats.ranked" class="cbadge soft">{{ count.format(data.stats.ranked) }} ranked</span>
          <span class="cbadge soft">
            {{ data.config.messageMode === 'channel' && data.config.channelId ? `#${channelName(data.config.channelId)}` : MODE_LABELS[data.config.messageMode] }}
          </span>
        </div>
      </div>
      <button
        type="button"
        role="switch"
        class="switch"
        :aria-checked="data.config.enabled"
        aria-label="Enable leveling"
        @click="saveSetting({ enabled: !data.config.enabled }, data.config.enabled ? 'Leveling turned off.' : 'Leveling turned on.')"
      />
    </div>

    <h2 class="shead lsec">General</h2>
    <div class="box gcard gopen">
      <div class="grow gline">
        <span>
          <b>XP rate</b>
          <small>How many times faster members earn XP from chatting (1x to 10x).</small>
        </span>
        <Select
          :model-value="data.config.multiplier"
          :options="RATE_OPTIONS"
          label="XP rate"
          @update:model-value="saveSetting({ multiplier: $event }, `XP rate set to ${$event}x.`)"
        />
      </div>
      <div class="grow gline">
        <span>
          <b>Stack level roles</b>
          <small>{{ data.config.stackRoles ? 'Members keep all previous level roles as they level up.' : 'Members only keep the highest level role they have reached.' }}</small>
        </span>
        <button
          type="button"
          role="switch"
          class="switch"
          :aria-checked="data.config.stackRoles"
          aria-label="Stack level roles"
          @click="saveSetting({ stackRoles: !data.config.stackRoles }, data.config.stackRoles ? 'Level roles no longer stack.' : 'Level roles stack now.')"
        />
      </div>
      <div class="grow">
        <b>Leaderboard name</b>
        <small>Custom heading for /levels leaderboard. Leave empty for "Level leaderboard".</small>
        <input
          v-model="titleInput"
          class="field lfield"
          maxlength="100"
          placeholder="Level leaderboard"
          aria-label="Leaderboard name"
          @blur="saveTitle"
          @keydown.enter="($event.target as HTMLInputElement).blur()"
        />
      </div>
    </div>

    <h2 class="shead lsec">Maintenance</h2>
    <div class="box gcard gopen">
      <div class="grow gline">
        <span>
          <b>Sync level roles</b>
          <small>
            {{
              !data.canManageRoles
                ? 'bloob needs Manage Roles to sync level roles.'
                : !data.rewards.length
                  ? 'Add at least one level role in the Roles tab first.'
                  : 'Give every member any level roles they have already earned.'
            }}
          </small>
        </span>
        <button
          type="button"
          class="pill sm"
          :disabled="!data.config.enabled || !data.rewards.length || !data.canManageRoles || syncingRoles"
          @click="syncRoles"
        >
          {{ syncingRoles ? 'Syncing…' : 'Sync roles' }}
        </button>
      </div>
      <div class="grow gline">
        <span>
          <b>Clean up absent members</b>
          <small>
            {{
              data.stats.absent
                ? `${count.format(data.stats.absent)} ranked member${data.stats.absent === 1 ? '' : 's'} left the server. Remove their XP from the leaderboard.`
                : 'Everyone on the leaderboard is still in the server.'
            }}
          </small>
        </span>
        <button
          type="button"
          class="pill sm"
          :disabled="!data.config.enabled || !data.stats.absent"
          @click="confirmingCleanup = true"
        >
          Clean up
        </button>
      </div>
      <div class="grow gline">
        <span>
          <b>Reset all XP</b>
          <small>Permanently clear every member's level and XP in {{ guild.name }}.</small>
        </span>
        <button
          type="button"
          class="pill sm dangerpill"
          :disabled="!data.config.enabled || !data.stats.ranked"
          @click="confirmingReset = true"
        >
          Reset all
        </button>
      </div>
    </div>
  </template>

  <!-- Message tab -->
  <template v-else-if="tab === 'message'">
    <p class="m slead">Choose where level up messages go and customize what bloob says.</p>
    <div class="box gcard gopen lmsgbox">
      <div class="grow">
        <b>Send to</b>
        <small>Where the message goes when someone levels up.</small>
        <div class="radios lmodes">
          <button
            v-for="m in MODES"
            :key="m.key"
            type="button"
            class="radio"
            :class="{ on: draftMode === m.key }"
            @click="draftMode = m.key"
          >
            <span><b>{{ m.label }}</b><small>{{ m.desc }}</small></span>
          </button>
        </div>
      </div>

      <div v-if="draftMode === 'channel'" class="grow">
        <b>Channel</b>
        <small>Where all level up messages will be posted.</small>
        <Pick v-model="draftChannel" :options="channelOptions" placeholder="Pick a channel" search="Search channels" label="Level up channel" class="gsel" />
      </div>

      <div v-if="draftMode !== 'none'" class="grow">
        <b>Level up message</b>
        <small>Supports <code>{container}</code>, <code>{embed}</code> or plain text. Leave empty for the default. Type <code>{</code> for variables.</small>
        <div class="gwrite">
          <textarea
            ref="messageBox"
            v-model="draftMessage"
            class="gtext"
            :placeholder="data.config.defaultMessage"
            :maxlength="MAX_MESSAGE"
            rows="5"
            aria-label="Level up message"
            spellcheck="false"
            @input="onMessageType"
            @click="onMessageType"
            @keydown="onMessageKey"
            @blur="suggest = null"
          />
          <Transition name="selmenu">
            <div v-if="suggest" class="selmenu gsuggest" role="listbox" aria-label="Variables">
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
          <a class="pill sm" href="https://docs.bloob.lol/resources/scripting/variables" target="_blank" rel="noopener">Variables</a>
          <a class="pill sm" href="https://embed.bloob.lol" target="_blank" rel="noopener">Embed builder<Icon name="link" /></a>
        </div>
        <div class="lvars">
          <span class="m">Level variables:</span>
          <button v-for="v in LEVEL_VARS" :key="v" type="button" class="lvar" @click="appendVar(v)">{{ braced(v) }}</button>
        </div>
        <p v-for="v in unknownVariables" :key="v" class="gwarn">
          <Icon name="alert" />
          <span><code>{{ braced(v) }}</code> isn't a bloob variable, so it shows as plain text.</span>
        </p>
      </div>

      <div class="gfoot">
        <span v-if="messageDirty && messageProblem" class="gbad">{{ messageProblem }}</span>
        <span v-else class="m">{{ messageDirty ? 'Unsaved changes' : data.config.message ? 'Custom message' : 'Using default' }}</span>
        <button v-if="data.config.message && draftMode !== 'none'" type="button" class="pill sm" :disabled="savingMessage" @click="useDefaultMessage">Use default</button>
        <button v-if="draftMode !== 'none'" type="button" class="pill sm" :disabled="previewing || draftMessage.length > MAX_MESSAGE" @click="previewMessage">{{ previewing ? 'Sending…' : 'Preview in DM' }}</button>
        <button type="button" class="pill sm" :disabled="savingMessage || !messageDirty" @click="discardMessage">Discard</button>
        <button type="button" class="pill sm glight" :disabled="savingMessage || !messageDirty || !!messageProblem" @click="saveMessageConfig">{{ savingMessage ? 'Saving…' : 'Save changes' }}</button>
      </div>
    </div>
  </template>

  <!-- Level roles tab -->
  <template v-else-if="tab === 'roles'">
    <p class="m slead">Members automatically earn these roles when they reach each level.{{ data.config.stackRoles ? ' Previous roles stay on.' : ' Only the highest reached role stays on.' }}</p>
    <div class="shead spread">
      <h2>Level roles <span class="hcount">{{ data.rewards.length }}/{{ data.maxRoles }}</span></h2>
      <div class="sheadend">
        <button
          v-if="data.rewards.length && data.config.enabled"
          type="button"
          class="pill sm"
          :disabled="!data.canManageRoles || syncingRoles"
          @click="syncRoles"
        >
          {{ syncingRoles ? 'Syncing…' : 'Sync roles' }}
        </button>
        <button
          type="button"
          class="pill sm light"
          :disabled="data.rewards.length >= data.maxRoles"
          @click="openAddRole"
        >
          <Icon name="plus" />Add role
        </button>
      </div>
    </div>

    <div v-if="data.rewards.length" class="box stable">
      <div class="sthead fcols3"><span>Level</span><span>Role</span><span /></div>
      <div v-for="r in data.rewards" :key="r.level" class="strow static fcols3">
        <span class="sname">
          <b>Level {{ r.level }}</b>
          <small>{{ count.format(xpForLevel(r.level)) }} XP</small>
        </span>
        <span>
          <span class="chip">
            <i :style="{ background: roleDotColor(r.roleColor) }" />
            {{ r.missing ? 'Deleted role' : r.roleName }}
          </span>
        </span>
        <span class="scell">
          <button type="button" class="rowx" :aria-label="`Remove level ${r.level} role`" @click="removeRole(r)">×</button>
        </span>
      </div>
    </div>
    <div v-else class="box empty">
      <span class="eicon"><Icon name="shielduser" /></span>
      <strong>No level roles</strong>
      <p class="m">Reward active members with roles as they level up.</p>
    </div>
  </template>

  <!-- Leaderboard tab -->
  <template v-else-if="tab === 'leaderboard'">
    <div class="shead spread">
      <h2>{{ data.config.leaderboardTitle || 'Level leaderboard' }} <span class="hcount">{{ count.format(data.stats.ranked) }}</span></h2>
      <div class="sheadend">
        <button
          v-if="data.stats.absent && data.config.enabled"
          type="button"
          class="pill sm"
          @click="confirmingCleanup = true"
        >
          Clean up ({{ data.stats.absent }})
        </button>
        <button
          type="button"
          class="pill sm light"
          :disabled="!data.config.enabled"
          @click="openSetMember()"
        >
          <Icon name="pencil" />Set level / XP
        </button>
      </div>
    </div>

    <div class="filterbar">
      <label class="find search">
        <Icon name="search" />
        <input v-model="boardQuery" placeholder="Search by username or user ID" aria-label="Search leaderboard" @keydown.esc="boardQuery = ''" />
      </label>
    </div>

    <div v-if="entries === null" class="box sk sk-box" style="height: 280px; margin-top: 14px" />
    <div v-else-if="entries.length" class="box stable lboard" :class="{ busy: loadingBoard }">
      <div class="sthead lbcols"><span>#</span><span>Member</span><span>Progress</span><span>Total XP</span><span /></div>
      <div v-for="e in entries" :key="e.user.id" class="strow static lbcols">
        <span class="lbrank">{{ e.rank }}</span>
        <span class="lbwho">
          <RouterLink :to="`/server/${guild.id}/members/${e.user.id}`" class="userlink">
            <img :src="avatar(e.user)" alt="" /><b>{{ e.user.name }}</b>
          </RouterLink>
          <span v-if="!e.inServer" class="cbadge soft">Left</span>
        </span>
        <span class="lbprog">
          <span class="lbprogtop">
            <b>Level {{ e.level }}</b>
            <small>{{ count.format(e.xpInLevel) }} / {{ count.format(e.xpNeeded) }}</small>
          </span>
          <span class="lbbar"><i :style="{ width: `${Math.min(100, Math.round((e.xpInLevel / Math.max(1, e.xpNeeded)) * 100))}%` }" /></span>
        </span>
        <span class="scell lbxp">{{ count.format(e.xp) }} XP</span>
        <span class="scell">
          <button
            v-if="e.inServer && data.config.enabled"
            type="button"
            class="iconbtn lbedit"
            :aria-label="`Edit ${e.user.name}'s level`"
            @click="openSetMember(e)"
          >
            <Icon name="pencil" />
          </button>
        </span>
      </div>
    </div>
    <div v-else class="box empty" style="margin-top: 14px">
      <span class="eicon"><Icon name="levels" /></span>
      <strong>{{ boardQuery.trim() ? 'No matching members' : 'No one has earned XP yet' }}</strong>
      <p class="m">{{ boardQuery.trim() ? 'Try another username or user ID.' : data.config.enabled ? 'Members appear here as they chat.' : 'Turn leveling on in Settings to start tracking XP.' }}</p>
    </div>
  </template>

  <!-- Add Level Role Modal -->
  <Modal
    v-if="addingRole"
    title="Add a level role"
    sub="Members earn this role when they reach the level."
    action="Add role"
    :busy="busy"
    :disabled="!addingRole.roleId || !addingRoleLevelNum"
    @close="addingRole = null"
    @submit="submitAddRole"
  >
    <span class="dlglabel">Role</span>
    <Pick v-model="addingRole.roleId" :options="assignableRoleOptions" placeholder="Pick a role" search="Search roles" label="Level role" />
    <p v-if="hiddenRolesCount" class="m dlgnote">
      Roles managed by integrations, above bloob's highest role, or with dangerous permissions can't be assigned.
    </p>
    <span class="dlglabel">Level</span>
    <input
      v-model="addingRole.level"
      class="field dlgsearch"
      inputmode="numeric"
      maxlength="3"
      placeholder="1 to 100"
      aria-label="Required level"
    />
    <p v-if="addingRoleLevelNum" class="m dlgnote">Requires {{ count.format(xpForLevel(addingRoleLevelNum)) }} total XP.</p>
  </Modal>

  <!-- Set Member Level / XP Modal -->
  <Modal
    v-if="editingMember"
    :title="editingMember.locked && editingMember.user ? `Edit ${editingMember.user.name}` : 'Set member level or XP'"
    sub="Updates their XP immediately and adjusts their level roles."
    action="Save"
    :busy="busy"
    :disabled="!canSubmitMember"
    @close="editingMember = null"
    @submit="submitSetMember"
  >
    <template v-if="!editingMember.locked">
      <span class="dlglabel">Member</span>
      <div v-if="editingMember.user" class="dlgpicked">
        <span class="userlink"><img :src="avatar(editingMember.user)" alt="" /><b>{{ editingMember.user.name }}</b></span>
        <button type="button" class="rowx" aria-label="Pick someone else" @click="editingMember.user = null">×</button>
      </div>
      <div v-else class="dlgfind">
        <label class="picksearch"><Icon name="search" /><input v-model="memberSearch" placeholder="Type a name or user ID to find a member" aria-label="Search members" autofocus /></label>
        <div class="dlgfound">
          <button v-for="u in foundMembers" :key="u.id" type="button" class="pickrow" @click="editingMember.user = u"><img :src="avatar(u)" alt="" />{{ u.name }}</button>
          <p v-if="!foundMembers.length" class="m pnone">No members found.</p>
        </div>
      </div>
    </template>

    <div class="lmodetabs">
      <Tabs
        v-model="editingMember.mode"
        :options="[
          { key: 'level', label: 'Set level' },
          { key: 'xp', label: 'Set XP' }
        ]"
      />
    </div>

    <template v-if="editingMember.mode === 'level'">
      <span class="dlglabel">Level</span>
      <input v-model="editingMember.level" class="field dlgsearch" inputmode="numeric" maxlength="3" placeholder="0 to 100" aria-label="Level" autofocus />
    </template>
    <template v-else>
      <span class="dlglabel">Total XP</span>
      <input v-model="editingMember.xp" class="field dlgsearch" inputmode="numeric" maxlength="10" placeholder="0 or more" aria-label="Total XP" autofocus />
    </template>
    <p class="m dlgnote">{{ previewEdit }}</p>
  </Modal>

  <!-- Cleanup Confirmation Modal -->
  <Modal
    v-if="confirmingCleanup"
    title="Clean up absent members"
    :sub="`Remove XP for ${count.format(data?.stats.absent ?? 0)} member${data?.stats.absent === 1 ? '' : 's'} who left ${guild.name}?`"
    action="Clean up"
    :busy="busy"
    @close="confirmingCleanup = false"
    @submit="runCleanup"
  >
    <p class="m dlgnote">Members still in the server keep their levels and XP.</p>
  </Modal>

  <!-- Reset Confirmation Modal -->
  <Modal
    v-if="confirmingReset"
    title="Reset all leveling data"
    :sub="`Clear every member's level and XP in ${guild.name}?`"
    action="Reset all XP"
    danger
    :busy="busy"
    @close="confirmingReset = false"
    @submit="runReset"
  >
    <p class="m dlgnote">This removes XP for {{ count.format(data?.stats.ranked ?? 0) }} ranked member{{ data?.stats.ranked === 1 ? '' : 's' }} and cannot be undone. Level roles and settings stay untouched.</p>
  </Modal>
</template>

<style scoped>
.lsec { margin-top: 26px; }
.lmsgbox { margin-top: 14px; }
.lmodes { margin-top: 10px; }
.lfield { flex: none; width: 100%; height: 42px; margin-top: 10px; border-radius: 14px; }
.gcard { padding: 0 22px; }
.gopen { padding-bottom: 16px; }
.grow { display: flex; flex-direction: column; gap: 4px; padding: 18px 0; }
.grow + .grow { border-top: 1px solid rgb(255 255 255 / .06); }
.grow b { font-weight: 600; }
.grow small { color: var(--muted); font-size: 13px; line-height: 1.45; }
.grow code, .gwarn code { font: 12.5px ui-monospace, SFMono-Regular, Menlo, monospace; color: var(--ink2); }
.gline { flex-direction: row; align-items: center; justify-content: space-between; gap: 18px; }
.gline > span { display: flex; flex-direction: column; gap: 4px; }
.gline .pill { flex-shrink: 0; }
.gsel { width: 100%; margin: 10px 0 0; }
.gsel :deep(.selbtn) { width: 100%; height: 44px; padding: 0 14px; border-radius: 14px; font-size: 14px; font-weight: 500; }
.gsel :deep(.sellab) { flex: 1; min-width: 0; text-align: left; overflow: hidden; text-overflow: ellipsis; }
.gsel :deep(.selmenu) { left: 0; right: 0; max-width: none; max-height: 320px; transform-origin: 50% 0; }
.gsel :deep(.selopt) { height: 40px; font-size: 14px; }
.gsel :deep(.picksearch) { height: 40px; border-radius: 12px; }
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
.lvars { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 12px; font-size: 12.5px; }
.lvar { padding: 3px 8px; border: 0; border-radius: 7px; background: var(--fill); box-shadow: var(--ring-raised); color: var(--ink2); font: 12.5px ui-monospace, SFMono-Regular, Menlo, monospace; cursor: pointer; transition: background-color .14s, color .14s; }
.lvar:hover { background: var(--fill-hover); color: var(--ink); }
.gwarn { display: flex; align-items: center; gap: 10px; margin: 12px 0 0; color: var(--ink2); font-size: 13.5px; }
.gwarn .ic { width: 16px; height: 16px; flex-shrink: 0; color: #f0b232; }
.gfoot { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; padding-top: 14px; border-top: 1px solid rgb(255 255 255 / .06); }
.gfoot > span { margin-right: auto; font-size: 13.5px; }
.gbad { color: var(--red); }
.glight { background: var(--ink); color: var(--page); box-shadow: inset 0 1px 0 rgb(255 255 255 / .6); }
.glight:hover:not(:disabled) { background: #fff; }
.lboard { margin-top: 14px; transition: opacity .15s; }
.lboard.busy { opacity: .65; }
.sthead.lbcols, .strow.lbcols { grid-template-columns: 54px minmax(0, 1.5fr) minmax(0, 1.2fr) 110px 40px; }
.lbrank { color: var(--muted); font-size: 12.5px; font-variant-numeric: tabular-nums; }
.sthead.lbcols > :nth-child(4), .strow.lbcols > :nth-child(4) { justify-self: end; }
.lbwho { display: flex; align-items: center; gap: 8px; min-width: 0; }
.lbprog { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.lbprogtop { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; font-size: 13px; }
.lbprogtop b { font-weight: 600; }
.lbprogtop small { color: var(--muted); font-size: 12px; font-variant-numeric: tabular-nums; }
.lbbar { height: 5px; border-radius: 999px; background: rgb(255 255 255 / .08); overflow: hidden; }
.lbbar i { display: block; height: 100%; border-radius: 999px; background: rgb(255 255 255 / .55); }
.lbxp { font-variant-numeric: tabular-nums; color: var(--ink2); font-size: 13.5px; }
.lbedit { width: 32px; height: 32px; }
.lbedit .ic { width: 15px; height: 15px; }
.lmodetabs { margin-top: 16px; }
@media (max-width: 700px) {
  .strow.lbcols { grid-template-columns: 44px minmax(0, 1fr) auto 36px; }
  .strow.lbcols > :nth-child(4) { display: none; }
}
</style>
