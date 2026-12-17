<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { hexTint, setTint, tintOf } from '../accent.ts'
import { computeCountdown } from '../birthday.ts'
import { keep, peek } from '../cache.ts'
import { copy } from '../copy.ts'
import { toast } from '../toast.ts'
import Chart from './Chart.vue'
import Icon from './Icon.vue'
import Ranking, { type Entry } from './Ranking.vue'
import Tabs from './Tabs.vue'

type User = { id: string; name: string; avatar: string | null; guildAvatar?: string | null }
type Role = { id: string; name: string; color: number }
type Totals = { messages: number; voice: number; reactions: number; invites: number }
type Channels = { rows: { id: string; name: string | null; count: number }[]; total: number; count: number }
type ProfileData = {
  days: number
  member: User & {
    inServer: boolean
    joinedAt: string | null
    boostingSince: string | null
    timeoutUntil: string | null
    banner: string | null
    accentColor: number | null
    premium: boolean
    roles: Role[]
  }
  profile: {
    birthday: { month: number; day: number; timezone: string | null } | null
    xp: number
    level: number
  }
  activity: {
    rank: { rank: number | null; of: number }
    series: (Totals & { day: string })[]
    totals: Totals
    before: Totals
    channels: { messages: Channels; voice: Channels }
    commands: { total: number; recent: { command: string; channel: string | null; at: string }[] }
  }
  punishments: {
    total: number
    actions: { action: string; count: number }[]
    active: {
      timeoutUntil: string | null
      mutes: { type: string; reason: string | null; expiresAt: string | null; at: string }[]
      jail: { expiresAt: string | null; at: string } | null
      hardban: { reason: string | null } | null
    }
    cases: { id: number; action: string; moderator: User; reason: string | null; at: string }[]
    notes: { id: number; author: User; note: string; at: string }[]
  }
  moderation: {
    total: number
    actions: { action: string; count: number }[]
    cases: { id: number; action: string; target: User; reason: string | null; at: string }[]
  }
}
type Metric = keyof Totals
type ProfileTab = 'activity' | 'punishments' | 'mod' | 'commands'

const props = defineProps<{ guild: { id: string; name: string }; memberId: string }>()
const route = useRoute()

const days = ref(30)
const data = ref<ProfileData | null>(null)
const failed = ref(false)
const shown = ref<Metric>('messages')
const tab = ref<ProfileTab>(
  route.query.tab === 'punishments' || route.query.tab === 'mod' || route.query.tab === 'commands' ? route.query.tab : 'activity'
)

watch(
  () => route.query.tab,
  (t) => {
    if (t === 'activity' || t === 'punishments' || t === 'mod' || t === 'commands') tab.value = t
  }
)

watch(
  [() => props.guild.id, () => props.memberId, days],
  async ([gid, mid, n]) => {
    failed.value = false
    const url = `/api/guilds/${gid}/members/${mid}?days=${n}`
    data.value = peek(url) ?? (data.value?.member.id === mid ? data.value : null)
    const res = await fetch(url).catch(() => null)
    if (res?.ok) data.value = keep(url, await res.json())
    else {
      failed.value = true
      toast.error("Couldn't load member profile", 'Refresh to try again.')
    }
  },
  { immediate: true }
)

const compact = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 })
const count = (n: number) => (n >= 100_000 ? compact.format(n) : n.toLocaleString('en'))
function duration(s: number): string {
  if (s < 60) return `${s}s`
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  if (!h) return `${m}m`
  if (h >= 100) return `${count(h)}h`
  return m ? `${h}h ${m}m` : `${h}h`
}
const hours = (s: number) => (s >= 3600 ? `${compact.format(s / 3600)}h` : `${Math.round(s / 60)}m`)

