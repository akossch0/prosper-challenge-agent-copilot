// The scripted copilot: the endpoints and the event stream of the real one, played in the browser.
// It knows one story, a moved appointment on the Clinic Scheduler, and starts with one chat per state of the change
// card. Applying a change writes the real draft and makes a version through the real API.
//
// What a typed message does: "fail" in it proposes a change that fails the graph check, "problem" one whose test calls
// find a problem, "read" has calls read side by side ("background": while it goes on), anything else plays the full path.
// localStorage "prosper.copilot.pace" scales every pause (the tests use 0.02).

import { api, ApiError } from '../api'
import { clone, humanize, stableJson } from '../logic'
import { useStore } from '../store'
import type { AgentDoc } from '../types'
import type { CopilotApi } from './api'
import { accepted, stillIn } from './checks'
import { applyOps, BROKEN, checksOf, clashesOf, editsBetween, ESTIMATE, EVERYWHERE, FOLLOW_UP, FOUND, gateAt, MOVE, PROMPT_ONLY, RESTORE, STEP, totalOf, type Script } from './fakeChange'
import type { Accepted, Chat, CopilotEvent, Gate, Item, Proposal, ProposalFull, Refs, Run, SeedRuns, Subagent, ToolItem } from './types'

// ---- plumbing ----

let n = 0
const uid = (p: string) => `${p}_${(++n).toString(36)}`
const now = () => new Date().toISOString()
const pace = () => Number(localStorage.getItem('prosper.copilot.pace') ?? 1)
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms * pace()))

/** `base`: the draft it was made on. `tested`: the draft its calls ran on. `before` and `after`: of an applied one.
 *  `example`: only shown as applied, the draft never had it. `out`: undone. `sent`: how it last went out. */
type Held = Omit<Proposal, 'edits' | 'checks' | 'undo' | 'in_draft'> & { script: Script; base: AgentDoc; before?: AgentDoc; after?: AgentDoc; tested: AgentDoc | null; example?: boolean; out?: boolean; sent?: string }
type World = {
  agentId: string
  chats: Map<string, Chat>
  items: Map<string, Item[]>
  proposals: Map<string, Held>
  /** What was just saved, until the editor has it. */
  saved: AgentDoc | null
  log: CopilotEvent[]
  listeners: Set<(e: CopilotEvent) => void>
}
const worlds = new Map<string, World>()
const STREAM = 's_fake'

type EventBody = CopilotEvent extends infer E ? (E extends CopilotEvent ? Omit<E, 'seq' | 'at' | 'agent_id'> : never) : never
function emit(w: World, body: EventBody) {
  const e = { seq: w.log.length + 1, at: now(), agent_id: w.agentId, ...structuredClone(body) } as CopilotEvent
  w.log.push(e)
  for (const f of w.listeners) f(e)
}

const chatWorld = (id: string) => [...worlds.values()].find((w) => w.chats.has(id))
const proposalWorld = (id: string) => [...worlds.values()].find((w) => w.proposals.has(id))
const need = <T,>(x: T | undefined): T => {
  if (!x) throw new ApiError(404, 'Not found', 'Not found')
  return x
}
const refuse = (code: string, message: string) => new ApiError(409, { code, message }, message)
const draftOf = (agentId: string) => worlds.get(agentId)?.saved ?? useStore.getState().agents[agentId]?.draft
const isOpen = (p: Held) => p.state === 'building' || p.state === 'checking' || p.state === 'ready'

/** As the backend would send it: with its rows, its checks and whether it can be undone. */
function view(p: Held): Proposal {
  const { script, base, before, after, tested: _t, example, out, sent: _s, ...rest } = p
  const cur = draftOf(p.agent_id)
  const from = before ?? (isOpen(p) && !p.clashes.length && cur ? cur : base)
  const latest = useStore.getState().agents[p.agent_id]?.latest?.n ?? 0
  const applied = p.state === 'applied' && !out
  return structuredClone({
    ...rest,
    edits: editsBetween(from, after ?? applyOps(from, p.ops)),
    checks: p.state === 'building' ? [] : checksOf(script, p.gate),
    undo: applied && (example || (p.version && latest <= p.version)) ? { to: (p.version ?? 2) - 1 } : null,
    in_draft: p.state === 'applied' ? !out && (example || stillIn(rest as Proposal, cur)) : null,
  })
}

// ---- items, runs and proposals ----

