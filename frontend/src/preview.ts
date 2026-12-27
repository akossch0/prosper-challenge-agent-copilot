// A proposed change on the graph: one drawing that holds the changed agent and, faded, what it takes away.

import { stableJson } from './logic'
import type { AgentDoc, Edge, Step } from './types'

export type Mark = 'added' | 'changed' | 'removed'
export type Marks = { steps: Map<string, Mark>; edges: Map<string, Mark> }

const without = (o: object, ...keys: string[]) => stableJson(Object.fromEntries(Object.entries(o).filter(([k]) => !keys.includes(k))))

/**
 * `next` plus whatever of `cur` it drops, and what each step and transition is: matched by id, so a rename is a
 * change. A transition sent elsewhere shows twice: changed where it goes now, removed (id `old:<id>`) where it went.
 */
export function mergeForPreview(cur: AgentDoc, next: AgentDoc): { doc: AgentDoc; marks: Marks } {
  const marks: Marks = { steps: new Map(), edges: new Map() }
  const curSteps = new Map(cur.nodes.map((n) => [n.id, n]))
  const nextSteps = new Map(next.nodes.map((n) => [n.id, n]))
  const idIn = (d: AgentDoc, name: string) => d.nodes.find((n) => n.name === name)?.id
  const names = new Set(next.nodes.map((n) => n.name))
  // A step that goes keeps its name in the drawing, unless a step of the new agent has it.
  const goneName = new Map<string, string>()
  for (const n of cur.nodes) if (!nextSteps.has(n.id)) goneName.set(n.id, names.has(n.name) ? `${n.name}_removed` : n.name)
  /** What a target of today's agent is called in the drawing. */
  const drawn = (name: string) => {
    const id = idIn(cur, name)
    return (id && (nextSteps.get(id)?.name ?? goneName.get(id))) || name
  }

  const curEdges = new Map(cur.nodes.flatMap((n) => n.edges.map((e) => [e.id, { e, from: n.id }] as const)))
  const nextEdges = new Set(next.nodes.flatMap((n) => n.edges.map((e) => e.id)))
  const leftovers = new Map<string, Edge[]>()
  const leave = (from: string, e: Edge) => leftovers.set(from, [...(leftovers.get(from) ?? []), { ...e, target: drawn(e.target) }])

  for (const n of next.nodes) {
    const old = curSteps.get(n.id)
    if (!old) marks.steps.set(n.id, 'added')
    else if (without(old, 'edges') !== without(n, 'edges')) marks.steps.set(n.id, 'changed')
    for (const e of n.edges) {
      const was = curEdges.get(e.id)
      if (!was) marks.edges.set(e.id, 'added')
      else if (was.from !== n.id || idIn(cur, was.e.target) !== idIn(next, e.target)) {
        marks.edges.set(e.id, 'changed')
        leave(was.from, { ...was.e, id: `old:${e.id}` })
      } else if (without(was.e, 'target') !== without(e, 'target')) marks.edges.set(e.id, 'changed')
    }
  }
  for (const [id, { e, from }] of curEdges) if (!nextEdges.has(id)) leave(from, { ...e, id: `old:${id}` })
  for (const list of leftovers.values()) for (const e of list) marks.edges.set(e.id, 'removed')
  const curGlobals = new Map(cur.global_edges.map((e) => [e.id, e]))
  for (const e of next.global_edges) {
    const was = curGlobals.get(e.id)
    if (!was) marks.edges.set(e.id, 'added')
    else if (idIn(cur, was.target) !== idIn(next, e.target) || without(was, 'target') !== without(e, 'target')) marks.edges.set(e.id, 'changed')
    curGlobals.delete(e.id)
  }
  const goneGlobals = [...curGlobals.values()].map((e) => ({ ...e, id: `old:${e.id}`, target: drawn(e.target) }))
  for (const e of goneGlobals) marks.edges.set(e.id, 'removed')

  const gone: Step[] = cur.nodes.filter((n) => goneName.has(n.id)).map((n) => ({ ...n, name: goneName.get(n.id)!, edges: [] }))
  for (const n of gone) marks.steps.set(n.id, 'removed')
  const nodes = [...next.nodes, ...gone].map((n) => (leftovers.has(n.id) ? { ...n, edges: [...n.edges, ...leftovers.get(n.id)!] } : n))
  return { doc: { ...next, nodes, global_edges: [...next.global_edges, ...goneGlobals] }, marks }
}
