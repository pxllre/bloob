import { ref } from 'vue'
import { forget } from './cache.ts'

export type Me = { id: string; username: string; name: string | null; avatar: string | null }

export const me = ref<Me | null>(null)
// the dashboard inside bloob's Discord Activity (/dashboard): signed in through Discord, so there's no Log out
export const inActivity = new URLSearchParams(location.search).has('frame_id')

let loading: Promise<Me | null> | null = null

export function loadMe(): Promise<Me | null> {
  loading ??= fetch('/api/me')
    .then((res) => (res.ok ? (res.json() as Promise<Me>) : null))
    .catch(() => null)
    .then((user) => {
      if (user) identify(user)
      return (me.value = user)
    })
  return loading
}

type PostHog = { __loaded?: boolean; identify(id: string, props?: Record<string, string>): void; reset(): void }
const posthog = () => (window as unknown as { posthog?: PostHog }).posthog

/** Tells PostHog (loaded in index.html) who is signed in; waits up to 10s for it to load. */
function identify(user: Me, tries = 20): void {
  const ph = posthog()
  if (!ph?.__loaded) {
    if (tries > 0) setTimeout(() => identify(user, tries - 1), 500)
    return
  }
  ph.identify(user.id, { username: user.username, user_id: user.id, name: `${user.username} (${user.id})` })
}

export async function logout(): Promise<void> {
  posthog()?.reset?.()
  await fetch('/auth/logout', { method: 'POST' })
  forget()
  location.href = '/login'
}

export function avatarUrl(user: Me): string {
  if (user.avatar) return `https://cdn.discordapp.com/avatars/${user.id}/${user.avatar}.webp?size=128`
  return `https://cdn.discordapp.com/embed/avatars/${Number((BigInt(user.id) >> 22n) % 6n)}.png`
}
