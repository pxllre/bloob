<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { keep, peek } from '../cache.ts'
import { copy } from '../copy.ts'
import { toast } from '../toast.ts'
import Icon from './Icon.vue'
import Modal from './Modal.vue'
import Pick, { type PickOption } from './Pick.vue'
import Select, { type SelectOption } from './Select.vue'
import Tabs from './Tabs.vue'

// every /filter command on one page (adore/commands/server/filter.py); each filter is a Discord AutoMod rule
type User = { id: string; name: string; avatar: string | null }
type Role = { id: string; name: string; color: number }
type Filter = { key: string; name: string; enabled: boolean; punishment: string; duration: number; limit?: number; range: [number, number] | null; off: string[] }
type Names = { enabled: boolean; words: boolean; dehoist: boolean; name: string }
type Level = { at: number; action: string; duration?: number }
type Strikes = { enabled: boolean; max: number; expire: number; levels: Level[] }
type Data = {
  automod: boolean
  filters: Filter[]
  words: string[]
  exemptRoles: Role[]
  exemptMembers: User[]
  roles: Role[]
  channels: { id: string; name: string }[]
  links: string[]
  patterns: string[]
  strikes: Strikes
  points: { user: User; points: number }[]
  names: Names | null
  can: { timeout: boolean; kick: boolean; ban: boolean; nicknames: boolean }
}

const props = defineProps<{ guild: { id: string; name: string } }>()
const url = computed(() => `/api/guilds/${props.guild.id}/filter`)

const data = ref<Data | null>(peek<Data>(url.value))
async function load() {
  const res = await fetch(url.value).catch(() => null)
  if (res?.ok) data.value = keep(url.value, await res.json())
  else if (!data.value) toast.error("Couldn't load the filter", 'Discord or the dashboard had a problem. Try again.')
}
load()
const remember = () => data.value && keep(url.value, data.value)

const TABS = computed(() => [
  { key: 'filters', label: 'Filters' },
  { key: 'words', label: 'Words' },
  { key: 'links', label: 'Links' },
  { key: 'regex', label: 'Regex' },
  { key: 'exempt', label: 'Exempt' },
  { key: 'strikes', label: 'Strikes' },
  ...(data.value?.names ? [{ key: 'names', label: 'Names' }] : [])
])
const tab = ref('filters')

const WHY: Record<string, string> = {
  no_automod: 'bloob needs Manage Server to change AutoMod.',
  no_word: 'Type a word to filter.',
  word_long: 'Words can be up to 60 characters.',
  word_there: "That word's already filtered.",
  word_missing: "That word isn't filtered.",
  too_many_words: 'You can filter up to 1000 words.',
  no_filters: 'Turn a filter on first.',
  too_many_roles: 'A filter can exempt up to 20 roles.',
  too_many_channels: 'A filter can be off in up to 50 channels.',
  turn_on_first: 'Turn the filter on first.',
  bad_limit: "That threshold isn't allowed.",
  bot_timeout: 'bloob needs Timeout Members for that.',
  bot_kick: 'bloob needs Kick Members for that.',
  bot_ban: 'bloob needs Ban Members for that.',
  bot_roles: 'bloob needs Manage Roles to give the exempt role.',
  bot_nicknames: 'bloob needs Manage Nicknames to rename members.',
  role_high: "The bloob filter exempt role is above bloob's highest role.",
  hierarchy: 'You can only exempt members below you.',
  not_member: 'They have to be in the server.',
  bad_name: 'The replacement name has to be 1 to 32 characters.',
  nicknames_only: 'You need Manage Nicknames for the Name Filter.',
  names_nothing: 'Turn on Filtered Words or Dehoist first.',
  bad_site: 'Type a site like youtube.com.',
  site_there: "That site's already allowed.",
  too_many_sites: 'You can allow up to 100 sites.',
  no_pattern: 'Type a pattern.',
  pattern_long: 'Patterns can be up to 260 characters.',
  pattern_there: "That pattern's already there.",
  pattern_missing: "That pattern isn't there anymore.",
  too_many_patterns: 'Discord allows up to 10 patterns.',
  regex_first: 'Add a pattern in the Regex tab first.',
  bad_max: 'Most strikes has to be from 1 to 100.',
  bad_expire: 'Strikes expire after 0 to 720 hours.',
  bad_at: 'A level has to be from 1 to 100 strikes.',
  bad_duration: 'Pick how long the timeout lasts.'
}
async function send(method: string, path: string, patch?: Record<string, unknown>): Promise<Record<string, unknown> | null> {
  const res = await fetch(url.value + path, {
    method,
    headers: { 'content-type': 'application/json' },
    body: patch && JSON.stringify(patch)
  }).catch(() => null)
  const body = res ? await res.json().catch(() => null) : null
  if (res?.ok) return body ?? {}
  toast.error("Couldn't save", body?.error === 'refused' ? `Discord refused the AutoMod rule: ${body.text}` : WHY[body?.error] ?? 'Discord or the dashboard had a problem. Try again.')
  return null
}
const save = (patch: Record<string, unknown>) => send('PUT', '', patch)

