// What the start page and the agent picker say about an agent (backend/copilot/news.py).

import type { AgentSummary } from './api'
import { plainNames, plural } from './logic'

const UNTITLED = 'Untitled agent'

type Change = { chat_id: string; title: string; /** It is the whole agent: nothing is applied yet. */ first: boolean }
export type News =
  | { kind: 'working'; chat_id: string; on: 'copilot' | 'tests' }
  | { kind: 'finding'; id: string; title: string; group: 'suggested' | 'ready_to_review'; came_back: boolean; chat_id: string | null; calls: number; of: number | null; more: number }
  | ({ kind: 'change' } & Change)
  /** It waits for an answer, or was stopped. */
  | ({ kind: 'unfinished' } & Change)
  | { kind: 'unchecked'; calls: number }

/** An agent nobody named goes by the name its first draft gives it. */
export const shownName = (a: AgentSummary) => a.drafted_name ?? a.name
/** The same on the agent's own page, where its name may have changed since the list was read. */
export const nameNow = (draft: string, a: AgentSummary | undefined) => (draft === UNTITLED && a?.drafted_name) || draft
export const versionOf = (a: AgentSummary) => (a.latest_version ? `v${a.latest_version}` : 'no version yet')

/** It waits for somebody. */
export const needsYou = (a: AgentSummary) => a.news?.kind === 'finding' || a.news?.kind === 'change' || a.news?.kind === 'unfinished'
/** The colour of its dot. */
export const toneOf = ({ news }: AgentSummary) => (news?.kind === 'finding' ? 'alarm' : news && news.kind !== 'unchecked' ? 'on' : '')

export function newsLine({ news, outline }: AgentSummary): string {
  if (!news) return outline.steps ? 'Nothing new' : 'No steps yet'
  if (news.kind === 'working') return news.on === 'tests' ? 'Test calls are running' : 'The copilot is working on it'
  if (news.kind === 'unchecked') return `${plural(news.calls, 'call')} not checked yet`
  if (news.kind === 'unfinished') return `${news.first ? 'First draft' : plainNames(news.title)} not finished, waits for you`
  if (news.kind === 'change') return news.first ? 'First draft ready to review' : `Change ready to review · ${plainNames(news.title)}`
  const count = news.of ? `${news.calls} of ${news.of} calls` : plural(news.calls, 'call')
  return [news.came_back && 'Came back', plainNames(news.title), count, news.more > 0 && `${news.more} more`].filter(Boolean).join(' · ')
}

/** Each step's row, counted from the start, and its place in it; and the arrows from one row to the next. */
export function rowsOf({ steps, arrows }: AgentSummary['outline']): { rows: number[][]; down: [number, number][] } {
  const row = new Map<number, number>(steps ? [[0, 0]] : [])
  for (const at of row.keys()) for (const [from, to] of arrows) if (from === at && !row.has(to)) row.set(to, row.get(at)! + 1)
  const rows: number[][] = []
  for (const [step, r] of row) (rows[r] ??= []).push(step)
  return { rows, down: arrows.filter(([a, b]) => row.has(a) && row.get(b) === row.get(a)! + 1) }
}
