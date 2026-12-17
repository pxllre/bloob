<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import Icon from '../Icon.vue'
import { TICKET_VARIABLES, countFmt } from './types.ts'

const props = withDefaults(
  defineProps<{
    modelValue: string
    defaultText?: string
    placeholder?: string
    maxLength?: number
    rows?: number
    extraVars?: string[]
    allowControls?: boolean
    allowNotes?: boolean
    previewing?: boolean
    showPreview?: boolean
    label?: string
  }>(),
  {
    maxLength: 4000,
    rows: 6,
    extraVars: () => [],
    allowControls: false,
    allowNotes: false,
    previewing: false,
    showPreview: true,
    label: 'Message script'
  }
)

const emit = defineEmits<{
  'update:modelValue': [value: string]
  preview: []
}>()

const allVars = computed(() => {
  const base = props.allowNotes ? TICKET_VARIABLES : TICKET_VARIABLES.filter((v) => !v.startsWith('ticket.notes'))
  const extra = [...props.extraVars, ...(props.allowControls ? ['controls', 'controls: 1 && side'] : [])]
  return [...new Set([...extra, ...base])]
})

const effective = computed(() => props.modelValue.trim() || props.defaultText || '')
const msgType = computed(() => {
  const s = effective.value.trimStart()
  if (s.startsWith('{embed}')) return { label: 'Embed', icon: 'square' }
  if (s.startsWith('{container}')) return { label: 'Container', icon: 'square' }
  return { label: 'Text', icon: 'message' }
})

const suggest = ref<{ el: HTMLTextAreaElement; start: number; items: string[]; index: number } | null>(null)

function onInput(e: Event) {
  const el = e.target as HTMLTextAreaElement
  emit('update:modelValue', el.value)
  updateSuggest(el)
}

function updateSuggest(el: HTMLTextAreaElement) {
  const before = el.value.slice(0, el.selectionStart)
  const m = /\{([a-z0-9_.: ]*)$/i.exec(before)
  if (!m) {
    suggest.value = null
    return
  }
  const q = m[1].toLowerCase()
  const items = allVars.value
    .filter((v) => v.toLowerCase().includes(q))
    .sort((a, b) => Number(!a.toLowerCase().startsWith(q)) - Number(!b.toLowerCase().startsWith(q)))
    .slice(0, 14)
  suggest.value = items.length ? { el, start: before.length - m[0].length, items, index: 0 } : null
}

function onKey(e: KeyboardEvent) {
  const s = suggest.value
  if (!s) return
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault()
    s.index = (s.index + (e.key === 'ArrowDown' ? 1 : -1) + s.items.length) % s.items.length
  } else if (e.key === 'Enter' || e.key === 'Tab') {
    e.preventDefault()
    insertVar(s.items[s.index])
  } else if (e.key === 'Escape') {
    e.stopPropagation()
    suggest.value = null
  }
}

function insertVar(name: string) {
  const s = suggest.value
  if (!s) return
  const end = s.el.selectionStart
  const text = `{${name}}`
  const next = props.modelValue.slice(0, s.start) + text + props.modelValue.slice(end)
  emit('update:modelValue', next)
  suggest.value = null
  nextTick(() => {
    s.el.focus()
    s.el.setSelectionRange(s.start + text.length, s.start + text.length)
  })
}

const braced = (v: string) => `{${v}}`
</script>

<template>
  <div class="tscript">
    <div class="gwrite">
      <textarea
        :value="modelValue"
        class="gtext"
        :placeholder="placeholder || defaultText"
        :maxlength="maxLength"
        :rows="rows"
        :aria-label="label"
        spellcheck="false"
        @input="onInput"
        @click="updateSuggest($event.target as HTMLTextAreaElement)"
        @keydown="onKey"
        @blur="suggest = null"
      />
      <Transition name="selmenu">
        <div v-if="suggest" class="selmenu gsuggest" role="listbox" aria-label="Ticket variables">
          <button
            v-for="(v, i) in suggest.items"
            :key="v"
            type="button"
            class="selopt"
            role="option"
            :aria-selected="i === suggest.index"
            :class="{ focus: i === suggest.index }"
            @mousedown.prevent="insertVar(v)"
            @mouseenter="suggest.index = i"
          >
            <span class="selol">{{ braced(v) }}</span>
          </button>
        </div>
      </Transition>
    </div>
    <div class="gtools">
      <span class="gtype"><Icon :name="msgType.icon" />{{ msgType.label }}</span>
      <span class="m">{{ countFmt.format(modelValue.length) }}/{{ countFmt.format(maxLength) }}</span>
      <button v-if="defaultText" type="button" class="pill sm" @click="emit('update:modelValue', defaultText)">Load default</button>
      <button v-if="modelValue.trim()" type="button" class="pill sm" @click="emit('update:modelValue', '')">Clear (use default)</button>
      <button v-if="showPreview" type="button" class="pill sm" :disabled="previewing" @click="emit('preview')">
        {{ previewing ? 'Sending…' : 'Preview in DM' }}
      </button>
      <a class="pill sm" href="https://embed.bloob.lol" target="_blank" rel="noopener">Embed builder<Icon name="link" /></a>
    </div>
    <small class="tscripthint">
      Type <code>{</code> to insert variables. Supports <code>{embed}</code>, <code>{container}</code>, <code>{if ...}...{/if}</code><template v-if="allowControls">, and <code>{controls}</code></template>.
    </small>
  </div>
</template>

<style scoped>
.tscript { margin-top: 10px; gap: 0; }
.gwrite { position: relative; }
.gsuggest { left: 0; right: auto; min-width: 240px; max-height: 260px; overflow-y: auto; transform-origin: 0 0; }
.gsuggest .selol { font: 13px ui-monospace, SFMono-Regular, Menlo, monospace; }
.gtools { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-top: 10px; font-size: 13px; }
.gtools .m { margin-right: auto; }
.gtools a { gap: 6px; text-decoration: none; color: var(--ink); }
.gtype { display: inline-flex; align-items: center; gap: 5px; height: 24px; padding: 0 8px; border-radius: 8px; background: var(--fill); box-shadow: var(--ring-raised); color: var(--ink2); font-size: 12.5px; flex-shrink: 0; }
.gtype .ic { width: 13px; height: 13px; }
.tscripthint { display: block; margin-top: 8px; font-size: 12.5px; line-height: 1.45; }
</style>
