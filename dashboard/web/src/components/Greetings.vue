<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { keep, peek } from '../cache.ts'
import { toast } from '../toast.ts'
import VARIABLES from '../variables.json'
import Icon from './Icon.vue'
import Pick, { type PickOption } from './Pick.vue'
import Tabs from './Tabs.vue'

// /welcome, /goodbye and /boosts (commands/server/greet.py): each kind is a list of messages, one per channel.
// The Welcome page holds Welcome and Goodbye, the Boosts page the boost messages and the award role.
type Kind = 'welcome' | 'goodbye' | 'boost'
type Entry = { channel: string; message: string; pings: boolean; deleteAfter: number | null }
type Channel = { id: string; name: string; thread: boolean }
type Role = { id: string; name: string; color: number }
type Data = Record<Kind, Entry[]> & { channels: Channel[]; max: number; roles: Role[]; award: string | null }
// a card: `saved` is what the database has (null for a new one); saved cards start folded
type Draft = { key: number; saved: Entry | null; channel: string; message: string; pings: boolean; deleteAfter: string; busy: boolean; open: boolean }

const props = defineProps<{ guild: { id: string; name: string }; page: 'welcome' | 'boosts' }>()
const url = computed(() => `/api/guilds/${props.guild.id}/greetings`)
const data = ref<Data | null>(peek<Data>(url.value))
const failed = ref(false)

const COPY: Record<Kind, { tab: string; heading: string; add: string; title: string; where: string; placeholder: string; empty: string; emptyText: string; icon: string }> = {
  welcome: {
    tab: 'Welcome',
    heading: 'Welcome messages',
    add: 'New welcome',
    title: 'New welcome',
    where: 'Where the welcome is posted.',
    placeholder: 'Welcome {user.mention} to {guild.name}!',
    empty: 'No welcome messages',
    emptyText: 'Add one to greet everyone who joins.',
    icon: 'join'
  },
  goodbye: {
    tab: 'Goodbye',
    heading: 'Goodbye messages',
    add: 'New goodbye',
    title: 'New goodbye',
    where: 'Where the goodbye is posted.',
    placeholder: 'Goodbye {user.name}, thanks for stopping by.',
    empty: 'No goodbye messages',
    emptyText: 'Add one to post a farewell when someone leaves.',
    icon: 'logout'
  },
  boost: {
    tab: 'Boost',
    heading: 'Boost messages',
    add: 'New boost message',
    title: 'New boost message',
    where: 'Where the thank-you is posted.',
    placeholder: '{user.mention} just boosted the server! Thank you!',
    empty: 'No boost messages',
    emptyText: 'Add one to thank everyone who boosts.',
    icon: 'gift'
  }
}
const WHY: Record<string, string> = {
  taken: 'That channel already has one. Edit that one instead.',
  too_many: 'You can have up to 10.',
  bad_channel: "bloob can't find that channel anymore.",
  bad_delete: 'Delete after must be 3 to 60 seconds.',
  no_message: 'Write a message first.',
  too_long: 'Messages can be up to 2,000 characters.'
}
const OFFLINE = "bloob isn't answering. Try again in a moment."
// the bot's own sentences come through; its error codes don't
const reason = (out: { error?: string }) => WHY[out.error ?? ''] ?? (out.error && out.error.includes(' ') ? out.error : OFFLINE)
const MAX_LENGTH = 2000

const kind = ref<Kind>(props.page === 'boosts' ? 'boost' : 'welcome')
const copy = computed(() => COPY[kind.value])
let nextKey = 1
const drafts = ref<Record<Kind, Draft[]>>({ welcome: [], goodbye: [], boost: [] })
const draftOf = (e: Entry | null): Draft => ({
  key: nextKey++,
  saved: e,
  channel: e?.channel ?? '',
  message: e?.message ?? '',
  pings: e?.pings ?? false,
  deleteAfter: e?.deleteAfter ? String(e.deleteAfter) : '',
  busy: false,
  open: !e
})

async function load() {
  const res = await fetch(url.value).catch(() => null)
  if (res?.ok) {
    data.value = keep(url.value, (await res.json()) as Data)
    failed.value = false
  } else failed.value = !data.value
}
watch(
  data,
  (d, old) => {
    // the first load fills the cards; later ones (after a save) leave unsaved cards alone
    if (!d || old) return
    for (const k of Object.keys(drafts.value) as Kind[]) drafts.value[k] = d[k].map(draftOf)
  },
  { immediate: true }
)
load()

