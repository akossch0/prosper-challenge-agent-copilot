// Typed client for the backend's /api routes (backend/app/api/).
// Relative URLs only: Vite proxies /api in dev, and `make demo` serves this app from the backend itself.

import type { News } from './news'
import type { ChangeRecord, Finding, FindingsPage, GuidelineLine, Edits } from './copilot/types'
import type { Found, Judged } from './judged'
import type { AgentDoc, ServerProblem } from './types'

export class ApiError extends Error {
  status: number
  detail: unknown
  constructor(status: number, detail: unknown, message: string) {
    super(message)
    this.status = status
    this.detail = detail
  }
  /** The current draft, when a save was refused because the draft had moved on. */
  get staleDraft(): Draft | null {
    const d = this.detail as { code?: unknown; draft?: Draft } | null
    return this.status === 409 && d && typeof d === 'object' && d.code === 'stale_draft' ? (d.draft ?? null) : null
  }
  /** The `{code, ...}` object of a refused start or an invalid version, when that's what came back. */
  get coded(): { code: string; message: string; problems?: ServerProblem[]; missing?: string[] } | null {
    const d = this.detail as { code?: unknown } | null
    return d && typeof d === 'object' && typeof d.code === 'string' ? (d as never) : null
  }
}

/** The request never got an answer (backend down, network). */
export class Unreachable extends Error {}

/** A plain sentence from a FastAPI error detail: a string, a `{message}` object or a pydantic error list. */
function detailText(detail: unknown, status: number): string {
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object' && 'message' in detail && typeof (detail as { message: unknown }).message === 'string')
    return (detail as { message: string }).message
  if (Array.isArray(detail) && detail.length) {
    const e = detail[0] as { loc?: unknown[]; msg?: string }
    const where = (e.loc ?? []).filter((x) => x !== 'body').join('.')
    return `${where ? `${where}: ` : ''}${e.msg ?? 'invalid value'}`
  }
  return `The server answered ${status}.`
}

