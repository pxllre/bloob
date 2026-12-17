<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { keep, peek } from '../cache.ts'
import { copy } from '../copy.ts'
import { toast } from '../toast.ts'
import Icon from './Icon.vue'
import Modal from './Modal.vue'
import Pick from './Pick.vue'
import Select, { type SelectOption } from './Select.vue'
import Tabs from './Tabs.vue'

// the bot's /antinuke menu, /antiraid menu and /honeypot on one page (commands/security/overview.py), plus what
// they've done. Laid out like greed's: a status card, a table of modules, and a pop-up form for each.
type User = { id: string; name: string; avatar: string | null }
type Config = { enabled: boolean; punishment: string; limit?: number; days?: number }
type Caught = { count: number; last: string }
type Honeypot = { channel: string; name: string; punishment: string; kicks: number }
type Data = {
  enabled: boolean
  modules: Record<string, Config>
  rules: Record<string, Config>
  honeypot: Honeypot[]
  textChannels: { id: string; name: string }[]
  canHoneypot: boolean
  whitelist: User[]
  admins: User[]
  canEditAdmins: boolean
  caught: Partial<Record<'antinuke' | 'antiraid', Caught>>
}
type Entry = { id: string; system: 'antinuke' | 'antiraid'; module: string; user: User; punishment: string; done: boolean; at: string }

const props = defineProps<{ guild: { id: string; name: string } }>()
const url = computed(() => `/api/guilds/${props.guild.id}/security`)

// what each antinuke module counts (events/antinuke.py), within a minute
const MODULES: { key: string; name: string; what: string }[] = [
  { key: 'bans', name: 'Mass bans', what: 'Banning many members in a row.' },
  { key: 'kicks', name: 'Mass kicks', what: 'Kicking many members in a row.' },
  { key: 'roles', name: 'Roles', what: 'Creating or deleting roles.' },
  { key: 'channels', name: 'Channels', what: 'Creating or deleting channels.' },
  { key: 'webhooks', name: 'Webhooks', what: 'Creating or deleting webhooks.' },
  { key: 'everyone', name: 'Everyone pings', what: 'Pinging @everyone or @here.' },
  { key: 'permissions', name: 'Permissions', what: 'Giving members roles with dangerous permissions.' },
  { key: 'vanity', name: 'Vanity', what: 'Changing the vanity link.' }
]
// antiraid's checks when someone joins (events/memberjoin.py)
const RULES: { key: string; name: string; what: string }[] = [
  { key: 'newAccounts', name: 'New accounts', what: 'Accounts younger than the limit.' },
  { key: 'avatars', name: 'Default avatars', what: 'Members with no profile picture.' },
  { key: 'bots', name: 'Bots', what: "Bots added by someone who isn't trusted." }
]
const PUNISH: Record<string, string> = { strip: 'Strip staff', kick: 'Kick', ban: 'Ban', softban: 'Softban' }
const PUNISH_WHAT: Record<string, string> = {
  strip: 'Takes away every role they have.',
  kick: 'Removes them; they can rejoin with an invite.',
  ban: 'Removes them for good.',
  softban: 'Bans and unbans at once to wipe their messages.'
}
const NUKE_OPTIONS: SelectOption[] = ['strip', 'kick', 'ban'].map((k) => ({ key: k, label: PUNISH[k] }))
const RAID_OPTIONS: SelectOption[] = ['kick', 'ban'].map((k) => ({ key: k, label: PUNISH[k] }))
const HONEYPOT_PUNISHMENTS = ['softban', 'kick', 'ban']
// what each log row's module means (the action type antinuke counted, or antiraid's check)
const LOGGED: Record<string, string> = {
  kick: 'Mass kicks',
  ban: 'Mass bans',
  webhook_create: 'Webhooks',
  webhook_delete: 'Webhooks',
  channel_create: 'Channels',
  channel_delete: 'Channels',
  role_create: 'Roles',
  role_delete: 'Roles',
  everyone: 'Everyone pings',
  dangerous_perms: 'Permissions',
  vanity: 'Vanity',
  new_accounts: 'New accounts',
  avatars: 'Default avatars',
  bots: 'Bots'
}
const DID: Record<string, [string, string]> = { strip: ['Staff stripped', "Couldn't strip"], kick: ['Kicked', "Couldn't kick"], ban: ['Banned', "Couldn't ban"] }

