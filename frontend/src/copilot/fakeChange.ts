// The changes the scripted copilot proposes: what they do to the agent, the rows that say so, and how their test calls go.

import { VOICES } from '../defaults'
import { clone, humanize, stableJson } from '../logic'
import type { AgentDoc, Edge } from '../types'
import type { AgentEdit, CheckRow, Clash, EditField, Edits, Estimate, Gate, GuidelineEdit, Op, SeedCheck, SeedRuns } from './types'

// ---- the changes ----

/** How a change goes wrong: in the check of the graph, or for a caller. */
export type Bad = 'graph' | 'calls' | null
/** `aim`: what its callers get when it works. */
export type Script = { title: string; why: string; aim: string; risk: string | null; ops: Op[]; bad: Bad }

export const STEP = { move: 'step_move_appt', pick: 'step_fbb98a6c', confirm: 'step_d0c4047c', reason: 'step_efd88f74', cancel: 'step_285a0931' }
export const FOUND = 'tr_e1bc064b'

const TEXT_MOVE =
  'Ask which day suits the patient, then offer the two closest openings the open slots tool returned. Once they choose, book the new time with the book appointment tool. Then cancel their old appointment with the cancel appointment tool and wait for its result. Tell the patient both are done only once both have gone through.'
const TEXT_PICK =
  'Offer the two closest openings the open slots tool returned, naming the day and time for each. Ask which one they would like. If they want to hear different options, search again before answering. Once they choose, book it with the book appointment tool and wait for its result; only then record the slot.'

export const MOVE: Script = {
  title: 'Cancel the old appointment before confirming a move',
  why: 'Confirmed moves left the old appointment booked in 6 of 22 calls. Nothing made the agent cancel it.',
  aim: 'Callers who move an appointment keep only the new one',
  risk: 'Moving an appointment takes one more step, about 10 seconds a call',
  bad: null,
  ops: [
    { op: 'add_step', id: STEP.move, name: 'move_appointment', instructions: TEXT_MOVE, tools: ['find_open_slots', 'book_appointment', 'cancel_appointment'], end: false },
    { op: 'retarget_transition', transition: FOUND, target: STEP.move },
    { op: 'add_transition', id: 'tr_moved', step: STEP.move, name: 'appointment_moved', guard: 'The new appointment is booked and the old one is cancelled.', target: STEP.confirm, requires: ['book_appointment', 'cancel_appointment'] },
    { op: 'set_tools', step: STEP.pick, tools: ['find_open_slots', 'book_appointment'] },
    { op: 'set_instructions', step: STEP.pick, text: TEXT_PICK },
    { op: 'add_guideline', id: 'gl_move_same_call', text: 'When a caller moves an appointment, the old one is cancelled in the same call.' },
  ],
}
/** A first try that only rewrites a prompt: the check of the graph catches it. */
export const PROMPT_ONLY: Script = {
  title: 'Tell the agent to cancel the old appointment',
  why: 'Confirmed moves left the old appointment booked in 6 of 22 calls.',
  aim: MOVE.aim,
  risk: null,
  bad: 'graph',
  ops: [{ op: 'set_instructions', step: STEP.pick, text: `${TEXT_PICK} If the patient is moving an appointment, cancel the old one too.` }],
}
/** One that edits something everywhere: the graph, the guidelines and the settings. */
export const EVERYWHERE: Script = {
  title: 'Cancel without asking for a reason',
  why: 'The clinic no longer records why somebody cancels.',
  aim: 'Callers who cancel are not asked why',
  risk: 'The clinic no longer learns why patients cancel',
  bad: null,
  ops: [
    { op: 'retarget_transition', transition: 'tr_350501c9', target: STEP.confirm },
    { op: 'remove_step', step: STEP.reason },
    { op: 'set_voice', voice: 'EXAVITQu4vr4xnSDxMaL' },
    { op: 'remove_guideline', id: 'gl_retries' },
    { op: 'set_guideline', id: 'gl_cancelled', text: 'Only tell a caller an appointment is cancelled once it is. Never ask them why.' },
  ],
}
/** For the problem that an applied change was known to have. */
export const FOLLOW_UP: Script = {
  title: 'Ask for the birthday again before going on',
  why: 'Patients who got their birthday wrong were asked which appointment to cancel.',
  aim: 'Patients who get their birthday wrong are asked again',
  risk: null,
  bad: null,
  ops: [{ op: 'set_instructions', step: 'step_4e3fac5b', text: 'Ask for the full name and the date of birth, one at a time. When no patient matches, ask for both again before anything else.' }],
}
export const RESTORE: Script = {
  title: 'Back to version 1',
  why: 'Version 1 is the last one before the shorter wording. Only the instructions of Pick slot differ.',
  aim: '',
  risk: null,
  bad: null,
  ops: [{ op: 'set_instructions', step: STEP.pick, text: TEXT_PICK }],
}

