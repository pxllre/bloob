<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { toast } from '../../toast.ts'
import Icon from '../Icon.vue'
import Modal from '../Modal.vue'
import Pick, { type PickOption } from '../Pick.vue'
import Tabs from '../Tabs.vue'
import TicketScriptEditor from './TicketScriptEditor.vue'
import {
  avatarUrl,
  countFmt,
  ticketError,
  type ClaimProfile,
  type TicketCallFn,
  type TicketsBootstrap,
  type TicketStats,
  type User
} from './types.ts'

const props = defineProps<{
  guild: { id: string; name: string }
  data: TicketsBootstrap
  call: TicketCallFn
}>()

const emit = defineEmits<{ reload: [] }>()

// ---- Ticket stats (/ticket stats) ----
const windowChoice = ref('all')
const customWindow = ref('')
const statsData = ref<{ window: string; totals: TicketStats; staff: { user: User; claimed: number; closed: number; handling: number }[] } | null>(null)
const loadingStats = ref(false)

async function loadStats(win = windowChoice.value) {
  loadingStats.value = true
  const res = await fetch(`/api/guilds/${props.guild.id}/tickets/stats?window=${encodeURIComponent(win)}`).catch(() => null)
  loadingStats.value = false
  if (!res?.ok) {
    const out = res ? await res.json().catch(() => null) : null
    if (out) toast.error("Couldn't load stats", ticketError(out))
    return
  }
  statsData.value = await res.json()
}

watch(windowChoice, (w) => loadStats(w), { immediate: true })

function applyCustomWindow() {
  const w = customWindow.value.trim()
  if (w) loadStats(w)
}

const PRESETS = [
  { key: 'all', label: 'All time' },
  { key: 'today', label: 'Today' },
  { key: '24h', label: '24h' },
  { key: '7d', label: '7d' },
  { key: '14d', label: '14d' },
  { key: '30d', label: '30d' }
]

// ---- Claim profiles (/ticket profile and /ticket profiles) ----
const profilesEnabled = ref(props.data.config.profilesEnabled)
const profiles = ref<ClaimProfile[] | null>(null)

async function loadProfiles() {
  const res = await fetch(`/api/guilds/${props.guild.id}/tickets/profiles`).catch(() => null)
  if (!res?.ok) return
  const out = (await res.json()) as { profilesEnabled: boolean; profiles: ClaimProfile[] }
  profilesEnabled.value = out.profilesEnabled
  profiles.value = out.profiles
}
loadProfiles()

const myProfile = computed(() => profiles.value?.find((p) => p.user.id === props.data.userId) ?? null)
const categoryOptions = computed<PickOption[]>(() => [
  { key: '', label: 'Use option default' },
  ...props.data.categories.map((c) => ({ key: c.id, label: c.name }))
])
const catName = (cid: string | null) => props.data.categories.find((c) => c.id === cid)?.name ?? 'Deleted category'

async function toggleProfilesEnabled() {
  if (!props.data.isAdmin) return
  const next = !profilesEnabled.value
  const { ok, out } = await props.call('/config', 'PUT', { profilesEnabled: next })
  if (!ok) return toast.error("Couldn't save", ticketError(out))
  profilesEnabled.value = next
  toast.success('Saved', next ? 'Claim profiles turned on.' : 'Claim profiles turned off.')
  emit('reload')
}

// The server replaces the whole profile on every save, so each save sends all three saved values.
const editing = ref<{ user: User; saved: { cat: string; rename: string; message: string }; rename: string; message: string } | null>(null)
const previewing = ref(false)

function openEditor(user: User, existing?: ClaimProfile | null) {
  const saved = { cat: existing?.claimCategoryId ?? '', rename: existing?.claimRenameTemplate ?? '', message: existing?.claimMessage ?? '' }
  editing.value = { user, saved, rename: saved.rename, message: saved.message }
}

const category = computed({
  get: () => editing.value?.saved.cat ?? '',
  set: (v: string | string[]) => void saveProfile({ cat: String(v) }, 'Claim category updated.')
})

