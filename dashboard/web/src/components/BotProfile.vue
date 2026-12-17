<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { toast } from '../toast.ts'
import Icon from './Icon.vue'

// bloob's profile in one server (/customize on the website): name, About me, name style, avatar and banner,
// with a live preview of the profile card. Laid out like greed's Bot profile page, without its Persona/AutoPFP tabs.
type Style = { font: number; effect: number; color: number | null }
type Data = {
  canEdit: boolean
  isOwner: boolean
  adminsCanEdit: boolean
  bot?: { id: string; username: string; name: string; avatar: string | null; banner: string | null; about: string }
  profile?: { nick: string; bio: string; avatar: string | null; banner: string | null; joinedAt: string; style: Style | null }
}
// what's being edited; avatar and banner: the saved hash, a new picture (data URI) or null for bloob's default
type Draft = { nick: string; bio: string; avatar: string | null; banner: string | null; style: Style | null }

const props = defineProps<{ guild: { id: string; name: string } }>()

const MAX_NICK = 32
const MAX_BIO = 190
const MAX_IMAGE = 8 * 1024 * 1024
// Discord's in-app fonts by id; the preview draws each with the same (or the closest free) typeface
const FONTS = [
  { id: 11, label: 'gg sans', family: "'gg sans', 'Noto Sans', Satoshi, sans-serif", weight: 700 },
  { id: 3, label: 'Sakura', family: "'Cherry Bomb One'", weight: 400 },
  { id: 4, label: 'Jellybean', family: "'Chicle'", weight: 400 },
  { id: 6, label: 'Modern', family: "'MuseoModerno'", weight: 600 },
  { id: 7, label: 'Medieval', family: "'Jacquard 24'", weight: 400 },
  { id: 8, label: '8Bit', family: "'Pixelify Sans'", weight: 600 },
  { id: 10, label: 'Vampyre', family: "'IM Fell English'", weight: 400 },
  { id: 12, label: 'Tempo', family: "'Zilla Slab'", weight: 700 },
  { id: 13, label: 'Monkey Bars', family: "'Playpen Sans'", weight: 700 },
  { id: 14, label: 'Mainframe', family: "'Orbitron'", weight: 700 },
  { id: 15, label: 'Headbang', family: "'New Rocker'", weight: 400 },
  { id: 16, label: 'Journal', family: "'Kalam'", weight: 700 }
]
const FONT_CSS =
  'https://fonts.googleapis.com/css2?family=Cherry+Bomb+One&family=Chicle&family=IM+Fell+English&family=Jacquard+24&family=Kalam:wght@700&family=MuseoModerno:wght@600&family=New+Rocker&family=Orbitron:wght@700&family=Pixelify+Sans:wght@600&family=Playpen+Sans:wght@700&family=Zilla+Slab:wght@700&display=swap'
// the effects, each with the colour it uses when none is picked
const EFFECTS = [
  { id: 1, label: 'Solid', own: null },
  { id: 2, label: 'Gradient', own: 0x5fae7c },
  { id: 3, label: 'Neon', own: 0xa47cff },
  { id: 4, label: 'Toon', own: 0xe0577f },
  { id: 5, label: 'Pop', own: 0x5fae7c }
]
const PRESETS = [0x2f9e58, 0x2b79c2, 0x8c2fc9, 0xb3194c, 0xc8402a, 0xb59a24]
const DEFAULT_STYLE: Style = { font: 11, effect: 1, color: null }

const data = ref<Data | null>(null)
const failed = ref(false)
const saved = ref<Draft | null>(null)
const draft = ref<Draft | null>(null)
const busy = ref(false)
const switching = ref(false)

function fromData(d: Data): Draft {
  const p = d.profile!
  return { nick: p.nick, bio: p.bio, avatar: p.avatar, banner: p.banner, style: p.style }
}
function fill(d: Data) {
  data.value = d
  if (d.profile) {
    saved.value = fromData(d)
    draft.value = fromData(d)
  }
}

async function load() {
  const res = await fetch(`/api/guilds/${props.guild.id}/profile`).catch(() => null)
  if (res?.ok) fill(await res.json())
  else failed.value = true
}

