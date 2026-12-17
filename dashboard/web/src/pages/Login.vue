<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import Icon from '../components/Icon.vue'

const failed = 'error' in useRoute().query

// joining bloob's support server rides along with the login (Discord's guilds.join); the choice is remembered
const read = () => {
  try {
    return localStorage.getItem('bloob_join_support') !== '0'
  } catch {
    return true
  }
}
const join = ref(read())
watch(join, (v) => {
  try {
    localStorage.setItem('bloob_join_support', v ? '1' : '0')
  } catch {}
})

// a short countdown after the click, like greed's, then off to Discord
const WAIT = 2
const left = ref<number | null>(null)
let timer = 0
function go() {
  if (left.value !== null) return
  left.value = WAIT
  timer = window.setInterval(() => {
    left.value! -= 1
    if (left.value! <= 0) {
      clearInterval(timer)
      location.href = join.value ? '/auth/login?join=1' : '/auth/login'
    }
  }, 1000)
}
onBeforeUnmount(() => clearInterval(timer))
</script>

<template>
  <main class="signin">
    <a href="/" class="brand"><img src="/logo.png" alt="" />bloob</a>

    <div class="signbox">
      <h1>Log in to bloob</h1>
      <p class="m">You'll sign in with Discord, then come straight back here.</p>

      <div class="joincard">
        <span class="tile"><Icon name="team" /></span>
        <span class="jtext">
          <strong>Join the bloob support server</strong>
          <span>Get help, updates and giveaways. You can leave any time.</span>
        </span>
        <button type="button" role="switch" class="switch" :aria-checked="join" aria-label="Join the bloob support server" @click="join = !join" />
      </div>

      <button type="button" class="discordbtn" @click="go">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path
            d="M20.317 4.37a19.79 19.79 0 0 0-4.885-1.515.074.074 0 0 0-.079.037c-.21.375-.444.865-.608 1.25a18.27 18.27 0 0 0-5.487 0 12.64 12.64 0 0 0-.617-1.25.077.077 0 0 0-.079-.037A19.74 19.74 0 0 0 3.677 4.37a.07.07 0 0 0-.032.027C.533 9.046-.32 13.58.099 18.057a.082.082 0 0 0 .031.057 19.9 19.9 0 0 0 5.993 3.03.078.078 0 0 0 .084-.028c.462-.63.874-1.295 1.226-1.994a.076.076 0 0 0-.041-.106 13.1 13.1 0 0 1-1.872-.892.077.077 0 0 1-.008-.128c.126-.094.252-.192.372-.291a.074.074 0 0 1 .078-.01c3.928 1.793 8.18 1.793 12.062 0a.074.074 0 0 1 .078.01c.12.098.246.198.373.292a.077.077 0 0 1-.006.127 12.3 12.3 0 0 1-1.873.892.077.077 0 0 0-.041.107c.36.698.772 1.362 1.225 1.993a.076.076 0 0 0 .084.028 19.84 19.84 0 0 0 6.002-3.03.077.077 0 0 0 .032-.054c.5-5.177-.838-9.674-3.549-13.66a.061.061 0 0 0-.031-.03zM8.02 15.33c-1.183 0-2.157-1.085-2.157-2.419 0-1.333.956-2.419 2.157-2.419 1.21 0 2.176 1.096 2.157 2.42 0 1.333-.956 2.418-2.157 2.418zm7.975 0c-1.183 0-2.157-1.085-2.157-2.419 0-1.333.955-2.419 2.157-2.419 1.21 0 2.176 1.096 2.157 2.42 0 1.333-.946 2.418-2.157 2.418z"
          />
        </svg>
        Continue with Discord
        <Icon name="back" class="arrow" />
      </button>

      <template v-if="left !== null">
        <div class="countbar"><i :style="{ animationDuration: `${WAIT}s` }" /></div>
        <p class="countnote">Taking you to Discord in {{ Math.max(left, 0) }}s</p>
      </template>
      <p v-if="failed" class="err">Discord login didn't finish. Try again.</p>
    </div>
  </main>
</template>