const TABS = [
  { key: 'antinuke' as const, label: 'Antinuke' },
  { key: 'antiraid' as const, label: 'Antiraid' },
  { key: 'honeypot' as const, label: 'Honeypot' },
  { key: 'trusted' as const, label: 'Trusted' },
  { key: 'logs' as const, label: 'Logs' }
]
const tab = ref<(typeof TABS)[number]['key']>('antinuke')

const data = ref<Data | null>(peek<Data>(url.value))
async function load() {
  const res = await fetch(url.value).catch(() => null)
  if (res?.ok) data.value = keep(url.value, await res.json())
  else if (!data.value) toast.error("Couldn't load Security", 'Discord or the dashboard had a problem. Try again.')
}
load()
const remember = () => data.value && keep(url.value, data.value)

const WHY: Record<string, string> = {
  owner_only: 'Only the server owner can change the admins.',
  admin_only: 'You need Administrator to change the honeypot.',
  is_owner: 'The server owner is already immune.',
  is_admin: "They're an admin, so they're already immune.",
  not_member: 'They have to be in the server.',
  bot: "A bot can't be an admin.",
  bad_days: 'Account age has to be a number from 1 to 9999.',
  bad_limit: 'The threshold has to be from 1 to 10.',
  bot_kick: 'bloob needs Kick Members for that.',
  bot_ban: 'bloob needs Ban Members for that.',
  already_honeypot: "That channel's already a honeypot.",
  not_honeypot: "That channel isn't a honeypot anymore.",
  too_many_honeypots: 'You can have up to 10 honeypot channels.',
  cant_send: "bloob can't post in that channel. It needs View Channel and Send Messages there."
}
async function save(patch: Record<string, unknown>): Promise<{ user?: User } | null> {
  const res = await fetch(url.value, { method: 'PUT', headers: { 'content-type': 'application/json' }, body: JSON.stringify(patch) }).catch(() => null)
  const body = res ? await res.json().catch(() => null) : null
  if (res?.ok) return body ?? {}
  toast.error("Couldn't save", body?.error === 'refused' ? `Discord said no: ${body.text}` : WHY[body?.error] ?? 'Discord or the dashboard had a problem. Try again.')
  return null
}

const watching = computed(() => (data.value ? MODULES.filter((m) => data.value!.modules[m.key].enabled).length : 0))
const checking = computed(() => (data.value ? RULES.filter((r) => data.value!.rules[r.key].enabled).length : 0))
async function toggleAntinuke() {
  const d = data.value!
  if (!(await save({ enabled: !d.enabled }))) return
  d.enabled = !d.enabled
  remember()
  toast.success('Saved', `Antinuke is ${d.enabled ? 'on' : 'off'}.`)
}

// the pop-up form for one module or check: nothing is saved until "Save"
const editing = ref<{ kind: 'module' | 'rule'; key: string; name: string; what: string; draft: Config; number: string } | null>(null)
const busy = ref(false)
function edit(kind: 'module' | 'rule', item: { key: string; name: string; what: string }) {
  const config = kind === 'module' ? data.value!.modules[item.key] : data.value!.rules[item.key]
  editing.value = { kind, ...item, draft: { ...config }, number: String(kind === 'module' ? (config.limit ?? '') : (config.days ?? 7)) }
}
async function submit() {
  const e = editing.value!
  const draft = { ...e.draft }
  const n = Number(e.number)
  if (e.kind === 'module' && draft.limit !== undefined) {
    if (!Number.isInteger(n) || n < 1 || n > 10) return toast.error("Couldn't save", WHY.bad_limit)
    draft.limit = n
  }
  if (e.key === 'newAccounts') {
    if (!Number.isInteger(n) || n < 1 || n > 9999) return toast.error("Couldn't save", WHY.bad_days)
    draft.days = n
  }
  busy.value = true
  const ok = await save(e.kind === 'module' ? { module: e.key, config: draft } : { rule: e.key, config: draft })
  busy.value = false
  if (!ok) return
  if (e.kind === 'module') {
    data.value!.modules[e.key] = draft
    // turning a module on turns antinuke on, like the bot
    if (draft.enabled) data.value!.enabled = true
  } else data.value!.rules[e.key] = draft
  remember()
  editing.value = null
  toast.success('Saved', `${e.name} is ${draft.enabled ? `on: ${PUNISH[draft.punishment]}` : 'off'}.`)
}
const threshold = (c: Config) => (c.limit ? `${c.limit} in a minute` : 'Any change')
const trigger = (key: string, c: Config) => (key === 'newAccounts' ? `Under ${c.days} day${c.days === 1 ? '' : 's'}` : key === 'avatars' ? 'No picture' : 'Untrusted adder')

