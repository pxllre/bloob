<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { keep, peek } from '../cache.ts'
import { toast } from '../toast.ts'
import Icon from './Icon.vue'
import Select, { type SelectOption } from './Select.vue'
import Tabs from './Tabs.vue'

type User = { id: string; name: string; avatar: string | null; guildAvatar?: string | null }
type ModCase = { id: number; action: string; target: User; moderator: User; reason: string | null; at: string }
type ModData = {
  days: number
  page: number
  pages: number
  limit: number
  total: number
  summary: { totalCases: number; uniqueTargets: number; activeMods: number; activePunishments: number }
  actions: { action: string; count: number }[]
  moderators: { user: User; count: number }[]
  cases: ModCase[]
}

const props = defineProps<{ guild: { id: string; name: string } }>()

const days = ref(0)
const actionFilter = ref('')
const modFilter = ref('')
const query = ref('')
const debounced = ref('')
const page = ref(1)
const data = ref<ModData | null>(null)
const loading = ref(true)
const expanded = ref<Record<number, boolean>>({})

let qTimer = 0
watch(query, (v) => {
  clearTimeout(qTimer)
  qTimer = window.setTimeout(() => {
    debounced.value = v.trim()
    page.value = 1
  }, 260)
})
watch([days, actionFilter, modFilter], () => {
  page.value = 1
})

watch(
  [() => props.guild.id, days, actionFilter, modFilter, debounced, page],
  async ([gid, d, act, mod, q, p]) => {
    loading.value = true
    const params = new URLSearchParams({ days: String(d), page: String(p) })
    if (act) params.set('action', act)
    if (mod) params.set('moderator', mod)
    if (q) params.set('q', q)
    const url = `/api/guilds/${gid}/moderation?${params}`
    data.value = peek(url) ?? data.value
    const res = await fetch(url).catch(() => null)
    loading.value = false
    if (res?.ok) data.value = keep(url, await res.json())
    else toast.error("Couldn't load moderation logs", 'Refresh to try again.')
  },
  { immediate: true }
)

const RANGES = [
  { key: 0, label: 'All time' },
  { key: 7, label: '7d' },
  { key: 30, label: '30d' },
  { key: 90, label: '90d' }
]
const ACTION: Record<string, string> = {
  imute: 'image mute',
  unimute: 'image unmute',
  rmute: 'reaction mute',
  unrmute: 'reaction unmute',
  clearwarns: 'warns cleared'
}
const actionName = (a: string) => ACTION[a] ?? a
const titleCase = (s: string) => s.replace(/\b\w/g, (c) => c.toUpperCase())
const tone = (a: string) => (/^(ban|kick|jail|hardban)$/.test(a) ? 'hard' : a.startsWith('un') || a === 'clearwarns' ? 'soft' : '')

const actionOptions = computed<SelectOption<string>[]>(() => {
  const list = data.value?.actions ?? []
  const total = list.reduce((n, a) => n + a.count, 0)
  return [{ key: '', label: 'All actions', meta: total }, ...list.map((a) => ({ key: a.action, label: titleCase(actionName(a.action)), meta: a.count }))]
})
const modOptions = computed<SelectOption<string>[]>(() => {
  const list = data.value?.moderators ?? []
  return [{ key: '', label: 'All moderators' }, ...list.map((m) => ({ key: m.user.id, label: m.user.name, meta: m.count }))]
})
const hasFilters = computed(() => Boolean(actionFilter.value || modFilter.value || query.value.trim()))
function clearFilters() {
  actionFilter.value = ''
  modFilter.value = ''
  query.value = ''
  debounced.value = ''
  page.value = 1
}

const avatar = (p: User) =>
  p.guildAvatar
    ? `https://cdn.discordapp.com/guilds/${props.guild.id}/users/${p.id}/avatars/${p.guildAvatar}.webp?size=48`
    : p.avatar
      ? `https://cdn.discordapp.com/avatars/${p.id}/${p.avatar}.webp?size=48`
      : `https://cdn.discordapp.com/embed/avatars/${Number((BigInt(p.id) >> 22n) % 6n)}.png`

const rel = new Intl.RelativeTimeFormat('en', { numeric: 'auto', style: 'short' })
function ago(at: string) {
  const s = (Date.parse(at) - Date.now()) / 1000
  const steps: [number, Intl.RelativeTimeFormatUnit][] = [
    [60, 'second'],
    [3600, 'minute'],
    [86400, 'hour'],
    [604800, 'day'],
    [Infinity, 'week']
  ]
  const units = [1, 60, 3600, 86400, 604800]
  const i = steps.findIndex(([limit]) => Math.abs(s) < limit)
  return rel.format(Math.round(s / units[i]), steps[i][1])
}
const fullDate = (at: string) =>
  new Date(at).toLocaleString('en', { month: 'short', day: 'numeric', year: 'numeric', hour: '2-digit', minute: '2-digit' })
</script>

