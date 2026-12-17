<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { defaultBanner } from '../art.ts'
import { avatarUrl, inActivity, logout, me } from '../session.ts'
import { keep, peek } from '../cache.ts'
import { toast } from '../toast.ts'

type Guild = { id: string; name: string; icon: string | null; banner: string | null; owner: boolean; manage: boolean; added: boolean; invite: string | null }

const guilds = ref<Guild[] | null>(null)
const failed = ref(false)
const tab = ref<'all' | 'added' | 'add'>('all')
const query = ref('')
const searchInput = ref<HTMLInputElement>()
const tabsEl = ref<HTMLElement>()

const tabs = computed(() => {
  const list = guilds.value ?? []
  return [
    { key: 'all' as const, label: 'All', n: list.length },
    { key: 'added' as const, label: 'With bloob', n: list.filter((g) => g.added).length },
    { key: 'add' as const, label: 'Add bloob', n: list.filter((g) => !g.added).length }
  ]
})

const shown = computed(() => {
  const q = query.value.trim().toLowerCase()
  return (guilds.value ?? []).filter(
    (g) => (tab.value === 'all' || (tab.value === 'added') === g.added) && (!q || g.name.toLowerCase().includes(q))
  )
})

function iconUrl(g: Guild): string | null {
  return g.icon ? `https://cdn.discordapp.com/icons/${g.id}/${g.icon}.webp?size=160` : null
}

// the card's banner: the server's own, else its icon blurred, else bloob's default
function banner(g: Guild): { backgroundImage: string; blur: boolean } {
  if (g.banner) return { backgroundImage: `url(https://cdn.discordapp.com/banners/${g.id}/${g.banner}.webp?size=480)`, blur: false }
  if (g.icon) return { backgroundImage: `url(${iconUrl(g)})`, blur: true }
  return { backgroundImage: defaultBanner(g.id), blur: false }
}

function initials(name: string): string {
  return name.split(/\s+/).map((w) => w[0]).join('').slice(0, 3)
}

// slide the highlight under the active tab
function moveHighlight() {
  const active = tabsEl.value?.querySelector<HTMLElement>('button.on')
  if (!active || !tabsEl.value) return
  tabsEl.value.style.setProperty('--x', `${active.offsetLeft}px`)
  tabsEl.value.style.setProperty('--w', `${active.offsetWidth}px`)
}
watch([tab, tabs], () => nextTick(moveHighlight))

// "/" jumps to the search
function onKey(e: KeyboardEvent) {
  if (e.key === '/' && document.activeElement?.tagName !== 'INPUT') {
    e.preventDefault()
    searchInput.value?.focus()
  }
}

onMounted(async () => {
  window.addEventListener('keydown', onKey)
  guilds.value = peek('/api/guilds') ?? guilds.value
  const res = await fetch('/api/guilds').catch(() => null)
  if (res?.ok) guilds.value = keep('/api/guilds', await res.json())
  else {
    failed.value = true
    toast.error("Couldn't load your servers", 'Discord didn\'t answer. Refresh to try again.')
  }
  await document.fonts.ready
  nextTick(moveHighlight)
})
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<template>
  <main v-if="me" class="home">
    <header class="bar">
      <img src="/logo.png" alt="bloob" class="brand" />
      <div class="me">
        <img :src="avatarUrl(me)" alt="" class="av" />
        <span>{{ me.username }}</span>
        <button v-if="!inActivity" class="pill sm" @click="logout">Log out</button>
      </div>
    </header>

    <div class="head">
      <div>
        <h1>Your servers</h1>
        <p class="m">Pick a server to manage, or add bloob to one you run.</p>
      </div>
      <label class="search">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></svg>
        <input ref="searchInput" v-model="query" type="text" placeholder="Find a server" />
        <button v-if="query" type="button" class="clear" aria-label="Clear search" @click="query = ''; searchInput?.focus()">×</button>
        <kbd v-else>/</kbd>
      </label>
    </div>

    <hr />

    <p v-if="failed" class="err">Couldn't load your servers from Discord. Refresh to try again.</p>
    <template v-else-if="guilds">
      <div ref="tabsEl" class="tabs">
        <span class="hl" />
        <button v-for="t in tabs" :key="t.key" :class="{ on: tab === t.key }" @click="tab = t.key">
          {{ t.label }} <span class="n">{{ t.n }}</span>
        </button>
      </div>

      <ul class="grid">
        <li v-for="g in shown" :key="g.id" class="box server">
          <span class="sbanner"><i v-for="b in [banner(g)]" :key="g.id" :class="{ blur: b.blur }" :style="{ backgroundImage: b.backgroundImage }" /></span>
          <span class="icon" :class="{ dicon: !g.icon }">
            <img v-if="iconUrl(g)" :src="iconUrl(g)!" alt="" />
            <template v-else>{{ initials(g.name) }}</template>
          </span>
          <strong>{{ g.name }}</strong>
          <span class="role">{{ g.owner ? 'Owner' : g.manage ? 'Manager' : 'Member' }}</span>
          <RouterLink v-if="g.added" :to="`/server/${g.id}`" class="pill">Open <span class="long">dashboard </span><span aria-hidden="true">→</span></RouterLink>
          <a v-else :href="g.invite!" target="_blank" rel="noopener" class="pill">Add bloob <span aria-hidden="true">+</span></a>
        </li>
        <li v-if="!query && tab !== 'added'">
          <a href="/api/invite" target="_blank" rel="noopener" class="box server add">
            <span class="plus" aria-hidden="true">+</span>
            <strong>Add server</strong>
            <span class="m">Add bloob to another server</span>
          </a>
        </li>
      </ul>
      <div v-if="!shown.length && (query || tab === 'added')" class="box empty">
        <span class="eicon">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><rect x="4" y="4" width="16" height="7" rx="2" /><rect x="4" y="13" width="16" height="7" rx="2" /><path d="M8 7.5h.01M8 16.5h.01" /></svg>
        </span>
        <strong>{{ query ? 'Nothing matches' : 'No servers here' }}</strong>
        <span class="m">{{ query ? 'Try a different name, or switch tabs.' : 'Switch tabs to see your other servers.' }}</span>
      </div>
    </template>
  </main>
</template>
