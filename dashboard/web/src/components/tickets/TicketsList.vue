<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { toast } from '../../toast.ts'
import Icon from '../Icon.vue'
import Modal from '../Modal.vue'
import Pick, { type PickOption } from '../Pick.vue'
import Tabs from '../Tabs.vue'
import {
  ago,
  avatarUrl,
  fullDate,
  hexColor,
  ticketError,
  type TicketCallFn,
  type TicketDetail,
  type TicketsBootstrap,
  type TicketSummary,
  type User
} from './types.ts'

const props = defineProps<{
  guild: { id: string; name: string }
  data: TicketsBootstrap
  call: TicketCallFn
}>()

const emit = defineEmits<{ reload: [] }>()

type Status = 'open' | 'closed' | 'deleted' | 'all'
type ReasonKind = 'claim' | 'move' | 'close' | 'reopen' | 'delete'

const statusFilter = ref<Status>('open')
const panelFilter = ref('')
const creatorFilter = ref('')
const searchQuery = ref('')
const entries = ref<TicketSummary[] | null>(null)
const more = ref(false)
const loadingList = ref(false)

const STATUS_TABS: { key: Status; label: string }[] = [
  { key: 'open', label: 'Open' },
  { key: 'closed', label: 'Closed' },
  { key: 'deleted', label: 'Deleted' },
  { key: 'all', label: 'All' }
]

async function loadList(append = false) {
  loadingList.value = true
  const qs = new URLSearchParams({ status: statusFilter.value })
  if (panelFilter.value) qs.set('panelId', panelFilter.value)
  if (creatorFilter.value) qs.set('creatorId', creatorFilter.value)
  if (searchQuery.value.trim()) qs.set('q', searchQuery.value.trim())
  if (append && entries.value?.length) qs.set('before', String(entries.value[entries.value.length - 1].id))

  const res = await fetch(`/api/guilds/${props.guild.id}/tickets/list?${qs}`).catch(() => null)
  loadingList.value = false
  if (!res?.ok) return
  const out = (await res.json()) as { entries: TicketSummary[]; more: boolean }
  entries.value = append && entries.value ? [...entries.value, ...out.entries] : out.entries
  more.value = out.more
}

let searchTimer = 0
watch([statusFilter, panelFilter, creatorFilter], () => loadList(false), { immediate: true })
watch(searchQuery, () => {
  clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => loadList(false), 260)
})

// ---- Selected ticket ----
const selectedTicketId = ref<number | null>(null)
const detail = ref<TicketDetail | null>(null)
const reasonDraft = ref<Record<ReasonKind, string>>({ claim: '', move: '', close: '', reopen: '', delete: '' })
const REASONS: { kind: ReasonKind; label: string; note: string }[] = [
  { kind: 'claim', label: 'Claim reason', note: 'Why it was claimed.' },
  { kind: 'move', label: 'Move reason', note: 'Why it was moved to another option.' },
  { kind: 'close', label: 'Close reason', note: 'Why it was closed.' },
  { kind: 'reopen', label: 'Reopen reason', note: 'Why it was reopened.' },
  { kind: 'delete', label: 'Delete reason', note: 'Why it was deleted.' }
]

async function loadDetail(id: number) {
  const res = await fetch(`/api/guilds/${props.guild.id}/tickets/item/${id}`).catch(() => null)
  if (!res?.ok) return false
  detail.value = (await res.json()) as TicketDetail
  for (const r of REASONS) reasonDraft.value[r.kind] = detail.value.ticket.reasons[r.kind] || ''
  return true
}

async function openTicket(id: number) {
  selectedTicketId.value = id
  detail.value = null
  if (!(await loadDetail(id))) {
    toast.error("Couldn't load ticket", 'Try refreshing.')
    selectedTicketId.value = null
  }
}

function closeTicket() {
  selectedTicketId.value = null
  detail.value = null
}