const REFS: Refs = { call_ids: [], step_ids: [], transition_ids: [], rule_ids: [], proposal_id: null }

function addItem(w: World, chatId: string, item: Record<string, unknown>, silent = false): Item {
  const list = w.items.get(chatId)!
  const it = { id: uid('i'), chat_id: chatId, run_id: null, order: list.length + 1, at: now(), ...item } as unknown as Item
  list.push(it)
  if (!silent) emit(w, { type: 'item.started', chat_id: chatId, item: it })
  return it
}
function setItem(w: World, it: Item, patch: Record<string, unknown>, type: 'item.completed' | 'item.updated' = 'item.completed') {
  Object.assign(it, patch)
  emit(w, { type, chat_id: it.chat_id, item: it })
}
function setChat(w: World, id: string, patch: Partial<Chat>) {
  const c = w.chats.get(id)
  if (!c) return
  Object.assign(c, patch, { updated_at: now() })
  emit(w, { type: 'chat.updated', chat_id: id, chat: c })
}
function send(w: World, p: Held) {
  const proposal = view(p)
  p.sent = stableJson(proposal)
  emit(w, { type: 'proposal.updated', chat_id: p.chat_id, proposal })
}
function setProposal(w: World, id: string, patch: Partial<Held>) {
  const p = w.proposals.get(id)
  if (!p) return
  Object.assign(p, patch, { updated_at: now() })
  send(w, p)
}

function makeProposal(w: World, chatId: string, script: Script, o: { state: Proposal['state']; base: AgentDoc; gate?: Gate | null; restores?: number }): Held {
  const p: Held = {
    id: uid('p'),
    agent_id: w.agentId,
    chat_id: chatId,
    kind: o.restores ? 'restore' : 'change',
    title: script.title,
    why: script.why,
    effect: '',
    aim: `${script.aim}.`,
    trade_off: script.risk,
    state: o.state,
    clashes: [],
    replaced_by: null,
    changes_your_edits: [],
    base_revision: 0,
    depends_on: null,
    ops: script.ops,
    op_lines: [],
    restores: o.restores ?? null,
    version: null,
    evidence: [{ call_id: BROKEN[0], seq: 21, note: 'Confirmed the move while the Wednesday appointment was still booked' }],
    gate: o.gate ?? null,
    estimate: o.restores ? null : ESTIMATE,
    guidelines: [],
    uncovered: [],
    keeps: null,
    record: null,
    applied_revision: null,
    created_at: now(),
    updated_at: now(),
    script,
    base: clone(o.base),
    tested: o.gate && o.gate.calls !== 'not_run' ? clone(o.base) : null,
  }
  w.proposals.set(p.id, p)
  return p
}

/** Which run of the test calls counts: a newer one, a stop or a decision ends the older. */
const gateRuns = new Map<string, number>()
async function runCalls(w: World, id: string) {
  const mine = (gateRuns.get(id) ?? 0) + 1
  gateRuns.set(id, mine)
  for (let done = 0; ; done++) {
    const p = w.proposals.get(id)
    if (gateRuns.get(id) !== mine || p?.state !== 'checking') return
    const over = done === totalOf(p.script.bad)
    setProposal(w, id, { gate: gateAt(done, p.script.bad), ...(over ? { state: 'ready' } : {}) })
    if (over) break
    await wait(done === 0 ? 700 : 1100)
  }
  refresh(w)
}

/** The calls made so far stay, no more are started. */
function stopCalls(w: World, id: string) {
  const p = w.proposals.get(id)
  if (p?.state !== 'checking' || !p.gate) return
  gateRuns.set(id, (gateRuns.get(id) ?? 0) + 1)
  const hungUp = (r: SeedRuns | null) => r && { ...r, running: 0 }
  setProposal(w, id, { state: 'ready', gate: { ...p.gate, calls: 'stopped', seeds: p.gate.seeds.map((x) => ({ ...x, before: hungUp(x.before), after: hungUp(x.after) })) } })
}

/** The rows, the free checks and the clashes follow the draft. */
function refresh(w: World) {
  const cur = draftOf(w.agentId)
  if (!cur) return
  for (const p of w.proposals.values()) {
    if (p.state === 'ready' || p.state === 'checking') {
      p.clashes = clashesOf(p.base, cur, p.ops)
      if (p.gate) p.gate = { ...p.gate, calls_on_older_draft: !!p.tested && stableJson(p.tested) !== stableJson(cur) }
    }
    if (stableJson(view(p)) !== p.sent) send(w, p)
  }
}

