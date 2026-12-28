import { expect, test } from 'vitest'
import { edge } from '../../defaults'
import { chain } from '../../testing'
import { arrivalOrder } from './arriving'
import { hopsOf } from './breaking'

test('the steps of a first draft come in from the start of the call on, loose ones and those reached from anywhere last', () => {
  const d = chain()
  d.nodes.reverse()
  d.nodes.unshift({ ...d.nodes[0], id: 's_help', name: 'help' }, { ...d.nodes[0], id: 's_loose', name: 'loose' })
  d.global_edges.push(edge('get_help', '', 'help', {}, []))
  expect(arrivalOrder(d)).toEqual(['s_a', 's_b', 's_c', 's_help', 's_loose'])
})

test('loops, missing targets and a missing start leave no step out', () => {
  const d = chain()
  d.nodes[1].edges.push(edge('back', '', 'a', {}, []), edge('lost', '', 'gone', {}, []))
  expect(arrivalOrder(d)).toEqual(['s_a', 's_b', 's_c'])
  expect(arrivalOrder({ ...d, initial_node: 'gone' })).toEqual(['s_a', 's_b', 's_c'])
  expect(arrivalOrder({ ...d, nodes: [] })).toEqual([])
})

test('a path follows renamed steps and is over when one of them is gone', () => {
  const d = chain()
  const path = [
    { kind: 'step' as const, id: 's_a', name: 'a' },
    { kind: 'tool' as const, name: 'book_appointment', step_id: 's_a', ok: true },
    { kind: 'transition' as const, id: 't_ab', name: 'to_b' },
    { kind: 'step' as const, id: 's_b', name: 'b' },
  ]
  d.nodes[1].name = 'check'
  expect(hopsOf(path, d)).toEqual({ steps: ['a', 'check'], edges: [{ source: 'a', id: 't_ab' }] })
  d.nodes.splice(1, 1)
  expect(hopsOf(path, d)).toBeNull()
})
