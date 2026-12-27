// The test calls of a proposed change, by who called.

import type { Proposal, SeedRuns } from './copilot/types'

/** `live`: on the phone, or its result is being checked. `unknown`: only how many went well is known, not which. */
export type CallState = 'good' | 'bad' | 'unknown' | 'live'
export type TestCall = { id: string; state: CallState }
/** `connecting`: they have their turn, but nothing to open yet. `waiting`: they come when a line is free. */
export type CallsOn = { side: 'after' | 'before'; calls: TestCall[]; connecting: number; waiting: number }
export type CallerCalls = { id: string; name: string; target: boolean; sides: CallsOn[] }

function callsOn(runs: SeedRuns | null, side: CallsOn['side'], going: boolean): CallsOn | null {
  if (!runs) return null
  const known = runs.passed === runs.runs ? 'good' : runs.passed === 0 ? 'bad' : 'unknown'
  const done: TestCall[] = runs.calls ? runs.calls.map((c) => ({ id: c.call_id, state: c.passed ? 'good' : 'bad' })) : runs.call_ids.map((id) => ({ id, state: known }))
  const live = going ? (runs.live ?? []) : []
  const running = going ? (runs.running ?? 0) : 0
  const on = {
    side,
    calls: [...done, ...live.map((id): TestCall => ({ id, state: 'live' }))],
    connecting: Math.max(0, running - live.length),
    waiting: going ? Math.max(0, (runs.planned ?? 0) - runs.runs - running) : 0,
  }
  return on.calls.length + on.connecting + on.waiting ? on : null
}

/** In the order of the check, which stays the same while they call: first those the change is for. */
export function testCallers(p: Proposal): CallerCalls[] {
  const going = p.gate?.calls === 'running'
  return (p.gate?.seeds ?? [])
    .map((s) => ({ id: s.seed_id, name: s.name, target: s.target, sides: [callsOn(s.after, 'after', going), callsOn(s.before, 'before', going)].filter((x) => x !== null) }))
    .filter((c) => c.sides.length)
}

/** The one to open when none is asked for: what went wrong with the change, else one that is on the phone. */
export function firstTestCall(callers: CallerCalls[]): string | undefined {
  const all = callers.flatMap((c) => c.sides)
  const after = all.filter((x) => x.side === 'after').flatMap((x) => x.calls)
  return (after.find((c) => c.state === 'bad') ?? after.find((c) => c.state === 'live') ?? after[0] ?? all.flatMap((x) => x.calls)[0])?.id
}
