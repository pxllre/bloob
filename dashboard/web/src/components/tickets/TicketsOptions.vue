<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { toast } from '../../toast.ts'
import Icon from '../Icon.vue'
import Modal from '../Modal.vue'
import Pick, { type PickOption } from '../Pick.vue'
import Select from '../Select.vue'
import Tabs from '../Tabs.vue'
import TicketScriptEditor from './TicketScriptEditor.vue'
import {
  BUTTON_STYLE_OPTIONS,
  TICKET_PERMISSIONS,
  formatDuration,
  hexColor,
  ticketError,
  type ButtonConfig,
  type ButtonStyle,
  type TicketCallFn,
  type TicketOption,
  type TicketOptionMessages,
  type TicketPanel,
  type TicketsBootstrap
} from './types.ts'

const props = defineProps<{
  guild: { id: string; name: string }
  data: TicketsBootstrap
  call: TicketCallFn
  initialPanelId?: number | null
}>()

const emit = defineEmits<{ reload: [] }>()

const panelId = ref<number | null>(props.initialPanelId ?? props.data.panels[0]?.id ?? null)
watch(
  () => props.initialPanelId,
  (v) => {
    if (v && props.data.panels.some((p) => p.id === v)) panelId.value = v
  }
)
watch(
  () => props.data.panels,
  (list) => {
    if (!list.length) panelId.value = null
    else if (!list.some((p) => p.id === panelId.value)) panelId.value = list[0].id
  },
  { immediate: true }
)

const panel = computed<TicketPanel | null>(() => props.data.panels.find((p) => p.id === panelId.value) ?? null)
const panelKey = computed({
  get: () => String(panelId.value ?? ''),
  set: (v: string | string[]) => (panelId.value = Number(v))
})
const panelPickOptions = computed<PickOption[]>(() => props.data.panels.map((p) => ({ key: String(p.id), label: p.name })))
const panelOptions = computed(() => props.data.options.filter((o) => o.panelId === panelId.value))
const activeOptions = computed(() => panelOptions.value.filter((o) => o.active))
const standbyOptions = computed(() => panelOptions.value.filter((o) => !o.active))

const selectedOptionId = ref<number | null>(null)
watch(
  panelOptions,
  (list) => {
    if (!list.length) selectedOptionId.value = null
    else if (!list.some((o) => o.id === selectedOptionId.value)) selectedOptionId.value = (list.find((o) => o.active) ?? list[0]).id
  },
  { immediate: true }
)

const option = computed<TicketOption | null>(() => panelOptions.value.find((o) => o.id === selectedOptionId.value) ?? null)
const optionMode = computed<'button' | 'dropdown'>(() => {
  if (!panel.value || !option.value) return 'button'
  if (option.value.active) return panel.value.mode
  return panel.value.mode === 'button' ? 'dropdown' : 'button'
})
const inThread = computed(() => Boolean(option.value?.threadMode))

type Section = 'style' | 'buttons' | 'channels' | 'permissions' | 'messages' | 'automations'
const section = ref<Section>('style')
const SECTIONS: { key: Section; label: string }[] = [
  { key: 'style', label: 'Style' },
  { key: 'buttons', label: 'Buttons' },
  { key: 'channels', label: 'Channels' },
  { key: 'permissions', label: 'Permissions' },
  { key: 'messages', label: 'Messages' },
  { key: 'automations', label: 'Automations' }
]

const rolePickOptions = computed<PickOption[]>(() =>
  props.data.roles.map((r) => ({ key: r.id, label: r.name, color: hexColor(r.color) }))
)
const categoryPickOptions = computed<PickOption[]>(() => [
  { key: '', label: 'None' },
  ...props.data.categories.map((c) => ({ key: c.id, label: c.name }))
])
const threadPickOptions = computed<PickOption[]>(() => props.data.channels.filter((c) => !c.news).map((c) => ({ key: c.id, label: `#${c.name}` })))
const formPickOptions = computed<PickOption[]>(() => [
  { key: '', label: 'No form' },
  ...props.data.forms.map((f) => ({ key: String(f.id), label: f.name, meta: f.enabled ? f.title : 'Disabled' }))
])

const attachedFormVars = computed<string[]>(() => {
  if (!option.value?.formId) return []
  const form = props.data.forms.find((f) => f.id === option.value?.formId)
  if (!form) return []
  return form.fields.flatMap((f) => [
    `ticket.form.field.${f.fieldKey}`,
    `ticket.form.field.${f.fieldKey}.raw`,
    `ticket.form.field.${f.fieldKey}.label`
  ])
})

// ---- Saving: every change saves on its own and updates the local option ----
async function put(body: Record<string, unknown>, message: string): Promise<boolean> {
  if (!option.value) return false
  const { ok, out } = await props.call(`/options/${option.value.id}`, 'PUT', body)
  if (!ok) {
    toast.error("Couldn't save", ticketError(out))
    return false
  }
  toast.success('Saved', message)
  return true
}

async function save(patch: Partial<TicketOption>, message: string) {
  const o = option.value
  if (!o) return false
  const ok = await put(patch, message)
  if (ok) Object.assign(o, patch)
  return ok
}

async function saveMsg(patch: Partial<TicketOptionMessages>, message: string) {
  const o = option.value
  if (!o) return false
  const ok = await put({ messages: patch }, message)
  if (ok) Object.assign(o.messages, patch)
  return ok
}