const newEdge = (o: Partial<Edge> & Pick<Edge, 'id' | 'function' | 'target'>): Edge => ({ description: '', properties: {}, required: [], requires: [], meta: {}, ...o }) as Edge
const edgesOf = (d: AgentDoc) => [...d.nodes.flatMap((s) => s.edges.map((e) => ({ e, from: s }))), ...d.global_edges.map((e) => ({ e, from: null }))]

const linesOf = (d: AgentDoc) => d.guidelines

export function applyOps(doc: AgentDoc, ops: Op[]): AgentDoc {
  const d = clone(doc)
  const step = (id: unknown) => d.nodes.find((s) => s.id === id)
  const edge = (id: unknown) => edgesOf(d).find((x) => x.e.id === id)?.e
  const line = (id: unknown) => linesOf(d).find((g) => g.id === id)
  for (const o of ops) {
    if (o.op === 'add_step' && !step(o.id))
      d.nodes.push({ id: o.id as string, name: o.name as string, task_messages: [{ role: 'developer', content: o.instructions as string }], edges: [], pre_actions: [], post_actions: [], end: !!o.end, tools: o.tools as string[], meta: {} })
    if (o.op === 'remove_step') d.nodes = d.nodes.filter((s) => s.id !== o.step)
    if (o.op === 'add_transition' && !edge(o.id))
      step(o.step)?.edges.push(newEdge({ id: o.id as string, function: o.name as string, description: o.guard as string, target: step(o.target)?.name ?? '', requires: o.requires as string[] }))
    if (o.op === 'retarget_transition' && edge(o.transition)) edge(o.transition)!.target = step(o.target)?.name ?? ''
    if (o.op === 'set_guard' && edge(o.transition)) edge(o.transition)!.description = o.text as string
    if (o.op === 'set_tools' && step(o.step)) step(o.step)!.tools = o.tools as string[]
    if (o.op === 'set_instructions' && step(o.step)?.task_messages[0]) step(o.step)!.task_messages[0].content = o.text as string
    if (o.op === 'set_voice') d.voice_id = o.voice as string
    if (o.op === 'add_guideline' && !line(o.id)) linesOf(d).push({ id: o.id as string, text: o.text as string, checks: [], meta: {} })
    if (o.op === 'set_guideline' && line(o.id)) line(o.id)!.text = o.text as string
    if (o.op === 'reword_guideline' && line(o.guideline)) line(o.guideline)!.text = o.text as string
    if (o.op === 'remove_guideline') d.guidelines = linesOf(d).filter((g) => g.id !== (o.guideline ?? o.id))
    if (o.op === 'set_name') d.name = o.text as string
    if (o.op === 'set_persona') d.persona = o.text as string
    if (o.op === 'set_model') d.model = o.model as string
    if (o.op === 'set_start') d.initial_node = o.step as string
  }
  return d
}

// ---- its rows ----

const field = (name: string, label: string, before: unknown, after: unknown): EditField[] => (stableJson(before) === stableJson(after) ? [] : [{ field: name, label, before, after }])
const text = (s: AgentDoc['nodes'][number]) => s.task_messages.map((m) => m.content).join('\n\n')

