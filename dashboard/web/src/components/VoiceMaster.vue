<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { keep, peek } from '../cache.ts'
import { toast } from '../toast.ts'
import Icon from './Icon.vue'
import Modal from './Modal.vue'
import Pick from './Pick.vue'
import Select, { type SelectOption } from './Select.vue'
import Tabs from './Tabs.vue'

// the bot's /voicemaster menu, setup, reset, panel, moderator and leaderboard (commands/server/voicemaster.py).
// The commands people use on their own voice channel (lock, hide, limit, rename, transfer ...) stay in Discord.
type User = { id: string; name: string; avatar: string | null }
type Named = { id: string; name: string }
type Role = { id: string; name: string; color: number; managed: boolean }
type Data = {
  enabled: boolean
  joinToCreate: Named | null
  interface: Named | null
  joinRole: string | null
  lockRole: string | null
  name: string
  defaultName: string
  region: string
  regions: { key: string; label: string }[]
  bitrate: number
  maxBitrate: number
  sendInterface: boolean
  moderators: string[]
  roles: Role[]
  textChannels: Named[]
}

const props = defineProps<{ guild: { id: string; name: string } }>()
const url = computed(() => `/api/guilds/${props.guild.id}/voicemaster`)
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

const busy = ref(false)
async function send(body: Record<string, unknown>, saved: string): Promise<Record<string, unknown> | null> {
  busy.value = true
  const res = await fetch(url.value, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }).catch(() => null)
  busy.value = false
  const out = res ? await res.json().catch(() => ({})) : {}
  if (res?.ok) toast.success('Saved', saved)
  else toast.error("Couldn't save", res && out.error && !['offline', 'not_found', 'bad_request'].includes(out.error) ? out.error : "bloob isn't answering. Try again in a moment.")
  await load()
  return res?.ok ? out : null
}
const save = (values: Record<string, unknown>, saved: string) => send({ action: 'settings', ...values }, saved)

const TABS = [
  { key: 'settings' as const, label: 'Settings' },
  { key: 'leaderboard' as const, label: 'Leaderboard' }
]
const tab = ref<(typeof TABS)[number]['key']>('settings')

// ---- the menu's rows ----
const joinRole = ref('')
const lockRole = ref('')
const region = ref('auto')
const name = ref('')
const bitrate = ref('')
const interfaceTo = ref('')
watch(
  data,
  (d) => {
    if (!d) return
    joinRole.value = d.joinRole ?? ''
    lockRole.value = d.lockRole ?? ''
    region.value = d.region
    name.value = d.name
    bitrate.value = String(d.bitrate)
    interfaceTo.value = d.interface?.id ?? ''
  },
  { immediate: true }
)
const roleName = (id: string) => data.value?.roles.find((r) => r.id === id)?.name ?? 'that role'
watch(joinRole, (v) => v !== (data.value?.joinRole ?? '') && save({ joinRole: v || null }, v ? `Members get @${roleName(v)} while they're in a VoiceMaster channel.` : 'Nobody gets a role in VoiceMaster channels now.'))
watch(lockRole, (v) => v !== (data.value?.lockRole ?? '') && save({ lockRole: v || null }, `Locking or hiding a channel shuts out ${v ? `@${roleName(v)}` : '@everyone'} now.`))
watch(region, (v) => {
  if (!data.value || v === data.value.region) return
  save({ region: v }, `New channels are hosted in ${data.value.regions.find((r) => r.key === v)?.label ?? v}.`)
})
function saveName() {
  if (!data.value || name.value.trim() === data.value.name) return
  save({ name: name.value.trim() }, `New channels are called ${name.value.trim() || data.value.defaultName}.`)
}
function saveBitrate() {
  const d = data.value
  const n = Number(bitrate.value)
  if (!d || n === d.bitrate) return
  if (!Number.isInteger(n) || n < 8 || n > d.maxBitrate) {
    bitrate.value = String(d.bitrate)
    toast.error("Couldn't save", `Bitrate has to be a number from 8 to ${d.maxBitrate}.`)
    return
  }
  save({ bitrate: n }, `New channels start at ${n}kbps.`)
}
const NONE: SelectOption = { key: '', label: 'Not set' }
const giveable = computed(() => (data.value?.roles ?? []).filter((r) => !r.managed).map((r) => ({ key: r.id, label: `@${r.name}` })))
const joinOptions = computed<SelectOption[]>(() => [NONE, ...giveable.value])
const lockOptions = computed<SelectOption[]>(() => [{ key: '', label: '@everyone' }, ...giveable.value])
const regionOptions = computed<SelectOption[]>(() => data.value?.regions ?? [])
const interfaceOptions = computed<SelectOption[]>(() => [
  ...(data.value?.interface ? [] : [{ key: '', label: 'Pick a channel' }]),
  ...(data.value?.textChannels ?? []).map((c) => ({ key: c.id, label: `#${c.name}` }))
])