type BtnKey = 'claim' | 'close' | 'delete' | 'keep_open' | 'reopen'
async function saveBtn(key: BtnKey, patch: Partial<ButtonConfig>, message: string) {
  const o = option.value
  if (!o) return
  const ok = await put({ buttons: { [key]: patch } }, message)
  if (!ok) return
  const def = props.data.defaults.buttons[key]
  const next = { ...patch }
  if (next.label !== undefined && !next.label) next.label = def?.label ?? ''
  if (next.emoji !== undefined && !next.emoji) next.emoji = def?.emoji ?? ''
  Object.assign(o.buttons[key], next)
}

type BoolKey = {
  [K in keyof TicketOption]: TicketOption[K] extends boolean ? K : never
}[keyof TicketOption]
const flip = (key: BoolKey, message: string) => save({ [key]: !option.value![key] }, message)

type ListKey = 'requiredRoles' | 'supportRoles' | 'traineeRoles' | 'memberPermissions' | 'supportPermissions' | 'traineePermissions'
const setList = (key: ListKey, v: string | string[], message: string) => save({ [key]: Array.isArray(v) ? v : [v] }, message)
function togglePerm(key: ListKey, perm: string) {
  const list = option.value![key]
  setList(key, list.includes(perm) ? list.filter((p) => p !== perm) : [...list, perm], 'Ticket permissions updated.')
}

type TextKey = 'label' | 'emoji' | 'description' | 'channelNameFormat' | 'claimRenameTemplate' | 'closeRenameTemplate'
// Text boxes save on blur and Enter, only when the value changed
async function commitText(key: TextKey, e: Event, message: string) {
  const el = e.target as HTMLInputElement
  const o = option.value
  if (!o) return
  const value = el.value.trim()
  const current = o[key] ?? ''
  if (value === current) return
  if (key === 'label' && !value) {
    toast.error("Couldn't save", ticketError({ error: 'bad_option_label' }))
    el.value = current
    return
  }
  const ok = await save({ [key]: key === 'label' ? value : value || null }, message)
  if (!ok) el.value = current
}

async function commitBtnText(key: BtnKey, field: 'label' | 'emoji', e: Event) {
  const el = e.target as HTMLInputElement
  const value = el.value.trim()
  if (value === option.value!.buttons[key][field]) return
  await saveBtn(key, { [field]: value }, 'Button updated.')
  el.value = option.value!.buttons[key][field]
}

async function setForm(v: string | string[]) {
  await save({ formId: v ? Number(v) : null }, 'Intake form updated.')
}
const setCategory = (key: 'categoryId' | 'claimCategoryId' | 'closeCategoryId', v: string | string[]) =>
  save({ [key]: (v as string) || null }, 'Category updated.')

// ---- Thread Mode ----
async function toggleThreadMode() {
  const o = option.value
  if (!o) return
  if (!o.threadMode && !o.threadChannelId) return toast.error("Couldn't save", ticketError({ error: 'thread_channel_required' }))
  await save({ threadMode: !o.threadMode }, o.threadMode ? 'Thread Mode is off.' : 'Thread Mode is on.')
}

// ---- Resend panel ----
const resending = ref(false)
async function resendPanel() {
  const p = panel.value
  if (!p?.channelId) return toast.error("Couldn't send panel", 'Send the panel to a channel from the Panels tab first.')
  resending.value = true
  const { ok, out } = await props.call(`/panels/${p.id}/send`, 'POST', { channelId: p.channelId })
  resending.value = false
  if (!ok) return toast.error("Couldn't send panel", ticketError(out))
  toast.success('Sent', `${p.name} was posted again.`)
  emit('reload')
}

// ---- Messages ----
type MsgKind = 'greeting' | 'claim' | 'move' | 'close' | 'reopen' | 'closerequest' | 'reqroles'
const MESSAGES: { key: MsgKind; label: string; desc: string; dm?: boolean }[] = [
  { key: 'greeting', label: 'Greeting', desc: 'Sent when a ticket opens.', dm: true },
  { key: 'claim', label: 'Claim', desc: 'Sent when staff claims the ticket.' },
  { key: 'move', label: 'Move', desc: 'Sent when the ticket is moved to this option.' },
  { key: 'close', label: 'Close', desc: 'Sent when the ticket is closed.', dm: true },
  { key: 'reopen', label: 'Reopen', desc: 'Sent when a closed ticket is reopened.', dm: true },
  { key: 'closerequest', label: 'Close request', desc: 'Sent by /ticket closerequest.' },
  { key: 'reqroles', label: 'Required roles', desc: 'Shown to members who lack the required roles.' }
]
const msgKind = ref<MsgKind>('greeting')
const msgMeta = computed(() => MESSAGES.find((m) => m.key === msgKind.value)!)
const msgSelect = MESSAGES.map((m) => ({ key: m.key, label: m.label }))

const draft = reactive<Record<string, string>>({})
const AUTO_KEYS = ['inactivity', 'autoclose', 'autodelete'] as const
type AutoKind = (typeof AUTO_KEYS)[number]
const time = reactive<Record<AutoKind, string>>({ inactivity: '', autoclose: '', autodelete: '' })

