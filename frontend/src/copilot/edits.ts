// The rows of a change as the card and the versions list them: which are said with another, how many show at first,
// and what a changed field says about itself.

import { humanize, plural, stableJson } from '../logic'
import type { AgentEdit, EditField, Edits, GuidelineEdit, SettingEdit } from './types'

/** How many rows a long list starts with. One more takes no more room than the button would. */
const FIRST = 5

/** Routes tell what a change does, so they come first, and what goes last. */
const place = (e: AgentEdit) => (e.kind === 'transition' ? 0 : e.kind !== 'step' ? 3 : e.change === 'added' ? 1 : e.change === 'changed' ? 2 : 4)

/** Without the removed steps that a transition's row names already ("instead of X which is removed"). */
export function agentRows(edits: Edits): AgentEdit[] {
  const told = new Set(edits.agent.flatMap((e) => (e.kind === 'transition' && e.was_to?.removed && e.was_to.id ? [e.was_to.id] : [])))
  return edits.agent.filter((e) => !(e.kind === 'step' && e.change === 'removed' && told.has(e.id))).sort((a, b) => place(a) - place(b))
}

/** The start of a long list. What it removes is always among it, so that nobody has to open it to find that out. */
export function firstRows<T extends AgentEdit | GuidelineEdit>(rows: T[]): { first: T[]; more: number } {
  if (rows.length <= FIRST + 1) return { first: rows, more: 0 }
  const gone = (r: T) => r.change === 'removed'
  const first = new Set([...rows.filter(gone), ...rows.filter((r) => !gone(r))].slice(0, FIRST))
  return { first: rows.filter((r) => first.has(r)), more: rows.length - FIRST }
}

type StepEdit = Extract<AgentEdit, { kind: 'step' | 'input' }>
/** What the card says itself. The graph shows the rest: where transitions go, which steps came and went. */
export type CardParts = {
  /** "3 steps, 4 transitions". Null when nothing of it is on the graph. */
  graph: string | null
  persona: SettingEdit | null
  /** Steps with other instructions or tools. */
  steps: StepEdit[]
  /** Transitions with another wording, when no step has one. */
  worded: AgentEdit[]
  settings: AgentEdit[]
}

const drawn = (e: AgentEdit) => e.kind === 'step' || (e.kind === 'transition' && !!e.from)
const isSetting = (e: AgentEdit, ...ids: string[]): e is SettingEdit => e.kind === 'setting' && ids.includes(e.id)

export function cardParts({ agent }: Edits): CardParts {
  const count = (kind: 'step' | 'transition') => {
    const n = agent.filter((e) => e.kind === kind && drawn(e)).length
    return n ? [plural(n, kind)] : []
  }
  const steps = agent.filter((e): e is StepEdit => e.kind === 'step' && e.fields.length > 0)
  // An agent built from nothing gets its name and its first step as a matter of course.
  const fresh = agent.some((e) => isSetting(e, 'initial_node') && !e.before)
  return {
    graph: [...count('step'), ...count('transition')].join(', ') || null,
    persona: agent.find((e): e is SettingEdit => isSetting(e, 'persona')) ?? null,
    steps,
    worded: steps.length ? [] : agent.filter((e) => e.kind === 'transition' && drawn(e) && e.fields.length > 0),
    settings: agent.filter((e) => !drawn(e) && !isSetting(e, 'persona') && !(fresh && isSetting(e, 'name', 'initial_node'))),
  }
}

export type FieldView =
  | { as: 'text'; before: string; after: string }
  | { as: 'items'; items: { name: string; change: 'added' | 'changed' | 'removed' }[] }
  | { as: 'values'; before: string; after: string }

/** An action is named by what it says, or by its kind. */
const nameOf = (x: unknown) => {
  const { text, type } = typeof x === 'string' ? { text: x } : ((x ?? {}) as { text?: string; type?: string })
  return humanize(text ?? type ?? '')
}
const asItems = (x: unknown): Map<string, unknown> =>
  Array.isArray(x) ? new Map(x.map((v) => [stableJson(v), v])) : new Map(Object.entries((x as Record<string, unknown> | null) ?? {}))
const word = (x: unknown) => (typeof x === 'boolean' ? (x ? 'Yes' : 'No') : typeof x === 'string' ? humanize(x) : '')

/** Lists by what came and went, texts word by word, the rest as old and new value. */
export function fieldView({ field, before, after }: EditField): FieldView {
  if ([before, after].some((x) => x && typeof x === 'object')) {
    const [a, b] = [asItems(before), asItems(after)]
    const name = (k: string, v: unknown) => (Array.isArray(before ?? after) ? nameOf(v) : humanize(k))
    const gone = [...a].filter(([k]) => !b.has(k)).map(([k, v]) => ({ name: name(k, v), change: 'removed' as const }))
    const here = [...b].filter(([k, v]) => stableJson(a.get(k)) !== stableJson(v)).map(([k, v]) => ({ name: name(k, v), change: a.has(k) ? ('changed' as const) : ('added' as const) }))
    return { as: 'items', items: [...gone, ...here] }
  }
  if (typeof before === 'boolean' || typeof after === 'boolean' || field === 'step' || field === 'label') return { as: 'values', before: word(before), after: word(after) }
  return { as: 'text', before: typeof before === 'string' ? before : '', after: typeof after === 'string' ? after : '' }
}
