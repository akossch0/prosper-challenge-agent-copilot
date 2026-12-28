/**
 * The path through the graph that breaks a guideline, walked as a call would: step by step to where it goes wrong, then
 * the one step that says why (what should have come first, what was left out). Both come from the backend's check.
 */
import { useEffect, useMemo, useState } from 'react'
import { create } from 'zustand'
import type { Breaks, PathPart } from '../../copilot/types'
import { showTab } from '../../dock'
import { prefersReducedMotion } from '../../motion'
import { previewOn, useStore } from '../../store'
import type { AgentDoc } from '../../types'
import { useLevel } from './level'

/** From one step to the next. A long path goes faster. */
const HOP = 480
const ALL = 5000

type Shown = { agentId: string; text: string; reason: string | null; path: PathPart[]; breaks: Breaks; at: number }
const useShown = create<{ shown: Shown | null }>(() => ({ shown: null }))
export const hideBreaking = () => useShown.setState({ shown: null })

export function showBreaking(what: Omit<Shown, 'at'>) {
  const s = useStore.getState()
  // It takes the place of anything else on the graph.
  if (previewOn(s, what.agentId, 'graph')) s.hidePreview()
  if (s.lit) useStore.setState({ lit: null })
  // What it says stands on the cards, which are only names at Outline.
  if (useLevel.getState().level === 'outline') useLevel.setState({ level: 'steps' })
  useShown.setState({ shown: { ...what, at: Date.now() } })
  showTab('graph')
}

/** The steps by the names they have now, and the arrow taken to each. Null when the agent no longer has one of them. */
export function hopsOf(path: PathPart[], doc: AgentDoc): { steps: string[]; edges: { source: string; id: string }[] } | null {
  const names = new Map(doc.nodes.map((n) => [n.id, n.name]))
  const steps: string[] = []
  const edges: { source: string; id: string }[] = []
  for (const p of path) {
    if (p.kind === 'transition') edges.push({ source: steps[steps.length - 1], id: p.id })
    if (p.kind !== 'step') continue
    const name = names.get(p.id)
    if (!name) return null
    steps.push(name)
  }
  return steps.length ? { steps, edges } : null
}

/** `doc` is the agent's draft: once it is edited, the path may not be one any more. `busy`: the graph shows something else. */
export function useBreaking(agentId: string, doc: AgentDoc | undefined, busy: boolean) {
  const shown = useShown((s) => (s.shown?.agentId === agentId ? s.shown : null))
  const [on, setOn] = useState<{ at: number; doc: AgentDoc | undefined; n: number }>({ at: 0, doc, n: 0 })
  if (shown && on.at !== shown.at) setOn({ at: shown.at, doc, n: 0 })
  const stale = !!shown && on.at === shown.at && on.doc !== doc
  const hops = useMemo(() => (shown && doc ? hopsOf(shown.path, doc) : null), [shown, doc])
  const total = hops?.steps.length ?? 0
  const gone = !!shown && (busy || stale || !hops)
  useEffect(() => {
    if (gone) hideBreaking()
  }, [gone])
  const n = shown && on.at === shown.at ? (prefersReducedMotion() ? total + 1 : on.n) : 0
  useEffect(() => {
    if (!shown || gone || n > total) return
    // First the camera, then the walk. It stands at the last step for a moment before that turns red.
    const t = setTimeout(() => setOn((x) => ({ ...x, n: x.n + 1 })), n === 0 ? 600 : n === total ? 400 : Math.min(HOP, ALL / total))
    return () => clearTimeout(t)
  }, [shown, gone, n, total])
  return useMemo(() => {
    if (!shown || !hops || gone) return null
    const nameOf = (id?: string) => doc?.nodes.find((x) => x.id === id)?.name
    const ended = n > total
    const other = shown.breaks.other
    return {
      text: shown.text,
      reason: shown.reason,
      at: shown.at,
      steps: hops.steps.slice(0, n),
      edges: hops.edges.slice(0, Math.max(0, n - 1)),
      /** The arrow it takes right now. */
      taken: n > 1 && n <= total ? hops.edges[n - 2] : null,
      /** What the camera needs to know: all of it, and how far it is. */
      all: [...new Set([...hops.steps, ...[nameOf(other?.step_id)].filter((x) => x !== undefined)])],
      end: [...new Set([...hops.steps.slice(-2), ...[nameOf(other?.step_id)].filter((x) => x !== undefined)])],
      ended,
      /** What a step says once it is over. */
      notes: new Map<string, { says: string; wrong: boolean }>(
        ended ? [...(other ? [[nameOf(other.step_id)!, { says: other.says, wrong: false }] as const] : []), [nameOf(shown.breaks.step_id)!, { says: shown.breaks.says, wrong: true }] as const] : [],
      ),
    }
  }, [shown, hops, gone, n, total, doc])
}
