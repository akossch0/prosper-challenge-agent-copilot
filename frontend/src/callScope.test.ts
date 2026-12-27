import { describe, expect, it } from 'vitest'
import type { CallRow } from './api'
import { callsOfCaller, fromQuery, listOf, scopeOf, testLines, toQuery, type CallsAt } from './callScope'
import type { Proposal } from './copilot/types'
import { fromHash, toHash } from './nav'
import { testCallers } from './testCalls'

const call = (id: string, source: string, day: number): CallRow => ({ id, source, agent_id: 'a', started_at: `2026-12-0${day}T10:00:00Z` }) as CallRow
const runs = (...ids: string[]) => ({ runs: ids.length, passed: ids.length, call_ids: ids, failed_checks: [], calls: ids.map((call_id) => ({ call_id, passed: true })) })
const change = { id: 'p1', title: 'Fix', updated_at: '2026-12-01T10:00:00Z', gate: { calls: 'passed', seeds: [{ seed_id: 's', name: 'S', before: runs('t1'), after: runs('t2', 't3') }] } } as unknown as Proposal
const calls = [call('r1', 'mock_production', 1), call('t1', 'simulated', 2), call('t2', 'simulated', 3), call('t3', 'simulated', 5), call('mine', 'test', 4), call('alone', 'simulated', 6)]

describe('the address', () => {
  it.each<CallsAt>([
    {},
    { scope: { kind: 'test' }, q: 'two words & more' },
    { scope: { kind: 'finding', id: 'f1' } },
    { scope: { kind: 'finding', id: 'f1', all: true } },
    { scope: { kind: 'version', n: 3 } },
    { scope: { kind: 'change', id: 'p1' }, callId: 't2' },
    { scope: { kind: 'set', ids: ['clinic_scheduler-018', 'x_1'], label: 'Lost, or kept?' } },
  ])('goes there and back: %j', (at) => {
    const { callId, ...rest } = at
    expect(fromQuery(toQuery(at))).toEqual(rest)
    expect(fromHash(toHash({ page: 'editor', id: 'a', tab: 'calls', ...at }))).toEqual({ page: 'editor', id: 'a', tab: 'calls', ...rest, callId })
  })
  it('reads a link that names only the call', () => expect(fromHash('#/agents/a/calls/c-1')).toEqual({ page: 'editor', id: 'a', tab: 'calls', callId: 'c-1' }))
})

it('a call named by itself lies in its list, or in the change it was made for', () => {
  expect(scopeOf({ callId: 'r1' }, calls, [change])).toEqual({ kind: 'real' })
  expect(scopeOf({ callId: 'mine' }, calls, [change])).toEqual({ kind: 'test' })
  expect(scopeOf({ callId: 't2' }, calls, [change])).toEqual({ kind: 'change', id: 'p1' })
  expect(scopeOf({}, calls, [])).toEqual({ kind: 'real' })
  // With test calls only, those are what there is to see.
  expect(scopeOf({}, calls.slice(1), [])).toEqual({ kind: 'test' })
})

it('every group has one list above it', () => {
  expect(listOf({ kind: 'finding', id: 'f' }, calls)).toBe('real')
  expect(listOf({ kind: 'change', id: 'p1' }, calls)).toBe('test')
  expect(listOf({ kind: 'set', ids: ['r1'], label: '' }, calls)).toBe('real')
  expect(listOf({ kind: 'set', ids: ['mine'], label: '' }, calls)).toBe('test')
})

it('the calls of a change are one line, at its newest call', () => {
  expect(testLines(calls, [change]).map((x) => (x.kind === 'change' ? x.change.id : x.call.id))).toEqual(['alone', 'p1', 'mine'])
})

it('a caller is read from before the change to after it', () => {
  expect(callsOfCaller(testCallers(change)[0]).map((c) => `${c.side} ${c.n}/${c.of} ${c.id}`)).toEqual(['before 1/1 t1', 'after 1/2 t2', 'after 2/2 t3'])
})

it('a change whose callers are on the phone comes first', () => {
  const running = { ...change, gate: { ...change.gate, calls: 'running' } } as Proposal
  expect(testLines(calls, [running])[0].kind).toBe('change')
})
