<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { keep, peek } from '../cache.ts'
import { toast } from '../toast.ts'
import AreaChart from './AreaChart.vue'
import Chart from './Chart.vue'
import Icon from './Icon.vue'
import Ranking, { type Entry } from './Ranking.vue'
import Tabs from './Tabs.vue'

type Totals = { messages: number; voice: number; reactions: number; invites: number }
type Channels = { rows: { id: string; name: string | null; count: number }[]; total: number }
type Data = {
  days: number
  member: { id: string; name: string; avatar: string | null; guildAvatar?: string | null }
  rank: { rank: number | null; of: number }
  series: (Totals & { day: string })[]
  totals: Totals
  before: Totals
  channels: { messages: Channels; voice: Channels }
}
type Metric = keyof Totals

// one member's activity, opened from a name in the Activity page's top lists
const props = defineProps<{ guild: { id: string; name: string }; member: string }>()

const days = ref(30)
const data = ref<Data | null>(null)
const failed = ref(false)
const shown = ref<Metric>('messages')

watch(
  [days, () => props.member],
  async ([n, member]) => {
    failed.value = false
    const url = `/api/guilds/${props.guild.id}/activity?days=${n}&member=${member}`
    data.value = peek(url) ?? data.value
    const res = await fetch(url).catch(() => null)
    if (res?.ok) data.value = keep(url, await res.json())
    else {
      failed.value = true
      toast.error("Couldn't load this member's activity", res?.status === 403 ? 'It was made private.' : 'Refresh to try again.')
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
const TABS = METRICS.map((m) => ({ key: m.key, label: m.label, icon: m.icon }))

function change(now: number, before: number): { text: string; tone: 'up' | 'down' | 'flat' } | null {
  if (!before) return null
  const pct = Math.round(((now - before) / before) * 100)
  if (!pct) return { text: '0%', tone: 'flat' }
  return { text: `${pct > 0 ? '↑' : '↓'} ${Math.abs(pct)}%`, tone: pct > 0 ? 'up' : 'down' }
}

const avatar = computed(() => {
  const p = data.value?.member
  if (!p) return ''
  return p.guildAvatar
    ? `https://cdn.discordapp.com/guilds/${props.guild.id}/users/${p.id}/avatars/${p.guildAvatar}.webp?size=128`
    : p.avatar
      ? `https://cdn.discordapp.com/avatars/${p.id}/${p.avatar}.webp?size=128`
      : `https://cdn.discordapp.com/embed/avatars/${Number((BigInt(p.id) >> 22n) % 6n)}.png`
})
const series = (key: Metric) => data.value?.series.map((d) => d[key]) ?? []
const metric = computed(() => METRICS.find((m) => m.key === shown.value)!)
const channels = (c: Channels, icon: string): Entry[] =>
  c.rows.map((r) => ({ key: r.id, label: r.name ?? (icon === 'hash' ? 'Old threads and deleted channels' : 'Deleted and temporary channels'), icon, count: r.count }))
</script>

<template>
  <section class="intro">
    <RouterLink :to="`/server/${guild.id}/activity`" class="backlink"><Icon name="back" />Everyone</RouterLink>
    <div class="head">
      <div class="mhero">
        <img v-if="data" :src="avatar" alt="" />
        <span v-else class="sk" style="width: 64px; height: 64px; border-radius: 50%" />
        <div>
          <h1>{{ data?.member.name ?? '…' }}</h1>
          <p v-if="data" class="m">
            <template v-if="data.rank.rank">
              <b>#{{ data.rank.rank }}</b> of {{ count(data.rank.of) }} by messages in <b>{{ guild.name }}</b> over the last {{ data.days }} days.
            </template>
            <template v-else>Hasn't sent a message in <b>{{ guild.name }}</b> in the last {{ data.days }} days.</template>
          </p>
        </div>
      </div>
      <Tabs v-model="days" :options="RANGES" />
    </div>
    <hr />
  </section>

  <p v-if="failed" class="err">Couldn't load this member's activity. Refresh to try again.</p>
  <template v-else-if="data">
    <div class="metrics">
      <div v-for="m in METRICS" :key="m.key" class="metric">
        <div class="mhead">
          <span class="tile"><Icon :name="m.icon" /></span>
          <span class="mlabel">{{ m.label }}</span>
          <span v-for="c in [change(data.totals[m.key], data.before[m.key])].filter(Boolean)" :key="m.key + 'c'" class="delta" :class="c!.tone">{{ c!.text }}</span>
        </div>
        <strong class="mval">{{ m.fmt(data.totals[m.key]) }}</strong>
        <AreaChart :values="series(m.key)" spark />
      </div>
    </div>

    <section class="block">
      <div class="box chartbox">
        <div class="chead">
          <div>
            <h2>Day by day</h2>
            <p class="m">{{ metric.label }} each day of the last {{ data.days }} days.</p>
          </div>
          <Tabs v-model="shown" :options="TABS" />
        </div>
        <Chart :days="data.series.map((d) => d.day)" :series="[{ label: metric.label, values: series(shown) }]" :format="metric.fmt" :axis="metric.axis" average />
      </div>
      <div class="rankpair">
        <Ranking
          title="Where they talk"
          line="Messages in each channel since tracking began."
          column="Messages"
          :rows="channels(data.channels.messages, 'hash')"
          :total="data.channels.messages.total"
          :fmt="count"
          none="No messages counted yet."
        />
        <Ranking
          title="Where they hang out in voice"
          line="Voice time in each channel since tracking began."
          column="Time"
          :rows="channels(data.channels.voice, 'volume')"
          :total="data.channels.voice.total"
          :fmt="duration"
          none="No time in voice counted yet."
        />
      </div>
    </section>
  </template>
  <template v-else>
    <div class="metrics"><div v-for="n in 4" :key="n" class="metric"><span class="sk sk-val" /></div></div>
  </template>
</template>
