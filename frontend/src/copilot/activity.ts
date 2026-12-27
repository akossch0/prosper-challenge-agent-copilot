// What the copilot did between two of its messages, in words: one line for all of it, one per kind of action, one per
// action. The words come from the tool and what it was asked for, so a stored chat reads the same as a running one.

import { humanize, plainNames, plural } from '../logic'
import type { Item, Subagent, ToolItem } from './types'

const PROPOSES = ['propose', 'propose_restore', 'propose_change', 'propose_rules', 'propose_guidelines']
export const proposes = (i: ToolItem) => PROPOSES.includes(i.tool)

const asked = (i: ToolItem) => (i.input && typeof i.input === 'object' ? (i.input as Record<string, unknown>) : {})
const str = (x: unknown) => (typeof x === 'string' && x ? x : null)
const size = (x: unknown) => (Array.isArray(x) ? x.length : 0)
const times = (n: number) => (n === 2 ? 'twice' : `${n} times`)
const list = (xs: string[]) => (xs.length > 1 ? `${xs.slice(0, -1).join(', ')} and ${xs[xs.length - 1]}` : (xs[0] ?? ''))
const upper = (s: string) => s.charAt(0).toUpperCase() + s.slice(1)

/** The one object a tool takes, with or without the name around its fields. */
const only = (i: ToolItem, name: string) => {
  const inner = asked(i)[name]
  return inner && typeof inner === 'object' ? (inner as Record<string, unknown>) : asked(i)
}
const skill = (i: ToolItem) => humanize((str(asked(i).name) ?? '').replace(/-/g, '_'))
const callNo = (i: ToolItem) => /(?:^|-)(\d{1,4})$/.exec(str(asked(i).call_id) ?? i.refs?.call_ids?.[0] ?? '')?.[1]
/** A rehearsal of the copilot's change, or of the draft when it changes nothing. */
const onFix = (i: ToolItem) => asked(i).ops !== undefined && asked(i).ops !== null
/** How many callers a rehearsal had. */
const phoned = (i: ToolItem) => size(asked(i).saved_callers) + size(asked(i).new_callers)
function rehearsed(i: ToolItem): { calls: number; well: number | null } {
  const said = /^(\d+) of (\d+) calls? went well/.exec(i.summary ?? '')
  if (said) return { calls: Number(said[2]), well: Number(said[1]) }
  const { saved_callers, new_callers, runs } = asked(i)
  return { calls: i.refs?.call_ids?.length || (size(saved_callers) + size(new_callers)) * (Number(runs) || 1), well: null }
}
/** " with 3 callers"; by the calls where the chat doesn't say who called. */
function withWhom(items: ToolItem[]): string {
  const names = new Set(items.flatMap((i) => [...((asked(i).saved_callers as unknown[]) ?? []), ...((asked(i).new_callers as unknown[]) ?? [])].map((c) => JSON.stringify(c))))
  if (items.every(phoned)) return ` with ${plural(names.size, 'caller')}`
  const calls = items.reduce((sum, i) => sum + rehearsed(i).calls, 0)
  return calls ? ` in ${plural(calls, 'call')}` : ''
}
const went = (well: number, calls: number) => (well === calls ? `${well} went well` : `${well} of ${calls} went well`)

/** One action: what it does while it runs, and what it did. `step` finds a step's name by its id. */
export function actionTitle(i: ToolItem, step: (id: string) => string | undefined = () => undefined): string {
  const now = i.status === 'running'
  const say = (doing: string, done: string) => (now ? doing : done)
  const a = asked(i)
  switch (i.tool) {
    case 'read_call': {
      const n = callNo(i)
      const which = n ? `call ${n}` : 'a test call'
      return say(`Reading ${which}`, `Read ${which}`)
    }
    case 'read_step': {
      const id = i.refs?.step_ids?.[0] ?? ''
      const name = step(id) ?? step(str(a.step) ?? '') ?? str(a.step)
      const which = name ? `the step ${humanize(name)}` : 'a step'
      return say(`Reading ${which}`, `Read ${which}`)
    }
    case 'search_calls': return say('Searching the calls', 'Searched the calls')
    case 'read_numbers': {
      const where = str(a.step) ? ` in ${humanize(str(a.step)!)}` : ' step by step'
      return say(`Counting the calls${where}`, `Counted the calls${where}`)
    }
    case 'read_finding': return say('Reading the finding', 'Read the finding')
    case 'read_notes': return say("Reading the clinic's notes", "Read the clinic's notes")
    case 'read_skill': return say(`Reading the skill: ${skill(i)}`, `Used the skill: ${skill(i)}`)
    case 'simulate': {
      const what = `${onFix(i) ? 'the fix' : 'the draft'}${withWhom([i])}`
      return say(`Trying ${what}`, `Tried ${what}`)
    }
    case 'try_change': return say('Checking an edit on the graph', 'Checked an edit on the graph')
    case 'check_rule': {
      const text = str(only(i, 'rule').text)
      return `${say('Checking', 'Checked')} ${text ? `the rule: ${plainNames(text)}` : 'a rule'}`
    }
    case 'save_caller': return `${a.for_list ? say('Adding', 'Added') : say('Writing down', 'Wrote down')} the test caller: ${str(only(i, 'caller').name) ?? ''}`
    case 'draft_rules_apart': return say('Having the rules drafted apart from the graph', 'Had the rules drafted apart from the graph')
    case 'build_agent': {
      const parts = size(a.ops) ? `, ${plural(size(a.ops), 'part')}` : ''
      return say(`Building the draft${parts}`, `Built the draft${parts}`)
    }
    case 'read_versions': {
      const n = a.number ? `v${a.number}` : 'the versions'
      return say(`Reading ${n}`, `Read ${n}`)
    }
    case 'propose_restore': {
      const to = a.version ? ` to v${a.version}` : ''
      return i.status === 'failed' ? `Tried to propose going back${to}` : say(`Preparing to go back${to}`, `Proposed going back${to}`)
    }
    case 'propose':
    case 'propose_change':
    case 'propose_rules':
    case 'propose_guidelines': {
      const what = str(a.title) ? `: ${plainNames(str(a.title)!)}` : ' a change'
      return i.status === 'failed' ? `Tried to propose${what}` : say(`Writing the change${str(a.title) ? what : ''}`, `Proposed${what}`)
    }
  }
  return plainNames(i.title)
}

