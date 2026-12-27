import { describe, expect, it } from 'vitest'
import type { CallRow, Seed } from './api'
import { callTitle, callWhen, callWho, searchCalls } from './callList'

const call = (p: Partial<CallRow> & { effects?: string[] } = {}): CallRow => {
  const { effects = [], ...rest } = p
  return {
    id: 'c1', agent_id: 'a', version_number: 1, source: 'mock_production', inputs: null, model: 'm', started_at: '2026-12-01T10:00:00Z', ended_at: null, duration_s: 60,
    outcome: 'completed', end_step: 'confirm', collected: null, persona: null, scenario_id: null, passed: null, meta: { side_effects: effects.map((kind) => ({ kind })) }, ...rest,
  }
}
const BOOK = 'appointment_booked'
const CANCEL = 'appointment_cancelled'

describe('callTitle', () => {
  it.each<[string, Parameters<typeof call>[0]]>([
    ['Booked an appointment', { effects: [BOOK] }],
    ['Booked 2 appointments', { effects: [BOOK, BOOK] }],
    ['Cancelled an appointment', { effects: [CANCEL] }],
    ['Moved an appointment', { effects: [CANCEL, BOOK] }],
    ['Booked an appointment, then hung up', { effects: [BOOK], outcome: 'hung_up' }],
    ['Sent to the front desk', { end_step: 'transfer' }],
    ['Hung up at Verify identity', { outcome: 'hung_up', end_step: 'verify_identity' }],
    ['Failed at Pick slot', { outcome: 'error', end_step: 'pick_slot' }],
    ['Ran out of turns at Get reference', { outcome: 'max_turns', end_step: 'get_reference' }],
    ['Claim denied', { end_step: 'wrap_up', collected: { status: 'Denied', claim_number_on_file: 'X' } }],
    ['Agreed on a new time', { end_step: 'closing', collected: { new_slot: 'Tue 9' } }],
    ['Appointment confirmed', { end_step: 'closing', collected: { outcome: 'confirmed' } }],
    ['Joined the waitlist', { end_step: 'closing', collected: { join_waitlist: 'yes' } }],
    ['Declined the waitlist', { end_step: 'closing', collected: { join_waitlist: 'no' } }],
    // Said it was done, but no tool ran: the title doesn't claim it.
    ['Ended at Confirm', {}],
    ['Not finished', { outcome: null, end_step: null }],
    ['Hung up at the first step', { outcome: 'hung_up', end_step: null, meta: null }],
  ])('%s', (title, row) => expect(callTitle(call(row))).toBe(title))
})

it('names the person from what was collected, then from what was known before', () => {
  expect(callWho(call({ collected: { full_name: 'Dana Reyes' }, inputs: { patient_name: 'X' } }))).toBe('Dana Reyes')
  expect(callWho(call({ inputs: { patient_name: 'Robert Kim' } }))).toBe('Robert Kim')
  expect(callWho(call())).toBeNull()
})

describe('searchCalls', () => {
  const seeds = [{ id: 's1', name: 'Book happy path' }] as Seed[]
  const calls = [
    call({ id: 'one', effects: [BOOK], collected: { full_name: 'Dana Reyes', date_of_birth: '1988-04-12' } }),
    call({ id: 'two', outcome: 'hung_up', end_step: 'greeting', source: 'test' }),
    call({ id: 'three', outcome: null, end_step: 'greeting', source: 'simulated', scenario_id: 's1' }),
  ]
  const ids = (q: string) => searchCalls(calls, q, seeds).map((c) => c.id)

  it('searches ids, names, values as stored and as shown, outcomes and test callers, all words at once', () => {
    expect(ids('TWO')).toEqual(['two'])
    expect(ids('reyes booked')).toEqual(['one'])
    expect(ids('1988-04-12')).toEqual(['one'])
    expect(ids('12 apr')).toEqual(['one'])
    expect(ids('hung up')).toEqual(['two'])
    expect(ids('happy')).toEqual(['three'])
    expect(ids('reyes hung')).toEqual([])
    expect(ids('  ')).toEqual(['one', 'two', 'three'])
  })
})

it('says the time of a call today, and the day of any other', () => {
  const now = new Date()
  expect(callWhen(now.getTime())).toMatch(/^\d\d:\d\d$/)
  expect(callWhen(now.getTime() - 3 * 86_400_000)).toMatch(/^[A-Z][a-z]{2} \d{1,2}, \d\d:\d\d$/)
})
