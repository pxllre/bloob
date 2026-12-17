<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import Icon from './Icon.vue'

// greed's dropdown pickers in the pop-up forms: a searchable list, one value or several (with a check on each)
export type PickOption = { key: string; label: string; color?: string; meta?: string }
const props = defineProps<{ options: PickOption[]; placeholder: string; label: string; multiple?: boolean; search?: string; disabled?: boolean }>()
const model = defineModel<string | string[]>({ required: true })

const root = ref<HTMLElement>()
const input = ref<HTMLInputElement>()
const open = ref(false)
const q = ref('')

const chosen = computed(() => (Array.isArray(model.value) ? model.value : model.value ? [model.value] : []))
const summary = computed(() => {
  const names = chosen.value.map((k) => props.options.find((o) => o.key === k)?.label ?? k)
  return names.length > 3 ? `${names.slice(0, 2).join(', ')} and ${names.length - 2} more` : names.join(', ')
})
const shown = computed(() => {
  const s = q.value.trim().toLowerCase().replace(/^[/#@]/, '')
  return props.options.filter((o) => !s || o.label.toLowerCase().includes(s)).slice(0, 80)
})

function toggle() {
  if (props.disabled) return
  open.value = !open.value
  q.value = ''
  if (open.value) nextTick(() => input.value?.focus())
}
function choose(key: string) {
  if (!props.multiple) {
    model.value = key
    open.value = false
    return
  }
  const list = chosen.value
  model.value = list.includes(key) ? list.filter((k) => k !== key) : [...list, key]
}
const onDown = (e: PointerEvent) => open.value && !root.value?.contains(e.target as Node) && (open.value = false)
onMounted(() => window.addEventListener('pointerdown', onDown))
onBeforeUnmount(() => window.removeEventListener('pointerdown', onDown))
</script>

<template>
  <div ref="root" class="sel pick" @keydown.esc.stop="open = false">
    <button type="button" class="selbtn" :aria-label="label" :aria-expanded="open" :disabled="disabled" aria-haspopup="listbox" @click="toggle">
      <span class="sellab" :class="{ ph: !chosen.length }">{{ chosen.length ? summary : placeholder }}</span>
      <Icon name="chevron" class="selchev" />
    </button>
    <Transition name="selmenu">
      <div v-if="open" class="selmenu" role="listbox" :aria-label="label" :aria-multiselectable="multiple">
        <label class="picksearch"><Icon name="search" /><input ref="input" v-model="q" :placeholder="search ?? 'Search'" :aria-label="search ?? 'Search'" /></label>
        <button
          v-for="o in shown"
          :key="o.key"
          type="button"
          class="selopt"
          role="option"
          :aria-selected="chosen.includes(o.key)"
          :class="{ on: chosen.includes(o.key) }"
          @click="choose(o.key)"
        >
          <i v-if="o.color" class="pickdot" :style="{ background: o.color }" />
          <span class="selol">{{ o.label }}</span>
          <span v-if="o.meta" class="selom">{{ o.meta }}</span>
          <Icon v-if="chosen.includes(o.key)" name="check" class="selchk" />
        </button>
        <p v-if="!shown.length" class="m pnone">Nothing found.</p>
      </div>
    </Transition>
  </div>
</template>
