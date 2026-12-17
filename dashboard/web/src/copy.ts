import { toast } from './toast.ts'

// Copies text and says so. navigator.clipboard only exists on https pages (not the dev server on http), so the old
// select-and-copy trick is the fallback.
export async function copy(text: string, what: string) {
  try {
    await navigator.clipboard.writeText(text)
  } catch {
    const box = document.createElement('textarea')
    box.value = text
    box.style.cssText = 'position:fixed;opacity:0'
    document.body.append(box)
    box.select()
    const ok = document.execCommand('copy')
    box.remove()
    if (!ok) return toast.error("Couldn't copy", 'Your browser blocked it.')
  }
  toast.success('Copied', what)
}