const TABS = computed(() => (['welcome', 'goodbye'] as const).map((k) => ({ key: k, label: COPY[k].tab, count: drafts.value[k].filter((d) => d.saved).length })))
const list = computed(() => drafts.value[kind.value])
const savedCount = computed(() => list.value.filter((d) => d.saved).length)

const dirty = (d: Draft) =>
  !d.saved || d.channel !== d.saved.channel || d.message.trim() !== d.saved.message || d.pings !== d.saved.pings || d.deleteAfter !== (d.saved.deleteAfter ? String(d.saved.deleteAfter) : '')
function problem(d: Draft) {
  if (!d.channel) return 'Pick a channel first.'
  if (!d.message.trim()) return WHY.no_message
  if (d.message.length > MAX_LENGTH) return WHY.too_long
  if (d.deleteAfter) {
    const n = Number(d.deleteAfter)
    if (!Number.isInteger(n) || n < 3 || n > 60) return WHY.bad_delete
  }
  return ''
}

// what the message is: an {embed} or {container} script, or plain text
const typeOf = (d: Draft) => {
  const m = d.message.trimStart()
  return m.startsWith('{embed}') ? { label: 'Embed', icon: 'square' } : m.startsWith('{container}') ? { label: 'Container', icon: 'square' } : { label: 'Text', icon: 'message' }
}
// {user.d} and the like: a dotted name the parser doesn't fill stays as typed
const KNOWN = new Set(VARIABLES)
const unknownVariables = (d: Draft) => [...new Set([...d.message.matchAll(/\{([a-z_]+(?:\.[a-z_]+)+)\}/gi)].map((m) => m[1]))].filter((v) => !KNOWN.has(v)).slice(0, 3)

// channels another card of this kind already uses aren't offered
function channelOptions(d: Draft): PickOption[] {
  const used = new Set(list.value.filter((x) => x !== d).map((x) => x.channel))
  const options: PickOption[] = (data.value?.channels ?? []).filter((ch) => !used.has(ch.id)).map((ch) => ({ key: ch.id, label: `#${ch.name}`, meta: ch.thread ? 'Thread' : undefined }))
  if (d.channel && !options.some((o) => o.key === d.channel)) options.unshift({ key: d.channel, label: 'Deleted channel' })
  return options
}
const channelName = (id: string) => data.value?.channels.find((ch) => ch.id === id)?.name ?? 'that channel'
const braced = (v: string) => `{${v}}`
const preview = (d: Draft) => d.message.replace(/\s+/g, ' ').trim()

function add() {
  if (list.value.some((d) => !d.saved)) return
  list.value.unshift(draftOf(null))
}

const entryOf = (d: Draft): Entry => ({ channel: d.channel, message: d.message.trim(), pings: d.pings, deleteAfter: d.deleteAfter ? Number(d.deleteAfter) : null })
async function call(path: string, method: string, body: Record<string, unknown>) {
  const res = await fetch(`${url.value}${path}`, { method, headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }).catch(() => null)
  const out = res ? await res.json().catch(() => ({})) : {}
  return { ok: !!res?.ok, out }
}

async function save(d: Draft) {
  if (problem(d)) return
  const entry = entryOf(d)
  d.busy = true
  const { ok, out } = await call('', 'PUT', { kind: kind.value, save: entry, from: d.saved?.channel ?? null })
  d.busy = false
  if (!ok) return toast.error("Couldn't save", reason(out))
  const fresh = !d.saved
  d.saved = entry
  d.message = entry.message
  d.open = false
  toast.success('Saved', fresh ? `bloob posts this in #${channelName(entry.channel)} now.` : `Updated the message in #${channelName(entry.channel)}.`)
  load()
}

// the bot posts what's in the card (saved or not), with whoever's testing as the new member
async function test(d: Draft) {
  if (problem(d)) return
  d.busy = true
  const { ok, out } = await call('/test', 'POST', entryOf(d))
  d.busy = false
  if (!ok) return toast.error("Couldn't send the test", reason(out))
  toast.success('Test sent', `Check #${out.channel ?? channelName(d.channel)}.`)
}

function discard(d: Draft) {
  if (!d.saved) return remove(d)
  Object.assign(d, draftOf(d.saved), { key: d.key, open: true })
}

