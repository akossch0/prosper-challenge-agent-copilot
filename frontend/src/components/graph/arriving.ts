/**
 * A new agent's first draft. The copilot writes its graph in a few large parts; its steps come in one after the other,
 * from the start of the call on, each at the place it has in the finished drawing.
 */
import { useEffect, useMemo, useState } from 'react'
import { prefersReducedMotion } from '../../motion'
import type { AgentDoc } from '../../types'

/** Between two steps. A large graph goes faster, so that all of it is there in about this long. */
const BEAT = 450
const ALL = 10_000

/** Step ids from the start of the call on, level by level. What no step leads to (it is reached from anywhere, or not at all) comes last. */
export function arrivalOrder(d: AgentDoc): string[] {
  const by = new Map(d.nodes.map((n) => [n.name, n]))
  const anywhere = new Set(d.global_edges.map((g) => g.target))
  const names = new Set([d.initial_node])
  for (const name of names) for (const e of by.get(name)?.edges ?? []) if (!anywhere.has(e.target)) names.add(e.target)
  const first = [...names].flatMap((n) => by.get(n)?.id ?? [])
  return [...first, ...d.nodes.map((n) => n.id).filter((id) => !first.includes(id))]
}

/** The steps that are in, by change: kept, so that leaving the graph and coming back doesn't play it again. */
const arrived = new Map<string, string[]>()

/** `key`: the change being written, null when there is none to play. `shown` is null when nothing is held back or was. */
export function useArriving(key: string | null, doc: AgentDoc | undefined, writing: boolean): { shown: Set<string> | null; adding: string | null } {
  const on = !!key && !prefersReducedMotion() && (writing || arrived.has(key))
  const [, redraw] = useState(0)
  const order = useMemo(() => (on && doc ? arrivalOrder(doc) : []), [on, doc])
  const shown = (on && arrived.get(key!)) || []
  const next = order.find((id) => !shown.includes(id))
  const count = shown.length
  useEffect(() => {
    if (!key || !next) return
    if (!arrived.has(key)) arrived.set(key, [])
    const t = setTimeout(() => {
      arrived.set(key, [...(arrived.get(key) ?? []), next])
      redraw((n) => n + 1)
    }, count ? Math.min(BEAT, ALL / order.length) : 300)
    return () => clearTimeout(t)
  }, [key, next, count, order.length])
  const last = shown[count - 1]
  return { shown: on ? new Set(shown) : null, adding: (next && doc?.nodes.find((n) => n.id === last)?.name) || null }
}
