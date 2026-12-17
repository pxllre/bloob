<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { defaultBanner } from '../art.ts'
import { toast } from '../toast.ts'

type Kind = 'ban' | 'timeout' | 'jail' | 'mute'
type Punishment = {
  kind: Kind
  label: string
  reason: string | null
  since: string | null
  until: string | null
  caseId: number | null
  questions: { label: string; required: boolean }[]
  appeal: { status: 'pending' | 'approved' | 'denied'; at: string; reviewedAt: string | null } | null
}
type Page = {
  closed: boolean
  guild: { id: string; name: string; icon: string | null; banner: string | null; splash: string | null }
  user: { id: string; username: string; avatar: string | null } | null
  punishments: Punishment[]
}

const route = useRoute()
const slug = route.params.slug as string
const failedLogin = 'error' in route.query
const data = ref<Page | null>(null)
const missing = ref(false)
const picked = ref<Kind | null>(null)
// not banned: the page says so, and "Appeal another punishment" opens the rest (jail, mute, timeout; never kicks)
const other = ref(false)
const answers = ref<string[]>([])
const sending = ref(false)

async function load() {
  const res = await fetch(`/api/appeal/${encodeURIComponent(slug)}`).catch(() => null)
  if (res?.ok) {
    data.value = await res.json()
    const list = data.value!.punishments
    if (!list.some((p) => p.kind === picked.value)) picked.value = (list.find((p) => p.kind === 'ban') ?? list[0])?.kind ?? null
  } else if (res?.status === 404) missing.value = true
  else toast.error("Couldn't load this appeal page", 'Refresh to try again.')
}
load()

const banned = computed(() => data.value?.punishments.some((p) => p.kind === 'ban') ?? false)
const showing = computed(() => banned.value || other.value)
const current = computed(() => (showing.value ? (data.value?.punishments.find((p) => p.kind === picked.value) ?? null) : null))
const title = computed(() => (current.value && current.value.kind !== 'ban' ? `${current.value.label} appeal` : 'Ban appeal'))

// the server's banner, else its invite splash, else its icon blown up and blurred, else bloob's default (like the sidebar)
const hero = computed(() => {
  const g = data.value?.guild
  if (!g) return null
  if (g.banner) return { image: `url(https://cdn.discordapp.com/banners/${g.id}/${g.banner}.webp?size=1024)`, blur: false }
  if (g.splash) return { image: `url(https://cdn.discordapp.com/splashes/${g.id}/${g.splash}.webp?size=1024)`, blur: false }
  if (g.icon) return { image: `url(https://cdn.discordapp.com/icons/${g.id}/${g.icon}.webp?size=256)`, blur: true }
  return { image: defaultBanner(g.id), blur: false }
})

// each punishment's form: the server's own questions, else the standard three (server/appeals.ts)
watch(() => current.value?.kind, () => (answers.value = (current.value?.questions ?? []).map(() => '')))
const MAX = 1000

const icon = (g: Page['guild']) => (g.icon ? `https://cdn.discordapp.com/icons/${g.id}/${g.icon}.webp?size=128` : null)
const avatar = (u: NonNullable<Page['user']>) =>
  u.avatar ? `https://cdn.discordapp.com/avatars/${u.id}/${u.avatar}.webp?size=64` : `https://cdn.discordapp.com/embed/avatars/${Number((BigInt(u.id) >> 22n) % 6n)}.png`
const date = (at: string) => new Date(at).toLocaleString('en', { month: 'short', day: 'numeric', year: 'numeric', hour: '2-digit', minute: '2-digit' })
const ready = computed(() => !sending.value && !!current.value?.questions.every((q, i) => !q.required || answers.value[i]?.trim()))

function appealOther() {
  other.value = true
  picked.value = data.value?.punishments[0]?.kind ?? null
}

async function notMe() {
  await fetch('/auth/appeal/logout', { method: 'POST' })
  location.href = `/auth/appeal?slug=${encodeURIComponent(slug)}`
}

async function send() {
  if (!current.value || !ready.value) return
  sending.value = true
  const res = await fetch(`/api/appeal/${encodeURIComponent(slug)}`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ kind: current.value.kind, answers: answers.value })
  }).catch(() => null)
  sending.value = false
  if (res?.ok) {
    toast.success('Appeal sent', "bloob will DM you when it's decided.")
    answers.value = answers.value.map(() => '')
    await load()
  } else if (res?.status === 409) {
    toast.info('Already handled', 'This appeal was already sent, or the punishment is gone.')
    await load()
  } else toast.error("Couldn't send your appeal", 'Try again in a moment.')
}
</script>

