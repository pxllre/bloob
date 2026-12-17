<script setup lang="ts">
import { computed, ref } from 'vue'

// a day-by-day chart: bars for one series, lines for several. The dashed line is the period's daily average
const props = defineProps<{
  days: string[]
  series: { label: string; values: number[]; color?: string }[]
  kind?: 'bars' | 'lines'
  format?: (n: number) => string
  axis?: (n: number) => string
  average?: boolean
}>()
const fmt = (n: number) => (props.format ? props.format(n) : n.toLocaleString('en'))
const tick = (n: number) => (props.axis ? props.axis(n) : fmt(n))

const max = computed(() => {
  const top = Math.max(0, ...props.series.flatMap((s) => s.values))
  // a round number just above the highest point, so the gridlines land on even steps
  if (top <= 4) return 4
  const step = 10 ** Math.floor(Math.log10(top / 4))
  return Math.ceil(top / 4 / step) * step * 4
})
const ticks = computed(() => [4, 3, 2, 1, 0].map((i) => (max.value / 4) * i))
const pct = (v: number) => `${(v / max.value) * 100}%`
const avg = computed(() => {
  const v = props.series[0]?.values ?? []
  return v.length ? v.reduce((a, b) => a + b, 0) / v.length : 0
})

// about eight dates along the bottom, every other one hidden on phones
const labels = computed(() => {
  const n = props.days.length
  const every = Math.max(1, Math.ceil(n / 8))
  return props.days.map((d, i) => ((n - 1 - i) % every === 0 ? { d, alt: ((n - 1 - i) / every) % 2 === 1 } : null))
})
const short = (d: string) => new Date(`${d}T00:00:00`).toLocaleDateString('en', { day: 'numeric', month: 'short' })
const long = (d: string) => new Date(`${d}T00:00:00`).toLocaleDateString('en', { weekday: 'short', month: 'short', day: 'numeric' })

const W = 1000
const x = (i: number) => ((i + 0.5) / props.days.length) * W
const path = (values: number[]) => values.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${(100 - (v / max.value) * 100).toFixed(2)}`).join('')

const hover = ref<number | null>(null)
function onMove(e: PointerEvent) {
  const box = (e.currentTarget as HTMLElement).getBoundingClientRect()
  hover.value = Math.min(props.days.length - 1, Math.max(0, Math.floor(((e.clientX - box.left) / box.width) * props.days.length)))
}
</script>

<template>
  <div class="dchart">
    <div class="yaxis">
      <span v-for="t in ticks" :key="t">{{ tick(t) }}</span>
    </div>
    <div class="dplot">
      <div class="dgrid"><i v-for="t in ticks" :key="t" /></div>
      <div class="darea" @pointermove="onMove" @pointerleave="hover = null">
        <div v-if="kind !== 'lines'" class="bars">
          <span v-for="(v, i) in series[0].values" :key="i" :class="{ on: hover === i }" :style="{ height: pct(v) }" />
        </div>
        <svg v-else viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true">
          <path v-for="s in series" :key="s.label" :d="path(s.values)" :style="{ stroke: s.color }" />
        </svg>
        <div v-if="average && avg" class="avg" :style="{ bottom: pct(avg) }">
          <b>Average {{ fmt(Math.round(avg)) }}</b>
        </div>
        <i v-if="hover !== null && kind === 'lines'" class="vline" :style="{ left: `${((hover + 0.5) / days.length) * 100}%` }" />
        <div v-if="hover !== null" class="tip" :style="{ left: `clamp(70px, ${((hover + 0.5) / days.length) * 100}%, calc(100% - 70px))` }">
          <span>{{ long(days[hover]) }}</span>
          <template v-if="series.length === 1"><b>{{ fmt(series[0].values[hover]) }}</b></template>
          <span v-for="s in series" v-else :key="s.label" class="trow2"><i :style="{ background: s.color }" />{{ s.label }}<b>{{ fmt(s.values[hover]) }}</b></span>
        </div>
      </div>
      <div class="xaxis">
        <span v-for="(l, i) in labels" :key="i" :class="{ alt: l?.alt }">{{ l ? short(l.d) : '' }}</span>
      </div>
    </div>
  </div>
</template>