/** What differs between two agents, in the order of the document. */
export function editsBetween(a: AgentDoc, b: AgentDoc): Edits {
  const agent: AgentEdit[] = []
  const ref = (d: AgentDoc, name: string) => ({ id: d.nodes.find((s) => s.name === name)?.id ?? null, name })
  const old = new Map(edgesOf(a).map((x) => [x.e.id, x.e]))
  const arrows = (from: AgentDoc['nodes'][number] | null, edges: Edge[]) => {
    for (const e of edges) {
      const was = old.get(e.id)
      const row = { kind: 'transition' as const, id: e.id, name: e.function, renamed_from: null, fields: [], from: from && { id: from.id, name: from.name }, to: ref(b, e.target) }
      if (!was) agent.push({ ...row, change: 'added' })
      else if (was.target !== e.target) agent.push({ ...row, change: 'changed', was_to: { ...ref(a, was.target), removed: !b.nodes.some((s) => s.name === was.target) } })
    }
  }
  for (const s of b.nodes) {
    const was = a.nodes.find((x) => x.id === s.id)
    const row = { kind: 'step' as const, id: s.id, name: s.name, renamed_from: null }
    if (!was) agent.push({ ...row, change: 'added', fields: [...field('task_messages', 'Instructions', '', text(s)), ...field('tools', 'Tools', [], s.tools)] })
    else {
      const fields = [...field('task_messages', 'Instructions', text(was), text(s)), ...field('tools', 'Tools', was.tools, s.tools)]
      if (fields.length) agent.push({ ...row, change: 'changed', fields })
    }
    arrows(s, s.edges)
  }
  const voice = (id: string) => VOICES.find((v) => v.id === id)?.label.split(' · ')[0] ?? id
  if (a.voice_id !== b.voice_id) agent.push({ kind: 'setting', change: 'changed', id: 'voice_id', label: 'Voice', before: voice(a.voice_id), after: voice(b.voice_id) })
  for (const [id, label] of [['name', 'Name'], ['persona', 'Persona'], ['model', 'Model'], ['initial_node', 'Start step']] as const)
    if (a[id] !== b[id]) agent.push({ kind: 'setting', change: 'changed', id, label, before: a[id], after: b[id] })
  arrows(null, b.global_edges)
  for (const s of a.nodes) if (!b.nodes.some((x) => x.id === s.id)) agent.push({ kind: 'step', change: 'removed', id: s.id, name: s.name, renamed_from: null, fields: [] })
  const [was, now] = [a, b].map((d) => d.guidelines)
  const guidelines = [...new Set([...was, ...now].map((g) => g.id))].flatMap((id): GuidelineEdit[] => {
    const [i, j] = [was.findIndex((g) => g.id === id), now.findIndex((g) => g.id === id)]
    if (was[i]?.text === now[j]?.text) return []
    return [{ id, change: i < 0 ? 'added' : j < 0 ? 'removed' : 'changed', number: (i < 0 ? j : i) + 1, before: was[i]?.text ?? null, after: now[j]?.text ?? null, checks: [] }]
  })
  return { agent, guidelines }
}

/** What the user changed since `base` that these ops touch too. */
export function clashesOf(base: AgentDoc, cur: AgentDoc, ops: Op[]): Clash[] {
  const out = new Map<string, Clash>()
  const step = (d: AgentDoc, id: unknown) => d.nodes.find((s) => s.id === id)
  const edge = (d: AgentDoc, id: unknown) => edgesOf(d).find((x) => x.e.id === id)?.e
  for (const o of ops) {
    if (o.op === 'set_instructions' || o.op === 'set_tools') {
      const [a, b] = [step(base, o.step), step(cur, o.step)]
      if (!a) continue
      const what = o.op === 'set_tools' ? 'tools' : 'instructions'
      const read = (s: typeof a) => stableJson(o.op === 'set_tools' ? s.tools : s.task_messages)
      if (!b) out.set(a.id, { kind: 'step', id: a.id, name: a.name, text: `You deleted ${humanize(a.name)}.` })
      else if (read(a) !== read(b)) out.set(a.id, { kind: 'step', id: a.id, name: a.name, text: `You also changed the ${what} of ${humanize(b.name)}.` })
    }
    if (o.op === 'retarget_transition') {
      const [a, b] = [edge(base, o.transition), edge(cur, o.transition)]
      if (a && !b) out.set(a.id, { kind: 'transition', id: a.id, name: a.function, text: `You deleted the arrow ${humanize(a.function)}.` })
      else if (a && b && base.nodes.find((s) => s.name === a.target)?.id !== cur.nodes.find((s) => s.name === b.target)?.id)
        out.set(a.id, { kind: 'transition', id: a.id, name: a.function, text: `You also changed the arrow ${humanize(a.function)}.` })
    }
    if (o.op === 'add_step' && step(cur, o.id) && !step(base, o.id)) out.set(String(o.id), { kind: 'step', id: String(o.id), name: String(o.name), text: `Your draft already has a step called ${humanize(String(o.name))}.` })
  }
  return [...out.values()]
}