let fontLink: HTMLLinkElement | null = null
onMounted(() => {
  load()
  fontLink = document.createElement('link')
  fontLink.rel = 'stylesheet'
  fontLink.href = FONT_CSS
  document.head.append(fontLink)
})
onBeforeUnmount(() => fontLink?.remove())

const dirty = computed(() => !!draft.value && JSON.stringify(draft.value) !== JSON.stringify(saved.value))
const style = computed(() => draft.value?.style ?? DEFAULT_STYLE)
const shownName = computed(() => draft.value?.nick.trim() || data.value?.bot?.name || 'bloob')

function setStyle(patch: Partial<Style>) {
  const next = { ...style.value, ...patch }
  draft.value!.style = next.font === 11 && next.effect === 1 && next.color === null ? null : next
}

// how a name looks in a font, effect and colour (the preview's take on Discord's effects)
const hex = (n: number) => `#${n.toString(16).padStart(6, '0')}`
function nameCss(font: number, effect: number, color: number | null) {
  const f = FONTS.find((x) => x.id === font) ?? FONTS[0]
  const own = EFFECTS.find((x) => x.id === effect)?.own ?? null
  const c = color ?? own
  const css: Record<string, string> = { fontFamily: f.family, fontWeight: String(f.weight) }
  if (c === null) return css
  const base = hex(c)
  const light = `color-mix(in srgb, ${base} 55%, white)`
  const dark = `color-mix(in srgb, ${base} 55%, black)`
  const clip = { color: 'transparent', backgroundClip: 'text', WebkitBackgroundClip: 'text' }
  if (effect === 2) Object.assign(css, clip, { backgroundImage: `linear-gradient(90deg, ${base}, ${light})` })
  else if (effect === 3) Object.assign(css, { color: light, textShadow: `0 0 4px ${base}, 0 0 12px ${base}` })
  else if (effect === 4) Object.assign(css, clip, { backgroundImage: `linear-gradient(180deg, ${light}, ${base})`, filter: `drop-shadow(0 0 .6px ${dark}) drop-shadow(0 0 .6px ${dark})` })
  else if (effect === 5) Object.assign(css, { color: light, textShadow: `2px 2px 0 ${dark}` })
  else css.color = base
  return css
}
const previewName = computed(() => nameCss(style.value.font, style.value.effect, style.value.color))

// custom colour: the swatch opens the browser's picker, the box takes a hex code
const customText = ref('')
const isPreset = computed(() => style.value.color === null || PRESETS.includes(style.value.color))
function pickHex(v: string) {
  const m = v.trim().match(/^#?([0-9a-f]{6})$/i)
  if (m) setStyle({ color: parseInt(m[1], 16) })
}
function onCustomInput(e: Event) {
  customText.value = (e.target as HTMLInputElement).value
  pickHex(customText.value)
}
const customValue = computed(() => (isPreset.value ? customText.value : hex(style.value.color!)))

// pictures: CDN links for saved hashes, the data URI itself for a new upload
const cdn = 'https://cdn.discordapp.com'
const ext = (h: string, size: number) => `${h}.${h.startsWith('a_') ? 'gif' : 'webp'}?size=${size}`
function picture(kind: 'avatar' | 'banner', value: string | null, size: number) {
  const b = data.value?.bot
  if (!b) return null
  if (value?.startsWith('data:')) return value
  if (value) return `${cdn}/guilds/${props.guild.id}/users/${b.id}/${kind}s/${ext(value, size)}`
  return null
}
const customAvatar = computed(() => picture('avatar', draft.value?.avatar ?? null, 128))
const customBanner = computed(() => picture('banner', draft.value?.banner ?? null, 600))
const previewAvatar = computed(() => {
  const b = data.value?.bot
  if (customAvatar.value) return customAvatar.value
  return b?.avatar ? `${cdn}/avatars/${b.id}/${ext(b.avatar, 128)}` : `${cdn}/embed/avatars/0.png`
})
const previewBanner = computed(() => {
  const b = data.value?.bot
  if (customBanner.value) return customBanner.value
  return b?.banner ? `${cdn}/banners/${b.id}/${ext(b.banner, 600)}` : null
})

const fileInput = ref<HTMLInputElement>()
let uploading: 'avatar' | 'banner' = 'avatar'
function upload(kind: 'avatar' | 'banner') {
  uploading = kind
  fileInput.value!.value = ''
  fileInput.value!.click()
}
function onFile(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0]
  if (!file) return
  if (!/^image\/(png|jpeg|webp|gif)$/.test(file.type)) return toast.error("Can't use that file", 'Pick a PNG, JPEG, WebP or GIF.')
  if (file.size > MAX_IMAGE) return toast.error('That picture is too big', 'Pictures can be up to 8MB.')
  const kind = uploading
  const reader = new FileReader()
  reader.onload = () => (draft.value![kind] = reader.result as string)
  reader.readAsDataURL(file)
}

