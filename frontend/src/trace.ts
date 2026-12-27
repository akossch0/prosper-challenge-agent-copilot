// Turn `prosper.*` messages (live over RTVI or from a text call response) and stored call events
// (GET /api/calls/{id}) into one trace the UI renders.

import type { ProsperMessage, StoredEvent } from './api'
import type { CallEnd, ServerProblem, TraceEvent } from './types'

export type Refusal = { code: string; message: string; problems?: ServerProblem[]; missing?: string[] }

export type Trace = {
  callId: string | null
  version: number | null
  inputs: Record<string, unknown>
  events: TraceEvent[]
  /** The step the call is in. */
  active: string | null
  /** Steps entered, in order. */
  path: string[]
  /** Every field collected by transitions so far. */
  collected: Record<string, unknown>
  ended: CallEnd | null
  /** A start the backend refused (no call row). */
  refused: Refusal | null
  /** The last `seq` applied: anything at or below it is a repeat. */
  seq: number
}

export const emptyTrace = (): Trace => ({ callId: null, version: null, inputs: {}, events: [], active: null, path: [], collected: {}, ended: null, refused: null, seq: 0 })

const obj = (x: unknown): Record<string, unknown> => (x && typeof x === 'object' && !Array.isArray(x) ? (x as Record<string, unknown>) : {})
const str = (x: unknown): string | null => (typeof x === 'string' ? x : null)

/** A stored event as the live message it was (`type` gets its `prosper.` prefix back, `data` is spread). */
export const fromStored = (e: StoredEvent): ProsperMessage => ({ ...e.data, type: `prosper.${e.type}`, call_id: null, seq: e.seq, at: e.at, step: e.step })

/** Apply one message. Returns a new trace (the old one is left alone, for React). */
export function applyMessage(t: Trace, m: ProsperMessage): Trace {
  if (typeof m.seq === 'number' && m.seq <= t.seq) return t
  const next: Trace = { ...t, events: t.events, seq: typeof m.seq === 'number' ? m.seq : t.seq }
  const push = (e: TraceEvent) => (next.events = [...next.events, typeof m.seq === 'number' ? { ...e, seq: m.seq } : e])
  const kind = m.type.replace(/^prosper\./, '')
  switch (kind) {
    case 'call_started':
      next.callId = str(m.call_id) ?? t.callId
      next.version = typeof m.version === 'number' ? m.version : t.version
      next.inputs = obj(m.inputs)
      break
    case 'step_entered': {
      const step = str(m.step)
      if (!step) break
      push({ type: 'step', step, end: !!m.end })
      next.active = step
      next.path = [...t.path, step]
      break
    }
    case 'turn': {
      const text = str(m.text)
      if (!text) break
      push({ type: 'turn', who: m.role === 'agent' ? 'agent' : 'caller', text, step: str(m.step) })
      break
    }
    case 'transition': {
      const fields = obj(m.fields)
      push({ type: 'transition', id: str(m.transition_id), global: !!m.global, fn: str(m.function) ?? '', from: str(m.from) ?? str(m.step) ?? '', to: str(m.to) ?? '', args: fields })
      next.collected = { ...t.collected, ...fields }
      break
    }
    case 'tool_call':
      push({ type: 'tool', tool: str(m.tool) ?? '', step: str(m.step), args: obj(m.args), effects: [] })
      break
    case 'tool_result':
    case 'side_effect': {
      // Pair with the latest call of the same tool (results and side effects come right after their call).
      const i = findLastIndex(next.events, (e) => e.type === 'tool' && e.tool === m.tool)
      if (i < 0) break
      const ev = next.events[i] as Extract<TraceEvent, { type: 'tool' }>
      const { type: _t, call_id: _c, seq: _s, at: _a, step: _st, tool: _tool, ...rest } = m
      const updated = kind === 'tool_result' ? { ...ev, result: m.result } : { ...ev, effects: [...ev.effects, rest] }
      next.events = [...next.events.slice(0, i), updated, ...next.events.slice(i + 1)]
      break
    }
    case 'call_ended':
      next.ended = {
        outcome: str(m.outcome) ?? 'completed',
        end_step: str(m.end_step),
        duration_s: typeof m.duration_s === 'number' ? m.duration_s : null,
        collected: obj(m.collected),
        path: Array.isArray(m.path) ? (m.path as string[]) : t.path,
        reason: str(m.reason),
      }
      next.collected = { ...t.collected, ...obj(m.collected) }
      if (Array.isArray(m.path) && m.path.length >= t.path.length) next.path = m.path as string[]
      break
    case 'error':
      if (m.call_id == null && m.seq == null)
        next.refused = { code: str(m.code) ?? 'error', message: str(m.message) ?? 'The call was refused.', problems: m.problems as ServerProblem[] | undefined, missing: m.missing as string[] | undefined }
      else push({ type: 'error', code: str(m.code) ?? 'error', message: str(m.message) ?? '', fatal: m.fatal !== false })
      break
  }
  return next
}

export const applyAll = (t: Trace, ms: ProsperMessage[]) => ms.reduce(applyMessage, t)

/** A saved call's trace from its stored events. */
export const traceFromStored = (events: StoredEvent[]) => applyAll(emptyTrace(), events.map(fromStored))

function findLastIndex<T>(a: T[], f: (x: T) => boolean) {
  for (let i = a.length - 1; i >= 0; i--) if (f(a[i])) return i
  return -1
}

/** The arrows a call took, by the step they leave. */
export const takenEdges = (t: Trace) => t.events.flatMap((e) => (e.type === 'transition' && !e.global && e.id ? [{ source: e.from, id: e.id }] : []))
