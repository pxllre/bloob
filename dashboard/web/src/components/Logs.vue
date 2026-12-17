<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { keep, peek } from '../cache.ts'
import { toast } from '../toast.ts'
import Icon from './Icon.vue'
import Modal from './Modal.vue'
import Pick, { type PickOption } from './Pick.vue'
import Tabs from './Tabs.vue'

// the bot's /logs menu, /logs add and /logs forum (commands/server/logs.py), laid out like greed's Logging page.
// Every change goes through the bot (services/settings_web.py), which keeps the panel's rules.
type User = { id: string; name: string; avatar: string | null }
type Channel = { id: string; name: string; type: 'text' | 'news' | 'thread' | 'forum' | 'voice' | 'stage' | 'category'; parent: string | null }
type Group = { id: string; name: string; channel: string; channelName: string | null; enabled: boolean; events: string[] }
type Category = { key: string; title: string; events: { key: string; label: string }[] }
type Data = {
  groups: Group[]
  ignoreBots: boolean
  ignored: { channels: string[]; roles: string[]; members: User[] }
  categories: Category[]
  channels: Channel[]
  roles: { id: string; name: string; color: number; managed: boolean }[]
}

const props = defineProps<{ guild: { id: string; name: string } }>()
const url = computed(() => `/api/guilds/${props.guild.id}/logs`)
const data = ref<Data | null>(peek<Data>(url.value))
const failed = ref(false)

async function load() {
  const res = await fetch(url.value).catch(() => null)
  if (res?.ok) {
    data.value = keep(url.value, (await res.json()) as Data)
    failed.value = false
  } else failed.value = !data.value
}
load()

async function send(body: Record<string, unknown>): Promise<Record<string, unknown> | null> {
  const res = await fetch(url.value, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }).catch(() => null)
  const out = res ? await res.json().catch(() => ({})) : {}
  if (res?.ok) return out
  toast.error("Couldn't save", res && out.error && !['offline', 'not_found', 'bad_request'].includes(out.error) ? out.error : "bloob isn't answering. Try again in a moment.")
  return null
}

// a category's icon, like the log cards' icons
const ICONS: Record<string, string> = {
  messages: 'chatx', members: 'user', voice: 'mic', roles: 'shielduser', channels: 'folder', threads: 'message', invites: 'mailsend',
  emojis: 'smile', server: 'grid', automod: 'filter', mod: 'hammer', cases: 'logs', filters: 'filter', tickets: 'ticket',
  voicemaster: 'volume', rolefeatures: 'shielduser', community: 'calendar', giveaways: 'gift', confessions: 'square', settings: 'sliders'
}
const channelById = computed(() => new Map((data.value?.channels ?? []).map((c) => [c.id, c])))
const roleById = computed(() => new Map((data.value?.roles ?? []).map((r) => [r.id, r])))
const totalEvents = computed(() => data.value?.categories.reduce((n, c) => n + c.events.length, 0) ?? 0)
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

// ---- log channels: add, edit, switch, remove ----
const LOGGABLE = new Set(['text', 'news', 'thread'])
const form = ref<{ id: string | null; channel: string; name: string; events: Set<string> } | null>(null)
const expanded = ref<string | null>(null)
const busy = ref(false)
const channelOptions = computed<PickOption[]>(() =>
  (data.value?.channels ?? [])
    .filter((c) => LOGGABLE.has(c.type) || (c.type === 'forum' && !form.value?.id))
    .map((c) => ({ key: c.id, label: `${c.type === 'thread' ? '› ' : '#'}${c.name}`, meta: c.type === 'forum' ? 'Forum' : c.parent ?? undefined }))
)
const forum = computed(() => !!form.value && channelById.value.get(form.value.channel)?.type === 'forum')

