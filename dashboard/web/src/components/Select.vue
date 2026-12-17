<script setup lang="ts" generic="K extends string | number">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import Icon from './Icon.vue'

export type SelectOption<T extends string | number = string> = {
  key: T
  label: string
  meta?: string | number
}

const props = defineProps<{ options: SelectOption<K>[]; label?: string }>()
const model = defineModel<K>({ required: true })

const root = ref<HTMLElement>()
const btn = ref<HTMLButtonElement>()
const list = ref<HTMLElement>()
const open = ref(false)
const active = ref(0)

const current = computed(() => props.options.find((o) => o.key === model.value) ?? props.options[0])

function toggle() {
  if (open.value) {
    open.value = false
    return
  }
  const i = props.options.findIndex((o) => o.key === model.value)
  active.value = i >= 0 ? i : 0
  open.value = true
  nextTick(scrollActive)
}

function choose(key: K) {
  model.value = key
  open.value = false
  btn.value?.focus()
}

function scrollActive() {
  const el = list.value?.children[active.value] as HTMLElement | undefined
  el?.scrollIntoView({ block: 'nearest' })
}

function onKey(e: KeyboardEvent) {
  if (!open.value) {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      toggle()
    }
    return
  }
  const n = props.options.length
  if (!n) return
  if (e.key === 'Escape') {
    e.preventDefault()
    open.value = false
    btn.value?.focus()
  } else if (e.key === 'ArrowDown') {
    e.preventDefault()
    active.value = (active.value + 1) % n
    nextTick(scrollActive)
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    active.value = (active.value - 1 + n) % n
    nextTick(scrollActive)
  } else if (e.key === 'Home') {
    e.preventDefault()
    active.value = 0
    nextTick(scrollActive)
  } else if (e.key === 'End') {
    e.preventDefault()
    active.value = n - 1
    nextTick(scrollActive)
  } else if (e.key === 'Enter' || e.key === ' ') {
    e.preventDefault()
    const opt = props.options[active.value]
    if (opt) choose(opt.key)
  }
}

function onDown(e: PointerEvent) {
  if (open.value && !root.value?.contains(e.target as Node)) open.value = false
}

onMounted(() => window.addEventListener('pointerdown', onDown))
onBeforeUnmount(() => window.removeEventListener('pointerdown', onDown))
</script>

<template>
  <div ref="root" class="sel" @keydown="onKey">
    <button
      ref="btn"
      type="button"
      class="selbtn"
      :aria-label="label"
      :aria-expanded="open"
      aria-haspopup="listbox"
      @click="toggle"
    >
      <span class="sellab">{{ current?.label }}</span>
      <span v-if="current?.meta !== undefined" class="selmeta">{{ current.meta }}</span>
      <Icon name="chevron" class="selchev" />
    </button>
    <Transition name="selmenu">
      <div v-if="open" ref="list" class="selmenu" role="listbox" :aria-label="label">
        <button
          v-for="(o, i) in options"
          :key="o.key"
          type="button"
          class="selopt"
          role="option"
          :aria-selected="o.key === model"
          :class="{ on: o.key === model, focus: i === active }"
          @mouseenter="active = i"
          @click="choose(o.key)"
        >
          <span class="selol">{{ o.label }}</span>
          <span v-if="o.meta !== undefined" class="selom">{{ o.meta }}</span>
          <Icon v-if="o.key === model" name="check" class="selchk" />
        </button>
      </div>
    </Transition>
  </div>
</template>
