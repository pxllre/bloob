export type User = { id: string; name: string; avatar: string | null }
export type Role = { id: string; name: string; color: number }
export type Channel = { id: string; name: string; news?: boolean }
export type LogChannel = { id: string; name: string; thread: boolean }

export type TicketConfig = {
  enabled: boolean
  staffRoleId: string | null
  transcriptChannelId: string | null
  eventLogChannelId: string | null
  profilesEnabled: boolean
  nextCaseId: number
}

export type TicketStats = {
  total: number
  open: number
  closed: number
  deleted: number
}

export type TicketPanel = {
  id: number
  name: string
  channelId: string | null
  messageId: string | null
  mode: 'button' | 'dropdown'
  deleteDelay: number
  maximumOpen: number
  autoPinControls: boolean
  claimsEnabled: boolean
  staffBypassLimit: boolean
  defaultCategoryId: string | null
  overflowCategoryId: string | null
  channelNameFormat: string
  casePadding: number
  dropdownPlaceholder: string | null
  logChannelId: string | null
  panelMessage: string | null
  autoDeleteMessage: string | null
  logMessage: string | null
  logPingRoles: boolean
  createdAt: string
}

export type ButtonStyle = 'primary' | 'secondary' | 'success' | 'danger'

export type ButtonConfig = {
  label: string
  emoji: string
  style: ButtonStyle
  reasonPopup?: boolean
}

export type TicketOptionMessages = {
  greeting: string | null
  greetingDm: string | null
  greetingDmSend: boolean
  claim: string | null
  move: string | null
  close: string | null
  closeDm: string | null
  closeDmSend: boolean
  reopen: string | null
  reopenDm: string | null
  reopenDmSend: boolean
  closerequest: string | null
  autoclose: string | null
  autocloseEnabled: boolean
  autocloseOnce: boolean
  autodelete: string | null
  autodeleteEnabled: boolean
  inactivity: string | null
  inactivityEnabled: boolean
  inactivityOnce: boolean
  reqroles: string | null
  reqrolesEnabled: boolean
  pingRoles: string[]
}

export type TicketOption = {
  id: number
  panelId: number
  label: string
  emoji: string | null
  description: string | null
  style: ButtonStyle
  disabled: boolean
  active: boolean
  position: number
  formId: number | null
  categoryId: string | null
  claimCategoryId: string | null
  closeCategoryId: string | null
  channelNameFormat: string | null
  claimRenameTemplate: string | null
  closeRenameTemplate: string | null
  threadMode: boolean
  threadChannelId: string | null
  inactivityTime: number | null
  autoCloseAfter: number | null
  autoDeleteAfterClose: number | null
  requiredRoles: string[]
  requireAllRoles: boolean
  creatorCanClose: boolean
  memberPermissions: string[]
  closeOnLeave: boolean
  keepCreatorVisible: boolean
  keepGreeting: boolean
  autoDeleteOnAutoClose: boolean
  supportRoles: string[]
  keepStaffVisible: boolean
  staffCanSpeakClaimed: boolean
  allowClaimTakeover: boolean
  supportPermissions: string[]
  traineeRoles: string[]
  traineesCanClaim: boolean
  traineesCanClose: boolean
  traineesCanSpeak: boolean
  keepTraineesVisible: boolean
  traineePermissions: string[]
  buttons: {
    claim: ButtonConfig
    close: ButtonConfig
    delete: ButtonConfig
    keep_open: ButtonConfig
    reopen: ButtonConfig
  }
  messages: TicketOptionMessages
}

export type FormFieldType = 'short' | 'long' | 'checkbox' | 'select' | 'role_select' | 'user_select' | 'channel_select'

export type SelectChoice = { label: string; description: string | null }

export type FormFieldSettings = {
  description?: string
  placeholder?: string
  min_length?: number
  max_length?: number
  checked_text?: string
  unchecked_text?: string
  min_values?: number
  max_values?: number
  options?: SelectChoice[]
}

