// What a test caller is about, in words: for the card that comes up over one.

import type { DataRecord, Seed } from './api'
import { humanize } from './logic'

export type Caller = Pick<Seed, 'name' | 'caller' | 'goal' | 'facts' | 'expect' | 'record_id'>

/** A caller's words can point at the record the call is about. */
export const filled = (text: string, record: DataRecord | undefined) =>
  text.replace(/\{\{record\.(fields|facts)\.(\w+)\}\}/g, (_, from: 'fields' | 'facts', key: string) => String(record?.[from]?.[key] ?? humanize(key).toLowerCase()))

const upper = (s: string) => s.slice(0, 1).toUpperCase() + s.slice(1)
const times = (n: number) => (n === 1 ? 'One appointment is' : `${n} appointments are`)

/** What has to come out of the call for it to count as a good one, a line each. Steps it can't name are left out. */
export function goodWhen({ expect }: Pick<Caller, 'expect'>, steps: { id: string; name: string }[]): string[] {
  const { appointment_booked: booked, appointment_cancelled: cancelled } = expect.side_effects ?? {}
  const changes = booked === 0 && cancelled === 0
    ? ['Nothing is booked or cancelled']
    : [[booked, 'booked'], [cancelled, 'cancelled']].flatMap(([n, what]) => (n === undefined ? [] : n === 0 ? [`Nothing is ${what}`] : [`${times(Number(n))} ${what}`]))
  const ends = (expect.end_steps ?? []).flatMap((x) => steps.find((s) => s.id === x || s.name === x)?.name ?? []).map(humanize)
  return [
    // What happens comes before what doesn't.
    ...changes.sort((a, b) => Number(a.startsWith('Nothing')) - Number(b.startsWith('Nothing'))),
    ...Object.entries(expect.collected ?? {}).map(([k, v]) => `${upper(humanize(k))} is noted${v === '*' ? '' : `: ${v}`}`),
    ...(ends.length ? [`It ends in ${ends.join(' or ')}`] : []),
    ...(expect.never_said ?? []).map((x) => `The agent never says "${x}"`),
  ]
}