// Filters: /filter set and /filter clear
const PUNISH: Record<string, string> = { delete: 'Delete', timeout: 'Timeout', kick: 'Kick', ban: 'Ban' }
const punishOptions = computed<SelectOption[]>(() =>
  Object.entries(PUNISH)
    .filter(([k]) => k === 'delete' || data.value?.can[k as 'timeout' | 'kick' | 'ban'])
    .map(([key, label]) => ({ key, label }))
)
const UNITS: [number, string][] = [
  [86400, 'd'],
  [3600, 'h'],
  [60, 'm'],
  [1, 's']
]
const length = (s: number) => UNITS.filter(([u]) => s >= u).reduce((out, [u, l]) => (s % u === 0 && !out ? `${s / u}${l}` : out), '') || `${s}s`
const DURATIONS = [60, 300, 600, 1800, 3600, 21600, 43200, 86400, 259200, 604800, 1209600, 2419200]
const durations = (f: Filter): SelectOption<number>[] => [...new Set([...DURATIONS, f.duration])].sort((a, b) => a - b).map((s) => ({ key: s, label: length(s) }))
const limits = (f: Filter): SelectOption<number>[] =>
  f.range ? Array.from({ length: f.range[1] - f.range[0] + 1 }, (_, i) => ({ key: f.range![0] + i, label: `At ${f.range![0] + i}` })) : []
const said = (f: Filter) => `${PUNISH[f.punishment]}${f.punishment === 'timeout' ? ` ${length(f.duration)}` : ''}`

async function setFilter(f: Filter, change: Partial<Filter>) {
  if (!(await save({ filter: f.key, ...change }))) return
  Object.assign(f, change)
  remember()
  if ('off' in change) return toast.success('Saved', f.off.length ? `${f.name} is off in ${f.off.length} channel${f.off.length === 1 ? '' : 's'}.` : `${f.name} runs in every channel.`)
  toast.success('Saved', f.enabled ? `${f.name} is on: ${f.limit ? `threshold ${f.limit}, ` : ''}${said(f)}.` : `${f.name} is off.`)
}
// "Off in": pick the channels a filter doesn't run in
const offOpen = ref<string | null>(null)
const offSearch = ref('')
const channelName = (id: string) => data.value?.channels.find((c) => c.id === id)?.name ?? 'deleted-channel'
const offChoices = computed(() => {
  const q = offSearch.value.trim().toLowerCase()
  return (data.value?.channels ?? []).filter((c) => !q || c.name.includes(q)).slice(0, 40)
})
function toggleOff(f: Filter, channel: string) {
  setFilter(f, { off: f.off.includes(channel) ? f.off.filter((c) => c !== channel) : [...f.off, channel] })
}

// Words: /filter word add, remove and reset
const wordSearch = ref('')
const shownWords = computed(() => {
  const q = wordSearch.value.trim().toLowerCase()
  return (data.value?.words ?? []).filter((w) => !q || w.includes(q))
})
const busy = ref(false)
const addingWord = ref<string | null>(null)
async function addWord() {
  const word = (addingWord.value ?? '').toLowerCase().trim()
  if (!word) return
  busy.value = true
  const ok = await save({ word: { add: word } })
  busy.value = false
  if (!ok) return
  data.value!.words = [...data.value!.words, word].sort()
  addingWord.value = null
  remember()
  toast.success('Saved', `${word} is filtered now.`)
}
async function removeWord(word: string) {
  if (!(await save({ word: { remove: word } }))) return
  data.value!.words = data.value!.words.filter((w) => w !== word)
  remember()
  toast.success('Saved', `${word} isn't filtered anymore.`)
}
// "Remove all" asks once more before it clears the list
const resetting = ref(false)
let resetTimer = 0
async function resetWords() {
  if (!resetting.value) {
    resetting.value = true
    resetTimer = window.setTimeout(() => (resetting.value = false), 4000)
    return
  }
  clearTimeout(resetTimer)
  resetting.value = false
  if (!(await save({ resetWords: true }))) return
  data.value!.words = []
  remember()
  toast.success('Saved', 'Every filtered word was removed.')
}