export type TicketFormField = {
  id: number
  formId: number
  fieldKey: string
  label: string
  fieldType: FormFieldType
  required: boolean
  position: number
  settings: FormFieldSettings
}

export type TicketForm = {
  id: number
  name: string
  title: string
  enabled: boolean
  filteringEnabled: boolean
  fields: TicketFormField[]
  createdAt: string
}

export type BlacklistEntry = {
  id: number
  targetId: string
  targetType: 'user' | 'role'
  user: User | null
  role: Role | null
  addedBy: User
}

export type TicketsBootstrap = {
  config: TicketConfig
  stats: TicketStats
  panels: TicketPanel[]
  options: TicketOption[]
  forms: TicketForm[]
  blacklist: BlacklistEntry[]
  channels: Channel[]
  categories: Channel[]
  logChannels: LogChannel[]
  roles: Role[]
  defaults: {
    messages: Record<string, string>
    buttons: Record<string, ButtonConfig>
  }
  isAdmin: boolean
  isOwner: boolean
  userId: string
}

export type TicketSummary = {
  id: number
  caseId: number
  channelId: string | null
  panelId: number | null
  panelName: string | null
  optionId: number | null
  optionLabel: string | null
  creator: User
  claimer: User | null
  status: 'open' | 'closed' | 'deleted'
  openedAt: string
  closedAt: string | null
  deletedAt: string | null
  transcriptUrl: string | null
  noteCount: number
}

export type TicketDetail = {
  ticket: {
    id: number
    caseId: number
    channelId: string | null
    panelId: number | null
    panelName: string | null
    optionId: number | null
    optionLabel: string | null
    status: 'open' | 'closed' | 'deleted'
    creator: User
    claimer: User | null
    closer: User | null
    reopener: User | null
    deleter: User | null
    requester: User | null
    openedAt: string
    claimedAt: string | null
    migratedAt: string | null
    closedAt: string | null
    reopenedAt: string | null
    deletedAt: string | null
    autoDeleteAt: string | null
    remindCloseAt: string | null
    closeRequestReason: string | null
    closedAutomatically: boolean
    reasons: {
      claim: string | null
      move: string | null
      close: string | null
      reopen: string | null
      delete: string | null
    }
    formData: Record<string, string> | null
    formMeta: {
      id?: number
      name?: string
      title?: string
      submitted_at?: string
      fields?: Record<string, { label: string; type: string; required: boolean; raw: string }>
    } | null
    transcript: { url: string | null; createdAt: string } | null
  }
  access: {
    id: number
    targetId: string
    targetType: 'user' | 'role'
    user: User | null
    role: Role | null
    grantedBy: User | null
    grantedAt: string
  }[]
  trainees: {
    id: number
    targetId: string
    targetType: 'user' | 'role'
    user: User | null
    role: Role | null
    canSpeak: boolean
    canClaim: boolean
    canClose: boolean
    grantedBy: User | null
    grantedAt: string
  }[]
  notes: {
    id: number
    author: User
    content: string
    createdAt: string
  }[]
  notesHidden: boolean
}

export type ClaimProfile = {
  user: User
  claimCategoryId: string | null
  claimRenameTemplate: string | null
  claimMessage: string | null
  updatedAt: string
}

export type TicketCallFn = (path: string, method: string, body?: Record<string, unknown>) => Promise<{ ok: boolean; status: number; out: any }>

export const TICKET_PERMISSIONS: { key: string; label: string }[] = [
  { key: 'embed_links', label: 'Embed Links' },
  { key: 'attach_files', label: 'Attach Files' },
  { key: 'add_reactions', label: 'Add Reactions' },
  { key: 'use_external_emojis', label: 'Use Emoji' },
  { key: 'use_external_stickers', label: 'Use Stickers' },
  { key: 'send_voice_messages', label: 'Send Voice Messages' }
]