// About me: Discord's markdown, enough of it for the preview
const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
function inline(s: string) {
  return esc(s)
    .replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')
    .replace(/\*(.+?)\*/g, '<i>$1</i>')
    .replace(/__(.+?)__/g, '<u>$1</u>')
    .replace(/(https?:\/\/[^\s<]+)/g, '<a href="$1" target="_blank" rel="noopener">$1</a>')
}
const bioHtml = computed(() => {
  const text = draft.value?.bio.trim() || data.value?.bot?.about || ''
  return text
    .split('\n')
    .map((line) => {
      if (line.startsWith('> ')) return `<blockquote>${inline(line.slice(2))}</blockquote>`
      if (line.startsWith('-# ')) return `<small>${inline(line.slice(3))}</small>`
      return line ? `<p>${inline(line)}</p>` : '<br />'
    })
    .join('')
})
const since = computed(() => (data.value?.profile ? new Date(data.value.profile.joinedAt).toLocaleDateString('en', { month: 'short', day: 'numeric', year: 'numeric' }) : ''))

const WHY: Record<string, string> = {
  owner_only: "Only the server owner can change bloob's profile here.",
  too_long: 'The display name is up to 32 characters and About me up to 190.',
  bad_image: 'Pictures have to be PNG, JPEG, WebP or GIF, up to 8MB.',
  slow_down: "Discord says bloob's profile changed too often. Wait a few minutes and try again."
}
async function put(body: Record<string, unknown>) {
  const res = await fetch(`/api/guilds/${props.guild.id}/profile`, { method: 'PUT', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }).catch(() => null)
  const out = res ? await res.json().catch(() => null) : null
  if (res?.ok) return out as Data
  toast.error("Couldn't save", WHY[out?.error] ?? (out?.message ? `Discord said: ${out.message}` : 'Discord or the dashboard had a problem. Try again.'))
  return null
}

async function save() {
  const d = draft.value!, s = saved.value!
  const body: Record<string, unknown> = {}
  if (d.nick !== s.nick) body.nick = d.nick
  if (d.bio !== s.bio) body.bio = d.bio
  if (d.avatar !== s.avatar) body.avatar = d.avatar
  if (d.banner !== s.banner) body.banner = d.banner
  if (JSON.stringify(d.style) !== JSON.stringify(s.style)) body.style = d.style
  busy.value = true
  const out = await put(body)
  busy.value = false
  if (!out) return
  fill(out)
  toast.success('Saved', "bloob's profile in this server was updated.")
}
function discard() {
  draft.value = JSON.parse(JSON.stringify(saved.value))
  customText.value = ''
}

async function toggleAdmins() {
  const next = !data.value!.adminsCanEdit
  switching.value = true
  const out = await put({ adminsCanEdit: next })
  switching.value = false
  if (!out) return
  data.value!.adminsCanEdit = out.adminsCanEdit
  toast.success('Saved', next ? "Administrators can change bloob's profile now." : "Only you can change bloob's profile now.")
}
</script>

