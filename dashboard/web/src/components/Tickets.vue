<script setup lang="ts">
import { computed, ref } from 'vue'
import { keep, peek } from '../cache.ts'
import Tabs from './Tabs.vue'
import TicketsForms from './tickets/TicketsForms.vue'
import TicketsList from './tickets/TicketsList.vue'
import TicketsOptions from './tickets/TicketsOptions.vue'
import TicketsPanels from './tickets/TicketsPanels.vue'
import TicketsSettings from './tickets/TicketsSettings.vue'
import TicketsStaff from './tickets/TicketsStaff.vue'
import type { TicketCallFn, TicketsBootstrap } from './tickets/types.ts'
import './tickets/tickets.css'

const props = defineProps<{ guild: { id: string; name: string } }>()
const url = computed(() => `/api/guilds/${props.guild.id}/tickets`)
const data = ref<TicketsBootstrap | null>(peek<TicketsBootstrap>(url.value))
const failed = ref(false)

async function load() {
  const res = await fetch(url.value).catch(() => null)
  if (res?.ok) {
    data.value = keep(url.value, (await res.json()) as TicketsBootstrap)
    failed.value = false
  } else {
    failed.value = !data.value
  }
}
load()

const call: TicketCallFn = async (path, method, body) => {
  const res = await fetch(url.value + path, {
    method,
    headers: body ? { 'content-type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined
  }).catch(() => null)
  const out = res ? await res.json().catch(() => null) : null
  return { ok: !!res?.ok, status: res?.status ?? 0, out }
}

type TabKey = 'settings' | 'panels' | 'options' | 'forms' | 'tickets' | 'staff'
const tab = ref<TabKey>('settings')
const focusPanelId = ref<number | null>(null)

const TABS = computed(() => [
  { key: 'settings' as const, label: 'Settings' },
  { key: 'panels' as const, label: 'Panels', count: data.value?.panels.length || undefined },
  { key: 'options' as const, label: 'Options', count: data.value?.options.filter((o) => o.active).length || undefined },
  { key: 'forms' as const, label: 'Forms', count: data.value?.forms.length || undefined },
  { key: 'tickets' as const, label: 'Tickets', count: data.value?.stats.open || undefined },
  { key: 'staff' as const, label: 'Staff & Stats' }
])

function openPanelOptions(panelId: number) {
  focusPanelId.value = panelId
  tab.value = 'options'
}
</script>

<template>
  <section class="intro">
    <div class="head">
      <div>
        <h1>Tickets</h1>
        <p class="m">Panels, options, intake forms, automations, live tickets, staff profiles and stats.</p>
      </div>
      <Tabs v-model="tab" :options="TABS" />
    </div>
    <hr />
  </section>

  <p v-if="failed" class="err">Couldn't load Tickets. Refresh to try again.</p>
  <div v-else-if="!data" class="box sk sk-box" style="height: 320px" />
  <div v-else class="tix">

  <TicketsSettings
    v-if="tab === 'settings'"
    :guild="guild"
    :data="data"
    :call="call"
    @reload="load"
    @jump="(t) => (tab = t)"
  />
  <TicketsPanels
    v-else-if="tab === 'panels'"
    :guild="guild"
    :data="data"
    :call="call"
    @reload="load"
    @open-options="openPanelOptions"
  />
  <TicketsOptions
    v-else-if="tab === 'options'"
    :guild="guild"
    :data="data"
    :call="call"
    :initial-panel-id="focusPanelId"
    @reload="load"
  />
  <TicketsForms
    v-else-if="tab === 'forms'"
    :data="data"
    :call="call"
    @reload="load"
  />
  <TicketsList
    v-else-if="tab === 'tickets'"
    :guild="guild"
    :data="data"
    :call="call"
    @reload="load"
  />
  <TicketsStaff
    v-else
    :guild="guild"
    :data="data"
    :call="call"
    @reload="load"
  />
  </div>
</template>
