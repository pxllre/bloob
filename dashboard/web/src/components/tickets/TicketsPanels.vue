<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { toast } from '../../toast.ts'
import Icon from '../Icon.vue'
import Modal from '../Modal.vue'
import Pick, { type PickOption } from '../Pick.vue'
import Select from '../Select.vue'
import Tabs from '../Tabs.vue'
import TicketScriptEditor from './TicketScriptEditor.vue'
import { formatDuration, ticketError, type TicketCallFn, type TicketPanel, type TicketsBootstrap } from './types.ts'

const props = defineProps<{
  guild: { id: string; name: string }
  data: TicketsBootstrap
  call: TicketCallFn
}>()

const emit = defineEmits<{
  reload: []
  openOptions: [panelId: number]
}>()

const selectedId = ref<number | null>(props.data.panels[0]?.id ?? null)
watch(
  () => props.data.panels,
  (list) => {
    if (!list.length) selectedId.value = null
    else if (!list.some((p) => p.id === selectedId.value)) selectedId.value = list[0].id
  },
  { immediate: true }
)

const panel = computed<TicketPanel | null>(() => props.data.panels.find((p) => p.id === selectedId.value) ?? null)
const panelSub = ref<'behavior' | 'categories' | 'display' | 'messages'>('behavior')
const msgKind = ref<'panel' | 'log' | 'autodelete'>('panel')

const channelOptions = computed<PickOption[]>(() => [
  { key: '', label: 'Not set' },
  ...props.data.channels.map((c) => ({ key: c.id, label: `#${c.name}` }))
])
const categoryOptions = computed<PickOption[]>(() => [
  { key: '', label: 'Not set' },
  ...props.data.categories.map((c) => ({ key: c.id, label: c.name }))
])
const logChannelOptions = computed<PickOption[]>(() => [
  { key: '', label: "Server's log channel" },
  ...props.data.logChannels.map((c) => ({ key: c.id, label: `#${c.name}`, meta: c.thread ? 'Thread' : undefined }))
])
const modeOptions = [
  { key: 'button', label: 'Buttons' },
  { key: 'dropdown', label: 'Dropdown' }
]
const kindOptions = [
  { key: 'panel', label: 'Panel message' },
  { key: 'log', label: 'Log message' },
  { key: 'autodelete', label: 'Auto-delete message' }
]

const channelName = (id: string | null) =>
  props.data.logChannels.find((c) => c.id === id)?.name ?? props.data.channels.find((c) => c.id === id)?.name ?? 'deleted-channel'

// Text drafts, reset whenever another panel is picked
const draft = ref({ name: '', deleteDelay: '', maximumOpen: '', channelNameFormat: '', casePadding: '', dropdownPlaceholder: '', panelMessage: '', logMessage: '', autoDeleteMessage: '' })
function syncDraft(p: TicketPanel | null) {
  if (!p) return
  draft.value = {
    name: p.name,
    deleteDelay: formatDuration(p.deleteDelay),
    maximumOpen: String(p.maximumOpen),
    channelNameFormat: p.channelNameFormat || 'case',
    casePadding: String(p.casePadding),
    dropdownPlaceholder: p.dropdownPlaceholder ?? '',
    panelMessage: p.panelMessage ?? '',
    logMessage: p.logMessage ?? '',
    autoDeleteMessage: p.autoDeleteMessage ?? ''
  }
}
watch(() => panel.value?.id, () => syncDraft(panel.value), { immediate: true })

// Saves one change, applies it to the page's data, and reloads only when the server works something out itself
async function save(patch: Record<string, unknown>, message: string, local?: Partial<TicketPanel>, reload = false) {
  const p = panel.value
  if (!p) return false
  const { ok, out } = await props.call(`/panels/${p.id}`, 'PUT', patch)
  if (!ok) {
    toast.error("Couldn't save", ticketError(out))
    syncDraft(p)
    return false
  }
  toast.success('Saved', message)
  if (local) Object.assign(p, local)
  if (reload || out?.modeSwitched) emit('reload')
  return true
}

