import type { Problem } from './logic'

/** What makes a graph sound, each check with the codes the backend reports for it (agent_builder/validation.py). */
export const GRAPH_CHECKS: { says: string; codes: string[] }[] = [
  { says: 'There is a step to start from', codes: ['no_steps', 'missing_start'] },
  { says: 'Every step can be reached from the start', codes: ['unreachable_step'] },
  { says: 'Every step leads on or ends the call', codes: ['dead_end'] },
  { says: 'Every loop has a way out', codes: ['no_way_to_end'] },
]

/** Not looked at while there is nowhere to start from. */
const FROM_START = ['unreachable_step', 'no_way_to_end']

export type GraphCheck = { says: string; state: 'passed' | 'failed' | 'unchecked'; problems: Problem[] }

/** How the graph does on each check. A tick is only for what was looked at: without steps that is nothing. */
export function graphChecks(probs: Problem[]): GraphCheck[] {
  const has = (code: string) => probs.some((p) => p.code === code)
  return GRAPH_CHECKS.map(({ says, codes }) => {
    const problems = probs.filter((p) => p.code && codes.includes(p.code))
    const skipped = has('no_steps') || (has('missing_start') && codes.some((c) => FROM_START.includes(c)))
    return { says, state: problems.length ? 'failed' : skipped ? 'unchecked' : 'passed', problems }
  })
}

/**
 * Every other problem: not about the shape of the graph (a tool that is gone), or one the editor lets nobody make (an
 * imported transition to nowhere). They show only when there are any.
 */
export const otherProblems = (probs: Problem[]) => probs.filter((p) => !GRAPH_CHECKS.some((c) => p.code && c.codes.includes(p.code)))
