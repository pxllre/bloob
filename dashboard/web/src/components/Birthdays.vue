<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { computeCountdown } from '../birthday.ts'
import { keep, peek } from '../cache.ts'
import { toast } from '../toast.ts'
import Icon from './Icon.vue'

type User = { id: string; name: string; avatar: string | null; guildAvatar?: string | null }
type RawBirthday = { user: User; month: number; day: number; timezone: string | null }

// Overview's upcoming birthdays: uses each member's saved timezone when they have one, else UTC (matching BirthdayService)
const props = defineProps<{ guild: { id: string } }>()
const raw = ref<RawBirthday[] | null>(null)
const now = ref(Date.now())
let timer = 0

onMounted(async () => {
  timer = window.setInterval(() => (now.value = Date.now()), 30_000)
  const url = `/api/guilds/${props.guild.id}/birthdays`
  raw.value = peek<{ birthdays: RawBirthday[] }>(url)?.birthdays ?? raw.value
  const res = await fetch(url).catch(() => null)
  if (res?.ok) raw.value = keep(url, (await res.json()) as { birthdays: RawBirthday[] }).birthdays
  else {
    raw.value = []
    toast.error("Couldn't load upcoming birthdays", 'Refresh to try again.')
  }
})
onBeforeUnmount(() => clearInterval(timer))

const avatar = (p: User) =>
  p.guildAvatar
    ? `https://cdn.discordapp.com/guilds/${props.guild.id}/users/${p.id}/avatars/${p.guildAvatar}.webp?size=48`
    : p.avatar
      ? `https://cdn.discordapp.com/avatars/${p.id}/${p.avatar}.webp?size=48`
      : `https://cdn.discordapp.com/embed/avatars/${Number((BigInt(p.id) >> 22n) % 6n)}.png`

const upcoming = computed(() => {
  if (!raw.value) return []
  const nowMs = now.value
  return raw.value
    .map((b) => ({ ...b, ...computeCountdown(b.month, b.day, b.timezone, nowMs) }))
    .sort((a, b) => a.sortMs - b.sortMs || a.user.name.localeCompare(b.user.name))
})

const todays = computed(() => upcoming.value.filter((b) => b.today))
const nextUp = computed(() => upcoming.value.find((b) => !b.today) ?? null)
</script>

<template>
  <section class="box bdaybox">
    <div class="lhead">
      <span class="tile"><Icon name="cake" /></span>
      <div>
        <h2>Upcoming birthdays <RouterLink :to="`/server/${guild.id}/birthdays`" class="viewall">Manage →</RouterLink></h2>
        <p v-if="!raw" class="m">Members who set their birthday with bloob.</p>
        <p v-else-if="todays.length === 1" class="m">
          <b>{{ todays[0].user.name }}</b>'s birthday is today<template v-if="nextUp"> · next up: <b>{{ nextUp.user.name }}</b> {{ nextUp.label === 'Tomorrow' ? 'tomorrow' : nextUp.label }}</template>.
        </p>
        <p v-else-if="todays.length === 2" class="m">
          <b>{{ todays[0].user.name }}</b> and <b>{{ todays[1].user.name }}</b> celebrate today.
        </p>
        <p v-else-if="todays.length > 2" class="m">
          <b>{{ todays[0].user.name }}</b> and {{ todays.length - 1 }} others celebrate today.
        </p>
        <p v-else-if="nextUp" class="m">
          Next up: <b>{{ nextUp.user.name }}</b> {{ nextUp.label === 'Tomorrow' ? 'tomorrow' : nextUp.label }}.
        </p>
        <p v-else class="m">Members who set their birthday with bloob.</p>
      </div>
      <span v-if="raw?.length" class="bcount">{{ raw.length }} {{ raw.length === 1 ? 'birthday' : 'birthdays' }}</span>
    </div>

    <div v-if="raw" class="lbody">
      <div v-if="upcoming.length" class="bgrid" :class="{ single: upcoming.length === 1 }">
        <RouterLink v-for="b in upcoming" :key="b.user.id" :to="`/server/${guild.id}/members/${b.user.id}`" class="entry bentry">
          <img :src="avatar(b.user)" alt="" />
          <div class="etext">
            <span><b>{{ b.user.name }}</b></span>
            <span class="why" :title="b.isUtc ? 'Using UTC (no timezone set)' : b.tz">{{ b.dateLabel }}</span>
          </div>
          <span class="when bwhen" :class="{ today: b.today, soon: !b.today && b.soon }" :title="b.isUtc ? 'In UTC (default)' : `In ${b.tz}`">
            {{ b.label }}
          </span>
        </RouterLink>
      </div>
      <p v-else class="none">No birthdays set in this server yet.</p>
    </div>
    <div v-else class="sk sk-box" style="height: 120px" />
  </section>
</template>