// Honeypot: bait channels; posting in one gets you punished
const caughtByHoneypot = computed(() => data.value?.honeypot.reduce((n, h) => n + h.kicks, 0) ?? 0)
const channelOptions = computed(() => (data.value?.textChannels ?? []).map((c) => ({ key: c.id, label: `#${c.name}` })))
const settingUp = ref<{ channel: string; punishment: string } | null>(null)
function openHoneypot() {
  settingUp.value = { channel: data.value!.textChannels[0]?.id ?? '', punishment: 'softban' }
}
async function addHoneypot() {
  const s = settingUp.value!
  busy.value = true
  const ok = await save({ honeypot: { add: s.channel, punishment: s.punishment } })
  busy.value = false
  if (!ok) return
  const ch = data.value!.textChannels.find((c) => c.id === s.channel)!
  data.value!.honeypot.push({ channel: ch.id, name: ch.name, punishment: s.punishment, kicks: 0 })
  data.value!.textChannels = data.value!.textChannels.filter((c) => c.id !== ch.id)
  remember()
  settingUp.value = null
  toast.success('Saved', `#${ch.name} is a honeypot now. bloob posted the warning there.`)
}
async function setHoneypot(h: Honeypot, punishment: string) {
  if (punishment === h.punishment || !(await save({ honeypot: { set: h.channel, punishment } }))) return
  h.punishment = punishment
  remember()
  toast.success('Saved', `Posting in #${h.name} now gets ${punishment === 'kick' ? 'a kick' : `a ${punishment}`}.`)
}
async function removeHoneypot(h: Honeypot) {
  if (!(await save({ honeypot: { remove: h.channel } }))) return
  data.value!.honeypot = data.value!.honeypot.filter((x) => x.channel !== h.channel)
  data.value!.textChannels.push({ id: h.channel, name: h.name })
  remember()
  toast.success('Saved', `#${h.name} isn't a honeypot anymore.`)
}

// Trusted: the whitelist and the admins in one list
type Level = 'whitelist' | 'admins'
const trusted = computed(() =>
  data.value ? [...data.value.admins.map((u) => ({ user: u, level: 'admins' as Level })), ...data.value.whitelist.map((u) => ({ user: u, level: 'whitelist' as Level }))] : []
)
const adding = ref<{ user: User | null; level: Level } | null>(null)
const search = ref('')
const found = ref<User[]>([])
let timer = 0
async function findMembers() {
  const q = search.value.trim()
  const res = await fetch(`/api/guilds/${props.guild.id}/members${q ? `?q=${encodeURIComponent(q)}` : ''}`).catch(() => null)
  const body = res?.ok ? ((await res.json()) as { members: { user: User; inServer: boolean }[] }) : null
  const have = new Set(trusted.value.map((t) => t.user.id))
  found.value = (body?.members ?? []).filter((m) => m.inServer && !have.has(m.user.id)).slice(0, 6).map((m) => m.user)
}
watch(search, () => {
  clearTimeout(timer)
  timer = window.setTimeout(findMembers, 250)
})
function openAdd() {
  adding.value = { user: null, level: 'whitelist' }
  search.value = ''
  findMembers()
}
async function trust() {
  const a = adding.value!
  if (!a.user) return
  busy.value = true
  const body = await save({ [a.level]: { add: a.user.id } })
  busy.value = false
  if (!body) return
  data.value![a.level].push(body.user ?? a.user)
  remember()
  adding.value = null
  toast.success('Saved', `${a.user.name} is ${a.level === 'admins' ? 'an admin' : 'whitelisted'} now.`)
}
async function untrust(level: Level, u: User) {
  if (!(await save({ [level]: { remove: u.id } }))) return
  data.value![level] = data.value![level].filter((x) => x.id !== u.id)
  remember()
  toast.success('Saved', `${u.name} isn't ${level === 'admins' ? 'an admin' : 'whitelisted'} anymore.`)
}

