<script setup lang="ts" generic="K extends string | number">
import { nextTick, onMounted, ref, watch } from 'vue'
import Icon from './Icon.vue'

// greed's segmented control: the highlight slides under the chosen option
const props = defineProps<{ options: { key: K; label: string; icon?: string; count?: number }[] }>()
const model = defineModel<K>({ required: true })
const el = ref<HTMLElement>()

function move() {
  const on = el.value?.querySelector<HTMLElement>('button.on')
  if (!on || !el.value) return
  el.value.style.setProperty('--x', `${on.offsetLeft}px`)
  el.value.style.setProperty('--w', `${on.offsetWidth}px`)
}
watch([model, () => props.options], () => nextTick(move))
onMounted(async () => {
  move()
  await document.fonts.ready
  move()
})
</script>

<template>
  <div ref="el" class="tabs" role="tablist">
    <span class="hl" aria-hidden="true" />
    <button v-for="o in options" :key="o.key" type="button" role="tab" :aria-selected="o.key === model" :class="{ on: o.key === model }" @click="model = o.key">
      <Icon v-if="o.icon" :name="o.icon" />{{ o.label }}<span v-if="o.count !== undefined" class="n">{{ o.count }}</span>
    </button>
  </div>
</template>
