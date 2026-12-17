<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { keep, peek } from '../cache.ts'
import { toast } from '../toast.ts'
import Icon from './Icon.vue'
import Select, { type SelectOption } from './Select.vue'

type User = { id: string; name: string; avatar: string | null; guildAvatar?: string | null }
type MemberRow = {
  user: User
  joinedAt: string | null
  inServer: boolean
  roles: number
  messages: number
  voice: number
  punishments: number
  modActions: number
  active: { muted: boolean; jailed: boolean; hardbanned: boolean; timedOut: boolean }
}
type MembersData = { total: number; page: number; pages: number; members: MemberRow[] }

const props = defineProps<{ guild: { id: string; name: string } }>()

const route = useRoute()
// the top bar's member search lands here as ?q=
const query = ref(typeof route.query.q === 'string' ? route.query.q : '')
const debounced = ref(query.value.trim())
watch(() => route.query.q, (q) => (query.value = typeof q === 'string' ? q : ''))
const sort = ref('activity')
const page = ref(1)
const data = ref<MembersData | null>(null)
const loading = ref(true)

let qTimer = 0
watch(query, (v) => {
  clearTimeout(qTimer)
  qTimer = window.setTimeout(() => {
    debounced.value = v.trim()
    page.value = 1
  }, 240)
})
watch(sort, () => (page.value = 1))

watch(
  [() => props.guild.id, debounced, sort, page],
  async ([gid, q, s, p]) => {
    loading.value = true
    const params = new URLSearchParams({ sort: s, page: String(p) })
    if (q) params.set('q', q)
    const url = `/api/guilds/${gid}/members?${params}`
    data.value = peek(url) ?? data.value
    const res = await fetch(url).catch(() => null)
    loading.value = false
    if (res?.ok) data.value = keep(url, await res.json())
    else toast.error("Couldn't load members", 'Refresh to try again.')
  },
  { immediate: true }
)

const SORTS: SelectOption<string>[] = [
  { key: 'activity', label: 'Most active (30d)' },
  { key: 'punishments', label: 'Most punishments' },
  { key: 'mod', label: 'Most mod actions' },
  { key: 'joined', label: 'Recently joined' },
  { key: 'name', label: 'Name A–Z' }
]

const avatar = (p: User) =>
  p.guildAvatar
    ? `https://cdn.discordapp.com/guilds/${props.guild.id}/users/${p.id}/avatars/${p.guildAvatar}.webp?size=64`
    : p.avatar
      ? `https://cdn.discordapp.com/avatars/${p.id}/${p.avatar}.webp?size=64`
      : `https://cdn.discordapp.com/embed/avatars/${Number((BigInt(p.id) >> 22n) % 6n)}.png`

const compact = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 })
const count = (n: number) => (n >= 100_000 ? compact.format(n) : n.toLocaleString('en'))
function duration(s: number): string {
  if (!s) return '0m'
  if (s < 60) return `${s}s`
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  if (!h) return `${m}m`
  if (h >= 100) return `${count(h)}h`
  return m ? `${h}h ${m}m` : `${h}h`
}
const shortDate = (d: string | null) =>
  d ? new Date(d).toLocaleDateString('en', { month: 'short', day: 'numeric', year: 'numeric' }) : '—'
</script>

<template>
  <section class="intro">
    <div class="head">
      <div>
        <h1>Members</h1>
        <p class="m">Inspect any member's activity, punishment history and moderation history in <b>{{ guild.name }}</b>.</p>
      </div>
      <span v-if="data" class="bcount">{{ data.total.toLocaleString('en') }} {{ data.total === 1 ? 'member' : 'members' }}</span>
    </div>
    <hr />
  </section>

  <div class="filterbar">
    <label class="search">
      <Icon name="search" />
      <input v-model="query" placeholder="Search by name, display name, nickname or user ID" aria-label="Search members" />
      <button v-if="query" type="button" class="clear" aria-label="Clear" @click="query = ''">×</button>
    </label>
    <div class="filterright">
      <Select v-model="sort" :options="SORTS" label="Sort members" />
    </div>
  </div>

  <section class="box modlist" :class="{ busy: loading && data }">
    <div class="frame memframe">
      <div class="mthead">
        <span>Member</span>
        <span>Messages (30d)</span>
        <span>Voice (30d)</span>
        <span>Punishments</span>
        <span>Mod actions</span>
        <span>Joined</span>
      </div>

      <template v-if="data">
        <RouterLink
          v-for="m in data.members"
          :key="m.user.id"
          :to="`/server/${guild.id}/members/${m.user.id}`"
          class="mtrow"
        >
          <span class="who">
            <img :src="avatar(m.user)" alt="" />
            <span class="mwho">
              <span class="nm">{{ m.user.name }}</span>
              <span v-if="!m.inServer || m.active.hardbanned || m.active.jailed || m.active.muted || m.active.timedOut" class="mtags">
                <span v-if="m.active.hardbanned" class="cbadge hard">Hardbanned</span>
                <span v-else-if="!m.inServer" class="cbadge soft">Left</span>
                <span v-if="m.active.jailed" class="cbadge hard">Jailed</span>
                <span v-if="m.active.muted" class="cbadge">Muted</span>
                <span v-if="m.active.timedOut" class="cbadge">Timed out</span>
              </span>
            </span>
          </span>
          <span class="num">{{ count(m.messages) }}</span>
          <span class="pc">{{ duration(m.voice) }}</span>
          <span class="num" :class="{ rednum: m.punishments > 0 }">{{ m.punishments }}</span>
          <span class="pc">{{ m.modActions }}</span>
          <span class="when">{{ shortDate(m.joinedAt) }}</span>
        </RouterLink>
        <p v-if="!data.members.length" class="none">No members match "{{ query }}".</p>
      </template>
      <div v-else class="sk sk-box" style="height: 360px" />
    </div>

    <div v-if="data && data.pages > 1" class="pager">
      <button type="button" class="pill sm" :disabled="page <= 1" @click="page--">Previous</button>
      <span class="m">Page {{ data.page }} of {{ data.pages }}</span>
      <button type="button" class="pill sm" :disabled="page >= data.pages" @click="page++">Next</button>
    </div>
  </section>
</template>
