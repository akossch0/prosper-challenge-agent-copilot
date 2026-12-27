/**
 * How the graph moves after an edit. The fade (180 ms) and grow (320 ms, after 180 ms) are CSS.
 *
 * The old and new layouts are compared: steps by their stable id, arrows by the ids of their transitions.
 * Removed things fade, moved cards glide, surviving arrows bend to their new shape, new cards grow in, new arrows
 * draw from source to target, and whatever changed holds the accent for about 1.5 s. About a second end to end,
 * and nothing waits for it: the next edit starts from wherever the drawing is.
 */
import type { Box, LaidEdge, Layout } from './layout'
import type { AgentDoc } from './types'

/** Cards glide and arrows bend. */
export const GLIDE = 360
export const FADE = 180
export const GROW_DELAY = 180
export const GROW = 320
/** A new arrow draws from source to target once the cards have room for it, then its label fades in. */
export const DRAW_DELAY = 420
export const DRAW = 360
/** How long the accent holds before it fades (the fade itself is CSS, 800 ms). */
export const HOLD = 1500

/** The ease of every move: fast start, long settle. */
export const EASE = 'cubic-bezier(.2,.8,.2,1)'
export const ease = bezier(0.2, 0.8, 0.2, 1)

/** An arrow's identity across edits: its first transition's id (an arrow's key changes when its target does). */
export const akey = (e: LaidEdge) => e.labels[0]?.id ?? e.id

export type CardGhost = { key: string; box: Box; name: string; sub: string }
export type EdgeGhost = { key: string; path: string; retract: boolean; kind: LaidEdge['kind'] }

export type Motion = {
  seq: number
  /** Step ids that grow in. */
  grow: Set<string>
  /** Step ids that hold the accent. */
  accentSteps: Set<string>
  /** Arrow keys that draw in (cleared once drawn, so the arrowhead shows). */
  draw: Set<string>
  /** The same, kept: a new label on a drawn arrow waits for it. */
  drawn: Set<string>
  /** Arrow keys that hold the accent. */
  accentEdges: Set<string>
  /** Transition ids that are new: their label fades in after the arrow draws. */
  newLabels: Set<string>
  /** Arrow key → the path it bends from. */
  tween: Map<string, string>
  cardGhosts: CardGhost[]
  edgeGhosts: EdgeGhost[]
  /** 'on' while the accent holds, 'off' while it fades. */
  accent: 'on' | 'off'
}

type Snap = { doc: AgentDoc; lay: Layout }

/** Steps nothing leads to that something leads to now (a loose step just wired in): they glow as they join. */
function joined(a: AgentDoc, b: AgentDoc): Set<string> {
  const ledTo = (d: AgentDoc) => {
    const s = new Set<string>()
    for (const n of d.nodes) for (const e of n.edges) if (e.target !== n.name) s.add(e.target)
    for (const g of d.global_edges) s.add(g.target)
    s.add(d.initial_node)
    return s
  }
  const A = ledTo(a)
  const B = ledTo(b)
  const ids = new Map(b.nodes.map((n) => [n.name, n.id]))
  const was = new Map(a.nodes.map((n) => [n.id, n.name]))
  const out = new Set<string>()
  for (const n of b.nodes) {
    const old = was.get(n.id)
    if (old !== undefined && !A.has(old) && B.has(n.name)) out.add(ids.get(n.name)!)
  }
  return out
}