// ---- setup, reset and the interface ----
async function setup() {
  await send({ action: 'setup' }, 'bloob made the Voice Master category with Join to Create and the interface. Move or rename them as you like.')
}
const resetting = ref(false)
async function reset() {
  if (await send({ action: 'reset' }, 'VoiceMaster was reset.')) resetting.value = false
}
async function resend() {
  const to = data.value?.textChannels.find((c) => c.id === interfaceTo.value)
  await send({ action: 'resend', channel: interfaceTo.value || null }, `The interface was resent to #${to?.name ?? data.value?.interface?.name}.`)
}

// ---- moderator roles ----
const addingMod = ref(false)
const modRole = ref('')
const modOptions = computed(() => giveable.value.filter((o) => !data.value!.moderators.includes(o.key)))
async function addMod() {
  if (await send({ action: 'moderator', role: modRole.value, on: true }, `@${roleName(modRole.value)} can join, see and move people in every VoiceMaster channel.`)) {
    addingMod.value = false
    modRole.value = ''
  }
}
const removeMod = (id: string) => send({ action: 'moderator', role: id, on: false }, `@${roleName(id)} isn't a VoiceMaster moderator anymore.`)

// ---- leaderboard ----
const board = ref<{ user: User; seconds: number }[] | null>(null)
watch(tab, async (t) => {
  if (t !== 'leaderboard') return
  const res = await fetch(`${url.value}/leaderboard`).catch(() => null)
  if (res?.ok) board.value = ((await res.json()) as { rows: { user: User; seconds: number }[] }).rows
  else toast.error("Couldn't load the leaderboard", "bloob isn't answering. Try again in a moment.")
})
// like the bot: 1d 2h 3m, 2h 3m or 3m
function spent(s: number) {
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60)
  return d ? `${d}d ${h}h ${m}m` : h ? `${h}h ${m}m` : `${m}m`
}
const avatar = (u: User) =>
  u.avatar ? `https://cdn.discordapp.com/avatars/${u.id}/${u.avatar}.webp?size=64` : `https://cdn.discordapp.com/embed/avatars/${Number((BigInt(u.id) >> 22n) % 6n)}.png`
const hex = (n: number) => (n ? `#${n.toString(16).padStart(6, '0')}` : 'var(--muted)')
</script>