// ---- calls read side by side ----

const ASKED = 'Does the caller still have the old appointment at the end of the call?'
const NAMES: [string, string][] = [['James Okafor', '099'], ['Linda Alvarez', '018'], ['Robert Kim', '024'], ['Priya Natarajan', '011'], ['James Okafor', '025'], ['Robert Kim', '104'], ['Robert Kim', '085'], ['James Okafor', '032']]
const FOUND_BY = [
  { found: 'Yes. Friday was booked, and Wednesday was never cancelled. He was told the move is done.', quote: "That's right, his visit is now on Friday at 1:30 PM, so he only needs to come in on Friday. Goodbye." },
  { found: 'Yes. She hung up right after the new time was booked. The old one is still there.', quote: "That's right, Tuesday, December 15, at 11 in the morning, with Dr. Chen." },
]
const reader = (i: number, status: Subagent['status']): Subagent => {
  const [title, number] = NAMES[i]
  const kept = i < FOUND_BY.length
  const answer = status === 'done' ? { label: kept ? 'Has two' : 'Moved', found: 'No. The old one was cancelled.', quote: null, counts: kept, ...(kept ? FOUND_BY[i] : {}) } : { label: null, found: status === 'failed' ? 'Could not be read' : null, quote: null, counts: null }
  return { id: `s${i + 1}`, title, call_id: `clinic_scheduler-${number}`, number: Number(number), status, started_at: status === 'waiting' ? null : now(), ended_at: status === 'waiting' || status === 'running' ? null : now(), asked: ASKED, ...answer }
}
const readers = (status: (i: number) => Subagent['status']) => NAMES.map((_, i) => reader(i, status(i)))
/** The line of what they do, and what it says at the end. */
const reading = (subagents: Subagent[], background = false) => ({ type: 'tool', tool: 'ask_subagents', title: `Reading ${NAMES.length} calls`, status: 'running', summary: null, refs: REFS, input: {}, output: null, background, subagents })
function readingOver(subagents: Subagent[]) {
  const done = subagents.filter((x) => x.status === 'done')
  return { title: `Read ${done.length === subagents.length ? '' : `${done.length} of `}${subagents.length} calls`, status: 'ok', summary: `${done.filter((x) => x.counts).length} kept two appointments`, subagents }
}
/** Those still at it stop where they are. */
const cutShort = (it: ToolItem) => readingOver(it.subagents!.map((x) => (x.status === 'done' || x.status === 'failed' ? x : { ...x, status: 'stopped', ended_at: now() })))

// ---- a turn ----

class Stopped extends Error {}
const running = new Map<string, { stopped: boolean }>()
const goingOn = (it: Item) => (it.type === 'tool' && it.status === 'running') || (it.type === 'text' && it.status === 'streaming')

/** Ends the turn: what was still going on ends as stopped. */
function stopTurn(w: World, chatId: string) {
  for (const it of w.items.get(chatId)!.filter(goingOn)) setItem(w, it, it.type !== 'tool' ? { status: 'done' } : it.subagents ? cutShort(it) : { status: 'failed', summary: 'Stopped' })
  for (const p of w.proposals.values()) if (p.chat_id === chatId && p.state === 'building') setProposal(w, p.id, { state: 'discarded' })
  addItem(w, chatId, { type: 'notice', code: 'stopped', text: 'Stopped.' })
}
function endRun(w: World, chatId: string, status: Run['status']) {
  const chat = w.chats.get(chatId)!
  const run = { ...chat.run!, status, ended_at: now() }
  running.delete(chatId)
  const u = chat.usage
  emit(w, { type: 'run.ended', chat_id: chatId, run })
  setChat(w, chatId, { run, usage: { ...u, input_tokens: u.input_tokens + 41200, cached_tokens: u.cached_tokens + 30100, output_tokens: u.output_tokens + 2100, cost_usd: Number(((u.cost_usd ?? 0) + 0.21).toFixed(2)) } })
}

