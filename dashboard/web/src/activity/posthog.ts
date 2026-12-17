// PostHog for the Activity. Discord's sandbox only lets the page reach its own host, so the script and
// events go through /ingest, which the dashboard server forwards to PostHog US.
type PostHog = {
  __loaded?: boolean
  init(key: string, options: Record<string, unknown>): void
  identify(id: string, props?: Record<string, string>): void
}
const posthog = () => (window as unknown as { posthog?: PostHog }).posthog

export function loadPostHog(): void {
  // the dev server's visits stay out of the production project; no key, no analytics
  const key = import.meta.env.VITE_POSTHOG_KEY
  if (import.meta.env.DEV || !key) return
  const script = document.createElement('script')
  script.async = true
  script.src = '/ingest/static/array.js'
  script.onload = () =>
    posthog()?.init(key, {
      api_host: '/ingest',
      ui_host: 'https://us.posthog.com',
      defaults: '2026-08-30'
    })
  document.head.appendChild(script)
}

/** Tells PostHog who is signed in; waits up to 10s for it to load. */
export function identify(user: { id: string; username: string }, tries = 20): void {
  const ph = posthog()
  if (!ph?.__loaded) {
    if (tries > 0) setTimeout(() => identify(user, tries - 1), 500)
    return
  }
  ph.identify(user.id, { username: user.username, user_id: user.id, name: `${user.username} (${user.id})` })
}
