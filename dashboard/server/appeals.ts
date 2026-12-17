import type { Context } from 'hono'
import { SLUG, getAppealUser, getSession } from './auth.ts'
import { pool } from './db.ts'
import { forgetGuildRow } from './redis.ts'
import { BOT_TOKEN, botGuildIds, canManage, discord, guildMeta, lookup, userGuilds } from './guilds.ts'
import { bot } from './panels.ts'

// what can be appealed: a ban, timeout, jail or mute bloob or Discord still holds against them in the server
// (never kicks, warns, image or reaction mutes; adore/services/appeals.py has the same list)
type Kind = 'ban' | 'timeout' | 'jail' | 'mute'
const KINDS: Record<Kind, { label: string; cases: string[] }> = {
  ban: { label: 'Ban', cases: ['ban', 'hardban', 'tempban', 'softban'] },
  timeout: { label: 'Timeout', cases: ['timeout'] },
  jail: { label: 'Jail', cases: ['jail'] },
  mute: { label: 'Mute', cases: ['mute'] }
}
const KIND_KEYS = Object.keys(KINDS) as Kind[]
type Punishment = { kind: Kind; label: string; reason: string | null; since: string | null; until: string | null; caseId: number | null }
type Question = { label: string; required: boolean }
type Answer = { q: string; a: string }
const MAX_ANSWER = 1000
const MAX_QUESTIONS = 5
const MAX_LABEL = 100

// each punishment's form: the server's own questions (guild_appeal_forms), else these three
const PAST: Record<Kind, string> = { ban: 'banned', timeout: 'timed out', jail: 'jailed', mute: 'muted' }
const LIFT: Record<Kind, string> = {
  ban: 'Why should you be unbanned?',
  timeout: 'Why should your timeout be removed?',
  jail: 'Why should you be unjailed?',
  mute: 'Why should you be unmuted?'
}
const standard = (kind: Kind): Question[] => [
  { label: `Why were you ${PAST[kind]}?`, required: true },
  { label: LIFT[kind], required: true },
  { label: 'Is there anything else we should know?', required: false }
]
async function forms(guildId: string) {
  const { rows } = await pool.query<{ punishment: Kind; questions: Question[] }>('SELECT punishment, questions FROM guild_appeal_forms WHERE guild_id = $1', [guildId])
  return Object.fromEntries(
    KIND_KEYS.map((k) => {
      const own = rows.find((r) => r.punishment === k)?.questions
      return [k, { custom: !!own, questions: own ?? standard(k) }]
    })
  ) as Record<Kind, { custom: boolean; questions: Question[] }>
}

// appeals sent before forms existed stored { why, lift, extra }
function answersOf(kind: string, raw: unknown): Answer[] {
  if (Array.isArray(raw)) return raw.filter((x) => x && typeof x.a === 'string' && x.a)
  const old = (raw ?? {}) as { why?: string; lift?: string; extra?: string }
  const k = (kind in KINDS ? kind : 'ban') as Kind
  const [why, lift, extra] = standard(k)
  return [
    { q: why.label, a: old.why ?? '' },
    { q: lift.label, a: old.lift ?? '' },
    { q: extra.label, a: old.extra ?? '' }
  ].filter((x) => x.a)
}

const notFound = (path: string) => (err: unknown) => {
  if (err instanceof Error && err.message === `${path} 404`) return null
  throw err
}

