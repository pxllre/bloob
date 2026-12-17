<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { me } from '../session.ts'
import { keep, peek } from '../cache.ts'
import { toast } from '../toast.ts'
import AreaChart from './AreaChart.vue'
import Birthdays from './Birthdays.vue'
import Chart from './Chart.vue'
import Icon from './Icon.vue'
import Ranking, { type Entry } from './Ranking.vue'
import ServerLog from './ServerLog.vue'
import Tabs from './Tabs.vue'

type Totals = { messages: number; voice: number; joins: number; reactions: number; invites: number }
type Day = Totals & { day: string }
type User = { id: string; name: string; avatar: string | null; guildAvatar?: string | null }
type Person = User & { count: number; before: number }
type Unique = { now: number; before: number }
type Channels = { rows: { id: string; name: string | null; count: number }[]; total: number; count: number }
type Activity = {
  days: number
  since: string | null
  series: Day[]
  totals: Totals
  before: Totals
  messages: { members: Person[]; unique: Unique; channels: Channels }
  voice: { members: Person[]; unique: Unique; channels: Channels }
  reactions: { members: Person[]; unique: Unique; emojis: { emoji: string; count: number; total: number }[] }
  invites: { codes: { code: string; inviter: User | null; count: number; before: number }[]; inviters: Person[]; series: { code: string; values: number[] }[] }
}
type Metric = 'messages' | 'voice' | 'joins' | 'reactions'
type Section = 'messages' | 'voice' | 'invites' | 'reactions'

// `summary` is Overview's short version: the greeting, the four totals, and Overview's logs & birthdays
const props = defineProps<{ guild: { id: string; name: string; members?: number; manage?: boolean }; summary?: boolean }>()

const days = ref(30)
const data = ref<Activity | null>(null)
const failed = ref(false)
const section = ref<Section>('messages')
const inviteView = ref<'day' | 'total'>('day')

watch(
  [days, () => props.guild.id],
  async ([n, gid]) => {
    failed.value = false
    const url = `/api/guilds/${gid}/activity?days=${n}`
    data.value = peek(url) ?? data.value
    const res = await fetch(url).catch(() => null)
    if (res?.ok) data.value = keep(url, await res.json())
    else {
      failed.value = true
      toast.error("Couldn't load this server's activity", res?.status === 403 ? 'It was made private.' : 'Refresh to try again.')
    }
  },
  { immediate: true }
)

const compact = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 })
const count = (n: number) => (n >= 100_000 ? compact.format(n) : n.toLocaleString('en'))
const axisCount = (n: number) => compact.format(n)
function duration(s: number): string {
  if (s < 60) return `${s}s`
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  if (!h) return `${m}m`
  if (h >= 100) return `${count(h)}h`
  return m ? `${h}h ${m}m` : `${h}h`
}
const hours = (s: number) => (s >= 3600 ? `${compact.format(s / 3600)}h` : `${Math.round(s / 60)}m`)

const METRICS: { key: Metric; tab: Section; label: string; icon: string; fmt: (n: number) => string }[] = [
  { key: 'messages', tab: 'messages', label: 'Messages', icon: 'message', fmt: count },
  { key: 'voice', tab: 'voice', label: 'Voice time', icon: 'mic', fmt: duration },
  { key: 'joins', tab: 'invites', label: 'New members', icon: 'join', fmt: count },
  { key: 'reactions', tab: 'reactions', label: 'Reactions', icon: 'smile', fmt: count }
]
const RANGES = [
  { key: 7, label: '7d' },
  { key: 30, label: '30d' },
  { key: 90, label: '90d' }
]
const SECTIONS = [
  { key: 'messages' as const, label: 'Messages', icon: 'message' },
  { key: 'voice' as const, label: 'Voice', icon: 'mic' },
  { key: 'invites' as const, label: 'Members & Invites', icon: 'team' },
  { key: 'reactions' as const, label: 'Reactions', icon: 'smile' }
]
const INVITE_VIEWS = [
  { key: 'day' as const, label: 'By day' },
  { key: 'total' as const, label: 'Running total' }
]

// the change against the period before; nothing to compare with when that period had none
function change(now: number, before: number): { text: string; tone: 'up' | 'down' | 'flat' } | null {
  if (!before) return null
  const pct = Math.round(((now - before) / before) * 100)
  if (!pct) return { text: '0%', tone: 'flat' }
  return { text: `${pct > 0 ? '↑' : '↓'} ${Math.abs(pct)}%`, tone: pct > 0 ? 'up' : 'down' }
}

const greeting = computed(() => {
  const h = new Date().getHours()
  const part = h < 5 ? 'evening' : h < 12 ? 'morning' : h < 18 ? 'afternoon' : 'evening'
  return `Good ${part}, ${me.value?.username || 'there'}`
})
const sinceText = computed(() =>
  data.value?.since ? new Date(`${data.value.since}T00:00:00`).toLocaleDateString('en', { day: 'numeric', month: 'long' }) : null
)

const dayList = computed(() => data.value?.series.map((d) => d.day) ?? [])
const series = (key: keyof Totals) => data.value?.series.map((d) => d[key]) ?? []

