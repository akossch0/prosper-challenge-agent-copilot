import { expect, test } from 'vitest'
import { actionResult, actionTitle, blocks, doing, headline, kinds, subagentRows } from './activity'
import type { Item, Subagent, ToolItem } from './types'

let n = 0
const at = (s: number) => new Date(Date.UTC(2026, 11, 22, 16, 0, s)).toISOString()
const tool = (name: string, input: object, more: Partial<Omit<ToolItem, 'refs'>> & { refs?: object; s?: number } = {}): ToolItem => {
  const { refs, s = 0, ...rest } = more
  return { id: `i${++n}`, chat_id: 'c', run_id: 'r', order: n, at: at(s), type: 'tool', tool: name, title: name, status: 'ok', summary: null, input, output: null, refs: { call_ids: [], step_ids: [], transition_ids: [], rule_ids: [], proposal_id: null, ...refs }, ...rest }
}
const call = (no: string) => tool('read_call', { call_id: no }, { refs: { call_ids: [`clinic_scheduler-${no}`] }, summary: '13 lines, ended in transfer' })
const step = (name: string) => tool('read_step', { step: name }, { refs: { step_ids: [`step_${name}`] }, summary: '1 way out' })
const tried = tool('simulate', { ops: [{}], saved_callers: ['a', 'b', 'c'] }, { summary: '3 of 3 calls went well', refs: { call_ids: ['x', 'y', 'z'] } })

test('a skill, a rehearsal and a step read in plain words', () => {
  expect(actionTitle(tool('read_skill', { name: 'fix-from-calls' }))).toBe('Used the skill: Fix from calls')
  expect(actionTitle(tried)).toBe('Tried the fix with 3 callers')
  expect(actionTitle(tool('simulate', { new_callers: [{}], runs: 2 }))).toBe('Tried the draft with 1 caller')
  // A chat that doesn't say who called.
  expect(actionTitle(tool('simulate', { ops: [] }, { summary: '2 of 3 calls went well' }))).toBe('Tried the fix in 3 calls')
  expect(actionTitle(step('release_old_time'))).toBe('Read the step Release old time')
  expect(actionTitle({ ...call('111'), status: 'running' })).toBe('Reading call 111')
})

test('nothing is said twice', () => {
  const say = (i: ToolItem) => actionResult(i, actionTitle(i))
  expect(say(tool('read_finding', { finding_id: 'f' }, { summary: 'Nobody loses the appointment they have.' }))).toBeNull()
  expect(say(tool('save_caller', { caller: { name: 'Keeps the original' } }, { summary: 'Keeps the original' }))).toBeNull()
  expect(say(call('111'))).toBe('13 lines, ended in transfer')
  expect(say(tried)).toBe('3 went well')
  expect(say(tool('simulate', { ops: [] }, { summary: '1 of 3 calls went well' }))).toBe('1 of 3 went well')
  expect(say(tool('propose_change', { title: 'A' }, { status: 'failed', summary: 'pick_slot is gone' }))).toBe('Pick slot is gone')
})

test('the actions of the demo: what it looked into in one line, the rest by kind', () => {
  const all = [tool('read_skill', { name: 'fix-from-calls' }), call('111'), call('113'), call('111'), tool('search_calls', {}), step('confirm'), tool('search_calls', { x: 1 }), step('pick_new_time'), tried]
  expect(headline(all)).toBe('Looked into 2 calls and 2 steps')
  expect(kinds(all).map((k) => [k.items.length > 1 ? k.title : actionTitle(k.items[0]), k.result])).toEqual([
    ['Used the skill: Fix from calls', null],
    ['Read 2 calls', null],
    ['Searched the calls twice', null],
    ['Read 2 steps', null],
    ['Tried the fix with 3 callers', '3 went well'],
  ])
  expect(headline([tool('search_calls', {}), tool('search_calls', {})])).toBe('Searched the calls')
  expect(headline([tool('read_notes', {}), tool('build_agent', { ops: [1] })])).toBe("Read the clinic's notes")
  expect(headline([tool('build_agent', { ops: [1] }), tried])).toBe('Tried a fix')
})

test('messages split the actions, an action a card stands for goes, and what others do has its own line', () => {
  const text = (s: number): Item => ({ id: `t${s}`, chat_id: 'c', run_id: 'r', order: s, at: at(s), type: 'text', text: 'So', status: 'done' })
  const propose = tool('propose', { title: 'A' }, { refs: { proposal_id: 'p' } })
  const asks = tool('ask_subagents', {}, { subagents: [sub('a')] })
  const got = blocks([text(0), call('111'), tried, propose, call('113'), asks, call('114'), text(140)], (i) => i === propose)
  expect(got.map((b) => (b.type === 'actions' ? b.items.length : b.type === 'item' ? b.item.id : 'subagents'))).toEqual(['t0', 3, 'subagents', 1, 't140'])
})

const sub = (id: string, o: Partial<Subagent> = {}): Subagent => ({ id, title: id, call_id: `c-${id}`, number: 1, status: 'done', started_at: null, ended_at: null, asked: '?', label: 'Moved', found: 'So.', quote: null, counts: false, ...o })

test('subagents: each in its place while they work, then those that count first and the rest together', () => {
  const all = [sub('a'), sub('b', { counts: true, label: 'Lost' }), sub('c', { status: 'failed', label: null, counts: null }), sub('d'), sub('e', { label: 'Hung up' })]
  const said = (running: boolean, xs = all) => subagentRows(xs, running).map((r) => ('one' in r ? r.one.id : `${r.title}: ${r.label}`))
  expect(said(true)).toEqual(['a', 'b', 'c', 'd', 'e'])
  expect(said(false)).toEqual(['b', 'c', '2 other callers: Moved', 'e'])
  expect(said(false, [sub('a'), sub('d')])).toEqual(['2 callers: Moved'])
  // Nothing was counted, or it isn't about calls: every answer is its own.
  expect(said(false, [sub('a', { counts: null }), sub('d', { counts: null })])).toEqual(['a', 'd'])
  expect(said(false, [sub('a', { call_id: null }), sub('d', { call_id: null })])).toEqual(['a', 'd'])
})

test('proposing and versions in words', () => {
  const said = (name: string, input: object, status: ToolItem['status'] = 'running') => actionTitle(tool(name, input, { status }))
  expect(said('propose', { title: 'Move first' })).toBe('Writing the change: Move first')
  expect(said('propose_restore', { version: 2 })).toBe('Preparing to go back to v2')
  expect([said('read_versions', {}, 'ok'), said('read_versions', { number: 3 }, 'ok')]).toEqual(['Read the versions', 'Read v3'])
})

test('what it is at: one go of the model is one thing, and what failed is not what it looked into', () => {
  const now = (i: ToolItem, s: number): ToolItem => ({ ...i, at: at(s) })
  const skill = tool('read_skill', { name: 'write-rules' })
  expect(doing([now(skill, 1)])).toBe('Getting started')
  expect(doing([now(call('111'), 1), now(call('113'), 5), now(call('121'), 5), now(step('confirm'), 5), now(skill, 5)])).toBe('Reading 2 calls and 1 step')
  expect(doing([now(call('111'), 1), now(tool('try_change', {}), 5)])).toBe('Checking an edit on the graph')
  expect(headline([tool('read_notes', {}, { status: 'failed' }), call('111'), call('113')])).toBe('Looked into 2 calls')
  expect(headline([tool('read_notes', {}, { status: 'failed' })])).toBe("Read the clinic's notes")
})
