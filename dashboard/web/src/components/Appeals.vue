<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { keep, peek } from '../cache.ts'
import { copy as copyText } from '../copy.ts'
import { toast } from '../toast.ts'
import Icon from './Icon.vue'
import Pick, { type PickOption } from './Pick.vue'
import Tabs from './Tabs.vue'

type User = { id: string; name: string; avatar: string | null; guildAvatar?: string | null }
type Status = 'pending' | 'approved' | 'denied'
type Appeal = {
  id: number
  user: User
  kind: string
  label: string
  caseId: number | null
  reason: string | null
  answers: { q: string; a: string }[]
  reviewer: User | null
  at: string
  reviewedAt: string | null
}
type Data = { page: { slug: string; createdAt: string } | null; owner: boolean; suggestion: string; counts: Record<Status, number>; appeals: Appeal[] }

type Question = { label: string; required: boolean }
type Kind = 'ban' | 'timeout' | 'jail' | 'mute'
type Settings = {
  enabled: boolean
  review: string | null
  log: string | null
  channels: { id: string; name: string }[]
  forms: Record<Kind, { custom: boolean; questions: Question[] }>
  kinds: { key: Kind; label: string }[]
}

const props = defineProps<{ guild: { id: string; name: string } }>()

const tab = ref<'settings' | 'forms' | 'submissions'>('settings')
const status = ref<Status>('pending')
const data = ref<Data | null>(null)
const slug = ref('')
const saving = ref(false)
const busy = ref<Record<number, boolean>>({})

async function load() {
  const url = `/api/guilds/${props.guild.id}/appeals?status=${status.value}`
  data.value = peek(url) ?? data.value
  if (data.value && !slug.value) slug.value = data.value.suggestion
  const res = await fetch(url).catch(() => null)
  if (res?.ok) {
    data.value = keep(url, await res.json())
    if (!slug.value) slug.value = data.value!.suggestion
  } else toast.error("Couldn't load appeals", 'Refresh to try again.')
}
watch([() => props.guild.id, status], load, { immediate: true })

// ---- Settings and Forms ----
const settings = ref<Settings | null>(null)
const review = ref('')
const logTo = ref('')
async function loadSettings() {
  const url = `/api/guilds/${props.guild.id}/appeals/settings`
  const res = await fetch(url).catch(() => null)
  if (!res?.ok) return toast.error("Couldn't load appeal settings", 'Refresh to try again.')
  settings.value = await res.json()
  review.value = settings.value!.review ?? ''
  logTo.value = settings.value!.log ?? ''
  pickForm()
}
watch(() => props.guild.id, loadSettings, { immediate: true })

async function saveSettings(body: object, done: string) {
  const res = await fetch(`/api/guilds/${props.guild.id}/appeals/settings`, {
    method: 'PUT',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body)
  }).catch(() => null)
  if (!res?.ok) {
    toast.error("Couldn't save", 'Try again.')
    await loadSettings()
    return false
  }
  toast.success('Saved', done)
  return true
}

async function toggle() {
  const s = settings.value
  if (!s || !(await saveSettings({ enabled: !s.enabled }, s.enabled ? "The appeal page is closed: it won't take new appeals." : 'The appeal page takes appeals again.'))) return
  s.enabled = !s.enabled
}
const channelName = (id: string) => settings.value?.channels.find((c) => c.id === id)?.name ?? id
const channelOptions = computed<PickOption[]>(() => [{ key: '', label: 'No channel' }, ...(settings.value?.channels ?? []).map((c) => ({ key: c.id, label: `#${c.name}` }))])
watch(review, (v) => {
  if (!settings.value || v === (settings.value.review ?? '')) return
  settings.value.review = v || null
  saveSettings({ review: v || null }, v ? `New appeals get a card with Approve and Reject in #${channelName(v)}.` : 'New appeals no longer get a review card.')
})
watch(logTo, (v) => {
  if (!settings.value || v === (settings.value.log ?? '')) return
  settings.value.log = v || null
  saveSettings({ log: v || null }, v ? `Appeals and decisions are logged in #${channelName(v)}.` : 'Appeals are no longer logged.')
})