// Exempt: /filter exempt (role or member)
const roleColor = (r: Role) => (r.color ? `#${r.color.toString(16).padStart(6, '0')}` : 'var(--muted)')
const exemptingRole = ref<string | null>(null)
const roleOptions = computed<PickOption[]>(() =>
  (data.value?.roles ?? []).filter((r) => !data.value!.exemptRoles.some((x) => x.id === r.id)).map((r) => ({ key: r.id, label: r.name, color: roleColor(r) }))
)
async function exemptRole() {
  const id = exemptingRole.value
  if (!id) return
  const role = data.value!.roles.find((r) => r.id === id)!
  busy.value = true
  const ok = await save({ exemptRole: { add: id } })
  busy.value = false
  if (!ok) return
  data.value!.exemptRoles.push(role)
  exemptingRole.value = null
  remember()
  toast.success('Saved', `${role.name} is exempt from every filter.`)
}
async function unexemptRole(role: Role) {
  if (!(await save({ exemptRole: { remove: role.id } }))) return
  data.value!.exemptRoles = data.value!.exemptRoles.filter((r) => r.id !== role.id)
  remember()
  toast.success('Saved', `${role.name} isn't exempt anymore.`)
}
const exemptingMember = ref<{ user: User | null } | null>(null)
const search = ref('')
const found = ref<User[]>([])
let timer = 0
async function findMembers() {
  const q = search.value.trim()
  const res = await fetch(`/api/guilds/${props.guild.id}/members${q ? `?q=${encodeURIComponent(q)}` : ''}`).catch(() => null)
  const body = res?.ok ? ((await res.json()) as { members: { user: User; inServer: boolean }[] }) : null
  const have = new Set(data.value?.exemptMembers.map((u) => u.id))
  found.value = (body?.members ?? []).filter((m) => m.inServer && !have.has(m.user.id)).slice(0, 6).map((m) => m.user)
}
watch(search, () => {
  clearTimeout(timer)
  timer = window.setTimeout(findMembers, 250)
})
function openExemptMember() {
  exemptingMember.value = { user: null }
  search.value = ''
  findMembers()
}
async function exemptMember() {
  const u = exemptingMember.value?.user
  if (!u) return
  busy.value = true
  const body = await save({ exemptMember: { add: u.id } })
  busy.value = false
  if (!body) return
  data.value!.exemptMembers.push((body.user as User) ?? u)
  exemptingMember.value = null
  remember()
  toast.success('Saved', `${u.name} is exempt from every filter.`)
}
async function unexempt(u: User) {
  if (!(await save({ exemptMember: { remove: u.id } }))) return
  data.value!.exemptMembers = data.value!.exemptMembers.filter((x) => x.id !== u.id)
  remember()
  toast.success('Saved', `${u.name} isn't exempt anymore.`)
}

