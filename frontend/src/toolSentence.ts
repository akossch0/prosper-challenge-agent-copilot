/**
 * A tool use as one plain sentence, for the call detail and the live call: "Looked up the patient: found Dana Reyes,
 * born 12 Apr 1988", "Booked Thu 24 Dec, 9:00 with Dr. Sarah Chen · appt-6005". Built per tool from its arguments
 * and result (the shapes backend/mocks/tools.py returns). Never shows JSON: details expand as a key/value list.
 */
import { humanize } from './logic'

export type ToolIcon = 'search' | 'calendar' | 'cancel' | 'claim' | 'tool'
export type ToolSentence = {
  icon: ToolIcon
  lead: string
  /** The outcome, shown in bold. */
  strong?: string
  rest?: string
  /** A side effect happened (booked, cancelled): drawn in the accent colour. */
  did?: boolean
  /** The tool ran but did not get what it looked for. */
  miss?: boolean
}

type Obj = Record<string, unknown>
const obj = (x: unknown): Obj => (x && typeof x === 'object' && !Array.isArray(x) ? (x as Obj) : {})
const s = (x: unknown) => (x == null ? '' : String(x))

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']

/** "1988-04-12" → "12 Apr 1988"; anything else as it is. */
export function dateWords(v: unknown, withYear = true, withDay = false): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s(v))
  if (!m) return s(v)
  const d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]))
  const day = withDay ? `${DAYS[d.getUTCDay()]} ` : ''
  return `${day}${+m[3]} ${MONTHS[+m[2] - 1]}${withYear ? ` ${m[1]}` : ''}`
}

/** "09:00" → "9:00". */
const timeWords = (v: unknown) => s(v).replace(/^0(\d):/, '$1:')

/** An appointment or slot view: "Thu 24 Dec, 9:00 with Dr. Sarah Chen". */
function when(a: Obj): string {
  const d = a.date ? dateWords(a.date, false, true) : s(a.spoken)
  const t = a.time ? `, ${timeWords(a.time)}` : ''
  const who = a.provider ? ` with ${s(a.provider)}` : ''
  return `${d}${a.date ? t : ''}${who}`
}

const money = (v: unknown) => (typeof v === 'number' ? `$${v.toFixed(2)}` : s(v))

export function toolSentence(tool: string, args: Obj, result: unknown): ToolSentence {
  const r = obj(result)
  if (result === undefined) return { icon: 'tool', lead: `${humanize(tool)}…` }
  if (r.error === 'missing_values') {
    const missing = Array.isArray(r.missing) ? (r.missing as string[]).map((m) => humanize(m).toLowerCase()).join(' and ') : 'a value'
    return { icon: 'tool', lead: `${humanize(tool)} not run:`, strong: `${missing} missing`, miss: true }
  }
  switch (tool) {
    case 'lookup_patient': {
      const p = obj(r.patient)
      if (r.found) return { icon: 'search', lead: 'Looked up the patient:', strong: `found ${s(p.full_name)}`, rest: p.date_of_birth ? `, born ${dateWords(p.date_of_birth)}` : '' }
      return { icon: 'search', lead: 'Looked up the patient:', strong: 'no match', rest: ` for ${[s(args.full_name), dateWords(args.date_of_birth)].filter(Boolean).join(', born ')}`, miss: true }
    }
    case 'find_open_slots': {
      const slots = Array.isArray(r.slots) ? (r.slots as Obj[]) : []
      if (!slots.length) return { icon: 'search', lead: 'Searched open slots:', strong: 'none found', miss: true }
      return { icon: 'search', lead: 'Searched open slots:', strong: `${slots.length} found`, rest: `, first ${when(slots[0])}` }
    }
    case 'find_appointment': {
      if (r.found) return { icon: 'search', lead: 'Found the appointment:', strong: when(obj(r.appointment)), rest: r.appointment && obj(r.appointment).appointment_id ? ` · ${s(obj(r.appointment).appointment_id)}` : '' }
      return { icon: 'search', lead: 'Looked for an appointment:', strong: 'none found', rest: r.message ? ` (${s(r.message).replace(/\.$/, '')})` : '', miss: true }
    }
    case 'book_appointment': {
      const a = obj(r.appointment)
      if (r.booked) return { icon: 'calendar', lead: '', strong: 'Booked', rest: ` ${when(a)} · ${s(a.appointment_id)}`, did: true }
      return { icon: 'calendar', lead: 'Booking failed:', strong: s(r.error).replace(/\.$/, '') || 'not booked', miss: true }
    }
    case 'cancel_appointment': {
      const a = obj(r.appointment)
      if (r.cancelled) return { icon: 'cancel', lead: '', strong: r.already_cancelled ? 'Already cancelled' : 'Cancelled', rest: ` ${when(a)} · ${s(a.appointment_id)}`, did: !r.already_cancelled }
      return { icon: 'cancel', lead: 'Cancel failed:', strong: s(r.error).replace(/\.$/, '') || 'not cancelled', miss: true }
    }
    case 'lookup_claim': {
      const c = obj(r.claim)
      if (!r.found) return { icon: 'claim', lead: `Looked up claim ${s(args.claim_number)}:`, strong: 'not found', miss: true }
      const extra =
        c.status === 'paid'
          ? `, ${money(c.paid_amount)} on ${dateWords(c.paid_date)}`
          : c.status === 'denied' && c.denial_code
            ? `, code ${s(c.denial_code)}`
            : c.expected_date
              ? `, expected ${dateWords(c.expected_date)}`
              : ''
      return { icon: 'claim', lead: `Looked up claim ${s(c.claim_number || args.claim_number)}:`, strong: s(c.status) || 'found', rest: extra }
    }
  }
  if (r.error) return { icon: 'tool', lead: `${humanize(tool)}:`, strong: 'failed', rest: ` (${s(r.error)})`, miss: true }
  return { icon: 'tool', lead: `Used ${humanize(tool).toLowerCase()}` }
}

/** Arguments or a result as key/value rows, nested objects and lists flattened ("Slots 1 · Time"). */
export function keyValues(v: unknown, prefix = ''): [string, string][] {
  if (v == null) return []
  if (Array.isArray(v)) return v.flatMap((x, i) => keyValues(x, `${prefix}${prefix ? ' ' : ''}${i + 1}`))
  if (typeof v === 'object')
    return Object.entries(v as Obj).flatMap(([k, x]) => keyValues(x, prefix ? `${prefix} · ${humanize(k)}` : humanize(k)))
  return [[prefix || 'Value', String(v)]]
}

/** A collected value for the summary rail: dates in words, the rest as text. */
export const valueWords = (v: unknown) => (typeof v === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(v) ? dateWords(v) : Array.isArray(v) ? v.map(String).join(', ') : typeof v === 'object' && v ? keyValues(v).map(([k, x]) => `${k}: ${x}`).join(' · ') : String(v))