<template>
  <section class="intro">
    <div class="head">
      <div>
        <h1>Moderation logs</h1>
        <p class="m">Every case handled through bloob in <b>{{ guild.name }}</b>. Click a member to open their profile.</p>
      </div>
      <Tabs v-model="days" :options="RANGES" />
    </div>
    <hr />
  </section>

  <div class="metrics">
    <div class="metric compactm">
      <div class="mhead"><span class="tile"><Icon name="shield" /></span><span class="mlabel">Total cases</span></div>
      <strong v-if="data" class="mval">{{ data.summary.totalCases.toLocaleString('en') }}</strong>
      <span v-else class="sk sk-val" />
    </div>
    <div class="metric compactm">
      <div class="mhead"><span class="tile"><Icon name="team" /></span><span class="mlabel">Unique members</span></div>
      <strong v-if="data" class="mval">{{ data.summary.uniqueTargets.toLocaleString('en') }}</strong>
      <span v-else class="sk sk-val" />
    </div>
    <div class="metric compactm">
      <div class="mhead"><span class="tile"><Icon name="logs" /></span><span class="mlabel">Active moderators</span></div>
      <strong v-if="data" class="mval">{{ data.summary.activeMods.toLocaleString('en') }}</strong>
      <span v-else class="sk sk-val" />
    </div>
    <div class="metric compactm">
      <div class="mhead"><span class="tile"><Icon name="alert" /></span><span class="mlabel">Active sanctions</span></div>
      <strong v-if="data" class="mval">{{ data.summary.activePunishments.toLocaleString('en') }}</strong>
      <span v-else class="sk sk-val" />
    </div>
  </div>

  <div class="filterbar">
    <label class="search">
      <Icon name="search" />
      <input v-model="query" placeholder="Search #case, username, ID or reason" aria-label="Search moderation cases" />
      <button v-if="query" type="button" class="clear" aria-label="Clear" @click="query = ''">×</button>
    </label>
    <div class="filterright">
      <Select v-if="data" v-model="actionFilter" :options="actionOptions" label="Filter by action" />
      <Select v-if="data" v-model="modFilter" :options="modOptions" label="Filter by moderator" />
      <button v-if="hasFilters" type="button" class="pill sm" @click="clearFilters">Reset</button>
    </div>
  </div>

  <section class="box modlist" :class="{ busy: loading && data }">
    <div class="modlisthead">
      <span class="m" v-if="data">
        Showing {{ data.cases.length }} of {{ data.total.toLocaleString('en') }} {{ data.total === 1 ? 'case' : 'cases' }}
      </span>
      <span v-else class="sk sk-line" style="width: 160px; margin: 0" />
    </div>

    <template v-if="data">
      <div v-for="c in data.cases" :key="c.id" class="mcase" :class="{ open: expanded[c.id] }">
        <div class="mcasetop" @click="expanded[c.id] = !expanded[c.id]">
          <span class="caseid">#{{ c.id }}</span>
          <span class="cbadge" :class="tone(c.action)">{{ titleCase(actionName(c.action)) }}</span>

          <div class="mcasepeople" @click.stop>
            <RouterLink :to="`/server/${guild.id}/members/${c.target.id}?tab=punishments`" class="userlink">
              <img :src="avatar(c.target)" alt="" />
              <b>{{ c.target.name }}</b>
            </RouterLink>
            <span class="by">by</span>
            <RouterLink :to="`/server/${guild.id}/members/${c.moderator.id}?tab=mod`" class="userlink mutedlink">
              <img :src="avatar(c.moderator)" alt="" />
              <span>{{ c.moderator.name }}</span>
            </RouterLink>
          </div>

          <span class="when" :title="fullDate(c.at)">
            {{ ago(c.at) }}
            <Icon name="chevron" class="rchev" />
          </span>
        </div>

        <div v-if="c.reason" class="mcasereason">
          <span class="rlbl">Reason</span>
          <span>{{ c.reason }}</span>
        </div>

        <div v-if="expanded[c.id]" class="mcasedetails">
          <dl>
            <div><dt>Date</dt><dd>{{ fullDate(c.at) }}</dd></div>
            <div><dt>Target ID</dt><dd>{{ c.target.id }}</dd></div>
            <div><dt>Moderator ID</dt><dd>{{ c.moderator.id }}</dd></div>
          </dl>
          <div class="mcasedlinks">
            <RouterLink :to="`/server/${guild.id}/members/${c.target.id}?tab=punishments`" class="pill sm">Target profile</RouterLink>
            <RouterLink :to="`/server/${guild.id}/members/${c.moderator.id}?tab=mod`" class="pill sm">Moderator profile</RouterLink>
          </div>
        </div>
      </div>

      <p v-if="!data.cases.length" class="none">
        {{ hasFilters ? 'No moderation cases match those filters.' : 'No moderation cases recorded yet.' }}
      </p>

      <div v-if="data.pages > 1" class="pager">
        <button type="button" class="pill sm" :disabled="page <= 1" @click="page--">Previous</button>
        <span class="m">Page {{ data.page }} of {{ data.pages }}</span>
        <button type="button" class="pill sm" :disabled="page >= data.pages" @click="page++">Next</button>
      </div>
    </template>
    <div v-else class="sk sk-box" style="height: 360px" />
  </section>
</template>