watch(
  () => option.value?.id,
  () => {
    const m = option.value?.messages as Record<string, unknown> | undefined
    if (!m) return
    for (const [k, v] of Object.entries(m)) if (typeof v === 'string' || v === null) draft[k] = v ?? ''
  },
  { immediate: true }
)
watch(
  () => [option.value?.id, option.value?.inactivityTime, option.value?.autoCloseAfter, option.value?.autoDeleteAfterClose],
  () => {
    const o = option.value
    if (!o) return
    time.inactivity = formatDuration(o.inactivityTime)
    time.autoclose = formatDuration(o.autoCloseAfter)
    time.autodelete = formatDuration(o.autoDeleteAfterClose)
  },
  { immediate: true }
)

const hasPing = (k: string) => option.value?.messages.pingRoles.includes(k) ?? false
function togglePing(k: string) {
  const list = option.value!.messages.pingRoles
  saveMsg({ pingRoles: list.includes(k) ? list.filter((x) => x !== k) : [...list, k] }, 'Role pings updated.')
}

const dmSendKey = (k: MsgKind) => `${k}DmSend` as 'greetingDmSend' | 'closeDmSend' | 'reopenDmSend'
const dmKey = (k: MsgKind) => `${k}Dm` as 'greetingDm' | 'closeDm' | 'reopenDm'

async function saveMessage() {
  const k = msgKind.value
  const patch: Record<string, string | null> = { [k]: draft[k].trim() || null }
  if (msgMeta.value.dm) patch[dmKey(k)] = draft[dmKey(k)].trim() || null
  await saveMsg(patch, `${msgMeta.value.label} message updated.`)
}
async function useDefault() {
  const k = msgKind.value
  draft[k] = ''
  await saveMsg({ [k]: null }, `${msgMeta.value.label} message reset to the default.`)
}

const previewing = ref(false)
async function previewMessage(kind: string, message: string) {
  if (!option.value || !panel.value) return
  previewing.value = true
  const { ok, out } = await props.call('/preview', 'POST', {
    kind,
    message: message.trim() || null,
    panelId: panel.value.id,
    optionId: option.value.id
  })
  previewing.value = false
  if (!ok) return toast.error("Couldn't send preview", ticketError(out))
  toast.success('Preview sent', 'Check your DMs from bloob.')
}

// ---- Automations: times are parsed by the server, so reload after saving one ----
const TIMER: Record<AutoKind, { field: 'inactivityTime' | 'autoCloseAfter' | 'autoDeleteAfterClose'; enabled: 'inactivityEnabled' | 'autocloseEnabled' | 'autodeleteEnabled'; label: string }> = {
  inactivity: { field: 'inactivityTime', enabled: 'inactivityEnabled', label: 'Inactivity reminder' },
  autoclose: { field: 'autoCloseAfter', enabled: 'autocloseEnabled', label: 'Auto-close' },
  autodelete: { field: 'autoDeleteAfterClose', enabled: 'autodeleteEnabled', label: 'Auto-delete' }
}
async function commitTime(k: AutoKind) {
  const o = option.value
  if (!o) return
  const t = TIMER[k]
  const value = time[k].trim()
  if (value === formatDuration(o[t.field])) return
  if (!(await put({ [t.field]: value || null }, `${t.label} time updated.`))) {
    time[k] = formatDuration(o[t.field])
    return
  }
  emit('reload')
}
async function toggleAuto(k: AutoKind) {
  const o = option.value
  if (!o) return
  const t = TIMER[k]
  const on = !o.messages[t.enabled]
  const value = time[k].trim()
  if (k === 'inactivity') {
    // no enable box in the bot: a time turns it on, no time turns it off
    if (on && !value) return toast.error("Couldn't save", ticketError({ error: 'need_timer' }))
    if (await put({ inactivityTime: on ? value : null }, `${t.label} is ${on ? 'on' : 'off'}.`)) emit('reload')
    return
  }
  if (on && !value) return toast.error("Couldn't save", ticketError({ error: 'need_timer' }))
  const body: Record<string, unknown> = { messages: { [t.enabled]: on } }
  if (on && value !== formatDuration(o[t.field])) body[t.field] = value
  if (await put(body, `${t.label} is ${on ? 'on' : 'off'}.`)) {
    o.messages[t.enabled] = on
    if (body[t.field]) emit('reload')
  }
}
const onceKey = (k: AutoKind) => (k === 'autoclose' ? 'autocloseOnce' : 'inactivityOnce') as 'autocloseOnce' | 'inactivityOnce'
async function saveAutoMessage(k: AutoKind) {
  await saveMsg({ [k]: draft[k].trim() || null }, `${TIMER[k].label} message updated.`)
}
async function useAutoDefault(k: AutoKind) {
  draft[k] = ''
  await saveMsg({ [k]: null }, `${TIMER[k].label} message reset to the default.`)
}

// ---- Create / Convert / Reorder / Remove option ----
const creating = ref<{ label: string; emoji: string } | null>(null)
const deleting = ref<TicketOption | null>(null)
const busy = ref(false)

async function submitCreate() {
  if (!panel.value || !creating.value) return
  busy.value = true
  const { ok, out } = await props.call(`/panels/${panel.value.id}/options`, 'POST', {
    label: creating.value.label.trim(),
    emoji: creating.value.emoji.trim() || null
  })
  busy.value = false
  if (!ok) return toast.error("Couldn't create option", ticketError(out))
  creating.value = null
  if (out?.id) selectedOptionId.value = Number(out.id)
  toast.success('Created', 'Option added to the panel.')
  emit('reload')
}

async function convertOpt(o: TicketOption) {
  const { ok, out } = await props.call(`/options/${o.id}/convert`, 'POST', {})
  if (!ok) return toast.error("Couldn't convert", ticketError(out))
  toast.success('Converted', `${o.label} moved to ${out?.active ? 'active' : 'standby'} options.`)
  emit('reload')
}

