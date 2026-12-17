// Shared birthday date & timezone helpers for Overview (Birthdays.vue), Birthdays page (BirthdaySettings.vue),
// and Member Profile (MemberProfile.vue). Always falls back to UTC when a member has no timezone saved,
// matching BirthdayService and /birthday list in the bot.

export const MONTHS = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December'
] as const

export const DAYS_IN_MONTH = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31] as const

export type BirthdayVariableInfo = {
  name: string
  description: string
}

export const BIRTHDAY_VARIABLE_INFO: readonly BirthdayVariableInfo[] = [
  { name: 'birthday.date', description: 'Formatted date, like October 2' },
  { name: 'birthday.month', description: 'Month name, like October' },
  { name: 'birthday.day', description: 'Day of the month, like 2' },
  { name: 'birthday.days_until', description: 'Days until the next birthday' },
  { name: 'birthday.role', description: 'Mentions the birthday role' },
  { name: 'birthday.role.name', description: 'Birthday role name' },
  { name: 'birthday.channel', description: 'Mentions the announcement channel' }
]

export const BIRTHDAY_VARIABLES = BIRTHDAY_VARIABLE_INFO.map((v) => v.name)

export const isLeapYear = (y: number) => (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0
export const bdayDay = (y: number, m: number, d: number) => (m === 2 && d === 29 && !isLeapYear(y) ? 28 : d)
const daysBetween = (y1: number, m1: number, d1: number, y2: number, m2: number, d2: number) =>
  Math.round((Date.UTC(y2, m2 - 1, d2) - Date.UTC(y1, m1 - 1, d1)) / 86_400_000)

const fmtDateUtc = new Intl.DateTimeFormat('en', { month: 'long', day: 'numeric', timeZone: 'UTC' })
const fmtShortFullUtc = new Intl.DateTimeFormat('en', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' })

export function formatBirthdayDate(month: number, day: number): string {
  return fmtDateUtc.format(new Date(Date.UTC(2000, month - 1, day)))
}

export function formatIsoDate(isoDate: string): string {
  const [y, m, d] = isoDate.split('-').map(Number)
  if (!y || !m || !d) return isoDate
  return fmtShortFullUtc.format(new Date(Date.UTC(y, m - 1, d)))
}

function datePartsInTz(tz: string, ms: number) {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: tz,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23'
  }).formatToParts(new Date(ms))
  const get = (t: string) => Number(parts.find((p) => p.type === t)!.value)
  return { y: get('year'), m: get('month'), d: get('day'), h: get('hour'), min: get('minute'), s: get('second') }
}

function tzOffsetMs(tz: string, utcMs: number) {
  if (tz === 'UTC') return 0
  const whole = Math.floor(utcMs / 1000) * 1000
  const p = datePartsInTz(tz, whole)
  return Date.UTC(p.y, p.m - 1, p.d, p.h, p.min, p.s) - whole
}

function midnightInTz(tz: string, y: number, m: number, d: number) {
  const guess = Date.UTC(y, m - 1, d, 0, 0, 0)
  if (tz === 'UTC') return guess
  const t1 = guess - tzOffsetMs(tz, guess)
  return guess - tzOffsetMs(tz, t1)
}

export type BirthdayCountdown = {
  dateLabel: string
  today: boolean
  soon: boolean
  days: number
  sortMs: number
  label: string
  tz: string
  isUtc: boolean
  leapDay: boolean
}

export function computeCountdown(month: number, day: number, timezone: string | null, nowMs: number): BirthdayCountdown {
  const dateLabel = formatBirthdayDate(month, day)
  const tz = timezone || 'UTC'
  const isUtc = !timezone
  const leapDay = month === 2 && day === 29
  const cur = datePartsInTz(tz, nowMs)
  const dThis = bdayDay(cur.y, month, day)

  if (cur.m === month && cur.d === dThis) {
    return { dateLabel, today: true, soon: true, days: 0, sortMs: 0, label: 'Today', tz, isUtc, leapDay }
  }

  const ny = cur.m > month || (cur.m === month && cur.d > dThis) ? cur.y + 1 : cur.y
  const nd = bdayDay(ny, month, day)
  const days = daysBetween(cur.y, cur.m, cur.d, ny, month, nd)
  const diffMs = Math.max(0, midnightInTz(tz, ny, month, nd) - nowMs)

  let label: string
  if (diffMs < 86_400_000) {
    if (diffMs < 60_000) label = 'in <1 min'
    else if (diffMs < 3_600_000) {
      const m = Math.max(1, Math.round(diffMs / 60_000))
      label = m === 60 ? 'in 1 hour' : m === 1 ? 'in 1 minute' : `in ${m} minutes`
    } else {
      const h = Math.min(23, Math.max(1, Math.round(diffMs / 3_600_000)))
      label = h === 1 ? 'in 1 hour' : `in ${h} hours`
    }
  } else if (days === 1) {
    label = 'Tomorrow'
  } else {
    label = `in ${days} days`
  }

  return { dateLabel, today: false, soon: diffMs < 86_400_000 || days === 1, days, sortMs: diffMs, label, tz, isUtc, leapDay }
}