const plain = (s: string) => plainNames(s).toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim()

/** What came of an action, unless its title says it already. */
export function actionResult(i: ToolItem, title: string): string | null {
  if (!i.summary) return null
  if (i.status === 'failed') return plainNames(i.summary)
  // Their results are the name of what was read or saved.
  if (['read_finding', 'read_skill', 'save_caller'].includes(i.tool) || proposes(i)) return null
  if (i.tool === 'simulate') {
    const { calls, well } = rehearsed(i)
    if (well !== null) return went(well, calls)
  }
  // Its summary is written for the model: in the words of the screen.
  if (i.tool === 'try_change') return i.summary.replace('Lint is clean', 'No new problems').replace(/(\d+) rules enforced/, '$1 guideline checks hold')
  const [t, s] = [plain(title), plain(i.summary)]
  return !s || t.includes(s) || s === t ? null : plainNames(i.summary)
}

export type Kind = { key: string; items: ToolItem[]; title: string; result: string | null; callIds: string[] }

const distinct = (items: ToolItem[], ids: (i: ToolItem) => string[] | undefined) => new Set(items.flatMap((i) => ids(i)?.[0] ?? i.id)).size

function kindTitle(items: ToolItem[]): string {
  const n = items.length
  switch (items[0].tool) {
    case 'read_call': return `Read ${plural(distinct(items, (i) => i.refs?.call_ids), 'call')}`
    case 'read_step': return `Read ${plural(distinct(items, (i) => i.refs?.step_ids), 'step')}`
    case 'search_calls': return `Searched the calls ${times(n)}`
    case 'read_numbers': return `Counted the calls ${times(n)}`
    case 'read_skill': return `Used ${n} skills: ${list(items.map(skill))}`
    case 'simulate': return `Tried ${onFix(items[0]) ? 'the fix' : 'the draft'}${withWhom(items)}`
    case 'try_change': return `Checked an edit on the graph ${times(n)}`
    case 'read_versions': return `Read the versions ${times(n)}`
    case 'check_rule': return `Checked ${n} rules`
    case 'save_caller': return `${asked(items[0]).for_list ? 'Added' : 'Wrote down'} ${n} test callers`
    case 'build_agent': return `Built the draft in ${n} goes`
  }
  return `${actionTitle(items[n - 1])}, ${times(n)}`
}

/** The actions by kind, in the order each kind first came up. */
export function kinds(items: ToolItem[]): Kind[] {
  const by = new Map<string, ToolItem[]>()
  for (const i of items) {
    const key = i.tool === 'simulate' ? `simulate:${onFix(i)}` : i.tool
    by.set(key, [...(by.get(key) ?? []), i])
  }
  return [...by].map(([key, xs]) => {
    const tried = xs.map(rehearsed)
    const all = xs[0].tool === 'simulate' && tried.every((t) => t.well !== null)
    return {
      key,
      items: xs,
      title: kindTitle(xs),
      result: all ? went(tried.reduce((s, t) => s + t.well!, 0), tried.reduce((s, t) => s + t.calls, 0)) : null,
      callIds: xs[0].tool === 'search_calls' ? [] : [...new Set(xs.flatMap((i) => i.refs?.call_ids ?? []))],
    }
  })
}