async function remove(d: Draft) {
  const all = drafts.value[kind.value]
  if (d.saved) {
    d.busy = true
    const { ok, out } = await call('', 'PUT', { kind: kind.value, remove: d.saved.channel })
    d.busy = false
    if (!ok) return toast.error("Couldn't remove it", reason(out))
    toast.success('Removed', `bloob stopped posting in #${channelName(d.saved.channel)}.`)
    load()
  }
  all.splice(all.indexOf(d), 1)
}

// variable suggestions: typing { opens a list of the variables that match what follows it
const suggest = ref<{ key: number; el: HTMLTextAreaElement; start: number; items: string[]; index: number } | null>(null)
function onType(d: Draft, e: Event) {
  const el = e.target as HTMLTextAreaElement
  const before = el.value.slice(0, el.selectionStart)
  const m = /\{([a-z_.]*)$/i.exec(before)
  if (!m) return (suggest.value = null)
  const q = m[1].toLowerCase()
  const items = VARIABLES.filter((v) => v.includes(q)).sort((a, b) => Number(!a.startsWith(q)) - Number(!b.startsWith(q))).slice(0, 8)
  suggest.value = items.length ? { key: d.key, el, start: before.length - m[0].length, items, index: 0 } : null
}
function onKey(d: Draft, e: KeyboardEvent) {
  const s = suggest.value
  if (!s || s.key !== d.key) return
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault()
    s.index = (s.index + (e.key === 'ArrowDown' ? 1 : -1) + s.items.length) % s.items.length
  } else if (e.key === 'Enter' || e.key === 'Tab') {
    e.preventDefault()
    insert(d, s.items[s.index])
  } else if (e.key === 'Escape') {
    e.stopPropagation()
    suggest.value = null
  }
}
function insert(d: Draft, name: string) {
  const s = suggest.value
  if (!s) return
  const end = s.el.selectionStart
  const text = `{${name}}`
  d.message = d.message.slice(0, s.start) + text + d.message.slice(end)
  suggest.value = null
  nextTick(() => {
    s.el.focus()
    s.el.setSelectionRange(s.start + text.length, s.start + text.length)
  })
}

