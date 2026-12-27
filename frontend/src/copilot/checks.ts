// What the card and the versions say about a change's checks, and which way on they leave.

import { plural } from '../logic'
import type { AgentDoc } from '../types'
import type { Accepted, ChangeRecord, CheckRow, Estimate, Gate, Proposal } from './types'

/** What a card is about right now. */
export const cardState = (p: Proposal): Proposal['state'] | 'clash' => ((p.state === 'ready' || p.state === 'checking') && p.clashes.length ? 'clash' : p.state)

const problems = (p: Proposal) => p.checks.filter((r) => r.state === 'problem')
/** Each problem in a sentence of its own. */
const said = (p: Proposal) => problems(p).flatMap((r) => (r.ask.length ? r.ask : [r.text]))

/** Whether the change itself goes wrong. A guideline that the agent breaks today is not the change's doing. */
export const goesWrong = (p: Proposal) => problems(p).some((r) => !r.id.startsWith('today:'))

/** Whether to offer the test calls: there is something new they could show. A failed check in code comes first, and so
 *  does a problem the calls have found already. */
export function canTest(p: Proposal): boolean {
  const g = p.gate
  if (!p.estimate || !g || g.graph === 'failed') return false
  return g.calls_on_older_draft || (['not_run', 'stopped', 'error'].includes(g.calls) && !problems(p).length)
}

/** The message that asks for the problems to be fixed. Null without any. */
export function fixRequest(p: Proposal): string | null {
  const found = said(p).map((t) => t.replace(/[.]$/, ''))
  if (!found.length) return null
  const which = p.state === 'applied' ? ` "${p.title}" was applied with it.` : ''
  return found.length === 1 ? `Fix this problem: ${found[0]}.${which}` : `Fix these problems:\n${found.map((t) => `- ${t}`).join('\n')}`
}

/** Once applied: how its calls went, and what was known to be wrong. What it risks and which guidelines hold was for
 *  the decision. */
export const appliedRows = (p: Proposal): CheckRow[] => p.checks.filter((r) => r.id !== 'risk' && r.state !== 'holds' && r.state !== 'old')

/** The same for a version, from what it keeps. `p`: the change itself, whose problems are put in better words. Null when
 *  its chat was deleted. */
export function knownThen(r: ChangeRecord, p: Proposal | null): Pick<CheckRow, 'id' | 'state' | 'text'>[] {
  const own = p ? said(p).map((text, i) => ({ id: `own:${i}`, state: 'problem' as const, text })) : []
  // Calls that broke off found nothing: that is said below.
  const reasons = r.reasons.filter((x) => x.from === 'graph' || r.calls !== 'error')
  const bad = own.length ? own : reasons.map((x, i) => ({ id: `reason:${i}`, state: 'problem' as const, text: x.text }))
  const risk = (id: string, text: string) => ({ id, state: 'risk' as const, text })
  const calls = {
    not_run: { id: 'untested', state: 'untested' as const, text: 'Not tested with calls' },
    passed: { id: 'tested', state: 'ok' as const, text: 'Tested with calls, no problem found' },
    failed: { id: 'failed', state: 'problem' as const, text: `${plural(r.runs - r.passed, 'test call')} went wrong` },
    running: risk('stopped', 'The test calls were stopped before they were done'),
    stopped: risk('stopped', 'The test calls were stopped before they were done'),
    error: risk('broken', 'The test calls broke off'),
  }[r.calls]
  if (bad.length) return bad
  return [calls, ...(r.calls_on_older_draft ? [risk('older', 'The agent was edited after these calls')] : [])]
}

export function timeLeft(seconds: number | null | undefined): string | null {
  if (seconds == null) return null
  return seconds < 45 ? 'Under 1 min left' : `About ${Math.round(seconds / 60)} min left`
}

/** What somebody who applies this now accepts: everything skipped or failed, as the card shows it. */
export function accepted(g: Gate | null, calls: Estimate | null): Accepted[] {
  if (!g) return []
  const out: Accepted[] = []
  if (g.graph === 'failed') out.push('graph_failed')
  if (g.calls === 'failed' || g.calls === 'error') out.push('calls_failed')
  if (g.calls === 'not_run' && calls) out.push('calls_not_run')
  if (g.calls === 'running' || g.calls === 'stopped') out.push('calls_stopped')
  if (g.calls_on_older_draft) out.push('calls_on_older_draft')
  return out
}

/** What the test calls cost, for the button that makes them. */
export const priceOf = (e: Estimate) => (e.cost_usd === null ? '' : ` ~$${e.cost_usd.toFixed(2)}`)

/** Who would call and why, and how long that takes. */
export function planOf(e: Estimate): string {
  const min = Math.round(e.seconds / 60)
  const who = `${plural(e.calls, 'call')} by ${plural(e.callers, 'simulated caller')}, ${min ? `about ${min} min` : 'under a minute'}.`
  const others = e.callers - e.targets
  const have = (n: number) => (n === 1 ? 'has' : 'have')
  if (!e.targets) return `${who} They check that calls still go well.`
  if (!others) return `${who} ${e.callers === 1 ? 'The caller has' : 'All of them have'} to do with this change.`
  return `${who} ${e.targets} of them ${have(e.targets)} to do with this change, the other${others === 1 ? '' : ` ${others}`} ${others === 1 ? 'checks' : 'check'} that nothing else broke.`
}

/** The steps and transitions a change adds, by id. */
const adds = (p: Proposal): string[] =>
  p.ops.flatMap((o) => [o.op === 'add_step' || o.op === 'add_transition' ? o.id : null, o.op === 'insert_step' ? (o.step as { id?: string } | undefined)?.id : null]).filter((id): id is string => typeof id === 'string')

const idsIn = (draft: AgentDoc | undefined) => new Set([...(draft?.nodes ?? []).flatMap((n) => [n.id, ...n.edges.map((e) => e.id)]), ...(draft?.global_edges ?? []).map((e) => e.id)])

/** Whether what a change added is still in the draft. A change that only edits things can't tell: it counts as in. */
export function stillIn(p: Proposal, draft: AgentDoc | undefined): boolean {
  const added = adds(p)
  const here = idsIn(draft)
  return !added.length || added.some((id) => here.has(id))
}
