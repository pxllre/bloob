<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { copy } from '../../copy.ts'
import { toast } from '../../toast.ts'
import Icon from '../Icon.vue'
import Modal from '../Modal.vue'
import Tabs from '../Tabs.vue'
import Pick, { type PickOption } from '../Pick.vue'
import {
  avatarUrl,
  countFmt,
  hexColor,
  ticketError,
  type TicketCallFn,
  type TicketsBootstrap,
  type User
} from './types.ts'

const props = defineProps<{
  guild: { id: string; name: string }
  data: TicketsBootstrap
  call: TicketCallFn
}>()

const emit = defineEmits<{
  reload: []
  jump: [tab: 'panels' | 'options' | 'forms' | 'tickets' | 'staff']
}>()

const staffRoleId = ref('')
const transcriptChannelId = ref('')
const eventLogChannelId = ref('')
const syncing = ref(false)
const savingChannel = ref<'transcript' | 'logs' | null>(null)

watch(
  () => props.data.config,
  (cfg) => {
    syncing.value = true
    staffRoleId.value = cfg.staffRoleId ?? ''
    transcriptChannelId.value = cfg.transcriptChannelId ?? ''
    eventLogChannelId.value = cfg.eventLogChannelId ?? ''
    nextTick(() => (syncing.value = false))
  },
  { immediate: true, deep: true }
)

const roleOptions = computed<PickOption[]>(() => {
  const opts: PickOption[] = [
    { key: '', label: 'Not set' },
    ...props.data.roles.map((r) => ({ key: r.id, label: r.name, color: hexColor(r.color) }))
  ]
  if (staffRoleId.value && !opts.some((o) => o.key === staffRoleId.value)) {
    opts.splice(1, 0, { key: staffRoleId.value, label: 'Deleted role' })
  }
  return opts
})

const transcriptOptions = computed<PickOption[]>(() => {
  const opts: PickOption[] = [
    { key: '', label: 'Not set' },
    ...props.data.channels.map((ch) => ({ key: ch.id, label: `#${ch.name}` }))
  ]
  if (transcriptChannelId.value && !opts.some((o) => o.key === transcriptChannelId.value)) {
    opts.splice(1, 0, { key: transcriptChannelId.value, label: 'Deleted channel' })
  }
  return opts
})

const logOptions = computed<PickOption[]>(() => {
  const opts: PickOption[] = [
    { key: '', label: 'Not set' },
    ...props.data.logChannels.map((ch) => ({ key: ch.id, label: `#${ch.name}`, meta: ch.thread ? 'Thread' : undefined }))
  ]
  if (eventLogChannelId.value && !opts.some((o) => o.key === eventLogChannelId.value)) {
    opts.splice(1, 0, { key: eventLogChannelId.value, label: 'Deleted channel' })
  }
  return opts
})

async function toggleEnabled() {
  const next = !props.data.config.enabled
  const { ok, out } = await props.call('/config', 'PUT', { enabled: next })
  if (!ok) return toast.error("Couldn't save", ticketError(out))
  toast.success('Saved', next ? 'Tickets turned on.' : 'Tickets turned off.')
  emit('reload')
}

watch(staffRoleId, async (v) => {
  if (syncing.value || v === (props.data.config.staffRoleId ?? '')) return
  const { ok, out } = await props.call('/config', 'PUT', { staffRoleId: v || null })
  if (!ok) {
    syncing.value = true
    staffRoleId.value = props.data.config.staffRoleId ?? ''
    nextTick(() => (syncing.value = false))
    return toast.error("Couldn't save", ticketError(out))
  }
  const name = props.data.roles.find((r) => r.id === v)?.name
  toast.success('Saved', name ? `Staff role set to @${name}.` : 'Staff role cleared.')
  emit('reload')
})

watch(transcriptChannelId, async (v) => {
  if (syncing.value || v === (props.data.config.transcriptChannelId ?? '')) return
  savingChannel.value = 'transcript'
  const { ok, out } = await props.call('/config/channel', 'POST', { kind: 'transcript', channel: v || null })
  savingChannel.value = null
  if (!ok) {
    syncing.value = true
    transcriptChannelId.value = props.data.config.transcriptChannelId ?? ''
    nextTick(() => (syncing.value = false))
    return toast.error("Couldn't save", ticketError(out))
  }
  toast.success('Saved', v ? `Transcripts go to #${out?.channel ?? 'selected channel'} now.` : 'Transcript channel cleared.')
  emit('reload')
})

watch(eventLogChannelId, async (v) => {
  if (syncing.value || v === (props.data.config.eventLogChannelId ?? '')) return
  savingChannel.value = 'logs'
  const { ok, out } = await props.call('/config/channel', 'POST', { kind: 'logs', channel: v || null })
  savingChannel.value = null
  if (!ok) {
    syncing.value = true
    eventLogChannelId.value = props.data.config.eventLogChannelId ?? ''
    nextTick(() => (syncing.value = false))
    return toast.error("Couldn't save", ticketError(out))
  }
  toast.success('Saved', v ? `Ticket logs go to #${out?.channel ?? 'selected channel'} now.` : 'Ticket logs turned off.')
  emit('reload')
})

