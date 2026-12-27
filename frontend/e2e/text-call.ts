import type { Page } from '@playwright/test'

/**
 * A scripted text call on the clinic scheduler, served by route stubs in the backend's own shapes,
 * so the live and ended states need no LLM and always look the same.
 */
export const CALL_ID = 'e2e-call'
const AT = '2026-12-15T12:00:00.000Z'

type Msg = Record<string, unknown> & { type: string }
let seq = 0
const msg = (type: string, step: string | null, data: Record<string, unknown>): Msg => ({ type: `prosper.${type}`, call_id: CALL_ID, seq: ++seq, at: AT, step, ...data })

function script() {
  seq = 0
  const opening = [
    msg('call_started', null, { agent_id: 'clinic_scheduler', version: 1, source: 'test', inputs: {}, model: 'gpt-6.1-terra' }),
    msg('step_entered', 'greeting', { end: false }),
    msg('turn', 'greeting', { turn_seq: 1, role: 'agent', text: 'Hello, thanks for calling the clinic. How can I help you today?' }),
  ]
  const reply = [
    msg('turn', 'greeting', { turn_seq: 2, role: 'caller', text: 'I would like to book an appointment.' }),
    msg('transition', 'greeting', { from: 'greeting', to: 'verify_identity', function: 'start_verification', fields: {}, global: false, transition_id: 'tr_2cb8bfaf' }),
    msg('step_entered', 'verify_identity', { end: false }),
    msg('tool_call', 'verify_identity', { tool: 'lookup_patient', args: { full_name: 'Maria Gonzalez', date_of_birth: '1985-03-12' } }),
    msg('tool_result', 'verify_identity', { tool: 'lookup_patient', result: { found: true, patient: { patient_id: 'pat-1001', full_name: 'Maria Gonzalez', first_name: 'Maria' } } }),
    msg('turn', 'verify_identity', { turn_seq: 3, role: 'agent', text: 'Sure. Can I have your full name and date of birth?' }),
  ]
  const ended = [msg('call_ended', 'verify_identity', { outcome: 'hung_up', end_step: 'verify_identity', duration_s: 12.5, collected: {}, path: ['greeting', 'verify_identity'] })]
  return { opening, reply, ended }
}

/** Live messages as the API stores them: `prosper.` off, the payload under `data`. */
const stored = (ms: Msg[]) => ms.map(({ type, call_id: _c, seq, at, step, ...data }) => ({ seq, type: type.replace('prosper.', ''), step, data, at }))

const agentTurns = (ms: Msg[]) => ms.filter((m) => m.type === 'prosper.turn' && m.role === 'agent').map((m) => ({ turn_seq: m.turn_seq, text: m.text, step: m.step }))

/** Stubs the routes for calls on `agentId` (its steps and transitions must be the clinic scheduler's). */
export async function stubTextCall(page: Page, agentId = 'clinic_scheduler') {
  const s = script()
  const all = [...s.opening, ...s.reply, ...s.ended]
  const body = (events: Msg[], ended = false) => ({ json: { call_id: CALL_ID, agent_turns: agentTurns(events), events, ended, outcome: ended ? 'hung_up' : null } })
  await page.route('**/api/agents/*/text-calls', (r) => r.fulfill(body(s.opening)))
  await page.route(`**/api/text-calls/${CALL_ID}/messages`, (r) => r.fulfill(body(s.reply)))
  await page.route(`**/api/text-calls/${CALL_ID}/end`, (r) => r.fulfill(body(s.ended, true)))
  await page.route(`**/api/calls/${CALL_ID}`, (r) =>
    r.fulfill({
      json: {
        call: { id: CALL_ID, agent_id: agentId, version_number: 1, source: 'test', inputs: {}, model: 'gpt-6.1-terra', started_at: AT, ended_at: AT, duration_s: 12.5, outcome: 'hung_up', end_step: 'verify_identity', collected: {}, persona: null, scenario_id: null, passed: null, meta: { mode: 'text' } },
        side_effects: [],
        turns: [],
        events: stored(all),
      },
    }),
  )
}
