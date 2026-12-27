// Pure readings of the state, shared by the slices, the commands and the components.

import type { CallRow, DataRecord, Seed } from '../api'
import { humanize, same } from '../logic'
import type { AgentDoc } from '../types'
import type { AgentRecord, CallMode, Rename, State } from './types'

/** Why an agent can't be edited right now. */
export type LockReason = 'call'
export const lockReason = (s: Pick<State, 'call'>, agentId: string): LockReason | null =>
  callRunning(s) && s.call!.agentId === agentId ? 'call' : null

/** You are on a call: one at a time, on any agent. A test caller's call that is only followed doesn't count. */
export const callRunning = (s: Pick<State, 'call'>) => !!s.call && !s.call.ended && !s.call.watched

/** Simulated calls are typed; an imported call says how it was held. */
export const callRowMode = (c: CallRow): CallMode => (c.meta?.mode === 'text' || c.source === 'simulated' ? 'text' : 'voice')

/** Inputs a call must fill. */
export const requiredInputs = (doc: AgentDoc) => doc.inputs.filter((i) => i.required !== false)

/** Records whose fields cover every required input of the agent: the ones it can be called about. */
export const coveringRecords = (doc: AgentDoc, records: DataRecord[]) => {
  const need = requiredInputs(doc).map((i) => i.name)
  return records.filter((r) => need.every((k) => Object.hasOwn(r.fields, k)))
}

/** The version saving now would make (`dirty`), or the one the draft is. */
export function nextRun(r: AgentRecord | undefined) {
  const dirty = !!r && (!r.latest || !same(r.latest.doc, r.draft))
  const n = r?.latest?.n ?? 0
  return { n: dirty ? n + 1 : n, dirty }
}

/** The error-level problems: a draft with any can't be called, or become a version. */
export const blockingProblems = (r: AgentRecord | undefined) => (r?.problems ?? []).filter((p) => p.severity === 'error')

/** Today's name of a step that may have been renamed since `since` renames ago (a call or trace keeps the name it ran with). */
export function currentStep(renames: Rename[] | undefined, since: number, name: string): string {
  let n = name
  for (const r of (renames ?? []).slice(since)) if (r.from === n) n = r.to
  return n
}

export const modeLabel = (m: 'voice' | 'text' | undefined) => (m === 'text' ? 'Text' : 'Voice')

/** How a saved call ended, in plain words. */
export function outcomeLine(outcome: string | null | undefined, endStep: string | null | undefined) {
  const where = endStep ? humanize(endStep) : 'the first step'
  if (outcome === 'completed') return `Ended in ${where}`
  if (outcome === 'hung_up') return `Hung up in ${where}`
  if (outcome === 'error') return `Failed in ${where}`
  if (outcome === 'max_turns') return `Ran out of turns in ${where}`
  return 'Not finished'
}

/** What a call ran on. */
export const ranOnLabel = (version: number | null) => (version === null ? 'Draft' : `v${version}`)

/** "Test call", "Test caller: Moves an appointment" or "Real call". */
export function sourceLabel(c: CallRow, seeds: Seed[] | undefined) {
  // One the copilot wrote for a change, and nobody kept, has no name here.
  if (c.source === 'simulated' || c.scenario_id) return ['Test caller', seeds?.find((s) => s.id === c.scenario_id)?.name].filter(Boolean).join(': ')
  if (c.source === 'test') return 'Test call'
  return 'Real call'
}