async function play(w: World, chatId: string, text: string, about?: string) {
  const token = { stopped: false }
  running.set(chatId, token)
  const run: Run = { id: uid('r'), status: 'running', started_at: now(), ended_at: null, tool_calls: 0, error: null }
  emit(w, { type: 'run.started', chat_id: chatId, run })
  setChat(w, chatId, { run })
  const pause = async (ms: number) => {
    await wait(ms)
    if (token.stopped || !w.chats.has(chatId)) throw new Stopped()
  }
  const say = async (t: string) => {
    const it = addItem(w, chatId, { type: 'text', text: '', status: 'streaming', run_id: run.id })
    for (const word of t.split(/(?<= )/)) {
      ;(it as { text: string }).text += word
      emit(w, { type: 'item.delta', chat_id: chatId, item_id: it.id, text: word })
      await pause(28)
    }
    setItem(w, it, { status: 'done' })
  }
  const tool = async (t: { tool: string; title: string; summary: string; ms: number; refs?: Partial<Refs>; input?: unknown; output?: string; during?: () => void }) => {
    run.tool_calls++
    const it = addItem(w, chatId, { type: 'tool', tool: t.tool, title: t.title, status: 'running', summary: null, refs: REFS, input: t.input ?? {}, output: null, run_id: run.id })
    t.during?.()
    await pause(t.ms)
    setItem(w, it, { status: 'ok', summary: t.summary, refs: { ...REFS, ...t.refs }, output: t.output ?? t.summary })
  }
  const propose = async (script: Script, replaces?: Held) => {
    const p = makeProposal(w, chatId, { ...script }, { state: 'building', base: clone(draftOf(w.agentId)!) })
    p.ops = []
    // The change grows on the graph while it is written.
    await tool({
      tool: 'propose',
      title: 'Write the change',
      summary: p.title,
      ms: 1500,
      refs: { proposal_id: p.id },
      during: () => script.ops.forEach((_, i) => setTimeout(() => p.state === 'building' && setProposal(w, p.id, { ops: script.ops.slice(0, i + 1) }), ((i + 1) * 1300 * pace()) / script.ops.length)),
    })
    setProposal(w, p.id, { ops: script.ops, state: 'ready', gate: gateAt(null, script.bad) })
    if (replaces) setProposal(w, replaces.id, { state: 'replaced', replaced_by: p.id })
    refresh(w)
  }
  const readCalls = async (background: boolean) => {
    const it = addItem(w, chatId, { ...reading(readers(() => 'running'), background), run_id: run.id }) as ToolItem
    const work = async () => {
      for (const i of [2, 0, 4, 3, 1, 6, 5, 7]) {
        await pause(900)
        setItem(w, it, { subagents: it.subagents!.map((x, k) => (k === i ? { ...reader(k, 'done'), started_at: x.started_at } : x)) }, 'item.updated')
      }
      setItem(w, it, readingOver(it.subagents!))
    }
    const all = work()
    if (!background) return all
    // Stopped, it ends here as well.
    all.catch(() => {})
    await say('While they are read, I will look at what the step says.')
    await tool({ tool: 'read_step', title: 'Read Pick slot', summary: 'The cancellation is one line at the end of a long instruction', ms: 2500, refs: { step_ids: [STEP.pick] } })
    await all
  }
  try {
    const doc = draftOf(w.agentId)
    await pause(600)
    if (!doc?.nodes.some((s) => s.id === STEP.pick)) await say('This is the scripted copilot, and its one story is about the Clinic Scheduler. Open that agent and ask me there.')
    else await turn(doc)
    endRun(w, chatId, 'done')
  } catch (e) {
    if (!(e instanceof Stopped)) throw e
    if (!w.chats.has(chatId)) return
    stopTurn(w, chatId)
    endRun(w, chatId, 'stopped')
  }

  async function turn(doc: AgentDoc) {
    const old = about ? w.proposals.get(about) : undefined
    if (old) {
      const clash = old.clashes.map((c) => humanize(c.name))
      const calls = old.script.bad === 'calls'
      await say(clash.length ? `You edited ${clash.join(' and ')} after I wrote this. I'll keep your edit and fit the change around it.` : calls ? 'The new step is reached too early. I will only offer it once the patient is found.' : 'The instruction alone did not hold: the agent can still confirm without cancelling. I will give moves their own step, so the graph decides.')
      await tool({ tool: 'read_step', title: `Read ${clash[0] ?? 'Pick slot'}`, summary: clash.length ? 'Your wording stays as it is' : 'Moves and new bookings share this step', ms: 900, refs: { step_ids: [STEP.pick] } })
      return propose(old.script.bad === 'graph' ? MOVE : { ...old.script, bad: null }, old)
    }
    if (/^Fix /.test(text)) {
      await say('The agent asks for the birthday once and goes on. I will have it ask again first.')
      return propose(FOLLOW_UP)
    }
    if (/\bread\b/i.test(text)) {
      await readCalls(/background/i.test(text))
      return say('Two did. James Okafor and Linda Alvarez were told their appointment moved, and the old one is still booked.')
    }
    if (doc.nodes.some((s) => s.id === STEP.move)) return say('Your draft already has this change. Undo it, or press **Start over** at the top of this panel, then ask me again.')
    const weak = /\bfail/i.test(text)
    await say('I will start with the call, then see how many others went the same way.')
    await tool({
      tool: 'read_call',
      title: 'Read call 099',
      summary: 'Moved to Friday. The Wednesday appointment stayed booked.',
      ms: 1100,
      refs: { call_ids: [BROKEN[0]] },
      input: { call_id: BROKEN[0] },
      output: 'agent   Friday, December 4 at 1:30 PM is booked for James.\ntool    book_appointment ok\ntool    cancel_appointment not called\nended   confirm',
    })
    await tool({ tool: 'search_calls', title: 'Searched 200 calls for moved appointments', summary: '6 of 22 kept the old appointment', ms: 1400, refs: { call_ids: BROKEN }, input: { reached: 'find_existing_for_reschedule', booked: true, cancelled: false } })
    await tool({ tool: 'read_step', title: 'Read Pick slot', summary: 'The cancellation is one line at the end of a long instruction', ms: 700, refs: { step_ids: [STEP.pick] }, output: doc.nodes.find((s) => s.id === STEP.pick)!.task_messages[0].content })
    await say(
      "**6 of 22 callers who moved an appointment now have two.** The agent books the new time in Pick slot and goes straight to the goodbye. Cancelling the old one is only a sentence in that step's instructions, and nothing stops the agent from skipping it.\n\nNew bookings go through the same step, so I would rather not make it stricter for everyone. " +
        (weak ? 'I will try the smallest change first: a clearer instruction.' : 'I will give moves a step of their own that can only be left once the old appointment is cancelled.'),
    )
    await propose(weak ? PROMPT_ONLY : { ...MOVE, bad: /\bproblem/i.test(text) ? 'calls' : null })
    if (!weak) await say('I also wrote the guideline down, so later changes are checked against it.')
  }
}

