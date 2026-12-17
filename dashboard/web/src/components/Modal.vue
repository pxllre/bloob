<script setup lang="ts">
import { onBeforeUnmount, onMounted } from 'vue'
import Icon from './Icon.vue'

// greed's pop-up form: a title and a line, a close button, the fields, then Cancel and the action side by side
defineProps<{ title: string; sub?: string; action: string; busy?: boolean; disabled?: boolean; danger?: boolean }>()
const emit = defineEmits<{ close: []; submit: [] }>()

const onKey = (e: KeyboardEvent) => e.key === 'Escape' && emit('close')
onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<template>
  <Teleport to="body">
    <div class="modal" @pointerdown.self="emit('close')">
      <form class="modalbox" role="dialog" aria-modal="true" :aria-label="title" @submit.prevent="!disabled && !busy && emit('submit')">
        <div class="modalscroll">
          <header class="modalhead">
            <div>
              <h3>{{ title }}</h3>
              <p v-if="sub" class="m">{{ sub }}</p>
            </div>
            <button type="button" class="modalx" aria-label="Close" @click="emit('close')"><Icon name="close" /></button>
          </header>
          <slot />
        </div>
        <footer class="modalfoot">
          <button type="button" class="pill" @click="emit('close')">Cancel</button>
          <button type="submit" class="pill light" :class="{ danger }" :disabled="disabled || busy">{{ busy ? 'Saving…' : action }}</button>
        </footer>
      </form>
    </div>
  </Teleport>
</template>