function saveName() {
  const v = draft.value.name.trim()
  if (v === panel.value?.name) return
  save({ name: v }, 'Panel name updated.', { name: v }, true)
}
function saveDelay() {
  const v = draft.value.deleteDelay.trim() || '0s'
  if (v === formatDuration(panel.value?.deleteDelay)) return
  save({ deleteDelay: v }, 'Delete delay updated.', undefined, true)
}
function saveMax() {
  const n = Number(draft.value.maximumOpen)
  if (n === panel.value?.maximumOpen) return
  save({ maximumOpen: n }, 'Open ticket limit updated.', Number.isInteger(n) ? { maximumOpen: n } : undefined)
}
function saveFormat() {
  const v = draft.value.channelNameFormat.trim() || 'case'
  if (v === panel.value?.channelNameFormat) return
  save({ channelNameFormat: v }, 'Channel name format updated.', { channelNameFormat: v })
}
function savePadding() {
  const n = Number(draft.value.casePadding)
  if (n === panel.value?.casePadding) return
  save({ casePadding: n }, 'Case padding updated.', Number.isInteger(n) ? { casePadding: n } : undefined)
}
function savePlaceholder() {
  const v = draft.value.dropdownPlaceholder.trim()
  if (v === (panel.value?.dropdownPlaceholder ?? '')) return
  save({ dropdownPlaceholder: v || null }, 'Dropdown placeholder updated.', { dropdownPlaceholder: v || null })
}
function saveSwitch(key: 'autoPinControls' | 'claimsEnabled' | 'staffBypassLimit' | 'logPingRoles', message: string) {
  const next = !panel.value![key]
  save({ [key]: next }, message, { [key]: next })
}
function saveId(key: 'defaultCategoryId' | 'overflowCategoryId' | 'logChannelId' | 'channelId', v: string, message: string) {
  save({ [key]: v || null }, message, { [key]: v || null })
}
function saveMode(v: string) {
  if (v === panel.value?.mode) return
  save({ mode: v }, 'Tickets mode updated.', { mode: v as 'button' | 'dropdown' }, true)
}

const msgField = { panel: 'panelMessage', log: 'logMessage', autodelete: 'autoDeleteMessage' } as const
const msgDraft = computed({
  get: () => draft.value[msgField[msgKind.value]],
  set: (v: string) => (draft.value[msgField[msgKind.value]] = v)
})
const msgText = { panel: 'Panel message updated.', log: 'Log message updated.', autodelete: 'Auto-delete message updated.' }
function saveMessage(useDefault = false) {
  const key = msgField[msgKind.value]
  if (useDefault) draft.value[key] = ''
  const v = draft.value[key].trim() || null
  save({ [key]: v }, useDefault ? 'Back to the default message.' : msgText[msgKind.value], { [key]: v })
}

const previewing = ref(false)
async function previewCurrent() {
  if (!panel.value) return
  previewing.value = true
  const kind = msgKind.value === 'autodelete' ? 'panel_autodelete' : msgKind.value
  const { ok, out } = await props.call('/preview', 'POST', {
    kind,
    message: msgDraft.value.trim() || null,
    panelId: panel.value.id
  })
  previewing.value = false
  if (!ok) return toast.error("Couldn't send preview", ticketError(out))
  toast.success('Preview sent', 'Check your DMs from bloob.')
}

const busy = ref(false)
// ---- Create panel modal ----
const creating = ref<{ name: string; channelId: string; mode: 'button' | 'dropdown' } | null>(null)
async function submitCreate() {
  if (!creating.value) return
  busy.value = true
  const { ok, out } = await props.call('/panels', 'POST', {
    name: creating.value.name.trim(),
    channelId: creating.value.channelId || null,
    mode: creating.value.mode
  })
  busy.value = false
  if (!ok) return toast.error("Couldn't create panel", ticketError(out))
  creating.value = null
  if (out?.id) selectedId.value = Number(out.id)
  toast.success('Created', 'Panel created. Add options and send it to a channel.')
  emit('reload')
}

// ---- Send / Resend panel modal (/ticket resend) ----
const sending = ref<{ channelId: string } | null>(null)
function openSend() {
  if (!panel.value) return
  sending.value = { channelId: panel.value.channelId ?? props.data.channels[0]?.id ?? '' }
}
async function submitSend() {
  if (!panel.value || !sending.value?.channelId) return
  busy.value = true
  const { ok, out } = await props.call(`/panels/${panel.value.id}/send`, 'POST', { channelId: sending.value.channelId })
  busy.value = false
  if (!ok) return toast.error("Couldn't send panel", ticketError(out))
  sending.value = null
  toast.success('Sent', `Posted ${panel.value.name} in #${out?.channel ?? channelName(out?.channelId)}.`)
  emit('reload')
}