// ---- Blacklist modal (/ticket blacklist) ----
const addingBl = ref<{ mode: 'user' | 'role'; user: User | null; roleId: string } | null>(null)
const blSearch = ref('')
const foundMembers = ref<User[]>([])
const busy = ref(false)
let timer = 0

async function findMembers() {
  const q = blSearch.value.trim()
  const res = await fetch(`/api/guilds/${props.guild.id}/members${q ? `?q=${encodeURIComponent(q)}` : ''}`).catch(() => null)
  const body = res?.ok ? ((await res.json()) as { members: { user: User; inServer: boolean }[] }) : null
  const have = new Set(props.data.blacklist.filter((b) => b.targetType === 'user').map((b) => b.targetId))
  foundMembers.value = (body?.members ?? []).filter((m) => m.inServer && !have.has(m.user.id)).slice(0, 6).map((m) => m.user)
}

watch(blSearch, () => {
  clearTimeout(timer)
  timer = window.setTimeout(findMembers, 250)
})

const availableRoles = computed<PickOption[]>(() => {
  const have = new Set(props.data.blacklist.filter((b) => b.targetType === 'role').map((b) => b.targetId))
  return props.data.roles.filter((r) => !have.has(r.id)).map((r) => ({ key: r.id, label: r.name, color: hexColor(r.color) }))
})

function openBlacklistModal() {
  addingBl.value = { mode: 'user', user: null, roleId: '' }
  blSearch.value = ''
  findMembers()
}

async function submitBlacklist() {
  const b = addingBl.value
  if (!b) return
  const targetId = b.mode === 'user' ? b.user?.id : b.roleId
  if (!targetId) return
  busy.value = true
  const { ok, out } = await props.call('/blacklist', 'PUT', { add: { targetId, targetType: b.mode } })
  busy.value = false
  if (!ok) return toast.error("Couldn't blacklist", ticketError(out))
  addingBl.value = null
  toast.success('Blacklisted', 'They can no longer open tickets.')
  emit('reload')
}

async function removeBlacklist(targetId: string, targetType: 'user' | 'role', label: string) {
  const { ok, out } = await props.call('/blacklist', 'PUT', { remove: { targetId, targetType } })
  if (!ok) return toast.error("Couldn't remove", ticketError(out))
  toast.success('Removed', `${label} can open tickets again.`)
  emit('reload')
}

const channelName = (id: string | null) =>
  props.data.logChannels.find((c) => c.id === id)?.name ?? props.data.channels.find((c) => c.id === id)?.name ?? 'deleted-channel'
</script>

