<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import Icon from './Icon.vue'

export type Entry = { key: string; label: string; img?: string | null; icon?: string; emoji?: string; count: number; before?: number; to?: string }

// top-ten table with subtle inline share bars
const props = defineProps<{ title: string; line: string; column: string; rows: Entry[]; total: number; fmt: (n: number) => string; none: string; others?: string; change?: boolean }>()

const maxCount = computed(() => Math.max(1, ...props.rows.map((r) => r.count)))
const percent = (n: number) => {
  const p = props.total ? (n / props.total) * 100 : 0
  return p && p < 1 ? '<1%' : `${Math.round(p)}%`
}

function delta(now: number, before: number): { text: string; tone: 'up' | 'down' | 'flat' } | null {
  if (!before) return null
  const pct = Math.round(((now - before) / before) * 100)
  if (!pct) return { text: '0%', tone: 'flat' }
  return { text: `${pct > 0 ? '↑' : '↓'} ${Math.abs(pct)}%`, tone: pct > 0 ? 'up' : 'down' }
}
</script>

<template>
  <section class="rank">
    <div class="rhead">
      <h2>{{ title }}</h2>
      <p class="m">{{ line }}</p>
    </div>
    <div class="frame">
      <div class="thead" :class="{ nochg: !change }">
        <span>#</span><span>Name</span><span>{{ column }}</span><span>Share</span><span v-if="change">Change</span>
      </div>
      <component
        :is="r.to ? RouterLink : 'div'"
        v-for="(r, i) in rows"
        :key="r.key"
        :to="r.to!"
        class="trow"
        :class="{ nochg: !change }"
      >
        <i class="tbar" :style="{ width: `${(r.count / maxCount) * 100}%` }" aria-hidden="true" />
        <span class="pos">{{ i + 1 }}</span>
        <span class="who">
          <img v-if="r.img" :src="r.img" alt="" />
          <span v-else-if="r.emoji" class="emo">{{ r.emoji }}</span>
          <span v-else-if="r.icon" class="cic"><Icon :name="r.icon" /></span>
          <span class="nm">{{ r.label }}</span>
        </span>
        <span class="num">{{ fmt(r.count) }}</span>
        <span class="pc">{{ percent(r.count) }}</span>
        <span v-if="change" class="chg">
          <template v-for="c in [delta(r.count, r.before ?? 0)]" :key="'c'">
            <span v-if="c" class="delta" :class="c.tone">{{ c.text }}</span>
            <span v-else class="new">New</span>
          </template>
        </span>
      </component>
      <p v-if="!rows.length" class="none">{{ none }}</p>
    </div>
  </section>
</template>
