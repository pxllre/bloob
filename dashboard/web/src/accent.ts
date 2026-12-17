import { reactive, watchEffect } from 'vue'

// the page's glow colour (--tint): the playing song's (on the Player), else the open member's, else the server's, else bloob's blue
const DEFAULT = '140 150 255'
const tints = reactive<{ song: string | null; member: string | null; server: string | null }>({ song: null, member: null, server: null })
watchEffect(() => document.documentElement.style.setProperty('--tint', tints.song ?? tints.member ?? tints.server ?? DEFAULT))

export function setTint(layer: 'song' | 'member' | 'server', rgb: string | null) {
  tints[layer] = rgb
}

export const hexTint = (n: number) => `${(n >> 16) & 255} ${(n >> 8) & 255} ${n & 255}`

// a picture's main colour as "r g b": the most colourful hue wins over greys, then it's lifted so it glows on the dark page.
// null when the picture is grey or can't be read.
const seen = new Map<string, Promise<string | null>>()
export function tintOf(url: string): Promise<string | null> {
  let hit = seen.get(url)
  if (!hit) {
    hit = new Promise((done) => {
      const img = new Image()
      img.crossOrigin = 'anonymous'
      img.onerror = () => done(null)
      img.onload = () => {
        try {
          const size = 32
          const canvas = document.createElement('canvas')
          canvas.width = canvas.height = size
          const cx = canvas.getContext('2d', { willReadFrequently: true })!
          cx.drawImage(img, 0, 0, size, size)
          const px = cx.getImageData(0, 0, size, size).data
          const buckets = Array.from({ length: 12 }, () => ({ w: 0, r: 0, g: 0, b: 0 }))
          for (let i = 0; i < px.length; i += 4) {
            if (px[i + 3] < 128) continue
            const [r, g, b] = [px[i], px[i + 1], px[i + 2]]
            const max = Math.max(r, g, b)
            const min = Math.min(r, g, b)
            const sat = max ? (max - min) / max : 0
            if (sat < 0.18 || max < 40) continue
            let hue = 0
            if (max === r) hue = ((g - b) / (max - min) + 6) % 6
            else if (max === g) hue = (b - r) / (max - min) + 2
            else hue = (r - g) / (max - min) + 4
            const w = sat * sat * (max / 255)
            const k = buckets[Math.floor(hue * 2) % 12]
            k.w += w
            k.r += r * w
            k.g += g * w
            k.b += b * w
          }
          const best = buckets.reduce((a, b) => (b.w > a.w ? b : a))
          if (best.w < 0.5) return done(null)
          const [r, g, b] = [best.r / best.w, best.g / best.w, best.b / best.w]
          const lift = 235 / Math.max(r, g, b)
          done([r, g, b].map((c) => Math.round(Math.min(255, c * lift))).join(' '))
        } catch {
          done(null)
        }
      }
      img.src = url
    })
    seen.set(url, hit)
  }
  return hit
}
