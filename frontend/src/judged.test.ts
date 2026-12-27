import { describe, expect, it } from 'vitest'
import type { CallRow } from './api'
import { byLine, judgedCall, judgedRun, lineAt, lineSaying } from './judged'
import type { TraceEvent } from './types'

const events: TraceEvent[] = [
  { seq: 2, type: 'step', step: 'greeting', end: false },
  { seq: 3, type: 'turn', who: 'agent', text: 'Hello, how can I help?', step: 'greeting' },
  { seq: 4, type: 'turn', who: 'caller', text: 'I’m new here.', step: null },
  { seq: 5, type: 'transition', id: 't', global: false, fn: 'new_patient', from: 'greeting', to: 'transfer', args: {} },
  { seq: 6, type: 'step', step: 'transfer', end: true },
  { seq: 7, type: 'tool', tool: 'x', step: 'transfer', args: {}, effects: [] },
  { seq: 9, type: 'turn', who: 'agent', text: 'Please hold.', step: 'transfer' },
]

describe('the line an event shows at', () => {
  it('is its own', () => expect(lineAt(events, 4)).toBe(2))
  it('is the step a transition leads to', () => expect(lineAt(events, 5)).toBe(4))
  it('is the tool, for its result', () => expect(lineAt(events, 8)).toBe(5))
  it('is none before the first line, or without a place', () => {
    expect(lineAt(events, 1)).toBeNull()
    expect(lineAt(events, null)).toBeNull()
  })
})

it('puts what was found at its line, and the rest apart', () => {
  const { lines, loose } = byLine(events, { passed: false, problems: [{ text: 'Sent away', at: 9 }, { text: 'Nothing was booked', at: null }], remarks: [{ text: 'Short greeting', at: 3 }] })
  expect([...lines]).toEqual([[6, { problems: ['Sent away'], remarks: [] }], [1, { problems: [], remarks: ['Short greeting'] }]])
  expect(loose).toEqual({ problems: ['Nothing was booked'], remarks: [] })
})

it('finds who says something, whatever the quotes and stops', () => {
  expect(lineSaying(events, "i'm new here")).toBe(2)
  expect(lineSaying(events, 'goodbye')).toBeNull()
  expect(lineSaying(events, '…')).toBeNull()
})

describe('how a call went', () => {
  const row = (o: Partial<CallRow>) => ({ scenario_id: 'sd_x', passed: null, meta: {}, ...o }) as CallRow
  it('is what was judged, or else what its checks said', () => {
    const judged = { passed: true, problems: [], remarks: [{ text: 'Slow', at: 3 }] }
    expect(judgedCall(row({ meta: { judged } }))).toBe(judged)
    expect(judgedCall(row({ passed: false, meta: { verdict: { failed_check: 'expected to end in confirm' } } }))).toEqual({ passed: false, problems: [{ text: 'Expected to end in confirm', at: null }], remarks: [] })
    expect(judgedCall(row({}))).toBeNull()
  })
  it('is unknown while the caller has not been judged', () => {
    expect(judgedRun({ call_id: 'c', passed: null, failed_checks: [], at: null, on_draft: true, running: true, live_call_id: null })).toBeNull()
  })
})