/** How a change stands as it is applied. */
function recordOf(p: Held): Proposal['record'] {
  const g = p.gate!
  const after = g.seeds.flatMap((x) => (x.after ? [x.after] : []))
  return {
    proposal_id: p.id,
    title: p.title,
    why: p.why,
    chat_id: p.chat_id,
    finding_id: null,
    call_ids: p.evidence.map((e) => e.call_id),
    guideline: null,
    graph: g.graph,
    calls: g.calls,
    calls_on_older_draft: g.calls_on_older_draft,
    passed: after.reduce((k, r) => k + r.passed, 0),
    runs: after.reduce((k, r) => k + r.runs, 0),
    reasons: g.reasons,
    accepted: accepted(g, p.estimate),
    kept: null,
    applied_at: now(),
  }
}

// ---- one chat per state ----

const newChat = (agentId: string, title: string, model = 'openai:gpt-6.2-sol'): Chat => ({
  id: uid('c'),
  agent_id: agentId,
  title,
  pinned: false,
  model,
  created_at: now(),
  updated_at: now(),
  run: null,
  usage: { input_tokens: 0, cached_tokens: 0, output_tokens: 0, cost_usd: null, simulation_cost_usd: null },
})

function seed(w: World) {
  const doc = draftOf(w.agentId)
  if (!doc?.nodes.some((s) => s.id === STEP.pick)) return
  const story = (title: string, make: (chatId: string) => Held | null) => {
    const c = newChat(w.agentId, title)
    c.usage = { input_tokens: 41200, cached_tokens: 30100, output_tokens: 2100, cost_usd: 0.21, simulation_cost_usd: 0.76 }
    w.chats.set(c.id, c)
    w.items.set(c.id, [])
    const add = (i: Record<string, unknown>) => addItem(w, c.id, i, true)
    const line = (tool: string, t: string, summary: string, refs: Partial<Refs>) => add({ type: 'tool', tool, title: t, status: 'ok', summary, refs: { ...REFS, ...refs }, input: {}, output: summary })
    add({ type: 'user', text: 'Callers who move an appointment end up with two. See call 099.' })
    line('read_call', 'Read call 099', 'Moved to Friday. The Wednesday appointment stayed booked.', { call_ids: [BROKEN[0]] })
    line('search_calls', 'Searched 200 calls for moved appointments', '6 of 22 kept the old appointment', { call_ids: BROKEN })
    add({ type: 'text', status: 'done', text: '**6 of 22 callers who moved an appointment now have two.** Nothing stops the agent from confirming before the old one is cancelled.' })
    const p = make(c.id)
    if (p) line('propose', 'Write the change', p.title, { proposal_id: p.id })
    return c
  }
  // As if the draft had been different when the change was made.
  const earlier = (f: (d: AgentDoc) => void) => {
    const d = clone(doc)
    f(d)
    return d
  }
  const add = (c: string, item: Record<string, unknown>) => addItem(w, c, item, true)
  const P = (c: string, script: Script = MOVE, o: Partial<Parameters<typeof makeProposal>[3]> = {}) => makeProposal(w, c, script, { state: 'ready', base: doc, gate: gateAt(null, script.bad), ...o })
  const pass = gateAt(99, null)
  const problem: Script = { ...MOVE, bad: 'calls' }
  const ended = (title: string, ...items: Record<string, unknown>[]) => story(title, (c) => (items.forEach((i) => add(c, i)), null))
  const answer = { type: 'text', status: 'done', text: 'Two did. James Okafor and Linda Alvarez were told their appointment moved, and the old one is still booked.' }

  ended('State: model error', { type: 'notice', code: 'error', text: "The model didn't answer." })
  ended('State: limit reached', { type: 'notice', code: 'limit', text: 'Stopped: 40 tool calls used up.' })
  ended('State: stopped by you', { type: 'notice', code: 'stopped', text: 'Stopped.' })
  ended('State: your edit says the opposite', { type: 'text', status: 'done', text: 'You told Pick slot to leave the old appointment for the front desk to cancel. My change cancels it during the call. Which do you want?\n\n1. Cancel it during the call\n2. Leave it for the front desk' })
  ended('State: calls read, stopped', { ...reading([]), ...cutShort({ subagents: readers((i) => (i < 5 ? 'done' : 'running')) } as ToolItem) }, { type: 'notice', code: 'stopped', text: 'Stopped.' })
  ended('State: calls read, one failed', { ...reading([]), ...readingOver(readers((i) => (i === 3 ? 'failed' : 'done'))) }, { type: 'text', status: 'done', text: 'Two did, in the 7 calls I could read. Call 011 is missing.' })
  ended('State: calls read', { ...reading([]), ...readingOver(readers(() => 'done')) }, answer)
  story('State: changes what you edited', (c) => {
    const p = P(c, MOVE, { gate: pass })
    p.changes_your_edits = [{ kind: 'transition', id: FOUND, name: 'appointment_found', field: 'target', text: 'This changes where appointment_found goes, which you just edited.' }]
    return p
  })
  story('State: revised', (c) => {
    const a = P(c, PROMPT_ONLY, { state: 'replaced' })
    add(c, { type: 'tool', tool: 'propose', title: 'Write the change', status: 'ok', summary: a.title, refs: { ...REFS, proposal_id: a.id }, input: {}, output: '' })
    const b = P(c, MOVE, { gate: pass })
    a.replaced_by = b.id
    return b
  })
  story('State: discarded', (c) => P(c, MOVE, { state: 'discarded', gate: pass }))
  const applied = (c: string, script: Script, gate: Gate) => {
    const p = P(c, script, { state: 'applied', gate })
    Object.assign(p, { example: true, version: 2, before: clone(doc), after: applyOps(doc, script.ops), record: recordOf(p) })
    return p
  }
  story('State: applied, then undone', (c) => Object.assign(applied(c, MOVE, pass), { out: true }))
  story('State: applied with a known problem', (c) => applied(c, problem, gateAt(99, 'calls')))
  story('State: applied without test calls', (c) => applied(c, MOVE, gateAt(null, null)))
  story('State: applied', (c) => applied(c, MOVE, pass))
  story('State: clashes with your edit', (c) => P(c, MOVE, { gate: pass, base: earlier((d) => void (d.nodes.find((s) => s.id === STEP.pick)!.task_messages[0].content += ' Keep it short.')) }))
  story('State: test calls on an older draft', (c) => P(c, MOVE, { gate: pass, base: earlier((d) => void (d.persona += ' ')) }))
  story('State: back to a version', (c) => P(c, RESTORE, { restores: 1 }))
  story('State: changes everything', (c) => P(c, EVERYWHERE))
  story('State: graph check failed', (c) => P(c, PROMPT_ONLY))
  story('State: a problem in the test calls', (c) => P(c, problem, { gate: gateAt(99, 'calls') }))
  story('State: test calls stopped', (c) => P(c, MOVE, { gate: { ...gateAt(6, null), calls: 'stopped' } }))
  story('State: test calls running', (c) => P(c, MOVE, { state: 'checking', gate: gateAt(7, null) }))
  story('State: test calls passed', (c) => P(c, MOVE, { gate: pass }))
  story('State: not tested yet', (c) => P(c))
}

