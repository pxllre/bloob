import { me } from './session.ts'

// The last answer of each API page, kept in this browser, so a reload paints at once from it while the page fetches
// the fresh one (and swaps it in). Keyed by the logged-in user; logging out clears it.
const PREFIX = 'bloob_dash:'
const MAX = 60

const key = (url: string) => `${PREFIX}${me.value?.id ?? ''}:${url}`

export function peek<T>(url: string): T | null {
  try {
    const raw = localStorage.getItem(key(url))
    return raw ? (JSON.parse(raw).data as T) : null
  } catch {
    return null
  }
}

export function keep<T>(url: string, data: T): T {
  try {
    localStorage.setItem(key(url), JSON.stringify({ at: Date.now(), data }))
    // only the newest MAX answers stay
    const all = Object.keys(localStorage).filter((k) => k.startsWith(PREFIX))
    if (all.length > MAX) {
      const at = (k: string) => {
        try {
          return JSON.parse(localStorage.getItem(k)!).at as number
        } catch {
          return 0
        }
      }
      all.sort((a, b) => at(a) - at(b)).slice(0, all.length - MAX).forEach((k) => localStorage.removeItem(k))
    }
  } catch {
    // full or blocked storage: the page still works, it just won't be instant next time
  }
  return data
}

export function forget() {
  try {
    Object.keys(localStorage).filter((k) => k.startsWith(PREFIX)).forEach((k) => localStorage.removeItem(k))
  } catch {}
}
