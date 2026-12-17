<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { setTint, tintOf } from '../accent.ts'
import { defaultBanner } from '../art.ts'
import Access from '../components/Access.vue'
import Activity from '../components/Activity.vue'
import Appeals from '../components/Appeals.vue'
import BirthdaySettings from '../components/BirthdaySettings.vue'
import BotProfile from '../components/BotProfile.vue'
import Confessions from '../components/Confessions.vue'
import MusicSettings from '../components/MusicSettings.vue'
import Player from '../components/Player.vue'
import Icon from '../components/Icon.vue'
import MemberActivity from '../components/MemberActivity.vue'
import MemberProfile from '../components/MemberProfile.vue'
import Members from '../components/Members.vue'
import Filter from '../components/Filter.vue'
import Greetings from '../components/Greetings.vue'
import Levels from '../components/Levels.vue'
import Logs from '../components/Logs.vue'
import Moderation from '../components/Moderation.vue'
import Security from '../components/Security.vue'
import ServerSettings from '../components/ServerSettings.vue'
import Tickets from '../components/Tickets.vue'
import VoiceMaster from '../components/VoiceMaster.vue'
import { avatarUrl, inActivity, logout, me } from '../session.ts'
import { keep, peek } from '../cache.ts'
import { toast } from '../toast.ts'

type User = { id: string; name: string; avatar: string | null }
type Role = { id: string; name: string; color: number }
type Visibility = 'everyone' | 'member' | 'moderator' | 'owner'
// everyone in the server gets these; `activity` and `player` say whether its Activity and Player pages are open to them
type Base = { id: string; name: string; icon: string | null; banner: string | null; splash: string | null; members: number; online: number; activity: boolean; activityVisibility: Visibility; player: boolean; security: boolean }
type Guild = (Base & { manage: false }) | (Base & {
  manage: true
  isOwner: boolean
  admin: boolean
  appealsEnabled: boolean
  roles: Role[]
  owner: User
  fakeOwner: User | null
  jailRole: Role | null
  muteRole: Role | null
  boosterBaseRole: Role | null
})

// the sidebar: what's built opens, the rest of the bot's /overview panels wait their turn
const NAV = [
  {
    title: 'Server',
    items: [
      { key: '', label: 'Overview', icon: 'grid' },
      { key: 'activity', label: 'Activity', icon: 'levels' },
      { key: 'moderation', label: 'Moderation', icon: 'shield' },
      { key: 'members', label: 'Members', icon: 'team' },
      { key: 'appeals', label: 'Appeals', icon: 'mail' },
      { key: 'settings', label: 'Server', icon: 'sliders' },
      { key: 'profile', label: 'Bot profile', icon: 'robot' }
    ]
  },
  {
    title: 'Security',
    items: [
      { key: 'security', label: 'Security', icon: 'shield' },
      { key: 'filter', label: 'Filter', icon: 'filter' },
      { key: 'access', label: 'Access', icon: 'lock' }
    ]
  },
  {
    title: 'Community',
    items: [
      { key: 'welcome', label: 'Welcome', icon: 'join' },
      { key: 'boosts', label: 'Boosts', icon: 'gift' },
      { key: 'confessions', label: 'Confessions', icon: 'square' },
      { key: 'birthdays', label: 'Birthdays', icon: 'cake' },
      { key: 'levels', label: 'Levels', icon: 'levels' },
      { key: 'tickets', label: 'Tickets', icon: 'ticket' }
    ]
  },
  {
    title: 'Voice & logs',
    items: [
      { key: 'voicemaster', label: 'VoiceMaster', icon: 'mic' },
      { key: 'logs', label: 'Server Logs', icon: 'logs' }
    ]
  },
  {
    title: 'Music',
    items: [
      { key: 'player', label: 'Player', icon: 'music' },
      { key: 'music', label: 'Settings', icon: 'sliders' }
    ]
  }
]
const BUILT = new Set(['', 'access', 'activity', 'security', 'filter', 'moderation', 'members', 'appeals', 'settings', 'player', 'music', 'voicemaster', 'logs', 'welcome', 'boosts', 'confessions', 'birthdays', 'levels', 'tickets', 'profile'])