function openAdd() {
  form.value = { id: null, channel: '', name: '', events: new Set() }
  expanded.value = null
}
function openEdit(g: Group) {
  form.value = { id: g.id, channel: g.channel, name: g.name, events: new Set(g.events) }
  expanded.value = null
}
const picked = (c: Category) => c.events.filter((e) => form.value!.events.has(e.key)).length
function toggleCategory(c: Category) {
  const all = picked(c) === c.events.length
  for (const e of c.events) all ? form.value!.events.delete(e.key) : form.value!.events.add(e.key)
}
function toggleEvent(key: string) {
  const ev = form.value!.events
  ev.has(key) ? ev.delete(key) : ev.add(key)
}
function toggleAll() {
  const f = form.value!
  f.events = f.events.size === totalEvents.value ? new Set() : new Set(data.value!.categories.flatMap((c) => c.events.map((e) => e.key)))
}
async function submitGroup() {
  const f = form.value!
  // keep the bot's order of events
  const events = data.value!.categories.flatMap((c) => c.events.map((e) => e.key)).filter((k) => f.events.has(k))
  busy.value = true
  const out = f.id
    ? await send({ action: 'edit', group: f.id, channel: f.channel, name: f.name, events })
    : await send({ action: 'add', channel: f.channel, name: f.name, events })
  busy.value = false
  if (!out) return
  const where = channelById.value.get(f.channel)?.name
  if (out.posts) toast.success('Saved', `bloob made ${plural(Number(out.posts), 'log post')} in #${where}.`)
  else toast.success('Saved', f.id ? `${f.name || 'The log channel'} logs ${plural(events.length, 'event')} now.` : `bloob logs ${plural(events.length, 'event')} in #${where} now.`)
  form.value = null
  await load()
}
async function setEnabled(g: Group) {
  if (!(await send({ action: 'edit', group: g.id, enabled: !g.enabled }))) return
  g.enabled = !g.enabled
  keep(url.value, data.value)
  toast.success('Saved', `${g.name} is ${g.enabled ? 'on' : 'off'}.`)
}
const removing = ref<Group | null>(null)
async function removeGroup() {
  const g = removing.value!
  busy.value = true
  const ok = await send({ action: 'remove', group: g.id })
  busy.value = false
  if (!ok) return
  removing.value = null
  data.value!.groups = data.value!.groups.filter((x) => x.id !== g.id)
  keep(url.value, data.value)
  toast.success('Removed', `bloob stopped logging to ${g.name}.`)
}

