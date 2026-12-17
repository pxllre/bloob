<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { keep, peek } from '../cache.ts'
import { toast } from '../toast.ts'
import Icon from './Icon.vue'
import Select, { type SelectOption } from './Select.vue'

type User = { id: string; name: string; avatar: string | null; guildAvatar?: string | null }
type Log = {
  days: number
  moderation: { actions: { action: string; count: number }[]; recent: { id: number; action: string; target: User; moderator: User; reason: string | null; at: string }[] }
  commands: {
    total: number
    people: number
    top: { command: string; count: number }[]
    recent: { command: string; slash: boolean; user: User; channel: string | null; at: string }[]
  }
}

// Overview's logs: what bloob's moderation did in the server and which commands people used
const props = defineProps<{ guild: { id: string }; days: number }>()
const log = ref<Log | null>(null)
const only = ref('')
const revealed = ref<Record<number, boolean>>({})
function toggleReason(id: number, hasReason: boolean) {
  if (!hasReason) return
  revealed.value[id] = !revealed.value[id]
}

watch(
  [() => props.days, only],
  async ([n, a]) => {
    revealed.value = {}
    const url = `/api/guilds/${props.guild.id}/log?days=${n}&action=${encodeURIComponent(a)}`
    log.value = peek(url) ?? log.value
    const res = await fetch(url).catch(() => null)
    if (res?.ok) log.value = keep(url, await res.json())
    else toast.error("Couldn't load the server's logs", 'Refresh to try again.')
  },
  { immediate: true }
)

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
// the action's word as people say it
const ACTION: Record<string, string> = { imute: 'image mute', unimute: 'image unmute', rmute: 'reaction mute', unrmute: 'reaction unmute', clearwarns: 'warns cleared' }
const action = (a: string) => ACTION[a] ?? a
const titleCase = (s: string) => s.replace(/\b\w/g, (c) => c.toUpperCase())
// bans and kicks stand out, undoing ones are quiet
const tone = (a: string) => (/^(ban|kick|jail|hardban)$/.test(a) ? 'hard' : a.startsWith('un') || a === 'clearwarns' ? 'soft' : '')

const actionOptions = computed<SelectOption<string>[]>(() => {
  const list = log.value?.moderation.actions ?? []
  if (!list.length) return []
  const total = list.reduce((n, a) => n + a.count, 0)
  return [{ key: '', label: 'All actions', meta: total }, ...list.map((a) => ({ key: a.action, label: titleCase(action(a.action)), meta: a.count }))]
})
</script>

<template>
  <div class="logs">
    <section class="box logbox">
      <div class="lhead">
        <span class="tile"><Icon name="shield" /></span>
        <div>
          <h2>Moderation log <RouterLink :to="`/server/${guild.id}/moderation`" class="viewall">View all →</RouterLink></h2>
          <p class="m">What moderators did through bloob, newest first.</p>
        </div>
        <Select v-if="actionOptions.length" v-model="only" :options="actionOptions" label="Show which actions" />
      </div>
      <div v-if="log" class="lbody">
        <div
          v-for="c in log.moderation.recent"
          :key="c.id"
          class="entry"
          :class="{ hasreason: !!c.reason, open: !!revealed[c.id] }"
          :role="c.reason ? 'button' : undefined"
          :tabindex="c.reason ? 0 : undefined"
          :aria-expanded="c.reason ? !!revealed[c.id] : undefined"
          :title="c.reason ? (revealed[c.id] ? 'Hide reason' : 'View reason') : undefined"
          @click="toggleReason(c.id, !!c.reason)"
          @keydown.enter.prevent="toggleReason(c.id, !!c.reason)"
          @keydown.space.prevent="toggleReason(c.id, !!c.reason)"
        >
          <img :src="avatar(c.target)" alt="" />
          <div class="etext">
            <span>
              <span class="act" :class="tone(c.action)">{{ action(c.action) }}</span>
              {{ ' ' }}
              <RouterLink :to="`/server/${guild.id}/members/${c.target.id}?tab=punishments`" class="inlinewho" @click.stop>{{ c.target.name }}</RouterLink>
              {{ ' ' }}
              <span class="by">by <RouterLink :to="`/server/${guild.id}/members/${c.moderator.id}?tab=mod`" class="inlinewho muted" @click.stop>{{ c.moderator.name }}</RouterLink></span>
            </span>
            <span v-if="c.reason && revealed[c.id]" class="why reason" @click.stop>{{ c.reason }}</span>
          </div>
          <span class="when">#{{ c.id }} · {{ ago(c.at) }}<Icon v-if="c.reason" name="chevron" class="rchev" /></span>
        </div>
        <p v-if="!log.moderation.recent.length" class="none">{{ only ? `No ${action(only)} cases.` : 'No moderation through bloob yet.' }}</p>
      </div>
      <div v-else class="sk sk-box" style="height: 260px" />
    </section>

    <section class="box logbox">
      <div class="lhead">
        <span class="tile"><Icon name="logs" /></span>
        <div>
          <h2>Command log</h2>
          <p v-if="log" class="m">{{ log.commands.total.toLocaleString('en') }} commands by {{ log.commands.people.toLocaleString('en') }} {{ log.commands.people === 1 ? 'person' : 'people' }} in the last {{ log.days }} days.</p>
          <p v-else class="m">Which commands people used.</p>
        </div>
      </div>
      <div v-if="log" class="cmdsplit">
        <template v-if="log.commands.top.length || log.commands.recent.length">
          <div v-if="log.commands.top.length" class="cmdpane">
            <span class="cmdlabel">Top commands</span>
            <div class="lbody topcmd">
              <div v-for="t in log.commands.top" :key="t.command" class="cbar">
                <i :style="{ width: `${(t.count / log.commands.top[0].count) * 100}%` }" />
                <span>/{{ t.command }}</span><b>{{ t.count.toLocaleString('en') }}</b>
              </div>
            </div>
          </div>
          <div v-if="log.commands.recent.length" class="cmdpane">
            <span class="cmdlabel">Recent uses</span>
            <div class="lbody">
              <div v-for="(r, i) in log.commands.recent" :key="i" class="entry">
                <img :src="avatar(r.user)" alt="" />
                <div class="etext">
                  <span><RouterLink :to="`/server/${guild.id}/members/${r.user.id}?tab=commands`" class="inlinewho">{{ r.user.name }}</RouterLink> used <code>/{{ r.command }}</code></span>
                  <span v-if="r.channel" class="why">#{{ r.channel }}</span>
                </div>
                <span class="when">{{ ago(r.at) }}</span>
              </div>
            </div>
          </div>
        </template>
        <p v-else class="none">No commands yet.</p>
      </div>
      <div v-else class="sk sk-box" style="height: 260px" />
    </section>
  </div>
</template>