<template>
  <section class="intro">
    <div class="head">
      <div>
        <h1>Bot profile</h1>
        <p class="m">How bloob looks in this server.</p>
      </div>
    </div>
    <hr />
  </section>

  <p v-if="failed" class="err">Couldn't load bloob's profile. Refresh to try again.</p>
  <p v-else-if="data && !data.canEdit" class="m">Only the owner can change bloob's profile in {{ guild.name }}.</p>
  <div v-else-if="data && draft" class="bp">
    <div class="bpmain">
      <h3 class="bplabel">Identity</h3>
      <div class="box bpcard">
        <div class="bprow">
          <b>Display name</b>
          <small>Up to 32 characters. Leave it empty to use bloob's own name.</small>
          <span class="bpfield">
            <input v-model="draft.nick" class="field bpinput" :placeholder="data.bot!.name" :maxlength="MAX_NICK" aria-label="Display name" />
            <span class="bpcount">{{ [...draft.nick].length }}/{{ MAX_NICK }}</span>
          </span>
        </div>
        <div class="bprow">
          <b>About me</b>
          <small>Markdown works: **bold**, *italics*, &gt; quotes and links.</small>
          <span class="bpfield">
            <textarea v-model="draft.bio" class="bptext" placeholder="Tell members what bloob does here" :maxlength="MAX_BIO" rows="4" aria-label="About me" />
            <span class="bpcount bpcountta">{{ [...draft.bio].length }}/{{ MAX_BIO }}</span>
          </span>
        </div>
      </div>

      <h3 class="bplabel">Display name style</h3>
      <div class="box bpcard">
        <div class="bprow">
          <b>Font</b>
          <small>The typeface Discord draws bloob's name in.</small>
          <div class="bpgrid bpfonts">
            <button v-for="f in FONTS" :key="f.id" type="button" class="bptile" :class="{ on: style.font === f.id }" @click="setStyle({ font: f.id })">
              <span class="bpsample" :style="{ fontFamily: f.family, fontWeight: f.weight }">{{ shownName }}</span>
              <span class="bptlabel">{{ f.label }}</span>
            </button>
          </div>
        </div>
        <div class="bprow">
          <b>Effect</b>
          <small>How the name is coloured.</small>
          <div class="bpgrid bpeffects">
            <button v-for="e in EFFECTS" :key="e.id" type="button" class="bptile" :class="{ on: style.effect === e.id }" @click="setStyle({ effect: e.id })">
              <span class="bpsample" :style="nameCss(11, e.id, style.color)">{{ shownName }}</span>
              <span class="bptlabel">{{ e.label }}</span>
            </button>
          </div>
        </div>
        <div class="bprow">
          <b>Colour</b>
          <small>Pick a preset or your own. Without one, the effect uses its own colour.</small>
          <div class="bpdots">
            <button type="button" class="bpdot bpnone" :class="{ on: style.color === null }" aria-label="No colour" @click="setStyle({ color: null })" />
            <button v-for="c in PRESETS" :key="c" type="button" class="bpdot" :class="{ on: style.color === c }" :style="{ background: hex(c) }" :aria-label="hex(c)" @click="setStyle({ color: c })" />
          </div>
          <span class="bpsub">Custom colour</span>
          <span class="bpcustom">
            <label class="bpswatch" :class="{ set: !isPreset }" :style="!isPreset ? { background: hex(style.color!) } : {}">
              <input type="color" :value="style.color === null ? '#5865f2' : hex(style.color)" aria-label="Pick a colour" @input="pickHex(($event.target as HTMLInputElement).value)" />
            </label>
            <input :value="customValue" class="field bphex" placeholder="Effect colour" maxlength="7" aria-label="Effect colour" @input="onCustomInput" />
          </span>
        </div>
        <div class="bprow bpline">
          <span><b>Reset style</b><small>Back to the default font with no effect or colour.</small></span>
          <button type="button" class="pill sm" :disabled="!draft.style" @click="draft.style = null">Reset</button>
        </div>
      </div>

      <h3 class="bplabel">Avatar and banner</h3>
      <div class="box bpcard">
        <div class="bprow">
          <b>Avatar</b>
          <small>Square images look best.</small>
          <span class="bppic">
            <span class="bpthumb bpround">
              <img v-if="customAvatar" :src="customAvatar" alt="" />
              <Icon v-else name="image" />
            </span>
            <span class="m">{{ customAvatar ? 'Custom avatar' : "Using bloob's default" }}</span>
            <button v-if="draft.avatar" type="button" class="pill sm" @click="draft.avatar = null">Remove</button>
            <button type="button" class="pill sm" @click="upload('avatar')">Upload</button>
          </span>
        </div>
        <div class="bprow">
          <b>Banner</b>
          <small>Shown across the top of the profile, about 5:2.</small>
          <span class="bppic">
            <span class="bpthumb bpwide">
              <img v-if="customBanner" :src="customBanner" alt="" />
              <Icon v-else name="image" />
            </span>
            <span class="m">{{ customBanner ? 'Custom banner' : "Using bloob's default" }}</span>
            <button v-if="draft.banner" type="button" class="pill sm" @click="draft.banner = null">Remove</button>
            <button type="button" class="pill sm" @click="upload('banner')">Upload</button>
          </span>
        </div>
      </div>
      <p class="bpnote">PNG, JPEG, WebP or GIF up to 8MB. GIFs stay animated.</p>
      <input ref="fileInput" type="file" accept="image/png,image/jpeg,image/webp,image/gif" hidden @change="onFile" />

      <template v-if="data.isOwner">
        <h3 class="bplabel">Who can edit</h3>
        <div class="box bpcard">
          <div class="bprow bpline">
            <span><b>Administrators can edit</b><small>Members with Administrator can change bloob's name, bio, style, avatar and banner like you can.</small></span>
            <button type="button" class="switch" role="switch" :aria-checked="data.adminsCanEdit" aria-label="Administrators can edit" :disabled="switching" @click="toggleAdmins" />
          </div>
        </div>
      </template>
    </div>

    <aside class="bpside">
      <h3 class="bplabel bplive">Live preview</h3>
      <div class="bpprev">
        <div class="bpbanner" :style="previewBanner ? { backgroundImage: `url(${previewBanner})` } : {}" />
        <img class="bpav" :src="previewAvatar" alt="" />
        <div class="bpinfo">
          <strong class="bpname" :style="previewName">{{ shownName }}</strong>
          <span class="bpuser">{{ data.bot!.username }}<span class="bpapp"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M6.4 11.2 3 7.8l1.1-1.1 2.3 2.3 5.5-5.5L13 4.6z" /></svg>APP</span></span>
          <div v-if="bioHtml" class="bpbio" v-html="bioHtml" />
          <span class="bpsince">Member since</span>
          <span class="bpdate">{{ since }}</span>
        </div>
      </div>
      <p class="bpnote">How members see bloob's profile in this server.</p>
    </aside>

    <Transition name="bpbar">
      <div v-if="dirty" class="bpbar">
        <span>You have unsaved changes</span>
        <button type="button" class="pill sm" :disabled="busy" @click="discard">Discard</button>
        <button type="button" class="pill sm bplight" :disabled="busy" @click="save">{{ busy ? 'Saving…' : 'Save changes' }}</button>
      </div>
    </Transition>
  </div>
  <div v-else class="box sk sk-box" style="height: 420px" />
