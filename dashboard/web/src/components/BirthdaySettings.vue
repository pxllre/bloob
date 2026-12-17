<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  BIRTHDAY_VARIABLES,
  BIRTHDAY_VARIABLE_INFO,
  DAYS_IN_MONTH,
  MONTHS,
  computeCountdown,
  formatBirthdayDate,
  formatIsoDate
} from '../birthday.ts'
import { keep, peek } from '../cache.ts'
import { me } from '../session.ts'
import { toast } from '../toast.ts'
import VARIABLES from '../variables.json'
import Icon from './Icon.vue'
import Pick, { type PickOption } from './Pick.vue'
import Select, { type SelectOption } from './Select.vue'
import Tabs from './Tabs.vue'

// /birthday menu, /birthday enable|disable, /birthday channel, /birthday role, /birthday message,
// /birthday list, /birthday view, and /birthday set|remove (adore/commands/information/profile/birthday.py,
// commands/security/overview.py -> BirthdayPanel, services/birthday.py).
type User = { id: string; name: string; avatar: string | null; guildAvatar?: string | null }
type Channel = { id: string; name: string; thread: boolean; canSend?: boolean; canEmbed?: boolean }
type Role = {
  id: string
  name: string
  color: number
  assignable?: boolean
  reason?: string | null
  dangerousPerms?: string[]
}
type ActiveGrant = { id: number; user: User; roleId: string; expiresAt: string; createdAt?: string }
type RecentCelebration = { user: User; celebratedOn: string }
type MyBirthday = { month: number; day: number; timezone: string | null }
type RawBirthday = { user: User; month: number; day: number; timezone: string | null }
type Config = {
  enabled: boolean
  channelId: string | null
  roleId: string | null
  message: string | null
  defaultMessage: string
  allowMentions: boolean
}
type Data = {
  config: Config
  bot?: { online: boolean; canManageRoles: boolean | null }
  stats: { celebrated: number }
  activeGrants: ActiveGrant[]
  recentCelebrations?: RecentCelebration[]
  myBirthday: MyBirthday | null
  myTimezone?: string | null
  channels: Channel[]
  roles: Role[]
}

const props = defineProps<{ guild: { id: string; name: string; manage?: boolean } }>()
const canManage = computed(() => props.guild.manage !== false)
const baseUrl = computed(() => `/api/guilds/${props.guild.id}/birthdays`)
const configUrl = computed(() => `${baseUrl.value}/config`)

type BirthdaysResponse = { birthdays: RawBirthday[]; myBirthday?: MyBirthday | null; myTimezone?: string | null }
const data = ref<Data | null>(canManage.value ? peek<Data>(configUrl.value) : null)
const failed = ref(false)
const cachedList = peek<BirthdaysResponse>(baseUrl.value)
const rawBirthdays = ref<RawBirthday[] | null>(cachedList?.birthdays ?? null)
const memberBirthday = ref<MyBirthday | null>(cachedList?.myBirthday ?? null)
const memberTimezone = ref<string | null>(cachedList?.myTimezone ?? cachedList?.myBirthday?.timezone ?? null)
const loadingList = ref(false)
const now = ref(Date.now())
let timer = 0

const MAX_MESSAGE = 2000
const ALL_VARIABLES = [...BIRTHDAY_VARIABLES, ...VARIABLES]
const KNOWN_VARS = new Set(ALL_VARIABLES)
const SCRIPT_TAGS = new Set(['embed', 'container', 'silent', 'nopreviews', 'spoiler'])

const WHY: Record<string, string> = {
  no_channel: 'Set a birthday channel first.',
  bad_channel: "bloob can't find that channel anymore.",
  bad_role: "bloob can't find that role anymore.",
  too_long: 'Messages can be up to 2,000 characters.',
  bad_date: 'Pick a valid month and day.'
}
const OFFLINE = "bloob isn't answering. Try again in a moment."
const reason = (out: { error?: string } | null) =>
  WHY[out?.error ?? ''] ?? (out?.error && out.error.includes(' ') ? out.error : OFFLINE)

async function loadConfig() {
  const res = await fetch(configUrl.value).catch(() => null)
  if (res?.ok) {
    data.value = keep(configUrl.value, (await res.json()) as Data)
    failed.value = false
  } else failed.value = !data.value
}

async function loadBirthdays() {
  loadingList.value = true
  const res = await fetch(baseUrl.value).catch(() => null)
  loadingList.value = false
  if (res?.ok) {
    const body = keep(baseUrl.value, (await res.json()) as BirthdaysResponse)
    rawBirthdays.value = body.birthdays
    if (body.myBirthday !== undefined) memberBirthday.value = body.myBirthday
    if (body.myTimezone !== undefined) memberTimezone.value = body.myTimezone
  } else if (rawBirthdays.value === null) {
    rawBirthdays.value = []
    toast.error("Couldn't load upcoming birthdays", 'Refresh to try again.')
  }
}

onMounted(() => {
  timer = window.setInterval(() => (now.value = Date.now()), 30_000)
  if (canManage.value) loadConfig()
  loadBirthdays()
})
onBeforeUnmount(() => clearInterval(timer))

const remember = () => data.value && keep(configUrl.value, data.value)

