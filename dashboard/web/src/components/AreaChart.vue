<script setup lang="ts">
import { computed, ref } from 'vue'

// a filled line chart. `spark` is the bare version at the bottom of a metric card; the full one has gridlines,
// y labels and a hover readout
const props = defineProps<{ values: number[]; days?: string[]; spark?: boolean; format?: (n: number) => string; axis?: (n: number) => string }>()
const fmt = (n: number) => (props.format ? props.format(n) : n.toLocaleString('en'))

const W = 1000
const H = 100
const max = computed(() => {
  const top = Math.max(...props.values, 0)
  if (props.spark) return top || 1
  // a round number just above the highest point, so the gridlines land on even steps
  if (top <= 4) return 4
  const step = 10 ** Math.floor(Math.log10(top / 4))
  return Math.ceil(top / 4 / step) * step * 4
})
const x = (i: number) => (props.values.length < 2 ? 0 : (i / (props.values.length - 1)) * W)
const y = (v: number) => H - (v / max.value) * (props.spark ? H * 0.82 : H)
const line = computed(() => props.values.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(''))
const area = computed(() => `${line.value}L${W},${H}L0,${H}Z`)
const ticks = computed(() => [4, 3, 2, 1, 0].map((i) => (max.value / 4) * i))

const hover = ref<number | null>(null)
function onMove(e: PointerEvent) {
  const box = (e.currentTarget as HTMLElement).getBoundingClientRect()
  const i = Math.round(((e.clientX - box.left) / box.width) * (props.values.length - 1))
  hover.value = Math.min(props.values.length - 1, Math.max(0, i))
}
const dayLabel = (d: string) => new Date(`${d}T00:00:00`).toLocaleDateString('en', { weekday: 'short', month: 'short', day: 'numeric' })
</script>

<template>
  <div :class="spark ? 'spark' : 'chart'">
    <div v-if="!spark" class="yaxis">
      <span v-for="t in ticks" :key="t">{{ axis ? axis(t) : fmt(t) }}</span>
    </div>
    <div class="plot" @pointermove="!spark && onMove($event)" @pointerleave="hover = null">
      <svg :viewBox="`0 0 ${W} ${H}`" preserveAspectRatio="none" aria-hidden="true">
        <defs>
          <linearGradient :id="spark ? 'fade-s' : 'fade'" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stop-color="#fff" :stop-opacity="spark ? 0.09 : 0.12" />
            <stop offset="1" stop-color="#fff" stop-opacity="0" />
          </linearGradient>
        </defs>
        <g v-if="!spark" class="gridlines">
          <line v-for="t in ticks" :key="t" x1="0" :x2="W" :y1="y(t)" :y2="y(t)" />
        </g>
        <path :d="area" :fill="`url(#${spark ? 'fade-s' : 'fade'})`" />
        <path :d="line" class="stroke" />
        <line v-if="hover !== null" class="cursor" :x1="x(hover)" :x2="x(hover)" y1="0" :y2="H" />
      </svg>
      <div v-if="hover !== null && days" class="tip" :style="{ left: `clamp(70px, ${(x(hover) / W) * 100}%, calc(100% - 70px))` }">
        <span>{{ dayLabel(days[hover]) }}</span><b>{{ fmt(values[hover]) }}</b>
      </div>
    </div>
  </div>
</template>