// each punishment's own questions
const formKind = ref<Kind>('ban')
const draft = ref<Question[]>([])
const MAX_QUESTIONS = 5
function pickForm() {
  const f = settings.value?.forms[formKind.value]
  draft.value = f ? f.questions.map((q) => ({ ...q })) : []
}
watch(formKind, pickForm)
const kindLabel = computed(() => settings.value?.kinds.find((k) => k.key === formKind.value)?.label.toLowerCase() ?? '')
const changed = computed(() => JSON.stringify(draft.value) !== JSON.stringify(settings.value?.forms[formKind.value].questions ?? []))
async function saveForm() {
  const questions = draft.value.map((q) => ({ label: q.label.trim(), required: q.required }))
  if (questions.some((q) => !q.label)) return toast.error('Fill in every question', 'Remove the empty ones or write them.')
  if (!questions.some((q) => q.required)) return toast.error('Make one question required', 'An appeal needs at least one answer.')
  if (!(await saveSettings({ form: { kind: formKind.value, questions } }, `The ${kindLabel.value} appeal form was saved.`))) return
  settings.value!.forms[formKind.value] = { custom: true, questions }
  pickForm()
}
async function resetForm() {
  if (!(await saveSettings({ form: { kind: formKind.value, questions: null } }, `The ${kindLabel.value} appeal form asks the standard questions again.`))) return
  await loadSettings()
}

const TABS = computed(() => [
  { key: 'settings' as const, label: 'Settings' },
  { key: 'forms' as const, label: 'Forms' },
  { key: 'submissions' as const, label: 'Submissions', count: data.value?.counts.pending }
])
const STATUS_TABS = computed(() => [
  { key: 'pending' as const, label: 'Pending', count: data.value?.counts.pending },
  { key: 'approved' as const, label: 'Approved', count: data.value?.counts.approved },
  { key: 'denied' as const, label: 'Rejected', count: data.value?.counts.denied }
])
const SLUG = /^[a-z0-9][a-z0-9-]{0,30}[a-z0-9]$/
const link = (s: string) => `bloob.lol/appeal/${s}`

async function savePage() {
  const s = slug.value.trim().toLowerCase()
  if (!SLUG.test(s)) return toast.error('Pick another link', 'Use 2 to 32 letters, numbers or dashes.')
  saving.value = true
  const res = await fetch(`/api/guilds/${props.guild.id}/appeals/page`, {
    method: 'PUT',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ slug: s })
  }).catch(() => null)
  saving.value = false
  const error = res && !res.ok ? ((await res.json().catch(() => null)) as { error?: string } | null)?.error : null
  if (res?.ok) toast.success('Saved', `The appeal page is ${link(s)}.`)
  else if (error === 'taken') return toast.error('That link is taken', 'Another server already uses it.')
  else if (error === 'already_set') toast.info('Already set', "This server's appeal link was already picked.")
  else return toast.error("Couldn't save", res?.status === 403 ? 'Only the server owner can pick the link.' : 'Try again.')
  await load()
}

function copy() {
  if (!data.value?.page) return
  copyText(`https://${link(data.value.page.slug)}`, link(data.value.page.slug))
}

async function decide(a: Appeal, decision: 'approve' | 'deny') {
  busy.value[a.id] = true
  const res = await fetch(`/api/guilds/${props.guild.id}/appeals/${a.id}`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ decision })
  }).catch(() => null)
  busy.value[a.id] = false
  const body = res ? ((await res.json().catch(() => null)) as { dm?: boolean; error?: string } | null) : null
  if (res?.ok) {
    const told = body?.dm ? `${a.user.name} was told in DMs.` : `bloob couldn't DM ${a.user.name}.`
    toast.success(decision === 'approve' ? `Approved: ${a.label.toLowerCase()} lifted` : 'Rejected', told)
  } else if (body?.error === 'lift_failed') {
    return toast.error("Couldn't lift it", `bloob needs ${a.kind === 'ban' ? 'Ban Members' : a.kind === 'timeout' ? 'Timeout Members' : 'its moderation permissions'} and a role above ${a.user.name}.`)
  } else if (res?.status === 503) return toast.error('bloob is offline', 'Try again in a minute.')
  else if (body?.error !== 'gone') return toast.error("Couldn't save", 'Try again.')
  await load()
}