<template>
  <div class="box shero">
    <span class="sicon" :class="{ on: data.config.enabled && data.panels.length > 0 }"><Icon name="ticket" /></span>
    <div class="stext">
      <strong>{{ !data.panels.length ? 'No ticket panels yet' : data.config.enabled ? 'Ticket system is on' : 'Ticket system is off' }}</strong>
      <p class="m">
        {{
          !data.panels.length
            ? 'Add a panel to let members open tickets.'
            : data.config.enabled
              ? `${data.panels.length} panel${data.panels.length === 1 ? '' : 's'} configured with ${data.options.filter((o) => o.active).length} active option${data.options.filter((o) => o.active).length === 1 ? '' : 's'}.`
              : 'New tickets are paused.'
        }}
      </p>
      <div class="schips">
        <span class="cbadge soft">{{ countFmt.format(data.stats.open) }} open</span>
        <span class="cbadge soft">{{ countFmt.format(data.stats.closed) }} closed</span>
        <span class="cbadge soft">{{ countFmt.format(data.stats.total) }} total</span>
        <span class="cbadge soft">{{ data.forms.length }} form{{ data.forms.length === 1 ? '' : 's' }}</span>
      </div>
    </div>
    <button
      type="button"
      role="switch"
      class="switch"
      :aria-checked="data.config.enabled"
      aria-label="Enable ticket system"
      @click="toggleEnabled"
    />
  </div>

  <h2 class="shead csec">Settings</h2>
  <div class="box gcard gopen">
    <div class="grow">
      <b>Staff role</b>
      <small>Handles tickets from options without their own support roles.</small>
      <Pick v-model="staffRoleId" :options="roleOptions" placeholder="Not set" search="Search roles" label="Staff role" class="gsel" />
    </div>
    <div class="grow">
      <b>Transcripts channel</b>
      <small>Where transcripts are posted.</small>
      <Pick
        v-model="transcriptChannelId"
        :options="transcriptOptions"
        placeholder="Not set"
        search="Search channels"
        label="Transcripts channel"
        class="gsel"
        :disabled="savingChannel === 'transcript'"
      />
    </div>
    <div class="grow">
      <b>Event logs channel</b>
      <small>Where ticket events are logged. A panel can set its own.</small>
      <Pick
        v-model="eventLogChannelId"
        :options="logOptions"
        placeholder="Not set"
        search="Search channels or threads"
        label="Event logs channel"
        class="gsel"
        :disabled="savingChannel === 'logs'"
      />
    </div>
  </div>

  <div class="shead spread csec">
    <h2>Panels overview <span class="hcount">{{ data.panels.length }}/15</span></h2>
    <button type="button" class="pill sm" @click="emit('jump', 'panels')">Manage panels</button>
  </div>
  <div v-if="data.panels.length" class="box stable">
    <div class="sthead tpanelcols"><span>Panel</span><span>Mode</span><span>Active options</span><span>Posted in</span></div>
    <button
      v-for="p in data.panels"
      :key="p.id"
      type="button"
      class="strow tpanelcols"
      @click="emit('jump', 'panels')"
    >
      <span><b>{{ p.name }}</b></span>
      <span><span class="cbadge soft">{{ p.mode === 'dropdown' ? 'Dropdown' : 'Buttons' }}</span></span>
      <span class="m">{{ data.options.filter((o) => o.panelId === p.id && o.active).length }}</span>
      <span class="m">{{ p.channelId && p.messageId ? `#${channelName(p.channelId)}` : 'Not posted yet' }}</span>
    </button>
  </div>
  <div v-else class="box empty">
    <span class="eicon"><Icon name="ticket" /></span>
    <strong>No ticket panels</strong>
    <button type="button" class="pill sm light" style="margin-top: 10px" @click="emit('jump', 'panels')"><Icon name="plus" />Add a panel</button>
  </div>

  <div class="shead spread csec">
    <h2>Ticket blacklist <span class="hcount">{{ data.blacklist.length }}</span></h2>
    <button type="button" class="pill sm light" @click="openBlacklistModal"><Icon name="plus" />Add to blacklist</button>
  </div>
  <div v-if="data.blacklist.length" class="box stable">
    <div class="sthead trustcols"><span>Target</span><span>ID</span><span>Added by</span><span /></div>
    <div v-for="b in data.blacklist" :key="b.id" class="strow static trustcols">
      <RouterLink v-if="b.user" :to="`/server/${guild.id}/members/${b.user.id}`" class="userlink">
        <img :src="avatarUrl(b.user)" alt="" /><b>{{ b.user.name }}</b>
      </RouterLink>
      <span v-else-if="b.role" class="trole">
        <i v-if="b.role.color" class="pickdot" :style="{ background: hexColor(b.role.color) }" />
        <b>@{{ b.role.name }}</b>
        <span class="cbadge soft">Role</span>
      </span>
      <span>
        <button type="button" class="pid" title="Copy ID" @click="copy(b.targetId, `ID ${b.targetId}`)">{{ b.targetId }}</button>
      </span>
      <span class="scell">
        <RouterLink :to="`/server/${guild.id}/members/${b.addedBy.id}`" class="userlink mutedlink">
          <img :src="avatarUrl(b.addedBy)" alt="" />{{ b.addedBy.name }}
        </RouterLink>
      </span>
      <span class="scell">
        <button
          type="button"
          class="rowx"
          :aria-label="`Remove ${b.user?.name ?? b.role?.name ?? b.targetId}`"
          @click="removeBlacklist(b.targetId, b.targetType, b.user?.name ?? (b.role ? `@${b.role.name}` : b.targetId))"
        >
          ×
        </button>
      </span>
    </div>
  </div>
  <div v-else class="box empty">
    <span class="eicon"><Icon name="lock" /></span>
    <strong>No one is blacklisted</strong>
    <p class="m">Members and roles added here can't open tickets.</p>
  </div>

  <Modal
    v-if="addingBl"
    title="Add to ticket blacklist"
    sub="Stop a member or role from opening tickets."
    action="Blacklist"
    :busy="busy"
    :disabled="addingBl.mode === 'user' ? !addingBl.user : !addingBl.roleId"
    @close="addingBl = null"
    @submit="submitBlacklist"
  >
    <div class="mfield"><Tabs v-model="addingBl.mode" :options="[{ key: 'user', label: 'Member' }, { key: 'role', label: 'Role' }]" /></div>

    <div v-if="addingBl.mode === 'user'" class="mfield">
      <label class="mlbl">Member</label>
      <div v-if="addingBl.user" class="mpicked">
        <img :src="avatarUrl(addingBl.user)" alt="" />
        <b>{{ addingBl.user.name }}</b>
        <button type="button" class="rowx" aria-label="Change member" @click="addingBl.user = null">×</button>
      </div>
      <template v-else>
        <input v-model="blSearch" class="field" placeholder="Search member username or ID" aria-label="Search member" />
        <div v-if="foundMembers.length" class="mlist">
          <button v-for="u in foundMembers" :key="u.id" type="button" class="mopt" @click="addingBl.user = u">
            <img :src="avatarUrl(u)" alt="" /><span>{{ u.name }}</span>
          </button>
        </div>
      </template>
    </div>

    <div v-else class="mfield">
      <label class="mlbl">Role</label>
      <Pick v-model="addingBl.roleId" :options="availableRoles" placeholder="Pick a role" search="Search roles" label="Role to blacklist" />
    </div>
  </Modal>
</template>