async function saveProfile(change: Partial<{ cat: string; rename: string; message: string }>, what: string) {
  const e = editing.value
  if (!e) return
  const next = { ...e.saved, ...change }
  if (next.rename.length > 100) return toast.error("Couldn't save", 'The rename template is too long.')
  const { ok, out } = await props.call(`/profiles/${e.user.id}`, 'PUT', {
    claimCategoryId: next.cat || null,
    claimRenameTemplate: next.rename.trim() || null,
    claimMessage: next.message.trim() || null
  })
  if (!ok) return toast.error("Couldn't save", ticketError(out))
  e.saved = { ...next, rename: next.rename.trim(), message: next.message.trim() }
  e.rename = e.saved.rename
  toast.success('Saved', out?.cleared ? 'Claim profile cleared.' : what)
  loadProfiles()
}

function saveRename() {
  const e = editing.value
  if (!e || e.rename.trim() === e.saved.rename) return
  saveProfile({ rename: e.rename }, 'Rename template updated.')
}

async function previewMessage() {
  if (!editing.value) return
  previewing.value = true
  const { ok, out } = await props.call('/preview', 'POST', {
    kind: 'profile_claim',
    message: editing.value.message.trim() || null
  })
  previewing.value = false
  if (!ok) return toast.error("Couldn't send preview", ticketError(out))
  toast.success('Preview sent', 'Check your DMs from bloob.')
}

// ---- Admin: pick any member to edit their profile ----
const pickingMember = ref(false)
const memberSearch = ref('')
const foundMembers = ref<User[]>([])
let timer = 0

async function findMembers() {
  const q = memberSearch.value.trim()
  const res = await fetch(`/api/guilds/${props.guild.id}/members${q ? `?q=${encodeURIComponent(q)}` : ''}`).catch(() => null)
  const body = res?.ok ? ((await res.json()) as { members: { user: User; inServer: boolean }[] }) : null
  foundMembers.value = (body?.members ?? []).filter((m) => m.inServer).slice(0, 6).map((m) => m.user)
}
watch(memberSearch, () => {
  clearTimeout(timer)
  timer = window.setTimeout(findMembers, 250)
})
function openMemberPicker() {
  pickingMember.value = true
  memberSearch.value = ''
  findMembers()
}
function selectMember(u: User) {
  pickingMember.value = false
  openEditor(u, profiles.value?.find((p) => p.user.id === u.id) ?? null)
}
</script>