const avatar = (p: User) =>
  p.guildAvatar
    ? `https://cdn.discordapp.com/guilds/${props.guild.id}/users/${p.id}/avatars/${p.guildAvatar}.webp?size=48`
    : p.avatar
      ? `https://cdn.discordapp.com/avatars/${p.id}/${p.avatar}.webp?size=48`
      : `https://cdn.discordapp.com/embed/avatars/${Number((BigInt(p.id) >> 22n) % 6n)}.png`
const fullDate = (at: string) => new Date(at).toLocaleString('en', { month: 'short', day: 'numeric', year: 'numeric', hour: '2-digit', minute: '2-digit' })
</script>

<template>
  <section class="intro">
    <div class="head">
      <div>
        <h1>Appeals</h1>
        <p class="m">Let punished members ask to come back, and decide from one queue.</p>
      </div>
    </div>
    <hr />
  </section>

  <Tabs v-model="tab" :options="TABS" />

  <template v-if="tab === 'settings'">
    <p class="m slead">Ban, timeout, jail and mute appeals come through the server's own page. bloob adds its link to those DMs.</p>
    <template v-if="data">
      <div v-if="data.page" class="box rows">
        <div class="row">
          <span class="sname"><b>Appeal site</b><small>{{ link(data.page.slug) }}</small></span>
          <span class="rowend">
            <button type="button" class="pill sm" @click="copy">Copy link</button>
            <a class="pill sm" :href="`https://${link(data.page.slug)}`" target="_blank" rel="noopener">Open</a>
          </span>
        </div>
      </div>
      <div v-else-if="data.owner" class="box rows">
        <div class="row stack">
          <span>Appeal link</span>
          <form class="slugform" @submit.prevent="savePage">
            <label class="slugbox">
              <span>bloob.lol/appeal/</span>
              <input v-model="slug" maxlength="32" placeholder="your-server" aria-label="Appeal link" spellcheck="false" />
            </label>
            <button type="submit" class="pill sm" :disabled="saving">Save</button>
          </form>
          <p class="m slugnote">Pick it carefully: once saved, the link can't be changed.</p>
        </div>
      </div>
      <div v-else class="box empty">
        <strong>No appeal page yet</strong>
        <p class="m">Only the server owner can pick {{ guild.name }}'s appeal link.</p>
      </div>
    </template>

    <template v-if="settings">
      <div class="shead"><h2>Appeals</h2></div>
      <div class="box rows">
        <div class="row">
          <span class="sname"><b>Accept appeals</b><small>While off, the page stays up but says appeals are closed.</small></span>
          <button type="button" role="switch" class="switch" :aria-checked="settings.enabled" aria-label="Accept appeals" @click="toggle" />
        </div>
      </div>
      <div class="shead"><h2>Channels</h2></div>
      <div class="box rows">
        <div class="row">
          <span class="sname"><b>Review channel</b><small>New appeals are posted here with Approve and Reject buttons.</small></span>
          <Pick v-model="review" :options="channelOptions" placeholder="No channel" search="Search channels" label="Review channel" />
        </div>
        <div class="row">
          <span class="sname"><b>Log channel</b><small>A short record of every appeal and decision.</small></span>
          <Pick v-model="logTo" :options="channelOptions" placeholder="No channel" search="Search channels" label="Log channel" />
        </div>
      </div>
    </template>
    <div v-else class="box sk sk-box" style="height: 220px; margin-top: 18px" />
  </template>

  <template v-else-if="tab === 'forms'">
    <p class="m slead">Each punishment has its own form: the questions people answer when they appeal it.</p>
    <template v-if="settings">
      <div class="shead spread">
        <Tabs v-model="formKind" :options="settings.kinds" />
        <span class="sheadend">
          <button v-if="settings.forms[formKind].custom" type="button" class="pill sm" @click="resetForm">Use the standard questions</button>
          <button type="button" class="pill sm light" :disabled="!changed" @click="saveForm">Save</button>
        </span>
      </div>
      <div class="box rows">
        <div v-for="(q, i) in draft" :key="i" class="row">
          <input v-model="q.label" class="field" maxlength="100" :placeholder="`Question ${i + 1}`" :aria-label="`Question ${i + 1}`" />
          <span class="rowend">
            <small class="m">Required</small>
            <button type="button" role="switch" class="switch" :aria-checked="q.required" :aria-label="`Question ${i + 1} is required`" @click="q.required = !q.required" />
            <button type="button" class="rowx" :disabled="draft.length === 1" :aria-label="`Remove question ${i + 1}`" @click="draft.splice(i, 1)">×</button>
          </span>
        </div>
        <div v-if="draft.length < MAX_QUESTIONS" class="row">
          <button type="button" class="pill sm" @click="draft.push({ label: '', required: false })"><Icon name="plus" />Add a question</button>
          <small class="m">{{ draft.length }} of {{ MAX_QUESTIONS }}</small>
        </div>
      </div>
    </template>
    <div v-else class="box sk sk-box" style="height: 220px; margin-top: 18px" />
  </template>

  <template v-else>
    <p class="m slead">Appeals waiting for a decision come first. Approving lifts the punishment, and bloob DMs them either way.</p>
    <template v-if="data">
      <div class="shead spread">
        <h2>Appeals</h2>
        <Tabs v-model="status" :options="STATUS_TABS" />
      </div>
      <section v-if="data.appeals.length" class="box modlist">
        <div v-for="a in data.appeals" :key="a.id" class="mcase appealcase">
          <div class="mcasetop static">
            <span class="cbadge hard">{{ a.label }}</span>
            <div class="mcasepeople">
              <RouterLink :to="`/server/${guild.id}/members/${a.user.id}?tab=punishments`" class="userlink">
                <img :src="avatar(a.user)" alt="" />
                <b>{{ a.user.name }}</b>
              </RouterLink>
              <span v-if="a.caseId" class="by">case #{{ a.caseId }}</span>
            </div>
            <span class="when">{{ fullDate(a.at) }}</span>
          </div>
          <div v-if="a.reason" class="mcasereason"><span class="rlbl">Reason</span><span>{{ a.reason }}</span></div>
          <dl class="answers">
            <template v-for="(x, i) in a.answers" :key="i">
              <dt>{{ x.q }}</dt>
              <dd>{{ x.a }}</dd>
            </template>
          </dl>
          <div v-if="status === 'pending'" class="adecide">
            <button type="button" class="pill sm" :disabled="busy[a.id]" @click="decide(a, 'approve')">Approve</button>
            <button type="button" class="pill sm deny" :disabled="busy[a.id]" @click="decide(a, 'deny')">Reject</button>
          </div>
          <p v-else-if="a.reviewer" class="m reviewed">
            {{ status === 'approved' ? 'Approved' : 'Rejected' }} by <b>{{ a.reviewer.name }}</b><template v-if="a.reviewedAt"> · {{ fullDate(a.reviewedAt) }}</template>
          </p>
        </div>
      </section>
      <div v-else class="box empty">
        <span class="eicon"><Icon name="mail" /></span>
        <strong>{{ status === 'pending' ? 'Nothing waiting' : `No ${status === 'denied' ? 'rejected' : 'approved'} appeals yet` }}</strong>
        <p v-if="status === 'pending'" class="m">New appeals show up here as soon as someone sends one.</p>
      </div>
    </template>
    <div v-else class="box sk sk-box" style="height: 220px; margin-top: 18px" />
  </template>
</template>