export const BUTTON_STYLE_OPTIONS: { key: ButtonStyle; label: string; color: string }[] = [
  { key: 'secondary', label: 'Gray', color: '#4e5058' },
  { key: 'primary', label: 'Blurple', color: '#5865f2' },
  { key: 'success', label: 'Green', color: '#248046' },
  { key: 'danger', label: 'Red', color: '#da373c' }
]

export const FIELD_TYPE_OPTIONS: { key: FormFieldType; label: string }[] = [
  { key: 'short', label: 'Short Text' },
  { key: 'long', label: 'Long Text' },
  { key: 'checkbox', label: 'Checkbox' },
  { key: 'select', label: 'Static Select' },
  { key: 'role_select', label: 'Role Select' },
  { key: 'user_select', label: 'User Select' },
  { key: 'channel_select', label: 'Channel Select' }
]

export const TICKET_VARIABLES: string[] = [
  // Ticket core
  'ticket.case',
  'ticket.id',
  'ticket.open',
  'ticket.deleted',
  'ticket.opened_label',
  'ticket.duration',
  'ticket.duration.raw',
  'ticket.closed_automatically',
  'ticket.opened_at',
  'ticket.opened_at.short',
  'ticket.claimed_at',
  'ticket.closed_at',
  'ticket.reopened_at',
  'ticket.deleted_at',
  'ticket.closes_at',
  'ticket.auto_delete_at',
  'ticket.auto_delete_after_close.human',
  'ticket.last_author_message_at',
  // Reasons
  'ticket.reason.claimed',
  'ticket.reason.migrated',
  'ticket.reason.closed',
  'ticket.reason.reopened',
  'ticket.reason.deleted',
  'ticket.reason.requested',
  // Actors
  'ticket.author.name',
  'ticket.author.display_name',
  'ticket.author.mention',
  'ticket.author.id',
  'ticket.author.avatar',
  'ticket.claimer.name',
  'ticket.claimer.mention',
  'ticket.closer.name',
  'ticket.closer.mention',
  'ticket.reopener.name',
  'ticket.reopener.mention',
  'ticket.deleter.name',
  'ticket.deleter.mention',
  'ticket.requester.name',
  'ticket.requester.mention',
  // Channel / Panel / Option
  'ticket.channel.name',
  'ticket.channel.mention',
  'ticket.channel.id',
  'ticket.panel.name',
  'ticket.panel.mode',
  'ticket.panel.maximum',
  'ticket.option.label',
  'ticket.option.emoji',
  'ticket.option.auto_close_after.human',
  'ticket.option.auto_delete_after_close.human',
  'ticket.option.inactivity_time.human',
  'ticket.option.required_roles.mentions',
  'ticket.option.required_roles.names',
  'ticket.option.required_roles.mode',
  // Form & Transcript & Notes
  'ticket.form.name',
  'ticket.form.title',
  'ticket.form.submitted_at',
  'ticket.transcript.url',
  'ticket.transcript.created_at',
  'ticket.transcript.expires_at',
  'ticket.notes',
  'ticket.notes.count',
  'ticket.notes.latest',
  // Guild & User shortcuts
  'guild.name',
  'guild.id',
  'guild.icon',
  'guild.count',
  'user.name',
  'user.display_name',
  'user.mention',
  'user.id'
]