export function diffLayouts(a: Snap, b: Snap, seq: number): Motion {
  const idOf = (d: AgentDoc) => new Map(d.nodes.map((n) => [n.name, n.id]))
  const aId = idOf(a.doc)
  const bId = idOf(b.doc)
  const aIds = new Set(a.doc.nodes.map((n) => n.id))
  const bIds = new Set(b.doc.nodes.map((n) => n.id))

  const m: Motion = {
    seq,
    grow: new Set(),
    accentSteps: new Set(),
    draw: new Set(),
    drawn: new Set(),
    accentEdges: new Set(),
    newLabels: new Set(),
    tween: new Map(),
    cardGhosts: [],
    edgeGhosts: [],
    accent: 'on',
  }

  // Cards: new ones grow, removed ones fade where they stood.
  for (const n of b.doc.nodes)
    if (!aIds.has(n.id)) {
      m.grow.add(n.id)
      m.accentSteps.add(n.id)
    }
  for (const n of a.doc.nodes)
    if (!bIds.has(n.id) && a.lay.boxes[n.name]) m.cardGhosts.push({ key: n.id, box: a.lay.boxes[n.name], name: n.name, sub: n.task_messages[0]?.content ?? '' })
  // A renamed step: the change is the card itself.
  const was = new Map(a.doc.nodes.map((n) => [n.id, n.name]))
  for (const n of b.doc.nodes) if (was.has(n.id) && was.get(n.id) !== n.name) m.accentSteps.add(n.id)
  for (const id of joined(a.doc, b.doc)) m.accentSteps.add(id)

  // Arrows, by transition id.
  const oldBy = new Map<string, LaidEdge>()
  for (const e of a.lay.edges) for (const l of e.labels) oldBy.set(l.id, e)
  const bTransitions = new Set(b.doc.nodes.flatMap((n) => n.edges.map((e) => e.id)))
  const aTransitions = new Set(a.doc.nodes.flatMap((n) => n.edges.map((e) => e.id)))
  for (const id of bTransitions) if (!aTransitions.has(id)) m.newLabels.add(id)
  const consumed = new Set<LaidEdge>()
  const letGo = new Set<LaidEdge>()
  for (const e of b.lay.edges) {
    const k = akey(e)
    const old = e.labels.map((l) => oldBy.get(l.id)).find(Boolean)
    if (!old) {
      m.draw.add(k)
      m.accentEdges.add(k)
      continue
    }
    const oldT = aId.get(old.target)
    const newT = bId.get(e.target)
    const sameTarget = oldT === newT
    const targetGone = oldT !== undefined && !bIds.has(oldT)
    const tipNear = Math.hypot(old.tx - e.tx, old.ty - e.ty) < 40
    if (sameTarget || targetGone || tipNear) {
      // It survives: it bends to its new shape. Rerouted (its step was deleted, or a step went in between), it glows.
      consumed.add(old)
      if (old.path !== e.path) m.tween.set(k, old.path)
      if (!sameTarget) {
        m.accentEdges.add(k)
        if (targetGone && newT) m.accentSteps.add(newT)
      }
    } else {
      // Redirected somewhere else: the old end lets go, the new path draws in.
      letGo.add(old)
      m.draw.add(k)
      m.accentEdges.add(k)
    }
    if (e.labels.some((l) => m.newLabels.has(l.id))) m.accentEdges.add(k)
  }
  for (const e of a.lay.edges) {
    if (consumed.has(e)) continue
    const anyLeft = e.labels.some((l) => bTransitions.has(l.id))
    const endsLeft = bIds.has(aId.get(e.source) ?? '') && bIds.has(aId.get(e.target) ?? '')
    if (anyLeft && !letGo.has(e)) continue
    // One that leads back up goes with its card's tag: only deleting it by itself shows it leave.
    if (e.tucked && (anyLeft || !endsLeft)) continue
    // Transitions deleted between steps that are still there: the arrow pulls back into its source.
    m.edgeGhosts.push({ key: `${akey(e)}~${seq}`, path: e.path, retract: !anyLeft && endsLeft, kind: e.kind })
  }
  m.drawn = new Set(m.draw)
  return m
}

/** A cubic-bezier easing, like CSS's. */
function bezier(x1: number, y1: number, x2: number, y2: number) {
  const cx = 3 * x1
  const bx = 3 * (x2 - x1) - cx
  const ax = 1 - cx - bx
  const cy = 3 * y1
  const by = 3 * (y2 - y1) - cy
  const ay = 1 - cy - by
  const X = (t: number) => ((ax * t + bx) * t + cx) * t
  const Y = (t: number) => ((ay * t + by) * t + cy) * t
  const dX = (t: number) => (3 * ax * t + 2 * bx) * t + cx
  return (x: number) => {
    if (x <= 0) return 0
    if (x >= 1) return 1
    let t = x
    for (let i = 0; i < 8; i++) {
      const d = dX(t)
      if (Math.abs(d) < 1e-6) break
      t -= (X(t) - x) / d
    }
    t = Math.min(1, Math.max(0, t))
    return Y(t)
  }
}

const N = 48

/** Points along a path at even fractions of its length, measured on a probe path element. */
export function sample(probe: SVGPathElement, d: string): [number, number][] {
  probe.setAttribute('d', d)
  const L = probe.getTotalLength()
  const pts: [number, number][] = []
  for (let i = 0; i <= N; i++) {
    const p = probe.getPointAtLength((L * i) / N)
    pts.push([p.x, p.y])
  }
  return pts
}

export const polyline = (pts: [number, number][]) => `M${pts.map(([x, y]) => `${x.toFixed(1)} ${y.toFixed(1)}`).join(' L')}`

export const prefersReducedMotion = () => typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