async function moveOpt(o: TicketOption, direction: 'up' | 'down') {
  const { ok, out } = await props.call(`/options/${o.id}/move`, 'POST', { direction })
  if (!ok) return toast.error("Couldn't reorder", ticketError(out))
  emit('reload')
}

async function confirmDelete() {
  if (!deleting.value) return
  const target = deleting.value
  busy.value = true
  const { ok, out } = await props.call(`/options/${target.id}`, 'DELETE')
  busy.value = false
  if (!ok) return toast.error("Couldn't remove", ticketError(out))
  deleting.value = null
  toast.success('Removed', `Option ${target.label} removed.`)
  emit('reload')
}

const styleColor = (s: ButtonStyle) => BUTTON_STYLE_OPTIONS.find((x) => x.key === s)?.color ?? '#4e5058'
const plainEmoji = (e: string | null) => (e && e.toLowerCase() !== 'none' && !e.startsWith('<') ? e : '')

const BUTTONS: { key: BtnKey; name: string; popup: boolean }[] = [
  { key: 'claim', name: 'Claim', popup: true },
  { key: 'close', name: 'Close', popup: true },
  { key: 'delete', name: 'Delete', popup: true },
  { key: 'reopen', name: 'Reopen', popup: true },
  { key: 'keep_open', name: 'Keep Open', popup: false }
]
const popupKey = (k: BtnKey) => k as 'claim' | 'close' | 'delete' | 'reopen'

type Toggle = { key: BoolKey; label: string; desc: string; thread?: boolean }
const MEMBER_TOGGLES: Toggle[] = [
  { key: 'requireAllRoles', label: 'Require all roles', desc: 'Members need every required role, not just one.' },
  { key: 'creatorCanClose', label: 'Creator can close', desc: 'The member who opened the ticket can close it.' },
  { key: 'closeOnLeave', label: 'Close on leave', desc: 'Close the ticket when its creator leaves the server.' },
  { key: 'keepCreatorVisible', label: 'Keep creator visible', desc: 'The creator still sees the ticket after it closes.' },
  { key: 'keepGreeting', label: 'Keep greeting', desc: 'Keep the greeting message when the ticket closes.' },
  { key: 'autoDeleteOnAutoClose', label: 'Auto-delete on auto-close', desc: 'Start the auto-delete timer when a ticket closes by itself.' }
]
const SUPPORT_TOGGLES: Toggle[] = [
  { key: 'keepStaffVisible', label: 'Keep staff visible on claim', desc: 'Other support roles still see a claimed ticket.', thread: false },
  { key: 'staffCanSpeakClaimed', label: 'Staff can speak on claim', desc: 'Other support roles can still write in a claimed ticket.', thread: false },
  { key: 'allowClaimTakeover', label: 'Allow claim takeovers', desc: 'Staff can claim a ticket that is already claimed.' }
]
const TRAINEE_TOGGLES: Toggle[] = [
  { key: 'traineesCanClaim', label: 'Trainees can claim', desc: 'Trainees can claim tickets.' },
  { key: 'traineesCanClose', label: 'Trainees can close', desc: 'Trainees can close tickets.' },
  { key: 'traineesCanSpeak', label: 'Trainees can speak', desc: 'Trainees can write in tickets.', thread: false },
  { key: 'keepTraineesVisible', label: 'Keep trainees visible', desc: 'Trainees still see a claimed ticket.', thread: false }
]
const shown = (list: Toggle[]) => list.filter((t) => !(inThread.value && t.thread === false))
</script>

