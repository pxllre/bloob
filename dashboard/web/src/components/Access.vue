<script setup lang="ts">
import { computed, ref } from 'vue'
import { keep, peek } from '../cache.ts'
import { toast } from '../toast.ts'
import Icon from './Icon.vue'
import Modal from './Modal.vue'
import Pick, { type PickOption } from './Pick.vue'
import Tabs from './Tabs.vue'

// the bot's /access commands on one page: fake permissions, restrictions, disabled commands and disabled modules.
// Laid out like greed's Command access page: a list per tab and a pop-up form to add or change a row.
type Role = { id: string; name: string; color: number; managed: boolean }
type Scope = { name: string; everywhere: boolean; channels: string[]; roles: string[] }
type Data = {
  canFake: boolean
  canRules: boolean
  fake: { role: string; perms: string[] }[]
  restricted: { command: string; roles: string[] }[]
  commands: Scope[]
  modules: Scope[]
  roles: Role[]
  channels: { id: string; name: string }[]
  catalog: { commands: { name: string; description: string }[]; roots: { key: string; name: string }[]; modules: { name: string; count: number }[] } | null
}

const props = defineProps<{ guild: { id: string; name: string } }>()
const url = computed(() => `/api/guilds/${props.guild.id}/access`)

// FakePermission in commands/security/fakepermissions.py
const PERMS: Record<string, string> = {
  administrator: 'Administrator',
  manage_guild: 'Manage Server',
  manage_channels: 'Manage Channels',
  manage_messages: 'Manage Messages',
  manage_expressions: 'Manage Expressions',
  moderate_members: 'Timeout Members',
  manage_nicknames: 'Manage Nicknames',
  manage_roles: 'Manage Roles',
  ban_members: 'Ban Members',
  kick_members: 'Kick Members'
}
const PERM_OPTIONS: PickOption[] = Object.entries(PERMS).map(([key, label]) => ({ key, label }))

const TABS = [
  { key: 'fake' as const, label: 'Fake permissions' },
  { key: 'restrict' as const, label: 'Restrictions' },
  { key: 'command' as const, label: 'Disabled commands' },
  { key: 'module' as const, label: 'Disabled modules' }
]
const tab = ref<(typeof TABS)[number]['key']>('fake')

const data = ref<Data | null>(peek<Data>(url.value))
async function load() {
  const res = await fetch(url.value).catch(() => null)
  if (res?.ok) data.value = keep(url.value, await res.json())
  else if (!data.value) toast.error("Couldn't load Access", 'Discord or the dashboard had a problem. Try again.')
}
load()
const remember = () => data.value && keep(url.value, data.value)

const WHY: Record<string, string> = {
  owner_only: 'Only the server owner can change fake permissions.',
  admin_only: 'You need Administrator for that.',
  no_command: "bloob doesn't have that command.",
  no_module: "bloob doesn't have that module.",
  no_bot: "bloob didn't answer, so the command list couldn't be checked. Try again in a minute."
}
async function save(patch: Record<string, unknown>) {
  const res = await fetch(url.value, { method: 'PUT', headers: { 'content-type': 'application/json' }, body: JSON.stringify(patch) }).catch(() => null)
  if (res?.ok) return true
  const body = res ? await res.json().catch(() => null) : null
  toast.error("Couldn't save", WHY[body?.error] ?? 'Discord or the dashboard had a problem. Try again.')
  return false
}