// logs: newest first, 50 at a time
const SYSTEMS: SelectOption[] = [
  { key: '', label: 'Antinuke and antiraid' },
  { key: 'antinuke', label: 'Antinuke' },
  { key: 'antiraid', label: 'Antiraid' }
]
const system = ref('')
const entries = ref<Entry[] | null>(null)
const more = ref(false)
const loadingLog = ref(false)
async function loadLog(next = false) {
  loadingLog.value = true
  const before = next && entries.value?.length ? `&before=${entries.value[entries.value.length - 1].id}` : ''
  const res = await fetch(`${url.value}/log?system=${system.value}${before}`).catch(() => null)
  loadingLog.value = false
  if (!res?.ok) return toast.error("Couldn't load the logs", 'Discord or the dashboard had a problem. Try again.')
  const body = (await res.json()) as { entries: Entry[]; more: boolean }
  entries.value = next ? [...(entries.value ?? []), ...body.entries] : body.entries
  more.value = body.more
}
watch([tab, system], () => {
  if (tab.value === 'logs') loadLog()
})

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
</script>

<template>
  <section class="intro">
    <div class="head">
      <div>
        <h1>Security</h1>
        <p class="m">Stop staff and bots from wrecking the server, and keep raiders out.</p>
      </div>
      <Tabs v-model="tab" :options="TABS" />
    </div>
    <hr />
  </section>

  <div v-if="!data" class="box sk sk-box" style="height: 320px" />

  <template v-else-if="tab === 'antinuke'">
    <div class="box shero">
      <span class="sicon" :class="{ on: data.enabled }"><Icon name="shield" /></span>
      <div class="stext">
        <strong>Antinuke is {{ data.enabled ? 'on' : 'off' }}</strong>
        <p class="m">{{ data.enabled ? `Watching ${watching} of ${MODULES.length} destructive actions.` : 'Turn it on, then pick which actions it watches.' }}</p>
        <div v-if="data.caught.antinuke" class="schips">
          <span class="cbadge soft">{{ data.caught.antinuke.count }} caught</span>
          <span class="cbadge soft" :title="fullDate(data.caught.antinuke.last)">Last caught {{ ago(data.caught.antinuke.last) }}</span>
        </div>
      </div>
      <button type="button" role="switch" class="switch" :aria-checked="data.enabled" aria-label="Antinuke" @click="toggleAntinuke" />
    </div>

    <p class="m slead">Each module counts one kind of destructive action. Crossing its threshold within a minute triggers the punishment.</p>
    <h2 class="shead">Modules <span class="hcount">{{ watching }}/{{ MODULES.length }}</span></h2>
    <div class="box stable">
      <div class="sthead"><span>Action watched</span><span>Status</span><span>Threshold</span><span>Punishment</span></div>
      <button v-for="m in MODULES" :key="m.key" type="button" class="strow" @click="edit('module', m)">
        <span class="sname"><b>{{ m.name }}</b><small>{{ m.what }}</small></span>
        <span class="sstate" :class="{ on: data.modules[m.key].enabled }">{{ data.modules[m.key].enabled ? 'On' : 'Off' }}</span>
        <span class="scell">{{ threshold(data.modules[m.key]) }}</span>
        <span class="scell"><span class="cbadge">{{ PUNISH[data.modules[m.key].punishment] }}</span></span>
      </button>
    </div>
  </template>

  <template v-else-if="tab === 'antiraid'">
    <div class="box shero">
      <span class="sicon" :class="{ on: checking > 0 }"><Icon name="alert" /></span>
      <div class="stext">
        <strong>Antiraid is {{ checking ? 'on' : 'off' }}</strong>
        <p class="m">{{ checking ? `Running ${checking} of ${RULES.length} checks when someone joins.` : 'Turn a check on to screen members as they join.' }}</p>
        <div v-if="data.caught.antiraid" class="schips">
          <span class="cbadge soft">{{ data.caught.antiraid.count }} caught</span>
          <span class="cbadge soft" :title="fullDate(data.caught.antiraid.last)">Last caught {{ ago(data.caught.antiraid.last) }}</span>
        </div>
      </div>
    </div>

    <p class="m slead">Each check looks at members as they join, and acts on whoever it catches.</p>
    <h2 class="shead">Checks <span class="hcount">{{ checking }}/{{ RULES.length }}</span></h2>
    <div class="box stable">
      <div class="sthead"><span>Check</span><span>Status</span><span>Trigger</span><span>Action</span></div>
      <button v-for="r in RULES" :key="r.key" type="button" class="strow" @click="edit('rule', r)">
        <span class="sname"><b>{{ r.name }}</b><small>{{ r.what }}</small></span>
        <span class="sstate" :class="{ on: data.rules[r.key].enabled }">{{ data.rules[r.key].enabled ? 'On' : 'Off' }}</span>
        <span class="scell">{{ trigger(r.key, data.rules[r.key]) }}</span>
        <span class="scell"><span class="cbadge">{{ PUNISH[data.rules[r.key].punishment] }}</span></span>
      </button>
    </div>
  </template>

  <template v-else-if="tab === 'honeypot'">
    <div class="box shero">
      <span class="sicon" :class="{ on: data.honeypot.length > 0 }"><Icon name="hash" /></span>
      <div class="stext">
        <strong>{{ data.honeypot.length ? 'The honeypot is set' : 'The honeypot is off' }}</strong>
        <p class="m">{{ data.honeypot.length ? 'Anyone who posts in a bait channel is punished straight away.' : 'Set up a bait channel: spam bots post in it first, and get punished.' }}</p>
      </div>
      <span v-if="data.honeypot.length" class="sbig"><b>{{ caughtByHoneypot }}</b><small>Caught so far</small></span>
    </div>

    <div class="shead spread">
      <h2>Bait channels <span class="hcount">{{ data.honeypot.length }}/10</span></h2>
      <button v-if="data.canHoneypot && data.honeypot.length < 10" type="button" class="pill sm light" :disabled="!data.textChannels.length" @click="openHoneypot">
        <Icon name="plus" />Add a honeypot
      </button>
    </div>
    <p v-if="!data.canHoneypot" class="m slead tight">Only Administrators can change the honeypot.</p>
    <div v-for="h in data.honeypot" :key="h.channel" class="box hpot">
      <div class="dlgrow">
        <span><b>Bait channel</b><small>To move the trap, remove it and set it up again in the new channel.</small></span>
        <span class="chip"><Icon name="hash" />{{ h.name }}</span>
      </div>
      <div class="dlgrow stack">
        <span><b>Punishment</b><small>What happens to whoever posts. Caught {{ h.kicks }} so far.</small></span>
        <div class="radios">
          <button
            v-for="p in HONEYPOT_PUNISHMENTS"
            :key="p"
            type="button"
            class="radio"
            :class="{ on: h.punishment === p }"
            :disabled="!data.canHoneypot"
            :aria-pressed="h.punishment === p"
            @click="setHoneypot(h, p)"
          >
            <span><b>{{ PUNISH[p] }}</b><small>{{ PUNISH_WHAT[p] }}</small></span>
          </button>
        </div>
      </div>
      <div v-if="data.canHoneypot" class="hpotfoot"><button type="button" class="pill sm" @click="removeHoneypot(h)">Remove honeypot</button></div>
    </div>
    <div v-if="!data.honeypot.length" class="box empty">
      <span class="eicon"><Icon name="hash" /></span>
      <strong>No bait channels</strong>
      <p class="m">Pick a channel nobody should post in. bloob puts a warning there and punishes whoever posts anyway.</p>
    </div>
  </template>

  <template v-else-if="tab === 'trusted'">
    <p class="m slead">Whitelisted members and bots are never punished by antinuke or antiraid. Admins aren't either, and can change both.</p>
    <div class="shead spread">
      <h2>Trusted members <span class="hcount">{{ trusted.length }}</span></h2>
      <button type="button" class="pill sm light" @click="openAdd"><Icon name="plus" />Add trusted member</button>
    </div>
    <div v-if="trusted.length" class="box stable">
      <div class="sthead trustcols"><span>Member</span><span>Trust level</span><span>User ID</span><span /></div>
      <div v-for="t in trusted" :key="t.level + t.user.id" class="strow static trustcols">
        <RouterLink :to="`/server/${guild.id}/members/${t.user.id}`" class="userlink"><img :src="avatar(t.user)" alt="" /><b>{{ t.user.name }}</b></RouterLink>
        <span><span class="cbadge" :class="{ soft: t.level === 'whitelist' }">{{ t.level === 'admins' ? 'Admin' : 'Whitelisted' }}</span></span>
        <span><button type="button" class="pid" title="Copy user ID" @click="copy(t.user.id, `User ID ${t.user.id}`)">{{ t.user.id }}</button></span>
        <span class="scell">
          <button v-if="t.level === 'whitelist' || data.canEditAdmins" type="button" class="rowx" :aria-label="`Remove ${t.user.name}`" @click="untrust(t.level, t.user)">×</button>
        </span>
      </div>
    </div>
    <div v-else class="box empty">
      <span class="eicon"><Icon name="team" /></span>
      <strong>No trusted members</strong>
      <p class="m">Whitelist the bots and staff that antinuke and antiraid should never touch.</p>
    </div>
  </template>

  <template v-else>
    <div class="filterbar">
      <span />
      <div class="filterright"><Select v-model="system" :options="SYSTEMS" label="Filter by system" /></div>
    </div>
    <section class="box modlist" :class="{ busy: loadingLog && entries }">
      <template v-if="entries">
        <div v-for="e in entries" :key="e.id" class="mcase">
          <div class="mcasetop static">
            <span class="cbadge soft">{{ e.system === 'antinuke' ? 'Antinuke' : 'Antiraid' }}</span>
            <span class="cbadge" :class="{ hard: e.done }">{{ (DID[e.punishment] ?? [e.punishment, e.punishment])[e.done ? 0 : 1] }}</span>
            <div class="mcasepeople">
              <RouterLink :to="`/server/${guild.id}/members/${e.user.id}`" class="userlink"><img :src="avatar(e.user)" alt="" /><b>{{ e.user.name }}</b></RouterLink>
              <span class="by">{{ LOGGED[e.module] ?? e.module }}</span>
            </div>
            <span class="when" :title="fullDate(e.at)">{{ ago(e.at) }}</span>
          </div>
        </div>
        <p v-if="!entries.length" class="none">Antinuke and antiraid haven't stopped anyone yet.</p>
        <div v-if="more" class="pager">
          <button type="button" class="pill sm" :disabled="loadingLog" @click="loadLog(true)">Show more</button>
        </div>
      </template>
      <div v-else class="sk sk-box" style="height: 240px" />
    </section>
  </template>

  <Modal
    v-if="editing"
    :title="editing.name"
    :sub="editing.kind === 'module' ? 'How many of these a member may do in a minute before bloob steps in, and what it does.' : 'When this check fires, and what bloob does to whoever it catches.'"
    :action="editing.kind === 'module' ? 'Save module' : 'Save check'"
    :busy="busy"
    @close="editing = null"
    @submit="submit"
  >
    <div class="dlgrows">
      <div class="dlgrow">
        <span><b>{{ editing.kind === 'module' ? 'Watch this action' : 'Run this check' }}</b><small>{{ editing.what }}</small></span>
        <button type="button" role="switch" class="switch" :aria-checked="editing.draft.enabled" aria-label="On" @click="editing.draft.enabled = !editing.draft.enabled" />
      </div>
      <div v-if="editing.kind === 'module' && editing.draft.limit !== undefined" class="dlgrow">
        <span><b>Threshold</b><small>Actions allowed in a minute before the punishment, from 1 to 10.</small></span>
        <label class="dlgnum"><input v-model="editing.number" class="field" inputmode="numeric" maxlength="2" aria-label="Threshold" />actions</label>
      </div>
      <div v-if="editing.key === 'newAccounts'" class="dlgrow">
        <span><b>Account age</b><small>Accounts younger than this are caught, from 1 to 9999.</small></span>
        <label class="dlgnum"><input v-model="editing.number" class="field" inputmode="numeric" maxlength="4" aria-label="Account age in days" />days</label>
      </div>
    </div>
    <span class="dlglabel">{{ editing.kind === 'module' ? 'Punishment' : 'Action' }}</span>
    <Select v-model="editing.draft.punishment" :options="editing.kind === 'module' ? NUKE_OPTIONS : RAID_OPTIONS" label="Punishment" class="dlgselect" />
    <p class="m dlgnote">{{ PUNISH_WHAT[editing.draft.punishment] }}</p>
  </Modal>

  <Modal v-if="settingUp" title="Add a honeypot" sub="bloob posts a warning in the channel, then punishes anyone who posts there anyway." action="Set honeypot" :busy="busy" :disabled="!settingUp.channel" @close="settingUp = null" @submit="addHoneypot">
    <span class="dlglabel">Bait channel</span>
    <Pick v-model="settingUp.channel" :options="channelOptions" placeholder="Pick a channel" search="Search channels" label="Bait channel" />
    <span class="dlglabel">Punishment</span>
    <div class="radios">
      <button v-for="p in HONEYPOT_PUNISHMENTS" :key="p" type="button" class="radio" :class="{ on: settingUp.punishment === p }" :aria-pressed="settingUp.punishment === p" @click="settingUp.punishment = p">
        <span><b>{{ PUNISH[p] }}</b><small>{{ PUNISH_WHAT[p] }}</small></span>
      </button>
    </div>
  </Modal>

  <Modal v-if="adding" title="Trust a member" sub="Pick a member, then how much antinuke and antiraid trust them." action="Trust member" :busy="busy" :disabled="!adding.user" @close="adding = null" @submit="trust">
    <span class="dlglabel">Member</span>
    <div v-if="adding.user" class="dlgpicked">
      <span class="userlink"><img :src="avatar(adding.user)" alt="" /><b>{{ adding.user.name }}</b></span>
      <button type="button" class="rowx" aria-label="Pick someone else" @click="adding.user = null">×</button>
    </div>
    <template v-else>
      <div class="dlgfind">
        <label class="picksearch"><Icon name="search" /><input v-model="search" placeholder="Type a name or user ID to find a member" aria-label="Search members" autofocus /></label>
        <div class="dlgfound">
          <button v-for="u in found" :key="u.id" type="button" class="pickrow" @click="adding.user = u"><img :src="avatar(u)" alt="" />{{ u.name }}</button>
          <p v-if="!found.length" class="m pnone">No members found.</p>
        </div>
      </div>
    </template>
    <span class="dlglabel">Trust level</span>
    <div class="radios">
      <button type="button" class="radio" :class="{ on: adding.level === 'whitelist' }" @click="adding.level = 'whitelist'">
        <span><b>Whitelisted</b><small>Never punished by antinuke or antiraid.</small></span>
      </button>
      <button type="button" class="radio" :class="{ on: adding.level === 'admins' }" :disabled="!data?.canEditAdmins" :title="data?.canEditAdmins ? '' : 'Only the server owner can add admins'" @click="adding.level = 'admins'">
        <span><b>Admin</b><small>Never punished, and can change antinuke and antiraid.</small></span>
      </button>
    </div>
  </Modal>
</template>