// Links: sites the Links filter lets through
const addingLink = ref<string | null>(null)
async function addLink() {
  const site = (addingLink.value ?? '').trim().toLowerCase().replace(/^[a-z]+:\/\//, '').replace(/^www\./, '').split(/[/?#]/)[0]
  if (!site) return
  busy.value = true
  const ok = await save({ link: { add: site } })
  busy.value = false
  if (!ok) return
  data.value!.links = [...data.value!.links, site].sort()
  addingLink.value = null
  remember()
  toast.success('Saved', `The Links filter lets ${site} through now.`)
}
async function removeLink(site: string) {
  if (!(await save({ link: { remove: site } }))) return
  data.value!.links = data.value!.links.filter((l) => l !== site)
  remember()
  toast.success('Saved', `${site} isn't allowed anymore.`)
}

// Regex: the server's own patterns (the Regex filter; the first pattern switches it on)
const addingPattern = ref<string | null>(null)
async function addPattern() {
  const pattern = (addingPattern.value ?? '').trim()
  if (!pattern) return
  busy.value = true
  const ok = await save({ pattern: { add: pattern } })
  busy.value = false
  if (!ok) return
  const first = !data.value!.patterns.length
  data.value!.patterns = [...data.value!.patterns, pattern]
  const f = data.value!.filters.find((x) => x.key === 'regex')
  if (f && first) f.enabled = true
  addingPattern.value = null
  remember()
  toast.success('Saved', 'Messages matching that pattern are filtered now.')
}
async function removePattern(pattern: string) {
  if (!(await save({ pattern: { remove: pattern } }))) return
  data.value!.patterns = data.value!.patterns.filter((p) => p !== pattern)
  remember()
  toast.success('Saved', 'The pattern was removed.')
}

// Strikes: every filter hit adds one; levels act when a member reaches a number
const ACTIONS: Record<string, string> = { timeout: 'Timeout', kick: 'Kick', ban: 'Ban' }
const ACTION_WHAT: Record<string, string> = { timeout: 'Mutes them for a while.', kick: 'Removes them; they can rejoin with an invite.', ban: 'Removes them for good.' }
const actionOptions = computed<SelectOption[]>(() =>
  Object.entries(ACTIONS)
    .filter(([k]) => data.value?.can[k as 'timeout' | 'kick' | 'ban'])
    .map(([key, label]) => ({ key, label }))
)
const levelDurations: SelectOption<number>[] = DURATIONS.map((s) => ({ key: s, label: length(s) }))
const maxStrikes = ref('')
const expireHours = ref('')
watch(
  () => [data.value?.strikes.max, data.value?.strikes.expire],
  ([max, expire]) => {
    maxStrikes.value = String(max ?? '')
    expireHours.value = String(expire ?? '')
  },
  { immediate: true }
)
async function setStrikes(change: Partial<Strikes>, text: string) {
  if (!(await save({ strikes: change }))) return
  Object.assign(data.value!.strikes, change)
  remember()
  toast.success('Saved', text)
}
function saveNumber(key: 'max' | 'expire') {
  const box = key === 'max' ? maxStrikes : expireHours
  const n = Number(box.value)
  const [low, high] = key === 'max' ? [1, 100] : [0, 720]
  if (n === data.value!.strikes[key]) return
  if (!box.value.trim() || !Number.isInteger(n) || n < low || n > high) {
    box.value = String(data.value!.strikes[key])
    return toast.error("Couldn't save", WHY[key === 'max' ? 'bad_max' : 'bad_expire'])
  }
  const plural = (x: number, w: string) => `${x} ${w}${x === 1 ? '' : 's'}`
  setStrikes({ [key]: n }, key === 'max' ? `Members hold at most ${plural(n, 'strike')}.` : n ? `Strikes clear ${plural(n, 'hour')} after the last one.` : 'Strikes stay until you clear them.')
}
const levelText = (l: Level) => `${ACTIONS[l.action] ?? l.action}${l.action === 'timeout' && l.duration ? ` ${length(l.duration)}` : ''}`
const addingLevel = ref<{ at: string; action: string; duration: number } | null>(null)
function openLevel() {
  addingLevel.value = { at: '3', action: actionOptions.value[0]?.key ?? 'timeout', duration: 3600 }
}
async function addLevel() {
  const l = addingLevel.value!
  const at = Number(l.at)
  if (!Number.isInteger(at) || at < 1 || at > 100) return toast.error("Couldn't save", WHY.bad_at)
  const level: Level = { at, action: l.action, ...(l.action === 'timeout' ? { duration: l.duration } : {}) }
  busy.value = true
  const ok = await save({ level })
  busy.value = false
  if (!ok) return
  const st = data.value!.strikes
  st.levels = [...st.levels.filter((x) => x.at !== at), level].sort((a, b) => a.at - b.at)
  addingLevel.value = null
  remember()
  toast.success('Saved', `At ${at} strike${at === 1 ? '' : 's'}: ${levelText(level).toLowerCase()}.`)
}
async function removeLevel(at: number) {
  if (!(await save({ removeLevel: at }))) return
  data.value!.strikes.levels = data.value!.strikes.levels.filter((l) => l.at !== at)
  remember()
  toast.success('Saved', `The level at ${at} strike${at === 1 ? '' : 's'} was removed.`)
}
async function clearPoints(u: User) {
  if (!(await save({ clearPoints: u.id }))) return
  data.value!.points = data.value!.points.filter((p) => p.user.id !== u.id)
  remember()
  toast.success('Saved', `Cleared ${u.name}'s strikes.`)
}

// Names: /filter names menu and cleanup
async function setNames(change: Partial<Names>) {
  if (!(await save({ names: change }))) return
  Object.assign(data.value!.names!, change)
  remember()
  toast.success('Saved', 'name' in change ? `Filtered names become ${change.name}.` : `The Name Filter is ${data.value!.names!.enabled ? 'on' : 'off'}.`)
}
const replacement = ref('')
watch(
  () => data.value?.names?.name,
  (v) => (replacement.value = v ?? ''),
  { immediate: true }
)
function saveReplacement() {
  const name = replacement.value.trim()
  if (name === data.value?.names?.name) return
  if (!name) {
    replacement.value = data.value?.names?.name ?? ''
    return toast.error("Couldn't save", WHY.bad_name)
  }
  setNames({ name })
}
const cleaning = ref(false)
async function cleanup() {
  cleaning.value = true
  const body = await send('POST', '/cleanup')
  cleaning.value = false
  if (!body) return
  const { renamed, skipped } = body as { renamed: number; skipped: number }
  if (!renamed && !skipped) return toast.info('Nothing to clean', 'No member names need cleaning.')
  toast.success('Cleaned up', `Renamed ${renamed} member${renamed === 1 ? '' : 's'}${skipped ? `, couldn't rename ${skipped} (above bloob's role or the owner)` : ''}.`)
}