// ---- its test calls ----

const calls = (...ids: string[]) => ids.map((i) => `clinic_scheduler-${i}`)
/** Moves that left the old appointment booked. */
export const BROKEN = calls('099', '018', '126', '138', '156', '177')
const MOVED = calls('011', '025', '032')
const TARGET = 'Moves an appointment'
const OTHERS = ['Gets their birthday wrong first', 'Books a new appointment', 'Says everything at once', 'Cancels an appointment']
const OTHER_CALLS = calls('024', '104', '085', '106')
/** Two before and three after for the caller it is about, one each for the others. */
const FIRST_ROUND = 9
/** Five more to be sure of a miss. */
export const totalOf = (bad: Bad) => (bad === 'calls' ? FIRST_ROUND + 5 : FIRST_ROUND)
/** How many the script has on the phone at once. */
const AT_ONCE = 3
const WRONG = 'A patient who gets their birthday wrong is asked which appointment to cancel'
const OLD = 'Asks again for a birthday the caller already gave'

export const ESTIMATE: Estimate = { calls: FIRST_ROUND, callers: OTHERS.length + 1, targets: 1, seconds: 110, cost_usd: 0.29 }

const runs = (ids: string[], passed: (i: number) => boolean, failed: string): SeedRuns => {
  const all = ids.map((call_id, i) => ({ call_id, passed: passed(i), failed_checks: passed(i) ? [] : [failed] }))
  return { runs: ids.length, passed: all.filter((c) => c.passed).length, call_ids: ids, failed_checks: all.some((c) => !c.passed) ? [failed] : [], calls: all }
}

/** Its checks after `done` of its test calls; null: none were asked for. The check of the graph is there at once. */
export function gateAt(done: number | null, bad: Bad): Gate {
  const n = done ?? 0
  const total = totalOf(bad)
  // The extra calls are planned once the first round is over.
  const known = n >= FIRST_ROUND ? total : FIRST_ROUND
  /** `want` calls that come as the `from`th and after: how many are made, and how many are on the phone. */
  const made = (from: number, want: number) => Math.max(0, Math.min(want, n - from))
  const phone = (from: number, want: number) => Math.max(0, Math.min(from + want, n + AT_ONCE, known) - Math.max(from, n))
  const side = (from: number, want: number, ids: string[], passed: (i: number) => boolean, failed = ''): SeedRuns => ({ ...runs(ids.slice(0, made(from, want)), passed, failed), planned: want, running: phone(from, want), live: ids.slice(made(from, want), made(from, want) + phone(from, want)) })
  const well = () => true
  const target: SeedCheck = {
    seed_id: 'sd_0',
    name: TARGET,
    target: true,
    before: side(0, 2, BROKEN, () => false, 'The old appointment was not cancelled'),
    after: side(2, 3, MOVED, well),
    verdict: n < 5 ? null : 'fixed',
  }
  const other = (name: string, i: number): SeedCheck => {
    const seed = { seed_id: `sd_${i + 1}`, name, target: false }
    const at = 5 + i
    if (bad === 'calls' && i === 0) {
      // It misses, so it is called before and twice more.
      const more = n >= FIRST_ROUND
      const [first, second] = [side(at, 1, OTHER_CALLS, () => false, WRONG), side(FIRST_ROUND + 3, 2, calls('011', '129'), (k) => k === 0, WRONG)]
      const after: SeedRuns = more
        ? { ...runs([...first.call_ids, ...second.call_ids], (k) => k === 1, WRONG), planned: 3, running: second.running, live: second.live }
        : first
      return { ...seed, before: more ? side(FIRST_ROUND, 3, calls('106', '109', '032'), well) : null, after, verdict: n < total ? null : 'regressed' }
    }
    if (bad === 'calls' && i === 2) return { ...seed, before: null, after: side(at, 1, [OTHER_CALLS[i]], () => false, OLD), verdict: made(at, 1) ? 'still_fails' : null }
    return { ...seed, before: null, after: side(at, 1, [OTHER_CALLS[i]], well), verdict: made(at, 1) ? 'passes' : null }
  }
  const over = n >= total
  return {
    graph: bad === 'graph' ? 'failed' : 'passed',
    calls: done === null ? 'not_run' : over ? (bad ? 'failed' : 'passed') : 'running',
    calls_on_older_draft: false,
    reasons: bad === 'graph' ? [{ from: 'graph', text: `${GRAPH_WRONG}.` }] : over && bad ? [{ from: 'calls', text: `${WRONG}.` }] : [],
    lint: { passed: true, new_errors: [], new_warnings: [] },
    rules: [],
    seeds: done === null ? [] : [target, ...OTHERS.map(other)],
    stored_calls: [],
    reproduced: n >= 2 || null,
    progress: { done: Math.min(n, total), total: done === null ? 0 : known, seconds_left: done === null || over ? null : (known - n) * 12 },
    cost_usd: Number((n * 0.032).toFixed(2)),
  }
}

