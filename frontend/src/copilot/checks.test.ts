import { expect, test } from 'vitest'
import { accepted, appliedRows, canTest, cardState, fixRequest, goesWrong, knownThen, planOf, priceOf, timeLeft } from './checks'
import type { ChangeRecord, CheckRow, Gate, Proposal } from './types'

const est = { calls: 16, callers: 7, targets: 3, seconds: 165, cost_usd: 0.6 }
const gate = (o: Partial<Gate>) => ({ graph: 'passed', calls: 'passed', calls_on_older_draft: false, ...o }) as Gate
const row = (state: CheckRow['state'], text = state as string): CheckRow => ({ id: text, state, text, value: null, detail: null, ask: [], calls: state === 'ok' ? [{ call_id: `${text}-1`, side: 'after', passed: true, at: null }] : [] })
const change = (o: Partial<Omit<Proposal, 'gate'>> & { gate?: Partial<Gate> }) => ({ title: 'T', state: 'ready', clashes: [], checks: [], estimate: est, ...o, gate: gate(o.gate ?? {}) }) as unknown as Proposal

test('test calls are offered while they can show something new', () => {
  const of = (g: Partial<Gate>, checks: CheckRow[] = []) => canTest(change({ gate: g, checks }))
  expect([of({ calls: 'not_run' }), of({ calls: 'stopped' }), of({ calls: 'error' })]).toEqual([true, true, true])
  expect([of({}), of({ calls: 'failed' }, [row('problem')])]).toEqual([false, false])
  expect(of({ calls_on_older_draft: true }, [row('problem')])).toBe(true)
  // It has to be fixed first.
  expect(of({ calls: 'not_run', graph: 'failed' }, [row('problem')])).toBe(false)
  expect(canTest(change({ estimate: null, gate: { calls: 'not_run' } }))).toBe(false)
})

test('asking for a fix names what is wrong', () => {
  expect(fixRequest(change({ checks: [row('risk'), row('ok')] }))).toBeNull()
  expect(fixRequest(change({ checks: [row('problem', 'Sent to the wrong step.')] }))).toBe('Fix this problem: Sent to the wrong step.')
  expect(fixRequest(change({ state: 'applied', checks: [row('problem', 'A')] }))).toBe('Fix this problem: A. "T" was applied with it.')
  expect(fixRequest(change({ checks: [row('problem', 'A'), row('problem', 'B')] }))).toBe('Fix these problems:\n- A\n- B')
  // Words too short to act on come with what to ask for.
  expect(fixRequest(change({ checks: [{ ...row('problem', "Doesn't fix it yet"), ask: ['A', 'B'] }] }))).toBe('Fix these problems:\n- A\n- B')
  const today = { ...row('problem', 'The agent breaks it today'), id: 'today:r1' }
  expect([goesWrong(change({ checks: [today] })), goesWrong(change({ checks: [today, row('problem')] }))]).toEqual([false, true])
})

test('once applied: how its calls went and what was known to be wrong', () => {
  const rows = (o: Parameters<typeof change>[0]) => appliedRows(change(o)).map((r) => r.text)
  const checks = [row('risk'), row('ok', 'aim'), row('ok', 'others'), row('holds'), row('old')]
  expect(rows({ checks })).toEqual(['aim', 'others'])
  expect(rows({ checks: [row('problem'), ...checks, { ...row('risk', 'older') }] })).toEqual(['problem', 'aim', 'others', 'older'])
  expect(rows({ checks: [row('untested'), row('holds'), row('risk')] })).toEqual(['untested'])
})

test('a version says what was known, also when the change itself is gone', () => {
  const says = (o: Partial<ChangeRecord>, p: Proposal | null = null) => knownThen({ calls: 'passed', reasons: [], calls_on_older_draft: false, ...o } as ChangeRecord, p).map((r) => `${r.state}: ${r.text}`)
  expect(says({})).toEqual(['ok: Tested with calls, no problem found'])
  expect(says({ calls: 'not_run' })).toEqual(['untested: Not tested with calls'])
  expect(says({ calls_on_older_draft: true })).toEqual(['ok: Tested with calls, no problem found', 'risk: The agent was edited after these calls'])
  expect(says({ calls: 'stopped' })).toEqual(['risk: The test calls were stopped before they were done'])
  expect(says({ calls: 'failed', runs: 4, passed: 2 })).toEqual(['problem: 2 test calls went wrong'])
  const failed: Partial<ChangeRecord> = { calls: 'failed', reasons: [{ from: 'calls', text: 'raw' }] }
  expect(says(failed)).toEqual(['problem: raw'])
  expect(says(failed, change({ state: 'applied', checks: [row('problem', 'A'), row('problem', 'B'), row('risk')] }))).toEqual(['problem: A', 'problem: B'])
})

test('a clash is what an open card is about, and nothing else', () => {
  const clashes = [{}] as Proposal['clashes']
  expect(cardState(change({ clashes }))).toBe('clash')
  expect(cardState(change({ clashes, state: 'applied' }))).toBe('applied')
})

test('the time left in words', () => {
  expect([null, 20, 60, 100, 190].map(timeLeft)).toEqual([null, 'Under 1 min left', 'About 1 min left', 'About 2 min left', 'About 3 min left'])
})

test('applying names everything that was skipped or failed, and nothing else', () => {
  const of = (o: Partial<Gate>) => accepted(gate(o), est)
  expect(of({})).toEqual([])
  expect(of({ calls: 'not_run' })).toEqual(['calls_not_run'])
  expect(accepted(gate({ calls: 'not_run' }), null)).toEqual([]) // nothing to call
  expect(of({ graph: 'failed', calls: 'failed', calls_on_older_draft: true })).toEqual(['graph_failed', 'calls_failed', 'calls_on_older_draft'])
  expect(of({ calls: 'running' })).toEqual(['calls_stopped'])
})

test('cost and plan in words', () => {
  expect(priceOf(est)).toBe(' ~$0.60')
  expect(priceOf({ ...est, cost_usd: null })).toBe('')
  expect(planOf(est)).toBe('16 calls by 7 simulated callers, about 3 min. 3 of them have to do with this change, the other 4 check that nothing else broke.')
  expect(planOf({ ...est, calls: 3, callers: 2, targets: 1, seconds: 20 })).toBe('3 calls by 2 simulated callers, under a minute. 1 of them has to do with this change, the other checks that nothing else broke.')
  expect(planOf({ ...est, calls: 5, callers: 1, targets: 1, seconds: 55 })).toBe('5 calls by 1 simulated caller, about 1 min. The caller has to do with this change.')
})
