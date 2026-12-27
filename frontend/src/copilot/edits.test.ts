import { expect, test } from 'vitest'
import { agentRows, cardParts, fieldView, firstRows } from './edits'
import type { AgentEdit, GuidelineEdit } from './types'

const step = (id: string, change: AgentEdit['change']): AgentEdit => ({ kind: 'step', change, id, name: id, renamed_from: null, fields: [] })
const gone = { id: 's1', name: 'register', removed: true }
const arrow: AgentEdit = { kind: 'transition', change: 'changed', id: 't1', name: 'new_patient', renamed_from: null, fields: [], from: { id: 's0', name: 'verify' }, to: { id: 's2', name: 'transfer' }, was_to: gone }

test('a removed step that a transition names is said once', () => {
  const ids = (agent: AgentEdit[]) => agentRows({ agent, guidelines: [] }).map((e) => e.id)
  expect(ids([arrow, step('s1', 'removed'), step('s3', 'removed')])).toEqual(['t1', 's3'])
  expect(ids([{ ...arrow, was_to: { ...gone, removed: false } }, step('s1', 'changed')])).toEqual(['t1', 's1'])
})

test('routes come first, then the steps, and what goes last', () => {
  const voice: AgentEdit = { kind: 'setting', change: 'changed', id: 'voice', label: 'Voice', before: 'a', after: 'b' }
  const agent = [step('gone', 'removed'), voice, step('s1', 'changed'), arrow, step('new', 'added'), step('s2', 'changed'), { ...arrow, id: 't2' }]
  expect(agentRows({ agent, guidelines: [] }).map((e) => e.id)).toEqual(['t1', 't2', 'new', 's1', 's2', 'voice', 'gone'])
})

test('the start of a long list has what is removed in it, and never hides just one row', () => {
  const lines = Array.from({ length: 9 }, (_, i): GuidelineEdit => ({ id: `g${i}`, number: i + 1, change: i === 8 ? 'removed' : 'added', before: null, after: null, checks: [] }))
  const { first, more } = firstRows(lines)
  expect([first.map((g) => g.number), more]).toEqual([[1, 2, 3, 4, 9], 4])
  expect(firstRows(lines.slice(0, 6))).toEqual({ first: lines.slice(0, 6), more: 0 })
})

test('a field says what came and went', () => {
  const f = (field: string, before: unknown, after: unknown) => fieldView({ field, label: '', before, after })
  expect(f('tools', ['find_slots', 'book_slot'], ['book_slot', 'send_text'])).toEqual({ as: 'items', items: [{ name: 'Find slots', change: 'removed' }, { name: 'Send text', change: 'added' }] })
  expect(f('properties', { day: { type: 'string' }, time: { type: 'string' } }, { day: { type: 'string', description: 'x' }, time: { type: 'string' } })).toEqual({ as: 'items', items: [{ name: 'Day', change: 'changed' }] })
  expect(f('pre_actions', [], [{ type: 'tts_say', text: 'One moment.' }])).toEqual({ as: 'items', items: [{ name: 'One moment.', change: 'added' }] })
  expect(f('end', false, true)).toEqual({ as: 'values', before: 'No', after: 'Yes' })
  expect(f('role_message', null, 'Be kind.')).toEqual({ as: 'text', before: '', after: 'Be kind.' })
})

test('the card says what is in words, and counts what the graph shows', () => {
  const setting = (id: string, before: string | null): AgentEdit => ({ kind: 'setting', change: 'changed', id, label: id, before, after: 'b' })
  const told = { ...step('s1', 'changed'), fields: [{ field: 'task_messages', label: 'Instructions', before: 'a', after: 'b' }] } as AgentEdit
  const parts = (...agent: AgentEdit[]) => cardParts({ agent, guidelines: [] })
  const ids = (xs: AgentEdit[]) => xs.map((e) => e.id)

  const change = parts(told, step('gone', 'removed'), arrow, setting('voice_id', 'a'), setting('persona', 'a'))
  expect([change.graph, ids(change.steps), change.persona?.id, ids(change.settings)]).toEqual(['2 steps, 1 transition', ['s1'], 'persona', ['voice_id']])
  // The first step and the name of a new agent go without saying.
  expect(ids(parts(setting('name', 'New agent'), setting('initial_node', ''), told).settings)).toEqual([])
  expect(ids(parts(setting('name', 'Old')).settings)).toEqual(['name'])
  // One that can be taken from every step is in the settings, not on the graph.
  const everywhere = { ...arrow, from: null } as AgentEdit
  expect([parts(everywhere).graph, ids(parts(everywhere).settings)]).toEqual([null, ['t1']])
  // Another wording of a transition is all there is to read.
  const worded = { ...arrow, fields: [{ field: 'description', label: 'When to take it', before: 'a', after: 'b' }] } as AgentEdit
  expect([ids(parts(worded).worded), ids(parts(worded, told).worded)]).toEqual([['t1'], []])
})
