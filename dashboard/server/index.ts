import { serve } from '@hono/node-server'
import { serveStatic } from '@hono/node-server/serve-static'
import { existsSync, readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'
import { Hono } from 'hono'
import { activity, serveImage } from './activity.ts'
import { decideAppeal, getAppeal, getAppealSettings, listAppeals, saveAppealSettings, sendAppeal, setAppealPage } from './appeals.ts'
import { BASE_URL, CLIENT_ID, auth, getSession } from './auth.ts'
import { getLyrics, getMusic, musicAction, musicHistory, musicSettings, searchMusic } from './music.ts'
import { cleanupNames, getFilter, saveFilter } from './filter.ts'
import { getSecurity, saveSecurity, securityLog } from './security.ts'
import { getAccess, saveAccess } from './access.ts'
import {
  getBirthdayConfig,
  previewBirthdayMessage,
  revokeBirthdayGrant,
  saveBirthdayConfig,
  saveMyBirthday,
  setBirthdayChannel,
  setBirthdayRole,
  testBirthdayMessage
} from './birthdays.ts'
import {
  blockConfessionTarget,
  getConfessionAuthor,
  getConfessions,
  listConfessions,
  previewConfessionMessage,
  removeConfession,
  resendConfessionPanel,
  saveConfessions,
  setConfessionChannel,
  setConfessionReports
} from './confessions.ts'
import { getGreetings, saveAward, saveGreeting, testGreeting } from './greetings.ts'
import {
  cleanupLevels,
  getLevels,
  getLevelsLeaderboard,
  manageLevelRoles,
  previewLevelMessage,
  resetLevels,
  saveLevelsSettings,
  setMemberLevel,
  syncLevelRoles
} from './levels.ts'
import { getProfile, saveProfile } from './profile.ts'
import {
  convertTicketOption,
  createTicketForm,
  createTicketFormField,
  createTicketOption,
  createTicketPanel,
  deleteTicketForm,
  deleteTicketFormField,
  deleteTicketOption,
  deleteTicketPanel,
  getTicketDetail,
  getTicketProfiles,
  getTickets,
  getTicketStats,
  listTickets,
  moveTicketFormField,
  moveTicketOption,
  previewTicketMessage,
  runTicketAccess,
  runTicketAction,
  runTicketNotes,
  runTicketTrainee,
  saveTicketBlacklist,
  saveTicketConfig,
  saveTicketProfile,
  sendTicketPanel,
  setTicketConfigChannel,
  updateTicketForm,
  updateTicketFormField,
  updateTicketOption,
  updateTicketPanel,
  updateTicketReason
} from './tickets.ts'
import { getLogs, getVoicemaster, logsAction, voicemasterAction, voicemasterLeaderboard } from './panels.ts'
import {
  getActivity,
  getBirthdays,
  getGuild,
  getLog,
  getMemberProfile,
  getMembers,
  getModeration,
  inviteUrl,
  listGuilds,
  runSetup,
  saveSettings
} from './guilds.ts'

export const ACTIVITY_HOST = (process.env.ACTIVITY_HOST || 'activity.bloob.lol').toLowerCase()

export function isActivityHost(host: string | undefined): boolean {
  if (!host) return false
  return host.replace(/:\d+$/, '').toLowerCase() === ACTIVITY_HOST
}

// On activity.bloob.lol only the Activity's page, its endpoints, the API (Bearer token: the player and /dashboard's
// whole dashboard) and static assets are reachable.

export function isAllowedActivityPath(path: string): boolean {
  if (path === '/' || path === '/api/music/lyrics' || path === '/logo.png' || path === '/favicon.ico') return true
  return ['/activity/', '/api/', '/assets/', '/cdn/', '/fonts/', '/ingest/'].some((p) => path.startsWith(p))
}

export const app = new Hono()

// Enforce activity.bloob.lol route allowlist before any dashboard or auth routes run
app.use('*', async (c, next) => {
  if (isActivityHost(c.req.header('host')) && !isAllowedActivityPath(c.req.path)) {
    return c.req.path.startsWith('/api/') ? c.json({ error: 'not_found' }, 404) : c.text('Not Found', 404)
  }
  await next()
})

app.route('/auth', auth)
app.route('/activity', activity)
// the dashboard in the Activity asks for Discord's pictures as /cdn/... (patchUrlMappings); Discord's proxy sends
// them here, so fetch them from Discord's CDN
app.get('/cdn/*', (c) => serveImage(c, `https://cdn.discordapp.com${c.req.path.slice(4)}${new URL(c.req.url).search}`))

// PostHog through our own host: inside Discord the Activity can only reach its own origin
app.all('/ingest/*', async (c) => {
  const url = new URL(c.req.url)
  const path = url.pathname.slice('/ingest'.length)
  const host = path.startsWith('/static/') ? 'us-assets.i.posthog.com' : 'us.i.posthog.com'
  const headers = new Headers(c.req.raw.headers)
  for (const name of ['host', 'cookie', 'authorization', 'connection', 'content-length']) headers.delete(name)
  const ip = c.req.header('cf-connecting-ip')
  if (ip) headers.set('x-forwarded-for', ip)
  const method = c.req.method
  const res = await fetch(`https://${host}${path}${url.search}`, {
    method,
    headers,
    body: method === 'GET' || method === 'HEAD' ? undefined : await c.req.arrayBuffer()
  }).catch(() => null)
  if (!res) return c.text('Bad Gateway', 502)
  const out = new Headers(res.headers)
  for (const name of ['content-encoding', 'content-length', 'transfer-encoding', 'set-cookie']) out.delete(name)
  return new Response(res.body, { status: res.status, headers: out })
})

app.get('/api/me', (c) => {
  const session = getSession(c)
  if (!session) return c.json({ error: 'logged_out' }, 401)
  return c.json({ id: session.id, username: session.username, name: session.name, avatar: session.avatar })
})

// "Add server" on the server list: Discord's invite page, where people pick the server
app.get('/api/invite', (c) => c.redirect(inviteUrl()))
app.get('/api/guilds', listGuilds)
app.get('/api/guilds/:id', getGuild)
app.get('/api/guilds/:id/activity', getActivity)
app.put('/api/guilds/:id/settings', saveSettings)
app.post('/api/guilds/:id/setup/:kind', runSetup)
app.get('/api/guilds/:id/log', getLog)
app.get('/api/guilds/:id/birthdays', getBirthdays)
app.get('/api/guilds/:id/birthdays/config', getBirthdayConfig)
app.put('/api/guilds/:id/birthdays/config', saveBirthdayConfig)
app.post('/api/guilds/:id/birthdays/channel', setBirthdayChannel)
app.post('/api/guilds/:id/birthdays/role', setBirthdayRole)
app.delete('/api/guilds/:id/birthdays/grants/:grantId', revokeBirthdayGrant)
app.post('/api/guilds/:id/birthdays/preview', previewBirthdayMessage)
app.post('/api/guilds/:id/birthdays/test', testBirthdayMessage)
app.put('/api/guilds/:id/birthdays/me', saveMyBirthday)
app.get('/api/guilds/:id/moderation', getModeration)
app.get('/api/guilds/:id/members', getMembers)
app.get('/api/guilds/:id/members/:memberId', getMemberProfile)
app.get('/api/guilds/:id/music', getMusic)
app.post('/api/guilds/:id/music', musicAction)
app.get('/api/guilds/:id/music/search', searchMusic)
app.get('/api/guilds/:id/music/history', musicHistory)
app.get('/api/guilds/:id/music/settings', musicSettings)
app.get('/api/music/lyrics', getLyrics)
app.get('/api/guilds/:id/filter', getFilter)
app.put('/api/guilds/:id/filter', saveFilter)
app.post('/api/guilds/:id/filter/cleanup', cleanupNames)
app.get('/api/guilds/:id/security', getSecurity)
app.put('/api/guilds/:id/security', saveSecurity)
app.get('/api/guilds/:id/security/log', securityLog)
app.get('/api/guilds/:id/access', getAccess)
app.put('/api/guilds/:id/access', saveAccess)
app.get('/api/guilds/:id/greetings', getGreetings)
app.put('/api/guilds/:id/greetings', saveGreeting)
app.put('/api/guilds/:id/greetings/award', saveAward)
app.post('/api/guilds/:id/greetings/test', testGreeting)
app.get('/api/guilds/:id/confessions', getConfessions)
app.put('/api/guilds/:id/confessions', saveConfessions)
app.post('/api/guilds/:id/confessions/channel', setConfessionChannel)
app.post('/api/guilds/:id/confessions/reports', setConfessionReports)
app.post('/api/guilds/:id/confessions/resend', resendConfessionPanel)
app.post('/api/guilds/:id/confessions/preview', previewConfessionMessage)
app.post('/api/guilds/:id/confessions/block', blockConfessionTarget)
app.post('/api/guilds/:id/confessions/remove', removeConfession)
app.get('/api/guilds/:id/confessions/list', listConfessions)
app.get('/api/guilds/:id/confessions/:number/author', getConfessionAuthor)
app.get('/api/guilds/:id/tickets', getTickets)
app.put('/api/guilds/:id/tickets/config', saveTicketConfig)
app.post('/api/guilds/:id/tickets/config/channel', setTicketConfigChannel)
app.put('/api/guilds/:id/tickets/blacklist', saveTicketBlacklist)
app.post('/api/guilds/:id/tickets/panels', createTicketPanel)
app.put('/api/guilds/:id/tickets/panels/:panelId', updateTicketPanel)
app.delete('/api/guilds/:id/tickets/panels/:panelId', deleteTicketPanel)
app.post('/api/guilds/:id/tickets/panels/:panelId/send', sendTicketPanel)
app.post('/api/guilds/:id/tickets/panels/:panelId/options', createTicketOption)
app.put('/api/guilds/:id/tickets/options/:optionId', updateTicketOption)
app.post('/api/guilds/:id/tickets/options/:optionId/convert', convertTicketOption)
app.post('/api/guilds/:id/tickets/options/:optionId/move', moveTicketOption)
app.delete('/api/guilds/:id/tickets/options/:optionId', deleteTicketOption)
app.post('/api/guilds/:id/tickets/forms', createTicketForm)
app.put('/api/guilds/:id/tickets/forms/:formId', updateTicketForm)
app.delete('/api/guilds/:id/tickets/forms/:formId', deleteTicketForm)
app.post('/api/guilds/:id/tickets/forms/:formId/fields', createTicketFormField)
app.put('/api/guilds/:id/tickets/forms/:formId/fields/:fieldId', updateTicketFormField)
app.post('/api/guilds/:id/tickets/forms/:formId/fields/:fieldId/move', moveTicketFormField)
app.delete('/api/guilds/:id/tickets/forms/:formId/fields/:fieldId', deleteTicketFormField)
app.post('/api/guilds/:id/tickets/preview', previewTicketMessage)
app.get('/api/guilds/:id/tickets/list', listTickets)
app.get('/api/guilds/:id/tickets/item/:ticketId', getTicketDetail)
app.put('/api/guilds/:id/tickets/item/:ticketId/reason', updateTicketReason)
app.post('/api/guilds/:id/tickets/item/:ticketId/action', runTicketAction)
app.post('/api/guilds/:id/tickets/item/:ticketId/access', runTicketAccess)
app.post('/api/guilds/:id/tickets/item/:ticketId/trainee', runTicketTrainee)
app.post('/api/guilds/:id/tickets/item/:ticketId/notes', runTicketNotes)
app.get('/api/guilds/:id/tickets/stats', getTicketStats)
app.get('/api/guilds/:id/tickets/profiles', getTicketProfiles)
app.put('/api/guilds/:id/tickets/profiles/:userId', saveTicketProfile)
app.get('/api/guilds/:id/levels', getLevels)
app.get('/api/guilds/:id/levels/leaderboard', getLevelsLeaderboard)
app.put('/api/guilds/:id/levels', saveLevelsSettings)
app.post('/api/guilds/:id/levels/preview', previewLevelMessage)
app.post('/api/guilds/:id/levels/roles', manageLevelRoles)
app.post('/api/guilds/:id/levels/sync', syncLevelRoles)
app.post('/api/guilds/:id/levels/member', setMemberLevel)
app.post('/api/guilds/:id/levels/cleanup', cleanupLevels)
app.post('/api/guilds/:id/levels/reset', resetLevels)
app.get('/api/guilds/:id/profile', getProfile)
app.put('/api/guilds/:id/profile', saveProfile)
app.get('/api/guilds/:id/logs', getLogs)
app.post('/api/guilds/:id/logs', logsAction)
app.get('/api/guilds/:id/voicemaster', getVoicemaster)
app.get('/api/guilds/:id/voicemaster/leaderboard', voicemasterLeaderboard)
app.post('/api/guilds/:id/voicemaster', voicemasterAction)
app.get('/api/guilds/:id/appeals', listAppeals)
app.put('/api/guilds/:id/appeals/page', setAppealPage)
app.get('/api/guilds/:id/appeals/settings', getAppealSettings)
app.put('/api/guilds/:id/appeals/settings', saveAppealSettings)
app.post('/api/guilds/:id/appeals/:appeal', decideAppeal)

// the public appeal page (bloob.lol/appeal/<slug> sends people here); its own login, see /auth/appeal
app.get('/api/appeal/:slug', getAppeal)
app.post('/api/appeal/:slug', sendAppeal)

// in production (dash.bloob.lol and activity.bloob.lol) this server also hands out the built app
const DIST = 'web/dist'
const activityHtml = existsSync(`${DIST}/activity.html`)
  ? readFileSync(`${DIST}/activity.html`, 'utf8').replace('</head>', `  <meta name="discord-client-id" content="${CLIENT_ID}" />\n  </head>`)
  : null

if (existsSync(`${DIST}/index.html`)) {
  const index = readFileSync(`${DIST}/index.html`, 'utf8')
  const immutable = (_path: string, c: { header: (name: string, value: string) => void }) =>
    c.header('Cache-Control', 'public, max-age=31536000, immutable')
  app.use('/assets/*', serveStatic({ root: DIST, onFound: immutable }))
  app.use('/fonts/*', serveStatic({ root: DIST, onFound: immutable }))
  app.use('/logo.png', serveStatic({ root: DIST, onFound: (_path, c) => c.header('Cache-Control', 'public, max-age=86400') }))
  app.get('/', (c, next) => {
    if (isActivityHost(c.req.header('host')) && activityHtml) return c.html(activityHtml)
    return next()
  })
  app.use('*', serveStatic({ root: DIST }))
  app.get('*', (c) => (isActivityHost(c.req.header('host')) ? c.text('Not Found', 404) : c.html(index)))
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  // in dev only Vite talks to this, so it stays on 127.0.0.1; the production container listens on every interface
  const port = Number(process.env.DASHBOARD_API_PORT || 5181)
  serve({ fetch: app.fetch, hostname: process.env.DASHBOARD_HOST || '127.0.0.1', port })
  console.log(`[dashboard] api on http://127.0.0.1:${port} (public: ${BASE_URL}, activity: ${ACTIVITY_HOST})`)
}
