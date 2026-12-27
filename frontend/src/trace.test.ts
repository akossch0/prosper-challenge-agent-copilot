import { describe, expect, it } from 'vitest'
import mock from '../../data/synthetic-calls/clinic_scheduler/clinic_scheduler-001.json'
import type { ProsperMessage, StoredEvent } from './api'
import { applyAll, applyMessage, emptyTrace, traceFromStored } from './trace'

const at = '2026-12-15T12:00:00.000Z'
const m = (seq: number, type: string, data: Record<string, unknown> = {}): ProsperMessage => ({ type: `prosper.${type}`, call_id: 'c1', seq, at, step: 'a', ...data })

const live = [
  m(1, 'call_started', { version: 3, inputs: { x: 1 } }),
  m(2, 'step_entered', { end: false }),
  m(3, 'turn', { role: 'agent', text: 'Hi', turn_seq: 1 }),
  m(4, 'tool_call', { tool: 'book_appointment', args: { day: 'Thu' } }),
  m(5, 'tool_result', { tool: 'book_appointment', result: { booked: true } }),
  m(6, 'side_effect', { tool: 'book_appointment', kind: 'appointment_booked', appointment_id: 'appt-1' }),
  m(7, 'transition', { from: 'a', to: 'b', function: 'go', fields: { name: 'Dana' }, global: false, transition_id: 't1' }),
  m(8, 'step_entered', { step: 'b', end: true }),
  m(9, 'call_ended', { outcome: 'completed', end_step: 'b', duration_s: 4, collected: { name: 'Dana' }, path: ['a', 'b'] }),
]

describe('applyMessage', () => {
  const t = applyAll(emptyTrace(), live)

  it('builds the call from live messages', () => {
    expect(t).toMatchObject({ callId: 'c1', version: 3, active: 'b', path: ['a', 'b'], collected: { name: 'Dana' }, refused: null, seq: 9 })
    expect(t.ended).toMatchObject({ outcome: 'completed', end_step: 'b', duration_s: 4 })
    expect(t.events.map((e) => e.type)).toEqual(['step', 'turn', 'tool', 'transition', 'step'])
  })

  it('pairs a result and its side effects with the call of that tool', () => {
    expect(t.events[2]).toEqual({ seq: 4, type: 'tool', tool: 'book_appointment', step: 'a', args: { day: 'Thu' }, result: { booked: true }, effects: [{ kind: 'appointment_booked', appointment_id: 'appt-1' }] })
  })

  it('ignores repeats and leaves the old trace alone', () => {
    expect(applyMessage(t, live[2])).toBe(t)
    const start = emptyTrace()
    applyMessage(start, live[1])
    expect(start.events).toEqual([])
  })

  it('tells a refused start from an error during the call', () => {
    const refused = applyMessage(emptyTrace(), { type: 'prosper.error', code: 'invalid_agent', message: 'No.' } as unknown as ProsperMessage)
    expect(refused.refused).toMatchObject({ code: 'invalid_agent', message: 'No.' })
    const failed = applyMessage(t, m(10, 'error', { code: 'llm', message: 'x', fatal: false }))
    expect(failed.events.at(-1)).toEqual({ seq: 10, type: 'error', code: 'llm', message: 'x', fatal: false })
  })

  it('reads the stored events of a call into the same trace', () => {
    const stored: StoredEvent[] = live.map(({ type, call_id: _c, seq, at, step, ...data }) => ({ seq: seq as number, type: type.replace('prosper.', ''), step: step as string, data, at: at as string }))
    const { callId: _a, ...fromLive } = t
    const { callId: _b, ...fromDb } = traceFromStored(stored)
    expect(fromDb).toEqual(fromLive)
  })
})

it('reads a mock production call', () => {
  const t = traceFromStored((mock as unknown as { events: StoredEvent[] }).events)
  expect(t.ended?.outcome).toBeTruthy()
  expect(t.path[0]).toBe('greeting')
})