async function refreshDetail(reloadPage = false) {
  if (selectedTicketId.value) await loadDetail(selectedTicketId.value)
  loadList(false)
  if (reloadPage) emit('reload')
}

// ---- Ticket actions ----
const actionBusy = ref(false)
const actionModal = ref<
  | null
  | { kind: 'claim' | 'close' | 'reopen' | 'delete'; reason: string }
  | { kind: 'closerequest'; time: string; reason: string }
  | { kind: 'rename'; name: string }
  | { kind: 'move'; optionId: string; reason: string }
>(null)

async function runAction(action: string, extra: Record<string, unknown> = {}, successMsg?: string) {
  if (!selectedTicketId.value) return
  actionBusy.value = true
  const { ok, out } = await props.call(`/item/${selectedTicketId.value}/action`, 'POST', { action, ...extra })
  actionBusy.value = false
  if (!ok) return toast.error("Couldn't complete action", ticketError(out))
  actionModal.value = null
  toast.success('Saved', successMsg || `Ticket ${action} done.`)
  await refreshDetail(true)
}

async function submitActionModal() {
  const m = actionModal.value
  if (!m) return
  if (m.kind === 'closerequest') {
    await runAction('closerequest', { time: m.time.trim() || null, reason: m.reason.trim() || null }, 'Close request sent.')
  } else if (m.kind === 'rename') {
    await runAction('rename', { name: m.name.trim() }, 'Ticket channel renamed.')
  } else if (m.kind === 'move') {
    await runAction('move', { optionId: Number(m.optionId), reason: m.reason.trim() || null }, 'Ticket moved to the new option.')
  } else {
    await runAction(m.kind, { reason: m.reason.trim() || null })
  }
}

async function generateTranscript() {
  if (!selectedTicketId.value) return
  actionBusy.value = true
  const { ok, out } = await props.call(`/item/${selectedTicketId.value}/action`, 'POST', { action: 'transcript' })
  actionBusy.value = false
  if (!ok) return toast.error("Couldn't make transcript", ticketError(out))
  toast.success('Saved', out?.channel ? `Transcript posted in #${out.channel}.` : 'Transcript ready.')
  await refreshDetail()
}

// ---- Reasons (/ticket reason): save on blur and Enter ----
async function saveReason(kind: ReasonKind) {
  if (!selectedTicketId.value || !detail.value) return
  const next = reasonDraft.value[kind].trim()
  if (next === (detail.value.ticket.reasons[kind] || '')) return
  const { ok, out } = await props.call(`/item/${selectedTicketId.value}/reason`, 'PUT', { action: kind, reason: next })
  if (!ok) return toast.error("Couldn't save", ticketError(out))
  detail.value.ticket.reasons[kind] = next || null
  reasonDraft.value[kind] = next
  toast.success('Saved', `${kind[0].toUpperCase()}${kind.slice(1)} reason updated.`)
}

// ---- Access and trainee overrides ----
const targetModal = ref<null | {
  kind: 'allow' | 'deny' | 'trainee'
  targetType: 'user' | 'role'
  user: User | null
  roleId: string
  permissions: 'all' | 'speak' | 'claim' | 'close'
}>(null)
const memberSearch = ref('')
const foundMembers = ref<User[]>([])
let memberTimer = 0

async function findMembers() {
  const q = memberSearch.value.trim()
  const res = await fetch(`/api/guilds/${props.guild.id}/members${q ? `?q=${encodeURIComponent(q)}` : ''}`).catch(() => null)
  const body = res?.ok ? ((await res.json()) as { members: { user: User; inServer: boolean }[] }) : null
  foundMembers.value = (body?.members ?? []).filter((m) => m.inServer).slice(0, 6).map((m) => m.user)
}
watch(memberSearch, () => {
  clearTimeout(memberTimer)
  memberTimer = window.setTimeout(findMembers, 250)
})

function openTargetModal(kind: 'allow' | 'deny' | 'trainee') {
  targetModal.value = { kind, targetType: 'user', user: null, roleId: '', permissions: 'all' }
  memberSearch.value = ''
  findMembers()
}

