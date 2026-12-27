import type { AgentDoc, Edge, Guideline, ServerProblem, Step } from './types'
import { edge, step } from './defaults'

export const clone = <T,>(x: T): T => structuredClone(x)
export const humanize = (fn: string) => {
  const s = fn.replace(/_/g, ' ').trim()
  return s.charAt(0).toUpperCase() + s.slice(1)
}
/** Names as the document writes them ("pick_slot") in a sentence for people: "Pick slot". Call ids stay. The backend gives an id only for what is gone. */
export const plainNames = (s: string) => s.replace(/\bthe (transition|step|end step) (?:tr|step)_[0-9a-f]{8}\b/g, (_, what: string) => `${what === 'end step' ? 'an' : 'a'} ${what} that was deleted`).replace(/(?<![\w-])[a-z]+(?:_[a-z0-9]+)+(?![\w-])/g, humanize)
/** "1 step", "3 steps". */
export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

/** JSON with keys sorted, so two documents compare equal whatever order their keys were written in. */
export function stableJson(x: unknown): string {
  return JSON.stringify(x, (_k, v) => (v && typeof v === 'object' && !Array.isArray(v) ? Object.fromEntries(Object.keys(v).sort().map((k) => [k, v[k]])) : v))
}
/** Compare two documents as the backend does when it decides whether a draft is a new version (ids included). */
export const same = (a: AgentDoc, b: AgentDoc) => stableJson(a) === stableJson(b)
export const findStep = (doc: AgentDoc, name: string) => doc.nodes.find((n) => n.name === name)

/** Find a transition by its internal id, on a step or in the global list. */
export function getEdge(doc: AgentDoc, source: string, id: string, global?: boolean): Edge | undefined {
  return (global ? doc.global_edges : findStep(doc, source)?.edges)?.find((e) => e.id === id)
}
export function editEdge(doc: AgentDoc, source: string, id: string, global: boolean | undefined, f: (e: Edge, list: Edge[]) => void) {
  const list = global ? doc.global_edges : findStep(doc, source)?.edges
  const e = list?.find((x) => x.id === id)
  if (list && e) f(e, list)
}

/** Outgoing agents call someone about one record, with details known before the call; incoming ones ask for everything. */
export const isOutgoing = (doc: AgentDoc) => doc.direction === 'outgoing'

/** Where a detail known before the call is used, as {{name}}: the persona and the steps that mention it. */
export function usesDetail(doc: AgentDoc, name: string): string[] {
  const token = `{{${name}}}`
  return [...(doc.persona.includes(token) ? ['The persona'] : []), ...doc.nodes.filter((n) => JSON.stringify(n).includes(token)).map((n) => humanize(n.name))]
}

export type Problem = { level: 'error' | 'warn'; step?: string; text: string; code?: string }

/** The backend's problems (it is the validator) in the shape the editor shows. */
export const toProblems = (ps: ServerProblem[] | undefined): Problem[] =>
  (ps ?? []).map((p) => ({ level: p.severity === 'error' ? 'error' : 'warn', step: p.step ?? undefined, text: p.message, code: p.code }))

/** Something that still points into a step: a delete moves it to another step or removes it. */
export type Incoming =
  | { kind: 'start' }
  | { kind: 'edge'; source: string; id: string; fn: string }
  | { kind: 'global'; id: string; fn: string }

export function incoming(doc: AgentDoc, name: string): Incoming[] {
  const out: Incoming[] = []
  if (doc.initial_node === name) out.push({ kind: 'start' })
  for (const n of doc.nodes)
    for (const e of n.edges) if (e.target === name && n.name !== name) out.push({ kind: 'edge', source: n.name, id: e.id, fn: e.function })
  for (const e of doc.global_edges) if (e.target === name) out.push({ kind: 'global', id: e.id, fn: e.function })
  return out
}

/**
 * Whether a call hangs up after this step. After-step actions replace "Ends the call", so then it only
 * ends when one of them is an end_conversation action.
 */
export const endsCall = (st: Step) =>
  st.post_actions.length ? st.post_actions.some((a) => !!a && typeof a === 'object' && (a as { type?: unknown }).type === 'end_conversation') : st.end

/**
 * Why a name can't be used, or null. Names are unique within a step across its transitions, the global transitions
 * and its tools. `step` null means a global transition, which must not clash with any step's transitions or tools.
 * `self` is the transition being renamed.
 */