// what Discord and bloob's tables hold against this person right now, each with its latest case
async function punishments(guildId: string, userId: string): Promise<Punishment[]> {
  const banPath = `/guilds/${guildId}/bans/${userId}`
  const memberPath = `/guilds/${guildId}/members/${userId}`
  const [ban, member, hardban, jail, mutes, cases] = await Promise.all([
    discord<{ reason: string | null }>(banPath, `Bot ${BOT_TOKEN}`).catch(notFound(banPath)),
    discord<{ communication_disabled_until?: string | null }>(memberPath, `Bot ${BOT_TOKEN}`).catch(notFound(memberPath)),
    pool.query<{ reason: string | null }>('SELECT reason FROM guild_hardbans WHERE guild_id = $1 AND user_id = $2 LIMIT 1', [guildId, userId]),
    pool.query<{ expires_at: string | null; created_at: string }>(
      'SELECT expires_at, created_at FROM guild_jails WHERE guild_id = $1 AND user_id = $2 AND (expires_at IS NULL OR expires_at > now())',
      [guildId, userId]
    ),
    pool.query<{ mute_type: string; reason: string | null; expires_at: string | null; created_at: string }>(
      `SELECT mute_type, reason, expires_at, created_at FROM guild_mutes
       WHERE guild_id = $1 AND user_id = $2 AND (expires_at IS NULL OR expires_at > now())`,
      [guildId, userId]
    ),
    pool.query<{ case_id: number; action: string; reason: string | null; created_at: string }>(
      `SELECT DISTINCT ON (action) case_id, action, reason, created_at FROM guild_cases
       WHERE guild_id = $1 AND target_id = $2 ORDER BY action, created_at DESC`,
      [guildId, userId]
    )
  ])
  const latest = (kind: Kind) =>
    cases.rows.filter((r) => KINDS[kind].cases.includes(r.action)).sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))[0]
  const make = (kind: Kind, reason: string | null, since: string | null, until: string | null): Punishment => {
    const c = latest(kind)
    return { kind, label: KINDS[kind].label, reason: c?.reason ?? reason, since: c?.created_at ?? since, until, caseId: c?.case_id ?? null }
  }

  const out: Punishment[] = []
  if (ban || hardban.rows[0]) out.push(make('ban', ban?.reason ?? hardban.rows[0]?.reason ?? null, null, null))
  const timeout = member?.communication_disabled_until
  if (timeout && Date.parse(timeout) > Date.now()) out.push(make('timeout', null, null, timeout))
  if (jail.rows[0]) out.push(make('jail', null, jail.rows[0].created_at, jail.rows[0].expires_at))
  for (const m of mutes.rows) if (m.mute_type in KINDS) out.push(make(m.mute_type as Kind, m.reason, m.created_at, m.expires_at))
  return out
}

// each punishment's appeal, if they already sent one for this same case
async function withAppeals(guildId: string, userId: string, list: Punishment[]) {
  const rows = (
    await pool.query<{ punishment: string; case_id: number | null; status: string; created_at: string; reviewed_at: string | null }>(
      `SELECT DISTINCT ON (punishment) punishment, case_id, status, created_at, reviewed_at FROM guild_appeals
       WHERE guild_id = $1 AND user_id = $2 ORDER BY punishment, created_at DESC`,
      [guildId, userId]
    )
  ).rows
  return list.map((p) => {
    const a = rows.find((r) => r.punishment === p.kind && r.case_id === p.caseId)
    return { ...p, appeal: a ? { status: a.status, at: a.created_at, reviewedAt: a.reviewed_at } : null }
  })
}

async function pageGuild(slug: string) {
  if (!SLUG.test(slug)) return null
  const row = (
    await pool.query<{ guild_id: string; enabled: boolean | null }>(
      'SELECT p.guild_id::text, g.appeals_enabled AS enabled FROM guild_appeal_pages p LEFT JOIN guilds g ON g.guild_id = p.guild_id WHERE p.slug = $1',
      [slug]
    )
  ).rows[0]
  if (!row || !(await botGuildIds()).has(row.guild_id)) return null
  return Object.assign(await guildMeta(row.guild_id), { closed: row.enabled === false })
}