export const WHY: Record<string, string> = {
  admin_only: 'Only server administrators can change that.',
  bad_role: "bloob can't find that role anymore.",
  bad_channel: "bloob can't find that channel anymore.",
  thread_channel_required: 'Pick a thread channel before turning on Thread Mode.',
  bad_form: "bloob can't find that form anymore.",
  already_blacklisted: 'That member or role is already blacklisted.',
  panel_limit: 'Maximum of 15 ticket panels per server reached.',
  panel_exists: 'A panel with that name already exists.',
  bad_panel_name: 'Enter a panel name (1 to 100 characters).',
  bad_delete_delay: 'Delete delay must be a duration from 0s to 1h (e.g. 10s, 5m).',
  bad_max_open: 'Maximum open tickets must be between 1 and 25.',
  bad_padding: 'Case padding must be between 0 and 10.',
  too_long: 'That value is too long.',
  bad_option_label: 'Enter an option label (1 to 80 characters).',
  option_limit: 'This panel already has 10 options in that mode. Convert or remove one to make room.',
  guild_option_limit: 'Maximum of 150 active options across the server reached.',
  bad_timer_1m: 'Timer must be between 1m and 30d (e.g. 12h, 1d).',
  bad_timer_0s: 'Timer must be between 0s and 30d (e.g. 30m, 1d).',
  need_timer: 'Set a timer duration before enabling this automation.',
  form_limit: 'Maximum of 25 forms per server reached.',
  form_exists: 'A form with that name already exists.',
  bad_form_name: 'Enter a form name (1 to 50 characters).',
  bad_form_title: 'Enter a modal title (1 to 45 characters).',
  field_limit: 'A form can have up to 5 fields.',
  select_needs_options: 'A Static Select needs at least 1 choice.',
  bad_field_label: 'Enter a field label (1 to 45 characters).',
  bad_field_key: 'Field keys can only contain lowercase letters, numbers, and underscores.',
  field_key_taken: 'Another field in this form already uses that key.',
  bad_field_length: 'Min length is 0–4,000, max length is 1–4,000, and min cannot exceed max.',
  select_option_limit: 'A static select can have up to 25 options.',
  bad_select_values: 'Min/Max values must be between 0–25 and cannot exceed the number of options.',
  bad_closerequest_time: 'Close request time must be between 10m and 30d.',
  bad_window: 'Use a window like 30m, 2h, 3d, 2w, today, or all.'
}

export const OFFLINE = "bloob isn't answering. Try again in a moment."
export const ticketError = (out: { error?: string } | null) =>
  WHY[out?.error ?? ''] ?? (out?.error && out.error.includes(' ') ? out.error : OFFLINE)

export const hexColor = (n: number) => (n ? `#${n.toString(16).padStart(6, '0')}` : undefined)

export const avatarUrl = (u: User) =>
  u.avatar ? `https://cdn.discordapp.com/avatars/${u.id}/${u.avatar}.webp?size=64` : `https://cdn.discordapp.com/embed/avatars/${Number((BigInt(u.id) >> 22n) % 6n)}.png`

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return ''
  const total = Math.max(0, Math.floor(seconds))
  if (total === 0) return '0s'
  const d = Math.floor(total / 86400)
  const h = Math.floor((total % 86400) / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = total % 60
  const parts: string[] = []
  if (d) parts.push(`${d}d`)
  if (h) parts.push(`${h}h`)
  if (m) parts.push(`${m}m`)
  if (s && !d && !h) parts.push(`${s}s`)
  return parts.join('') || '0s'
}

const rel = new Intl.RelativeTimeFormat('en', { numeric: 'auto', style: 'short' })
export function ago(at: string | null | undefined): string {
  if (!at) return '—'
  const s = (Date.parse(at) - Date.now()) / 1000
  const steps: [number, Intl.RelativeTimeFormatUnit, number][] = [
    [60, 'second', 1],
    [3600, 'minute', 60],
    [86400, 'hour', 3600],
    [604800, 'day', 86400],
    [Infinity, 'week', 604800]
  ]
  const [, unit, size] = steps.find(([limit]) => Math.abs(s) < limit)!
  return rel.format(Math.round(s / size), unit)
}

export const fullDate = (at: string | null | undefined) =>
  at ? new Date(at).toLocaleString('en', { month: 'short', day: 'numeric', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—'

export const countFmt = new Intl.NumberFormat('en')