// ---- ignored: channels, members and roles, plus bots ----
type Kind = 'channels' | 'members' | 'roles'
const KINDS = [
  { key: 'channels' as const, label: 'Channel', icon: 'hash' },
  { key: 'members' as const, label: 'Member', icon: 'user' },
  { key: 'roles' as const, label: 'Role', icon: 'shielduser' }
]
const ignoring = ref<{ kind: Kind; id: string; user: User | null } | null>(null)
const ignoredCount = computed(() => (data.value ? data.value.ignored.channels.length + data.value.ignored.members.length + data.value.ignored.roles.length : 0))
const ignoreChannelOptions = computed<PickOption[]>(() =>
  (data.value?.channels ?? [])
    .filter((c) => !data.value!.ignored.channels.includes(c.id))
    .map((c) => ({ key: c.id, label: c.type === 'category' ? c.name : `${c.type === 'thread' ? '› ' : '#'}${c.name}`, meta: c.type === 'category' ? 'Category' : c.parent ?? undefined }))
)
const ignoreRoleOptions = computed<PickOption[]>(() => (data.value?.roles ?? []).filter((r) => !data.value!.ignored.roles.includes(r.id)).map((r) => ({ key: r.id, label: `@${r.name}` })))
watch(
  () => ignoring.value?.kind,
  () => {
    if (!ignoring.value) return
    ignoring.value.id = ''
    ignoring.value.user = null
    search.value = ''
    if (ignoring.value.kind === 'members') findMembers()
  }
)
// members: search the server like the Security page's picker
const search = ref('')
const found = ref<User[]>([])
let timer = 0
async function findMembers() {
  const q = search.value.trim()
  const res = await fetch(`/api/guilds/${props.guild.id}/members${q ? `?q=${encodeURIComponent(q)}` : ''}`).catch(() => null)
  const body = res?.ok ? ((await res.json()) as { members: { user: User; inServer: boolean }[] }) : null
  const have = new Set(data.value?.ignored.members.map((u) => u.id))
  found.value = (body?.members ?? []).filter((m) => m.inServer && !have.has(m.user.id)).slice(0, 6).map((m) => m.user)
}
watch(search, () => {
  clearTimeout(timer)
  timer = window.setTimeout(findMembers, 250)
})
function pickMember(u: User) {
  ignoring.value!.id = u.id
  ignoring.value!.user = u
}
function ignoredName(kind: Kind, id: string) {
  if (kind === 'channels') {
    const c = channelById.value.get(id)
    return c ? (c.type === 'category' ? c.name : `#${c.name}`) : 'Deleted channel'
  }
  const r = roleById.value.get(id)
  return r ? `@${r.name}` : 'Deleted role'
}
async function submitIgnore() {
  const i = ignoring.value!
  busy.value = true
  const out = await send({ action: 'ignore', kind: i.kind, id: i.id, on: true })
  busy.value = false
  if (!out) return
  const d = data.value!
  if (i.kind === 'members') d.ignored.members.push((out.user as User) ?? i.user!)
  else d.ignored[i.kind].push(i.id)
  keep(url.value, d)
  toast.success('Saved', `bloob ignores ${i.kind === 'members' ? i.user!.name : ignoredName(i.kind, i.id)} now.`)
  ignoring.value = null
}
async function unignore(kind: Kind, id: string, name: string) {
  if (!(await send({ action: 'ignore', kind, id, on: false }))) return
  const d = data.value!
  if (kind === 'members') d.ignored.members = d.ignored.members.filter((u) => u.id !== id)
  else d.ignored[kind] = d.ignored[kind].filter((x) => x !== id)
  keep(url.value, d)
  toast.success('Saved', `bloob logs ${name} again.`)
}
async function setIgnoreBots() {
  const d = data.value!
  if (!(await send({ action: 'ignoreBots', on: !d.ignoreBots }))) return
  d.ignoreBots = !d.ignoreBots
  keep(url.value, d)
  toast.success('Saved', d.ignoreBots ? "bloob doesn't log what bots do now." : 'bloob logs what bots do again.')
}

const avatar = (u: User) =>
  u.avatar ? `https://cdn.discordapp.com/avatars/${u.id}/${u.avatar}.webp?size=64` : `https://cdn.discordapp.com/embed/avatars/${Number((BigInt(u.id) >> 22n) % 6n)}.png`
const hex = (n: number) => (n ? `#${n.toString(16).padStart(6, '0')}` : 'var(--muted)')
</script>

