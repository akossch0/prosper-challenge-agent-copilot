// The copilot's shapes, as the backend sends them. Only what the UI reads is typed.

import type { NoteRow, Seed } from '../api'
import type { AgentDoc, ServerProblem } from '../types'

export type CopilotModel = { id: string; label: string }

export type Run = {
  id: string
  status: 'running' | 'done' | 'stopped' | 'limit' | 'error'
  started_at: string
  ended_at: string | null
  tool_calls: number
  error: { message: string; retryable: boolean } | null
}

export type Usage = { input_tokens: number; cached_tokens: number; output_tokens: number; cost_usd: number | null; simulation_cost_usd: number | null }

export type Chat = {
  id: string
  agent_id: string
  title: string
  pinned: boolean
  model: string
  created_at: string
  updated_at: string
  run: Run | null
  usage: Usage
}

export type Refs = { call_ids: string[]; step_ids: string[]; transition_ids: string[]; rule_ids: string[]; proposal_id: string | null }

type ItemBase = { id: string; chat_id: string; run_id: string | null; order: number; at: string }
/** `proposal_id`: the change it asks to redo. `notes`: the raw notes that went with it. */
export type UserItem = ItemBase & { type: 'user'; text: string; proposal_id?: string | null; notes?: NoteRow[] }
export type TextItem = ItemBase & { type: 'text'; text: string; status: 'streaming' | 'done' }
export type ToolItem = ItemBase & {
  type: 'tool'
  tool: string
  title: string
  status: 'running' | 'ok' | 'failed'
  summary: string | null
  refs: Refs
  input: unknown
  output: string | null
  /** Of `ask_subagents`: those who read for it, and whether it goes on meanwhile. */
  subagents?: Subagent[]
  background?: boolean
}
/** `label`: its answer in a few words. `counts`: whether what the line counts is so in its case. */
export type Subagent = {
  id: string
  title: string
  call_id: string | null
  number: number | null
  status: 'waiting' | 'running' | 'done' | 'failed' | 'stopped'
  started_at: string | null
  ended_at: string | null
  asked: string
  label: string | null
  found: string | null
  quote: string | null
  counts: boolean | null
}
export type NoticeItem = ItemBase & { type: 'notice'; code: 'stopped' | 'limit' | 'error' | 'interrupted'; text: string }
export type Item = UserItem | TextItem | ToolItem | NoticeItem

export type GraphStatus = 'enforced' | 'not_enforced' | 'not_checkable' | 'broken'
/** One thing after the other on a way through the graph. */
export type PathPart = { kind: 'step' | 'transition'; id: string; name: string } | { kind: 'tool'; name: string; step_id: string; ok: boolean }
export type GraphResult = { status: GraphStatus; reason: string | null; path?: PathPart[]; never_triggers?: boolean }
/** Where the path that breaks a check goes wrong, and the one other step that says why. */
export type Breaks = { step_id: string; says: string; other: { step_id: string; says: string } | null }
export type RuleCheck = { rule_id: string; text: string; target: boolean; before: GraphResult | null; after: GraphResult | null; regressed: boolean }
/** `rehearsal`: one the copilot made on exactly this change while writing it. */
export type SeedCall = { call_id: string; passed: boolean; failed_checks: string[]; rehearsal?: boolean }
/** `planned`: the calls wanted, `running`: those on the phone right now, `live`: their ids, to follow them. All three can be missing. */
export type SeedRuns = { planned?: number; running?: number; live?: string[]; runs: number; passed: number; call_ids: string[]; failed_checks: string[]; calls?: SeedCall[] }
/** `unaffected`: its calls never reach what changed, so it isn't called again (`after` is null). */
/** `passes` and `fails`: no calls before to compare with. `not_reached`: failed before it got to what changed. */
export type SeedVerdict = 'passes' | 'fails' | 'unaffected' | 'fixed' | 'still_passes' | 'still_fails' | 'regressed' | 'unsteady' | 'not_reached'
export type SeedCheck = { seed_id: string; name: string; target: boolean; before: SeedRuns | null; after: SeedRuns | null; verdict: SeedVerdict | null }
type StoredCount = { triggered: number; violated: number; call_ids: string[] }
/** `outside`: calls that ended another way than the check is about, where the same thing went wrong. */
/** `versions`: those counted, with `on_versions` calls on them, of `all_calls` the agent has. `about`: what has to happen in a call
 *  before the check says anything about it. */