export function nameClash(doc: AgentDoc, step: string | null, fn: string, self?: Edge): string | null {
  const h = humanize(fn)
  if (doc.global_edges.some((e) => e !== self && sameName(e.function, fn))) return `A global transition is already called ${h}.`
  if (step !== null) {
    const st = findStep(doc, step)
    if (st?.edges.some((e) => e !== self && sameName(e.function, fn))) return `This step already has a transition called ${h}.`
    if (st?.tools.some((t) => sameName(t, fn))) return `This step already has a tool called ${h}.`
    return null
  }
  for (const n of doc.nodes) {
    if (n.edges.some((e) => sameName(e.function, fn))) return `${humanize(n.name)} already has a transition called ${h}.`
    if (n.tools.some((t) => sameName(t, fn))) return `${humanize(n.name)} already has a tool called ${h}.`
  }
  return null
}

/** Why a step can't turn this tool on: a transition of the step, or a global, already has its name. */
export function toolClash(doc: AgentDoc, step: string, tool: string): string | null {
  const h = humanize(tool)
  if (findStep(doc, step)?.edges.some((e) => sameName(e.function, tool))) return `This step already has a transition called ${h}.`
  if (doc.global_edges.some((e) => sameName(e.function, tool))) return `A global transition is already called ${h}.`
  return null
}

export function uniqueName(doc: AgentDoc, base: string) {
  const names = new Set(doc.nodes.map((n) => n.name.toLowerCase()))
  if (!names.has(base.toLowerCase())) return base
  let i = 2
  while (names.has(`${base}_${i}`.toLowerCase())) i++
  return `${base}_${i}`
}

/** The key of a field or a detail: lowercase, as the model fills it in and instructions name it ({{key}}). */
export function toKey(s: string) {
  return s.trim().toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '')
}

/**
 * The key of a step or a transition: what was typed, capitals included ("Greeting QA" is greeting_QA, "NPI check" is
 * NPI_check), so `humanize` gives it back. Only a plain word's opening capital is dropped, since `humanize` adds it
 * anyway: "Verify identity" stays verify_identity.
 */
export function nameKey(s: string) {
  const key = s.trim().replace(/[^a-zA-Z0-9]+/g, '_').replace(/^_+|_+$/g, '')
  return key.replace(/^[A-Z](?=[a-z])/, (c) => c.toLowerCase())
}
/** Names that differ only in capitals are the same name. */
const sameName = (a: string, b: string) => a.toLowerCase() === b.toLowerCase()

/** Function and field names the model sees are capped at 64 characters by the LLM provider. */
export const MAX_NAME = 64
export const tooLong = (key: string) => (key.length > MAX_NAME ? `Keep names to ${MAX_NAME} characters or fewer (this one has ${key.length}).` : null)

/** Rename a step and every reference to it. Returns an error string or null. */
export function renameStep(doc: AgentDoc, from: string, toRaw: string): string | null {
  const to = nameKey(toRaw)
  if (!to) return 'Name can\'t be empty.'
  if (to === from) return null
  if (tooLong(to)) return tooLong(to)
  if (doc.nodes.some((n) => n.name !== from && sameName(n.name, to))) return `A step called ${humanize(to)} already exists.`
  for (const n of doc.nodes) {
    if (n.name === from) n.name = to
    for (const e of n.edges) if (e.target === from) e.target = to
  }
  for (const e of doc.global_edges) if (e.target === from) e.target = to
  if (doc.initial_node === from) doc.initial_node = to
  // A name the editor made up from the old step name ("Go to pick slot") follows the rename; a name you chose stays.
  for (const n of doc.nodes) for (const e of n.edges) if (e.target === to && isAutoName(e.function, from)) e.function = freeName(doc, n, `go_to_${to}`, e)
  for (const e of doc.global_edges) if (e.target === to && isAutoName(e.function, from, 'any_to')) e.function = freeName(doc, null, `any_to_${to}`, e)
  return null
}

/**
 * Point transitions of a step at another step. A transition keeps its name, unless the editor made that name up
 * from its old target ("Go to confirm"): then it's renamed after the new one.
 */
export function retarget(doc: AgentDoc, source: string, ids: string[], target: string, global?: boolean) {
  const s = global ? null : findStep(doc, source)
  const list = global ? doc.global_edges : s?.edges ?? []
  const prefix = global ? 'any_to' : 'go_to'
  for (const e of list) {
    if (!ids.includes(e.id) || e.target === target) continue
    const auto = isAutoName(e.function, e.target, prefix)
    e.target = target
    if (auto) e.function = freeName(doc, s ?? null, `${prefix}_${target}`, e)
  }
}