// bloob.lol/appeal/<slug>: the server, who is logged in, and what they can appeal
export async function getAppeal(c: Context) {
  try {
    const guild = await pageGuild(c.req.param('slug') ?? '')
    if (!guild) return c.json({ error: 'not_found' }, 404)
    const who = getAppealUser(c)
    const base = { guild: { id: guild.id, name: guild.name, icon: guild.icon, banner: guild.banner, splash: guild.splash }, closed: guild.closed }
    if (guild.closed) return c.json({ ...base, user: null, punishments: [] })
    if (!who) return c.json({ ...base, user: null, punishments: [] })
    const [list, form] = await Promise.all([punishments(guild.id, who.id).then((p) => withAppeals(guild.id, who.id, p)), forms(guild.id)])
    return c.json({
      ...base,
      user: { id: who.id, username: who.username, avatar: who.avatar },
      punishments: list.map((p) => ({ ...p, questions: form[p.kind].questions }))
    })
  } catch (err) {
    console.error('[dashboard] appeal page failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

export async function sendAppeal(c: Context) {
  const who = getAppealUser(c)
  if (!who) return c.json({ error: 'logged_out' }, 401)
  const body = await c.req.json<{ kind?: string; answers?: unknown[] }>().catch(() => null)
  const text = (v: unknown) => (typeof v === 'string' ? v.trim() : '')
  if (!body || !(body.kind && body.kind in KINDS) || !Array.isArray(body.answers)) return c.json({ error: 'bad_request' }, 400)
  try {
    const guild = await pageGuild(c.req.param('slug') ?? '')
    if (!guild) return c.json({ error: 'not_found' }, 404)
    if (guild.closed) return c.json({ error: 'closed' }, 409)
    const list = await withAppeals(guild.id, who.id, await punishments(guild.id, who.id))
    const p = list.find((x) => x.kind === body?.kind)
    if (!p) return c.json({ error: 'not_punished' }, 409)
    if (p.appeal) return c.json({ error: 'already_sent' }, 409)
    // one answer per question of this punishment's form, in order
    const questions = (await forms(guild.id))[p.kind].questions
    const answers: Answer[] = questions.map((q, i) => ({ q: q.label, a: text(body.answers![i]) }))
    if (answers.some((x, i) => x.a.length > MAX_ANSWER || (questions[i].required && !x.a))) return c.json({ error: 'bad_request' }, 400)
    const { rows } = await pool.query<{ id: number }>(
      'INSERT INTO guild_appeals (guild_id, user_id, punishment, case_id, answers) VALUES ($1, $2, $3, $4, $5) RETURNING id',
      [guild.id, who.id, p.kind, p.caseId, JSON.stringify(answers.filter((x) => x.a))]
    )
    // the bot posts the review card and the log line (adore/services/appeals.py); the appeal is stored either way
    void bot(`/${guild.id}/appeals`, { method: 'POST', body: JSON.stringify({ action: 'posted', appeal: rows[0].id, user: who.id }) })
    return c.json({ ok: true })
  } catch (err) {
    console.error('[dashboard] appeal send failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

// the server's managers: the dashboard's Appeals page
async function managed(c: Context) {
  const session = getSession(c)
  if (!session) return null
  const id = c.req.param('id') ?? ''
  const [mine, bot] = await Promise.all([userGuilds(session.id, session.token), botGuildIds()])
  const here = mine.find((g) => g.id === id)
  if (!here || !bot.has(id) || !canManage(here)) return null
  return { session, id, owner: here.owner }
}

const STATUSES = ['pending', 'approved', 'denied'] as const

export async function listAppeals(c: Context) {
  try {
    const m = await managed(c)
    if (!m) return c.json({ error: 'not_found' }, 404)
    const status = (STATUSES as readonly string[]).includes(c.req.query('status') ?? '') ? c.req.query('status')! : 'pending'
    const [page, counts, rows] = await Promise.all([
      pool.query<{ slug: string; created_at: string }>('SELECT slug, created_at FROM guild_appeal_pages WHERE guild_id = $1', [m.id]),
      pool.query<{ status: string; n: number }>('SELECT status, count(*)::int AS n FROM guild_appeals WHERE guild_id = $1 GROUP BY status', [m.id]),
      pool.query<{
        id: number
        user_id: string
        punishment: Kind
        case_id: number | null
        answers: unknown
        reviewer_id: string | null
        reviewed_at: string | null
        created_at: string
        reason: string | null
      }>(
        `SELECT a.id, a.user_id::text, a.punishment, a.case_id, a.answers, a.reviewer_id::text, a.reviewed_at, a.created_at, c.reason
         FROM guild_appeals a LEFT JOIN guild_cases c ON c.guild_id = a.guild_id AND c.case_id = a.case_id
         WHERE a.guild_id = $1 AND a.status = $2 ORDER BY a.created_at ${status === 'pending' ? 'ASC' : 'DESC'} LIMIT 100`,
        [m.id, status]
      )
    ])
    const people = await lookup(m.id, rows.rows.flatMap((r) => (r.reviewer_id ? [r.user_id, r.reviewer_id] : [r.user_id])))
    let suggestion = ''
    if (!page.rows[0]) {
      const g = await guildMeta(m.id)
      const fromName = g.name.toLowerCase().normalize('NFKD').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 32).replace(/-+$/, '')
      suggestion = [g.vanity_url_code?.toLowerCase() ?? '', fromName].find((s) => SLUG.test(s)) ?? ''
    }
    return c.json({
      page: page.rows[0] ? { slug: page.rows[0].slug, createdAt: page.rows[0].created_at } : null,
      owner: m.owner,
      suggestion,
      counts: Object.fromEntries(STATUSES.map((s) => [s, counts.rows.find((r) => r.status === s)?.n ?? 0])),
      appeals: rows.rows.map((r) => ({
        id: r.id,
        user: people.get(r.user_id),
        kind: r.punishment,
        label: KINDS[r.punishment]?.label ?? r.punishment,
        caseId: r.case_id,
        reason: r.reason,
        answers: answersOf(r.punishment, r.answers),
        reviewer: r.reviewer_id ? people.get(r.reviewer_id) : null,
        at: r.created_at,
        reviewedAt: r.reviewed_at
      }))
    })
  } catch (err) {
    console.error('[dashboard] appeals failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

// the owner picks the link once; it can't be changed after
export async function setAppealPage(c: Context) {
  try {
    const m = await managed(c)
    if (!m) return c.json({ error: 'not_found' }, 404)
    if (!m.owner) return c.json({ error: 'owner_only' }, 403)
    const body = await c.req.json<{ slug?: string }>().catch(() => null)
    const slug = (body?.slug ?? '').trim().toLowerCase()
    if (!SLUG.test(slug)) return c.json({ error: 'bad_slug' }, 400)
    if ((await pool.query('INSERT INTO guilds (guild_id) VALUES ($1) ON CONFLICT DO NOTHING', [m.id])).rowCount) await forgetGuildRow(m.id)
    const res = await pool.query(
      'INSERT INTO guild_appeal_pages (guild_id, slug, created_by) VALUES ($1, $2, $3) ON CONFLICT (guild_id) DO NOTHING',
      [m.id, slug, m.session.id]
    )
    if (!res.rowCount) return c.json({ error: 'already_set' }, 409)
    return c.json({ slug })
  } catch (err) {
    if ((err as { code?: string }).code === '23505') return c.json({ error: 'taken' }, 409)
    console.error('[dashboard] appeal page save failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

// Approve / Reject: the bot lifts the punishment, DMs them, updates the review card and logs it (adore/services/appeals.py),
// the same as the card's buttons in the review channel
export async function decideAppeal(c: Context) {
  const m = await managed(c)
  if (!m) return c.json({ error: 'not_found' }, 404)
  const body = await c.req.json<{ decision?: string }>().catch(() => null)
  const appealId = Number(c.req.param('appeal'))
  if (!Number.isSafeInteger(appealId) || (body?.decision !== 'approve' && body?.decision !== 'deny')) return c.json({ error: 'bad_request' }, 400)
  const res = await bot(`/${m.id}/appeals`, { method: 'POST', body: JSON.stringify({ action: 'decide', appeal: appealId, decision: body.decision, user: m.session.id }) })
  if (!res) return c.json({ error: 'offline' }, 503)
  const out = (await res.json().catch(() => ({}))) as { status?: string; dm?: boolean; error?: string }
  if (!res.ok) return c.json({ error: out.error === 'not_found' ? 'gone' : (out.error ?? 'failed') }, res.status === 404 ? 409 : (res.status as 409))
  return c.json({ status: out.status, dm: out.dm })
}

// the Appeals page's Settings and Forms tabs: appeals on/off, the review and log channels, each punishment's form
const TEXT = 0
const NEWS = 5
async function textChannels(guildId: string) {
  const list = await discord<{ id: string; name: string; type: number; position: number }[]>(`/guilds/${guildId}/channels`, `Bot ${BOT_TOKEN}`)
  return list.filter((ch) => ch.type === TEXT || ch.type === NEWS).sort((a, b) => a.position - b.position).map((ch) => ({ id: ch.id, name: ch.name }))
}

export async function getAppealSettings(c: Context) {
  try {
    const m = await managed(c)
    if (!m) return c.json({ error: 'not_found' }, 404)
    const [row, channels, form] = await Promise.all([
      pool.query<{ enabled: boolean | null; review: string | null; log: string | null }>(
        'SELECT appeals_enabled AS enabled, appeal_review_channel::text AS review, appeal_log_channel::text AS log FROM guilds WHERE guild_id = $1',
        [m.id]
      ),
      textChannels(m.id),
      forms(m.id)
    ])
    const r = row.rows[0]
    const known = (id: string | null | undefined) => (id && channels.some((ch) => ch.id === id) ? id : null)
    return c.json({ enabled: r?.enabled !== false, review: known(r?.review), log: known(r?.log), channels, forms: form, kinds: KIND_KEYS.map((k) => ({ key: k, label: KINDS[k].label })) })
  } catch (err) {
    console.error('[dashboard] appeal settings failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}

// any of { enabled, review, log } (a channel id or null), or { form: { kind, questions } } (questions null goes back to the standard three)
export async function saveAppealSettings(c: Context) {
  try {
    const m = await managed(c)
    if (!m) return c.json({ error: 'not_found' }, 404)
    const body = await c.req.json<{ enabled?: boolean; review?: string | null; log?: string | null; form?: { kind?: string; questions?: Question[] | null } }>().catch(() => null)
    if (!body) return c.json({ error: 'bad_request' }, 400)
    if ((await pool.query('INSERT INTO guilds (guild_id) VALUES ($1) ON CONFLICT DO NOTHING', [m.id])).rowCount) await forgetGuildRow(m.id)

    if (body.form) {
      const kind = body.form.kind as Kind
      if (!(kind in KINDS)) return c.json({ error: 'bad_request' }, 400)
      if (body.form.questions === null) {
        await pool.query('DELETE FROM guild_appeal_forms WHERE guild_id = $1 AND punishment = $2', [m.id, kind])
        return c.json({ ok: true })
      }
      const qs = Array.isArray(body.form.questions) ? body.form.questions : []
      const questions = qs.map((q) => ({ label: typeof q?.label === 'string' ? q.label.trim() : '', required: q?.required === true }))
      if (!questions.length || questions.length > MAX_QUESTIONS || questions.some((q) => !q.label || q.label.length > MAX_LABEL) || !questions.some((q) => q.required))
        return c.json({ error: 'bad_form' }, 400)
      await pool.query(
        `INSERT INTO guild_appeal_forms (guild_id, punishment, questions) VALUES ($1, $2, $3)
         ON CONFLICT (guild_id, punishment) DO UPDATE SET questions = EXCLUDED.questions`,
        [m.id, kind, JSON.stringify(questions)]
      )
      return c.json({ ok: true })
    }

    const set: Record<string, unknown> = {}
    if (typeof body.enabled === 'boolean') set.appeals_enabled = body.enabled
    for (const [key, column] of [['review', 'appeal_review_channel'], ['log', 'appeal_log_channel']] as const) {
      const v = body[key]
      if (v === undefined) continue
      if (v !== null && !(await textChannels(m.id)).some((ch) => ch.id === v)) return c.json({ error: 'bad_channel' }, 400)
      set[column] = v
    }
    const cols = Object.keys(set)
    if (!cols.length) return c.json({ error: 'bad_request' }, 400)
    await pool.query(`UPDATE guilds SET ${cols.map((k, i) => `${k} = $${i + 2}`).join(', ')} WHERE guild_id = $1`, [m.id, ...Object.values(set)])
    if ('appeals_enabled' in set) await forgetGuildRow(m.id)
    return c.json({ ok: true })
  } catch (err) {
    console.error('[dashboard] appeal settings save failed:', err)
    return c.json({ error: 'failed' }, 502)
  }
}
