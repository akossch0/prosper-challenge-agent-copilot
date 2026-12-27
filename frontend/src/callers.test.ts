import { expect, it } from 'vitest'
import { filled, goodWhen } from './callers'

const steps = [{ id: 's1', name: 'confirm' }, { id: 's2', name: 'front_desk' }]

it('says what a good call comes to', () => {
  const of = (x: Parameters<typeof goodWhen>[0]['expect']) => goodWhen({ expect: x }, steps)
  expect(of({ end_steps: ['s1'], side_effects: { appointment_booked: 0, appointment_cancelled: 1 } })).toEqual(['One appointment is cancelled', 'Nothing is booked', 'It ends in Confirm'])
  expect(of({ side_effects: { appointment_booked: 0, appointment_cancelled: 0 }, end_steps: ['front_desk', 's1', 'gone'] })).toEqual(['Nothing is booked or cancelled', 'It ends in Front desk or Confirm'])
  expect(of({ side_effects: { appointment_booked: 2 }, collected: { reason: 'cough', phone: '*' }, never_said: ['diagnosis'] })).toEqual(['2 appointments are booked', 'Reason is noted: cough', 'Phone is noted', 'The agent never says "diagnosis"'])
  expect(of({})).toEqual([])
})

it('fills in the record it is about', () => {
  expect(filled('You are {{record.facts.first_name}}, claim {{record.fields.claim_id}}.', { facts: { first_name: 'Ann' }, fields: {} } as never)).toBe('You are Ann, claim claim id.')
})