/** A → B becomes A → new → B. A's transition keeps its name and fields. */
export function insertStep(doc: AgentDoc, source: string, edgeId: string): string | null {
  const s = findStep(doc, source)
  const e = s?.edges.find((x) => x.id === edgeId)
  if (!s || !e) return null
  const oldTarget = e.target
  const name = uniqueName(doc, 'new_step')
  e.target = name
  const idx = doc.nodes.findIndex((n) => n.name === source)
  const st = step(name, '', [edge('done', 'This step is complete.', oldTarget, {}, [])])
  doc.nodes.splice(idx + 1, 0, st)
  // "done" may already be a global transition's name.
  st.edges[0].function = freeName(doc, st, 'done', st.edges[0])
  return name
}

/** Where a step leads, other than back to itself. */
export const waysOut = (st: Step) => [...new Set(st.edges.map((e) => e.target).filter((t) => t !== st.name))]

/**
 * Delete a step and repair the graph: every transition into it (globals too) goes to `dest`, keeping its name,
 * fields and id, or is removed when `dest` is null. The start moves to `newStart` (default: `dest`).
 * Deleting a step that was just inserted on an arrow gives back the original graph exactly.
 */
export function deleteStepHealed(doc: AgentDoc, name: string, dest: string | null, newStart?: string) {
  const heal = (list: Edge[]) =>
    list.flatMap((e) => {
      if (e.target !== name) return [e]
      if (!dest) return []
      e.target = dest
      return [e]
    })
  for (const n of doc.nodes) if (n.name !== name) n.edges = heal(n.edges)
  doc.global_edges = heal(doc.global_edges)
  if (doc.initial_node === name) doc.initial_node = newStart ?? dest ?? doc.nodes.find((n) => n.name !== name)?.name ?? ''
  doc.nodes = doc.nodes.filter((n) => n.name !== name)
}

/**
 * A transition name not yet used in that step (transitions and tools) or among globals: go_to_<target>, then _2, _3.
 * A global (`from` null) also avoids every step's transitions and tools.
 * Cut to the name limit, so a long step name never makes a transition name that import rejects.
 */
function freeName(doc: AgentDoc, from: Step | null, base: string, self?: Edge) {
  const steps = from ? [from] : doc.nodes
  const taken = new Set([
    ...[...steps.flatMap((n) => n.edges), ...doc.global_edges].filter((e) => e !== self).map((e) => e.function.toLowerCase()),
    ...steps.flatMap((n) => n.tools.map((t) => t.toLowerCase())),
  ])
  const b = nameKey(base).slice(0, MAX_NAME).replace(/_+$/, '')
  let fn = b
  let i = 2
  while (taken.has(fn.toLowerCase())) {
    const suffix = `_${i++}`
    fn = `${b.slice(0, MAX_NAME - suffix.length).replace(/_+$/, '')}${suffix}`
  }
  return fn
}

/** Whether a transition name is one the editor made up for this target (go_to_<target>, maybe cut short, maybe _2). */
function isAutoName(fn: string, target: string, prefix = 'go_to') {
  const b = nameKey(`${prefix}_${target}`).slice(0, MAX_NAME).replace(/_+$/, '').toLowerCase()
  const name = fn.toLowerCase()
  if (name === b) return true
  const m = name.match(/^(.*)_\d+$/)
  return !!m && m[1].length >= Math.min(b.length, MAX_NAME - 4) && b.startsWith(m[1])
}

/** Add a transition from one step to another (or to itself). Returns its id. */
export function connect(doc: AgentDoc, from: string, to: string): string | null {
  const s = findStep(doc, from)
  if (!s || !findStep(doc, to)) return null
  const e = edge(freeName(doc, s, `go_to_${to}`), '', to, {}, [])
  s.edges.push(e)
  return e.id
}

/** A new step right after `from`, connected by a new transition. Returns the new step's name. */
export function addStepAfter(doc: AgentDoc, from: string): string | null {
  const s = findStep(doc, from)
  if (!s) return null
  const name = uniqueName(doc, 'new_step')
  doc.nodes.splice(doc.nodes.indexOf(s) + 1, 0, step(name, ''))
  connect(doc, from, name)
  return name
}

export function addStep(doc: AgentDoc): string {
  const name = uniqueName(doc, 'new_step')
  doc.nodes.push(step(name, ''))
  if (!findStep(doc, doc.initial_node)) doc.initial_node = name
  return name
}

/** A new transition with a name not yet used in that step (or among globals). */
export function newEdge(doc: AgentDoc, from: Step | null, prefix = 'go_to'): Edge {
  const target = doc.nodes.find((n) => n.name !== from?.name)?.name ?? from?.name ?? doc.initial_node
  return edge(freeName(doc, from, `${prefix}_${target}`), '', target, {}, [])
}

