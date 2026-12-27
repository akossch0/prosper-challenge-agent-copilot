import { expect, test } from 'vitest'
import { cardKey, placeCards } from './place'
import type { Item, Proposal } from './types'

const at = (s: number) => new Date(Date.UTC(2026, 11, 24, 10, 0, s)).toISOString()
const item = (id: string, s: number, type: Item['type'], proposal?: string) => ({ id, type, at: at(s), refs: { proposal_id: proposal ?? null } }) as unknown as Item
const p = (id: string, state: Proposal['state'], s: number, o: Partial<Proposal> = {}) => ({ id, state, created_at: at(s), record: null, replaced_by: null, ...o }) as Proposal
const chat = [item('u1', 0, 'user'), item('w1', 1, 'tool', 'a'), item('t1', 2, 'text'), item('u2', 10, 'user'), item('w2', 11, 'tool', 'b'), item('t2', 12, 'text'), item('u3', 20, 'user'), item('t3', 21, 'text')]
const where = (...cards: Proposal[]) => {
  const { after, last } = placeCards(chat, cards)
  return { ...Object.fromEntries(Object.entries(after).map(([id, xs]) => [id, xs.map((x) => x.id)])), last: last.map((x) => x.id) }
}

test('an open change is last, whatever was said since', () => {
  expect(where(p('a', 'ready', 1))).toEqual({ last: ['a'] })
  expect(where(p('b', 'ready', 11), p('a', 'replaced', 1, { replaced_by: 'b' }))).toEqual({ t1: ['a'], last: ['b'] })
})

test('an applied one stays where it was when it was applied', () => {
  const applied = (s: number) => p('a', 'applied', 1, { record: { applied_at: at(s) } as Proposal['record'] })
  expect(where(applied(15))).toEqual({ t2: ['a'], last: [] })
  expect(where(applied(30))).toEqual({ last: ['a'] })
  expect(where(applied(30), p('b', 'ready', 11))).toEqual({ last: ['a', 'b'] })
})

test('a revised change keeps its key', () => {
  const all = [p('a', 'replaced', 1, { replaced_by: 'b' }), p('b', 'replaced', 2, { replaced_by: 'c' }), p('c', 'ready', 3)]
  expect(all.map((x) => cardKey(x, all))).toEqual(['a-was', 'b-was', 'a'])
})