<template>
  <div v-if="!data.panels.length" class="box empty">
    <span class="eicon"><Icon name="ticket" /></span>
    <strong>Create a panel first</strong>
    <p class="m">Options belong to a ticket panel. Make a panel in the Panels tab, then configure its options here.</p>
  </div>

  <template v-else>
    <div class="shead spread">
      <div class="tinline">
        <h2>Options for</h2>
        <Pick v-model="panelKey" :options="panelPickOptions" placeholder="Pick a panel" search="Search panels" label="Panel" class="tpicksm" />
      </div>
      <button type="button" class="pill sm light" :disabled="activeOptions.length >= 10" @click="creating = { label: '', emoji: '' }">
        <Icon name="plus" />Add option
      </button>
    </div>

    <div v-if="!panelOptions.length" class="box empty">
      <span class="eicon"><Icon name="sliders" /></span>
      <strong>No options on {{ panel?.name }}</strong>
      <p class="m">Add up to 10 active options (buttons or dropdown choices) for this panel.</p>
    </div>

    <div v-else class="toptlayout">
      <div class="box toptrail">
        <div class="toptrailhead">
          <span>{{ panel?.mode === 'dropdown' ? 'Dropdown' : 'Buttons' }}</span>
          <span class="m">{{ activeOptions.length }}/10</span>
        </div>
        <button v-for="(o, idx) in activeOptions" :key="o.id" type="button" class="toptitem" :class="{ on: o.id === selectedOptionId }" @click="selectedOptionId = o.id">
          <span class="toptname">
            <span v-if="plainEmoji(o.emoji)" class="temoji">{{ plainEmoji(o.emoji) }}</span>
            <b>{{ o.label }}</b>
            <span v-if="o.disabled" class="cbadge hard">Disabled</span>
          </span>
          <span class="toptorder" @click.stop>
            <button type="button" class="tmini" :disabled="idx === 0" title="Move up" aria-label="Move up" @click="moveOpt(o, 'up')">↑</button>
            <button type="button" class="tmini" :disabled="idx === activeOptions.length - 1" title="Move down" aria-label="Move down" @click="moveOpt(o, 'down')">↓</button>
          </span>
        </button>

        <template v-if="standbyOptions.length">
          <div class="toptrailhead" style="margin-top: 10px">
            <span>Standby · {{ panel?.mode === 'dropdown' ? 'Buttons' : 'Dropdown' }}</span>
            <span class="m">{{ standbyOptions.length }}/10</span>
          </div>
          <button v-for="(o, idx) in standbyOptions" :key="o.id" type="button" class="toptitem standby" :class="{ on: o.id === selectedOptionId }" @click="selectedOptionId = o.id">
            <span class="toptname">
              <span v-if="plainEmoji(o.emoji)" class="temoji">{{ plainEmoji(o.emoji) }}</span>
              <b>{{ o.label }}</b>
            </span>
            <span class="toptorder" @click.stop>
              <button type="button" class="tmini" :disabled="idx === 0" title="Move up" aria-label="Move up" @click="moveOpt(o, 'up')">↑</button>
              <button type="button" class="tmini" :disabled="idx === standbyOptions.length - 1" title="Move down" aria-label="Move down" @click="moveOpt(o, 'down')">↓</button>
            </span>
          </button>
        </template>
      </div>

      <div v-if="option" class="toptmain">
        <div class="crowhead">
          <span>
            <b class="ttitle">{{ option.label }}</b>
            <small class="m">{{ optionMode === 'dropdown' ? 'Dropdown option' : 'Button option' }} · {{ panel?.name }}</small>
          </span>
          <div class="tacts">
            <button type="button" class="pill sm" @click="convertOpt(option)">Convert to {{ optionMode === 'button' ? 'Dropdown' : 'Button' }}</button>
            <button type="button" class="pill sm dangerpill" @click="deleting = option">Remove</button>
          </div>
        </div>
        <div class="osubtabs"><Tabs v-model="section" :options="SECTIONS" /></div>

        <!-- Style -->
        <template v-if="section === 'style'">
          <div class="box gcard gopen">
            <div class="grow">
              <div class="crowhead">
                <span>
                  <b>Panel look</b>
                  <small>Label, emoji, colour and disabled show on Discord after the panel is resent.</small>
                </span>
                <button type="button" class="pill sm" :disabled="resending" @click="resendPanel">Resend panel</button>
              </div>
            </div>
            <div class="gpair">
              <div class="grow">
                <b>Label</b>
                <small>{{ optionMode === 'dropdown' ? 'The name of this choice in the menu.' : 'The text on the button.' }}</small>
                <input :value="option.label" class="field" maxlength="80" aria-label="Label" @blur="commitText('label', $event, 'Label updated.')" @keydown.enter="($event.target as HTMLInputElement).blur()" />
              </div>
              <div class="grow">
                <b>Emoji</b>
                <small>An emoji, :shortcode: or custom emoji.</small>
                <input :value="option.emoji ?? ''" class="field" maxlength="50" placeholder="None" aria-label="Emoji" @blur="commitText('emoji', $event, 'Emoji updated.')" @keydown.enter="($event.target as HTMLInputElement).blur()" />
              </div>
            </div>
            <div v-if="optionMode === 'dropdown'" class="grow">
              <b>Description</b>
              <small>The line under the choice in the menu.</small>
              <input :value="option.description ?? ''" class="field" maxlength="100" placeholder="None" aria-label="Description" @blur="commitText('description', $event, 'Description updated.')" @keydown.enter="($event.target as HTMLInputElement).blur()" />
            </div>
            <div v-else class="grow">
              <b>Button colour</b>
              <small>The colour of the button on the panel.</small>
              <div class="gchips">
                <button v-for="s in BUTTON_STYLE_OPTIONS" :key="s.key" type="button" class="fchip" :class="{ on: option.style === s.key }" @click="option.style !== s.key && save({ style: s.key }, 'Button colour updated.')">
                  <i class="pickdot" :style="{ background: s.color }" />{{ s.label }}
                </button>
              </div>
            </div>
            <div class="grow gline">
              <span><b>Disabled</b><small>Members can't open tickets from this option.</small></span>
              <button type="button" role="switch" class="switch" :aria-checked="option.disabled" aria-label="Disabled" @click="flip('disabled', option.disabled ? 'Option enabled.' : 'Option disabled.')" />
            </div>
            <div class="grow">
              <b>Intake form</b>
              <small>A form members fill in before the ticket opens.</small>
              <Pick :model-value="option.formId ? String(option.formId) : ''" :options="formPickOptions" placeholder="No form" search="Search forms" label="Intake form" class="gsel" @update:model-value="setForm" />
            </div>
          </div>
        </template>

        <!-- Buttons -->
        <template v-else-if="section === 'buttons'">
          <div class="box gcard gopen">
            <div v-for="b in BUTTONS" :key="b.key" class="grow">
              <div class="ohead">
                <span>
                  <b>{{ b.name }}</b>
                  <small>{{ b.key === 'keep_open' ? 'Shown on close requests.' : `The ${b.name} button inside a ticket.` }}</small>
                </span>
                <div class="tdcbtn" :style="{ background: styleColor(option.buttons[b.key].style) }">
                  <span v-if="plainEmoji(option.buttons[b.key].emoji)">{{ plainEmoji(option.buttons[b.key].emoji) }}</span>{{ option.buttons[b.key].label }}
                </div>
              </div>
              <div class="obtn">
                <input :value="option.buttons[b.key].label" class="field" maxlength="80" :aria-label="`${b.name} label`" placeholder="Label" @blur="commitBtnText(b.key, 'label', $event)" @keydown.enter="($event.target as HTMLInputElement).blur()" />
                <input :value="option.buttons[b.key].emoji" class="field" maxlength="50" :aria-label="`${b.name} emoji`" placeholder="Emoji, or none" @blur="commitBtnText(b.key, 'emoji', $event)" @keydown.enter="($event.target as HTMLInputElement).blur()" />
                <div class="gchips">
                  <button v-for="s in BUTTON_STYLE_OPTIONS" :key="s.key" type="button" class="fchip" :class="{ on: option.buttons[b.key].style === s.key }" :title="s.label" :aria-label="`${b.name} colour ${s.label}`" @click="option.buttons[b.key].style !== s.key && saveBtn(b.key, { style: s.key }, 'Button colour updated.')">
                    <i class="pickdot" :style="{ background: s.color }" />
                  </button>
                </div>
              </div>
              <div v-if="b.popup" class="ohead opop">
                <span><small>Ask for a reason in a pop-up.</small></span>
                <button type="button" role="switch" class="switch" :aria-checked="Boolean(option.buttons[popupKey(b.key)].reasonPopup)" :aria-label="`${b.name} reason pop-up`" @click="saveBtn(b.key, { reasonPopup: !option.buttons[popupKey(b.key)].reasonPopup }, 'Reason pop-up updated.')" />
              </div>
            </div>
          </div>
        </template>

        <!-- Channels -->
        <template v-else-if="section === 'channels'">
          <div class="box gcard gopen">
            <div class="grow gline">
              <span><b>Thread Mode</b><small>Open tickets as private threads instead of channels.</small></span>
              <button type="button" role="switch" class="switch" :aria-checked="option.threadMode" aria-label="Thread Mode" @click="toggleThreadMode" />
            </div>
            <div class="grow">
              <b>Thread channel</b>
              <small>Where the threads are created.</small>
              <Pick :model-value="option.threadChannelId ?? ''" :options="threadPickOptions" placeholder="Not set" search="Search channels" label="Thread channel" class="gsel" @update:model-value="save({ threadChannelId: ($event as string) || null }, 'Thread channel updated.')" />
            </div>
          </div>
          <div class="box gcard gopen" style="margin-top: 14px">
            <template v-if="inThread">
              <div class="grow"><small>Tickets open as private threads in {{ data.channels.find((c) => c.id === option!.threadChannelId) ? '#' + data.channels.find((c) => c.id === option!.threadChannelId)!.name : 'the thread channel' }}, so the categories are not used.</small></div>
            </template>
            <template v-else>
              <div class="grow">
                <b>Category</b>
                <small>Where new tickets open. Not set uses the panel's category.</small>
                <Pick :model-value="option.categoryId ?? ''" :options="categoryPickOptions" placeholder="Not set" search="Search categories" label="Category" class="gsel" @update:model-value="setCategory('categoryId', $event)" />
              </div>
              <div class="grow">
                <b>Claim category</b>
                <small>Where a ticket moves when it's claimed.</small>
                <Pick :model-value="option.claimCategoryId ?? ''" :options="categoryPickOptions" placeholder="Not set" search="Search categories" label="Claim category" class="gsel" @update:model-value="setCategory('claimCategoryId', $event)" />
              </div>
              <div class="grow">
                <b>Close category</b>
                <small>Where a ticket moves when it's closed.</small>
                <Pick :model-value="option.closeCategoryId ?? ''" :options="categoryPickOptions" placeholder="Not set" search="Search categories" label="Close category" class="gsel" @update:model-value="setCategory('closeCategoryId', $event)" />
              </div>
            </template>
            <div class="grow">
              <b>Channel name format</b>
              <small>The name of new tickets, like <code>report-{ticket.case}</code>. Not set uses the panel's format.</small>
              <input :value="option.channelNameFormat ?? ''" class="field" maxlength="100" placeholder="Not set" aria-label="Channel name format" @blur="commitText('channelNameFormat', $event, 'Channel name format updated.')" @keydown.enter="($event.target as HTMLInputElement).blur()" />
            </div>
            <div class="gpair">
              <div class="grow">
                <b>Claim rename</b>
                <small>The new name when claimed, like <code>claimed-{ticket.case}</code>.</small>
                <input :value="option.claimRenameTemplate ?? ''" class="field" maxlength="100" placeholder="Not set" aria-label="Claim rename" @blur="commitText('claimRenameTemplate', $event, 'Claim rename updated.')" @keydown.enter="($event.target as HTMLInputElement).blur()" />
              </div>
              <div class="grow">
                <b>Close rename</b>
                <small>The new name when closed, like <code>closed-{ticket.case}</code>.</small>
                <input :value="option.closeRenameTemplate ?? ''" class="field" maxlength="100" placeholder="Not set" aria-label="Close rename" @blur="commitText('closeRenameTemplate', $event, 'Close rename updated.')" @keydown.enter="($event.target as HTMLInputElement).blur()" />
              </div>
            </div>
          </div>
        </template>

        <!-- Permissions -->
        <template v-else-if="section === 'permissions'">
          <h2 class="shead csec" style="margin-top: 0">Members</h2>
          <div class="box gcard gopen">
            <div class="grow">
              <b>Required roles</b>
              <small>Only members with these roles can open this ticket. Not set lets everyone.</small>
              <Pick :model-value="option.requiredRoles" :options="rolePickOptions" placeholder="Not set" search="Search roles" label="Required roles" multiple class="gsel" @update:model-value="setList('requiredRoles', $event, 'Required roles updated.')" />
            </div>
            <div v-for="t in shown(MEMBER_TOGGLES)" :key="t.key" class="grow gline">
              <span><b>{{ t.label }}</b><small>{{ t.desc }}</small></span>
              <button type="button" role="switch" class="switch" :aria-checked="Boolean(option[t.key])" :aria-label="t.label" @click="flip(t.key, `${t.label} updated.`)" />
            </div>
            <div v-if="!inThread" class="grow">
              <b>Ticket permissions</b>
              <small>What the creator can do in the ticket.</small>
              <div class="gchips">
                <button v-for="p in TICKET_PERMISSIONS" :key="p.key" type="button" class="fchip" :class="{ on: option.memberPermissions.includes(p.key) }" @click="togglePerm('memberPermissions', p.key)">{{ p.label }}</button>
              </div>
            </div>
          </div>

          <h2 class="shead csec">Support</h2>
          <div class="box gcard gopen">
            <div class="grow">
              <b>Support roles</b>
              <small>{{ inThread ? 'Added to every new ticket thread (up to 100 members).' : 'The staff who see and answer these tickets.' }}</small>
              <Pick :model-value="option.supportRoles" :options="rolePickOptions" placeholder="Not set" search="Search roles" label="Support roles" multiple class="gsel" @update:model-value="setList('supportRoles', $event, 'Support roles updated.')" />
            </div>
            <div v-for="t in shown(SUPPORT_TOGGLES)" :key="t.key" class="grow gline">
              <span><b>{{ t.label }}</b><small>{{ t.desc }}</small></span>
              <button type="button" role="switch" class="switch" :aria-checked="Boolean(option[t.key])" :aria-label="t.label" @click="flip(t.key, `${t.label} updated.`)" />
            </div>
            <div v-if="!inThread" class="grow">
              <b>Ticket permissions</b>
              <small>What support can do in the ticket.</small>
              <div class="gchips">
                <button v-for="p in TICKET_PERMISSIONS" :key="p.key" type="button" class="fchip" :class="{ on: option.supportPermissions.includes(p.key) }" @click="togglePerm('supportPermissions', p.key)">{{ p.label }}</button>
              </div>
            </div>
          </div>

          <h2 class="shead csec">Trainees</h2>
          <div class="box gcard gopen">
            <div class="grow">
              <b>Trainee roles</b>
              <small>Staff in training, with the limits below.</small>
              <Pick :model-value="option.traineeRoles" :options="rolePickOptions" placeholder="Not set" search="Search roles" label="Trainee roles" multiple class="gsel" @update:model-value="setList('traineeRoles', $event, 'Trainee roles updated.')" />
            </div>
            <div v-for="t in shown(TRAINEE_TOGGLES)" :key="t.key" class="grow gline">
              <span><b>{{ t.label }}</b><small>{{ t.desc }}</small></span>
              <button type="button" role="switch" class="switch" :aria-checked="Boolean(option[t.key])" :aria-label="t.label" @click="flip(t.key, `${t.label} updated.`)" />
            </div>
            <div v-if="!inThread" class="grow">
              <b>Ticket permissions</b>
              <small>What trainees can do in the ticket.</small>
              <div class="gchips">
                <button v-for="p in TICKET_PERMISSIONS" :key="p.key" type="button" class="fchip" :class="{ on: option.traineePermissions.includes(p.key) }" @click="togglePerm('traineePermissions', p.key)">{{ p.label }}</button>
              </div>
            </div>
          </div>
        </template>

        <!-- Messages -->
        <template v-else-if="section === 'messages'">
          <div class="box gcard gopen">
            <div class="grow">
              <b>Message</b>
              <small>Pick which message to edit. Blank uses bloob's default.</small>
              <Select v-model="msgKind" :options="msgSelect" label="Message" class="gsel" />
            </div>
            <div v-if="msgKind === 'reqroles'" class="grow gline">
              <span><b>Use this message</b><small>Off shows bloob's default message.</small></span>
              <button type="button" role="switch" class="switch" :aria-checked="option.messages.reqrolesEnabled" aria-label="Use this message" @click="saveMsg({ reqrolesEnabled: !option.messages.reqrolesEnabled }, 'Required roles message updated.')" />
            </div>
            <div class="grow">
              <b>{{ msgMeta.label }} message</b>
              <small>{{ msgMeta.desc }}</small>
              <TicketScriptEditor
                v-model="draft[msgKind]"
                :default-text="data.defaults.messages[msgKind]"
                :extra-vars="attachedFormVars"
                :allow-controls="['greeting', 'close', 'reopen', 'closerequest'].includes(msgKind)"
                :previewing="previewing"
                :label="`${msgMeta.label} message`"
                @preview="previewMessage(msgKind, draft[msgKind])"
              />
            </div>
            <div v-if="msgKind !== 'reqroles'" class="grow gline">
              <span><b>Roles in this message ping</b><small>Role mentions in it notify their members.</small></span>
              <button type="button" role="switch" class="switch" :aria-checked="hasPing(msgKind)" aria-label="Roles in this message ping" @click="togglePing(msgKind)" />
            </div>
            <template v-if="msgMeta.dm">
              <div class="grow gline">
                <span><b>Send DM</b><small>Also send this to the ticket's creator in DMs.</small></span>
                <button type="button" role="switch" class="switch" :aria-checked="option.messages[dmSendKey(msgKind)]" aria-label="Send DM" @click="saveMsg({ [dmSendKey(msgKind)]: !option.messages[dmSendKey(msgKind)] }, 'DM setting updated.')" />
              </div>
              <div class="grow">
                <b>DM message</b>
                <small>Blank sends the message above.</small>
                <TicketScriptEditor v-model="draft[dmKey(msgKind)]" :extra-vars="attachedFormVars" :rows="4" :previewing="previewing" :label="`${msgMeta.label} DM`" @preview="previewMessage(`${msgKind}_dm`, draft[dmKey(msgKind)] || draft[msgKind])" />
              </div>
            </template>
            <div class="gfoot">
              <span>Blank uses bloob's default.</span>
              <button type="button" class="pill sm" @click="useDefault">Use default</button>
              <button type="button" class="pill sm glight" @click="saveMessage">Save</button>
            </div>
          </div>
        </template>

        <!-- Automations -->
        <template v-else>
          <template v-for="(k, i) in AUTO_KEYS" :key="k">
            <h2 class="shead csec" :style="i === 0 ? 'margin-top: 0' : ''">{{ TIMER[k].label }}</h2>
            <div class="box gcard gopen">
              <div class="grow gline">
                <span>
                  <b>Enabled</b>
                  <small>{{ k === 'inactivity' ? 'Remind the creator when they go quiet.' : k === 'autoclose' ? 'Close tickets when the creator goes quiet.' : 'Delete closed tickets after a while.' }}</small>
                </span>
                <button type="button" role="switch" class="switch" :aria-checked="option.messages[TIMER[k].enabled]" :aria-label="`${TIMER[k].label} enabled`" @click="toggleAuto(k)" />
              </div>
              <div class="grow">
                <b>{{ k === 'autodelete' ? 'After close' : 'After' }}</b>
                <small>{{ k === 'autodelete' ? 'How long after closing, like 30m or 1d.' : 'How long the creator is quiet, like 2h or 1d.' }}</small>
                <input v-model="time[k]" class="field" maxlength="20" placeholder="Not set" :aria-label="`${TIMER[k].label} time`" @blur="commitTime(k)" @keydown.enter="($event.target as HTMLInputElement).blur()" />
              </div>
              <div v-if="k !== 'autodelete'" class="grow gline">
                <span><b>Do once</b><small>Count from when the ticket opened, ignoring replies.</small></span>
                <button type="button" role="switch" class="switch" :aria-checked="option.messages[onceKey(k)]" aria-label="Do once" @click="saveMsg({ [onceKey(k)]: !option.messages[onceKey(k)] }, 'Do once updated.')" />
              </div>
              <div class="grow">
                <b>Message</b>
                <small>What's sent when it happens.</small>
                <TicketScriptEditor v-model="draft[k]" :default-text="data.defaults.messages[k]" :extra-vars="attachedFormVars" :rows="4" :show-preview="false" :label="`${TIMER[k].label} message`" />
              </div>
              <div class="gfoot">
                <span>Blank uses bloob's default.</span>
                <button type="button" class="pill sm" @click="useAutoDefault(k)">Use default</button>
                <button type="button" class="pill sm glight" @click="saveAutoMessage(k)">Save</button>
              </div>
            </div>
          </template>
        </template>
      </div>
    </div>
  </template>

