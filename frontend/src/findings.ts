// What the Findings tab says about each finding: its section, its status line, its count and how far it has come.
// Where a finding stands is the backend's (copilot/findings.py).

import type { Finding, FindingsPage } from './copilot/types'
import { plural } from './logic'

export type SectionId = 'review' | 'investigating' | 'suggested' | 'watching' | 'older' | 'resolved' | 'dismissed'
export type Section = { id: SectionId; name: string; folded: boolean; findings: Finding[] }

const SECTIONS: { id: SectionId; name: string; folded?: true }[] = [
  { id: 'review', name: 'To review' },
  { id: 'investigating', name: 'Investigating' },
  { id: 'suggested', name: 'Suggested' },
  { id: 'watching', name: 'Watching' },
  { id: 'older', name: 'Only in older versions', folded: true },
  { id: 'resolved', name: 'Resolved', folded: true },
  { id: 'dismissed', name: 'Dismissed', folded: true },
]

const onVersion = (f: Finding, version: number | null) => f.versions.find((v) => v.number === version)?.calls ?? 0

export function sectionOf(f: Finding, newest: number | null): SectionId {
  if (f.group === 'ready_to_review') return 'review'
  // What came back is never folded away.
  if (f.group === 'suggested' && !f.came_back && newest !== null && !onVersion(f, newest)) return 'older'
  return f.group
}

/** The sections that have something in them, each in the page's order. */
export const sectionsOf = (page: FindingsPage): Section[] =>
  SECTIONS.map(({ id, name, folded }) => ({ id, name, folded: !!folded, findings: page.findings.filter((f) => sectionOf(f, page.newest_version) === id) })).filter((s) => s.findings.length)

/** How many wait for somebody to look. */
export const toLookAt = (page: FindingsPage | undefined) =>
  page?.findings.filter((f) => ['review', 'suggested'].includes(sectionOf(f, page.newest_version))).length ?? 0

/** Its calls on the newest version, or all of them when that has none. */
export const shownCount = (f: Finding, newest: number | null) => onVersion(f, newest) || f.count

const list = (words: string[]) => (words.length < 2 ? words.join('') : `${words.slice(0, -1).join(', ')} and ${words[words.length - 1]}`)
const versionNames = (f: Finding, but?: number | null) => list(f.versions.map((v) => v.number).filter((n) => n !== but).sort((a, b) => a - b).map((n) => `v${n}`))

/** The versions its calls ran on, and the clinic's sentence it breaks. */
function whereAndWhat(f: Finding, page: FindingsPage): string {
  const { newest_version: newest } = page
  const others = versionNames(f, newest)
  const where = !onVersion(f, newest) ? others && `On ${others}` : others ? `Also on ${others}` : `${(page.last_run?.versions.length ?? 1) > 1 ? 'New on' : 'On'} v${newest}`
  return [where, f.guideline].filter(Boolean).join(' · ')
}

function tested(fix: NonNullable<Finding['fix']>): string {
  if (fix.calls === 'not_run') return 'Fix not tested yet'
  if (fix.calls === 'stopped') return 'Fix not fully tested'
  if (fix.calls === 'failed' || fix.calls === 'error') return 'Fix failed its test calls'
  return fix.on_older_draft ? 'Fix tested before your last edits' : 'Fix tested'
}

const since = (f: Finding) => {
  const n = f.since_fix?.calls ?? 0
  return n ? `${plural(n, 'call')} since the fix, none went wrong` : 'Waiting for new calls'
}

/** The muted line under the title. `alarm` stands before it, in red. */
export function statusLine(f: Finding, page: FindingsPage): { alarm?: string; text: string } {
  const newest = page.newest_version
  const where = onVersion(f, newest) ? `v${newest}` : versionNames(f)
  const count = plural(shownCount(f, newest), 'call')
  const wrong = `went wrong in ${count}${where && ` on ${where}`}`
  const alarm = f.came_back ? 'Came back' : undefined
  switch (f.group) {
    case 'ready_to_review':
      return { alarm, text: f.fix ? `${tested(f.fix)} · ${wrong}` : wrong }
    case 'investigating':
      return { alarm, text: f.fix?.state === 'checking' ? 'Test calls are running' : 'The copilot is looking into it' }
    case 'watching':
      return { text: since(f) }
    case 'resolved':
      return { text: f.closed_by === 'not_found' ? 'No longer found' : f.closed_by === 'calls' ? since(f) : 'You marked it done' }
    case 'dismissed':
      return { text: whereAndWhat(f, page) }
  }
  if (alarm) return { alarm, text: whereAndWhat(f, page) }
  if (f.fix && !f.fix.in_draft) return { text: 'The fix is no longer in your draft' }
  return { text: f.chat_id ? 'Looked into, no change proposed' : whereAndWhat(f, page) }
}

export type Step = { state: 'done' | 'open' | 'bad'; text: string; more?: string }

/** Where it was found, and once somebody had it looked into, how far it has come from there. */
export function stepsOf(f: Finding, page: FindingsPage): Step[] {
  const at = f.versions.find((v) => v.number === page.newest_version) ?? f.versions[0]
  const others = f.versions.filter((v) => v !== at)
  const found = !at ? `In ${plural(f.count, 'call')}` : at.of ? `In ${at.calls} of the ${at.of} calls it applies to, on v${at.number}` : `In ${plural(at.calls, 'call')} on v${at.number}`
  const more = others.length ? `Also in ${list(others.map((v) => `${v.calls} on v${v.number}`))}` : undefined
  const { fix } = f
  const steps: Step[] = [{ state: 'done', text: found, more }]
  if (!f.chat_id && !fix) return steps
  if (!fix) steps.push({ state: 'open', text: 'Change proposed', more: f.group === 'investigating' ? 'The copilot is looking into it' : 'Looked into, no change proposed' })
  else steps.push({ state: 'done', text: 'Change proposed', more: fix.title })
  const applied = fix?.state === 'applied'
  if (!fix || fix.calls === 'not_run') steps.push({ state: 'open', text: applied ? 'Applied without test calls' : 'Test calls' })
  else if (fix.calls === 'running') steps.push({ state: 'open', text: 'Test calls are running' })
  else steps.push({ state: fix.calls === 'passed' ? 'done' : fix.calls === 'stopped' ? 'open' : 'bad', text: `${fix.passed} of ${plural(fix.runs, 'test call')} went well`, more: fix.calls === 'stopped' ? 'Stopped before they were done' : fix.on_older_draft ? 'Before the last edits of the draft' : undefined })
  steps.push({ state: fix?.in_draft ? 'done' : 'open', text: 'Reviewed and applied', more: applied && !fix.in_draft ? 'No longer in your draft' : undefined })
  const again = fix?.in_draft ? (f.since_fix?.again ?? 0) : 0
  if (again) steps.push({ state: 'bad', text: `${again} of ${plural(f.since_fix!.calls, 'call')} since the fix went wrong` })
  else steps.push({ state: f.closed_by === 'calls' ? 'done' : 'open', text: fix?.in_draft ? since(f) : 'New calls without it' })
  return steps
}