const hex = (c: number) => (c ? `#${c.toString(16).padStart(6, '0')}` : '#99aab5')
const role = (id: string) => data.value?.roles.find((r) => r.id === id) ?? { id, name: 'deleted-role', color: 0, managed: false }
const channel = (id: string) => data.value?.channels.find((c) => c.id === id)?.name ?? 'deleted-channel'
const rootName = (key: string) => data.value?.catalog?.roots.find((r) => r.key === key)?.name ?? key
const roleOptions = computed<PickOption[]>(() => (data.value?.roles ?? []).filter((r) => !r.managed).map((r) => ({ key: r.id, label: r.name, color: hex(r.color) })))
const channelOptions = computed<PickOption[]>(() => (data.value?.channels ?? []).map((c) => ({ key: c.id, label: `#${c.name}` })))
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`
const busy = ref(false)

// Fake permissions: /access fakepermissions add / remove
const granting = ref<{ role: string; perms: string[]; editing: boolean } | null>(null)
const fakeRoleOptions = computed(() => roleOptions.value.filter((o) => granting.value?.editing || !data.value?.fake.some((f) => f.role === o.key)))
function openGrant(row?: { role: string; perms: string[] }) {
  granting.value = row ? { role: row.role, perms: [...row.perms], editing: true } : { role: '', perms: [], editing: false }
}
async function setFake(roleId: string, perms: string[]) {
  if (!(await save({ fake: { role: roleId, perms } }))) return false
  const d = data.value!
  d.fake = perms.length ? (d.fake.some((f) => f.role === roleId) ? d.fake.map((f) => (f.role === roleId ? { role: roleId, perms } : f)) : [...d.fake, { role: roleId, perms }]) : d.fake.filter((f) => f.role !== roleId)
  remember()
  toast.success('Saved', perms.length ? `${role(roleId).name} has ${plural(perms.length, 'fake permission')} now.` : `${role(roleId).name} has no fake permissions anymore.`)
  return true
}
async function grant() {
  const g = granting.value!
  busy.value = true
  const ok = await setFake(g.role, g.perms)
  busy.value = false
  if (ok) granting.value = null
}

// Restrictions: /access restrict add / remove
const restricting = ref<{ command: string; roles: string[]; editing: boolean } | null>(null)
const rootOptions = computed<PickOption[]>(() =>
  (data.value?.catalog?.roots ?? []).filter((r) => restricting.value?.editing || !data.value?.restricted.some((x) => x.command === r.key)).map((r) => ({ key: r.key, label: `/${r.name}` }))
)
function openRestrict(row?: { command: string; roles: string[] }) {
  restricting.value = row ? { command: row.command, roles: [...row.roles], editing: true } : { command: '', roles: [], editing: false }
}
async function setRestrict(command: string, roles: string[]) {
  if (!(await save({ restrict: { command, roles } }))) return false
  const d = data.value!
  d.restricted = roles.length
    ? d.restricted.some((r) => r.command === command)
      ? d.restricted.map((r) => (r.command === command ? { command, roles } : r))
      : [...d.restricted, { command, roles }]
    : d.restricted.filter((r) => r.command !== command)
  remember()
  toast.success('Saved', roles.length ? `Only ${plural(roles.length, 'role')} can run /${rootName(command)} now.` : `Anyone can run /${rootName(command)} again.`)
  return true
}
async function restrict() {
  const r = restricting.value!
  busy.value = true
  const ok = await setRestrict(r.command, r.roles)
  busy.value = false
  if (ok) restricting.value = null
}

// Disabled commands and modules: /access command disable / enable and /access module disable / enable
type Kind = 'command' | 'module'
const disabling = ref<{ kind: Kind; name: string; everywhere: boolean; channels: string[]; roles: string[]; editing: boolean } | null>(null)
const nameOptions = computed<PickOption[]>(() => {
  const d = disabling.value
  if (!d || !data.value?.catalog) return []
  const taken = new Set(data.value[d.kind === 'command' ? 'commands' : 'modules'].map((s) => s.name))
  return d.kind === 'command'
    ? data.value.catalog.commands.filter((c) => d.editing || !taken.has(c.name)).map((c) => ({ key: c.name, label: `/${c.name}` }))
    : data.value.catalog.modules.filter((m) => d.editing || !taken.has(m.name)).map((m) => ({ key: m.name, label: m.name, meta: plural(m.count, 'command') }))
})
function openDisable(kind: Kind, row?: Scope) {
  disabling.value = row ? { kind, ...row, channels: [...row.channels], roles: [...row.roles], editing: true } : { kind, name: '', everywhere: true, channels: [], roles: [], editing: false }
}
const label = (kind: Kind, name: string) => (kind === 'command' ? `/${name}` : `The ${name} module`)
async function setDisabled(kind: Kind, s: Scope) {
  const scope = s.everywhere ? { ...s, channels: [], roles: [] } : s
  if (!(await save({ disable: { kind, ...scope } }))) return false
  const key = kind === 'command' ? 'commands' : 'modules'
  const d = data.value!
  const on = scope.everywhere || scope.channels.length > 0 || scope.roles.length > 0
  d[key] = on ? (d[key].some((x) => x.name === s.name) ? d[key].map((x) => (x.name === s.name ? scope : x)) : [...d[key], scope]) : d[key].filter((x) => x.name !== s.name)
  remember()
  toast.success('Saved', on ? `${label(kind, s.name)} is off ${scope.everywhere ? 'everywhere' : 'in the places you picked'}.` : `${label(kind, s.name)} works everywhere again.`)
  return true
}
async function disable() {
  const d = disabling.value!
  busy.value = true
  const ok = await setDisabled(d.kind, d)
  busy.value = false
  if (ok) disabling.value = null
}
const disablingReady = computed(() => {
  const d = disabling.value
  return !!d && !!d.name && (d.everywhere || d.channels.length > 0 || d.roles.length > 0 || d.editing)
})
</script>

<template>
  <section class="intro">
    <div class="head">
      <div>
        <h1>Access</h1>
        <p class="m">Decide who can run which commands, and where they work.</p>
      </div>
      <Tabs v-model="tab" :options="TABS" />
    </div>
    <hr />
  </section>

  <div v-if="!data" class="box sk sk-box" style="height: 320px" />

  <template v-else-if="tab === 'fake'">
    <p class="m slead">Let a role use bloob's commands as if it had a Discord permission, without giving it in Discord.</p>
    <div class="shead spread">
      <h2>Roles <span class="hcount">{{ data.fake.length }}</span></h2>
      <button v-if="data.canFake" type="button" class="pill sm light" @click="openGrant()"><Icon name="plus" />Grant permissions</button>
    </div>
    <p v-if="!data.canFake" class="m slead tight">Only the server owner can change fake permissions.</p>
    <div v-if="data.fake.length" class="box stable">
      <div class="sthead acols"><span>Role</span><span>Permissions</span><span /></div>
      <div v-for="f in data.fake" :key="f.role" class="strow acols" :class="{ static: !data.canFake }" :role="data.canFake ? 'button' : undefined" :tabindex="data.canFake ? 0 : undefined" @click="data.canFake && openGrant(f)" @keydown.enter="data.canFake && openGrant(f)">
        <span class="chip"><i :style="{ background: hex(role(f.role).color) }" />{{ role(f.role).name }}</span>
        <span class="atags"><span v-for="p in f.perms" :key="p" class="cbadge" :class="{ hard: p === 'administrator' }">{{ PERMS[p] ?? p }}</span></span>
        <span class="scell"><button v-if="data.canFake" type="button" class="rowx" :aria-label="`Remove ${role(f.role).name}'s fake permissions`" @click.stop="setFake(f.role, [])">×</button></span>
      </div>
    </div>
    <div v-else class="box empty">
      <span class="eicon"><Icon name="shield" /></span>
      <strong>No fake permissions yet</strong>
      <p class="m">Give a role bloob-only powers, like banning through bloob without Ban Members in Discord.</p>
    </div>
  </template>

  <template v-else-if="tab === 'restrict'">
    <p class="m slead">Allowed roles are the only ones that can run a command. The owner and Administrators always can.</p>
    <div class="shead spread">
      <h2>Restricted commands <span class="hcount">{{ data.restricted.length }}</span></h2>
      <button v-if="data.canRules" type="button" class="pill sm light" :disabled="!data.catalog" @click="openRestrict()"><Icon name="plus" />Restrict a command</button>
    </div>
    <p v-if="!data.canRules" class="m slead tight">You need Administrator to change restrictions.</p>
    <div v-if="data.restricted.length" class="box stable">
      <div class="sthead acols"><span>Command</span><span>Allowed roles</span><span /></div>
      <div v-for="r in data.restricted" :key="r.command" class="strow acols" :class="{ static: !data.canRules }" :role="data.canRules ? 'button' : undefined" :tabindex="data.canRules ? 0 : undefined" @click="data.canRules && openRestrict(r)" @keydown.enter="data.canRules && openRestrict(r)">
        <span class="sname"><b>/{{ rootName(r.command) }}</b></span>
        <span class="atags"><span v-for="id in r.roles" :key="id" class="chip"><i :style="{ background: hex(role(id).color) }" />{{ role(id).name }}</span></span>
        <span class="scell"><button v-if="data.canRules" type="button" class="rowx" :aria-label="`Remove the restriction on /${rootName(r.command)}`" @click.stop="setRestrict(r.command, [])">×</button></span>
      </div>
    </div>
    <div v-else class="box empty">
      <span class="eicon"><Icon name="lock" /></span>
      <strong>No restrictions yet</strong>
      <p class="m">Pick a command and choose which roles may run it.</p>
    </div>
  </template>

  <template v-else>
    <p class="m slead">{{ tab === 'command' ? 'Turn a command off everywhere, or only in some channels or for some roles.' : 'Turn off a whole group of commands at once, like economy or music.' }} The owner and Administrators can still run it.</p>
    <div class="shead spread">
      <h2>Disabled {{ tab }}s <span class="hcount">{{ data[tab === 'command' ? 'commands' : 'modules'].length }}</span></h2>
      <button v-if="data.canRules" type="button" class="pill sm light" :disabled="!data.catalog" @click="openDisable(tab as Kind)"><Icon name="plus" />Disable a {{ tab }}</button>
    </div>
    <p v-if="!data.canRules" class="m slead tight">You need Administrator to turn {{ tab }}s off.</p>
    <div v-if="data[tab === 'command' ? 'commands' : 'modules'].length" class="box stable">
      <div class="sthead acols"><span>{{ tab === 'command' ? 'Command' : 'Module' }}</span><span>Off in</span><span /></div>
      <div
        v-for="s in data[tab === 'command' ? 'commands' : 'modules']"
        :key="s.name"
        class="strow acols"
        :class="{ static: !data.canRules }"
        :role="data.canRules ? 'button' : undefined"
        :tabindex="data.canRules ? 0 : undefined"
        @click="data.canRules && openDisable(tab as Kind, s)"
        @keydown.enter="data.canRules && openDisable(tab as Kind, s)"
      >
        <span class="sname"><b>{{ tab === 'command' ? `/${s.name}` : s.name }}</b></span>
        <span class="atags">
          <span v-if="s.everywhere" class="cbadge hard">Everywhere</span>
          <template v-else>
            <span v-for="id in s.channels" :key="id" class="chip"><Icon name="hash" />{{ channel(id) }}</span>
            <span v-for="id in s.roles" :key="id" class="chip"><i :style="{ background: hex(role(id).color) }" />{{ role(id).name }}</span>
          </template>
        </span>
        <span class="scell"><button v-if="data.canRules" type="button" class="rowx" :aria-label="`Turn ${s.name} back on`" @click.stop="setDisabled(tab as Kind, { name: s.name, everywhere: false, channels: [], roles: [] })">×</button></span>
      </div>
    </div>
    <div v-else class="box empty">
      <span class="eicon"><Icon name="eyeoff" /></span>
      <strong>No disabled {{ tab }}s</strong>
      <p class="m">{{ tab === 'command' ? 'Turn a command off for the whole server, or just in some channels or for some roles.' : 'Turn a whole module off for the whole server, or just in some channels or for some roles.' }}</p>
    </div>
  </template>

  <Modal
    v-if="granting"
    title="Grant fake permissions"
    sub="bloob treats this role as if it held these permissions."
    :action="granting.editing ? 'Save permissions' : 'Grant permissions'"
    :busy="busy"
    :disabled="!granting.role || (!granting.editing && !granting.perms.length)"
    @close="granting = null"
    @submit="grant"
  >
    <span class="dlglabel">Role</span>
    <Pick v-model="granting.role" :options="fakeRoleOptions" placeholder="Pick a role" label="Role" search="Search roles" :disabled="granting.editing" />
    <span class="dlglabel">Permissions</span>
    <Pick v-model="granting.perms" :options="PERM_OPTIONS" placeholder="Pick permissions" label="Permissions" search="Search permissions" multiple />
    <p v-if="granting.perms.includes('administrator')" class="m dlgnote">Administrator gives every permission, and skips restrictions and disabled commands.</p>
  </Modal>

  <Modal
    v-if="restricting"
    title="Restrict a command"
    sub="Only members with one of these roles can run it."
    action="Save restriction"
    :busy="busy"
    :disabled="!restricting.command || (!restricting.editing && !restricting.roles.length)"
    @close="restricting = null"
    @submit="restrict"
  >
    <span class="dlglabel">Command</span>
    <Pick v-if="!restricting.editing" v-model="restricting.command" :options="rootOptions" placeholder="Pick a command" label="Command" search="Search commands" />
    <div v-else class="dlgpicked"><b>/{{ rootName(restricting.command) }}</b></div>
    <p class="m dlgnote">Its subcommands are restricted too.</p>
    <span class="dlglabel">Allowed roles</span>
    <Pick v-model="restricting.roles" :options="roleOptions" placeholder="Pick roles" label="Allowed roles" search="Search roles" multiple />
  </Modal>

  <Modal
    v-if="disabling"
    :title="`Disable a ${disabling.kind}`"
    :sub="`Choose where the ${disabling.kind} stops working.`"
    :action="disabling.editing ? 'Save' : `Disable ${disabling.kind}`"
    :busy="busy"
    :disabled="!disablingReady"
    @close="disabling = null"
    @submit="disable"
  >
    <span class="dlglabel">{{ disabling.kind === 'command' ? 'Command' : 'Module' }}</span>
    <Pick
      v-if="!disabling.editing"
      v-model="disabling.name"
      :options="nameOptions"
      :placeholder="`Pick a ${disabling.kind}`"
      :label="disabling.kind === 'command' ? 'Command' : 'Module'"
      :search="`Search ${disabling.kind}s`"
    />
    <div v-else class="dlgpicked"><b>{{ disabling.kind === 'command' ? `/${disabling.name}` : disabling.name }}</b></div>
    <span class="dlglabel">Where</span>
    <div class="radios wheres">
      <button type="button" class="radio where" :class="{ on: disabling.everywhere }" :aria-pressed="disabling.everywhere" @click="disabling.everywhere = true">
        <span><em><Icon name="globe" /></em><b>Everywhere</b><small>Nobody can run it</small></span>
      </button>
      <button type="button" class="radio where" :class="{ on: !disabling.everywhere }" :aria-pressed="!disabling.everywhere" @click="disabling.everywhere = false">
        <span><em><Icon name="pin" /></em><b>Some places</b><small>Only in channels or for roles</small></span>
      </button>
    </div>
    <template v-if="!disabling.everywhere">
      <span class="dlglabel">Channels</span>
      <Pick v-model="disabling.channels" :options="channelOptions" placeholder="No channels" label="Channels" search="Search channels" multiple />
      <p class="m dlgnote">The {{ disabling.kind }} does nothing in these channels.</p>
      <span class="dlglabel">Roles</span>
      <Pick v-model="disabling.roles" :options="roleOptions" placeholder="No roles" label="Roles" search="Search roles" multiple />
      <p class="m dlgnote">Members with these roles can't run it.</p>
    </template>
  </Modal>
</template>