const avatar = (p: User) =>
  p.guildAvatar
    ? `https://cdn.discordapp.com/guilds/${props.guild.id}/users/${p.id}/avatars/${p.guildAvatar}.webp?size=64`
    : p.avatar
      ? `https://cdn.discordapp.com/avatars/${p.id}/${p.avatar}.webp?size=64`
      : `https://cdn.discordapp.com/embed/avatars/${Number((BigInt(p.id) >> 22n) % 6n)}.png`
const memberLink = (uid: string) =>
  props.guild.manage ? `/server/${props.guild.id}/members/${uid}` : `/server/${props.guild.id}/activity?member=${uid}`
const people = (rows: Person[]): Entry[] =>
  rows.map((p) => ({ key: p.id, label: p.name, img: avatar(p), count: p.count, before: p.before, to: memberLink(p.id) }))
const channels = (c: Channels, icon: string): Entry[] =>
  c.rows.map((r) => ({ key: r.id, label: r.name ?? (icon === 'hash' ? 'Old threads and deleted channels' : 'Deleted and temporary channels'), icon, count: r.count }))
// custom emojis are stored as <:name:id>
const emojis = computed<Entry[]>(() =>
  (data.value?.reactions.emojis ?? []).map((e) => {
    const custom = /^<(a?):(\w+):(\d+)>$/.exec(e.emoji)
    return custom
      ? { key: e.emoji, label: `:${custom[2]}:`, img: `https://cdn.discordapp.com/emojis/${custom[3]}.${custom[1] ? 'gif' : 'webp'}?size=48`, count: e.count }
      : { key: e.emoji, label: e.emoji, emoji: e.emoji, count: e.count }
  })
)

// the invite chart's lines: the brightest for the busiest invite
const LINE = ['#ececee', '#a2a2a8', '#6c6c73', '#4a4a50', '#36363b']
const inviteLines = computed(() =>
  (data.value?.invites.series ?? []).map((s, i) => {
    let run = 0
    return { label: s.code, color: LINE[i], values: inviteView.value === 'day' ? s.values : s.values.map((v) => (run += v)) }
  })
)
</script>

