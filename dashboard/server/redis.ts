import { createConnection } from 'node:net'

// The bot keeps each guilds row in Redis (guild:<id>, 30 minutes). After the dashboard changes one, it drops that
// key so the bot reads the new settings right away. A plain RESP connection: AUTH, SELECT, DEL, QUIT.
const HOST = process.env.REDIS_HOST || 'redis'
const PORT = Number(process.env.REDIS_PORT || 6379)
const PASSWORD = process.env.REDIS_PASSWORD || ''
const DB = process.env.REDIS_DB || '0'

const command = (...args: string[]) => `*${args.length}\r\n${args.map((a) => `$${Buffer.byteLength(a)}\r\n${a}\r\n`).join('')}`

export const forgetGuildRow = (guildId: string) => forgetKeys(`guild:${guildId}`)

// any of the bot's cached keys (Security also drops security:<id>, its guild_security row, 10 minutes)
export function forgetKeys(...keys: string[]): Promise<void> {
  return new Promise((resolve) => {
    const socket = createConnection({ host: HOST, port: PORT }, () => {
      socket.write((PASSWORD ? command('AUTH', PASSWORD) : '') + command('SELECT', DB) + command('DEL', ...keys) + command('QUIT'))
    })
    socket.setTimeout(3000, () => socket.destroy())
    socket.on('data', () => {})
    socket.on('error', (err) => {
      console.error('[dashboard] redis:', err.message)
      resolve()
    })
    socket.on('close', () => resolve())
  })
}

// GETDEL: true when the key was there (the Activity's "open the dashboard" note from /dashboard, 2 minutes)
export function takeKey(key: string): Promise<boolean> {
  return new Promise((resolve) => {
    let reply = ''
    const socket = createConnection({ host: HOST, port: PORT }, () => {
      socket.write((PASSWORD ? command('AUTH', PASSWORD) : '') + command('SELECT', DB) + command('GETDEL', key) + command('QUIT'))
    })
    socket.setTimeout(3000, () => socket.destroy())
    socket.on('data', (chunk) => (reply += chunk.toString()))
    socket.on('error', (err) => console.error('[dashboard] redis:', err.message))
    socket.on('close', () => resolve(/^\$\d+\r\n/m.test(reply)))
  })
}