<template>
  <main class="apl">
    <div class="aplhero">
      <span v-if="hero" class="aplbanner" :class="{ blur: hero.blur }" :style="{ backgroundImage: hero.image }" />
      <span v-else-if="!missing" class="aplbanner sk" />
    </div>

    <div class="aplcol">
      <template v-if="missing">
        <h1>Appeal</h1>
        <p class="m apllead">There's no appeal page at <b>bloob.lol/appeal/{{ slug }}</b>.</p>
      </template>

      <template v-else-if="data">
        <span class="aplicon" :class="{ dicon: !data.guild.icon }">
          <img v-if="data.guild.icon" :src="icon(data.guild)!" alt="" />
          <template v-else>{{ data.guild.name.slice(0, 2) }}</template>
        </span>
        <h1>{{ title }}</h1>
        <p class="m aplguild">{{ data.guild.name }}</p>

        <section v-if="data.closed" class="aplsec">
          <h2>Appeals are closed</h2>
          <p class="m">{{ data.guild.name }} isn't taking appeals right now.</p>
        </section>

        <section v-else-if="!data.user" class="aplsec">
          <p class="m apllead">Sign in with Discord so the server knows who's appealing.</p>
          <a class="discordbtn" :href="`/auth/appeal?slug=${slug}`">
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path
                d="M20.317 4.37a19.79 19.79 0 0 0-4.885-1.515.074.074 0 0 0-.079.037c-.21.375-.444.865-.608 1.25a18.27 18.27 0 0 0-5.487 0 12.64 12.64 0 0 0-.617-1.25.077.077 0 0 0-.079-.037A19.74 19.74 0 0 0 3.677 4.37a.07.07 0 0 0-.032.027C.533 9.046-.32 13.58.099 18.057a.082.082 0 0 0 .031.057 19.9 19.9 0 0 0 5.993 3.03.078.078 0 0 0 .084-.028c.462-.63.874-1.295 1.226-1.994a.076.076 0 0 0-.041-.106 13.1 13.1 0 0 1-1.872-.892.077.077 0 0 1-.008-.128c.126-.094.252-.192.372-.291a.074.074 0 0 1 .078-.01c3.928 1.793 8.18 1.793 12.062 0a.074.074 0 0 1 .078.01c.12.098.246.198.373.292a.077.077 0 0 1-.006.127 12.3 12.3 0 0 1-1.873.892.077.077 0 0 0-.041.107c.36.698.772 1.362 1.225 1.993a.076.076 0 0 0 .084.028 19.84 19.84 0 0 0 6.002-3.03.077.077 0 0 0 .032-.054c.5-5.177-.838-9.674-3.549-13.66a.061.061 0 0 0-.031-.03zM8.02 15.33c-1.183 0-2.157-1.085-2.157-2.419 0-1.333.956-2.419 2.157-2.419 1.21 0 2.176 1.096 2.157 2.42 0 1.333-.956 2.418-2.157 2.418zm7.975 0c-1.183 0-2.157-1.085-2.157-2.419 0-1.333.955-2.419 2.157-2.419 1.21 0 2.176 1.096 2.157 2.42 0 1.333-.946 2.418-2.157 2.418z"
              />
            </svg>
            Sign in with Discord
          </a>
          <p class="aplnote">bloob is added to your apps so it can DM you the decision.</p>
          <p v-if="failedLogin" class="err">Discord sign-in didn't finish. Try again.</p>
        </section>

        <template v-else>
          <div class="aplwho">
            <img :src="avatar(data.user)" alt="" />
            <span>Signed in as <b>{{ data.user.username }}</b></span>
            <button type="button" class="notme" @click="notMe">Not you?</button>
          </div>

          <section v-if="!showing" class="aplsec">
            <h2>You aren't banned</h2>
            <p class="m">There's nothing to appeal, this account isn't banned from {{ data.guild.name }}.</p>
            <button type="button" class="pill sm aplother" @click="appealOther">Appeal another punishment</button>
          </section>

          <section v-else-if="!data.punishments.length" class="aplsec">
            <h2>Nothing else to appeal</h2>
            <p class="m">This account has no jail, mute or timeout in {{ data.guild.name }}.</p>
          </section>

          <template v-else>
            <div v-if="data.punishments.length > 1" class="akinds">
              <button v-for="p in data.punishments" :key="p.kind" type="button" class="fchip" :class="{ on: p.kind === picked }" @click="picked = p.kind">
                {{ p.label }}
              </button>
            </div>

            <dl v-if="current" class="apldl">
              <div><dt>Punishment</dt><dd>{{ current.label }}<span v-if="current.caseId" class="m"> · case #{{ current.caseId }}</span></dd></div>
              <div v-if="current.reason"><dt>Reason</dt><dd>{{ current.reason }}</dd></div>
              <div v-if="current.since"><dt>Since</dt><dd>{{ date(current.since) }}</dd></div>
              <div v-if="current.until"><dt>Ends</dt><dd>{{ date(current.until) }}</dd></div>
            </dl>

            <section v-if="current?.appeal" class="aplsec">
              <template v-if="current.appeal.status === 'pending'">
                <h2>Your appeal is waiting for review</h2>
                <p class="m">You sent it {{ date(current.appeal.at) }}. bloob will DM you when it's decided.</p>
              </template>
              <template v-else-if="current.appeal.status === 'denied'">
                <h2>Your appeal was denied</h2>
                <p class="m">The staff of {{ data.guild.name }} decided to keep this {{ current.label.toLowerCase() }}.</p>
              </template>
              <template v-else>
                <h2>Your appeal was approved</h2>
                <p class="m">It can take a minute to be lifted.</p>
              </template>
            </section>

            <form v-else-if="current" class="aform" @submit.prevent="send">
              <label v-for="(q, i) in current.questions" :key="`${current.kind}-${i}`">
                <span>{{ q.label }} <i v-if="!q.required">Optional</i></span>
                <textarea v-model="answers[i]" :maxlength="MAX" :rows="q.required ? 3 : 2" :required="q.required" />
              </label>
              <button type="submit" class="pill" :disabled="!ready">{{ sending ? 'Sending…' : 'Send appeal' }}</button>
            </form>
          </template>
        </template>
      </template>

      <template v-else>
        <span class="aplicon sk" />
        <span class="sk" style="width: 220px; height: 34px; margin-top: 18px" />
        <span class="sk sk-line" style="width: 140px; margin-top: 12px" />
      </template>
    </div>
  </main>
</template>