<template>
  <div class="shead spread">
    <h2>Stats</h2>
    <div class="tstatsbar">
      <Tabs v-model="windowChoice" :options="PRESETS" />
      <form class="tinline" @submit.prevent="applyCustomWindow">
        <input v-model="customWindow" class="field tsmallinput" placeholder="2w, 4h" maxlength="12" aria-label="Custom window" />
        <button type="submit" class="pill sm" :disabled="!customWindow.trim() || loadingStats">Apply</button>
      </form>
    </div>
  </div>

  <div v-if="!statsData" class="metrics">
    <div v-for="n in 4" :key="n" class="metric"><span class="sk sk-line" style="width: 80px" /><span class="sk sk-val" /></div>
  </div>
  <template v-else>
    <div class="metrics">
      <div class="metric"><span class="m">Opened</span><strong>{{ countFmt.format(statsData.totals.total) }}</strong></div>
      <div class="metric"><span class="m">Open now</span><strong>{{ countFmt.format(statsData.totals.open) }}</strong></div>
      <div class="metric"><span class="m">Closed</span><strong>{{ countFmt.format(statsData.totals.closed) }}</strong></div>
      <div class="metric"><span class="m">Deleted</span><strong>{{ countFmt.format(statsData.totals.deleted) }}</strong></div>
    </div>

    <div v-if="statsData.staff.length" class="box stable" style="margin-top: 14px">
      <div class="sthead tstaffcols"><span>Staff member</span><span>Claimed</span><span>Closed</span><span>Handling now</span></div>
      <div v-for="s in statsData.staff" :key="s.user.id" class="strow static tstaffcols">
        <RouterLink :to="`/server/${guild.id}/members/${s.user.id}`" class="userlink"><img :src="avatarUrl(s.user)" alt="" /><b>{{ s.user.name }}</b></RouterLink>
        <span><b>{{ countFmt.format(s.claimed) }}</b></span>
        <span>{{ countFmt.format(s.closed) }}</span>
        <span class="m">{{ countFmt.format(s.handling) }}</span>
      </div>
    </div>
    <div v-else class="box empty" style="margin-top: 14px">
      <span class="eicon"><Icon name="team" /></span>
      <strong>No staff activity in this window</strong>
    </div>
  </template>

  <div class="shead spread csec">
    <h2>Claim profiles</h2>
    <div class="sheadend">
      <button type="button" class="pill sm" @click="openEditor(myProfile?.user ?? { id: data.userId, name: 'You', avatar: null }, myProfile)">Edit mine</button>
      <button v-if="data.isAdmin" type="button" class="pill sm" @click="openMemberPicker"><Icon name="plus" />Edit someone's</button>
    </div>
  </div>
  <div class="box gcard gopen">
    <div class="grow gline">
      <span>
        <b>Enabled</b>
        <small>Let staff set their own claim category, channel name and message. Saved profiles are kept while this is off.</small>
      </span>
      <button type="button" role="switch" class="switch" aria-label="Claim profiles" :aria-checked="profilesEnabled" :disabled="!data.isAdmin" @click="toggleProfilesEnabled" />
    </div>
  </div>

  <div v-if="profiles && profiles.length" class="box stable" style="margin-top: 14px">
    <div class="sthead tprofcols"><span>Staff member</span><span>Category</span><span>Rename</span><span>Message</span><span /></div>
    <div v-for="p in profiles" :key="p.user.id" class="strow static tprofcols">
      <span class="userlink"><img :src="avatarUrl(p.user)" alt="" /><b>{{ p.user.name }}</b></span>
      <span class="m">{{ p.claimCategoryId ? catName(p.claimCategoryId) : 'Option default' }}</span>
      <span class="m trename"><code v-if="p.claimRenameTemplate">{{ p.claimRenameTemplate }}</code><template v-else>None</template></span>
      <span class="m">{{ p.claimMessage ? 'Custom' : 'Default' }}</span>
      <span class="scell">
        <button v-if="data.isAdmin || p.user.id === data.userId" type="button" class="pill sm" @click="openEditor(p.user, p)">Edit</button>
      </span>
    </div>
  </div>

  <template v-if="editing">
    <div class="shead spread csec">
      <h2>{{ editing.user.id === data.userId ? 'Your claim profile' : `${editing.user.name}'s claim profile` }}</h2>
      <div class="sheadend"><button type="button" class="pill sm" @click="editing = null">Close</button></div>
    </div>
    <div class="box gcard gopen">
      <div class="grow">
        <b>Claim category</b>
        <small>Where the channel moves when this person claims a ticket.</small>
        <Pick v-model="category" :options="categoryOptions" placeholder="Use option default" search="Search categories" label="Claim category" class="gsel" />
      </div>
      <div class="grow">
        <b>Channel name on claim</b>
        <small>Renames the channel when this person claims it.</small>
        <input v-model="editing.rename" class="field" maxlength="100" placeholder="claimed-{ticket.case}" aria-label="Channel name on claim" @blur="saveRename" @keydown.enter.prevent="saveRename" />
      </div>
      <div class="grow">
        <b>Claim message</b>
        <small>Posted in the ticket when this person claims it.</small>
        <TicketScriptEditor v-model="editing.message" :default-text="data.defaults.messages.claim" :rows="5" :previewing="previewing" label="Claim message" style="margin-top: 10px" @preview="previewMessage" />
      </div>
      <div class="gfoot">
        <span>Blank uses the option's own claim message.</span>
        <button type="button" class="pill sm glight" :disabled="editing.message.trim() === editing.saved.message" @click="saveProfile({ message: editing.message }, 'Claim message updated.')">Save</button>
      </div>
    </div>
  </template>

  <Modal v-if="pickingMember" title="Edit someone's profile" sub="Pick a member." action="Close" @close="pickingMember = false" @submit="pickingMember = false">
    <div class="mfield">
      <input v-model="memberSearch" class="field" placeholder="Search by name or ID" aria-label="Search members" />
      <div v-if="foundMembers.length" class="mlist">
        <button v-for="u in foundMembers" :key="u.id" type="button" class="mopt" @click="selectMember(u)">
          <img :src="avatarUrl(u)" alt="" /><span>{{ u.name }}</span>
        </button>
      </div>
    </div>
  </Modal>
</template>

<style scoped>
.grow > .field, .mfield > .field, .mfield .field { flex: none; height: 44px; border-radius: 14px; }
.tstatsbar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; justify-content: flex-end; }
.trename code { font: 12.5px ui-monospace, SFMono-Regular, Menlo, monospace; overflow-wrap: anywhere; }
</style>
