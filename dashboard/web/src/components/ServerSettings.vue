<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { keep } from '../cache.ts'
import { toast } from '../toast.ts'
import Icon from './Icon.vue'
import Select, { type SelectOption } from './Select.vue'
import Tabs from './Tabs.vue'

type User = { id: string; name: string; avatar: string | null }
type Role = { id: string; name: string; color: number }
type Visibility = 'everyone' | 'member' | 'moderator' | 'owner'
export type ManagedGuild = {
  id: string
  name: string
  isOwner: boolean
  admin: boolean
  activityVisibility: Visibility
  appealsEnabled: boolean
  roles: Role[]
  owner: User
  fakeOwner: User | null
  jailRole: Role | null
  muteRole: Role | null
  boosterBaseRole: Role | null
}

const props = defineProps<{ guild: ManagedGuild }>()
const g = computed(() => props.guild)

const avatar = (u: User) =>
  u.avatar ? `https://cdn.discordapp.com/avatars/${u.id}/${u.avatar}.webp?size=64` : `https://cdn.discordapp.com/embed/avatars/${Number((BigInt(u.id) >> 22n) % 6n)}.png`
const roleColor = (r: Role) => (r.color ? `#${r.color.toString(16).padStart(6, '0')}` : 'var(--muted)')

const WHY: Record<string, string> = {
  owner_only: 'Only the server owner can change this.',
  admin_only: 'You need Administrator to change this.',
  role_too_high: "That role is above bloob's highest role.",
  self: "You can't make yourself the fake owner.",
  not_member: 'They have to be in the server, and not a bot.',
  missing_permissions: 'bloob needs Manage Roles and Manage Channels.'
}

async function save(patch: Record<string, unknown>): Promise<{ fakeOwner?: User | null } | null> {
  const res = await fetch(`/api/guilds/${g.value.id}/settings`, {
    method: 'PUT',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(patch)
  }).catch(() => null)
  const body = res ? await res.json().catch(() => null) : null
  if (res?.ok) return body ?? {}
  toast.error("Couldn't save", WHY[body?.error] ?? 'Discord or the dashboard had a problem. Try again.')
  return null
}
const remember = () => keep(`/api/guilds/${g.value.id}`, props.guild)

// who can open the Activity page; saved as soon as it's picked
const VISIBILITY = [
  { key: 'everyone' as const, label: 'Everyone' },
  { key: 'member' as const, label: '7+ day members' },
  { key: 'moderator' as const, label: 'Moderators' },
  { key: 'owner' as const, label: 'Owner' }
]
const WHO: Record<Visibility, string> = { everyone: 'everyone', member: 'members who joined 7+ days ago', moderator: 'moderators', owner: 'the owner' }
const visibility = ref<Visibility>(props.guild.activityVisibility)
watch(visibility, async (v) => {
  if (v === g.value.activityVisibility) return
  if (await save({ activityVisibility: v })) {
    g.value.activityVisibility = v
    remember()
    toast.success('Saved', v === 'everyone' ? 'Everyone in the server can see its activity.' : `Only ${WHO[v]} can see its activity now.`)
  } else visibility.value = g.value.activityVisibility
})

// jail, mute and booster base roles (Administrator, like /setup, /setupmute and /baserole); saved when picked
type RoleField = 'jailRole' | 'muteRole' | 'boosterBaseRole'
const ROLE_SAVED: Record<RoleField, (r: Role | null) => string> = {
  jailRole: (r) => (r ? `Jailed members get ${r.name}.` : 'The jail role was cleared.'),
  muteRole: (r) => (r ? `Muted members get ${r.name}.` : 'The mute role was cleared.'),
  boosterBaseRole: (r) => (r ? `Booster roles go under ${r.name}.` : 'The booster base role was removed.')
}
const picks = ref<Record<RoleField, string>>({
  jailRole: props.guild.jailRole?.id ?? '',
  muteRole: props.guild.muteRole?.id ?? '',
  boosterBaseRole: props.guild.boosterBaseRole?.id ?? ''
})
const roleOptions = (field: RoleField) =>
  computed<SelectOption<string>[]>(() => [
    ...(field === 'boosterBaseRole' || !g.value[field] ? [{ key: '', label: 'Not set' }] : []),
    ...g.value.roles.map((r) => ({ key: r.id, label: r.name }))
  ])
const options = { jailRole: roleOptions('jailRole'), muteRole: roleOptions('muteRole'), boosterBaseRole: roleOptions('boosterBaseRole') }
for (const field of Object.keys(ROLE_SAVED) as RoleField[]) {
  watch(
    () => picks.value[field],
    async (v) => {
      if (v === (g.value[field]?.id ?? '')) return
      if (await save({ [field]: v || null })) {
        g.value[field] = g.value.roles.find((r) => r.id === v) ?? null
        remember()
        toast.success('Saved', ROLE_SAVED[field](g.value[field]))
      } else picks.value[field] = g.value[field]?.id ?? ''
    }
  )
}