<template>
  <section class="intro">
    <div class="head">
      <div>
        <h1>{{ summary ? greeting : 'Activity' }}</h1>
        <p class="m">Here's how <b>{{ guild.name }}</b> has been doing over the last {{ days }} days.</p>
      </div>
      <Tabs v-model="days" :options="RANGES" />
    </div>
    <hr />
  </section>

  <p v-if="failed" class="err">Couldn't load this server's activity. Refresh to try again.</p>
  <template v-else>
    <div class="metrics">
      <div
        v-for="m in METRICS"
        :key="m.key"
        class="metric"
        :class="{ clickable: !summary, active: !summary && section === m.tab }"
        @click="!summary && (section = m.tab)"
      >
        <div class="mhead">
          <span class="tile"><Icon :name="m.icon" /></span>
          <span class="mlabel">{{ m.label }}</span>
          <template v-if="data">
            <span v-for="c in [change(data.totals[m.key], data.before[m.key])].filter(Boolean)" :key="m.key + 'c'" class="delta" :class="c!.tone">{{ c!.text }}</span>
          </template>
          <span v-else class="sk sk-pill" />
        </div>
        <strong v-if="data" class="mval">{{ m.fmt(data.totals[m.key]) }}</strong>
        <span v-else class="sk sk-val" />
        <AreaChart v-if="data" :values="series(m.key)" spark />
      </div>
    </div>

    <RouterLink v-if="summary" :to="`/server/${guild.id}/activity`" class="box more">
      <span class="tile"><Icon name="levels" /></span>
      <span><b>All activity</b><span class="m">Members, messages, voice, invites and reactions, with everyone's top lists.</span></span>
      <Icon name="chevron" class="go" />
    </RouterLink>
    <ServerLog v-if="summary" :guild="guild" :days="days" />
    <Birthdays v-if="summary" :guild="guild" />

    <template v-else-if="data">
      <div class="actbar">
        <Tabs v-model="section" :options="SECTIONS" />
      </div>

      <!-- messages -->
      <section v-if="section === 'messages'" class="block compact">
        <div class="box chartbox">
          <div class="stats">
            <div class="stat"><span>Messages</span><b>{{ count(data.totals.messages) }}</b></div>
            <div class="stat"><span>Members who talked</span><b>{{ count(data.messages.unique.now) }}</b></div>
            <div class="stat"><span>Channels used</span><b>{{ count(data.messages.channels.count) }}</b></div>
          </div>
          <Chart :days="dayList" :series="[{ label: 'Messages', values: series('messages') }]" :format="count" :axis="axisCount" average />
        </div>
        <div class="rankpair">
          <Ranking
            title="Top members"
            :line="`Most messages in the last ${data.days} days.`"
            column="Messages"
            :rows="people(data.messages.members)"
            :total="data.totals.messages"
            :fmt="count"
            :none="`Nobody sent a message in the last ${data.days} days.`"
            change
          />
          <Ranking
            title="Top channels"
            :line="`Messages per channel since ${sinceText ?? 'tracking began'}.`"
            column="Messages"
            :rows="channels(data.messages.channels, 'hash')"
            :total="data.messages.channels.total"
            :fmt="count"
            none="No messages counted yet."
          />
        </div>
      </section>

      <!-- voice -->
      <section v-else-if="section === 'voice'" class="block compact">
        <div class="box chartbox">
          <div class="stats">
            <div class="stat"><span>Voice time</span><b>{{ duration(data.totals.voice) }}</b></div>
            <div class="stat"><span>Members in voice</span><b>{{ count(data.voice.unique.now) }}</b></div>
            <div class="stat"><span>Channels used</span><b>{{ count(data.voice.channels.count) }}</b></div>
          </div>
          <Chart :days="dayList" :series="[{ label: 'Voice', values: series('voice') }]" :format="duration" :axis="hours" average />
        </div>
        <div class="rankpair">
          <Ranking
            title="Top members"
            :line="`Most time in voice in the last ${data.days} days.`"
            column="Time"
            :rows="people(data.voice.members)"
            :total="data.totals.voice"
            :fmt="duration"
            :none="`Nobody was in voice in the last ${data.days} days.`"
            change
          />
          <Ranking
            title="Top channels"
            :line="`Voice time per channel since ${sinceText ?? 'tracking began'}.`"
            column="Time"
            :rows="channels(data.voice.channels, 'volume')"
            :total="data.voice.channels.total"
            :fmt="duration"
            none="No time in voice counted yet."
          />
        </div>
      </section>

      <!-- members & invites -->
      <section v-else-if="section === 'invites'" class="block compact">
        <div class="box chartbox">
          <div class="stats">
            <div v-if="guild.members" class="stat"><span>Members now</span><b>{{ count(guild.members) }}</b></div>
            <div class="stat"><span>New members</span><b>{{ count(data.totals.joins) }}</b></div>
            <div class="stat"><span>Joined through an invite</span><b>{{ count(data.totals.invites) }}</b></div>
          </div>
          <Chart :days="dayList" :series="[{ label: 'Joins', values: series('joins') }]" :format="count" :axis="axisCount" average />
        </div>
        <div class="box chartbox" style="margin-top: 14px">
          <div class="chead">
            <div>
              <h2>Invite activity</h2>
              <p class="m">Which invites brought people in.</p>
            </div>
            <div class="legend">
              <span v-for="l in inviteLines" :key="l.label"><i :style="{ background: l.color }" />{{ l.label }}</span>
            </div>
            <Tabs v-model="inviteView" :options="INVITE_VIEWS" />
          </div>
          <Chart v-if="inviteLines.length" kind="lines" :days="dayList" :series="inviteLines" :format="count" :axis="axisCount" />
          <p v-else class="none">Nobody joined through an invite in the last {{ data.days }} days.</p>
        </div>
        <div class="rankpair">
          <Ranking
            title="Top invites"
            :line="`Invites used in the last ${data.days} days.`"
            column="Joins"
            :rows="data.invites.codes.map((c) => ({ key: c.code, label: c.inviter ? `${c.code} · ${c.inviter.name}` : `${c.code} · vanity link`, icon: 'link', count: c.count, before: c.before }))"
            :total="data.totals.invites"
            :fmt="count"
            :none="`Nobody joined through an invite in the last ${data.days} days.`"
            change
          />
          <Ranking
            title="Top inviters"
            :line="`Whose invites brought the most people in the last ${data.days} days.`"
            column="Joins"
            :rows="people(data.invites.inviters)"
            :total="data.totals.invites"
            :fmt="count"
            :none="`Nobody's invite was used in the last ${data.days} days.`"
            change
          />
        </div>
      </section>

      <!-- reactions -->
      <section v-else-if="section === 'reactions'" class="block compact">
        <div class="box chartbox">
          <div class="stats">
            <div class="stat"><span>Reactions</span><b>{{ count(data.totals.reactions) }}</b></div>
            <div class="stat"><span>Members who reacted</span><b>{{ count(data.reactions.unique.now) }}</b></div>
          </div>
          <Chart :days="dayList" :series="[{ label: 'Reactions', values: series('reactions') }]" :format="count" :axis="axisCount" average />
        </div>
        <div class="rankpair">
          <Ranking
            title="Top reactors"
            :line="`Most reactions in the last ${data.days} days.`"
            column="Reactions"
            :rows="people(data.reactions.members)"
            :total="data.totals.reactions"
            :fmt="count"
            :none="`Nobody reacted in the last ${data.days} days.`"
            change
          />
          <Ranking
            title="Top emojis"
            :line="`Most used reactions since ${sinceText ?? 'tracking began'}.`"
            column="Uses"
            :rows="emojis"
            :total="data.reactions.emojis[0]?.total ?? 0"
            :fmt="count"
            none="No reactions counted yet."
          />
        </div>
      </section>
    </template>
    <template v-else-if="!summary">
      <div class="block compact"><div class="box chartbox sk-box" /></div>
    </template>
  </template>
</template>
