// Where the Calls tab is: a list (real or test calls), a group out of it (a finding's calls, a version's, a change's),
// or one call. A call or a group always lies in exactly one list, so there is always one way up.

import type { CallRow } from './api'
import type { Finding, FindingsPage, Proposal } from './copilot/types'
import { sectionOf, shownCount } from './findings'
import { plainNames } from './logic'
import { firstTestCall, testCallers, type CallerCalls } from './testCalls'

export type Kind = 'real' | 'test'
export type Group =
  /** `all`: on every version, not only the newest one. */
  | { kind: 'finding'; id: string; all?: boolean }
  | { kind: 'version'; n: number }
  /** The test calls of a proposed change, by who called. */
  | { kind: 'change'; id: string }
  /** Calls somebody named, like the ones the copilot read. */
  | { kind: 'set'; ids: string[]; label: string }
export type CallScope = { kind: Kind } | Group
/** `scope` left out: the one the call lies in, or the list that has something. */
export type CallsAt = { scope?: CallScope; callId?: string; q?: string }

export const isReal = (c: CallRow) => c.source === 'mock_production'
export const isGroup = (s: CallScope): s is Group => s.kind !== 'real' && s.kind !== 'test'

// ---- in the address ----

/** What follows the path: `?finding=…`, `?version=3`, `?kind=test&q=…`. Empty for the real calls. */
export function toQuery({ scope: s, q }: CallsAt): string {
  const p = new URLSearchParams()
  if (s?.kind === 'test') p.set('kind', 'test')
  if (s?.kind === 'finding') p.set('finding', s.id)
  if (s?.kind === 'finding' && s.all) p.set('all', '1')
  if (s?.kind === 'version') p.set('version', String(s.n))
  if (s?.kind === 'change') p.set('change', s.id)
  if (s?.kind === 'set') {
    p.set('calls', s.ids.join('.'))
    p.set('name', s.label)
  }
  if (q) p.set('q', q)
  return p.size ? `?${p}` : ''
}

export function fromQuery(query: string): Omit<CallsAt, 'callId'> {
  const p = new URLSearchParams(query)
  const q = p.get('q') || undefined
  const [finding, version, change, calls] = ['finding', 'version', 'change', 'calls'].map((k) => p.get(k))
  const scope: CallScope | undefined = finding
    ? { kind: 'finding', id: finding, ...(p.get('all') ? { all: true } : {}) }
    : Number(version)
      ? { kind: 'version', n: Number(version) }
      : change
        ? { kind: 'change', id: change }
        : calls
          ? { kind: 'set', ids: calls.split('.'), label: p.get('name') || 'Calls' }
          : p.get('kind') === 'test'
            ? { kind: 'test' }
            : undefined
  return { ...(scope && { scope }), ...(q && { q }) }
}

/** The same place has the same name: what is kept about a list (how far it was read) goes by it. */
export const placeOf = (agentId: string, scope: CallScope, q = '') => `${agentId}${toQuery({ scope, q })}`

// ---- what lies where ----

/** The changes that were tested with calls. */
export const testedChanges = (proposals: Record<string, Proposal> | undefined) => Object.values(proposals ?? {}).filter((p) => testCallers(p).length > 0)

export const callIdsOf = (p: Proposal) => testCallers(p).flatMap((c) => c.sides).flatMap((x) => x.calls.map((c) => c.id))

export function scopeOf(at: CallsAt, calls: CallRow[], changes: Proposal[]): CallScope {
  if (at.scope) return at.scope
  const call = at.callId ? calls.find((c) => c.id === at.callId) : undefined
  if (call) {
    if (isReal(call)) return { kind: 'real' }
    const change = changes.find((p) => callIdsOf(p).includes(call.id))
    return change ? { kind: 'change', id: change.id } : { kind: 'test' }
  }
  return { kind: calls.length && !calls.some(isReal) ? 'test' : 'real' }
}

/** The list a group is part of. */
export function listOf(s: CallScope, calls: CallRow[]): Kind {
  if (s.kind === 'test' || s.kind === 'change') return 'test'
  if (s.kind === 'set') return s.ids.some((id) => calls.some((c) => c.id === id && !isReal(c))) ? 'test' : 'real'
  return 'real'
}

/** The open findings a real call is in. */
export const findingsOf = (page: FindingsPage | undefined, callId: string): Finding[] =>
  (page?.findings ?? []).filter((f) => !['resolved', 'dismissed'].includes(sectionOf(f, page!.newest_version)) && f.calls.some((c) => c.call_id === callId))

/** The calls of a finding that its row on the Findings tab counts, each with where it went wrong. */
export const callsOfFinding = (f: Finding, page: FindingsPage, all?: boolean) => (all ? f.calls : f.calls.slice(0, shownCount(f, page.newest_version)))

export function nameOf(s: CallScope, page: FindingsPage | undefined, proposals: Record<string, Proposal> | undefined): string {
  switch (s.kind) {
    case 'real':
      return 'Real calls'
    case 'test':
      return 'Test calls'
    case 'finding':
      return plainNames(page?.findings.find((f) => f.id === s.id)?.title ?? 'Finding')
    case 'version':
      return `Version ${s.n}`
    case 'change':
      return plainNames(proposals?.[s.id]?.title ?? 'Change')
    case 'set':
      return s.label
  }
}

/** One line of the Test calls: a call, or all calls of a change. */
export type TestLine = { kind: 'call'; call: CallRow; at: number } | { kind: 'change'; change: Proposal; ids: string[]; at: number }

/** The newest first, above them a change whose callers are on the phone. The calls of a change are one line, wherever they were made. */
export function testLines(calls: CallRow[], changes: Proposal[]): TestLine[] {
  const began = new Map(calls.map((c) => [c.id, Date.parse(c.started_at)]))
  const lines: TestLine[] = changes.map((change) => {
    const ids = callIdsOf(change)
    if (change.gate?.calls === 'running') return { kind: 'change', change, ids, at: Infinity }
    return { kind: 'change', change, ids, at: Math.max(...ids.map((id) => began.get(id) ?? 0), 0) || Date.parse(change.updated_at) }
  })
  const taken = new Set(lines.flatMap((x) => (x.kind === 'change' ? x.ids : [])))
  for (const call of calls) if (!isReal(call) && !taken.has(call.id)) lines.push({ kind: 'call', call, at: began.get(call.id)! })
  return lines.sort((a, b) => (a.at === b.at ? 0 : b.at - a.at))
}

/** How the test calls of a change went. `unknown`: they were stopped, or nobody judged them. */
export function changeState(p: Proposal): 'live' | 'bad' | 'good' | 'unknown' {
  if (p.gate?.calls === 'running') return 'live'
  const after = testCallers(p).flatMap((c) => c.sides).filter((x) => x.side === 'after').flatMap((x) => x.calls)
  if (after.some((c) => c.state === 'bad')) return 'bad'
  return p.gate?.calls === 'passed' && after.length ? 'good' : 'unknown'
}

/** The calls of one caller of a change in the order they are read: before it, then with it. */
export const callsOfCaller = (c: CallerCalls) =>
  [...c.sides].sort((a) => (a.side === 'before' ? -1 : 1)).flatMap((x) => x.calls.map((call, i) => ({ ...call, side: x.side, n: i + 1, of: x.calls.length + x.connecting + x.waiting })))

/** The one to look at first of a caller: what went wrong with the change, else one on the phone, else the first. */
export const firstOfCaller = (c: CallerCalls) => firstTestCall([c])