const route = useRoute()
const router = useRouter()
const id = computed(() => route.params.id as string)
const page = computed(() => (route.params.page as string | undefined) ?? '')
const sub = computed(() => (route.params.sub as string | undefined) ?? '')
const member = computed(() => (typeof route.query.member === 'string' ? route.query.member : null))
const current = computed(() => NAV.flatMap((g) => g.items).find((i) => i.key === page.value) ?? NAV[0].items[0])
const guild = ref<Guild | null>(null)
const loadingGuild = ref(true)
const error = ref('')
const query = ref('')
const searchInput = ref<HTMLInputElement>()
const collapsed = ref(false)
const drawer = ref(false)
const menu = ref(false)
const accountEl = ref<HTMLElement>()
// with a mouse the account menu opens on hover, and stays a moment after the pointer leaves so it can reach the menu
const canHover = matchMedia('(hover: hover)').matches
let closeTimer = 0
function hoverMenu(open: boolean) {
  if (!canHover) return
  clearTimeout(closeTimer)
  if (open) menu.value = true
  else closeTimer = window.setTimeout(() => (menu.value = false), 220)
}
// the account menu closes on a click anywhere else
function onDown(e: PointerEvent) {
  if (menu.value && !accountEl.value?.contains(e.target as Node)) menu.value = false
}
const mac = /Mac|iPhone|iPad/.test(navigator.platform)

// people who can't manage the server get Birthdays (upcoming list + their own birthday), plus Activity and Player when open to them;
// Security follows the bot's antinuke/antiraid rule (owner, fake owner or security admin) for everyone
const groups = computed(() => {
  const q = query.value.trim().toLowerCase()
  const g = guild.value
  const open = (key: string) =>
    key === 'security'
      ? !!g?.security
      : g?.manage
        ? true
        : key === 'birthdays' || (key === 'activity' && !!g?.activity) || (key === 'player' && !!g?.player)
  return NAV.map((n) => ({ ...n, items: n.items.filter((i) => open(i.key) && (!q || i.label.toLowerCase().includes(q))) })).filter((n) => n.items.length)
})

async function loadGuild() {
  error.value = ''
  const gid = id.value
  const url = `/api/guilds/${gid}`
  const hit = peek<Guild>(url)
  guild.value = hit ?? (guild.value?.id === gid ? guild.value : null)
  loadingGuild.value = !guild.value
  const res = await fetch(url).catch(() => null)
  if (id.value !== gid) return
  loadingGuild.value = false
  if (res?.ok) {
    guild.value = keep(url, await res.json())
    const g = guild.value!
    if (!g.manage && page.value === '') router.replace(`/server/${gid}/${g.activity ? 'activity' : g.player ? 'player' : 'birthdays'}`)
  } else {
    guild.value = null
    error.value = res?.status === 404 ? "bloob isn't in this server, or you aren't." : "Couldn't load this server from Discord. Try again."
    toast.error(res?.status === 404 ? 'Server not found' : "Couldn't load this server", error.value)
  }
}

watch(id, () => loadGuild(), { immediate: true })

onMounted(() => {
  window.addEventListener('keydown', onKey)
  window.addEventListener('pointerdown', onDown)
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey)
  window.removeEventListener('pointerdown', onDown)
  clearTimeout(closeTimer)
})
watch(page, () => {
  drawer.value = false
  menu.value = false
})

// Ctrl K / ⌘K jumps to the settings search
function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape') menu.value = false
  if (e.key.toLowerCase() === 'k' && (e.ctrlKey || e.metaKey)) {
    e.preventDefault()
    drawer.value = true
    searchInput.value?.focus()
  }
}
function toggleSide() {
  if (matchMedia('(max-width: 900px)').matches) drawer.value = !drawer.value
  else collapsed.value = !collapsed.value
}

const iconUrl = (g: { id: string; icon: string | null }, size = 96) => (g.icon ? `https://cdn.discordapp.com/icons/${g.id}/${g.icon}.webp?size=${size}` : null)
// the server's banner, else its invite splash, else its icon blown up and blurred, else bloob's default
const hero = computed(() => {
  const g = guild.value
  if (!g) return null
  if (g.banner) return { url: `https://cdn.discordapp.com/banners/${g.id}/${g.banner}.webp?size=600`, blur: false }
  if (g.splash) return { url: `https://cdn.discordapp.com/splashes/${g.id}/${g.splash}.webp?size=600`, blur: false }
  const icon = iconUrl(g, 160)
  return icon ? { url: icon, blur: true } : { image: defaultBanner(g.id), blur: false }
})
// the page glows in the banner's colour
watch(
  () => hero.value?.url,
  async (url) => {
    const rgb = url ? await tintOf(url) : null
    if (url === hero.value?.url) setTint('server', rgb)
  },
  { immediate: true }
)
onBeforeUnmount(() => setTint('server', null))
const compact = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 })

const WHO: Record<Visibility, string> = { everyone: 'everyone', member: 'members who joined 7+ days ago', moderator: 'moderators', owner: 'the owner' }
</script>