// the boost award role (/boosts award): the bot gives it to every booster and takes it back when they stop
const award = ref('')
const awarding = ref(false)
watch(data, (d) => d && !awarding.value && (award.value = d.award ?? ''), { immediate: true })
const hex = (n: number) => (n ? `#${n.toString(16).padStart(6, '0')}` : undefined)
const roleOptions = computed<PickOption[]>(() => [{ key: '', label: 'None' }, ...(data.value?.roles ?? []).map((r) => ({ key: r.id, label: r.name, color: hex(r.color) }))])
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`
watch(award, async (v) => {
  if (!data.value || awarding.value || v === (data.value.award ?? '')) return
  awarding.value = true
  const { ok, out } = await call('/award', 'PUT', { role: v || null })
  awarding.value = false
  if (!ok) {
    award.value = data.value.award ?? ''
    return toast.error("Couldn't save", reason(out))
  }
  const name = data.value.roles.find((r) => r.id === v)?.name
  data.value.award = v || null
  const changes = [out.awarded && `given to ${plural(out.awarded, 'booster')}`, out.removed && `taken from ${plural(out.removed, 'non-booster')}`, out.oldRemoved && `${out.old} taken from ${plural(out.oldRemoved, 'member')}`].filter(Boolean)
  toast.success('Saved', `${name ? `Boosters get ${name} now` : 'Boosters get no role now'}${changes.length ? ` (${changes.join(', ')})` : ''}.`)
})

const count = new Intl.NumberFormat('en')
</script>

<template>
  <section class="intro">
    <div class="head">
      <div>
        <h1>{{ page === 'boosts' ? 'Boosts' : 'Welcome' }}</h1>
        <p class="m">{{ page === 'boosts' ? 'Thank members the moment they boost the server.' : 'Greet members the moment they join and see them off when they leave.' }}</p>
      </div>
      <Tabs v-if="page === 'welcome' && data" v-model="kind" :options="TABS" />
    </div>
    <hr />
  </section>

  <p v-if="failed" class="err">Couldn't load these messages. Refresh to try again.</p>
  <template v-else-if="data">
    <div class="ghead">
      <h2>{{ copy.heading }} <span class="gcount">{{ savedCount }}/{{ data.max }}</span></h2>
      <button v-if="list.length < data.max" type="button" class="pill sm glight" :disabled="list.some((d) => !d.saved)" @click="add"><Icon name="plus" />{{ copy.add }}</button>
    </div>
    <p class="m glead">Post it in more than one channel, each with its own message.</p>

    <div v-for="d in list" :key="d.key" class="box gcard" :class="{ gopen: d.open }">
      <button type="button" class="gsum" :aria-expanded="d.open" @click="d.open = !d.open">
        <span class="gsumtext">
          <b>{{ d.saved ? `#${channelName(d.saved.channel)}` : copy.title }}</b>
          <small>{{ d.saved ? preview(d) : 'Pick a channel and write the message.' }}</small>
        </span>
        <span v-if="d.saved && dirty(d)" class="gtype">Unsaved</span>
        <Icon name="chevron" class="gchev" />
      </button>

      <div v-if="d.open" class="gbody">
        <div class="grow">
          <b>Channel</b>
          <small>{{ copy.where }}</small>
          <Pick v-model="d.channel" :options="channelOptions(d)" placeholder="Pick a channel" search="Search channels" label="Channel" class="gsel" />
        </div>
        <div class="grow">
          <b>Delete after</b>
          <small>Remove the message after 3 to 60 seconds. Leave it empty to keep it.</small>
          <span class="gnum"><input v-model.trim="d.deleteAfter" class="field" inputmode="numeric" maxlength="2" placeholder="Never" aria-label="Delete after, in seconds" />seconds</span>
        </div>
        <div class="grow">
          <b>Message</b>
          <small>Supports variables and embed scripts. Type <code>{</code> for variables.</small>
          <div class="gwrite">
            <textarea
              v-model="d.message"
              class="gtext"
              :placeholder="copy.placeholder"
              :maxlength="MAX_LENGTH"
              rows="5"
              aria-label="Message"
              spellcheck="false"
              @input="onType(d, $event)"
              @click="onType(d, $event)"
              @keydown="onKey(d, $event)"
              @blur="suggest = null"
            />
            <Transition name="selmenu">
              <div v-if="suggest && suggest.key === d.key" class="selmenu gsuggest" role="listbox" aria-label="Variables">
                <button
                  v-for="(v, i) in suggest.items"
                  :key="v"
                  type="button"
                  class="selopt"
                  role="option"
                  :aria-selected="i === suggest.index"
                  :class="{ focus: i === suggest.index }"
                  @mousedown.prevent="insert(d, v)"
                  @mouseenter="suggest.index = i"
                >
                  <span class="selol">{{ braced(v) }}</span>
                </button>
              </div>
            </Transition>
          </div>
          <div class="gtools">
            <span class="gtype"><Icon :name="typeOf(d).icon" />{{ typeOf(d).label }}</span>
            <span class="m">{{ count.format(d.message.length) }}/{{ count.format(MAX_LENGTH) }}</span>
            <a class="pill sm" href="https://docs.bloob.lol/resources/scripting/variables" target="_blank" rel="noopener">Variables</a>
            <a class="pill sm" href="https://embed.bloob.lol" target="_blank" rel="noopener">Embed builder<Icon name="link" /></a>
          </div>
          <p v-for="v in unknownVariables(d)" :key="v" class="gwarn"><Icon name="alert" /><span><code>{{ braced(v) }}</code> isn't a bloob variable, so it shows as plain text.</span></p>
        </div>
        <div class="grow gline">
          <span><b>Allow pings</b><small>Let the message ping roles.</small></span>
          <button type="button" class="switch" role="switch" :aria-checked="d.pings" aria-label="Allow pings" @click="d.pings = !d.pings" />
        </div>
        <div class="gfoot">
          <span v-if="dirty(d) && problem(d)" class="gbad">{{ problem(d) }}</span>
          <span v-else class="m">{{ dirty(d) ? 'Unsaved changes' : 'Up to date' }}</span>
          <button v-if="d.saved" type="button" class="pill sm" :disabled="d.busy" @click="remove(d)">Remove</button>
          <button type="button" class="pill sm" :disabled="d.busy || !!problem(d)" @click="test(d)">Test</button>
          <button type="button" class="pill sm" :disabled="d.busy || (!!d.saved && !dirty(d))" @click="discard(d)">Discard</button>
          <button type="button" class="pill sm glight" :disabled="d.busy || !dirty(d) || !!problem(d)" @click="save(d)">{{ d.busy ? 'Saving…' : 'Save changes' }}</button>
        </div>
      </div>
    </div>

    <div v-if="!list.length" class="box empty">
      <span class="eicon"><Icon :name="copy.icon" /></span>
      <strong>{{ copy.empty }}</strong>
      <p class="m">{{ copy.emptyText }}</p>
    </div>

    <template v-if="page === 'boosts'">
      <div class="ghead"><h2>Award role</h2></div>
      <p class="m glead">Given to every booster automatically, and taken back when they stop boosting.</p>
      <div class="box gcard gopen">
        <div class="grow">
          <b>Role</b>
          <small>{{ awarding ? 'Giving the role to boosters…' : 'Changing it gives the new role to current boosters and takes the old one back.' }}</small>
          <Pick v-model="award" :options="roleOptions" placeholder="None" search="Search roles" label="Award role" class="gsel" :disabled="awarding" />
        </div>
      </div>
    </template>
  </template>
  <div v-else class="box sk sk-box" style="height: 320px" />
</template>

<style scoped>
.ghead { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin: 26px 0 0; }
.ghead h2 { margin: 0; font-size: 17px; }
.gcount { display: inline-grid; place-items: center; min-width: 26px; height: 22px; margin-left: 6px; padding: 0 8px; border-radius: 999px; background: var(--fill); box-shadow: var(--ring-raised); color: var(--ink2); font-size: 12px; font-weight: 600; vertical-align: 2px; }
.glead { margin: 6px 0 14px; font-size: 14px; }
.glight { background: var(--ink); color: var(--page); box-shadow: inset 0 1px 0 rgb(255 255 255 / .6); }
.glight:hover:not(:disabled) { background: #fff; }
.pill .ic { width: 16px; height: 16px; }
.gcard { padding: 0 22px; }
.gopen { padding-bottom: 16px; }
.gcard + .gcard { margin-top: 10px; }
.gsum { width: 100%; min-height: 70px; display: flex; align-items: center; gap: 12px; padding: 14px 0; border: 0; background: none; color: var(--ink); text-align: left; cursor: pointer; }
.gsumtext { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 3px; }
.gsumtext b { font-weight: 600; }
.gsumtext small { color: var(--muted); font-size: 13px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.gchev { width: 18px; height: 18px; flex-shrink: 0; color: var(--muted); transition: rotate .2s var(--ease); }
.gsum[aria-expanded="true"] .gchev { rotate: 180deg; }
.gbody { border-top: 1px solid rgb(255 255 255 / .06); }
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
.gnum .field { flex: none; width: 90px; height: 40px; border-radius: 12px; }
.gwrite { position: relative; }
.gtext { display: block; width: 100%; min-height: 120px; margin-top: 10px; padding: 12px 14px; resize: vertical; border: 0; border-radius: 14px; background: var(--fill); box-shadow: var(--ring-raised); color: var(--ink); font: 13.5px/1.5 ui-monospace, SFMono-Regular, Menlo, monospace; outline: none; }
.gtext:focus { box-shadow: var(--ring-focus); background: var(--fill-hover); }
.gsuggest { left: 0; right: auto; min-width: 260px; transform-origin: 0 0; }
.gsuggest .selol { font: 13px ui-monospace, SFMono-Regular, Menlo, monospace; }
.gtools { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; margin-top: 10px; font-size: 13px; }
.gtools .m { margin-right: auto; }
.gtools a { gap: 6px; text-decoration: none; color: var(--ink); }
.gtype { display: inline-flex; align-items: center; gap: 5px; height: 24px; padding: 0 8px; border-radius: 8px; background: var(--fill); box-shadow: var(--ring-raised); color: var(--ink2); font-size: 12.5px; flex-shrink: 0; }
.gtype .ic { width: 13px; height: 13px; }
.gwarn { display: flex; align-items: center; gap: 10px; margin: 12px 0 0; color: var(--ink2); font-size: 13.5px; }
.gwarn .ic { width: 16px; height: 16px; flex-shrink: 0; color: #f0b232; }
.gfoot { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; padding-top: 14px; border-top: 1px solid rgb(255 255 255 / .06); }
.gfoot > span { margin-right: auto; font-size: 13.5px; }
.gbad { color: var(--red); }
</style>