async function submitTargetModal() {
  const m = targetModal.value
  if (!m || !selectedTicketId.value) return
  const targetId = m.targetType === 'user' ? m.user?.id : m.roleId
  if (!targetId) return
  actionBusy.value = true
  const path = m.kind === 'trainee' ? `/item/${selectedTicketId.value}/trainee` : `/item/${selectedTicketId.value}/access`
  const payload =
    m.kind === 'trainee'
      ? { action: 'grant', targetId, targetType: m.targetType, permissions: m.permissions }
      : { action: m.kind, targetId, targetType: m.targetType }
  const { ok, out } = await props.call(path, 'POST', payload)
  actionBusy.value = false
  if (!ok) return toast.error("Couldn't save", ticketError(out))
  targetModal.value = null
  toast.success('Saved', m.kind === 'trainee' ? 'Trainee permissions granted.' : m.kind === 'allow' ? 'Access allowed.' : 'Access denied.')
  await refreshDetail()
}

async function quickDeny(targetId: string, targetType: 'user' | 'role') {
  if (!selectedTicketId.value) return
  const { ok, out } = await props.call(`/item/${selectedTicketId.value}/access`, 'POST', { action: 'deny', targetId, targetType })
  if (!ok) return toast.error("Couldn't save", ticketError(out))
  toast.success('Saved', 'Access removed from this ticket.')
  await refreshDetail()
}

async function revokeTrainee(targetId: string, targetType: 'user' | 'role', permissions: 'all' | 'speak' | 'claim' | 'close') {
  if (!selectedTicketId.value) return
  const { ok, out } = await props.call(`/item/${selectedTicketId.value}/trainee`, 'POST', {
    action: 'revoke',
    targetId,
    targetType,
    permissions
  })
  if (!ok) return toast.error("Couldn't save", ticketError(out))
  toast.success('Saved', 'Trainee permissions updated.')
  await refreshDetail()
}

// ---- Staff notes (/ticket notes) ----
const newNote = ref('')
async function addNote() {
  if (!selectedTicketId.value || !newNote.value.trim()) return
  actionBusy.value = true
  const { ok, out } = await props.call(`/item/${selectedTicketId.value}/notes`, 'POST', {
    action: 'add',
    content: newNote.value.trim()
  })
  actionBusy.value = false
  if (!ok) return toast.error("Couldn't save", ticketError(out))
  newNote.value = ''
  toast.success('Saved', 'Note added.')
  await refreshDetail()
}

async function removeNote(noteId: number) {
  if (!selectedTicketId.value) return
  const { ok, out } = await props.call(`/item/${selectedTicketId.value}/notes`, 'POST', { action: 'remove', noteId })
  if (!ok) return toast.error("Couldn't save", ticketError(out))
  toast.success('Saved', 'Note removed.')
  await refreshDetail()
}

const activeMoveOptions = computed<PickOption[]>(() => {
  const panelMap = new Map(props.data.panels.map((p) => [p.id, p.name]))
  const currentOptId = detail.value?.ticket.optionId
  return props.data.options
    .filter((o) => o.active && o.id !== currentOptId)
    .map((o) => ({ key: String(o.id), label: o.label, meta: panelMap.get(o.panelId) }))
})

const roleOptions = computed<PickOption[]>(() => props.data.roles.map((r) => ({ key: r.id, label: r.name, color: hexColor(r.color) })))

const panelFilterOptions = computed<PickOption[]>(() => [
  { key: '', label: 'All panels' },
  ...props.data.panels.map((p) => ({ key: String(p.id), label: p.name }))
])

const channelJump = (cid: string) => `https://discord.com/channels/${props.guild.id}/${cid}`
const liveChannel = computed(() => Boolean(detail.value?.ticket.channelId && detail.value?.ticket.status !== 'deleted'))
const formAnswers = computed(() => Object.entries(detail.value?.ticket.formData ?? {}))
const statusClass = (s: string) => (s === 'open' ? '' : s === 'closed' ? 'soft' : 'hard')