<template>
  <section class="intro">
    <div class="head">
      <div>
        <h1>Server Logs</h1>
        <p class="m">Post server events to log channels, and skip the noise.</p>
      </div>
    </div>
    <hr />
  </section>

  <p v-if="failed" class="err">bloob isn't answering right now. Refresh to try again.</p>
  <template v-else-if="data">
    <p class="m slead">Each channel gets the events you pick. One channel can carry any mix.</p>
    <div class="shead spread">
      <h2>Log channels <span class="hcount">{{ data.groups.length }}</span></h2>
      <button type="button" class="pill light" @click="openAdd"><Icon name="plus" />Add log channel</button>
    </div>
    <div v-if="!data.groups.length" class="box empty">
      <span class="eicon"><Icon name="logs" /></span>
      <strong>Nothing is logged yet</strong>
      <p class="m">Add a channel and pick which events bloob should post there.</p>
    </div>
    <div v-else class="box rows">
      <div v-for="g in data.groups" :key="g.id" class="row logrow">
        <span class="logname">
          <strong>{{ g.name }}</strong>
          <span class="m">{{ g.channelName ? `#${g.channelName}` : 'Unknown channel' }} · {{ g.events.length }} of {{ totalEvents }} events</span>
        </span>
        <span class="rowend">
          <button type="button" role="switch" class="switch" :aria-checked="g.enabled" :aria-label="`${g.name} on or off`" @click="setEnabled(g)" />
          <button type="button" class="iconbtn" :aria-label="`Edit ${g.name}`" @click="openEdit(g)"><Icon name="pencil" /></button>
          <button type="button" class="iconbtn" :aria-label="`Remove ${g.name}`" @click="removing = g"><Icon name="trash" /></button>
        </span>
      </div>
    </div>

    <p class="m slead">bloob never logs what happens in these channels or what these members and roles do.</p>
    <div class="shead spread">
      <h2>Ignored <span class="hcount">{{ ignoredCount }}</span></h2>
      <button type="button" class="pill light" @click="ignoring = { kind: 'channels', id: '', user: null }"><Icon name="plus" />Ignore</button>
    </div>
    <div class="box rows">
      <div class="row">
        <span>Ignore bots</span>
        <button type="button" role="switch" class="switch" :aria-checked="data.ignoreBots" aria-label="Ignore bots" @click="setIgnoreBots" />
      </div>
    </div>
    <div v-if="!ignoredCount" class="box empty">
      <span class="eicon"><Icon name="eyeoff" /></span>
      <strong>Nothing is ignored</strong>
      <p class="m">Every channel, member and role is logged.</p>
    </div>
    <div v-else class="box rows">
      <div v-for="cid in data.ignored.channels" :key="cid" class="row">
        <span class="ignname"><Icon name="hash" />{{ ignoredName('channels', cid) }}</span>
        <button type="button" class="iconbtn" :aria-label="`Stop ignoring ${ignoredName('channels', cid)}`" @click="unignore('channels', cid, ignoredName('channels', cid))"><Icon name="close" /></button>
      </div>
      <div v-for="u in data.ignored.members" :key="u.id" class="row">
        <RouterLink :to="`/server/${guild.id}/members/${u.id}`" class="userlink"><img :src="avatar(u)" alt="" />{{ u.name }}</RouterLink>
        <button type="button" class="iconbtn" :aria-label="`Stop ignoring ${u.name}`" @click="unignore('members', u.id, u.name)"><Icon name="close" /></button>
      </div>
      <div v-for="rid in data.ignored.roles" :key="rid" class="row">
        <span class="ignname"><i class="roledot" :style="{ background: hex(roleById.get(rid)?.color ?? 0) }" />{{ ignoredName('roles', rid) }}</span>
        <button type="button" class="iconbtn" :aria-label="`Stop ignoring ${ignoredName('roles', rid)}`" @click="unignore('roles', rid, ignoredName('roles', rid))"><Icon name="close" /></button>
      </div>
    </div>
  </template>
  <template v-else>
    <div class="box sk sk-box" style="height: 200px" />
    <div class="box sk sk-box" style="height: 200px; margin-top: 18px" />
  </template>

  <Modal
    v-if="form && data"
    :title="form.id ? 'Edit log channel' : 'Add log channel'"
    :sub="forum ? 'bloob makes one post in this forum for each kind of event you pick.' : 'bloob posts here for every event you pick.'"
    :action="form.id ? 'Save' : forum ? 'Create posts' : 'Add channel'"
    :busy="busy"
    :disabled="!form.channel || !form.events.size"
    @close="form = null"
    @submit="submitGroup"
  >
    <label class="flabel">Channel</label>
    <Pick v-model="form.channel" :options="channelOptions" placeholder="Pick a channel" search="Search channels" label="Channel" />
    <p class="mhint m">{{ forum ? 'A forum gets one post per kind of event.' : 'Where these events are posted. A text or announcement channel, a thread, or a forum.' }}</p>

    <template v-if="!forum">
      <label class="flabel" for="logname">Name</label>
      <input id="logname" v-model="form.name" class="field mfield" maxlength="32" :placeholder="form.id ? '' : 'From the channel\'s name'" />
    </template>

    <div class="flabel evhead">
      <span>Events <span class="m">{{ form.events.size }} of {{ totalEvents }}</span></span>
      <button type="button" class="linkbtn" @click="toggleAll">{{ form.events.size === totalEvents ? 'Clear all' : 'Pick all' }}</button>
    </div>
    <div class="evgrid">
      <div v-for="c in data.categories" :key="c.key" class="evcard" :class="{ on: picked(c) > 0, open: expanded === c.key }">
        <button type="button" class="evmain" :aria-pressed="picked(c) === c.events.length" @click="toggleCategory(c)">
          <span class="evicon"><Icon :name="ICONS[c.key] ?? 'logs'" /></span>
          <span class="evcheck" :class="{ all: picked(c) === c.events.length, some: picked(c) > 0 && picked(c) < c.events.length }"><Icon v-if="picked(c) === c.events.length" name="check" /></span>
          <strong>{{ c.title }}</strong>
          <span class="m">{{ c.events.map((e) => e.label).join(', ') }}</span>
        </button>
        <button type="button" class="evmore" :aria-expanded="expanded === c.key" @click="expanded = expanded === c.key ? null : c.key">
          {{ picked(c) }} of {{ c.events.length }}<Icon name="chevron" />
        </button>
        <div v-if="expanded === c.key" class="evlist">
          <button v-for="e in c.events" :key="e.key" type="button" class="evchip" :class="{ on: form.events.has(e.key) }" :aria-pressed="form.events.has(e.key)" @click="toggleEvent(e.key)">
            <Icon v-if="form.events.has(e.key)" name="check" />{{ e.label }}
          </button>
        </div>
      </div>
    </div>
  </Modal>

  <Modal v-if="removing" title="Remove log channel" :sub="`bloob stops posting ${removing.name}'s events. The channel itself stays.`" action="Remove" danger :busy="busy" @close="removing = null" @submit="removeGroup" />

  <Modal
    v-if="ignoring && data"
    title="Ignore a channel, member or role"
    sub="Events in this channel, or done by this member or anyone with this role, are never logged."
    action="Ignore"
    :busy="busy"
    :disabled="!ignoring.id"
    @close="ignoring = null"
    @submit="submitIgnore"
  >
    <label class="flabel">What to ignore</label>
    <Tabs v-model="ignoring.kind" :options="KINDS" class="mtabs" />
    <template v-if="ignoring.kind === 'channels'">
      <label class="flabel">Channel</label>
      <Pick v-model="ignoring.id" :options="ignoreChannelOptions" placeholder="Pick a channel" search="Search channels" label="Channel" />
      <p class="mhint m">A category covers every channel in it.</p>
    </template>
    <template v-else-if="ignoring.kind === 'roles'">
      <label class="flabel">Role</label>
      <Pick v-model="ignoring.id" :options="ignoreRoleOptions" placeholder="Pick a role" search="Search roles" label="Role" />
    </template>
    <template v-else>
      <label class="flabel" for="ignsearch">Member</label>
      <input id="ignsearch" v-model="search" class="field mfield" placeholder="Search members" autocomplete="off" />
      <div class="picklist mpick">
        <button v-for="u in found" :key="u.id" type="button" class="pickrow" :class="{ on: ignoring.id === u.id }" @click="pickMember(u)">
          <img :src="avatar(u)" alt="" />{{ u.name }}<Icon v-if="ignoring.id === u.id" name="check" class="pickok" />
        </button>
        <p v-if="!found.length" class="m pnone">No members found.</p>
      </div>
    </template>
  </Modal>
</template>