const METRICS: { key: Metric; label: string; icon: string; fmt: (n: number) => string; axis: (n: number) => string }[] = [
  { key: 'messages', label: 'Messages', icon: 'message', fmt: count, axis: (n) => compact.format(n) },
  { key: 'voice', label: 'Voice time', icon: 'mic', fmt: duration, axis: hours },
  { key: 'reactions', label: 'Reactions', icon: 'smile', fmt: count, axis: (n) => compact.format(n) },
  { key: 'invites', label: 'People invited', icon: 'join', fmt: count, axis: (n) => compact.format(n) }
]
const RANGES = [
  { key: 7, label: '7d' },
  { key: 30, label: '30d' },
  { key: 90, label: '90d' }
]
const CHART_TABS = METRICS.map((m) => ({ key: m.key, label: m.label, icon: m.icon }))

const PROFILE_TABS = computed(() => [
  { key: 'activity' as const, label: 'Activity', icon: 'levels' },
  { key: 'punishments' as const, label: 'Punishments', icon: 'alert', count: data.value?.punishments.total },
  { key: 'mod' as const, label: 'Mod history', icon: 'shield', count: data.value?.moderation.total },
  { key: 'commands' as const, label: 'Commands', icon: 'logs', count: data.value?.activity.commands.total }
])

const avatarOf = (p: User, size = 64) =>
  p.guildAvatar
    ? `https://cdn.discordapp.com/guilds/${props.guild.id}/users/${p.id}/avatars/${p.guildAvatar}.webp?size=${size}`
    : p.avatar
      ? `https://cdn.discordapp.com/avatars/${p.id}/${p.avatar}.webp?size=${size}`
      : `https://cdn.discordapp.com/embed/avatars/${Number((BigInt(p.id) >> 22n) % 6n)}.png`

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
const roleColor = (r: Role) => (r.color ? `#${r.color.toString(16).padStart(6, '0')}` : 'var(--muted)')

function change(now: number, before: number): { text: string; tone: 'up' | 'down' | 'flat' } | null {
  if (!before) return null
  const pct = Math.round(((now - before) / before) * 100)
  if (!pct) return { text: '0%', tone: 'flat' }
  return { text: `${pct > 0 ? '↑' : '↓'} ${Math.abs(pct)}%`, tone: pct > 0 ? 'up' : 'down' }
}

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
const shortDate = (at: string) => new Date(at).toLocaleDateString('en', { month: 'short', day: 'numeric', year: 'numeric' })
const birthdayInfo = computed(() => {
  const b = data.value?.profile.birthday
  if (!b) return null
  return computeCountdown(b.month, b.day, b.timezone, Date.now())
})

const hasActive = computed(() => {
  const a = data.value?.punishments.active
  return Boolean(a && (a.timeoutUntil || a.mutes.length || a.jail || a.hardban))
})
const series = (key: Metric) => data.value?.activity.series.map((d) => d[key]) ?? []
const metric = computed(() => METRICS.find((m) => m.key === shown.value)!)
const channels = (c: Channels, icon: string): Entry[] =>
  c.rows.map((r) => ({ key: r.id, label: r.name ?? (icon === 'hash' ? 'Old threads and deleted channels' : 'Deleted and temporary channels'), icon, count: r.count }))

// the cover: their own Discord banner, else their profile colour, else their picture blown up and blurred
const cover = computed(() => {
  const m = data.value?.member
  if (!m) return null
  if (m.banner) return { image: `url(https://cdn.discordapp.com/banners/${m.id}/${m.banner}.webp?size=1024)`, blur: false }
  if (m.accentColor) {
    const hex = `#${m.accentColor.toString(16).padStart(6, '0')}`
    return { image: `radial-gradient(80% 140% at 20% 0%, ${hex}, transparent 70%), linear-gradient(120deg, ${hex}55, #0c0c0e 75%)`, blur: false }
  }
  return { image: `url(${avatarOf(m, 256)})`, blur: true }
})
// the page glows in their banner's colour, else their picture's, else their Discord profile colour
watch(
  () => data.value?.member,
  async (m) => {
    if (!m) return
    const url = m.banner ? `https://cdn.discordapp.com/banners/${m.id}/${m.banner}.webp?size=300` : avatarOf(m, 128)
    const rgb = (await tintOf(url)) ?? (m.accentColor ? hexTint(m.accentColor) : null)
    if (data.value?.member.id === m.id) setTint('member', rgb)
  },
  { immediate: true }
)
onBeforeUnmount(() => setTint('member', null))
const rolesOpen = ref(false)
const boostedSince = (at: string) => `Boosting since ${shortDate(at)}`