/** All of it in a few words: what it looked into, or, when it looked into nothing, the most telling thing it did. */
export function headline(all: ToolItem[]): string {
  // What failed was not looked into. If nothing else happened, that is what there is to say.
  const well = all.filter((i) => i.status !== 'failed')
  const items = well.length ? well : all
  const of = (tool: string) => items.filter((i) => i.tool === tool)
  const calls = distinct(of('read_call'), (i) => i.refs?.call_ids)
  const steps = distinct(of('read_step'), (i) => i.refs?.step_ids)
  const read = [calls && plural(calls, 'call'), steps && plural(steps, 'step')].filter((x): x is string => !!x)
  const looked = of('read_notes').length
    ? "read the clinic's notes"
    : read.length
      ? `looked into ${list(read)}`
      : of('search_calls').length || of('read_numbers').length
        ? 'searched the calls'
        : of('read_finding').length
          ? 'read the finding'
          : null
  const tried = of('simulate')
  const did = tried.some(onFix)
    ? 'tried a fix'
    : of('build_agent').length
      ? 'built the draft'
      : tried.length
        ? 'tried the draft'
        : of('try_change').length
          ? 'checked an edit on the graph'
          : of('check_rule').length || of('draft_rules_apart').length
            ? 'worked on the rules'
            : of('save_caller').length
              ? `${asked(of('save_caller')[0]).for_list ? 'added' : 'wrote down'} a test caller`
              : null
  if (looked ?? did) return upper((looked ?? did)!)
  const sorts = kinds(items)
  return sorts.length === 1 ? sorts[0].title : `${actionTitle(items[0])} and ${plural(items.length - 1, 'more thing')}`
}

/** What it is at right now, in a few words: what the model asked for in one go counts as one. */
export function doing(items: ToolItem[], step?: (id: string) => string | undefined): string {
  const last = items[items.length - 1]
  const batch = items.filter((i) => Date.parse(last.at) - Date.parse(i.at) < 400)
  const busy = batch.findLast((i) => i.status === 'running' && i.tool === 'simulate')
  const of = (tool: string) => batch.filter((i) => i.tool === tool)
  const [calls, steps] = [of('read_call'), of('read_step')]
  const read = [calls.length && plural(distinct(calls, (i) => i.refs?.call_ids), 'call'), steps.length && plural(distinct(steps, (i) => i.refs?.step_ids), 'step')].filter((x): x is string => !!x)
  if (!busy && calls.length + steps.length > 1) return `Reading ${list(read)}`
  const rules = of('check_rule')
  if (!busy && rules.length > 1) return `Checking ${rules.length} rules`
  // The skills it reads on the side say the least.
  const one = busy ?? calls[0] ?? steps[0] ?? batch.findLast((i) => i.tool !== 'read_skill') ?? last
  return one.tool === 'read_skill' ? 'Getting started' : actionTitle({ ...one, status: 'running' }, step)
}

/** The chat in blocks: each message by itself, and what was done between two of them together. Work that others do for it
 *  has a line of its own, which stays in its place while the copilot goes on. */
export type Block = { type: 'item'; item: Item } | { type: 'actions'; id: string; items: ToolItem[] } | { type: 'subagents'; item: ToolItem }

/** `hidden`: actions that say nothing beside their card. */
export function blocks(items: Item[], hidden: (i: ToolItem) => boolean): Block[] {
  const out: Block[] = []
  for (const i of items) {
    if (i.type !== 'tool') out.push({ type: 'item', item: i })
    else if (hidden(i)) continue
    else if (i.background || i.subagents?.length) out.push({ type: 'subagents', item: i })
    else {
      const last = out[out.length - 1]
      if (last?.type === 'actions') last.items.push(i)
      else out.push({ type: 'actions', id: i.id, items: [i] })
    }
  }
  return out
}

export type SubagentRow = { key: string; one: Subagent } | { key: string; group: Subagent[]; title: string; label: string }

/** A row for each, in their order. Once all are in, those that are counted come first, then those that didn't finish, and
 *  the others with the same answer share a row. */
export function subagentRows(all: Subagent[], running: boolean): SubagentRow[] {
  const row = (one: Subagent) => ({ key: one.id, one })
  if (running) return all.map(row)
  const counted = all.filter((x) => x.counts)
  const broken = all.filter((x) => x.status !== 'done')
  const rest = all.filter((x) => !counted.includes(x) && !broken.includes(x))
  const same = new Map<string, Subagent[]>()
  for (const x of rest) {
    const key = x.counts === false && x.call_id && x.label ? x.label : x.id
    same.set(key, [...(same.get(key) ?? []), x])
  }
  const other = counted.length || broken.length ? 'other caller' : 'caller'
  return [
    ...counted.map(row),
    ...broken.map(row),
    ...[...same].map(([key, xs]) => (xs.length > 1 ? { key, group: xs, title: plural(xs.length, other), label: xs[0].label! } : row(xs[0]))),
  ]
}
