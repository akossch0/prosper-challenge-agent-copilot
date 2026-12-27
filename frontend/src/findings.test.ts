import { expect, test } from 'vitest'
import type { Finding, FindingsPage } from './copilot/types'
import { sectionsOf, shownCount, statusLine, stepsOf, toLookAt } from './findings'

const finding = (over: Partial<Finding> = {}): Finding => ({
  id: 'f', agent_id: 'a', group: 'suggested', closed_by: null, title: 'T', detail: '', guideline: 'Book first.', check: null, count: 6, of: 110,
  calls: [], versions: [{ number: 3, calls: 4, of: 55 }, { number: 1, calls: 2, of: 55 }], fix: null, step_ids: [], transition_ids: [],
  rule_id: null, chat_id: null, proposal_id: null, came_back: false, since_fix: null, ...over,
})
const page = (...findings: Finding[]): FindingsPage => ({ last_run: { at: '', calls: 165, versions: [1, 2, 3] }, newest_version: 3, findings })
const fix = { id: 'p', title: 'Book first', state: 'ready' as const, in_draft: false, calls: 'passed' as const, passed: 13, runs: 13, on_older_draft: false }
const old = { versions: [{ number: 2, calls: 6, of: 55 }] }
const line = (over: Partial<Finding>) => {
  const f = finding(over)
  return statusLine(f, page(f))
}

test('sections, only those that have something, and what waits for somebody', () => {
  const all = page(
    finding({ id: 'new' }), finding({ id: 'old', ...old }), finding({ id: 'back', ...old, came_back: true }),
    finding({ id: 'fixed', group: 'ready_to_review' }), finding({ id: 'gone', group: 'resolved', closed_by: 'not_found', ...old }),
  )
  expect(sectionsOf(all).map((s) => [s.id, s.folded, s.findings.map((f) => f.id)])).toEqual([
    ['review', false, ['fixed']], ['suggested', false, ['new', 'back']], ['older', true, ['old']], ['resolved', true, ['gone']],
  ])
  expect(toLookAt(all)).toBe(3)
  // A version that was only saved moves nothing: the newest one is the newest with calls. Without any, nothing is older.
  expect(sectionsOf({ ...all, newest_version: null }).map((s) => s.id)).not.toContain('older')
})

test('the count is the newest version\'s, or all of them where that has none', () => {
  expect(shownCount(finding(), 3)).toBe(4)
  expect(shownCount(finding(old), 3)).toBe(6)
})

test('status lines', () => {
  expect(line({ group: 'ready_to_review', fix }).text).toBe('Fix tested · went wrong in 4 calls on v3')
  expect(line({ group: 'ready_to_review', fix: { ...fix, calls: 'not_run' } }).text).toBe('Fix not tested yet · went wrong in 4 calls on v3')
  expect(line({ group: 'ready_to_review', fix: { ...fix, calls: 'failed' } }).text).toMatch(/^Fix failed its test calls/)
  expect(line({ group: 'ready_to_review', fix: { ...fix, on_older_draft: true } }).text).toMatch(/^Fix tested before your last edits/)
  expect(line({}).text).toBe('Also on v1 · Book first.')
  expect(line({ versions: [{ number: 3, calls: 2, of: 55 }] }).text).toBe('New on v3 · Book first.')
  expect(line({ versions: [2, 1].map((number) => ({ number, calls: 1, of: 55 })) }).text).toBe('On v1 and v2 · Book first.')
  expect(line({ came_back: true })).toEqual({ alarm: 'Came back', text: 'Also on v1 · Book first.' })
  expect(line({ chat_id: 'c' }).text).toBe('Looked into, no change proposed')
  expect(line({ chat_id: 'c', fix: { ...fix, state: 'applied' } }).text).toBe('The fix is no longer in your draft')
  expect(line({ group: 'investigating', fix: { ...fix, state: 'checking' } }).text).toBe('Test calls are running')
  expect(line({ group: 'watching', since_fix: { calls: 0, again: 0 } }).text).toBe('Waiting for new calls')
  expect(line({ group: 'watching', since_fix: { calls: 12, again: 0 } }).text).toBe('12 calls since the fix, none went wrong')
  expect(line({ group: 'resolved', closed_by: 'not_found' }).text).toBe('No longer found')
  expect(line({ group: 'resolved', closed_by: 'person' }).text).toBe('You marked it done')
})

test('how far it has come', () => {
  const steps = (over: Partial<Finding>) => stepsOf(finding(over), page()).map((s) => `${s.state}: ${s.text}`)
  const guideline = { versions: [{ number: 3, calls: 13, of: 17 }] }
  expect(steps({ ...guideline, group: 'ready_to_review', fix })).toEqual([
    'done: In 13 of the 17 calls it applies to, on v3', 'done: Change proposed', 'done: 13 of 13 test calls went well',
    'open: Reviewed and applied', 'open: New calls without it',
  ])
  const applied = { ...fix, state: 'applied' as const, in_draft: true }
  expect(steps({ group: 'watching', fix: applied, since_fix: { calls: 3, again: 0 } }).slice(3)).toEqual(['done: Reviewed and applied', 'open: 3 calls since the fix, none went wrong'])
  expect(steps({ came_back: true, fix: applied, since_fix: { calls: 3, again: 1 } }).at(-1)).toBe('bad: 1 of 3 calls since the fix went wrong')
  expect(steps({ fix: { ...applied, in_draft: false } }).slice(3)).toEqual(['open: Reviewed and applied', 'open: New calls without it'])
  // Nobody has touched it: only where it was found.
  expect(steps({})).toEqual(['done: In 4 of the 55 calls it applies to, on v3'])
  expect(steps({ versions: [{ number: 3, calls: 1, of: null }] })).toEqual(['done: In 1 call on v3'])
  expect(steps({ chat_id: 'c' })).toHaveLength(5)
})