function filterByCreator(uid: string) {
  closeTicket()
  statusFilter.value = 'all'
  creatorFilter.value = uid
}
</script>

<template>
  <div v-if="selectedTicketId === null">
    <div class="tfilterbar">
      <Tabs v-model="statusFilter" :options="STATUS_TABS" />
      <Pick v-model="panelFilter" :options="panelFilterOptions" placeholder="All panels" search="Search panels" label="Filter by panel" class="tpicksm" />
      <label class="find tsearch">
        <Icon name="search" />
        <input v-model="searchQuery" placeholder="Search #case, user ID, panel, option or reason" aria-label="Search tickets" @keydown.esc="searchQuery = ''" />
      </label>
      <button v-if="creatorFilter" type="button" class="pill sm" @click="creatorFilter = ''">Creator filter<Icon name="close" /></button>
    </div>

    <div v-if="entries === null" class="box sk sk-box" style="height: 280px; margin-top: 14px" />
    <div v-else-if="entries.length" class="box stable" :class="{ busy: loadingList }" style="margin-top: 14px">
      <div class="sthead tlistcols"><span>Ticket</span><span>Creator</span><span>Claimed by</span><span>Status</span><span>Opened</span></div>
      <button v-for="t in entries" :key="t.id" type="button" class="strow tlistcols" @click="openTicket(t.id)">
        <span class="tcell">
          <b>#{{ t.caseId }}</b>
          <small class="m">{{ t.optionLabel || 'Unknown option' }}{{ t.panelName ? ` · ${t.panelName}` : '' }}</small>
        </span>
        <span class="userlink"><img :src="avatarUrl(t.creator)" alt="" /><b>{{ t.creator.name }}</b></span>
        <span v-if="t.claimer" class="userlink mutedlink"><img :src="avatarUrl(t.claimer)" alt="" />{{ t.claimer.name }}</span>
        <span v-else class="m">Unclaimed</span>
        <span class="cbadge" :class="statusClass(t.status)">{{ t.status[0].toUpperCase() + t.status.slice(1) }}</span>
        <span class="m" :title="fullDate(t.openedAt)">{{ ago(t.openedAt) }}</span>
      </button>
      <div v-if="more" class="tpager">
        <button type="button" class="pill sm" :disabled="loadingList" @click="loadList(true)">{{ loadingList ? 'Loading…' : 'Load more' }}</button>
      </div>
    </div>
    <div v-else class="box empty" style="margin-top: 14px">
      <span class="eicon"><Icon name="ticket" /></span>
      <strong>No {{ statusFilter === 'all' ? '' : statusFilter + ' ' }}tickets found</strong>
    </div>
  </div>

  <div v-else>
    <button type="button" class="pill sm" @click="closeTicket"><Icon name="back" />All tickets</button>
    <div v-if="!detail" class="box sk sk-box" style="height: 260px; margin-top: 14px" />

    <template v-else>
      <div class="crowhead tdetailhead">
        <span>
          <b class="ttitle">Ticket #{{ detail.ticket.caseId }}</b>
          <small class="m">
            {{ detail.ticket.optionLabel || 'Ticket' }}{{ detail.ticket.panelName ? ` · ${detail.ticket.panelName}` : '' }} ·
            <span class="cbadge" :class="statusClass(detail.ticket.status)">{{ detail.ticket.status[0].toUpperCase() + detail.ticket.status.slice(1) }}</span>
          </small>
        </span>
      </div>
      <div class="tactionbar">
        <a v-if="liveChannel && detail.ticket.channelId" :href="channelJump(detail.ticket.channelId)" target="_blank" rel="noopener" class="pill sm">Open channel<Icon name="link" /></a>
        <a v-if="detail.ticket.transcript?.url" :href="detail.ticket.transcript.url" target="_blank" rel="noopener" class="pill sm">Saved transcript<Icon name="link" /></a>
        <template v-if="liveChannel">
          <button v-if="detail.ticket.status === 'open' && !detail.ticket.claimer" type="button" class="pill sm glight" :disabled="actionBusy" @click="actionModal = { kind: 'claim', reason: '' }">Claim</button>
          <button v-else-if="detail.ticket.status === 'open'" type="button" class="pill sm" :disabled="actionBusy" @click="runAction('unclaim', {}, 'Ticket unclaimed.')">Unclaim</button>
          <button v-if="detail.ticket.status === 'open'" type="button" class="pill sm" :disabled="actionBusy" @click="actionModal = { kind: 'closerequest', time: '', reason: '' }">Close request</button>
          <button v-if="detail.ticket.status === 'open'" type="button" class="pill sm" :disabled="actionBusy" @click="actionModal = { kind: 'close', reason: '' }">Close</button>
          <button v-else-if="detail.ticket.status === 'closed'" type="button" class="pill sm glight" :disabled="actionBusy" @click="actionModal = { kind: 'reopen', reason: '' }">Reopen</button>
          <button type="button" class="pill sm" :disabled="actionBusy" @click="actionModal = { kind: 'rename', name: '' }">Rename</button>
          <button v-if="activeMoveOptions.length" type="button" class="pill sm" :disabled="actionBusy" @click="actionModal = { kind: 'move', optionId: activeMoveOptions[0]?.key ?? '', reason: '' }">Move</button>
          <button type="button" class="pill sm" :disabled="actionBusy" @click="generateTranscript">Transcript</button>
          <button type="button" class="pill sm dangerpill" :disabled="actionBusy" @click="actionModal = { kind: 'delete', reason: '' }">Delete</button>
        </template>
      </div>

      <h2 class="shead csec">Details</h2>
      <div class="box gcard gopen">
        <div class="gpair">
          <div class="grow">
            <b>Creator</b>
            <small>Who opened the ticket.</small>
            <div class="tline">
              <span class="userlink"><img :src="avatarUrl(detail.ticket.creator)" alt="" /><b>{{ detail.ticket.creator.name }}</b></span>
              <button type="button" class="pill sm" @click="filterByCreator(detail.ticket.creator.id)">Their tickets</button>
            </div>
          </div>
          <div class="grow">
            <b>Claimed by</b>
            <small>Who is handling it.</small>
            <div class="tline">
              <span v-if="detail.ticket.claimer" class="userlink"><img :src="avatarUrl(detail.ticket.claimer)" alt="" /><b>{{ detail.ticket.claimer.name }}</b></span>
              <span v-else class="m">Nobody</span>
            </div>
          </div>
        </div>
        <div class="gpair">
          <div class="grow">
            <b>Opened</b>
            <small>When the ticket was created.</small>
            <div class="tline">{{ fullDate(detail.ticket.openedAt) }}</div>
          </div>
          <div v-if="detail.ticket.closedAt" class="grow">
            <b>Closed{{ detail.ticket.closedAutomatically ? ' (auto)' : '' }}</b>
            <small>{{ detail.ticket.closer ? `By ${detail.ticket.closer.name}.` : 'When it was closed.' }}</small>
            <div class="tline">{{ fullDate(detail.ticket.closedAt) }}</div>
          </div>
          <div v-else-if="detail.ticket.remindCloseAt" class="grow">
            <b>Close request expires</b>
            <small>The ticket closes then unless the creator keeps it open.</small>
            <div class="tline">{{ fullDate(detail.ticket.remindCloseAt) }}</div>
          </div>
        </div>
        <div v-if="detail.ticket.autoDeleteAt" class="grow">
          <b>Auto-delete</b>
          <small>When the channel is deleted.</small>
          <div class="tline">{{ fullDate(detail.ticket.autoDeleteAt) }}</div>
        </div>
      </div>

      <h2 class="shead csec">Reasons</h2>
      <div class="box gcard gopen">
        <template v-for="(r, i) in REASONS" :key="r.kind">
          <div v-if="i % 2 === 0" class="gpair">
            <div v-for="x in REASONS.slice(i, i + 2)" :key="x.kind" class="grow">
              <b>{{ x.label }}</b>
              <small>{{ x.note }}</small>
              <input v-model="reasonDraft[x.kind]" class="field" maxlength="500" placeholder="None" :aria-label="x.label" @blur="saveReason(x.kind)" @keydown.enter.prevent="saveReason(x.kind)" />
            </div>
          </div>
        </template>
      </div>

      <template v-if="formAnswers.length">
        <h2 class="shead csec">Form answers{{ detail.ticket.formMeta?.title ? ` · ${detail.ticket.formMeta.title}` : '' }}</h2>
        <div class="box gcard gopen">
          <div v-for="[key, val] in formAnswers" :key="key" class="grow">
            <b>{{ detail.ticket.formMeta?.fields?.[key]?.label || key }}</b>
            <span class="tanswer">{{ val || 'No answer' }}</span>
          </div>
        </div>
      </template>

      <div class="shead spread csec">
        <h2>People with access</h2>
        <div v-if="liveChannel" class="sheadend">
          <button type="button" class="pill sm" @click="openTargetModal('allow')"><Icon name="plus" />Allow</button>
          <button type="button" class="pill sm" @click="openTargetModal('deny')">Deny</button>
          <button type="button" class="pill sm" @click="openTargetModal('trainee')"><Icon name="plus" />Trainee</button>
        </div>
      </div>
      <div class="box gcard gopen">
        <div class="grow">
          <b>Allowed</b>
          <small>Members and roles added to this ticket by hand.</small>
          <div v-if="detail.access.length" class="tpeople">
            <div v-for="a in detail.access" :key="a.id" class="tperson">
              <span v-if="a.user" class="userlink"><img :src="avatarUrl(a.user)" alt="" /><b>{{ a.user.name }}</b></span>
              <span v-else-if="a.role" class="trole"><i v-if="a.role.color" class="pickdot" :style="{ background: hexColor(a.role.color) }" /><b>@{{ a.role.name }}</b></span>
              <span class="m tby">by {{ a.grantedBy?.name ?? 'staff' }}</span>
              <button v-if="liveChannel" type="button" class="rowx" aria-label="Remove access" @click="quickDeny(a.targetId, a.targetType)">×</button>
            </div>
          </div>
          <span v-else class="m tnone">None</span>
        </div>
        <div class="grow">
          <b>Trainees</b>
          <small>Members and roles with trainee permissions on this ticket. Click a permission to take it away.</small>
          <div v-if="detail.trainees.length" class="tpeople">
            <div v-for="tr in detail.trainees" :key="tr.id" class="tperson">
              <span v-if="tr.user" class="userlink"><img :src="avatarUrl(tr.user)" alt="" /><b>{{ tr.user.name }}</b></span>
              <span v-else-if="tr.role" class="trole"><i v-if="tr.role.color" class="pickdot" :style="{ background: hexColor(tr.role.color) }" /><b>@{{ tr.role.name }}</b></span>
              <span class="tby tperms">
                <button v-if="tr.canSpeak" type="button" class="pill sm tperm" :disabled="!liveChannel" @click="revokeTrainee(tr.targetId, tr.targetType, 'speak')">Speak ×</button>
                <button v-if="tr.canClaim" type="button" class="pill sm tperm" :disabled="!liveChannel" @click="revokeTrainee(tr.targetId, tr.targetType, 'claim')">Claim ×</button>
                <button v-if="tr.canClose" type="button" class="pill sm tperm" :disabled="!liveChannel" @click="revokeTrainee(tr.targetId, tr.targetType, 'close')">Close ×</button>
              </span>
              <button v-if="liveChannel" type="button" class="rowx" aria-label="Remove all trainee permissions" @click="revokeTrainee(tr.targetId, tr.targetType, 'all')">×</button>
            </div>
          </div>
          <span v-else class="m tnone">None</span>
        </div>
      </div>

      <h2 class="shead csec">Notes</h2>
      <div class="box gcard gopen">
        <div v-if="detail.notesHidden" class="grow">
          <b>Notes are hidden</b>
          <small>Staff notes are not shown to the person who opened the ticket.</small>
        </div>
        <template v-else>
          <div class="grow">
            <b>Add a note</b>
            <small>Only staff see notes. A ticket holds up to 50.</small>
            <textarea v-model="newNote" class="gtext" rows="3" maxlength="1000" aria-label="New note" style="margin-top: 10px" />
            <div class="gfoot" style="margin-top: 12px">
              <span>{{ newNote.length }}/1000 · {{ detail.notes.length }}/50 notes</span>
              <button type="button" class="pill sm glight" :disabled="actionBusy || !newNote.trim() || detail.notes.length >= 50" @click="addNote">Add note</button>
            </div>
          </div>
          <div v-for="n in detail.notes" :key="n.id" class="grow">
            <div class="crowhead">
              <span class="tnotehead"><span class="userlink"><img :src="avatarUrl(n.author)" alt="" /><b>{{ n.author.name }}</b></span><small>{{ ago(n.createdAt) }}</small></span>
              <button v-if="data.isAdmin || n.author.id === data.userId" type="button" class="rowx" aria-label="Remove note" @click="removeNote(n.id)">×</button>
            </div>
            <span class="tanswer">{{ n.content }}</span>
          </div>
        </template>
      </div>
    </template>
  </div>

  <!-- Action pop-ups -->
  <Modal
    v-if="actionModal"
    :title="
      actionModal.kind === 'closerequest'
        ? 'Send close request'
        : actionModal.kind === 'rename'
          ? 'Rename ticket'
          : actionModal.kind === 'move'
            ? 'Move ticket'
            : `${actionModal.kind[0].toUpperCase()}${actionModal.kind.slice(1)} ticket`
    "
    :action="actionModal.kind === 'delete' ? 'Delete ticket' : 'Confirm'"
    :danger="actionModal.kind === 'delete'"
    :busy="actionBusy"
    :disabled="(actionModal.kind === 'rename' && !actionModal.name.trim()) || (actionModal.kind === 'move' && !actionModal.optionId)"
    @close="actionModal = null"
    @submit="submitActionModal"
  >
    <div v-if="actionModal.kind === 'rename'" class="mfield">
      <label class="mlbl">New channel name</label>
      <input v-model="actionModal.name" class="field" placeholder="refund-{ticket.author.name}" maxlength="100" required />
      <small class="m">Ticket variables such as <code>{ticket.case}</code> work here.</small>
    </div>
    <template v-else-if="actionModal.kind === 'move'">
      <div class="mfield">
        <label class="mlbl">Option</label>
        <Pick v-model="actionModal.optionId" :options="activeMoveOptions" placeholder="Pick an option" search="Search options" label="Option" />
      </div>
      <div class="mfield">
        <label class="mlbl">Reason</label>
        <input v-model="actionModal.reason" class="field" placeholder="Optional" maxlength="500" />
      </div>
    </template>
    <template v-else-if="actionModal.kind === 'closerequest'">
      <div class="mfield">
        <label class="mlbl">Close after</label>
        <input v-model="actionModal.time" class="field" placeholder="24h, from 10m to 30d. Blank waits for the creator." maxlength="20" />
      </div>
      <div class="mfield">
        <label class="mlbl">Reason</label>
        <input v-model="actionModal.reason" class="field" placeholder="Optional" maxlength="500" />
      </div>
    </template>
    <template v-else>
      <div class="mfield">
        <label class="mlbl">Reason</label>
        <input v-model="actionModal.reason" class="field" placeholder="Optional" maxlength="500" />
      </div>
      <p v-if="actionModal.kind === 'delete'" class="m">The channel is deleted after the panel's delete delay, and a transcript is saved first.</p>
    </template>
  </Modal>

  <!-- Allow / Deny / Trainee pop-up -->
  <Modal
    v-if="targetModal"
    :title="targetModal.kind === 'trainee' ? 'Grant trainee permissions' : targetModal.kind === 'allow' ? 'Allow access' : 'Deny access'"
    action="Apply"
    :danger="targetModal.kind === 'deny'"
    :busy="actionBusy"
    :disabled="targetModal.targetType === 'user' ? !targetModal.user : !targetModal.roleId"
    @close="targetModal = null"
    @submit="submitTargetModal"
  >
    <div class="mfield">
      <Tabs v-model="targetModal.targetType" :options="[{ key: 'user', label: 'Member' }, { key: 'role', label: 'Role' }]" />
    </div>
    <div v-if="targetModal.targetType === 'user'" class="mfield">
      <label class="mlbl">Member</label>
      <div v-if="targetModal.user" class="mpicked">
        <img :src="avatarUrl(targetModal.user)" alt="" />
        <b>{{ targetModal.user.name }}</b>
        <button type="button" class="rowx" aria-label="Clear" @click="targetModal.user = null">×</button>
      </div>
      <template v-else>
        <input v-model="memberSearch" class="field" placeholder="Search by name or ID" />
        <div v-if="foundMembers.length" class="mlist">
          <button v-for="u in foundMembers" :key="u.id" type="button" class="mopt" @click="targetModal.user = u">
            <img :src="avatarUrl(u)" alt="" /><span>{{ u.name }}</span>
          </button>
        </div>
      </template>
    </div>
    <div v-else class="mfield">
      <label class="mlbl">Role</label>
      <Pick v-model="targetModal.roleId" :options="roleOptions" placeholder="Pick a role" search="Search roles" label="Role" />
    </div>
    <div v-if="targetModal.kind === 'trainee'" class="mfield">
      <label class="mlbl">Permissions</label>
      <Tabs
        v-model="targetModal.permissions"
        :options="[
          { key: 'all', label: 'All' },
          { key: 'speak', label: 'Speak' },
          { key: 'claim', label: 'Claim' },
          { key: 'close', label: 'Close' }
        ]"
      />
    </div>
  </Modal>
