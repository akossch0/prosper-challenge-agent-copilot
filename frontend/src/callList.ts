// A stored call in a list: what it was about in a few words, who it was with, when, and finding it among many.
// Everything comes from the row the list already has (GET /api/agents/{id}/calls).

import type { CallRow, Seed } from './api'
import { humanize } from './logic'
import { outcomeLine, sourceLabel } from './store/selectors'
import { valueWords } from './toolSentence'

const words = (v: unknown) => (typeof v === 'string' && v.trim() ? v.trim() : null)

/** What happened, first: "Moved an appointment", "Sent to the front desk", "Hung up at Verify identity". */
export function callTitle(c: CallRow): string {
  const got = c.collected ?? {}
  const at = c.end_step ? humanize(c.end_step) : 'the first step'
  const stopped = c.outcome === 'hung_up' ? 'hung up' : c.outcome === 'error' ? 'failed' : c.outcome === 'max_turns' ? 'ran out of turns' : null
  // What the tools changed is the surest sign of what a call did.
  const kinds = (c.meta?.side_effects ?? []).map((e) => e.kind)
  const booked = kinds.filter((k) => k === 'appointment_booked').length
  const cancelled = kinds.includes('appointment_cancelled')
  const did = booked && cancelled ? 'Moved an appointment' : booked > 1 ? `Booked ${booked} appointments` : booked ? 'Booked an appointment' : cancelled ? 'Cancelled an appointment' : null
  if (did) return stopped ? `${did}, then ${stopped}` : did
  if (stopped) return `${humanize(stopped)} at ${at}`
  if (c.outcome !== 'completed') return 'Not finished'
  // Then what the call found out or agreed, for agents that change nothing themselves.
  const status = words(got.status)
  if (status && (got.claim_number_on_file || c.inputs?.claim_number)) return `Claim ${status.toLowerCase()}`
  if (words(got.new_slot)) return 'Agreed on a new time'
  if (words(got.join_waitlist)) return /^(y|true)/i.test(String(got.join_waitlist)) ? 'Joined the waitlist' : 'Declined the waitlist'
  if (words(got.outcome)) return `Appointment ${String(got.outcome).toLowerCase()}`
  if (/transfer/i.test(c.end_step ?? '')) return 'Sent to the front desk'
  return `Ended at ${at}`
}

/** The person the call was with or about, when the row knows. */
export const callWho = (c: CallRow): string | null =>
  words(c.collected?.full_name) ?? words(c.collected?.patient_name) ?? words(c.inputs?.patient_name) ?? words(c.inputs?.full_name)

/** Everything a search looks through: the id, who, what happened, how it ended and every collected value. */
function haystack(c: CallRow, seeds: Seed[] | undefined): string {
  const values = [...Object.values(c.collected ?? {}), ...Object.values(c.inputs ?? {})].filter((v) => v != null && v !== '')
  return [c.id, callWho(c), callTitle(c), outcomeLine(c.outcome, c.end_step), sourceLabel(c, seeds), ...values.flatMap((v) => [String(v), valueWords(v)])].join('\n').toLowerCase()
}

/** Whether every word of a search appears somewhere in a text. */
export const matches = (text: string, q: string) => q.toLowerCase().split(/\s+/).filter(Boolean).every((term) => text.toLowerCase().includes(term))

/** The calls a search leaves, in their order. */
export const searchCalls = (calls: CallRow[], q: string, seeds?: Seed[]): CallRow[] => (q.trim() ? calls.filter((c) => matches(haystack(c, seeds), q)) : calls)

/** When a call was: the time today, else its day too. */
export function callWhen(t: number): string {
  const [then, now] = [new Date(t), new Date()]
  const time = then.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
  return then.toDateString() === now.toDateString() ? time : `${then.toLocaleDateString('en', { month: 'short', day: 'numeric' })}, ${time}`
}