</template>

<style scoped>
.bp { display: grid; grid-template-columns: minmax(0, 1fr) 340px; gap: 40px; align-items: start; padding-bottom: 80px; }
.bplabel { margin: 26px 0 12px; font-size: 17px; font-weight: 700; }
.bpmain > .bplabel:first-child { margin-top: 6px; }
.bpcard { padding: 0 22px; }
.bprow { display: flex; flex-direction: column; gap: 4px; padding: 20px 0; }
.bprow + .bprow { border-top: 1px solid rgb(255 255 255 / .06); }
.bprow b { font-weight: 600; font-size: 15px; }
.bprow small { color: var(--muted); font-size: 13.5px; line-height: 1.45; }
.bpline { flex-direction: row; align-items: center; justify-content: space-between; gap: 18px; }
.bpline > span { display: flex; flex-direction: column; gap: 4px; }
.bpfield { position: relative; display: block; margin-top: 12px; }
.bpinput { display: block; width: 100%; height: 46px; padding-right: 64px; font-size: 14.5px; }
.bptext { display: block; width: 100%; min-height: 110px; padding: 13px 16px 28px; resize: vertical; border: 0; border-radius: 18px; background: var(--fill); box-shadow: var(--ring-raised); color: var(--ink); font: inherit; font-size: 14.5px; line-height: 1.5; outline: none; }
.bptext:focus { box-shadow: var(--ring-focus); background: var(--fill-hover); }
.bptext::placeholder, .bpinput::placeholder { color: var(--muted); }
.bpcount { position: absolute; right: 16px; top: 50%; translate: 0 -50%; color: var(--muted); font-size: 12.5px; pointer-events: none; }
.bpcountta { top: auto; bottom: 10px; translate: none; right: 22px; }
.bpgrid { display: grid; gap: 10px; margin-top: 12px; }
.bpfonts { grid-template-columns: repeat(4, minmax(0, 1fr)); }
.bpeffects { grid-template-columns: repeat(5, minmax(0, 1fr)); }
.bptile { display: flex; flex-direction: column; align-items: center; gap: 8px; min-width: 0; padding: 16px 8px 14px; border: 0; border-radius: 16px; background: var(--surface); box-shadow: var(--ring); color: var(--ink2); cursor: pointer; transition: background-color .18s var(--ease), box-shadow .18s var(--ease), color .18s var(--ease); }
.bptile:hover { background: var(--fill); }
.bptile.on { background: var(--fill); box-shadow: inset 0 0 0 1px rgb(255 255 255 / .16), inset 0 1px 0 rgb(255 255 255 / .1); color: var(--ink); }
.bpsample { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 22px; line-height: 1.25; color: var(--ink2); }
.bptile.on .bpsample { color: var(--ink); }
.bptlabel { font-size: 13.5px; }
.bpdots { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 12px; }
.bpdot { width: 40px; height: 40px; border: 0; border-radius: 50%; cursor: pointer; box-shadow: inset 0 0 0 1px rgb(255 255 255 / .1); transition: scale .12s var(--ease), box-shadow .18s var(--ease); }
.bpdot:active { scale: .94; }
.bpdot.on { box-shadow: 0 0 0 2px var(--page), 0 0 0 4px rgb(255 255 255 / .55); }
.bpnone { background: linear-gradient(135deg, transparent calc(50% - 1.5px), rgb(255 255 255 / .55) calc(50% - 1.5px), rgb(255 255 255 / .55) calc(50% + 1.5px), transparent calc(50% + 1.5px)), #3a3a40; }
.bpsub { margin-top: 18px; color: var(--muted); font-size: 13.5px; }
.bpcustom { display: flex; gap: 10px; margin-top: 8px; }
.bpswatch { position: relative; width: 50px; height: 50px; flex-shrink: 0; border-radius: 14px; background: repeating-linear-gradient(135deg, var(--fill) 0 6px, var(--fill-hover) 6px 12px); box-shadow: var(--ring-raised); cursor: pointer; overflow: hidden; }
.bpswatch input { position: absolute; inset: 0; width: 100%; height: 100%; opacity: 0; cursor: pointer; }
.bphex { flex: none; width: 170px; height: 50px; border-radius: 14px; font-size: 14.5px; }
.bppic { display: flex; align-items: center; gap: 16px; margin-top: 12px; }
.bppic .m { margin-right: auto; font-size: 14.5px; }
.bpthumb { display: grid; place-items: center; flex-shrink: 0; overflow: hidden; background: var(--fill); box-shadow: var(--ring); color: var(--muted); }
.bpthumb .ic { width: 20px; height: 20px; }
.bpthumb img { width: 100%; height: 100%; object-fit: cover; }
.bpround { width: 72px; height: 72px; border-radius: 50%; }
.bpwide { width: 172px; height: 68px; border-radius: 14px; }
.bpnote { margin: 12px 4px 0; color: var(--muted); font-size: 13px; }
.bpside { position: sticky; top: 76px; }
.bplive { margin-top: 6px; color: var(--muted); font-weight: 500; letter-spacing: .12em; text-transform: uppercase; font-size: 13px; }
.bpprev { position: relative; overflow: hidden; border-radius: 22px; background: var(--fill); box-shadow: var(--ring-raised); }
.bpbanner { height: 120px; background: #1c1c21 center / cover no-repeat; }
.bpav { position: absolute; top: 72px; left: 18px; width: 92px; height: 92px; border-radius: 50%; object-fit: cover; box-shadow: 0 0 0 6px var(--fill); background: var(--fill); }
.bpinfo { display: flex; flex-direction: column; padding: 56px 20px 20px; }
.bpname { align-self: flex-start; font-size: 22px; line-height: 1.3; color: var(--ink); }
.bpuser { display: flex; align-items: center; gap: 6px; margin-top: 2px; color: var(--ink2); font-size: 14.5px; }
.bpapp { display: inline-flex; align-items: center; gap: 2px; height: 18px; padding: 0 5px 0 3px; border-radius: 5px; background: #5865f2; color: #fff; font-size: 11px; font-weight: 700; }
.bpapp svg { width: 12px; height: 12px; fill: currentColor; }
.bpbio { margin-top: 14px; color: var(--ink); font-size: 14.5px; line-height: 1.55; overflow-wrap: anywhere; }
.bpbio :deep(p) { margin: 0; }
.bpbio :deep(small) { display: block; color: var(--muted); font-size: 12.5px; }
.bpbio :deep(blockquote) { margin: 4px 0; padding-left: 12px; border-left: 3px solid rgb(255 255 255 / .2); }
.bpbio :deep(a) { color: var(--ink); text-decoration: underline; text-decoration-color: rgb(255 255 255 / .35); text-underline-offset: 3px; }
.bpsince { margin-top: 16px; color: var(--muted); font-size: 13px; font-weight: 600; }
.bpdate { margin-top: 2px; font-size: 14.5px; }
.bpbar { position: fixed; left: 50%; bottom: 24px; z-index: 30; display: flex; align-items: center; gap: 10px; width: min(560px, calc(100vw - 32px)); padding: 10px 10px 10px 20px; border-radius: 999px; background: var(--fill); box-shadow: var(--ring-raised), 0 16px 40px rgb(0 0 0 / .5); translate: -50% 0; }
.bpbar > span { margin-right: auto; font-size: 14px; font-weight: 500; }
.bplight { background: var(--ink); color: var(--page); box-shadow: inset 0 1px 0 rgb(255 255 255 / .6); }
.bplight:hover:not(:disabled) { background: #fff; }
.bpbar-enter-active, .bpbar-leave-active { transition: opacity .2s var(--ease), translate .28s var(--slide); }
.bpbar-enter-from, .bpbar-leave-to { opacity: 0; translate: -50% 16px; }
@media (max-width: 1100px) {
  .bp { grid-template-columns: minmax(0, 1fr); gap: 0; }
  .bpside { position: static; order: -1; max-width: 400px; }
}
@media (max-width: 700px) {
  .bpfonts { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .bpeffects { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .bppic { gap: 12px; }
  .bppic .m { font-size: 13.5px; }
  .bpround { width: 56px; height: 56px; }
  .bpwide { width: 104px; height: 44px; }
  .bpbar > span { font-size: 13px; }
}
@media (max-width: 600px) {
  .bp { padding-bottom: 96px; }
  .bpside { max-width: none; }
  .bplabel { margin: 22px 0 10px; font-size: 16px; }
  .bpcard { padding: 0 16px; }
  .bprow { padding: 16px 0; }
  .bpline { gap: 12px; }
  .bpinput { height: 48px; }
  .bptext { min-height: 120px; }
  .bpfonts, .bpeffects { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .bptile { padding: 14px 8px 12px; min-height: 76px; justify-content: center; }
  .bpdots { gap: 12px; }
  .bpdot { width: 44px; height: 44px; }
  .bpcustom { flex-wrap: nowrap; }
  .bphex { flex: 1; width: auto; min-width: 0; }
  .bppic { flex-wrap: wrap; row-gap: 10px; }
  .bppic .m { flex: 1 1 100px; min-width: 0; margin-right: 0; }
  .bppic .pill { height: 40px; }
  .bpwide { width: 120px; height: 52px; }
  .bpav { top: 76px; width: 80px; height: 80px; }
  .bpinfo { padding: 50px 16px 18px; }
  .bpbar { bottom: max(12px, env(safe-area-inset-bottom)); width: calc(100vw - 24px); padding: 8px 8px 8px 16px; gap: 8px; }
  .bpbar .pill { height: 40px; }
}
</style>