function copyId() {
  copy(props.memberId, `User ID ${props.memberId}`)
}
</script>

<template>
  <div class="pcoverwrap">
    <span v-if="cover" class="pambient" :style="{ backgroundImage: cover.image }" aria-hidden="true" />
    <div class="pcover"><span v-if="cover" class="pbanner" :class="{ blur: cover.blur }" :style="{ backgroundImage: cover.image }" /><span v-else class="pbanner sk" /></div>
  </div>

  <section class="phead">
    <img v-if="data" :src="avatarOf(data.member, 256)" alt="" class="pav" />
    <span v-else class="pav sk" />
    <div class="pwho">
      <div class="pnamerow">
        <h1>{{ data?.member.name ?? '…' }}</h1>
        <template v-if="data">
          <span v-if="data.punishments.active.hardban" class="cbadge hard">Hardbanned</span>
          <span v-else-if="!data.member.inServer" class="cbadge soft">Not in server</span>
          <span v-if="data.punishments.active.jail" class="cbadge hard">Jailed</span>
          <span v-if="data.punishments.active.timeoutUntil" class="cbadge hard">Timed out</span>
          <span v-if="data.punishments.active.mutes.length" class="cbadge">Muted</span>
        </template>
      </div>
      <p class="pline">
        <button type="button" class="pid" title="Copy user ID" @click="copyId">{{ memberId }}</button>
        <template v-if="data">
          <span v-if="data.member.joinedAt">Joined <b>{{ shortDate(data.member.joinedAt) }}</b></span>
          <span v-if="birthdayInfo" :title="birthdayInfo.isUtc ? 'In UTC (no timezone set)' : `In ${birthdayInfo.tz}`">
            Birthday <b>{{ birthdayInfo.dateLabel }}</b> ({{ birthdayInfo.label }})
          </span>
        </template>
      </p>
    </div>
    <div v-if="data && (data.member.premium || data.member.boostingSince)" class="pbadges">
      <span v-if="data.member.premium" class="pbadge premium" title="bloob premium" aria-label="bloob premium">
        <svg viewBox="0 0 128 128" aria-hidden="true">
          <path
            fill-rule="evenodd"
            d="M115.83 92.31C100.54 118.82 61.31 123.86 35.06 112.47 22.94 107.22 11.88 98.02 7.48 85.19 4.82 78.29 4.35 70.71 5.38 63.44 8.24 43.34 21.9 25.78 41.94 20.52c4.81-1.26 10.02-1.97 15-1.48 7.16.71 13.78 3.55 18.7 8.9 1.61 1.74 4.07 6.85 5.54 7.73.3-.1.47-.04.69-.34.96-1.33 2.34-5.9 5.05-9.39 5.14-6.62 13.54-11.52 22.14-10.97 8.47.53 13.78 7.75 15.11 15.59 1.51 8.88-1.64 17.75-2.62 26.5-.39 3.52 0 6.99.12 10.5.3 8.66-1.66 17.17-5.84 24.75ZM40.49 58.19a8.8 8.8 0 0 0-8.8 8.8v5.52a8.8 8.8 0 0 0 8.8 8.8h.9a8.8 8.8 0 0 0 8.8-8.8v-5.52a8.8 8.8 0 0 0-8.8-8.8Zm40.37 0a8.8 8.8 0 0 0-8.8 8.8v5.52a8.8 8.8 0 0 0 8.8 8.8h1.02a8.8 8.8 0 0 0 8.8-8.8v-5.52a8.8 8.8 0 0 0-8.8-8.8Z"
          />
        </svg>
      </span>
      <span v-if="data.member.boostingSince" class="pbadge boost" :title="boostedSince(data.member.boostingSince)" :aria-label="boostedSince(data.member.boostingSince)">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M12 1.5 20.5 6.5v11L12 22.5l-8.5-5v-11L12 1.5Z" />
          <path d="M12 1.5 20.5 6.5 12 11.5 3.5 6.5Z" fill="#fff" opacity=".28" />
          <path d="M12 11.5 20.5 6.5v11L12 22.5Z" fill="#000" opacity=".16" />
          <path d="M12 6.2 16.3 8.7v5L12 16.2l-4.3-2.5v-5L12 6.2Z" fill="#fff" opacity=".85" />
        </svg>
      </span>
    </div>
  </section>

  <p v-if="failed" class="err">Couldn't load this member's profile. Refresh to try again.</p>
  <template v-else-if="data">
    <div class="pfacts">
      <div v-if="data.activity.rank.rank"><span>Rank</span><b>#{{ data.activity.rank.rank }}<small>of {{ count(data.activity.rank.of) }}</small></b></div>
      <div v-if="data.profile.xp"><span>Level</span><b>{{ data.profile.level }}<small>{{ count(data.profile.xp) }} XP</small></b></div>
      <div>
        <span>Messages ({{ data.days }}d)</span>
        <b>{{ count(data.activity.totals.messages) }}<small v-for="c in [change(data.activity.totals.messages, data.activity.before.messages)].filter(Boolean)" :key="'m'" class="delta" :class="c!.tone">{{ c!.text }}</small></b>
      </div>
      <div><span>Voice ({{ data.days }}d)</span><b>{{ duration(data.activity.totals.voice) }}</b></div>
      <button type="button" @click="tab = 'punishments'">
        <span>Punishments</span><b :class="{ rednum: hasActive }">{{ data.punishments.total.toLocaleString('en') }}<small v-if="hasActive" class="delta down">Active</small></b>
      </button>
    </div>

    <div v-if="data.member.roles.length" class="prolebar">
      <button type="button" class="rolesbtn" :aria-expanded="rolesOpen" @click="rolesOpen = !rolesOpen">
        <span class="rdots"><i v-for="r in data.member.roles.slice(0, 6)" :key="r.id" :style="{ background: roleColor(r) }" /></span>
        {{ data.member.roles.length }} {{ data.member.roles.length === 1 ? 'role' : 'roles' }}
        <Icon name="chevron" />
      </button>
      <div v-if="rolesOpen" class="proles">
        <span v-for="r in data.member.roles" :key="r.id" class="chip rolechip"><i :style="{ background: roleColor(r) }" />{{ r.name }}</span>
      </div>
    </div>

    <div class="actbar pbar">
      <Tabs v-model="tab" :options="PROFILE_TABS" />
      <Tabs v-model="days" :options="RANGES" />
    </div>

    <!-- Activity -->
    <section v-if="tab === 'activity'" class="block compact">
      <div class="box chartbox">
        <div class="stats">
          <div class="stat"><span>Messages</span><b>{{ count(data.activity.totals.messages) }}</b></div>
          <div class="stat"><span>Voice time</span><b>{{ duration(data.activity.totals.voice) }}</b></div>
          <div class="stat"><span>Reactions</span><b>{{ count(data.activity.totals.reactions) }}</b></div>
          <div class="stat"><span>People invited</span><b>{{ count(data.activity.totals.invites) }}</b></div>
        </div>
        <div class="chead">
          <div>
            <h2>Day by day</h2>
            <p class="m">{{ metric.label }} each day of the last {{ data.days }} days.</p>
          </div>
          <Tabs v-model="shown" :options="CHART_TABS" />
        </div>
        <Chart :days="data.activity.series.map((d) => d.day)" :series="[{ label: metric.label, values: series(shown) }]" :format="metric.fmt" :axis="metric.axis" average />
      </div>

      <div class="rankpair">
        <Ranking
          title="Where they talk"
          line="Messages in each channel since tracking began."
          column="Messages"
          :rows="channels(data.activity.channels.messages, 'hash')"
          :total="data.activity.channels.messages.total"
          :fmt="count"
          none="No messages counted yet."
        />
        <Ranking
          title="Where they hang out in voice"
          line="Voice time in each channel since tracking began."
          column="Time"
          :rows="channels(data.activity.channels.voice, 'volume')"
          :total="data.activity.channels.voice.total"
          :fmt="duration"
          none="No time in voice counted yet."
        />
      </div>
    </section>

    <!-- Punishments -->
    <section v-else-if="tab === 'punishments'" class="block compact">
      <div v-if="hasActive" class="box activebox">
        <div class="lhead">
          <span class="tile"><Icon name="alert" /></span>
          <div>
            <h2>Active sanctions</h2>
            <p class="m">Currently active punishments on {{ data.member.name }}.</p>
          </div>
        </div>
        <div class="activelist">
          <div v-if="data.punishments.active.hardban" class="sanc">
            <span class="cbadge hard">Hardban</span>
            <span>{{ data.punishments.active.hardban.reason || 'No reason provided' }}</span>
          </div>
          <div v-if="data.punishments.active.timeoutUntil" class="sanc">
            <span class="cbadge hard">Timeout</span>
            <span>Ends {{ fullDate(data.punishments.active.timeoutUntil) }}</span>
          </div>
          <div v-if="data.punishments.active.jail" class="sanc">
            <span class="cbadge hard">Jailed</span>
            <span>{{ data.punishments.active.jail.expiresAt ? `Ends ${fullDate(data.punishments.active.jail.expiresAt)}` : 'Indefinite' }}</span>
          </div>
          <div v-for="(m, i) in data.punishments.active.mutes" :key="i" class="sanc">
            <span class="cbadge">{{ titleCase(actionName(m.type)) }} mute</span>
            <span>{{ m.reason || 'No reason' }} · {{ m.expiresAt ? `ends ${fullDate(m.expiresAt)}` : 'indefinite' }}</span>
          </div>
        </div>
      </div>

      <div v-if="data.punishments.actions.length" class="chipsbar">
        <span v-for="a in data.punishments.actions" :key="a.action" class="fchip static" :class="tone(a.action)">
          {{ titleCase(actionName(a.action)) }} <span>{{ a.count }}</span>
        </span>
      </div>

      <div class="box modlist">
        <div class="lhead">
          <span class="tile"><Icon name="shield" /></span>
          <div>
            <h2>Punishment history</h2>
            <p class="m">All moderation cases targeting {{ data.member.name }}, newest first.</p>
          </div>
        </div>
        <div v-for="c in data.punishments.cases" :key="c.id" class="mcase">
          <div class="mcasetop static">
            <span class="caseid">#{{ c.id }}</span>
            <span class="cbadge" :class="tone(c.action)">{{ titleCase(actionName(c.action)) }}</span>
            <div class="mcasepeople">
              <span class="by">by</span>
              <RouterLink :to="`/server/${guild.id}/members/${c.moderator.id}?tab=mod`" class="userlink">
                <img :src="avatarOf(c.moderator, 48)" alt="" />
                <b>{{ c.moderator.name }}</b>
              </RouterLink>
            </div>
            <span class="when" :title="fullDate(c.at)">{{ fullDate(c.at) }} · {{ ago(c.at) }}</span>
          </div>
          <div v-if="c.reason" class="mcasereason">
            <span class="rlbl">Reason</span>
            <span>{{ c.reason }}</span>
          </div>
        </div>
        <p v-if="!data.punishments.cases.length" class="none">Clean record — no punishments on file.</p>
      </div>

      <div class="box modlist" style="margin-top: 14px">
        <div class="lhead">
          <span class="tile"><Icon name="logs" /></span>
          <div>
            <h2>Moderator notes</h2>
            <p class="m">Internal notes added via /case notes.</p>
          </div>
        </div>
        <div v-for="n in data.punishments.notes" :key="n.id" class="mcase">
          <div class="mcasetop static">
            <RouterLink :to="`/server/${guild.id}/members/${n.author.id}?tab=mod`" class="userlink">
              <img :src="avatarOf(n.author, 48)" alt="" />
              <b>{{ n.author.name }}</b>
            </RouterLink>
            <span class="when" :title="fullDate(n.at)">{{ fullDate(n.at) }} · {{ ago(n.at) }}</span>
          </div>
          <div class="mcasereason">
            <span>{{ n.note }}</span>
          </div>
        </div>
        <p v-if="!data.punishments.notes.length" class="none">No moderator notes on {{ data.member.name }}.</p>
      </div>
    </section>

    <!-- Mod History -->
    <section v-else-if="tab === 'mod'" class="block compact">
      <div v-if="data.moderation.actions.length" class="chipsbar">
        <span v-for="a in data.moderation.actions" :key="a.action" class="fchip static" :class="tone(a.action)">
          {{ titleCase(actionName(a.action)) }} <span>{{ a.count }}</span>
        </span>
      </div>

      <div class="box modlist">
        <div class="lhead">
          <span class="tile"><Icon name="shield" /></span>
          <div>
            <h2>Moderation history</h2>
            <p class="m">Cases handled by {{ data.member.name }} as moderator, newest first.</p>
          </div>
        </div>
        <div v-for="c in data.moderation.cases" :key="c.id" class="mcase">
          <div class="mcasetop static">
            <span class="caseid">#{{ c.id }}</span>
            <span class="cbadge" :class="tone(c.action)">{{ titleCase(actionName(c.action)) }}</span>
            <div class="mcasepeople">
              <span class="by">on</span>
              <RouterLink :to="`/server/${guild.id}/members/${c.target.id}?tab=punishments`" class="userlink">
                <img :src="avatarOf(c.target, 48)" alt="" />
                <b>{{ c.target.name }}</b>
              </RouterLink>
            </div>
            <span class="when" :title="fullDate(c.at)">{{ fullDate(c.at) }} · {{ ago(c.at) }}</span>
          </div>
          <div v-if="c.reason" class="mcasereason">
            <span class="rlbl">Reason</span>
            <span>{{ c.reason }}</span>
          </div>
        </div>
        <p v-if="!data.moderation.cases.length" class="none">{{ data.member.name }} hasn't taken any moderation actions through bloob.</p>
      </div>
    </section>

    <!-- Commands -->
    <section v-else-if="tab === 'commands'" class="block compact">
      <div class="box modlist">
        <div class="lhead">
          <span class="tile"><Icon name="logs" /></span>
          <div>
            <h2>Recent commands</h2>
            <p class="m">{{ data.activity.commands.total.toLocaleString('en') }} commands in the last {{ data.days }} days.</p>
          </div>
        </div>
        <div v-for="(r, i) in data.activity.commands.recent" :key="i" class="entry">
          <div class="etext">
            <span>Used <code>/{{ r.command }}</code></span>
            <span v-if="r.channel" class="why">#{{ r.channel }}</span>
          </div>
          <span class="when" :title="fullDate(r.at)">{{ ago(r.at) }}</span>
        </div>
        <p v-if="!data.activity.commands.recent.length" class="none">No commands recorded for {{ data.member.name }}.</p>
      </div>
    </section>
  </template>
  <template v-else>
    <div class="pfacts"><div v-for="n in 5" :key="n"><span class="sk sk-line" style="width: 60px; margin: 0" /><span class="sk sk-val" style="margin-top: 10px" /></div></div>
  </template>
</template>
