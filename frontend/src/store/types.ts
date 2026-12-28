// The store's shape. Its state and actions are built by one slice per concern (see index.ts).

import type { AgentSummary, CallRow, DataRecord, DraftEdits, DraftResult, NoteRow, Saved, Seed, Tool, VersionSummary } from '../api'
import type { CallsAt } from '../callScope'
import type { Accepted, Chat, CopilotModel, Finding, FindingsPage, GuidelineLine, Item, Op, Proposal } from '../copilot/types'
import type { Judged } from '../judged'
import type { NewNote } from '../notes'
import type { Trace } from '../trace'
import type { TabId } from '../dock'
import type { AgentDoc, Selection, ServerProblem, Snapshot } from '../types'

export type ToastLink = { label: string; go: () => void }
export type Direction = 'incoming' | 'outgoing'
export type Route = { page: 'agents' } | ({ page: 'editor'; id: string; tab?: 'edit' | 'calls' } & CallsAt)

export type Dialog =
  | { kind: 'confirmDeleteAgent'; id: string }
  | { kind: 'newAgent'; how: 'blank' | 'dup' | 'json'; from?: string }
  | { kind: 'startOver'; /** Then opens the finished fix. */ withFix?: boolean }
  | null

/** An open agent: the draft being edited (autosaved), its undo history, the latest version and the server's problems. */
export type AgentRecord = {
  id: string
  draft: AgentDoc
  /** The latest version, or null before the first one. */
  latest: { n: number; doc: AgentDoc } | null
  past: Snapshot[]
  future: Snapshot[]
  /** What the backend (the validator) says about the last saved draft. */
  problems: ServerProblem[]
  /** The draft autosave: idle, in flight, or failed (the next edit retries). */
  saving: 'idle' | 'saving' | 'error'
}

export type CallMode = 'voice' | 'text'

export type CallErrorKind = 'mic' | 'unreachable' | 'dropped' | 'refused' | 'failed'
export type CallFailure = { kind: CallErrorKind; title: string; text: string; problems?: ServerProblem[] }
export type LiveCall = {
  agentId: string
  /** The version it ran on. Null: the draft. */
  version: number | null
  /** The agent it runs on. */
  ran?: AgentDoc
  /** The proposed change it runs on, before anybody applied it. */
  proposalId?: string
  /** Built from the call's `prosper.*` messages as they arrive. */
  trace: Trace
  /** The step the call is in (the start step until the first `step_entered`). */
  active: string
  /** The arrow just taken, flashing on the graph. */
  flash: { source: string; id: string } | null
  startedAt: number
  ended: boolean
  endedAt?: number
  /** Saved call id (the trace's), once the backend has a row for it. */
  savedId?: string
  /** Set when the call failed. The call surface shows the reason and a Retry. */
  error?: CallFailure
  /** Step renames made before the call started (see `renames`). */
  renameAt: number
  /** The record (GET /api/records id) the call is about, when the agent has inputs. */
  record?: string
  /** Voice, or Text with typed caller turns. Same draft, same compiler. */
  mode: CallMode
  /** Text calls: the agent has spoken and the caller's typed turn is next. */
  awaiting?: boolean
  /** Text calls: the caller line on its way to the agent. */
  sending?: string
  /** The test caller on the phone. */
  caller?: { id: string; name: string }
  /** A test caller's call, followed while it runs. It is simulated in the background: it locks nothing and can't be ended here. */
  watched?: boolean
  /** How that call went. */
  judged?: Judged | null
}

/** The last call's path, kept lit on the graph after hang-up until the next edit or call. Edges by stable id. */
export type LitPath = {
  agentId: string
  callId?: string
  /** When it was asked for, for a stored call: asked for again, it comes into view again. */
  at?: number
  renameAt: number
  /** The proposed change it is drawn on. Without: the draft. */
  proposalId?: string
  /** The call goes on: the step it is in. */
  live?: string
  steps: string[]
  edges: { source: string; id: string }[]
  /** For the chip: which call (absent for the call just made: "last call"), how long it ran and how it ended. */
  title?: string
  /** What it ran on, when that isn't what the draft is now: a version, or a draft. */
  ranOn?: number | 'draft'
  durationMs?: number
  outcome?: string | null
  endStep?: string | null
}

export type CallLine = { callId: string; event?: number; quote?: string }

export type Rename = { from: string; to: string }

/** A saved call's trace, with the rename count it maps today's step names from, and its row once it was fetched. */
export type SavedTrace = { trace: Trace; renameAt: number; row?: CallRow; /** The agent it ran on, when that is no version. */ config?: AgentDoc | null }