// fake owner (the real owner only, like /fakeowner): click the name for the member list, x removes it
const picking = ref(false)
const search = ref('')
const found = ref<User[]>([])
const picker = ref<HTMLElement>()
let timer = 0
async function findMembers() {
  const q = search.value.trim()
  const res = await fetch(`/api/guilds/${g.value.id}/members${q ? `?q=${encodeURIComponent(q)}` : ''}`).catch(() => null)
  const body = res?.ok ? ((await res.json()) as { members: { user: User; inServer: boolean }[] }) : null
  found.value = (body?.members ?? []).filter((m) => m.inServer && m.user.id !== g.value.owner.id).slice(0, 8).map((m) => m.user)
}
watch(search, () => {
  clearTimeout(timer)
  timer = window.setTimeout(findMembers, 250)
})
function openPicker() {
  picking.value = !picking.value
  if (picking.value) {
    search.value = ''
    findMembers()
  }
}
function onDown(e: PointerEvent) {
  if (picking.value && !picker.value?.contains(e.target as Node)) picking.value = false
}
onMounted(() => window.addEventListener('pointerdown', onDown))
onBeforeUnmount(() => window.removeEventListener('pointerdown', onDown))
async function setFakeOwner(u: User | null) {
  picking.value = false
  const body = await save({ fakeOwner: u?.id ?? null })
  if (!body) return
  g.value.fakeOwner = body.fakeOwner ?? null
  remember()
  toast.success('Saved', u ? `${u.name} is the fake owner now.` : 'The fake owner was removed.')
}

// with no jail or mute role yet, Set up runs the bot's /setup or /setupmute
const settingUp = ref<'jail' | 'mute' | null>(null)
async function setup(kind: 'jail' | 'mute') {
  settingUp.value = kind
  toast.info(kind === 'jail' ? 'Setting up jail' : 'Setting up mute roles', 'bloob is updating every channel. This can take a minute.')
  const res = await fetch(`/api/guilds/${g.value.id}/setup/${kind}`, { method: 'POST' }).catch(() => null)
  const body = res ? await res.json().catch(() => null) : null
  settingUp.value = null
  if (!res?.ok) return toast.error("Couldn't finish the setup", WHY[body?.error] ?? 'Try again.')
  const gr = await fetch(`/api/guilds/${g.value.id}`).then((r) => (r.ok ? r.json() : null)).catch(() => null)
  if (gr) {
    g.value.jailRole = gr.jailRole
    g.value.muteRole = gr.muteRole
    g.value.roles = gr.roles
    picks.value.jailRole = gr.jailRole?.id ?? ''
    picks.value.muteRole = gr.muteRole?.id ?? ''
    remember()
  }
  toast.success('Set up', body?.skipped ? `Done. ${body.skipped} channels bloob can't edit were skipped.` : 'Done. Every channel was updated.')
}
</script>

<template>
  <section class="intro">
    <div class="head">
      <div>
        <h1>Server</h1>
        <p class="m">Owners, moderation roles, booster roles and who can see activity.</p>
      </div>
    </div>
    <hr />
  </section>

  <div class="box rows">
    <div class="row">
      <span>Owner</span>
      <span class="chip"><img :src="avatar(guild.owner)" alt="" />{{ guild.owner.name }}</span>
    </div>
    <div v-if="guild.isOwner" class="row">
      <span>Fake owner</span>
      <div ref="picker" class="ownerpick">
        <span class="ownerchip">
          <button type="button" class="ownername" :aria-expanded="picking" @click="openPicker">
            <template v-if="guild.fakeOwner"><img :src="avatar(guild.fakeOwner)" alt="" />{{ guild.fakeOwner.name }}</template>
            <span v-else class="unset">Not set</span>
            <Icon name="chevron" class="ochev" />
          </button>
          <button v-if="guild.fakeOwner" type="button" class="ownerx" aria-label="Remove the fake owner" @click="setFakeOwner(null)">×</button>
        </span>
        <Transition name="amenu">
          <div v-if="picking" class="ownermenu">
            <input v-model="search" class="field" placeholder="Search members" aria-label="Search members" autofocus />
            <div class="picklist">
              <button v-for="u in found" :key="u.id" type="button" class="pickrow" :class="{ on: u.id === guild.fakeOwner?.id }" @click="setFakeOwner(u)">
                <img :src="avatar(u)" alt="" />{{ u.name }}
              </button>
              <p v-if="!found.length" class="m pnone">No members found.</p>
            </div>
          </div>
        </Transition>
      </div>
    </div>
  </div>

  <div class="box rows">
    <div v-for="[field, label, kind] in ([['jailRole', 'Jail role', 'jail'], ['muteRole', 'Mute role', 'mute'], ['boosterBaseRole', 'Booster base role', null]] as const)" :key="field" class="row">
      <span>{{ label }}</span>
      <span v-if="guild.admin" class="rowend">
        <button v-if="kind && !guild[field]" type="button" class="pill sm" :disabled="!!settingUp" @click="setup(kind)">{{ settingUp === kind ? 'Setting up…' : 'Set up' }}</button>
        <Select v-model="picks[field]" :options="options[field].value" :label="label" />
      </span>
      <span v-else-if="guild[field]" class="chip"><i :style="{ background: roleColor(guild[field]!) }" />{{ guild[field]!.name }}</span>
      <span v-else class="unset">Not set</span>
    </div>
  </div>

  <div class="box rows">
    <div class="row stack">
      <span>Who can see server activity</span>
      <Tabs v-model="visibility" :options="VISIBILITY" />
    </div>
  </div>
</template>