const GRAPH_WRONG = 'In Pick slot the agent can still confirm without cancelling the old appointment'

/** Its results, in the order to show them. */
export function checksOf(s: Script, g: Gate | null): CheckRow[] {
  if (!g) return []
  const row = (id: string, state: CheckRow['state'], text: string, seeds: SeedCheck[] = [], more: Partial<CheckRow> = {}): CheckRow => {
    const side = (runs: SeedRuns | null, name: 'before' | 'after') => (runs?.calls ?? []).map((c) => ({ call_id: c.call_id, side: name, passed: c.passed, at: 20 }))
    const all = seeds.flatMap((x) => [...side(x.after, 'after'), ...side(x.before, 'before')])
    // The clearest first: with a problem, one that went wrong.
    const calls = state === 'problem' || state === 'old' ? [...all].sort((a, b) => Number(a.passed) - Number(b.passed)) : all
    return { id, state, text, value: null, detail: null, ask: [], calls, ...more }
  }
  const target = g.seeds.filter((x) => x.target)
  const others = g.seeds.filter((x) => !x.target)
  const well = others.filter((x) => x.verdict === 'passes')
  const old = others.filter((x) => x.verdict === 'still_fails')
  const wrong = others.filter((x) => x.verdict === 'regressed')
  const rows: CheckRow[] = []
  if (g.graph === 'failed') rows.push(row('graph', 'problem', GRAPH_WRONG))
  if (wrong.length) rows.push(row('wrong', 'problem', WRONG, wrong, { detail: '2 of 3 calls, was 0 of 3' }))
  if (g.calls === 'running') {
    rows.push(row('aim', 'running', 'Does it fix the problem?', target, { value: `${target[0]?.after?.runs ?? 0} of 3 done` }))
    rows.push(row('others', 'running', 'Are other callers still fine?', others, { value: `${others.reduce((n, x) => n + (x.after?.runs ?? 0), 0)} of ${others.length} done` }))
  } else {
    if (target[0]?.verdict === 'fixed') rows.push(row('aim', 'ok', 'Fixes the problem', target, { value: '3 of 3 calls, was 0 of 2' }))
    if (well.length) rows.push(row('others', 'ok', 'Other callers still fine', well, { value: `${well.length} of ${others.length}` }))
  }
  if (g.calls === 'not_run') rows.push(row('untested', 'untested', 'Not tested with calls yet'))
  if (g.graph !== 'failed') rows.push(row('holds', 'holds', 'Breaks no guideline'))
  if (s.risk) rows.push(row('risk', 'risk', s.risk))
  if (g.calls_on_older_draft) rows.push(row('older', 'risk', 'The agent was edited after these calls'))
  if (g.calls === 'stopped') rows.push(row('stopped', 'risk', 'The test calls were stopped before they were done', g.seeds))
  if (g.calls !== 'running' && old.length) rows.push(row('old', 'old', OLD, old, { detail: 'Also happened before the change' }))
  return rows
}