function world(agentId: string): World {
  let w = worlds.get(agentId)
  if (!w) {
    w = { agentId, chats: new Map(), items: new Map(), proposals: new Map(), saved: null, log: [], listeners: new Set() }
    worlds.set(agentId, w)
    seed(w)
    refresh(w)
    w.log.length = 0
    const mine = w
    useStore.subscribe((s, prev) => {
      const [a, b] = [s.agents[agentId], prev.agents[agentId]]
      if (worlds.get(agentId) !== mine || (a?.draft === b?.draft && a?.latest === b?.latest)) return
      if (a?.draft !== b?.draft) mine.saved = null
      setTimeout(() => refresh(mine))
    })
  }
  return w
}

/** Replaces the draft and makes a version of it, the draft's own unsaved edits first. */
async function save(w: World, change: (d: AgentDoc) => AgentDoc, message: string) {
  const { draft } = await api.agent(w.agentId)
  const first = await api.createVersion(w.agentId)
  const res = await api.saveDraft(w.agentId, change(draft.config), draft.revision)
  const { version } = await api.createVersion(w.agentId, message)
  w.saved = res.draft.config
  return { res: { ...res, version, saved_before: first.created ? first.version.number : null, version_skipped: null }, before: draft.config, version: version.number }
}

/** Back to version 1 of the agent and the starting chats. Only the scripted copilot has this. */
export async function startOver(agentId: string) {
  await useStore.getState().restoreVersion(agentId, 1)
  await useStore.getState().flushDraft(agentId)
  const listeners = worlds.get(agentId)?.listeners
  worlds.delete(agentId)
  const w = world(agentId)
  if (listeners) w.listeners = listeners
  emit(w, { type: 'reset', chat_id: null })
}

