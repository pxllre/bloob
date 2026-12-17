<script setup lang="ts">
import { ref } from 'vue'
import { dismiss, hold, toasts } from '../toast.ts'

// iPhone-style stack: collapsed, the older notices peek out above the newest one, a little smaller each;
// hovered, they fan out into a list
const open = ref(false)
const GAP = 8
const HEIGHT = 64
function place(i: number) {
  if (open.value) return { '--y': `${-i * (HEIGHT + GAP)}px`, '--s': 1, opacity: 1, zIndex: 50 - i }
  return { '--y': `${-i * 14}px`, '--s': 1 - i * 0.06, opacity: i > 2 ? 0 : 1 - i * 0.15, zIndex: 50 - i }
}
function enter(over: boolean) {
  open.value = over
  hold(over)
}
</script>

<template>
  <section class="toasts" aria-live="polite" :style="{ height: toasts.length ? `${open ? toasts.length * (HEIGHT + GAP) : HEIGHT + 24}px` : 0 }" @pointerenter="enter(true)" @pointerleave="enter(false)">
    <TransitionGroup name="toast">
      <div v-for="(t, i) in toasts" :key="t.id" class="toast" :class="t.tone" :style="place(i)" role="status">
        <span class="tbody">
          <b>{{ t.title }}</b>
          <span v-if="t.text">{{ t.text }}</span>
        </span>
        <button type="button" class="tx" aria-label="Dismiss" @click="dismiss(t.id)">×</button>
      </div>
    </TransitionGroup>
  </section>
</template>
