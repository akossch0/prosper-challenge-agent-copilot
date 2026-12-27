// What went wrong in a test call and what a reader only thought clumsy, and at which line of its transcript it shows.

import type { CallRow, Seed } from './api'
import { plainNames } from './logic'
import type { TraceEvent } from './types'

/** `at`: the event it happened at, when that is known. */
export type Found = { text: string; at: number | null }
export type Judged = { passed: boolean; problems: Found[]; remarks: Found[] }

const plain = (text: string): Found => ({ text: plainNames(text).replace(/^[a-z]/, (x) => x.toUpperCase()), at: null })

/** How a test caller's last call went. Null before it is judged. */
export function judgedRun(run: Seed['last_run'] | undefined): Judged | null {
  if (!run || run.passed === null) return null
  return { passed: run.passed, problems: run.problems ?? run.failed_checks.map(plain), remarks: run.remarks ?? [] }
}

/** How a stored call went. Null for one nobody judged. */
export function judgedCall(c: CallRow): Judged | null {
  if (c.meta?.judged) return c.meta.judged
  if (!c.scenario_id || c.passed == null) return null
  const check = c.meta?.verdict?.failed_check
  return { passed: c.passed, problems: check ? [plain(check)] : [], remarks: [] }
}

export type Line = { problems: string[]; remarks: string[] }

/** The line of the transcript an event shows at: its own, or the one before it. A transition shows at the step it leads to. */
export function lineAt(events: TraceEvent[], at: number | null): number | null {
  if (at === null) return null
  let line: number | null = null
  let from: number | undefined
  events.forEach((e, i) => {
    from ??= e.seq
    if (e.type === 'transition') return
    if (from !== undefined && from <= at) line = i
    from = undefined
  })
  return line
}

/** What was found, by the line it shows at. `loose`: what belongs to no line. */
export function byLine(events: TraceEvent[], judged: Judged | null | undefined): { lines: Map<number, Line>; loose: Line } {
  const lines = new Map<number, Line>()
  const loose: Line = { problems: [], remarks: [] }
  for (const kind of ['problems', 'remarks'] as const)
    for (const f of judged?.[kind] ?? []) {
      const i = lineAt(events, f.at)
      if (i !== null && !lines.has(i)) lines.set(i, { problems: [], remarks: [] })
      const line = i === null ? loose : lines.get(i)!
      line[kind].push(f.text)
    }
  return { lines, loose }
}

const bare = (text: string) => text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim()

/** The line where somebody says this. */
export function lineSaying(events: TraceEvent[], quote: string): number | null {
  const want = bare(quote)
  const i = want ? events.findIndex((e) => e.type === 'turn' && bare(e.text).includes(want)) : -1
  return i < 0 ? null : i
}