/** What the copilot panel knows about one agent. */
export type CopilotAgent = {
  status: 'loading' | 'ready' | 'error'
  error: string | null
  chats: Record<string, Chat>
  /** The chat on screen. Null: a new one, made when its first message is sent. */
  openChat: string | null
  proposals: Record<string, Proposal>
}
/** A chat's messages, in order. Apart from everything else, so streamed text re-renders one message. */
export type ChatLog = { status: 'loading' | 'ready' | 'error'; order: string[]; byId: Record<string, Item> }
/** Where a proposed change can be shown: each is a tab. */
export type Place = 'graph' | 'guidelines' | 'settings'
/** A proposed change shown instead of the draft, in every place it has something to show. */
export type Preview = { agentId: string; proposalId: string; /** The draft it was put on: what counts as changed is against this. */ base: AgentDoc; config: AgentDoc; edits: Proposal['edits']; /** The guidelines it results in, with their checks. */ lines: GuidelineLine[]; problems: ServerProblem[] }

export type State = {
  /** The agents list (GET /api/agents). Null until loaded. */
  list: AgentSummary[] | null
  listError: string | null
  /** Agents opened in this session, by id. */
  agents: Record<string, AgentRecord>
  /** Why an agent couldn't be opened. */
  loadError: Record<string, string>
  tools: Tool[]
  records: DataRecord[]
  /** The tool the Tools tab opens expanded ("See all tools" in a step). */
  toolsFocus: string | null
  /** Loading the mock records gave up (the backend never answered); the Test tab offers a retry. */
  recordsFailed: boolean
  /** Per agent, all its saved calls, those on proposed changes too, newest first. */
  calls: Record<string, CallRow[]>
  traces: Record<string, SavedTrace>
  /** A line to bring into view in an opened call: an event, or where somebody says something. */
  callLine: CallLine | null
  /** Ids asked for that the backend doesn't have. */
  noCall: Record<string, true>
  /** Per agent, where its Calls tab is: a list, a group or a call. */
  callsAt: Record<string, CallsAt>
  /** Per agent, its test callers. */
  /** The test callers of an agent, by its id. By a proposed change's id: with those written for it, and their calls to it. */
  seeds: Record<string, Seed[]>
  /** Per agent, its versions (loaded when the version list opens). */
  versions: Record<string, VersionSummary[]>
  route: Route
  /** The last page change takes the place of the one before it in the browser's history (a redirect). */
  replaceUrl: boolean
  sel: Selection
  /** Internal id of the hovered global transition. Its target step is highlighted. */
  hoverGlobal: string | null
  /**
   * Per agent, every step rename in order (undoing a rename adds the reverse). A call remembers how many had
   * happened when it started, and replays only the later ones, so a name reused since never captures its links.
   */
  renames: Record<string, Rename[]>
  call: LiveCall | null
  /** The call goes on, and the Test tab shows its list meanwhile. */
  callAway: boolean
  dialog: Dialog
  toast: string | null
  /** A whole-draft swap (restoring a version): the graph crossfades instead of animating each change. */
  swap: { agentId: string; at: number } | null
  /** The agent an Undo button in the toast applies to. */
  toastUndo: string | null
  /** A button on the toast that leads to what it is about. */
  toastLink: ToastLink | null
  /** A guideline to open and bring into view on its tab. */
  guidelineFocus: string | null
  /** The version to open on the Versions tab. */
  versionFocus: number | null
  /** The test caller to bring into view on the Test tab. */
  callerFocus: string | null
  /** The finding, or the guideline whose finding, to bring into view on the Findings tab. */
  findingFocus: string | null
  /** A step delete waiting on the one-line picker (several ways out, ends the call, or the start step). */
  pendingDelete: { agentId: string; step: string } | null
  lit: LitPath | null
  /** The step whose name field should take focus on mount (after an insert). */
  focusStep: string | null
  /** Call setup's Voice / Text switch. Voice is the default. */
  callMode: CallMode
  /** Per agent, the record the last call was about: call setup's "Call about" defaults to it. */
  lastRecord: Record<string, string>

  init: () => void
  /** Load the tools and the mock records, retrying while the backend is still starting. */
  loadRefs: () => Promise<void>
  loadList: () => Promise<void>
  /** 'gone': the backend has no such agent. */
  loadAgent: (id: string) => Promise<'ok' | 'gone' | 'failed'>
  /** Only nav.ts calls this. An agent that doesn't exist leads to the list, with a message. */
  /** `asLeft`: the page was left at this address, so its tabs come back in the order they had. */
  /** `along`: what else changes in the same moment, so both pages are drawn right while one turns into the other. */
  /** `popped`: back or forward, so the address is there already. `tab`: the one that was in front there, when that isn't in the address. */
  go: (r: Route, opts?: { replace?: boolean; asLeft?: boolean; popped?: boolean; tab?: TabId; along?: () => void }) => void
  /** Select on the graph and open its editor. `quiet`: only select. */
  select: (s: Selection, opts?: { quiet?: boolean }) => void
  setRecord: (agentId: string, record: string) => void
  setHoverGlobal: (id: string | null) => void
  setDialog: (d: Dialog) => void
  flashToast: (t: string, undoAgent?: string, link?: ToastLink) => void
  setPendingDelete: (p: { agentId: string; step: string } | null) => void

  update: (id: string, fn: (doc: AgentDoc) => void, coalesceKey?: string) => void
  undo: (id: string) => void
  redo: (id: string) => void
  /** The draft is as the last applied change left it, and nothing here can undo that: this was the draft before it. */
  undoableTo: (id: string, before: AgentDoc, after: AgentDoc) => void
  /** Write a pending autosave now. */
  flushDraft: (id: string) => Promise<void>
  /** Let the backend change the draft (`run`), with every edit saved before it and none during it, as one undo step. */
  applyToDraft: <T extends DraftResult & Partial<Saved>>(id: string, run: () => Promise<T>) => Promise<T | null>
  /** The stored draft is at this revision now: show it, unless it is ours or we have edits on their way. */
  draftMoved: (id: string, revision: number) => Promise<void>
  /** Make the draft the next version (or reuse the latest if nothing changed). The backend refuses a draft with errors. */
  saveVersion: (id: string) => Promise<{ n: number } | { error: string; problems?: ServerProblem[] }>
  loadVersions: (id: string) => Promise<void>
  /** Per agent, what is in the draft and in no version yet. */
  draftEdits: Record<string, DraftEdits>
  loadDraftEdits: (id: string) => Promise<void>
  /** Change a version's message. */
  rewordVersion: (id: string, n: number, message: string) => Promise<void>
  /** Put a whole version back: it becomes the newest one. Edits in no version yet get one of their own first. */
  restoreVersion: (id: string, n: number) => Promise<void>

  createAgent: (body: { mode: 'blank' | 'duplicate' | 'import'; name?: string; direction?: Direction; from_agent_id?: string; config?: unknown }) => Promise<string>
  renameAgent: (id: string, name: string) => Promise<void>
  deleteAgent: (id: string) => Promise<void>

  loadCalls: (id: string) => Promise<void>
  /** The search in a list of calls. */
  searchCalls: (id: string, q: string) => void
  loadTrace: (callId: string) => Promise<void>
  /** A step to bring into view on the graph (the step panel's Show on graph): pans only if it's off screen. */
  /** `close`: near enough to read it, whatever the zoom was. */
  reveal: { agentId: string; name: string; at: number; close?: boolean } | null
  setReveal: (agentId: string, name: string, close?: boolean) => void
  /** Bring an agent's whole graph into view (an applied change may have grown it anywhere). */
  fitGraph: { agentId: string; at: number } | null
  /** Light a saved call's path on the graph, like the last call's. False when the call or agent isn't there. */
  lightCall: (agentId: string, callId: string) => Promise<boolean>
  /** Their list, and again until none of them is on the phone. */
  loadSeeds: (id: string, proposalId?: string) => Promise<void>
  /** Have test callers call the draft, once each. All of them when none is named. */
  runSeeds: (agentId: string, seedIds?: string[]) => Promise<void>
  /** `key`: the agent or the proposed change whose list it is in. */
  putSeed: (key: string, seed: Seed) => void
  deleteSeed: (agentId: string, seedId: string) => Promise<void>

  /** `record`: the record to call about. Agents with inputs default to the last record used. */
  startCall: (id: string, record?: string) => Promise<void>
  hangUp: () => Promise<void>
  /** Text calls: the caller's typed turn. */
  sendText: (text: string) => Promise<void>
  setCallMode: (m: CallMode) => void
  /** Back to the Test tab's list. A running call goes on. */
  closeCall: () => void
  backToCall: () => void
  /** Follow a test caller's call as it runs. */
  watchCaller: (agentId: string, seedId: string) => Promise<void>

  /** Per agent, its guideline lines with what their checks say (loaded by the Guidelines tab). */
  guidelines: Record<string, GuidelineLine[]>
  findings: Record<string, FindingsPage>
  /** The agent whose calls are being checked against its guidelines. */
  checking: string | null
  loadGuidelines: (id: string) => Promise<void>
  /** What the clinic sent, per agent, as given. */
  notes: Record<string, NoteRow[]>
  loadNotes: (id: string) => Promise<void>
  addNote: (id: string, note: NewNote) => Promise<NoteRow | null>
  loadFindings: (id: string) => Promise<void>
  checkCalls: (id: string) => Promise<void>
  setFinding: (id: string, findingId: string, status: 'open' | 'resolved' | 'dismissed') => Promise<boolean>
  putFinding: (id: string, f: Finding) => void
  /** Open a chat on a finding, and let the copilot look into it. */
  investigate: (id: string, f: Pick<Finding, 'id' | 'title'>) => Promise<void>
  /** The copilot reads calls and says whether they keep this guideline, in a chat of its own. */
  checkGuideline: (id: string, line: GuidelineLine) => Promise<void>

  /** The copilot on the left, remembered in this browser. */
  copilotOpen: boolean
  /** The tabs on the right are hidden: the chat has the whole width. */
  dockHidden: boolean
  setDockHidden: (hidden: boolean) => void
  copilot: Record<string, CopilotAgent>
  chatLogs: Record<string, ChatLog>
  copilotModels: { default: string; models: CopilotModel[] } | null
  /** The model picked last: new chats start with it. */
  copilotModel: string | null
  preview: Preview | null
  /** The tabs in view: the front one of each group (kept by the dock). */
  shownTabs: string[]
  /** The change being applied right now. */
  applying: string | null
  setCopilotOpen: (open: boolean) => void
  /** Load an agent's chats and follow what the copilot does. Returns a function that stops following. */
  connectCopilot: (agentId: string) => () => void
  /** Its changes as they are now, while the copilot is closed and nothing says so by itself. */
  loadChanges: (agentId: string) => Promise<void>
  /** Null starts a new chat. */
  openChat: (agentId: string, chatId: string | null) => void
  /** `proposalId`: asks for that change to be redone. False when it wasn't sent. */
  /** `notes` are saved with the agent first, then named in the message. */
  sendChat: (agentId: string, text: string, proposalId?: string, notes?: NewNote[]) => Promise<boolean>
  /** The first message about a new agent: makes the agent, then sends it. Null when it wasn't sent, and then there is no agent. */
  startAgent: (a: { name?: string; direction: Direction; text: string; notes: NewNote[] }) => Promise<string | null>
  stopChat: (chatId: string) => Promise<void>
  deleteChat: (agentId: string, chatId: string) => Promise<void>
  loadCopilotModels: () => void
  /** No agent yet: for the chat to come. */
  setChatModel: (agentId: string | null, model: string) => Promise<void>
  /** Bring up the tab a change shows on, and show it there. `on`: by default the first place it has something in. */
  showPreview: (agentId: string, proposalId: string, on?: Place) => Promise<void>
  /** By the user: it doesn't come back by itself. */
  hidePreview: () => void
  dropPreview: () => void
  /** A change that just came, or came back with its chat: ready in its place, no tab moves. */
  offerPreview: (agentId: string, proposalId: string) => void
  /** The draft changed under the preview: put the change on it again. */
  refreshPreview: (agentId: string) => Promise<void>
  /** `keep`: its guideline check and caller too. `accept`: what was skipped or failed, as the user saw it. */
  applyProposal: (agentId: string, proposalId: string, body: { keep: boolean; accept: Accepted[] }) => Promise<void>
  /** Resolves once the user's edits to a proposed change are saved. False: they weren't. */
  editsSaved: () => Promise<boolean>
  /** The user's own edits to a proposed change. False: not saved, and the toast says why. */
  editProposal: (agentId: string, proposalId: string, ops: Op[]) => Promise<boolean>
  /** Put back the draft from before a change that was applied. It makes a version too. */
  undoProposal: (agentId: string, proposalId: string) => Promise<void>
  discardProposal: (agentId: string, proposalId: string) => Promise<void>
  /** Run a change's test calls. Nothing else starts them. */
  testProposal: (agentId: string, proposalId: string) => Promise<void>
  stopTest: (agentId: string, proposalId: string) => Promise<void>
}

/** What a slice is built from: zustand's own set and get, over the whole state. */
export type SetState = (patch: Partial<State> | ((s: State) => Partial<State>)) => void
export type GetState = () => State