<template>
  <div class="dash" :class="{ collapsed, drawer }">
    <aside class="side">
      <div class="hero">
        <span v-if="hero" class="banner" :class="{ blur: hero.blur }" :style="{ backgroundImage: hero.url ? `url(${hero.url})` : hero.image }" />
        <span v-else-if="loadingGuild" class="banner sk" />
        <RouterLink to="/" class="heroback" aria-label="Your servers"><Icon name="back" /></RouterLink>
        <div v-if="guild" class="gprofile">
          <span class="gicon" :class="{ dicon: !guild.icon }">
            <img v-if="guild.icon" :src="iconUrl(guild)!" alt="" />
            <template v-else>{{ guild.name.slice(0, 2) }}</template>
          </span>
          <span class="gtext">
            <strong>{{ guild.name }}</strong>
            <span v-if="guild.manage" class="gmeta">
              <span><i class="dot" />{{ compact.format(guild.members) }} members</span>
              <span><i class="dot online" />{{ compact.format(guild.online) }} online</span>
            </span>
          </span>
        </div>
        <div v-else-if="loadingGuild" class="gprofile">
          <span class="gicon sk" />
          <span class="gtext"><span class="sk" style="width: 120px; height: 14px" /><span class="sk" style="width: 150px; height: 10px; margin-top: 7px" /></span>
        </div>
      </div>

      <label class="find">
        <Icon name="search" />
        <input ref="searchInput" v-model="query" placeholder="Search settings" aria-label="Search settings" @keydown.esc="query = ''" />
        <kbd>{{ mac ? '⌘K' : 'Ctrl K' }}</kbd>
      </label>

      <nav v-if="loadingGuild && !guild" aria-hidden="true">
        <div v-for="n in [5, 3, 4]" :key="n" class="group">
          <span class="sk navsk-title" />
          <span v-for="i in n" :key="i" class="navsk"><span class="sk" /><span class="sk" :style="{ width: `${60 + ((i * 37 + n * 13) % 60)}px` }" /></span>
        </div>
      </nav>
      <nav v-if="guild && groups.length">
        <div v-for="g in groups" :key="g.title" class="group">
          <span class="gtitle">{{ g.title }}</span>
          <template v-for="i in g.items" :key="i.key">
            <RouterLink v-if="BUILT.has(i.key)" :to="i.key ? `/server/${id}/${i.key}` : `/server/${id}`" class="item" :class="{ on: i.key === page }">
              <Icon :name="i.icon" />{{ i.label }}
            </RouterLink>
            <span v-else class="item off"><Icon :name="i.icon" />{{ i.label }}</span>
          </template>
        </div>
      </nav>

      <div v-if="me" ref="accountEl" class="account" @mouseenter="hoverMenu(true)" @mouseleave="hoverMenu(false)">
        <Transition name="amenu">
          <div v-if="menu" class="amenu" role="menu">
            <RouterLink to="/" class="aitem" role="menuitem" style="--i: 4">Your servers</RouterLink>
            <a href="https://cmds.bloob.lol" target="_blank" rel="noopener" class="aitem" role="menuitem" style="--i: 3">Commands</a>
            <a href="https://discord.gg/cupi" target="_blank" rel="noopener" class="aitem" role="menuitem" style="--i: 2">Support server</a>
            <hr />
            <button v-if="!inActivity" type="button" class="aitem" role="menuitem" style="--i: 1" @click="logout">Log out</button>
          </div>
        </Transition>
        <button type="button" class="acard" :aria-expanded="menu" aria-haspopup="menu" @click="menu = canHover || !menu">
          <img :src="avatarUrl(me)" alt="" class="aav" />
          <span class="atext">
            <strong>{{ me.username }}</strong>
            <span>Signed in with Discord</span>
          </span>
          <Icon name="chevron" class="achev" />
        </button>
      </div>
    </aside>
    <div class="scrim" @click="drawer = false" />

    <div class="body">
      <header class="topbar">
        <button type="button" class="iconbtn" aria-label="Toggle the sidebar" @click="toggleSide"><Icon name="panel" /></button>
        <nav v-if="guild" class="crumbs" aria-label="Breadcrumb">
          <RouterLink :to="guild.manage ? `/server/${id}` : `/server/${id}/${guild.activity ? 'activity' : guild.player ? 'player' : 'birthdays'}`" class="crumb">{{ guild.name }}</RouterLink>
          <Icon name="chevron" class="sep" />
          <RouterLink :to="page ? `/server/${id}/${page}` : `/server/${id}`" class="crumb" :class="{ here: !sub }">{{ current.label }}</RouterLink>
          <template v-if="sub">
            <Icon name="chevron" class="sep" />
            <span class="crumb here crumbid">{{ sub }}</span>
          </template>
        </nav>
      </header>

      <main class="content">
        <div class="wrap">
          <div v-if="error" class="box empty">
            <span class="eicon"><Icon name="alert" /></span>
            <strong>Couldn't load this server</strong>
            <p class="m">{{ error }}</p>
            <button type="button" class="pill sm" style="margin-top: 10px" @click="loadGuild">Try again</button>
          </div>
          <template v-else-if="loadingGuild && !guild">
            <section class="intro">
              <div class="head">
                <div>
                  <span class="sk" style="width: 240px; height: 34px" />
                  <span class="sk sk-line" style="width: 320px; margin-top: 12px" />
                </div>
              </div>
              <hr />
            </section>
            <div class="metrics">
              <div v-for="n in 4" :key="n" class="metric"><span class="sk sk-line" style="width: 90px" /><span class="sk sk-val" /></div>
            </div>
            <div class="box sk sk-box" style="height: 280px; margin-top: 18px" />
          </template>
          <template v-else-if="guild && page === 'activity'">
            <MemberProfile v-if="guild.manage && member" :guild="guild" :member-id="member" />
            <MemberActivity v-else-if="guild.activity && member" :guild="guild" :member="member" />
            <Activity v-else-if="guild.activity" :guild="guild" />
            <p v-else class="m">Only {{ WHO[guild.activityVisibility] }} can see {{ guild.name }}'s activity.</p>
          </template>
          <template v-else-if="guild && page === 'player'">
            <Player v-if="guild.manage || guild.player" :key="guild.id" :guild="guild" />
            <p v-else class="m">{{ guild.name }}'s managers chose who can use the player, and it isn't open to you.</p>
          </template>
          <template v-else-if="guild && page === 'security'">
            <Security v-if="guild.security" :key="guild.id" :guild="guild" />
            <p v-else class="m">Only the owner and {{ guild.name }}'s security admins can change antinuke and antiraid.</p>
          </template>
          <template v-else-if="guild && page === 'birthdays'">
            <BirthdaySettings :key="guild.id" :guild="guild" />
          </template>
          <p v-else-if="guild && !guild.manage" class="m">
            You need Manage Server in {{ guild.name }} to change bloob's settings there.
            <RouterLink v-if="guild.activity" :to="`/server/${id}/activity`">See its activity</RouterLink>
            <RouterLink v-else :to="`/server/${id}/birthdays`">See birthdays</RouterLink>
          </p>
          <template v-else-if="guild?.manage">
            <Activity v-if="page === ''" :guild="guild" summary />
            <Moderation v-else-if="page === 'moderation'" :guild="guild" />
            <Filter v-else-if="page === 'filter'" :key="guild.id" :guild="guild" />
            <template v-else-if="page === 'access'">
              <Access v-if="guild.admin || guild.isOwner || guild.fakeOwner?.id === me?.id" :key="guild.id" :guild="guild" />
              <p v-else class="m">You need Administrator in {{ guild.name }} to change who can run bloob's commands, like /access.</p>
            </template>
            <MemberProfile v-else-if="page === 'members' && sub" :guild="guild" :member-id="sub" />
            <Members v-else-if="page === 'members'" :guild="guild" />
            <Appeals v-else-if="page === 'appeals'" :guild="guild" />
            <ServerSettings v-else-if="page === 'settings'" :key="guild.id" :guild="guild" />
            <BotProfile v-else-if="page === 'profile'" :key="guild.id" :guild="guild" />
            <MusicSettings v-else-if="page === 'music'" :key="guild.id" :guild="guild" />
            <Logs v-else-if="page === 'logs'" :key="guild.id" :guild="guild" />
            <Greetings v-else-if="page === 'welcome' || page === 'boosts'" :key="`${guild.id}-${page}`" :guild="guild" :page="page" />
            <Confessions v-else-if="page === 'confessions'" :key="guild.id" :guild="guild" />
            <Tickets v-else-if="page === 'tickets'" :key="guild.id" :guild="guild" />
            <template v-else-if="page === 'levels'">
              <Levels v-if="guild.admin" :key="guild.id" :guild="guild" />
              <p v-else class="m">You need Administrator in {{ guild.name }} to change Levels, like /levels menu.</p>
            </template>
            <template v-else-if="page === 'voicemaster'">
              <VoiceMaster v-if="guild.admin" :key="guild.id" :guild="guild" />
              <p v-else class="m">You need Administrator in {{ guild.name }} to change VoiceMaster, like /voicemaster menu.</p>
            </template>
          </template>
        </div>
      </main>
    </div>
  </div>
</template>