async function call(path: string, method: string, body?: Record<string, unknown>) {
  const res = await fetch(baseUrl.value + path, {
    method,
    headers: body ? { 'content-type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined
  }).catch(() => null)
  const out = res ? await res.json().catch(() => null) : null
  return { ok: !!res?.ok, status: res?.status ?? 0, out }
}

const tab = ref<'settings' | 'message' | 'upcoming' | 'history'>(canManage.value ? 'settings' : 'upcoming')
const TABS = computed(() =>
  canManage.value
    ? [
        { key: 'settings' as const, label: 'Settings' },
        { key: 'message' as const, label: 'Message' },
        { key: 'upcoming' as const, label: 'Upcoming', count: rawBirthdays.value?.length || undefined },
        { key: 'history' as const, label: 'History', count: data.value?.stats.celebrated || undefined }
      ]
    : [{ key: 'upcoming' as const, label: 'Upcoming', count: rawBirthdays.value?.length || undefined }]
)

// ---- Settings tab ----
const active = computed(() => !!data.value?.config.enabled && !!data.value?.config.channelId)
const selectedChannel = computed(() => {
  const id = data.value?.config.channelId
  return id ? data.value?.channels.find((c) => c.id === id) ?? null : null
})
const selectedRole = computed(() => {
  const id = data.value?.config.roleId
  return id ? data.value?.roles.find((r) => r.id === id) ?? null : null
})
const channelName = (id: string | null) => {
  if (!id) return ''
  return data.value?.channels.find((c) => c.id === id)?.name ?? 'deleted-channel'
}
const roleName = (id: string | null) => {
  if (!id) return ''
  return data.value?.roles.find((r) => r.id === id)?.name ?? 'deleted-role'
}
const hex = (n: number) => (n ? `#${n.toString(16).padStart(6, '0')}` : undefined)

const channelId = ref('')
const roleId = ref('')
const syncing = ref(false)

watch(
  () => data.value?.config,
  (cfg) => {
    if (!cfg) return
    syncing.value = true
    channelId.value = cfg.channelId ?? ''
    roleId.value = cfg.roleId ?? ''
    nextTick(() => (syncing.value = false))
  },
  { immediate: true, deep: true }
)

const channelOptions = computed<PickOption[]>(() => {
  const opts: PickOption[] = [
    { key: '', label: 'Not set' },
    ...(data.value?.channels ?? []).map((ch) => {
      const tags: string[] = []
      if (ch.thread) tags.push('Thread')
      if (ch.canSend === false) tags.push('No Send Messages')
      else if (ch.canEmbed === false) tags.push('No Embed Links')
      return { key: ch.id, label: `#${ch.name}`, meta: tags.length ? tags.join(' · ') : undefined }
    })
  ]
  if (channelId.value && !opts.some((o) => o.key === channelId.value)) {
    opts.splice(1, 0, { key: channelId.value, label: 'Deleted channel', meta: 'Missing' })
  }
  return opts
})

const roleOptions = computed<PickOption[]>(() => {
  const opts: PickOption[] = [
    { key: '', label: 'None' },
    ...(data.value?.roles ?? []).map((r) => {
      let meta: string | undefined
      if (r.reason === 'too_high') meta = 'Above bloob'
      else if (r.reason === 'dangerous') meta = 'Dangerous perms'
      return { key: r.id, label: r.name, color: hex(r.color), meta }
    })
  ]
  if (roleId.value && !opts.some((o) => o.key === roleId.value)) {
    opts.splice(1, 0, { key: roleId.value, label: 'Deleted role', meta: 'Missing' })
  }
  return opts
})

const configWarnings = computed(() => {
  const d = data.value
  if (!d) return []
  const list: string[] = []
  const ch = selectedChannel.value
  if (d.config.channelId && !ch) {
    list.push('The configured announcement channel was deleted. Pick a new channel so bloob can announce birthdays.')
  } else if (ch && ch.canSend === false) {
    list.push(`bloob is missing ${ch.thread ? 'Send Messages in Threads' : 'Send Messages'} in #${ch.name}.`)
  } else if (ch && ch.canEmbed === false && (d.config.message ?? '').trimStart().startsWith('{embed}')) {
    list.push(`Your custom message uses {embed}, but bloob is missing Embed Links in #${ch.name}.`)
  }
  const role = selectedRole.value
  if (d.config.roleId) {
    if (d.bot?.canManageRoles === false) {
      list.push('bloob needs the Manage Roles permission to hand out the birthday role.')
    }
    if (!role) {
      list.push('The configured birthday role was deleted. Pick another role or clear it.')
    } else if (role.reason === 'too_high') {
      list.push(`@${role.name} is above bloob's highest role, so bloob can't assign it.`)
    } else if (role.reason === 'dangerous') {
      const perms = role.dangerousPerms?.length ? ` (${role.dangerousPerms.join(', ')})` : ''
      list.push(`@${role.name} has dangerous permissions${perms} and will be skipped automatically.`)
    }
  }
  return list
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
  if (!v && out?.disabled) data.value.config.enabled = false
  remember()
  if (v) {
    toast.success('Saved', `Birthdays will be announced in #${out?.channel ?? channelName(v)}.`)
  } else if (out?.disabled) {
    toast.success('Saved', 'Birthday channel cleared and celebrations turned off.')
  } else {
    toast.success('Saved', 'Birthday channel cleared.')
  }
})

const savingRole = ref(false)
watch(roleId, async (v) => {
  if (syncing.value || !data.value || v === (data.value.config.roleId ?? '')) return
  savingRole.value = true
  const { ok, out } = await call('/role', 'POST', { role: v || null })
  savingRole.value = false
  if (!ok) {
    syncing.value = true
    roleId.value = data.value.config.roleId ?? ''
    nextTick(() => (syncing.value = false))
    return toast.error("Couldn't save", reason(out))
  }
  data.value.config.roleId = v || null
  remember()
  const name = out?.role ?? roleName(v)
  toast.success('Saved', v ? `Members will get @${name} for 24 hours on their birthday.` : 'Birthday role cleared.')
})

async function setConfig(patch: Partial<Config>, message: string) {
  const { ok, out } = await call('/config', 'PUT', patch as Record<string, unknown>)
  if (!ok) {
    toast.error("Couldn't save", reason(out))
    return null
  }
  const applied: Partial<Config> = { ...patch }
  if (out?.message !== undefined) applied.message = out.message
  if (out?.allowMentions !== undefined) applied.allowMentions = out.allowMentions
  Object.assign(data.value!.config, applied)
  remember()
  toast.success('Saved', message)
  return out
}

const revokingId = ref<number | null>(null)
async function revokeGrant(grant: ActiveGrant) {
  revokingId.value = grant.id
  const { ok, out } = await call(`/grants/${grant.id}`, 'DELETE')
  revokingId.value = null
  if (!ok) return toast.error("Couldn't revoke", reason(out))
  if (data.value) {
    data.value.activeGrants = data.value.activeGrants.filter((g) => g.id !== grant.id)
    remember()
  }
  toast.success('Role removed', `Removed the birthday role for ${grant.user.name}.`)
}

// ---- Your birthday (/birthday view, /birthday set, /birthday remove) ----
const myMonth = ref<number>(1)
const myDay = ref<number>(1)
const savingMe = ref(false)

const currentMyBirthday = computed(() => (canManage.value ? data.value?.myBirthday ?? memberBirthday.value : memberBirthday.value))

watch(
  currentMyBirthday,
  (b) => {
    if (!b) return
    myMonth.value = b.month
    myDay.value = b.day
  },
  { immediate: true }
)

watch(myMonth, (m) => {
  const max = DAYS_IN_MONTH[m - 1] ?? 31
  if (myDay.value > max) myDay.value = max
})

const monthSelectOptions: SelectOption<number>[] = MONTHS.map((label, idx) => ({ key: idx + 1, label }))
const daySelectOptions = computed<SelectOption<number>[]>(() => {
  const max = DAYS_IN_MONTH[myMonth.value - 1] ?? 31
  return Array.from({ length: max }, (_, idx) => ({ key: idx + 1, label: String(idx + 1) }))
})

const myDirty = computed(() => {
  const b = currentMyBirthday.value
  if (!b) return true
  return b.month !== myMonth.value || b.day !== myDay.value
})

const myTimezone = computed(() =>
  canManage.value
    ? data.value?.myTimezone ?? data.value?.myBirthday?.timezone ?? memberTimezone.value
    : memberTimezone.value ?? memberBirthday.value?.timezone ?? null
)

async function saveMyBirthday() {
  savingMe.value = true
  const { ok, out } = await call('/me', 'PUT', { month: myMonth.value, day: myDay.value })
  savingMe.value = false
  if (!ok) return toast.error("Couldn't save", reason(out))
  const saved: MyBirthday = out?.birthday ?? { month: myMonth.value, day: myDay.value, timezone: myTimezone.value }
  memberBirthday.value = saved
  if (out?.myTimezone !== undefined) memberTimezone.value = out.myTimezone
  if (data.value) {
    data.value.myBirthday = saved
    if (out?.myTimezone !== undefined) data.value.myTimezone = out.myTimezone
    remember()
  }
  toast.success('Saved', `Your birthday is set to ${MONTHS[myMonth.value - 1]} ${myDay.value}.`)
  loadBirthdays()
}

async function removeMyBirthday() {
  savingMe.value = true
  const { ok, out } = await call('/me', 'PUT', { remove: true })
  savingMe.value = false
  if (!ok) return toast.error("Couldn't remove", reason(out))
  memberBirthday.value = null
  if (data.value) {
    data.value.myBirthday = null
    remember()
  }
  toast.success('Removed', 'Your birthday has been removed.')
  loadBirthdays()
}

// ---- Message tab (/birthday message) ----
const draftMessage = ref('')
const draftMentions = ref(false)
const messageEl = ref<HTMLTextAreaElement>()
let syncedMessage: string | null | undefined = undefined
let syncedMentions: boolean | undefined = undefined

watch(
  () => data.value?.config,
  (cfg) => {
    if (!cfg) return
    if (syncedMessage === undefined || (draftMessage.value.trim() || null) === syncedMessage) {
      draftMessage.value = cfg.message ?? ''
    }
    if (syncedMentions === undefined || draftMentions.value === syncedMentions) {
      draftMentions.value = cfg.allowMentions
    }
    syncedMessage = cfg.message ?? null
    syncedMentions = cfg.allowMentions
  },
  { immediate: true, deep: true }
)

const isUsingDefaultDraft = computed(() => !draftMessage.value.trim())
const hasMentionFlag = computed(() => draftMessage.value.includes('--mention'))
const messageDirty = computed(
  () =>
    (draftMessage.value.trim() || null) !== (data.value?.config.message ?? null) ||
    (!isUsingDefaultDraft.value && draftMentions.value !== (data.value?.config.allowMentions ?? false))
)
const messageProblem = computed(() => (draftMessage.value.length > MAX_MESSAGE ? WHY.too_long : ''))
const effectiveScript = computed(() => draftMessage.value.trim() || data.value?.config.defaultMessage || '')
const messageType = computed(() => {
  const s = effectiveScript.value.trimStart()
  return s.startsWith('{embed}') ? { label: 'Embed', icon: 'square' } : s.startsWith('{container}') ? { label: 'Container', icon: 'square' } : { label: 'Text', icon: 'message' }
})
const unknownVariables = computed(() =>
  [...new Set([...draftMessage.value.matchAll(/\{([a-z_]+(?:\.[a-z_]+)*)\}/gi)].map((m) => m[1]))]
    .filter((v) => !KNOWN_VARS.has(v) && !SCRIPT_TAGS.has(v))
    .slice(0, 3)
)
const braced = (v: string) => `{${v}}`

const sampleDate = computed(() => {
  const b = data.value?.myBirthday
  if (b) return { month: b.month, day: b.day, tz: b.timezone }
  const d = new Date(now.value)
  return { month: d.getUTCMonth() + 1, day: d.getUTCDate(), tz: null }
})
const sampleCountdown = computed(() => computeCountdown(sampleDate.value.month, sampleDate.value.day, sampleDate.value.tz, now.value))

const sampleValues = computed<Record<string, string>>(() => {
  const ch = selectedChannel.value
  const role = selectedRole.value
  const uname = me.value?.username ?? 'member'
  return {
    'birthday.date': formatBirthdayDate(sampleDate.value.month, sampleDate.value.day),
    'birthday.month': MONTHS[sampleDate.value.month - 1],
    'birthday.day': String(sampleDate.value.day),
    'birthday.days_until': String(sampleCountdown.value.days),
    'birthday.role': role ? `@${role.name}` : 'N/A',
    'birthday.role.name': role ? role.name : 'N/A',
    'birthday.channel': ch ? `#${ch.name}` : 'N/A',
    user: uname,
    'user.name': uname,
    'user.mention': `@${uname}`,
    'guild.name': props.guild.name
  }
})

const livePlainPreview = computed(() => {
  const raw = effectiveScript.value.replaceAll('--mention', '').trim()
  if (raw.startsWith('{embed}') || raw.startsWith('{container}')) return null
  const vals = sampleValues.value
  return raw.replace(/\{([a-z_]+(?:\.[a-z_]+)*)\}/g, (full, key) => (key in vals ? vals[key] : full))
})

const suggest = ref<{ el: HTMLTextAreaElement; start: number; items: string[]; index: number } | null>(null)
function onMessageType(e: Event) {
  const el = e.target as HTMLTextAreaElement
  const before = el.value.slice(0, el.selectionStart)
  const m = /\{([a-z_.]*)$/i.exec(before)
  if (!m) return (suggest.value = null)
  const q = m[1].toLowerCase()
  const items = ALL_VARIABLES.filter((v) => v.includes(q))
    .sort((a, b) => {
      const aStarts = a.startsWith(q) ? 0 : 1
      const bStarts = b.startsWith(q) ? 0 : 1
      if (aStarts !== bStarts) return aStarts - bStarts
      const aBday = a.startsWith('birthday.') ? 0 : 1
      const bBday = b.startsWith('birthday.') ? 0 : 1
      return aBday - bBday
    })
    .slice(0, 8)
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
  const token = `{${name}}`
  const el = messageEl.value
  if (el) {
    const start = el.selectionStart ?? draftMessage.value.length
    const end = el.selectionEnd ?? start
    draftMessage.value = draftMessage.value.slice(0, start) + token + draftMessage.value.slice(end)
    nextTick(() => {
      el.focus()
      el.setSelectionRange(start + token.length, start + token.length)
    })
  } else {
    draftMessage.value += token
  }
}

const savingMessage = ref(false)
async function saveMessage() {
  if (messageProblem.value) return
  const next = draftMessage.value.trim() || null
  savingMessage.value = true
  const out = await setConfig(
    { message: next, allowMentions: next ? draftMentions.value : false },
    next ? 'Custom birthday message saved.' : 'Birthdays use the default message again.'
  )
  savingMessage.value = false
  if (out) {
    const finalMsg = (out.message ?? next) as string | null
    const finalPings = typeof out.allowMentions === 'boolean' ? out.allowMentions : next ? draftMentions.value : false
    draftMessage.value = finalMsg ?? ''
    draftMentions.value = finalPings
    syncedMessage = finalMsg
    syncedMentions = finalPings
  }
}
async function useDefaultMessage() {
  savingMessage.value = true
  const out = await setConfig({ message: null, allowMentions: false }, 'Birthdays use the default message again.')
  savingMessage.value = false
  if (out) {
    draftMessage.value = ''
    draftMentions.value = false
    syncedMessage = null
    syncedMentions = false
  }
}
function discardMessage() {
  draftMessage.value = data.value?.config.message ?? ''
  draftMentions.value = data.value?.config.allowMentions ?? false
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

const testing = ref(false)
async function testMessage() {
  if (messageProblem.value || !data.value?.config.channelId) return
  testing.value = true
  const { ok, out } = await call('/test', 'POST', {
    message: draftMessage.value.trim() || null,
    allowMentions: isUsingDefaultDraft.value ? true : draftMentions.value
  })
  testing.value = false
  if (!ok) return toast.error("Couldn't send test", reason(out))
  toast.success('Test sent', `Check #${out?.channel ?? channelName(data.value.config.channelId)}.`)
}

// ---- Upcoming birthdays (/birthday list & /birthday view) ----
const searchQuery = ref('')
const monthFilter = ref<number>(0)

const activeGrantUserIds = computed(() => new Set((data.value?.activeGrants ?? []).map((g) => g.user.id)))

const upcoming = computed(() => {
  if (!rawBirthdays.value) return []
  const nowMs = now.value
  return rawBirthdays.value
    .map((b) => ({ ...b, ...computeCountdown(b.month, b.day, b.timezone, nowMs) }))
    .sort((a, b) => a.sortMs - b.sortMs || a.user.name.localeCompare(b.user.name))
})

const myCountdown = computed(() => {
  const b = currentMyBirthday.value
  if (!b) return null
  return computeCountdown(b.month, b.day, b.timezone, now.value)
})

const monthCounts = computed(() => {
  const counts = new Map<number, number>()
  for (const b of upcoming.value) counts.set(b.month, (counts.get(b.month) ?? 0) + 1)
  return counts
})

const filteredUpcoming = computed(() => {
  const q = searchQuery.value.trim().toLowerCase()
  return upcoming.value.filter((b) => {
    if (monthFilter.value && b.month !== monthFilter.value) return false
    if (q && !b.user.name.toLowerCase().includes(q) && !b.dateLabel.toLowerCase().includes(q) && !b.tz.toLowerCase().includes(q)) return false
    return true
  })
})

const todays = computed(() => upcoming.value.filter((b) => b.today))
const nextUp = computed(() => upcoming.value.find((b) => !b.today) ?? null)

// ---- History tab (birthday_guild_log) ----
const historySearch = ref('')
const filteredHistory = computed(() => {
  const rows = data.value?.recentCelebrations ?? []
  const q = historySearch.value.trim().toLowerCase()
  if (!q) return rows
  return rows.filter(
    (r) =>
      r.user.name.toLowerCase().includes(q) ||
      r.celebratedOn.toLowerCase().includes(q) ||
      formatIsoDate(r.celebratedOn).toLowerCase().includes(q)
  )
})

const avatar = (u: User) =>
  u.guildAvatar
    ? `https://cdn.discordapp.com/guilds/${props.guild.id}/users/${u.id}/avatars/${u.guildAvatar}.webp?size=64`
    : u.avatar
      ? `https://cdn.discordapp.com/avatars/${u.id}/${u.avatar}.webp?size=64`
      : `https://cdn.discordapp.com/embed/avatars/${Number((BigInt(u.id) >> 22n) % 6n)}.png`

const rel = new Intl.RelativeTimeFormat('en', { numeric: 'auto', style: 'short' })
function timeLeft(at: string) {
  const s = (Date.parse(at) - now.value) / 1000
  if (s <= 0) return 'soon'
  if (s < 3600) return rel.format(Math.max(1, Math.round(s / 60)), 'minute')
  return rel.format(Math.max(1, Math.round(s / 3600)), 'hour')
}
const count = new Intl.NumberFormat('en')
</script>

<template>
  <section class="intro">
    <div class="head">
      <div>
        <h1>Birthdays</h1>
        <p class="m">
          {{
            canManage
              ? 'Birthday announcements, 24-hour birthday role, custom message, upcoming birthdays and history.'
              : `Upcoming birthdays in ${guild.name} and your personal birthday.`
          }}
        </p>
      </div>
      <Tabs v-if="canManage" v-model="tab" :options="TABS" />
    </div>
    <hr />
  </section>

  <p v-if="canManage && failed" class="err">Couldn't load Birthdays. Refresh to try again.</p>
  <div v-else-if="canManage && !data" class="box sk sk-box" style="height: 320px" />

  <!-- Settings tab (managers only) -->
  <template v-else-if="canManage && data && tab === 'settings'">
    <div class="box shero">
      <span class="sicon" :class="{ on: active }"><Icon name="cake" /></span>
      <div class="stext">
        <strong>{{ !data.config.channelId ? "Birthdays aren't set up" : data.config.enabled ? 'Birthdays are on' : 'Birthdays are off' }}</strong>
        <p class="m">
          {{
            !data.config.channelId
              ? 'Pick an announcement channel below, then turn birthday celebrations on.'
              : data.config.enabled
                ? `Birthdays are announced in #${channelName(data.config.channelId)}.`
                : 'Birthday celebrations are paused. Turn them back on anytime.'
          }}
        </p>
        <div class="schips">
          <span class="cbadge soft">{{ data.config.roleId ? `Role: @${roleName(data.config.roleId)}` : 'No birthday role' }}</span>
          <span v-if="rawBirthdays?.length" class="cbadge soft">{{ count.format(rawBirthdays.length) }} {{ rawBirthdays.length === 1 ? 'birthday' : 'birthdays' }}</span>
          <span v-if="data.activeGrants.length" class="cbadge soft">{{ data.activeGrants.length }} active {{ data.activeGrants.length === 1 ? 'role' : 'roles' }}</span>
          <span v-if="data.stats.celebrated" class="cbadge soft">{{ count.format(data.stats.celebrated) }} celebrated</span>
        </div>
      </div>
      <button
        type="button"
        role="switch"
        class="switch"
        :aria-checked="data.config.enabled"
        :disabled="!data.config.channelId && !data.config.enabled"
        :title="!data.config.channelId && !data.config.enabled ? 'Set an announcement channel first' : undefined"
        aria-label="Enable birthday celebrations"
        @click="setConfig({ enabled: !data.config.enabled }, data.config.enabled ? 'Birthday celebrations turned off.' : 'Birthday celebrations turned on.')"
      />
    </div>

    <div v-if="configWarnings.length" class="box bwarnbox">
      <p v-for="w in configWarnings" :key="w" class="gwarn">
        <Icon name="alert" />
        <span>{{ w }}</span>
      </p>
    </div>

    <h2 class="shead csec">Celebrations</h2>
    <div class="box gcard gopen">
      <div class="grow">
        <b>Announcement channel</b>
        <small>Where bloob posts birthday announcements at midnight in each member's timezone (or UTC if not set). Clearing the channel also turns celebrations off.</small>
        <Pick
          v-model="channelId"
          :options="channelOptions"
          placeholder="Not set"
          search="Search channels"
          label="Announcement channel"
          class="gsel"
          :disabled="savingChannel"
        />
      </div>
      <div class="grow">
        <b>Birthday role</b>
        <small>Members receive this role automatically for 24 hours on their birthday (requires Manage Roles, below bloob's top role, no dangerous permissions). Clear it to give none.</small>
        <Pick
          v-model="roleId"
          :options="roleOptions"
          placeholder="None"
          search="Search roles"
          label="Birthday role"
          class="gsel"
          :disabled="savingRole"
        />
      </div>
    </div>

    <template v-if="data.activeGrants.length">
      <h2 class="shead csec">Active birthday roles <span class="hcount">{{ data.activeGrants.length }}</span></h2>
      <div class="box stable">
        <div class="sthead grantcols"><span>Member</span><span>Role</span><span>Expires</span><span /></div>
        <div v-for="g in data.activeGrants" :key="g.id" class="strow static grantcols">
          <RouterLink :to="`/server/${guild.id}/members/${g.user.id}`" class="userlink"><img :src="avatar(g.user)" alt="" /><b>{{ g.user.name }}</b></RouterLink>
          <span class="m">@{{ roleName(g.roleId) }}</span>
          <span class="when">{{ timeLeft(g.expiresAt) }}</span>
          <button
            type="button"
            class="pill sm dangerpill"
            :disabled="revokingId === g.id"
            @click="revokeGrant(g)"
          >
            {{ revokingId === g.id ? 'Removing…' : 'Remove' }}
          </button>
        </div>
      </div>
    </template>

    <h2 class="shead csec">Your birthday</h2>
    <div class="box gcard gopen">
      <div class="grow">
        <div class="crowhead">
          <span>
            <b>{{ myCountdown ? `${myCountdown.dateLabel} · ${myCountdown.label}` : 'Not set' }}</b>
            <small>
              {{
                myCountdown
                  ? 'Your birthday applies across every server with bloob and grants bloob\'s birthday DM + 7 days of bloob premium.'
                  : 'Set your birthday so servers you are in can celebrate with you (same as /birthday set).'
              }}
            </small>
          </span>
          <button v-if="currentMyBirthday" type="button" class="pill sm" :disabled="savingMe" @click="removeMyBirthday">Remove</button>
        </div>
        <div class="bme">
          <Select v-model="myMonth" :options="monthSelectOptions" label="Birth month" />
          <Select v-model="myDay" :options="daySelectOptions" label="Birth day" />
          <button type="button" class="pill sm glight" :disabled="savingMe || !myDirty" @click="saveMyBirthday">
            {{ savingMe ? 'Saving…' : currentMyBirthday ? 'Update' : 'Set birthday' }}
          </button>
        </div>
        <small class="btzline">
          Timezone:
          <code>{{ myTimezone ?? 'UTC (default)' }}</code>
          <template v-if="!myTimezone"> · change it with <code>/timezone set</code></template>
          <template v-if="myMonth === 2 && myDay === 29"> · Feb 29 is celebrated on Feb 28 in non-leap years.</template>
        </small>
      </div>
    </div>
  </template>

  <!-- Message tab (managers only) -->
  <template v-else-if="canManage && data && tab === 'message'">
    <p class="m slead">Customize how bloob announces birthdays in this server. Leave it empty to use the default message.</p>
    <div class="box gcard gopen cmsgbox">
      <div class="grow">
        <b>Announcement message</b>
        <small>Supports plain text, <code>{embed}</code> or <code>{container}</code> scripts. Type <code>{</code> for variables, or click one below.</small>
        <div class="gwrite">
          <textarea
            ref="messageEl"
            v-model="draftMessage"
            class="gtext"
            :placeholder="data.config.defaultMessage"
            :maxlength="MAX_MESSAGE"
            rows="6"
            aria-label="Birthday announcement message"
            spellcheck="false"
            @input="onMessageType"
            @click="onMessageType"
            @keydown="onMessageKey"
            @blur="suggest = null"
          />
          <Transition name="selmenu">
            <div v-if="suggest" class="selmenu gsuggest" role="listbox" aria-label="Birthday variables">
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
        <div class="bvargrid">
          <button
            v-for="v in BIRTHDAY_VARIABLE_INFO"
            :key="v.name"
            type="button"
            class="bvaritem"
            @click="appendVar(v.name)"
          >
            <code>{{ braced(v.name) }}</code>
            <span>{{ v.description }}</span>
            <span class="bvarex">{{ sampleValues[v.name] }}</span>
          </button>
        </div>
        <p v-if="hasMentionFlag" class="gwarn">
          <Icon name="alert" />
          <span><code>--mention</code> will be stripped on save and converted to the <b>Allow pings</b> toggle automatically.</span>
        </p>
        <p v-for="v in unknownVariables" :key="v" class="gwarn">
          <Icon name="alert" />
          <span><code>{{ braced(v) }}</code> isn't a bloob variable, so it shows as plain text.</span>
        </p>
      </div>

      <div class="grow">
        <b>Live preview</b>
        <small>Rendered with your account and this server's configured channel &amp; role.</small>
        <div v-if="livePlainPreview !== null" class="bpreview">{{ livePlainPreview }}</div>
        <div v-else class="bpreview bpreview-script">
          <Icon name="square" />
          <span>{{ messageType.label }} scripts render directly in Discord — use <b>Preview in DM</b> or <b>Test in channel</b> below to inspect the exact layout.</span>
        </div>
      </div>

      <div class="grow gline">
        <span>
          <b>Allow pings</b>
          <small>
            {{
              isUsingDefaultDraft
                ? 'Always enabled for the default message. Write a custom message above to control role and @everyone pings.'
                : 'Let a custom message ping roles and @everyone (user mentions always work).'
            }}
          </small>
        </span>
        <button
          type="button"
          class="switch"
          role="switch"
          :aria-checked="isUsingDefaultDraft ? true : draftMentions"
          :disabled="isUsingDefaultDraft"
          aria-label="Allow pings"
          @click="draftMentions = !draftMentions"
        />
      </div>
      <div class="gfoot">
        <span v-if="messageProblem" class="gbad">{{ messageProblem }}</span>
        <span v-else class="m">{{ messageDirty ? 'Unsaved changes' : data.config.message ? 'Custom message' : 'Using default' }}</span>
        <button v-if="data.config.message" type="button" class="pill sm" :disabled="savingMessage" @click="useDefaultMessage">Use default</button>
        <button type="button" class="pill sm" :disabled="previewing || !!messageProblem" @click="previewMessage">{{ previewing ? 'Sending…' : 'Preview in DM' }}</button>
        <button
          type="button"
          class="pill sm"
          :disabled="testing || !!messageProblem || !data.config.channelId"
          :title="!data.config.channelId ? 'Set an announcement channel in Settings first' : undefined"
          @click="testMessage"
        >
          {{ testing ? 'Sending…' : 'Test in channel' }}
        </button>
        <button type="button" class="pill sm" :disabled="savingMessage || !messageDirty" @click="discardMessage">Discard</button>
        <button type="button" class="pill sm glight" :disabled="savingMessage || !messageDirty || !!messageProblem" @click="saveMessage">
          {{ savingMessage ? 'Saving…' : 'Save changes' }}
        </button>
      </div>
    </div>
  </template>

  <!-- Upcoming tab (everyone in server) -->
  <template v-else-if="!canManage || tab === 'upcoming'">
    <template v-if="!canManage">
      <div class="box gcard gopen" style="margin-bottom: 22px">
        <div class="grow">
          <div class="crowhead">
            <span>
              <b>Your birthday · {{ myCountdown ? `${myCountdown.dateLabel} (${myCountdown.label})` : 'Not set' }}</b>
              <small>
                {{
                  myCountdown
                    ? 'Your birthday applies across every server with bloob and grants bloob\'s birthday DM + 7 days of bloob premium.'
                    : 'Set your birthday so servers you are in can celebrate with you (same as /birthday set).'
                }}
              </small>
              <small class="btzline">
                Timezone:
                <code>{{ myTimezone ?? 'UTC (default)' }}</code>
                <template v-if="!myTimezone"> · change it with <code>/timezone set</code></template>
                <template v-if="myMonth === 2 && myDay === 29"> · Feb 29 is celebrated on Feb 28 in non-leap years.</template>
              </small>
            </span>
          </div>
          <div class="bme">
            <Select v-model="myMonth" :options="monthSelectOptions" label="Birth month" />
            <Select v-model="myDay" :options="daySelectOptions" label="Birth day" />
            <button type="button" class="pill sm glight" :disabled="savingMe || !myDirty" @click="saveMyBirthday">
              {{ savingMe ? 'Saving…' : currentMyBirthday ? 'Update' : 'Set birthday' }}
            </button>
            <button v-if="currentMyBirthday" type="button" class="pill sm" :disabled="savingMe" @click="removeMyBirthday">Remove</button>
          </div>
        </div>
      </div>
    </template>

    <p v-if="todays.length === 1" class="m slead">
      <b>{{ todays[0].user.name }}</b>'s birthday is today<template v-if="nextUp"> · next up: <b>{{ nextUp.user.name }}</b> {{ nextUp.label === 'Tomorrow' ? 'tomorrow' : nextUp.label }}</template>.
    </p>
    <p v-else-if="todays.length === 2" class="m slead">
      <b>{{ todays[0].user.name }}</b> and <b>{{ todays[1].user.name }}</b> celebrate today.
    </p>
    <p v-else-if="todays.length > 2" class="m slead">
      <b>{{ todays[0].user.name }}</b> and {{ todays.length - 1 }} others celebrate today.
    </p>
    <p v-else-if="nextUp" class="m slead">
      Next up: <b>{{ nextUp.user.name }}</b> {{ nextUp.label === 'Tomorrow' ? 'tomorrow' : nextUp.label }}.
    </p>
    <p v-else class="m slead">Members in {{ guild.name }} who set their birthday with bloob. Countdowns use each member's timezone (or UTC if unset).</p>

    <div class="filterbar">
      <label class="find search">
        <Icon name="search" />
        <input v-model="searchQuery" placeholder="Search by username, date or timezone" aria-label="Search birthdays" @keydown.esc="searchQuery = ''" />
      </label>
    </div>

    <div v-if="upcoming.length > 1" class="chipsbar">
      <button type="button" class="fchip" :class="{ on: monthFilter === 0 }" @click="monthFilter = 0">
        All <span class="m">{{ upcoming.length }}</span>
      </button>
      <template v-for="(label, idx) in MONTHS" :key="label">
        <button
          v-if="monthCounts.get(idx + 1)"
          type="button"
          class="fchip"
          :class="{ on: monthFilter === idx + 1 }"
          @click="monthFilter = monthFilter === idx + 1 ? 0 : idx + 1"
        >
          {{ label.slice(0, 3) }} <span class="m">{{ monthCounts.get(idx + 1) }}</span>
        </button>
      </template>
    </div>

    <div v-if="rawBirthdays === null && loadingList" class="box sk sk-box" style="height: 220px; margin-top: 14px" />
    <div v-else-if="filteredUpcoming.length" class="bgrid blistgrid" :class="{ single: filteredUpcoming.length === 1 }">
      <component
        :is="canManage ? 'RouterLink' : 'div'"
        v-for="b in filteredUpcoming"
        :key="b.user.id"
        :to="canManage ? `/server/${guild.id}/members/${b.user.id}` : undefined"
        class="entry bentry"
      >
        <img :src="avatar(b.user)" alt="" />
        <div class="etext">
          <span class="bname-row">
            <b>{{ b.user.name }}</b>
            <span v-if="activeGrantUserIds.has(b.user.id)" class="brolepill">Birthday role</span>
          </span>
          <span class="why" :title="b.isUtc ? 'Using UTC (no timezone set)' : b.tz">
            {{ b.dateLabel }} · {{ b.isUtc ? 'UTC' : b.tz }}<template v-if="b.leapDay"> · Feb 28 in non-leap years</template>
          </span>
        </div>
        <span class="when bwhen" :class="{ today: b.today, soon: !b.today && b.soon }" :title="b.isUtc ? 'In UTC (default)' : `In ${b.tz}`">
          {{ b.label }}
        </span>
      </component>
    </div>
    <div v-else class="box empty" style="margin-top: 14px">
      <span class="eicon"><Icon name="cake" /></span>
      <strong>{{ searchQuery.trim() || monthFilter ? 'No matching birthdays' : 'No birthdays set yet' }}</strong>
      <p class="m">
        {{
          searchQuery.trim() || monthFilter
            ? 'Try another name or clear the month filter.'
            : canManage
              ? 'Members can set theirs with /birthday set, or you can set yours in Settings.'
              : 'Members can set theirs with /birthday set, or you can set yours above.'
        }}
      </p>
    </div>
  </template>

  <!-- History tab (managers only) -->
  <template v-else-if="canManage && data && tab === 'history'">
    <p class="m slead">
      {{
        data.stats.celebrated
          ? `${count.format(data.stats.celebrated)} birthday ${data.stats.celebrated === 1 ? 'celebration' : 'celebrations'} logged in ${guild.name} (showing latest 50).`
          : `No birthday celebrations have been logged in ${guild.name} yet.`
      }}
    </p>

    <div v-if="(data.recentCelebrations?.length ?? 0) > 1" class="filterbar">
      <label class="find search">
        <Icon name="search" />
        <input v-model="historySearch" placeholder="Search by username or date" aria-label="Search celebration history" @keydown.esc="historySearch = ''" />
      </label>
    </div>

    <div v-if="filteredHistory.length" class="box stable" style="margin-top: 14px">
      <div class="sthead histcols"><span>Member</span><span>Celebrated on</span></div>
      <div v-for="row in filteredHistory" :key="`${row.user.id}-${row.celebratedOn}`" class="strow static histcols">
        <RouterLink :to="`/server/${guild.id}/members/${row.user.id}`" class="userlink">
          <img :src="avatar(row.user)" alt="" />
          <b>{{ row.user.name }}</b>
        </RouterLink>
        <span class="when">{{ formatIsoDate(row.celebratedOn) }}</span>
      </div>
    </div>
    <div v-else class="box empty" style="margin-top: 14px">
      <span class="eicon"><Icon name="calendar" /></span>
      <strong>{{ historySearch.trim() ? 'No matching celebrations' : 'No celebrations yet' }}</strong>
      <p class="m">
        {{
          historySearch.trim()
            ? 'Try another name or clear your search.'
            : 'Once bloob announces a member\'s birthday in this server, it will appear here.'
        }}
      </p>
    </div>
  </template>
</template>

<style scoped>
.csec { margin-top: 26px; }
.cmsgbox { margin-top: 14px; }
.bwarnbox { margin-top: 12px; padding: 14px 18px; display: flex; flex-direction: column; gap: 8px; }
.bwarnbox .gwarn { margin: 0; }
.crowhead { display: flex; align-items: flex-start; justify-content: space-between; gap: 14px; }
.crowhead > span { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.btzline { margin-top: 4px; }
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
.bme { display: grid; grid-template-columns: minmax(0, 1fr) 132px auto; gap: 10px; margin: 12px 0 4px; }
.bme .sel { margin-left: 0; width: 100%; }
.bme :deep(.selbtn) { width: 100%; height: 44px; padding: 0 14px; border-radius: 14px; font-size: 14px; font-weight: 500; }
.bme :deep(.sellab) { flex: 1; min-width: 0; text-align: left; }
.bme :deep(.selmenu) { left: 0; right: 0; max-width: none; max-height: 320px; transform-origin: 50% 0; }
.bme .pill { height: 44px; padding: 0 20px; }
@media (max-width: 560px) { .bme { grid-template-columns: minmax(0, 1fr) 110px; } .bme .pill { grid-column: 1 / -1; } }
.grantcols { grid-template-columns: minmax(0, 1.4fr) minmax(0, 1fr) auto auto; }
.histcols { grid-template-columns: minmax(0, 1.6fr) auto; }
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
.bvargrid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 6px; margin-top: 12px; }
.bvaritem { display: flex; flex-direction: column; align-items: flex-start; gap: 2px; padding: 8px 10px; border: 0; border-radius: 10px; background: var(--fill); box-shadow: var(--ring-raised); color: var(--ink2); text-align: left; font-size: 12px; cursor: pointer; transition: background-color .15s var(--ease); }
.bvaritem:hover { background: var(--fill-hover); }
.bvaritem code { color: var(--ink); font-size: 12px; }
.bvarex { color: var(--muted); font-size: 11.5px; }
.bpreview { margin-top: 10px; padding: 12px 14px; border-radius: 14px; background: var(--fill); box-shadow: var(--ring-raised); color: var(--ink); font-size: 14px; line-height: 1.5; white-space: pre-wrap; word-break: break-word; }
.bpreview-script { display: flex; align-items: center; gap: 10px; color: var(--ink2); font-size: 13.5px; }
.bpreview-script .ic { width: 16px; height: 16px; flex-shrink: 0; color: var(--muted); }
.gwarn { display: flex; align-items: center; gap: 10px; margin: 12px 0 0; color: var(--ink2); font-size: 13.5px; }
.gwarn .ic { width: 16px; height: 16px; flex-shrink: 0; color: #f0b232; }
.gfoot { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; padding-top: 14px; border-top: 1px solid rgb(255 255 255 / .06); }
.gfoot > span { margin-right: auto; font-size: 13.5px; }
.gbad { color: var(--red); }
.glight { background: var(--ink); color: var(--page); box-shadow: inset 0 1px 0 rgb(255 255 255 / .6); }
.glight:hover:not(:disabled) { background: #fff; }
.blistgrid { margin-top: 14px; }
.bname-row { display: inline-flex; align-items: center; gap: 6px; min-width: 0; }
.brolepill { height: 20px; padding: 0 7px; display: inline-flex; align-items: center; border-radius: 999px; background: rgb(34 197 94 / .1); box-shadow: inset 0 0 0 1px rgb(74 222 128 / .18); color: #4ade80; font-size: 11px; font-weight: 600; flex-shrink: 0; }
.fchip.on { background: var(--fill-hover); color: var(--ink); box-shadow: var(--ring-raised); }
.slead b { color: var(--ink); font-weight: 600; }
@media (max-width: 720px) {
  .grantcols { grid-template-columns: minmax(0, 1fr) auto; }
  .grantcols > :nth-child(2), .grantcols > :nth-child(3) { display: none; }
}
</style>
