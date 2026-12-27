import { expect, test } from 'vitest'
import baseline from '../../backend/baselines/clinic_scheduler.json'
import { clone, findStep } from './logic'
import { mergeForPreview } from './preview'
import type { AgentDoc, Edge } from './types'

const doc = baseline as unknown as AgentDoc

test('the same agent has no marks', () => {
  const { marks } = mergeForPreview(doc, clone(doc))
  expect([...marks.steps.values(), ...marks.edges.values()]).toEqual([])
})

test('added, changed and redirected things are marked, and what goes stays in the drawing', () => {
  const next = clone(doc)
  next.nodes.push({ ...clone(findStep(doc, 'pick_slot')!), id: 'step_new', name: 'move', edges: [{ ...clone(findStep(doc, 'pick_slot')!.edges[0]), id: 'tr_new' } as Edge] })
  findStep(next, 'find_existing_for_reschedule')!.edges[0].target = 'move'
  findStep(next, 'pick_slot')!.tools = []
  next.nodes = next.nodes.filter((n) => n.name !== 'emergency')
  const { doc: drawn, marks } = mergeForPreview(doc, next)
  const id = (n: string) => findStep(drawn, n)!.id
  expect([marks.steps.get('step_new'), marks.steps.get(id('pick_slot')), marks.steps.get(id('emergency'))]).toEqual(['added', 'changed', 'removed'])
  const redirected = findStep(doc, 'find_existing_for_reschedule')!.edges[0]
  expect(marks.edges.get(redirected.id)).toBe('changed')
  expect(marks.edges.get(`old:${redirected.id}`)).toBe('removed')
  expect(findStep(drawn, 'find_existing_for_reschedule')!.edges.at(-1)!.target).toBe('find_slots')
})

test('a renamed step is a change, not a removal, and nothing into it moves', () => {
  const next = clone(doc)
  for (const n of next.nodes) for (const e of n.edges) if (e.target === 'pick_slot') e.target = 'choose'
  findStep(next, 'pick_slot')!.name = 'choose'
  const { marks } = mergeForPreview(doc, next)
  expect([...marks.steps.values(), ...marks.edges.values()]).toEqual(['changed'])
})
