<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { keep, peek } from '../cache.ts'
import { toast } from '../toast.ts'
import Select, { type SelectOption } from './Select.vue'
import Tabs from './Tabs.vue'

type Voice = { id: string; name: string }
type Access = 'everyone' | 'member' | 'moderator' | 'owner'
type Settings = {
  djRole: string | null
  volume: number
  maxVolume: number
  autoplay: boolean
  maxBitrate: boolean
  everyoneControls: boolean
  stay: Voice | null
  playerAccess: Access
  roles: { id: string; name: string; color: number }[]
  voiceChannels: Voice[]
}

const props = defineProps<{ guild: { id: string; name: string } }>()
const url = computed(() => `/api/guilds/${props.guild.id}/music/settings`)
const data = ref<Settings | null>(peek<Settings>(url.value))
const failed = ref(false)

async function load() {
  const res = await fetch(url.value).catch(() => null)
  if (res?.ok) {
    data.value = keep(url.value, (await res.json()) as Settings)
    failed.value = false
  } else failed.value = !data.value
}
load()

// every change goes to the bot, which saves it and applies it to the player at once
async function send(body: Record<string, unknown>, saved: string) {
  const res = await fetch(`/api/guilds/${props.guild.id}/music`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }).catch(() => null)
  const out = res ? await res.json().catch(() => ({})) : {}
  if (res?.ok) toast.success('Saved', saved)
  else toast.error("Couldn't save", out.error && !['offline', 'not_found'].includes(out.error) ? `${out.error}.` : "bloob isn't answering. Try again in a moment.")
  await load()
  return !!res?.ok
}
const save = (values: Partial<Record<'djRole' | 'volume' | 'autoplay' | 'maxBitrate' | 'everyoneControls' | 'playerAccess', unknown>>, saved: string) => send({ action: 'settings', ...values }, saved)

// who can open the Player (managers always can)
const ACCESS = [
  { key: 'everyone' as const, label: 'Everyone' },
  { key: 'member' as const, label: '7+ day members' },
  { key: 'moderator' as const, label: 'Moderators' },
  { key: 'owner' as const, label: 'Owner' }
]
const WHO: Record<Access, string> = { everyone: 'Everyone', member: 'Members who joined 7+ days ago', moderator: 'Moderators', owner: 'Only the owner' }
const access = ref<Access>('everyone')
const stay = ref('')
const dj = ref('')
const volume = ref(100)
watch(
  data,
  (d) => {
    if (!d) return
    access.value = d.playerAccess
    stay.value = d.stay?.id ?? ''
    dj.value = d.djRole ?? ''
    volume.value = d.volume
  },
  { immediate: true }
)
watch(access, (v) => v !== data.value?.playerAccess && save({ playerAccess: v }, `${WHO[v]} can use the player now.`))
watch(dj, (v) => {
  if (v === (data.value?.djRole ?? '')) return
  const role = data.value?.roles.find((r) => r.id === v)
  save({ djRole: v || null }, role ? `Only ${role.name} can skip, change the volume or edit the queue.` : 'Anyone can control the music now.')
})
watch(stay, (v) => {
  if (v === (data.value?.stay?.id ?? '')) return
  const channel = data.value?.voiceChannels.find((c) => c.id === v)
  send({ action: 'stay', on: !!v, channel: v || null }, channel ? `bloob stays in #${channel.name} now, even alone and after restarts.` : '24/7 is off.')
})

const stayOptions = computed<SelectOption<string>[]>(() => [{ key: '', label: 'Off' }, ...(data.value?.voiceChannels ?? []).map((c) => ({ key: c.id, label: `#${c.name}` }))])
const roleOptions = computed<SelectOption<string>[]>(() => [{ key: '', label: 'Anyone' }, ...(data.value?.roles ?? []).map((r) => ({ key: r.id, label: r.name }))])
</script>

<template>
  <section class="intro">
    <div class="head">
      <div>
        <h1>Music</h1>
        <p class="m">Who can use the player, 24/7, autoplay, the DJ role, volume and bitrate.</p>
      </div>
    </div>
    <hr />
  </section>
  <div class="mu">
    <p v-if="failed" class="err">bloob isn't answering right now. Refresh to try again.</p>
    <template v-else-if="data">
      <div class="box rows">
        <div class="row stack">
          <span>Who can use the player</span>
          <Tabs v-model="access" :options="ACCESS" />
        </div>
      </div>
      <div class="box rows">
        <div class="row">
          <span>24/7</span>
          <Select v-model="stay" :options="stayOptions" label="24/7 channel" />
        </div>
        <div class="row">
          <span>Autoplay</span>
          <button type="button" class="switch" role="switch" :aria-checked="data.autoplay" aria-label="Autoplay" @click="save({ autoplay: !data.autoplay }, data.autoplay ? 'Autoplay is off.' : 'Similar songs play when the queue runs out.')" />
        </div>
        <div class="row">
          <span>DJ role</span>
          <Select v-model="dj" :options="roleOptions" label="DJ role" />
        </div>
        <div class="row">
          <span>Everyone controls</span>
          <button type="button" class="switch" role="switch" :aria-checked="data.everyoneControls" aria-label="Everyone controls" @click="save({ everyoneControls: !data.everyoneControls }, data.everyoneControls ? 'The DJ role decides who controls the music.' : 'Anyone in the voice channel can use every button.')" />
        </div>
        <div class="row">
          <span>Volume</span>
          <span class="rowend muvolume settingsvol">
            <input
              v-model.number="volume"
              type="range"
              min="0"
              :max="data.maxVolume"
              step="5"
              :style="{ '--p': `${(volume / data.maxVolume) * 100}%` }"
              aria-label="Volume"
              @change="save({ volume }, `The volume is ${volume}% now.`)"
            />
            <span>{{ volume }}%</span>
          </span>
        </div>
        <div class="row">
          <span>Max bitrate</span>
          <button type="button" class="switch" role="switch" :aria-checked="data.maxBitrate" aria-label="Max bitrate" @click="save({ maxBitrate: !data.maxBitrate }, data.maxBitrate ? 'bloob leaves the bitrate as it is.' : 'bloob raises its voice channel to the highest bitrate.')" />
        </div>
      </div>
    </template>
    <template v-else>
      <div class="box sk sk-box" style="height: 80px" />
      <div class="box sk sk-box" style="height: 270px" />
    </template>
  </div>
</template>