export type Counted = { versions: number[]; on_versions: number; all_calls: number; about?: string | null }
export type StoredCallsCheck = StoredCount & Partial<Counted> & { rule_id: string; outside?: StoredCount | null }
/** The simulated calls of a change. They run only when somebody asks for them. */
export type CallsState = 'not_run' | 'running' | 'passed' | 'failed' | 'stopped' | 'error'
export type Reason = { from: 'graph' | 'calls'; text: string }
export type Gate = {
  /** Lint and the graph check: free, there at once, and always about the draft as it is now. */
  graph: 'passed' | 'failed' | null
  calls: CallsState
  /** The draft was edited after the calls. */
  calls_on_older_draft: boolean
  reasons: Reason[]
  lint: { passed: boolean; new_errors: ServerProblem[]; new_warnings: ServerProblem[] } | null
  rules: RuleCheck[]
  seeds: SeedCheck[]
  stored_calls: StoredCallsCheck[]
  reproduced: boolean | null
  progress: { done: number; total: number; seconds_left?: number | null }
  cost_usd: number | null
}
/** `callers`: how many callers make the calls. `targets`: those of them the change is for. */
export type Estimate = { calls: number; callers: number; targets: number; seconds: number; cost_usd: number | null }
/** What a fix leaves behind for later changes to be tested against. */
/** `goals`: what each caller wants, while the change is open. */
export type Keeps = { checks: string[]; callers: string[]; goals?: string[] }
/** What the user knows and applies anyway. */
export type Accepted = 'graph_failed' | 'calls_failed' | 'calls_not_run' | 'calls_stopped' | 'calls_on_older_draft'
/** What was known when a change was applied. The version it ends up in keeps the same. */
export type ChangeRecord = {
  proposal_id: string
  title: string
  why: string
  chat_id: string | null
  finding_id: string | null
  call_ids: string[]
  guideline: { id: string; text: string } | null
  graph: 'passed' | 'failed' | null
  calls: CallsState
  calls_on_older_draft: boolean
  passed: number
  runs: number
  reasons: Reason[]
  accepted: Accepted[]
  kept: Keeps | null
  applied_at: string
}

/** Something the user edited that the change touches too. */
export type Clash = { kind: 'step' | 'transition' | 'agent' | 'rule' | 'guideline'; id: string; name: string; field?: string | null; text: string }

// ---- what a change edits, row by row: on its card, in a version, in the draft ----

export type EditField = { field: string; label: string; before: unknown; after: unknown }
type StepRef = { id: string | null; name: string }
export type EditBase = { change: 'added' | 'changed' | 'removed'; id: string }
type Named = EditBase & { name: string; renamed_from: string | null; fields: EditField[] }
/** `from` is null when it can be taken from any step. `was_to`: only when it led elsewhere. */
export type TransitionEdit = Named & { kind: 'transition'; from: StepRef | null; to: StepRef; was_to?: StepRef & { removed: boolean } }
export type SettingEdit = EditBase & { kind: 'setting'; label: string; before: string | null; after: string | null }
export type AgentEdit = TransitionEdit | SettingEdit | (Named & { kind: 'step' | 'input' })
/** `number`: its place in the list before the edit, for an added one after it. */
export type GuidelineEdit = EditBase & { number: number; before: string | null; after: string | null; checks: { id: string; change: EditBase['change']; text: string }[] }
export type Edits = { agent: AgentEdit[]; guidelines: GuidelineEdit[] }

/** One result of its checks. `calls`: those behind it, the clearest first; `at` is the event that shows it. */
export type CheckRow = {
  id: string
  state: 'problem' | 'risk' | 'running' | 'ok' | 'holds' | 'untested' | 'old'
  text: string
  /** A count, beside a text of a few words. */
  value: string | null
  /** What there is to say under it, a line each. */
  detail: string | null
  /** What to ask for when it has to be fixed, where the text alone is too short to say it. */
  ask: string[]
  calls: { call_id: string; side: 'before' | 'after'; passed: boolean; at: number | null }[]
}

export type Op = { op: string; [k: string]: unknown }

export type Proposal = {
  id: string
  agent_id: string
  chat_id: string
  kind: 'graph' | 'rules' | 'guidelines' | 'build' | 'change' | 'restore'
  title: string
  /** What callers notice. Kinds other than `change` have it in `effect`. */
  aim?: string
  effect: string
  why: string
  trade_off: string | null
  /** `checking`: its test calls are running. A failed check doesn't close it: `gate` says what failed. */
  state: 'building' | 'checking' | 'ready' | 'applied' | 'discarded' | 'replaced'
  /** Not empty: it no longer fits the draft and can only be redone. */
  clashes: Clash[]
  replaced_by: string | null
  /** A redone change: what the user had just edited and it changes all the same. */
  changes_your_edits: Clash[]
  base_revision: number
  depends_on: string | null
  /** On a guideline check: the open graph change that adds what the check names. They go in together. */
  needs_proposal?: string | null
  ops: Op[]
  op_lines: string[]
  /** Against the draft as it is now while it is open, and as it was applied afterwards. */
  edits: Edits
  /** Its checks, in the order to show them. */
  checks: CheckRow[]
  /** Of a `restore`: the version it goes back to. */
  restores: number | null
  /** The version that applying it made. */
  version: number | null
  /** Null once it can't be undone. */
  undo: { to: number | null } | null
  evidence: { call_id: string; seq: number | null; note: string }[]
  gate: Gate | null
  /** What running its test calls would take. Null: there is nothing to call. */
  estimate: Estimate | null
  /** The callers the copilot wrote for it, while they aren't among the saved ones. */
  new_callers?: Omit<Seed, 'last_run'>[]
  /** The guideline lines its checks belong to. */
  guidelines: { id: string; text: string }[]
  /** Guideline lines it touches or was made for that no check covers. */
  uncovered: { id: string; text: string }[]
  /** What the card offers to keep. Null: nothing. */
  keeps: Keeps | null
  /** Once applied: how it stood then. */
  record: ChangeRecord | null
  applied_revision: number | null
  /** Of an applied change: whether the draft still has it, by what it was made for. */
  in_draft?: boolean | null
  created_at: string
  updated_at: string
}
/** With the agent before it and the one it results in. `config` is null when it no longer fits the draft.
 *  `before`: of an applied one, the draft it went into. `base` may have its guideline check in it already. */
