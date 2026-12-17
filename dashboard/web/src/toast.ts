import { reactive } from 'vue'

// the notices in the bottom right corner: newest in front, the older ones stacked behind it
export type Toast = { id: number; tone: 'success' | 'error' | 'info'; title: string; text?: string }
export const toasts = reactive<Toast[]>([])
let next = 1
const timers = new Map<number, ReturnType<typeof setTimeout>>()

export function dismiss(id: number) {
  clearTimeout(timers.get(id))
  timers.delete(id)
  const i = toasts.findIndex((t) => t.id === id)
  if (i >= 0) toasts.splice(i, 1)
}

function push(tone: Toast['tone'], title: string, text?: string) {
  const id = next++
  toasts.unshift({ id, tone, title, text })
  // only a few stay; the oldest goes when a sixth arrives
  while (toasts.length > 5) dismiss(toasts[toasts.length - 1].id)
  timers.set(id, setTimeout(() => dismiss(id), tone === 'error' ? 6000 : 4000))
  return id
}

// hovering the stack holds every timer, leaving it starts them again
export function hold(paused: boolean) {
  for (const t of toasts) {
    clearTimeout(timers.get(t.id))
    if (!paused) timers.set(t.id, setTimeout(() => dismiss(t.id), 2500))
  }
}

export const toast = {
  success: (title: string, text?: string) => push('success', title, text),
  error: (title: string, text?: string) => push('error', title, text),
  info: (title: string, text?: string) => push('info', title, text)
}