function onDown(e: PointerEvent) {
  const t = e.target as Node
  if (offOpen.value && !(t as Element).closest?.('.offpick')) offOpen.value = null
}
onMounted(() => window.addEventListener('pointerdown', onDown))
onBeforeUnmount(() => window.removeEventListener('pointerdown', onDown))
const avatar = (u: User) =>
  u.avatar ? `https://cdn.discordapp.com/avatars/${u.id}/${u.avatar}.webp?size=64` : `https://cdn.discordapp.com/embed/avatars/${Number((BigInt(u.id) >> 22n) % 6n)}.png`
</script>

<template>
  <section class="intro">
    <div class="head">
      <div>
        <h1>Filter</h1>
        <p class="m">Block words, invites, links, spam and more with Discord AutoMod.</p>
      </div>
      <Tabs v-model="tab" :options="TABS" />
    </div>
    <hr />
  </section>

  <div v-if="!data" class="box sk sk-box" style="height: 320px" />
  <div v-else-if="!data.automod && tab !== 'strikes' && tab !== 'names'" class="box empty">
    <span class="eicon"><Icon name="alert" /></span>
    <strong>bloob can't read AutoMod</strong>
    <p class="m">Give bloob Manage Server in {{ guild.name }} to use the filter.</p>
  </div>

  <div v-else-if="tab === 'filters'" class="box rows secrows">
    <div v-for="f in data.filters" :key="f.key" class="row">
      <span>{{ f.name }}</span>
      <span class="rowend">
        <div v-if="f.enabled" class="ownerpick offpick">
          <button type="button" class="pill sm" :aria-expanded="offOpen === f.key" @click="offOpen = offOpen === f.key ? null : f.key; offSearch = ''">
            {{ f.off.length ? `Off in ${f.off.length}` : 'Every channel' }}
          </button>
          <Transition name="amenu">
            <div v-if="offOpen === f.key" class="ownermenu">
              <input v-model="offSearch" class="field" placeholder="Search channels" aria-label="Search channels" autofocus />
              <div class="picklist">
                <button v-for="ch in f.off.filter((id) => !data!.channels.some((c) => c.id === id))" :key="ch" type="button" class="pickrow on" @click="toggleOff(f, ch)">
                  <Icon name="check" />#{{ channelName(ch) }}
                </button>
                <button v-for="ch in offChoices" :key="ch.id" type="button" class="pickrow" :class="{ on: f.off.includes(ch.id) }" @click="toggleOff(f, ch.id)">
                  <Icon :name="f.off.includes(ch.id) ? 'check' : 'hash'" />{{ ch.name }}
                </button>
              </div>
            </div>
          </Transition>
        </div>
        <Select v-if="f.range" :model-value="f.limit!" :options="limits(f)" :label="`${f.name} threshold`" @update:model-value="setFilter(f, { limit: $event })" />
        <Select :model-value="f.punishment" :options="punishOptions" :label="`${f.name} punishment`" @update:model-value="setFilter(f, { punishment: $event })" />
        <Select v-if="f.punishment === 'timeout'" :model-value="f.duration" :options="durations(f)" :label="`${f.name} timeout length`" @update:model-value="setFilter(f, { duration: $event })" />
        <button type="button" role="switch" class="switch" :aria-checked="f.enabled" :aria-label="f.name" @click="setFilter(f, { enabled: !f.enabled })" />
      </span>
    </div>
  </div>

  <template v-else-if="tab === 'words'">
    <p class="m slead">Messages containing these words are filtered, matched without case. * is a wildcard.</p>
    <div class="shead spread">
      <h2>Filtered words <span class="hcount">{{ data.words.length }}</span></h2>
      <div class="sheadend">
        <button v-if="data.words.length" type="button" class="pill sm" @click="resetWords">{{ resetting ? 'Sure? Remove all' : 'Remove all' }}</button>
        <button type="button" class="pill sm light" @click="addingWord = ''"><Icon name="plus" />Add word</button>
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
      <strong>No filtered words</strong>
      <p class="m">Add the words that shouldn't be said here.</p>
    </div>
  </template>

  <template v-else-if="tab === 'links'">
    <p class="m slead">The Links filter blocks every link except these sites{{ data.filters.find((f) => f.key === 'links')?.enabled ? '' : '. Turn it on in Filters' }}.</p>
    <div class="shead spread">
      <h2>Allowed sites <span class="hcount">{{ data.links.length }}</span></h2>
      <button type="button" class="pill sm light" @click="addingLink = ''"><Icon name="plus" />Allow a site</button>
    </div>
    <div v-if="data.links.length" class="box stable">
      <div class="sthead fcols"><span>Site</span><span /></div>
      <div v-for="l in data.links" :key="l" class="strow static fcols">
        <span><code class="ftag">{{ l }}</code></span>
        <span class="scell"><button type="button" class="rowx" :aria-label="`Stop allowing ${l}`" @click="removeLink(l)">×</button></span>
      </div>
    </div>
    <div v-else class="box empty">
      <span class="eicon"><Icon name="link" /></span>
      <strong>No allowed sites</strong>
      <p class="m">Let trusted sites through the Links filter, like youtube.com or tenor.com.</p>
    </div>
  </template>

  <template v-else-if="tab === 'regex'">
    <p class="m slead">Messages matching any of these patterns are filtered by the Regex filter. Discord reads them as Rust regex.</p>
    <div class="shead spread">
      <h2>Patterns <span class="hcount">{{ data.patterns.length }}/10</span></h2>
      <button type="button" class="pill sm light" :disabled="data.patterns.length >= 10" @click="addingPattern = ''"><Icon name="plus" />Add pattern</button>
    </div>
    <div v-if="data.patterns.length" class="box stable">
      <div class="sthead fcols"><span>Pattern</span><span /></div>
      <div v-for="p in data.patterns" :key="p" class="strow static fcols">
        <span><code class="ftag">{{ p }}</code></span>
        <span class="scell"><button type="button" class="rowx" aria-label="Remove this pattern" @click="removePattern(p)">×</button></span>
      </div>
    </div>
    <div v-else class="box empty">
      <span class="eicon"><Icon name="filter" /></span>
      <strong>No patterns</strong>
      <p class="m">Catch what words can't, like phone numbers or repeated letters.</p>
    </div>
  </template>

  <template v-else-if="tab === 'exempt'">
    <p class="m slead">Members with these roles are never filtered.</p>
    <div class="shead spread">
      <h2>Exempt roles <span class="hcount">{{ data.exemptRoles.length }}</span></h2>
      <button type="button" class="pill sm light" @click="exemptingRole = ''"><Icon name="plus" />Exempt role</button>
    </div>
    <div v-if="data.exemptRoles.length" class="box stable">
      <div class="sthead fcols"><span>Role</span><span /></div>
      <div v-for="r in data.exemptRoles" :key="r.id" class="strow static fcols">
        <span><span class="chip"><i :style="{ background: roleColor(r) }" />{{ r.name }}</span></span>
        <span class="scell"><button type="button" class="rowx" :aria-label="`Stop exempting ${r.name}`" @click="unexemptRole(r)">×</button></span>
      </div>
    </div>
    <div v-else class="box empty">
      <span class="eicon"><Icon name="shielduser" /></span>
      <strong>No exempt roles</strong>
      <p class="m">Exempt your staff roles so the filter never gets in their way.</p>
    </div>

    <div class="shead spread fgap">
      <h2>Exempt members <span class="hcount">{{ data.exemptMembers.length }}</span></h2>
      <button type="button" class="pill sm light" @click="openExemptMember"><Icon name="plus" />Exempt member</button>
    </div>
    <div v-if="data.exemptMembers.length" class="box stable">
      <div class="sthead fcols3"><span>Member</span><span>User ID</span><span /></div>
      <div v-for="u in data.exemptMembers" :key="u.id" class="strow static fcols3">
        <RouterLink :to="`/server/${guild.id}/members/${u.id}`" class="userlink"><img :src="avatar(u)" alt="" /><b>{{ u.name }}</b></RouterLink>
        <span><button type="button" class="pid" title="Copy user ID" @click="copy(u.id, `User ID ${u.id}`)">{{ u.id }}</button></span>
        <span class="scell"><button type="button" class="rowx" :aria-label="`Stop exempting ${u.name}`" @click="unexempt(u)">×</button></span>
      </div>
    </div>
    <div v-else class="box empty">
      <span class="eicon"><Icon name="user" /></span>
      <strong>No exempt members</strong>
      <p class="m">bloob gives them its "bloob filter exempt" role, so every filter skips them.</p>
    </div>
  </template>

  <template v-else-if="tab === 'strikes'">
    <div class="box fstrikes">
      <div class="fstrikehead">
        <span class="sicon" :class="{ on: data.strikes.enabled }"><Icon name="levels" /></span>
        <div class="stext">
          <strong>Strikes</strong>
          <p class="m">Every filter hit adds a strike. Levels decide what happens as they add up.</p>
        </div>
        <button
          type="button"
          role="switch"
          class="switch"
          :aria-checked="data.strikes.enabled"
          aria-label="Strikes"
          @click="setStrikes({ enabled: !data.strikes.enabled }, `Strikes are ${data.strikes.enabled ? 'off' : 'on'}.`)"
        />
      </div>
      <div class="dlgrow">
        <span><b>Most strikes</b><small>A member never holds more than this many.</small></span>
        <label class="dlgnum"><input v-model="maxStrikes" class="field" inputmode="numeric" maxlength="3" aria-label="Most strikes" @blur="saveNumber('max')" @keydown.enter="($event.target as HTMLInputElement).blur()" />strikes</label>
      </div>
      <div class="dlgrow">
        <span><b>Strikes expire after</b><small>They clear this many hours after the last one, up to 720. 0 keeps them.</small></span>
        <label class="dlgnum"><input v-model="expireHours" class="field" inputmode="numeric" maxlength="3" aria-label="Strikes expire after" @blur="saveNumber('expire')" @keydown.enter="($event.target as HTMLInputElement).blur()" />hours</label>
      </div>
    </div>

    <p class="m slead">What bloob does when a member reaches a number of strikes.</p>
    <div class="shead spread">
      <h2>Strike levels <span class="hcount">{{ data.strikes.levels.length }}</span></h2>
      <button type="button" class="pill sm light" :disabled="!actionOptions.length" @click="openLevel"><Icon name="plus" />Add level</button>
    </div>
    <div v-if="data.strikes.levels.length" class="box stable">
      <div class="sthead fcols3"><span>Strikes</span><span>Action</span><span /></div>
      <div v-for="l in data.strikes.levels" :key="l.at" class="strow static fcols3">
        <span class="sname"><b>{{ l.at }} strike{{ l.at === 1 ? '' : 's' }}</b></span>
        <span><span class="cbadge" :class="{ hard: l.action === 'ban' }">{{ levelText(l) }}</span></span>
        <span class="scell"><button type="button" class="rowx" :aria-label="`Remove the level at ${l.at}`" @click="removeLevel(l.at)">×</button></span>
      </div>
    </div>
    <div v-else class="box empty">
      <span class="eicon"><Icon name="levels" /></span>
      <strong>No strike levels</strong>
      <p class="m">Without levels, strikes are counted but never escalate.</p>
    </div>

    <div class="shead fgap"><h2>Members with strikes <span class="hcount">{{ data.points.length }}</span></h2></div>
    <div v-if="data.points.length" class="box stable">
      <div class="sthead fcols3"><span>Member</span><span>Strikes</span><span /></div>
      <div v-for="p in data.points" :key="p.user.id" class="strow static fcols3">
        <RouterLink :to="`/server/${guild.id}/members/${p.user.id}`" class="userlink"><img :src="avatar(p.user)" alt="" /><b>{{ p.user.name }}</b></RouterLink>
        <span class="scell">{{ p.points }}</span>
        <span class="scell"><button type="button" class="rowx" :aria-label="`Clear ${p.user.name}'s strikes`" @click="clearPoints(p.user)">×</button></span>
      </div>
    </div>
    <div v-else class="box empty">
      <span class="eicon"><Icon name="team" /></span>
      <strong>Nobody has strikes</strong>
      <p class="m">Members show up here once a filter catches them.</p>
    </div>
  </template>

  <template v-else-if="tab === 'names' && data.names">
    <div class="box rows">
      <div class="row">
        <span>Name filter</span>
        <button type="button" role="switch" class="switch" :aria-checked="data.names.enabled" aria-label="Name Filter" @click="setNames({ enabled: !data.names.enabled })" />
      </div>
    </div>
    <div class="box rows">
      <div class="row">
        <span>Filtered words</span>
        <button type="button" role="switch" class="switch" :aria-checked="data.names.words" aria-label="Filtered Words" @click="setNames({ words: !data.names.words })" />
      </div>
      <div class="row">
        <span>Dehoist</span>
        <button type="button" role="switch" class="switch" :aria-checked="data.names.dehoist" aria-label="Dehoist" @click="setNames({ dehoist: !data.names.dehoist })" />
      </div>
      <div class="row">
        <span>Replacement name</span>
        <input v-model="replacement" class="field namefield" maxlength="32" aria-label="Replacement name" @blur="saveReplacement" @keydown.enter="($event.target as HTMLInputElement).blur()" />
      </div>
      <div class="row">
        <span>Clean up names</span>
        <button type="button" class="pill sm" :disabled="cleaning || !data.can.nicknames" @click="cleanup">{{ cleaning ? 'Cleaning…' : 'Clean up' }}</button>
      </div>
    </div>
  </template>

  <Modal v-if="addingWord !== null" title="Add a word" sub="Messages containing it are filtered." action="Add word" :busy="busy" :disabled="!addingWord.trim()" @close="addingWord = null" @submit="addWord">
    <span class="dlglabel">Word</span>
    <input v-model="addingWord" class="field dlgsearch" maxlength="60" placeholder="A word, * is a wildcard" aria-label="Word" autofocus />
  </Modal>

  <Modal v-if="addingLink !== null" title="Allow a site" sub="Links to it get through the Links filter." action="Allow site" :busy="busy" :disabled="!addingLink.trim()" @close="addingLink = null" @submit="addLink">
    <span class="dlglabel">Site</span>
    <input v-model="addingLink" class="field dlgsearch" maxlength="80" placeholder="youtube.com" aria-label="Site" autofocus />
    <p class="m dlgnote">Its subdomains are allowed too.</p>
  </Modal>

  <Modal v-if="addingPattern !== null" title="Add a pattern" sub="Messages matching it are filtered." action="Add pattern" :busy="busy" :disabled="!addingPattern.trim()" @close="addingPattern = null" @submit="addPattern">
    <span class="dlglabel">Pattern</span>
    <input v-model="addingPattern" class="field dlgsearch mono" maxlength="260" placeholder="\d{3}-\d{3}-\d{4}" aria-label="Pattern" autofocus />
    <p class="m dlgnote">Up to 260 characters. Discord refuses a pattern it can't read.</p>
  </Modal>

  <Modal v-if="exemptingRole !== null" title="Exempt a role" sub="Members with this role skip every filter." action="Exempt role" :busy="busy" :disabled="!exemptingRole" @close="exemptingRole = null" @submit="exemptRole">
    <span class="dlglabel">Role</span>
    <Pick v-model="exemptingRole" :options="roleOptions" placeholder="Pick a role" label="Role" search="Search roles" />
  </Modal>

  <Modal v-if="exemptingMember" title="Exempt a member" sub="bloob gives them the bloob filter exempt role." action="Exempt member" :busy="busy" :disabled="!exemptingMember.user" @close="exemptingMember = null" @submit="exemptMember">
    <span class="dlglabel">Member</span>
    <div v-if="exemptingMember.user" class="dlgpicked">
      <span class="userlink"><img :src="avatar(exemptingMember.user)" alt="" /><b>{{ exemptingMember.user.name }}</b></span>
      <button type="button" class="rowx" aria-label="Pick someone else" @click="exemptingMember.user = null">×</button>
    </div>
    <template v-else>
      <div class="dlgfind">
        <label class="picksearch"><Icon name="search" /><input v-model="search" placeholder="Type a name or user ID to find a member" aria-label="Search members" autofocus /></label>
        <div class="dlgfound">
          <button v-for="u in found" :key="u.id" type="button" class="pickrow" @click="exemptingMember.user = u"><img :src="avatar(u)" alt="" />{{ u.name }}</button>
          <p v-if="!found.length" class="m pnone">No members found.</p>
        </div>
      </div>
    </template>
  </Modal>

  <Modal v-if="addingLevel" title="Add strike level" sub="Saving a number that already has a level replaces it." action="Save level" :busy="busy" :disabled="!addingLevel.at" @close="addingLevel = null" @submit="addLevel">
    <div class="dlgrows">
      <div class="dlgrow">
        <span><b>Strikes</b><small>From 1 to 100.</small></span>
        <label class="dlgnum"><input v-model="addingLevel.at" class="field" inputmode="numeric" maxlength="3" aria-label="Strikes" />strikes</label>
      </div>
    </div>
    <span class="dlglabel">Action</span>
    <Select v-model="addingLevel.action" :options="actionOptions" label="Action" class="dlgselect" />
    <p class="m dlgnote">{{ ACTION_WHAT[addingLevel.action] }}</p>
    <template v-if="addingLevel.action === 'timeout'">
      <span class="dlglabel">Timeout length</span>
      <Select v-model="addingLevel.duration" :options="levelDurations" label="Timeout length" class="dlgselect" />
    </template>
  </Modal>
</template>
