// The agent document mirrors backend/agent_builder/schema.py (the canonical JSON the API returns).
// Every object the editor creates carries every field the backend fills in, so the local draft and the
// server's canonical copy stay identical. Unknown keys (meta, anything newer) ride along untouched.

export type FieldSchema = {
  type: string
  description?: string
  enum?: string[]
  [k: string]: unknown
}

export type Edge = {
  /** Stable transition id, persisted by the backend. Events name it as `transition_id`. */
  id: string
  function: string
  description: string
  target: string
  properties: Record<string, FieldSchema>
  required: string[]
  /** Tools that must have succeeded in this step before the transition can be taken. */
  requires: string[]
  meta: Record<string, unknown>
  [k: string]: unknown
}

export type TaskMessage = { role: string; content: string; [k: string]: unknown }

export type Step = {
  /** Stable step id, persisted by the backend. */
  id: string
  name: string
  task_messages: TaskMessage[]
  role_message?: string | null
  edges: Edge[]
  pre_actions: unknown[]
  post_actions: unknown[]
  end: boolean
  /** Mock tools this step may call (names from GET /api/tools). */
  tools: string[]
  meta: Record<string, unknown>
  [k: string]: unknown
}

export type AgentInput = { name: string; label: string; description: string | null; required: boolean; [k: string]: unknown }

export type AgentDoc = {
  name: string
  /** Chosen once when the agent is made. Outgoing agents have details known before the call (`inputs`). */
  direction?: 'incoming' | 'outgoing'
  initial_node: string
  nodes: Step[]
  persona: string
  voice_id: string
  model: string
  global_edges: Edge[]
  guidelines: Guideline[]
  /** What a call is about (for example patient_name or claim_number). */
  inputs: AgentInput[]
  meta: Record<string, unknown>
  [k: string]: unknown
}

/** One line of what the clinic wants, with the rules that check it. A line typed in the editor has none yet. */
export type Guideline = {
  id: string
  text: string
  checks: { id: string; [k: string]: unknown }[]
  /** `reworded_from`: what its checks were written for, until somebody says they still fit or changes them. */
  meta: Record<string, unknown>
}

/** One undo step: the whole document plus the version it was based on, so undoing a restore also undoes the base. */
export type Snapshot = { doc: AgentDoc }

export type Selection =
  | { kind: 'step'; name: string }
  | { kind: 'edge'; source: string; id: string; global?: boolean }
  | { kind: 'agent' }
  | null

/** A validation problem, as the backend reports it (backend/agent_builder/validation.py). */
export type ServerProblem = { severity: 'error' | 'warning'; code: string; message: string; step?: string | null; transition?: string | null }

/**
 * One line of a call trace, built from the live `prosper.*` messages or the stored events.
 * Both give the same list, so the live call and the Calls tab render the same way.
 */
export type TraceEvent = { /** Its place in the stored call. */ seq?: number } & (
  | { type: 'step'; step: string; end: boolean }
  | { type: 'turn'; who: 'agent' | 'caller'; text: string; step: string | null }
  /** `id` is the transition's stable id (`transition_id`), so same-named transitions never get mixed up. */
  | { type: 'transition'; id: string | null; global: boolean; fn: string; from: string; to: string; args: Record<string, unknown> }
  | { type: 'tool'; tool: string; step: string | null; args: Record<string, unknown>; result?: unknown; effects: Record<string, unknown>[] }
  | { type: 'error'; code: string; message: string; fatal: boolean }
)

/** How a call ended, from `prosper.call_ended`. */
export type CallEnd = { outcome: string; end_step: string | null; duration_s: number | null; collected: Record<string, unknown>; path: string[]; reason: string | null }