export async function req<T>(method: string, path: string, body?: unknown): Promise<T> {
  let res: Response
  try {
    res = await fetch(path, {
      method,
      headers: body === undefined ? undefined : { 'content-type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch (e) {
    throw new Unreachable((e as Error).message)
  }
  if (res.status === 204) return undefined as T
  const text = await res.text()
  let data: unknown = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    data = text
  }
  // A dev proxy with no backend behind it answers 502/504 with an HTML page.
  if (res.status === 502 || res.status === 503 || res.status === 504) throw new Unreachable(`HTTP ${res.status}`)
  if (!res.ok) {
    const detail = data && typeof data === 'object' && 'detail' in data ? (data as { detail: unknown }).detail : data
    throw new ApiError(res.status, detail, detailText(detail, res.status))
  }
  return data as T
}

// ---- shapes -----------------------------------------------------------------------------

export type AgentSummary = {
  id: string
  name: string
  latest_version: number | null
  updated_at: string
  problem_count: number
  news: News | null
  /** Which step leads to which, by number; the start is 0. Of the first draft, while nothing is applied. */
  outline: { steps: number; arrows: [number, number][] }
  /** What a first draft calls an agent that has no name yet. */
  drafted_name: string | null
  /** Nothing is applied yet: the outline is the first draft's. */
  first_draft: boolean
}
/** `changes`: what the copilot changed since the version before, each with how it was checked. `edits`: against that version; null for the first. */
export type VersionSummary = { number: number; created_at: string; problem_count: number; message: string; author: 'you' | 'copilot'; edits?: Edits | null; changes: ChangeRecord[] }
export type VersionFull = VersionSummary & { config: AgentDoc }
/** `revision` goes up on every write to the draft. */
export type Draft = { config: AgentDoc; updated_at: string; revision: number }
export type AgentDetail = {
  agent: { id: string; name: string; created_at: string; updated_at: string }
  draft: Draft
  problems: ServerProblem[]
  latest_version: VersionFull | null
  draft_matches_latest: boolean
}
export type DraftResult = { draft: Draft; problems: ServerProblem[] }
/** The draft against the latest version. `message`: what saving it would say; null when all is saved. */
export type DraftEdits = { base: number | null; edits: Edits | null; count: number; message: string | null; errors: number }
/** The draft was replaced and saved. `saved_before`: the version its unsaved edits got first. `version_skipped`: why there is none. */
export type Saved = DraftResult & { version: VersionSummary | null; saved_before: number | null; version_skipped: string | null }
export type Tool = { name: string; description: string; parameters: unknown }
export type DataRecord = { id: string; kind: string; label: string; fields: Record<string, string>; facts?: Record<string, unknown> }

/** A live or stored call message. Live ones have `type: "prosper.x"` and their fields at the top level. */
export type ProsperMessage = { type: string; call_id: string | null; seq: number | null; at: string; step: string | null; [k: string]: unknown }
export type TextCallResponse = {
  call_id: string
  agent_turns: { turn_seq: number; text: string; step: string | null }[]
  events: ProsperMessage[]
  ended: boolean
  outcome: string | null
}

export type CallRow = {
  id: string
  agent_id: string
  /** Null for a call on the draft, or on a change that isn't applied. */
  version_number: number | null
  /** A test call on the draft as it was then. */
  on_draft?: boolean
  source: 'test' | 'simulated' | 'mock_production' | string
  inputs: Record<string, unknown> | null
  model: string | null
  started_at: string
  ended_at: string | null
  duration_s: number | null
  outcome: string | null
  end_step: string | null
  collected: Record<string, unknown> | null
  persona: string | null
  scenario_id: string | null
  passed: boolean | null
  meta: { mode?: 'voice' | 'text'; record_id?: string; batch_id?: string; side_effects?: { kind: string; [k: string]: unknown }[]; verdict?: { failed_check?: string | null }; judged?: Judged; [k: string]: unknown } | null
  turn_count?: number
}
export type StoredEvent = { seq: number; type: string; step: string | null; data: Record<string, unknown>; at: string }
export type CallDetail = { call: CallRow; side_effects: Record<string, unknown>[]; turns: unknown[]; events: StoredEvent[]; /** The agent it ran on, when that is no version. */ config?: AgentDoc | null }

export type NoteRow = { id: string; agent_id: string; title: string; chars: number; created_at: string }

/** A test caller: who calls, what they want, what they know, and what has to come out of the call. */
export type Seed = {
  id: string
  agent_id: string
  name: string
  caller: string
  goal: string
  facts: Record<string, string>
  record_id: string | null
  /** What makes a call a good one. */
  expect: { end_steps?: string[]; side_effects?: Record<string, number>; collected?: Record<string, string>; never_said?: string[] }
  created_by: 'seed' | 'copilot' | 'user'
  /** Its latest call on the draft or a version, or on the change it was asked for with. `on_draft`: on that as it is now. */
  last_run: { call_id: string | null; passed: boolean | null; problems?: Found[]; remarks?: Found[]; failed_checks: string[]; at: string | null; on_draft: boolean; running: boolean; /** The call it is on right now, once that has started. */ live_call_id: string | null } | null
}

// ---- routes -----------------------------------------------------------------------------

const enc = encodeURIComponent

export const api = {
  tools: () => req<Tool[]>('GET', '/api/tools'),
  records: () => req<DataRecord[]>('GET', '/api/records'),

  agents: () => req<AgentSummary[]>('GET', '/api/agents'),
  createAgent: (body: { mode: 'blank' | 'duplicate' | 'import'; name?: string; direction?: 'incoming' | 'outgoing'; from_agent_id?: string; config?: unknown }) =>
    req<AgentDetail>('POST', '/api/agents', body),
  agent: (id: string) => req<AgentDetail>('GET', `/api/agents/${enc(id)}`),
  rename: (id: string, name: string) => req<AgentDetail>('PATCH', `/api/agents/${enc(id)}`, { name }),
  deleteAgent: (id: string) => req<void>('DELETE', `/api/agents/${enc(id)}`),
  /** The draft document (or a version's) as stored, for Download JSON. */
  agentJson: (id: string, ref: 'draft' | number = 'draft') => req<AgentDoc>('GET', `/api/agents/${enc(id)}/json?ref=${ref}`),
  /** 409 `stale_draft`, with the current draft, when it is no longer at `base_revision`. Nothing is written then. */
  saveDraft: (id: string, config: AgentDoc, base_revision: number) =>
    req<DraftResult>('PUT', `/api/agents/${enc(id)}/draft`, { config, base_revision }),

  /** Snapshot the draft. 201 when a new version was made, 200 when the draft equals the latest. 422 `invalid_agent` otherwise. */
  createVersion: (id: string, message?: string) => req<{ version: VersionFull; created: boolean }>('POST', `/api/agents/${enc(id)}/versions`, message ? { message } : undefined),
  draftEdits: (id: string) => req<DraftEdits>('GET', `/api/agents/${enc(id)}/draft/edits`),
  rewordVersion: (id: string, n: number, message: string) => req<VersionSummary>('PATCH', `/api/agents/${enc(id)}/versions/${n}`, { message }),
  restoreVersion: (id: string, n: number) => req<Saved>('POST', `/api/agents/${enc(id)}/versions/${n}/restore`),
  versions: (id: string) => req<VersionSummary[]>('GET', `/api/agents/${enc(id)}/versions`),
  version: (id: string, n: number) => req<VersionFull & { problems: ServerProblem[] }>('GET', `/api/agents/${enc(id)}/versions/${n}`),

  /** The guidelines version `n` breaks and the one before it didn't. */
  versionBreaks: (id: string, n: number) => req<{ breaks: { id: string; text: string; reason: string }[] }>('GET', `/api/agents/${enc(id)}/versions/${n}/breaks`),

  /** `unsaved`: also the calls on changes that never became a version (the copilot's test calls). */
  calls: (agentId: string, unsaved?: boolean) => req<CallRow[]>('GET', `/api/agents/${enc(agentId)}/calls${unsaved ? '?unsaved=1' : ''}`),
  call: (callId: string) => req<CallDetail>('GET', `/api/calls/${enc(callId)}`),

  /** `proposalId`: also those written for that change, each with their latest call to it. */
  seeds: (agentId: string, proposalId?: string) => req<Seed[]>('GET', `/api/agents/${enc(agentId)}/seeds${proposalId ? `?proposal_id=${enc(proposalId)}` : ''}`),
  /** Each calls the draft once, or the proposed change, as a test call; all of them when none is named. */
  runSeeds: (agentId: string, seed_ids?: string[], proposal_id?: string) => req<Seed[]>('POST', `/api/agents/${enc(agentId)}/seed-runs`, { ...(proposal_id ? { proposal_id } : { draft: true }), ...(seed_ids ? { seed_ids } : {}) }),
  deleteSeed: (seedId: string) => req<void>('DELETE', `/api/seeds/${enc(seedId)}`),

  /** What the clinic sent, as given. The list comes without the texts. */
  notes: (agentId: string) => req<NoteRow[]>('GET', `/api/agents/${enc(agentId)}/notes`),
  addNote: (agentId: string, body: { title: string; text: string }) => req<NoteRow>('POST', `/api/agents/${enc(agentId)}/notes`, body),
  note: (id: string) => req<NoteRow & { text: string }>('GET', `/api/notes/${enc(id)}`),
  guidelines: (agentId: string) => req<{ revision: number; lines: GuidelineLine[] }>('GET', `/api/agents/${enc(agentId)}/guidelines`),
  findings: (agentId: string) => req<FindingsPage>('GET', `/api/agents/${enc(agentId)}/findings`),
  checkCalls: (agentId: string) => req<FindingsPage>('POST', `/api/agents/${enc(agentId)}/findings/run`),
  setFinding: (id: string, status: 'open' | 'resolved' | 'dismissed') => req<Finding>('PATCH', `/api/findings/${enc(id)}`, { status }),

  /** The demo's agent as it is seeded. Its chats stay. */
  startOver: () => req<{ agent_id: string }>('POST', '/api/demo/start-over'),
  /** An agent the copilot has built already, with its change waiting. */
  demoInUse: () => req<{ in_use: boolean }>('GET', '/api/demo/in-use'),
  /** Starts Clinic Scheduler over, with a chat whose change waits to be applied. */
  finishedFix: () => req<{ agent_id: string; chat_id: string }>('POST', '/api/demo/finished-fix'),
  finishedBuild: () => req<{ agent_id: string; chat_id: string }>('POST', '/api/demo/finished-build'),

  startTextCall: (agentId: string, body: { draft?: true; proposal_id?: string; record_id?: string }) =>
    req<TextCallResponse>('POST', `/api/agents/${enc(agentId)}/text-calls`, body),
  sendText: (callId: string, text: string) => req<TextCallResponse>('POST', `/api/text-calls/${enc(callId)}/messages`, { text }),
  endTextCall: (callId: string) => req<TextCallResponse>('POST', `/api/text-calls/${enc(callId)}/end`),
}