</template>

<style scoped>
.grow > .field, .mfield > .field, .mfield .field { flex: none; height: 44px; border-radius: 14px; }
.tfilterbar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.tsearch { flex: 1; min-width: 200px; height: 40px; margin: 0; padding: 0 12px; border-radius: 12px; background: var(--fill); box-shadow: var(--ring-raised); }
.tsearch input { font-size: 14px; }
.tcell { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.tcell small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tpager { display: flex; justify-content: center; padding: 14px 0 6px; }
.tdetailhead { margin-top: 18px; }
.tdetailhead small { display: flex; align-items: center; gap: 6px; }
.tdetailhead .cbadge { font-size: 13px; }
.tactionbar { display: flex; flex-wrap: wrap; gap: 8px; padding: 14px 0 4px; border-bottom: 0; }
.tline { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-top: 10px; font-size: 14px; }
.tanswer { margin-top: 8px; font-size: 14px; white-space: pre-wrap; overflow-wrap: anywhere; color: var(--ink2); }
.tnone { margin-top: 8px; }
.tpeople { display: flex; flex-direction: column; gap: 8px; margin-top: 10px; }
.tperson { display: flex; align-items: center; gap: 12px; padding: 8px 8px 8px 14px; border-radius: 14px; background: var(--fill); box-shadow: var(--ring-raised); min-height: 52px; }
.tby { margin-left: auto; font-size: 13px; }
.tperms { display: flex; gap: 6px; flex-wrap: wrap; justify-content: flex-end; }
.tperm { height: 30px; padding: 0 10px; font-size: 12.5px; }
.tnotehead { flex-direction: row !important; align-items: center; gap: 10px !important; }
@media (max-width: 760px) {
  .tperson { flex-wrap: wrap; }
  .tby { margin-left: 0; }
}
</style>