<!-- Create option modal -->
  <Modal
    v-if="creating && panel"
    :title="`Add option to ${panel.name}`"
    sub="Up to 10 active options per panel (150 per server)."
    action="Add option"
    :busy="busy"
    :disabled="!creating.label.trim()"
    @close="creating = null"
    @submit="submitCreate"
  >
    <div class="mfield">
      <label class="mlbl">Label</label>
      <input v-model="creating.label" class="field" placeholder="General Support" maxlength="80" required />
    </div>
    <div class="mfield">
      <label class="mlbl">Emoji (optional)</label>
      <input v-model="creating.emoji" class="field" placeholder="🎫 or :ticket: or <:custom:123>" maxlength="50" />
    </div>
  </Modal>

  <!-- Delete option modal -->
  <Modal
    v-if="deleting"
    :title="`Remove ${deleting.label}?`"
    sub="Deletes this option and its messages/permissions. Existing tickets stay intact."
    action="Remove option"
    danger
    :busy="busy"
    @close="deleting = null"
    @submit="confirmDelete"
  >
    <p class="m">Resend the panel afterward to remove it from the live Discord message.</p>
  </Modal>
</template>

<style scoped>
.osubtabs { margin: 16px 0 18px; overflow-x: auto; }
.crowhead .ttitle { font-size: 17px; font-weight: 700; }
.obtn { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) auto; gap: 10px; align-items: center; margin-top: 10px; }
.ohead { display: flex; align-items: center; justify-content: space-between; gap: 18px; }
.ohead > span { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.opop { margin-top: 12px; }
.tix .grow > .field { flex: none; }
@media (max-width: 760px) { .obtn { grid-template-columns: minmax(0, 1fr); } }
</style>