// ---- Delete panel modal ----
const deleting = ref<TicketPanel | null>(null)
async function confirmDelete() {
  if (!deleting.value) return
  const target = deleting.value
  busy.value = true
  const { ok, out } = await props.call(`/panels/${target.id}`, 'DELETE')
  busy.value = false
  if (!ok) return toast.error("Couldn't remove panel", ticketError(out))
  deleting.value = null
  toast.success('Removed', `Panel ${target.name} removed.`)
  emit('reload')
}

const activeOptionsCount = (pid: number) => props.data.options.filter((o) => o.panelId === pid && o.active).length
const jumpUrl = (p: TicketPanel) => `https://discord.com/channels/${props.guild.id}/${p.channelId}/${p.messageId}`
</script>

<template>
  <div class="shead spread">
    <h2>Ticket panels <span class="hcount">{{ data.panels.length }}/15</span></h2>
    <button type="button" class="pill sm light" :disabled="data.panels.length >= 15" @click="creating = { name: '', channelId: data.channels[0]?.id ?? '', mode: 'button' }">
      <Icon name="plus" />Add panel
    </button>
  </div>

  <div v-if="!data.panels.length" class="box empty">
    <span class="eicon"><Icon name="ticket" /></span>
    <strong>No ticket panels yet</strong>
    <p class="m">Create a panel to post buttons or a dropdown where members can open tickets.</p>
  </div>

  <template v-else>
    <div class="tliststrip">
      <button v-for="p in data.panels" :key="p.id" type="button" class="tpillcard" :class="{ on: p.id === selectedId }" @click="selectedId = p.id">
        <b>{{ p.name }}</b>
        <span class="m">{{ p.mode === 'dropdown' ? 'Dropdown' : 'Buttons' }} · {{ activeOptionsCount(p.id) }} option{{ activeOptionsCount(p.id) === 1 ? '' : 's' }}</span>
      </button>
    </div>

    <template v-if="panel">
      <div class="crowhead csec">
        <span>
          <b class="ttitle">{{ panel.name }} <span class="cbadge soft">{{ panel.mode === 'dropdown' ? 'Dropdown' : 'Buttons' }}</span></b>
          <small class="m">
            <template v-if="panel.channelId && panel.messageId">
              Posted in #{{ channelName(panel.channelId) }} ·
              <a :href="jumpUrl(panel)" target="_blank" rel="noopener" class="tlink">Open message</a>
            </template>
            <template v-else>Not posted yet</template>
          </small>
        </span>
        <div class="tacts">
          <button type="button" class="pill sm" @click="emit('openOptions', panel.id)">Options</button>
          <button type="button" class="pill sm" @click="openSend">{{ panel.messageId ? 'Resend' : 'Send' }}</button>
          <button type="button" class="pill sm dangerpill" @click="deleting = panel">Remove</button>
        </div>
      </div>

      <div class="csubtabs"><Tabs v-model="panelSub" :options="[{ key: 'behavior', label: 'Behavior' }, { key: 'categories', label: 'Categories' }, { key: 'display', label: 'Display' }, { key: 'messages', label: 'Messages' }]" /></div>

      <div v-if="panelSub === 'behavior'" class="box gcard gopen">
        <div class="gpair">
          <div class="grow">
            <b>Delete delay</b>
            <small>How long to wait before a deleted ticket's channel goes. 0s to 1h.</small>
            <input v-model="draft.deleteDelay" class="field" placeholder="10s" maxlength="10" aria-label="Delete delay" @blur="saveDelay" @keydown.enter="($event.target as HTMLInputElement).blur()" />
          </div>
          <div class="grow">
            <b>Max open tickets</b>
            <small>How many tickets one member can have open here. 1 to 25.</small>
            <span class="gnum"><input v-model="draft.maximumOpen" class="field" inputmode="numeric" maxlength="2" aria-label="Max open tickets" @blur="saveMax" @keydown.enter="($event.target as HTMLInputElement).blur()" /> tickets</span>
          </div>
        </div>
        <div class="grow gline">
          <span><b>Auto-pin controls</b><small>Pin the controls message when a ticket opens.</small></span>
          <button type="button" role="switch" class="switch" :aria-checked="panel.autoPinControls" aria-label="Auto-pin controls" @click="saveSwitch('autoPinControls', panel.autoPinControls ? 'Controls are no longer pinned.' : 'Controls are pinned.')" />
        </div>
        <div class="grow gline">
          <span><b>Claims enabled</b><small>Staff can claim tickets from this panel.</small></span>
          <button type="button" role="switch" class="switch" :aria-checked="panel.claimsEnabled" aria-label="Claims enabled" @click="saveSwitch('claimsEnabled', panel.claimsEnabled ? 'Claims turned off.' : 'Claims turned on.')" />
        </div>
        <div class="grow gline">
          <span><b>Support ticket limit bypass</b><small>Staff roles ignore the open ticket limit.</small></span>
          <button type="button" role="switch" class="switch" :aria-checked="panel.staffBypassLimit" aria-label="Support ticket limit bypass" @click="saveSwitch('staffBypassLimit', panel.staffBypassLimit ? 'Staff follow the limit.' : 'Staff bypass the limit.')" />
        </div>
      </div>

      <div v-else-if="panelSub === 'categories'" class="box gcard gopen">
        <div class="grow">
          <b>Default category</b>
          <small>Where new tickets from this panel are created.</small>
          <Pick :model-value="panel.defaultCategoryId ?? ''" :options="categoryOptions" placeholder="Not set" search="Search categories" label="Default category" class="gsel" @update:model-value="saveId('defaultCategoryId', $event as string, 'Default category updated.')" />
        </div>
        <div class="grow">
          <b>Overflow category</b>
          <small>Used when the default category is full. Options can set their own.</small>
          <Pick :model-value="panel.overflowCategoryId ?? ''" :options="categoryOptions" placeholder="Not set" search="Search categories" label="Overflow category" class="gsel" @update:model-value="saveId('overflowCategoryId', $event as string, 'Overflow category updated.')" />
        </div>
      </div>

      <div v-else-if="panelSub === 'display'" class="box gcard gopen">
        <div class="grow">
          <b>Panel name</b>
          <small>Shown in commands and logs.</small>
          <input v-model="draft.name" class="field" maxlength="100" aria-label="Panel name" @blur="saveName" @keydown.enter="($event.target as HTMLInputElement).blur()" />
        </div>
        <div class="grow">
          <b>Post channel</b>
          <small>Where the panel message goes. Resend the panel to move it.</small>
          <Pick :model-value="panel.channelId ?? ''" :options="channelOptions" placeholder="Not set" search="Search channels" label="Post channel" class="gsel" @update:model-value="saveId('channelId', $event as string, 'Post channel updated.')" />
        </div>
        <div class="grow">
          <b>Tickets mode</b>
          <small>Buttons or a dropdown. Each mode keeps its own options. Resend the panel to show the change.</small>
          <Select :model-value="panel.mode" :options="modeOptions" label="Tickets mode" class="gsel" @update:model-value="saveMode($event as string)" />
        </div>
        <div v-if="panel.mode === 'dropdown'" class="grow">
          <b>Dropdown placeholder</b>
          <small>Text on the closed dropdown. Resend the panel to show the change.</small>
          <input v-model="draft.dropdownPlaceholder" class="field" placeholder="Select a ticket type..." maxlength="150" aria-label="Dropdown placeholder" @blur="savePlaceholder" @keydown.enter="($event.target as HTMLInputElement).blur()" />
        </div>
        <div class="gpair">
          <div class="grow">
            <b>Channel name format</b>
            <small><code>case</code>, <code>username</code>, <code>display</code> or a template.</small>
            <input v-model="draft.channelNameFormat" class="field" placeholder="case" maxlength="100" aria-label="Channel name format" @blur="saveFormat" @keydown.enter="($event.target as HTMLInputElement).blur()" />
          </div>
          <div class="grow">
            <b>Case padding</b>
            <small>Zeros in case numbers: 4 makes <code>0007</code>. 0 to 10.</small>
            <input v-model="draft.casePadding" class="field" inputmode="numeric" maxlength="2" aria-label="Case padding" @blur="savePadding" @keydown.enter="($event.target as HTMLInputElement).blur()" />
          </div>
        </div>
      </div>

      <div v-else class="box gcard gopen">
        <div class="grow">
          <b>Message</b>
          <small>Pick which message to edit. Blank uses bloob's default.</small>
          <Select v-model="msgKind" :options="kindOptions" label="Message" class="gsel" />
        </div>
        <template v-if="msgKind === 'log'">
          <div class="grow">
            <b>Log channel</b>
            <small>Where this panel's close and delete logs go.</small>
            <Pick :model-value="panel.logChannelId ?? ''" :options="logChannelOptions" placeholder="Server's log channel" search="Search channels or threads" label="Log channel" class="gsel" @update:model-value="saveId('logChannelId', $event as string, 'Log channel updated.')" />
          </div>
          <div class="grow gline">
            <span><b>Ping roles in the log message</b><small>Role mentions in the log message really ping.</small></span>
            <button type="button" role="switch" class="switch" :aria-checked="panel.logPingRoles" aria-label="Ping roles in the log message" @click="saveSwitch('logPingRoles', panel.logPingRoles ? 'Log roles no longer ping.' : 'Log roles ping.')" />
          </div>
        </template>
        <div class="grow">
          <b>{{ kindOptions.find((k) => k.key === msgKind)?.label }}</b>
          <small v-if="msgKind === 'panel'">Posted with the buttons or dropdown. Resend the panel to show the change. <code>{controls}</code> places them in a container.</small>
          <small v-else-if="msgKind === 'log'">Posted when a ticket closes or is deleted. Can use <code>{ticket.transcript.url}</code> and <code>{ticket.notes}</code>.</small>
          <small v-else>Sent when a closed ticket's delete timer starts, for options without their own.</small>
          <TicketScriptEditor
            :key="msgKind"
            v-model="msgDraft"
            :default-text="data.defaults.messages[msgKind === 'autodelete' ? 'autodelete' : msgKind]"
            :allow-controls="msgKind === 'panel'"
            :allow-notes="msgKind === 'log'"
            :previewing="previewing"
            :label="kindOptions.find((k) => k.key === msgKind)?.label"
            @preview="previewCurrent"
          />
          <div class="gfoot">
            <span />
            <button type="button" class="pill sm" @click="saveMessage(true)">Use default</button>
            <button type="button" class="pill sm glight" @click="saveMessage()">Save</button>
          </div>
        </div>
      </div>
    </template>
  </template>

  <!-- Create panel modal -->
  <Modal
    v-if="creating"
    title="Add ticket panel"
    sub="Create a new panel (up to 15 per server)."
    action="Create panel"
    :busy="busy"
    :disabled="!creating.name.trim()"
    @close="creating = null"
    @submit="submitCreate"
  >
    <div class="mfield">
      <label class="mlbl">Panel name</label>
      <input v-model="creating.name" class="field" placeholder="Support" maxlength="100" required />
    </div>
    <div class="mfield">
      <label class="mlbl">Target channel</label>
      <Pick v-model="creating.channelId" :options="channelOptions" placeholder="Pick a channel" search="Search channels" label="Panel channel" />
    </div>
    <div class="mfield">
      <label class="mlbl">Mode</label>
      <div class="tseg">
        <button type="button" class="pill sm" :class="{ light: creating.mode === 'button' }" @click="creating.mode = 'button'">Buttons</button>
        <button type="button" class="pill sm" :class="{ light: creating.mode === 'dropdown' }" @click="creating.mode = 'dropdown'">Dropdown</button>
      </div>
    </div>
  </Modal>

  <!-- Send / resend panel modal -->
  <Modal
    v-if="sending && panel"
    :title="panel.messageId ? `Resend ${panel.name}` : `Send ${panel.name}`"
    sub="Posts the panel message with its active options and deletes any previous panel message."
    :action="panel.messageId ? 'Resend panel' : 'Send panel'"
    :busy="busy"
    :disabled="!sending.channelId"
    @close="sending = null"
    @submit="submitSend"
  >
    <div class="mfield">
      <label class="mlbl">Destination channel</label>
      <Pick
        v-model="sending.channelId"
        :options="data.channels.map((c) => ({ key: c.id, label: `#${c.name}` }))"
        placeholder="Pick a channel"
        search="Search channels"
        label="Destination channel"
      />
    </div>
  </Modal>

  <!-- Delete panel modal -->
  <Modal
    v-if="deleting"
    :title="`Delete ${deleting.name}?`"
    :sub="`This permanently deletes the panel and its ${data.options.filter((o) => o.panelId === deleting!.id).length} option(s). Existing tickets stay intact.`"
    action="Delete panel"
    danger
    :busy="busy"
    @close="deleting = null"
    @submit="confirmDelete"
  >
    <p class="m">You can't undo this action.</p>
  </Modal>
</template>

<style scoped>
.csubtabs { margin: 16px 0 14px; }
.grow > .field, .grow > .gnum, .grow > .gsel { flex-shrink: 0; }
.ttitle { display: inline-flex; align-items: center; gap: 8px; flex-wrap: wrap; }
</style>