export type ProposalFull = Proposal & { base: AgentDoc; before?: AgentDoc | null; config: AgentDoc | null; problems: ServerProblem[]; /** The guidelines of `config`, as they are shown once it is applied. */ lines?: GuidelineLine[] }

export type StreamAt = { id: string; seq: number }
export type Snapshot = { stream: StreamAt; chats: Chat[]; proposals: Proposal[]; draft_revision: number }
export type ChatFull = { chat: Chat; items: Item[]; proposals: Proposal[]; stream: StreamAt }

export type CopilotEvent = { seq: number; at: string; agent_id: string; chat_id: string | null } & (
  | { type: 'chat.updated'; chat: Chat }
  | { type: 'chat.deleted' }
  | { type: 'run.started'; run: Run }
  | { type: 'run.ended'; run: Run }
  | { type: 'item.started'; item: Item }
  | { type: 'item.completed'; item: Item }
  /** One of its subagents started or ended. */
  | { type: 'item.updated'; item: Item }
  | { type: 'item.delta'; item_id: string; text: string }
  | { type: 'proposal.updated'; proposal: Proposal }
  | { type: 'draft.changed'; revision: number; by: string; proposal_id: string | null }
  | { type: 'reset' }
  | { type: 'finding.updated'; finding: Finding }
  /** Of a saved test caller, also a new one. `proposal_id`: as they look beside that change. */
  | { type: 'seed.updated'; seed: Seed; proposal_id?: string | null }
  | { type: 'findings.changed' }
)

// ---- guidelines and findings ----

/** `answers`: can it go wrong on the draft, and did it in the stored calls (null: nothing to say). */
/** A thing a check is about. `does`: "succeeds" or "fails", of a tool where that matters. */
export type PathThing = { kind: 'step' | 'transition' | 'tool' | 'other'; name: string; does: string }
export type GuidelineCheck = { answers: { graph: string; calls: string | null }; rule: { id: string; text: string; type: 'before' | 'never_after' | 'max_retries' | 'leads_to' | 'always_reachable'; max: number | null }; path: { a: PathThing[]; b: PathThing[]; when: PathThing[] }; /** Null: nothing breaks it. */ breaks: Breaks | null; graph: GraphResult; calls: { violations: { call_id: string }[]; outside?: { violations: { call_id: string }[] } | null } | null; summary: string }
/** A line of what the clinic wants, and what its checks say. `status` null: nothing checks it. `chat_id`: where the copilot checked it by reading calls. */
export type GuidelineLine = { id: string; text: string; status: GraphStatus | null; summary: string; broken_calls: string[]; checks: GuidelineCheck[]; produced?: { step_ids: string[]; transition_ids: string[]; persona: boolean }; covered?: boolean; chat_id?: string | null }

export type FindingGroup = 'suggested' | 'investigating' | 'ready_to_review' | 'watching' | 'resolved' | 'dismissed'
/** A guideline that production calls broke, by one of its checks. */
export type Finding = {
  id: string
  agent_id: string
  group: FindingGroup
  /** What went wrong, in a few words. */
  title: string
  detail: string
  /** The clinic's sentence and what the check holds it to. Null once either was deleted. */
  guideline: string | null
  check: string | null
  /** Its calls on all versions, and those it could have happened in. */
  count: number
  of: number
  /** Up to 200, the newest version's first. */
  calls: { call_id: string; seq: number | null }[]
  /** Its calls by version, the newest first. `of` is null for one stored before that was kept. */
  versions: { number: number; calls: number; of: number | null }[]
  /** Who or what closed a resolved one: `calls` came in since the fix without it, or the last run no longer found it. */
  closed_by: 'person' | 'calls' | 'not_found' | null
  /** The change made for it, up for review or applied. `in_draft` is false again once it was undone. */
  fix: { id: string; title: string; state: Proposal['state']; in_draft: boolean; calls: CallsState; passed: number; runs: number; on_older_draft: boolean } | null
  step_ids: string[]
  transition_ids: string[]
  guideline_id?: string | null
  rule_id: string | null
  chat_id: string | null
  proposal_id: string | null
  came_back: boolean
  since_fix: { calls: number; again: number } | null
}
export type FindingsPage = { last_run: { at: string; calls: number; versions: number[] } | null; /** That has production calls. */ newest_version: number | null; findings: Finding[] }
