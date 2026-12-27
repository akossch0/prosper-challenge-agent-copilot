import { expect, it } from 'vitest'
import type { Proposal, SeedCheck, SeedRuns } from './copilot/types'
import { firstTestCall, testCallers } from './testCalls'

const runs = (id: string, ...passed: boolean[]): SeedRuns => ({
  runs: passed.length, passed: passed.filter(Boolean).length, call_ids: passed.map((_, i) => `${id}${i}`), failed_checks: [],
  calls: passed.map((p, i) => ({ call_id: `${id}${i}`, passed: p, failed_checks: [] })),
})
const seed = (id: string, o: Partial<SeedCheck>): SeedCheck => ({ seed_id: id, name: id, target: false, before: null, after: runs(id, true), verdict: 'still_passes', ...o })
const of = (calls: string, ...seeds: SeedCheck[]) => testCallers({ gate: { calls, seeds } } as unknown as Proposal)

it('keeps the order of the check, and leaves out who was not called', () => {
  const list = of('failed', seed('aim', { target: true }), seed('nobody', { after: null }), seed('worse', { after: runs('w', true, false) }))
  expect(list.map((c) => c.id)).toEqual(['aim', 'worse'])
  expect(firstTestCall(list)).toBe('w1')
})

it('lists those on the phone and those to come, while they run', () => {
  const after = { ...runs('a', true), planned: 5, running: 2, live: ['x'] }
  const [c] = of('running', seed('a', { after, before: runs('b', false) }))
  expect(c.sides[0]).toEqual({ side: 'after', calls: [{ id: 'a0', state: 'good' }, { id: 'x', state: 'live' }], connecting: 1, waiting: 2 })
  expect(c.sides[1]).toEqual({ side: 'before', calls: [{ id: 'b0', state: 'bad' }], connecting: 0, waiting: 0 })
  expect(firstTestCall([c])).toBe('x')
  // Stopped: what was still to come never does.
  expect(of('stopped', seed('a', { after }))[0].sides[0]).toMatchObject({ connecting: 0, waiting: 0, calls: [{ id: 'a0' }] })
})

it('knows only the counts when no calls are listed', () => {
  const [c] = of('failed', seed('a', { after: { ...runs('a', true, false), calls: undefined } }))
  expect(c.sides[0].calls.map((x) => x.state)).toEqual(['unknown', 'unknown'])
})