<template>
  <section class="intro">
    <div class="head">
      <div>
        <h1>VoiceMaster</h1>
        <p class="m">Join to Create voice channels and their defaults.</p>
      </div>
      <Tabs v-model="tab" :options="TABS" />
    </div>
    <hr />
  </section>

  <p v-if="failed" class="err">bloob isn't answering right now. Refresh to try again.</p>
  <template v-else-if="data && tab === 'settings'">
    <div v-if="!data.enabled" class="box empty">
      <span class="eicon"><Icon name="mic" /></span>
      <strong>VoiceMaster isn't set up</strong>
      <p class="m">bloob makes a Voice Master category with a Join to Create channel and an interface channel.</p>
      <button type="button" class="pill light sm" style="margin-top: 10px" :disabled="busy" @click="setup">Set up</button>
    </div>
    <div v-else class="box rows">
      <div class="row">
        <span>Join to Create</span>
        <span class="m">{{ data.joinToCreate ? `#${data.joinToCreate.name}` : 'Deleted channel' }}</span>
      </div>
      <div class="row">
        <span>Interface</span>
        <span class="rowend">
          <Select v-model="interfaceTo" :options="interfaceOptions" label="Interface channel" />
          <button type="button" class="pill sm" :disabled="busy || !interfaceTo" @click="resend">Resend</button>
        </span>
      </div>
      <div class="row">
        <span>Reset</span>
        <button type="button" class="pill sm dangerpill" :disabled="busy" @click="resetting = true">Reset</button>
      </div>
    </div>

    <div class="box rows">
      <div class="row">
        <span>Join role</span>
        <Select v-model="joinRole" :options="joinOptions" label="Join role" />
      </div>
      <div class="row">
        <span>Lock role</span>
        <Select v-model="lockRole" :options="lockOptions" label="Lock role" />
      </div>
    </div>
    <div class="box rows">
      <div class="row">
        <span>Name</span>
        <input v-model="name" class="field vmname" maxlength="100" :placeholder="data.defaultName" aria-label="Channel name" @blur="saveName" @keydown.enter="($event.target as HTMLInputElement).blur()" />
      </div>
      <div class="row">
        <span>Region</span>
        <Select v-model="region" :options="regionOptions" label="Region" />
      </div>
      <div class="row">
        <span>Bitrate</span>
        <label class="vmunit">
          <input v-model="bitrate" class="field vmbitrate" inputmode="numeric" maxlength="3" aria-label="Bitrate in kbps" @blur="saveBitrate" @keydown.enter="($event.target as HTMLInputElement).blur()" />
          kbps
        </label>
      </div>
      <div class="row">
        <span>Interface panel</span>
        <button
          type="button"
          role="switch"
          class="switch"
          :aria-checked="data.sendInterface"
          aria-label="Interface panel in new channels"
          @click="save({ sendInterface: !data.sendInterface }, data.sendInterface ? 'New channels don\'t get the interface in their chat now.' : 'New channels get the interface in their chat.')"
        />
      </div>
    </div>

    <p class="m slead">Moderator roles can join, see and move people in every VoiceMaster channel.</p>
    <div class="shead spread">
      <h2>Moderators <span class="hcount">{{ data.moderators.length }}</span></h2>
      <button type="button" class="pill light" @click="addingMod = true"><Icon name="plus" />Add role</button>
    </div>
    <div v-if="!data.moderators.length" class="box empty">
      <span class="eicon"><Icon name="shielduser" /></span>
      <strong>No moderator roles</strong>
      <p class="m">Only channel owners and admins manage VoiceMaster channels.</p>
    </div>
    <div v-else class="box rows">
      <div v-for="id in data.moderators" :key="id" class="row">
        <span class="ignname"><i class="roledot" :style="{ background: hex(data.roles.find((r) => r.id === id)?.color ?? 0) }" />@{{ roleName(id) }}</span>
        <button type="button" class="iconbtn" :aria-label="`Remove @${roleName(id)}`" :disabled="busy" @click="removeMod(id)"><Icon name="close" /></button>
      </div>
    </div>
  </template>
  <template v-else-if="data && tab === 'leaderboard'">
    <div v-if="!board" class="box sk sk-box" style="height: 320px" />
    <div v-else-if="!board.length" class="box empty">
      <span class="eicon"><Icon name="mic" /></span>
      <strong>No one has spent time in voice yet</strong>
    </div>
    <div v-else class="box rows">
      <div v-for="(r, i) in board" :key="r.user.id" class="row">
        <span class="ignname">
          <span class="lbrank">{{ i + 1 }}</span>
          <RouterLink :to="`/server/${guild.id}/members/${r.user.id}`" class="userlink"><img :src="avatar(r.user)" alt="" />{{ r.user.name }}</RouterLink>
        </span>
        <span class="m">{{ spent(r.seconds) }}</span>
      </div>
    </div>
  </template>
  <template v-else>
    <div class="box sk sk-box" style="height: 160px" />
    <div class="box sk sk-box" style="height: 240px; margin-top: 18px" />
  </template>

  <Modal v-if="resetting" title="Reset VoiceMaster" sub="bloob deletes the Voice Master category and every channel in it, and forgets the moderator roles." action="Reset" danger :busy="busy" @close="resetting = false" @submit="reset" />
  <Modal v-if="addingMod && data" title="Add a moderator role" sub="People with this role can join, see and move members in every VoiceMaster channel." action="Add role" :busy="busy" :disabled="!modRole" @close="addingMod = false" @submit="addMod">
    <label class="flabel">Role</label>
    <Pick v-model="modRole" :options="modOptions" placeholder="Pick a role" search="Search roles" label="Role" />
  </Modal>
</template>