/** The step a single edit renamed: exactly one name gone and one new, with the same number of steps. */
export function detectRename(prev: AgentDoc, next: AgentDoc): { from: string; to: string } | null {
  if (prev.nodes.length !== next.nodes.length) return null
  const a = new Set(prev.nodes.map((n) => n.name))
  const b = new Set(next.nodes.map((n) => n.name))
  const gone = [...a].filter((n) => !b.has(n))
  const added = [...b].filter((n) => !a.has(n))
  return gone.length === 1 && added.length === 1 ? { from: gone[0], to: added[0] } : null
}

export function ago(t: number) {
  const s = Math.round((Date.now() - t) / 1000)
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.round(s / 60)} min ago`
  if (s < 86400) return `${plural(Math.round(s / 3600), 'hour')} ago`
  return `${plural(Math.round(s / 86400), 'day')} ago`
}

/** The same in full words, where there is room. */
export function agoInWords(t: number) {
  const s = Math.round((Date.now() - t) / 1000)
  if (s < 60) return 'just now'
  if (s < 3600) return `${plural(Math.round(s / 60), 'minute')} ago`
  if (s < 86400) return `${plural(Math.round(s / 3600), 'hour')} ago`
  const days = Math.round(s / 86400)
  return days === 1 ? 'yesterday' : `${days} days ago`
}

export const fmtDuration = (ms: number) => {
  const s = Math.max(0, Math.round(ms / 1000))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

/**
 * The edit that turns `a` into `b`, in a few words ("deleted Ask intent"), for the undo and redo toast.
 * Steps and transitions are matched by their stable ids, so a rename reads as a rename.
 */
export function describeEdit(a: AgentDoc, b: AgentDoc): string {
  const ids = (d: AgentDoc) => new Map(d.nodes.map((n) => [n.id, n]))
  const A = ids(a)
  const B = ids(b)
  const added = b.nodes.filter((n) => !A.has(n.id))
  const removed = a.nodes.filter((n) => !B.has(n.id))
  const name = (n: { name: string }) => humanize(n.name)
  if (removed.length) return removed.length === 1 ? `deleted ${name(removed[0])}` : `deleted ${removed.length} steps`
  if (added.length) return added.length === 1 ? `added ${name(added[0])}` : `added ${added.length} steps`
  const renamed = b.nodes.find((n) => A.get(n.id)!.name !== n.name)
  if (renamed) return `renamed ${name(A.get(renamed.id)!)} to ${name(renamed)}`
  const edges = (d: AgentDoc) => new Map([...d.nodes.flatMap((n) => n.edges), ...d.global_edges].map((e) => [e.id, e]))
  const EA = edges(a)
  const EB = edges(b)
  const eAdded = [...EB.values()].filter((e) => !EA.has(e.id))
  const eRemoved = [...EA.values()].filter((e) => !EB.has(e.id))
  if (eAdded.length === 1 && !eRemoved.length) return `added ${humanize(eAdded[0].function)}`
  if (eRemoved.length === 1 && !eAdded.length) return `deleted ${humanize(eRemoved[0].function)}`
  if (eAdded.length || eRemoved.length) return 'changed transitions'
  const moved = [...EB.values()].find((e) => EA.get(e.id)!.target !== e.target)
  if (moved) return `pointed ${humanize(moved.function)} at ${humanize(moved.target)}`
  if (a.initial_node !== b.initial_node) return `made ${humanize(b.initial_node)} the start`
  const changed = b.nodes.find((n) => stableJson(n) !== stableJson(A.get(n.id)))
  if (changed) return `edited ${name(changed)}`
  const said = guidelineEdit(a.guidelines ?? [], b.guidelines ?? [])
  if (said) return said
  return 'edited the agent settings'
}

function guidelineEdit(a: Guideline[], b: Guideline[]): string | null {
  const place = (list: Guideline[], g: Guideline) => list.findIndex((x) => x.id === g.id)
  const added = b.filter((g) => place(a, g) < 0)
  const removed = a.filter((g) => place(b, g) < 0)
  if (added.length + removed.length > 1) return 'changed the guidelines'
  if (added.length) return `added guideline ${place(b, added[0]) + 1}`
  if (removed.length) return `deleted guideline ${place(a, removed[0]) + 1}`
  const changed = b.findIndex((g) => stableJson(g) !== stableJson(a[place(a, g)]))
  return changed < 0 ? null : `edited guideline ${changed + 1}`
}

// ---- guidelines, by hand ----

/** Its checks, if any, were written for the old words: the line remembers those until somebody looked. */
export function rewordGuideline(d: AgentDoc, id: string, text: string) {
  const line = d.guidelines.find((g) => g.id === id)
  if (!line) return
  const from = line.meta.reworded_from ?? line.text
  line.text = text
  if (line.checks.length && from !== text) line.meta.reworded_from = from
  else delete line.meta.reworded_from
}