// ---- the endpoints ----

export const fakeCopilot: CopilotApi = {
  models: async () => ({
    default: 'openai:gpt-6.2-sol',
    models: [
      { id: 'openai:gpt-6.2-sol', label: 'GPT-6.2 Sol' },
      { id: 'openai:gpt-6.1-terra', label: 'GPT-6.1 Terra' },
      { id: 'anthropic:claude-opus-5-5', label: 'Claude Opus 5.5' },
    ],
  }),
  snapshot: async (agentId) => {
    const w = world(agentId)
    return structuredClone({ stream: { id: STREAM, seq: w.log.length }, chats: [...w.chats.values()].reverse(), proposals: [...w.proposals.values()].map(view), draft_revision: 0 })
  },
  stream: (agentId, from, onEvent) => {
    const w = world(agentId)
    for (const e of w.log.slice(from.seq)) onEvent(e)
    w.listeners.add(onEvent)
    return () => void w.listeners.delete(onEvent)
  },
  createChat: async (agentId, body) => {
    const w = world(agentId)
    const c = newChat(agentId, body.title ?? 'New chat', body.model)
    w.chats.set(c.id, c)
    w.items.set(c.id, [])
    emit(w, { type: 'chat.updated', chat_id: c.id, chat: c })
    return structuredClone(c)
  },
  chat: async (id) => {
    const w = need(chatWorld(id))
    return structuredClone({ chat: w.chats.get(id)!, items: w.items.get(id)!, proposals: [...w.proposals.values()].filter((p) => p.chat_id === id).map(view), stream: { id: STREAM, seq: w.log.length } })
  },
  updateChat: async (id, body) => {
    const w = need(chatWorld(id))
    setChat(w, id, body)
    return structuredClone(w.chats.get(id)!)
  },
  deleteChat: async (id) => {
    const w = need(chatWorld(id))
    const t = running.get(id)
    if (t) t.stopped = true
    w.chats.delete(id)
    w.items.delete(id)
    for (const p of [...w.proposals.values()]) if (p.chat_id === id) w.proposals.delete(p.id)
    emit(w, { type: 'chat.deleted', chat_id: id })
  },
  send: async (id, { text, proposal_id, note_ids }) => {
    const w = need(chatWorld(id))
    if (running.has(id)) throw refuse('run_active', 'The copilot is still working in this chat.')
    const notes = note_ids?.length ? (await api.notes(w.agentId)).filter((n) => note_ids.includes(n.id)) : []
    const it = addItem(w, id, { type: 'user', text, proposal_id: proposal_id ?? null, notes })
    if (w.chats.get(id)!.title === 'New chat') setChat(w, id, { title: text.length > 40 ? `${text.slice(0, 40).trimEnd()}…` : text })
    void play(w, id, text, proposal_id)
    return { run_id: 'r', item_id: it.id }
  },
  investigate: null,
  checkGuideline: null,
  stop: async (id) => {
    const t = running.get(id)
    if (t) t.stopped = true
    return { stopped: !!t }
  },
  proposal: async (id) => {
    const w = need(proposalWorld(id))
    const p = w.proposals.get(id)!
    const v = view(p)
    const base = p.before ?? (isOpen(p) ? draftOf(w.agentId)! : p.base)
    const config = p.after ?? (p.clashes.length ? null : applyOps(base, p.ops))
    const known = useStore.getState().guidelines[w.agentId] ?? []
    const lines = config?.guidelines.map((g) => ({ ...(known.find((l) => l.id === g.id) ?? { status: null, summary: '', broken_calls: [], checks: [], covered: false }), id: g.id, text: g.text }))
    return { ...v, base, before: p.before ?? null, config, lines, problems: [] } satisfies ProposalFull
  },
  editProposal: async (id, ops) => {
    const w = need(proposalWorld(id))
    const p = w.proposals.get(id)!
    if (p.state !== 'ready') throw refuse('not_ready', "This change can't be edited now.")
    setProposal(w, id, { ops: [...p.ops, ...ops], tested: p.tested && applyOps(p.tested, ops) })
    refresh(w)
    return view(p)
  },
  apply: async (id, { accept }) => {
    const w = need(proposalWorld(id))
    refresh(w)
    stopCalls(w, id)
    const p = w.proposals.get(id)!
    if (p.state !== 'ready') throw refuse('not_ready', "This change can't be applied right now.")
    if (p.clashes.length) throw refuse('clash', 'This change no longer fits your draft.')
    const missing = accepted(p.gate, p.estimate).filter((x: Accepted) => !accept.includes(x))
    if (missing.length) throw refuse('not_accepted', 'Its checks changed since you looked. Look again, then apply.')
    const { res, before, version } = await save(w, (d) => applyOps(d, p.ops), p.title)
    setProposal(w, id, { state: 'applied', before, after: res.draft.config, version, applied_revision: res.draft.revision, record: recordOf(p) })
    emit(w, { type: 'draft.changed', chat_id: null, revision: res.draft.revision, by: 'apply', proposal_id: id })
    return { ...res, proposal: view(p), applied: [id] }
  },
  undo: async (id) => {
    const w = need(proposalWorld(id))
    const p = w.proposals.get(id)!
    const to = view(p).undo?.to
    if (!to || !p.before) throw refuse('not_ready', "It can't be undone.")
    const { res } = await save(w, () => p.before!, `Back to v${to}`)
    setProposal(w, id, { out: true })
    emit(w, { type: 'draft.changed', chat_id: null, revision: res.draft.revision, by: 'restore', proposal_id: id })
    return { ...res, proposal: view(p), applied: [] }
  },
  discard: async (id) => {
    const w = need(proposalWorld(id))
    setProposal(w, id, { state: 'discarded' })
    return view(w.proposals.get(id)!)
  },
  test: async (id) => {
    const w = need(proposalWorld(id))
    const p = w.proposals.get(id)!
    if (p.clashes.length) throw refuse('clash', 'This change no longer fits your draft.')
    setProposal(w, id, { tested: clone(draftOf(w.agentId)!), state: 'checking', gate: gateAt(0, p.script.bad) })
    void runCalls(w, id)
    return view(p)
  },
  stopTest: async (id) => {
    const w = need(proposalWorld(id))
    stopCalls(w, id)
    return view(w.proposals.get(id)!)
  },
}
