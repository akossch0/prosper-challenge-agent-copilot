import dagre from '@dagrejs/dagre'
import type { AgentDoc } from './types'
import { humanize } from './logic'

export type Box = { x: number; y: number; w: number; h: number } // x,y = top-left

export type EdgeLabel = { id: string; fn: string; label: string }

export type LaidEdge = {
  id: string
  source: string
  target: string
  kind: 'forward' | 'back' | 'self'
  labels: EdgeLabel[]
  path: string
  lx: number
  ly: number
  /** The arrow's tip, where a drag can grab it to point it at another step. */
  tx: number
  ty: number
  /** Where a drag grabs it while it isn't selected: the tip, or short of where it joins the trunk it shares into a step. */
  gx: number
  gy: number
  /** It leads back up (or to its own step): drawn on demand only. At rest a tag on its source's card stands for it. */
  tucked: boolean
}

/** The tag on a card for an arrow that leads back up: where to, and the transitions that go there. */
export type BackTag = { target: string; labels: EdgeLabel[] }
/** What one tag adds to the height of its card. */
export const TAG_ROW = 24

export type Layout = {
  boxes: Record<string, Box>
  edges: LaidEdge[]
  /** The tags of each step that has any, in the order of its transitions. Their room is part of the card's box. */
  tags: Record<string, BackTag[]>
  width: number
  height: number
  /** Everything drawn at rest: cards, arrows and labels, without the arrows that lead back up. Used to fit the view. */
  bounds: { x0: number; y0: number; x1: number; y1: number }
}

/** The bounds with the arrows that lead back up, for when they are drawn. */
export function fullBounds(lay: Layout): Layout['bounds'] {
  const b = { ...lay.bounds }
  const add = (x: number, y: number) => {
    b.x0 = Math.min(b.x0, x - 12)
    b.x1 = Math.max(b.x1, x + 12)
    b.y0 = Math.min(b.y0, y - 12)
    b.y1 = Math.max(b.y1, y + 12)
  }
  for (const e of lay.edges) {
    if (!e.tucked) continue
    const n = [...e.path.matchAll(/-?[\d.]+/g)].map(Number)
    for (let i = 0; i < n.length; i += 2) add(n[i], n[i + 1])
    const { w, h } = labelSize(e.labels)
    const [cx, cy] = e.kind === 'self' ? [e.lx - w / 2, e.ly - h / 2] : [e.lx, e.ly]
    add(cx - w / 2, cy - h / 2)
    add(cx + w / 2, cy + h / 2)
  }
  return b
}

export type LayoutOpts = {
  /** A card without its tags. */
  sizeOf: (name: string) => { w: number; h: number }
  /** Whose graph this is (the agent id). The last left-to-right order of its steps is kept under this key. */
  key?: string
}

/**
 * The last left-to-right order of each agent's steps, by agent id. Held in memory only: positions are not stored.
 * The next layout keeps that order where it can, so steps don't jump or swap sides after an unrelated edit.
 */
const lastOrder = new Map<string, string[]>()
/** The order each graph had when it was first drawn, by agent and by what leads where. */
const orderOf = new Map<string, string[]>()
/** Which side the column of global-only steps sat on last time, by agent id. */
const lastSide = new Map<string, 'left' | 'right'>()

// Chip metrics (see .edge-chip in styles.css): 12px text, 7px padding, plus the 20px "+" button.
const CHIP_H = 24
const CHAR_W = 6.9
export const labelSize = (labels: { label: string }[], plus = true) => ({
  w: Math.max(...labels.map((l) => l.label.length * CHAR_W + 18), 40) + (plus ? 49 : 0), // the "+" and the hover ×
  h: labels.length * CHIP_H + (labels.length - 1) * 3,
})

type P = { x: number; y: number }

/**
 * Whether a point of an arrow is at the words of its label. The words are in the middle; its buttons show after
 * them on hover. A short word may stand just beside its arrow.
 */
export const atWords = (e: { labels: { label: string }[]; lx: number; ly: number }, q: P) => {
  const { w, h } = labelSize(e.labels, false)
  return Math.abs(q.x - e.lx) <= w / 2 + 4 && Math.abs(q.y - e.ly) <= h / 2
}

/** A polyline with rounded corners. */
function rounded(pts: P[], r = 12) {
  let d = `M ${pts[0].x} ${pts[0].y}`
  for (let i = 1; i < pts.length - 1; i++) {
    const p = pts[i]
    const a = pts[i - 1]
    const b = pts[i + 1]
    const la = Math.hypot(p.x - a.x, p.y - a.y)
    const lb = Math.hypot(b.x - p.x, b.y - p.y)
    const rr = Math.min(r, la / 2, lb / 2)
    const p1 = { x: p.x + ((a.x - p.x) / (la || 1)) * rr, y: p.y + ((a.y - p.y) / (la || 1)) * rr }
    const p2 = { x: p.x + ((b.x - p.x) / (lb || 1)) * rr, y: p.y + ((b.y - p.y) / (lb || 1)) * rr }
    d += ` L ${p1.x} ${p1.y} Q ${p.x} ${p.y} ${p2.x} ${p2.y}`
  }
  const l = pts[pts.length - 1]
  return d + ` L ${l.x} ${l.y}`
}

/** How far above a card the arrows that share it join: room for a corner, the straight run and the arrowhead. */
const JOIN = 24

/** The straight run every arrow ends with, so its line runs into the arrowhead. */
const STUB = 14

/** Right-angle route through the points: down, across halfway, down. */
function ortho(pts: P[]): P[] {
  const out = [pts[0]]
  for (let i = 1; i < pts.length; i++) {
    const [p, q] = [pts[i - 1], pts[i]]
    if (Math.abs(p.x - q.x) < 1) out.push(q)
    else {
      const m = (p.y + q.y) / 2
      out.push({ x: p.x, y: m }, { x: q.x, y: m }, q)
    }
  }
  return out
}

/**
 * Soft corners for a forward arrow: down, one horizontal run at the label's height (the middle point), down into the
 * target. Each corner may use the whole drop beside it, so the radius reaches 28 px even between close rows.
 */
function softFwd(pts: P[], run?: number) {
  const s0 = pts[0]
  const t = pts[pts.length - 1]
  const mid = run ?? (pts.length > 2 ? pts[Math.floor(pts.length / 2)].y : (s0.y + t.y) / 2)
  if (Math.abs(s0.x - t.x) < 1) return `M ${s0.x} ${s0.y} L ${t.x} ${t.y}`
  const r = Math.min(28, Math.abs(mid - s0.y), Math.abs(t.y - mid), Math.abs(t.x - s0.x) / 2)
  const dir = Math.sign(t.x - s0.x)
  return [
    `M ${s0.x} ${s0.y}`,
    `L ${s0.x} ${mid - r}`,
    `Q ${s0.x} ${mid}, ${s0.x + dir * r} ${mid}`,
    `L ${t.x - dir * r} ${mid}`,
    `Q ${t.x} ${mid}, ${t.x} ${mid + r}`,
    `L ${t.x} ${t.y}`,
  ].join(' ')
}

/** Soft corners: the height of a short forward arrow's horizontal run, staggered among siblings. */
const softRun = new WeakMap<P[], number>()

/**
 * Every arrow ends with a straight approach of at least STUB px along its last leg (straight down into a card's top,
 * or straight sideways into its side), so the arrowhead, which takes the direction of the path's end, never tilts.
 * `draw` draws only up to where that approach starts.
 */
function approach(pts: P[], draw: (body: P[]) => string, forceDown = false) {
  const n = pts.length - 1
  const tip = pts[n]
  const prev = pts[n - 1]
  const len = Math.hypot(tip.x - prev.x, tip.y - prev.y)
  // A forward arrow's last leg may be slanted (it runs through its label): its approach is straight down regardless.
  const down = forceDown || Math.abs(tip.y - prev.y) >= Math.abs(tip.x - prev.x) || n === 1
  const ux = down ? 0 : Math.sign(tip.x - prev.x)
  const uy = down ? Math.sign(tip.y - prev.y) || 1 : 0
  // On a last leg shorter than that, half of it: the corner before it stays.
  const stub = forceDown ? STUB : Math.min(STUB, len / 2)
  const pre = { x: tip.x - ux * stub, y: tip.y - uy * stub }
  // Corners at the end that already lie past the approach's start are dropped, so the body never doubles back. Only
  // those: an arrow that comes back up starts on the far side of its tip, and needs its corners.
  const body = pts.slice(0, -1)
  const past = (q: P) => (down ? (q.y - pre.y) * uy >= -1 : (q.x - pre.x) * ux >= -1)
  while (body.length > 1 && past(body[body.length - 1])) body.pop()
  if (len < 1 || body.length === 0) return draw(pts)
  return `${draw([...body, pre])} L ${tip.x} ${tip.y}`
}
/** A forward arrow (down the page) through its points. */
function fwdPath(pts: P[]) {
  const run = softRun.get(pts)
  // Soft corners: right angles with 28 px corners; a long arrow follows dagre's route.
  return approach(pts, (b) => (b.length > 3 ? rounded(ortho(b), 28) : softFwd(b, run)), true)
}
/** A back arrow (routed in a lane) along its corners. */
function backPath(pts: P[]) {
  return approach(pts, (b) => rounded(b, 30))
}

/** Steps no other step leads to, other than the start. */
function unled(doc: AgentDoc): string[] {
  const fromSteps = new Set(doc.nodes.flatMap((n) => n.edges.filter((e) => e.target !== n.name).map((e) => e.target)))
  return doc.nodes.map((n) => n.name).filter((n) => n !== doc.initial_node && !fromSteps.has(n))
}

/** Steps nothing leads to at all, not even a global transition: added on their own and not wired in yet. */
export function looseSteps(doc: AgentDoc): string[] {
  return unled(doc).filter((n) => !doc.global_edges.some((g) => g.target === n))
}

/**
 * Steps that sit in a column to the side: no other step leads to them, and either a global transition does (like
 * an emergency step) or they have no transitions at all (added on their own, not wired in yet). A loose step that
 * has its own way out is laid out with the flow instead, just above where it goes, so its arrow stays short.
 */
export function sideSteps(doc: AgentDoc): string[] {
  const viaGlobal = new Set(doc.global_edges.map((g) => g.target))
  return unled(doc).filter((n) => viaGlobal.has(n) || !doc.nodes.find((s) => s.name === n)?.edges.some((e) => e.target !== n))
}

/** The arrows among these steps that close a circle, seen from the start, and any that leads to the start itself. */
function closing(start: string, steps: string[], out: Map<string, string[]>): Set<string> {
  const back = new Set<string>()
  const among = new Set(steps)
  const seen = new Set<string>()
  const open = new Set<string>()
  const walk = (n: string) => {
    seen.add(n)
    open.add(n)
    for (const t of out.get(n) ?? []) {
      if (!among.has(t) || t === n) continue
      if (open.has(t) || t === start) back.add(`${n}->${t}`)
      else if (!seen.has(t)) walk(t)
    }
    open.delete(n)
  }
  for (const n of steps) if (!seen.has(n)) walk(n)
  return back
}

export function layout(doc: AgentDoc, o: LayoutOpts): Layout {
  const g = new dagre.graphlib.Graph({ multigraph: false })
  g.setGraph({ rankdir: 'TB', nodesep: 56, ranksep: 40, edgesep: 24, marginx: 40, marginy: 40 })
  g.setDefaultEdgeLabel(() => ({}))
  const names = doc.nodes.map((n) => n.name)
  const side = new Set(sideSteps(doc))
  // Loose steps with a way out: placed by hand just above where they lead, after the rest is laid out, so wiring
  // one in never re-shuffles the other cards.
  const floating = new Set(looseSteps(doc).filter((n) => !side.has(n)))
  // The start goes first, so it's the first node dagre walks and ranks on top.
  const main = names.filter((n) => !side.has(n) && !floating.has(n)).sort((a, b) => Number(b === doc.initial_node) - Number(a === doc.initial_node))

  // Group transitions by source → target: one arrow, stacked labels.
  const groups = new Map<string, { source: string; target: string; labels: EdgeLabel[] }>()
  for (const n of doc.nodes)
    for (const e of n.edges) {
      const k = `${n.name}->${e.target}`
      if (!groups.has(k)) groups.set(k, { source: n.name, target: e.target, labels: [] })
      groups.get(k)!.labels.push({ id: e.id, fn: e.function, label: humanize(e.function) })
    }

  // Maps keyed by step name have no prototype, so a step named like "constructor" can't collide with Object's members.
  const outOf = new Map<string, string[]>()
  for (const gr of groups.values()) outOf.set(gr.source, [...(outOf.get(gr.source) ?? []), gr.target])
  // Arrows that lead back up take no part in placing the cards. Each is a tag on its source's card, which makes room for it.
  const back = closing(doc.initial_node, main, outOf)
  const tags: Record<string, BackTag[]> = Object.create(null)
  const card: Record<string, { w: number; h: number }> = Object.create(null)
  for (const n of names) card[n] = { ...o.sizeOf(n) }
  const tuck = (gr: { source: string; target: string; labels: EdgeLabel[] }) => {
    back.add(`${gr.source}->${gr.target}`)
    tags[gr.source] = [...(tags[gr.source] ?? []), { target: gr.target, labels: gr.labels }]
    card[gr.source].h += TAG_ROW
  }
  for (const gr of groups.values()) if (gr.source === gr.target || back.has(`${gr.source}->${gr.target}`)) tuck(gr)
  for (const n of main) g.setNode(n, { width: card[n].w, height: card[n].h })
  for (const gr of groups.values())
    if (!back.has(`${gr.source}->${gr.target}`) && main.includes(gr.source) && main.includes(gr.target)) {
      const ls = labelSize(gr.labels)
      g.setEdge(gr.source, gr.target, { weight: 1, minlen: 1, width: ls.w, height: ls.h, labelpos: 'c' })
    }
  // Steps nothing leads to (after a delete, or a new start) would rank level with or above the start.
  // An unseen link from the start keeps them below it, so the start stays first and on top.
  if (main.includes(doc.initial_node))
    for (const n of main)
      if (n !== doc.initial_node && !g.inEdges(n)?.length) g.setEdge(doc.initial_node, n, { weight: 0, minlen: 1, width: 0, height: 0, labelpos: 'c' })
  // Steps that were already laid out keep their previous left-to-right order wherever two of them share a row.
  // One total order, so the constraints can't contradict each other. New steps go where dagre puts them.
  // A graph this agent had before (an undo, an arrow led away and back) looks the way it did then.
  const shape = o.key ? JSON.stringify([o.key, doc.initial_node, names, [...groups.keys()], doc.global_edges.map((e) => e.target)]) : ''
  const prev = (o.key ? (orderOf.get(shape) ?? lastOrder.get(o.key)) : undefined)?.filter((n) => main.includes(n)) ?? []
  if (prev.length)
    for (const n of main) {
      if (prev.includes(n)) continue
      const src = doc.nodes.find((s) => prev.includes(s.name) && s.edges.some((e) => e.target === n))
      if (src) prev.splice(prev.indexOf(src.name) + 1, 0, n)
    }
  const constraints: { left: string; right: string }[] = []
  for (let i = 0; i < prev.length; i++) for (let j = i + 1; j < prev.length; j++) constraints.push({ left: prev[i], right: prev[j] })
  dagre.layout(g, { constraints })

  const boxes: Record<string, Box> = Object.create(null)
  for (const n of main) {
    const v = g.node(n) as { x: number; y: number }
    boxes[n] = { x: v.x - card[n].w / 2, y: v.y - card[n].h / 2, w: card[n].w, h: card[n].h }
  }
  // The cards of a row share their top edge; one with tags is taller and reaches further down.
  const rowTop = new Map<number, number>()
  const rowOf = (n: string) => Math.round((g.node(n) as { y: number }).y)
  for (const n of main) rowTop.set(rowOf(n), Math.min(rowTop.get(rowOf(n)) ?? Infinity, boxes[n].y))
  for (const n of main) boxes[n].y = rowTop.get(rowOf(n))!
  if (o.key) {
    const cx = (n: string) => boxes[n].x + boxes[n].w / 2
    const order = [...main].sort((a, b) => cx(a) - cx(b) || boxes[a].y - boxes[b].y)
    lastOrder.set(o.key, order)
    if (!orderOf.has(shape)) orderOf.set(shape, order)
  }
  // A loose step with a way out gets a row of its own just above its target: everything from the target's row down
  // moves one row lower (dagre's routes with it), the step sits centred over the target, and its arrow comes straight
  // down like the others. Lowest targets first, so each cut is made on rows that haven't moved yet.
  if (floating.size) {
    const byTarget = new Map<string, string[]>()
    for (const n of floating) {
      const t = doc.nodes.find((x) => x.name === n)!.edges.map((e) => e.target).find((t) => t !== n && boxes[t])
      if (t) byTarget.set(t, [...(byTarget.get(t) ?? []), n])
    }
    const dagreEdges = g.edges().map((e) => g.edge(e) as { points?: P[]; x?: number; y?: number })
    for (const [t, fl] of [...byTarget].sort((a, b) => boxes[b[0]].y - boxes[a[0]].y)) {
      const cut = boxes[t].y - 1
      for (const n of fl) for (const gr of groups.values()) if (gr.source === n && gr.target !== n && boxes[gr.target] && boxes[gr.target].y < cut) tuck(gr)
      const step = Math.max(...fl.map((n) => card[n].h)) + 60
      for (const b of Object.values(boxes)) if (b.y >= cut) b.y += step
      for (const de of dagreEdges) {
        for (const q of de.points ?? []) if (q.y >= cut) q.y += step
        if (de.y !== undefined && de.y >= cut) de.y += step
      }
      // Side by side over the target's centre, clear of any arrow that runs down through the new row.
      const runsHere: Box[] = []
      for (const de of dagreEdges) {
        const pts = de.points ?? []
        for (let i = 1; i < pts.length; i++) {
          const [a, c] = [pts[i - 1], pts[i]]
          if (Math.max(a.y, c.y) > cut && Math.min(a.y, c.y) < cut + step) runsHere.push({ x: Math.min(a.x, c.x), y: 0, w: Math.abs(a.x - c.x), h: 0 })
        }
      }
      const total = fl.reduce((a, n) => a + card[n].w, 0) + 40 * (fl.length - 1)
      const cx = boxes[t].x + boxes[t].w / 2
      const clear = (x0: number) => !runsHere.some((r) => r.x < x0 + total + 16 && r.x + r.w > x0 - 16)
      let x0 = cx - total / 2
      for (let d = 0; d <= 1200 && !clear(x0); d += 10) {
        if (clear(cx - total / 2 - d)) x0 = cx - total / 2 - d
        else if (clear(cx - total / 2 + d)) x0 = cx - total / 2 + d
      }
      for (const n of fl) {
        boxes[n] = { x: x0, y: cut + 1, w: card[n].w, h: card[n].h }
        x0 += card[n].w + 40
      }
    }
    // A loose step whose target isn't laid out (it points at another loose or side step): top left, out of the way.
    for (const n of floating) if (!boxes[n]) boxes[n] = { x: 40, y: 40, w: card[n].w, h: card[n].h }
  }

  const edges: LaidEdge[] = []
  /** Each arrow's route as it is drawn, so its label stays on it and can slide along it off another label or a card. */
  const routeOf = new Map<LaidEdge, () => P[]>()
  /** Arrows that took a way around a card. They are long, so their labels have the most room to give way. */
  const detours = new Set<LaidEdge>()
  /** For arrows from the side column: moves a tip along the target's edge (by d px), so tips on one spot can be pulled apart. */
  const retip = new Map<LaidEdge, { axis: 'x' | 'y'; move: (d: number) => void }>()
  const ext: Box[] = Object.values(boxes)
  /** Runs of arrows that reach past everything else (around the top). They count toward the bounds only. */
  const drawn: Box[] = []

  /** Whether a route runs over a card other than its own two. */
  const overCard = (pts: P[], a: Box, b: Box) =>
    pts.slice(1).some((q, i) => {
      const p = pts[i]
      return Object.values(boxes).some((o) => o !== a && o !== b && Math.min(p.x, q.x) < o.x + o.w + 4 && Math.max(p.x, q.x) > o.x - 4 && Math.min(p.y, q.y) < o.y + o.h + 4 && Math.max(p.y, q.y) > o.y - 4)
    })
  /**
   * A way around the cards: down into the gap below the source, across, down one clear column, across the gap above the
   * target, in. The column is the target's own, the source's, or just beside a card; the shortest clear way wins.
   */
  const around = (s: P, t: P, a: Box, b: Box): P[] | null => {
    const columns = [t.x, s.x, ...Object.values(boxes).flatMap((o) => [o.x - 24, o.x + o.w + 24])]
    let best: { pts: P[]; len: number } | null = null
    for (const c of columns)
      for (const out of [18, 26, 12])
        for (const into of [JOIN - 4, 18, 34]) {
          const y1 = s.y + out
          const y2 = t.y - into
          if (y2 <= y1) continue
          const all = [s, { x: s.x, y: y1 }, { x: c, y: y1 }, { x: c, y: y2 }, { x: t.x, y: y2 }, t]
          const pts = all.filter((p, i) => i === 0 || Math.abs(p.x - all[i - 1].x) + Math.abs(p.y - all[i - 1].y) > 0.5)
          const len = Math.abs(c - s.x) + Math.abs(t.x - c)
          if ((!best || len < best.len) && !overCard(pts, a, b)) best = { pts, len }
        }
    return best?.pts ?? null
  }

  /** Short forward arrows, by target: what is needed to redraw one with its run at another height. */
  const short: { le: LaidEdge; s: P; t: P; pts: P[]; a: Box; b: Box; box: Box; alone: boolean }[] = []
  const forward = (source: string, target: string, labels: EdgeLabel[]) => {
    const a = boxes[source]
    const b = boxes[target]
    const de = g.edge(source, target) as { points?: P[]; x?: number; y?: number } | undefined
    // A step's forward arrows leave from points spread along its bottom edge, ordered by where they go.
    const outs = fwdOut.get(source) ?? [target]
    const i = outs.indexOf(target)
    const gap = outs.length > 1 ? Math.min(36, (a.w - 80) / (outs.length - 1)) : 0
    const s = { x: a.x + a.w / 2 + (i - (outs.length - 1) / 2) * gap, y: a.y + a.h }
    const t = { x: b.x + b.w / 2, y: b.y - 4 }
    // The only way out to a step nearly below: straight down, instead of a small step to the side.
    if (outs.length === 1 && Math.abs(t.x - s.x) < 40) s.x = t.x
    const lx = de?.x ?? (s.x + t.x) / 2
    const ly = de?.y ?? (s.y + t.y) / 2
    // A long edge follows dagre's route, which steers it around the cards it passes. A short one just runs through its label.
    const long = t.y - s.y > 200
    const mid = long ? (de?.points ?? []).slice(1, -1) : []
    const pts = mid.length ? [s, ...mid, t] : [s, { x: lx, y: ly }, t]
    // Arrows heading the same way turn at different heights, the farthest first, so they run side by side, not on top of each other.
    const dx = (pts[1].x - s.x) || 0
    const same = outs.map((n) => boxes[n].x + boxes[n].w / 2 - (a.x + a.w / 2)).filter((v) => Math.sign(v) === Math.sign(dx) && Math.abs(v) > 1).sort((u, v) => Math.abs(v) - Math.abs(u))
    const k = same.findIndex((v) => Math.abs(v - (b.x + b.w / 2 - (a.x + a.w / 2))) < 0.5)
    const bend = Math.abs(dx) > 1 && same.length > 1 && k >= 0 ? 0.25 + (0.25 * k) / (same.length - 1) : 0.5
    let [elx, ely] = [lx, ly]
    if (pts.length <= 3) {
      // One horizontal run per arrow, staggered among siblings, with the label riding on it.
      const run = s.y + (t.y - s.y) * bend
      softRun.set(pts, run)
      // A straight one too: dagre may keep the label's room well beside it.
      elx = Math.max(Math.min(s.x, t.x), Math.min(Math.max(s.x, t.x), lx))
      if (Math.abs(t.x - s.x) >= 1) ely = run
    }
    const run = softRun.get(pts)
    const drawnRoute = () => {
      const y = softRun.get(pts)
      return y !== undefined ? [s, { x: s.x, y }, { x: t.x, y }, t] : ortho(pts)
    }
    // Only an arrow that would run over a card takes another way.
    const way = overCard(drawnRoute(), a, b) ? around(s, t, a, b) : null
    const draw = () => (way ? approach(way, (x) => rounded(x, 28), true) : fwdPath(pts))
    if (way) {
      // The label rides on its longest run; the pass at the end slides it off anything it covers.
      const legs = way.slice(1).map((q, i) => ({ x: (q.x + way[i].x) / 2, y: (q.y + way[i].y) / 2, len: Math.hypot(q.x - way[i].x, q.y - way[i].y) }))
      const leg = legs.reduce((m, l) => (l.len > m.len ? l : m))
      elx = leg.x
      ely = leg.y
    }
    const le: LaidEdge = { id: `${source}->${target}`, source, target, kind: 'forward', labels, path: draw(), lx: elx, ly: ely, tx: t.x, ty: t.y, gx: t.x, gy: t.y, tucked: false }
    edges.push(le)
    if (way) detours.add(le)
    routeOf.set(le, () => way ?? drawnRoute())
    const ls = labelSize(labels)
    const lb = { x: le.lx - ls.w / 2, y: le.ly - ls.h / 2, w: ls.w, h: ls.h }
    ext.push(lb)
    if (run !== undefined && !way) short.push({ le, s, t, pts, a, b, box: lb, alone: outs.length === 1 })
  }

  /** Each step's forward targets, left to right. */
  const fwdOut = new Map<string, string[]>()
  for (const gr of groups.values()) {
    const a = boxes[gr.source]
    const b = boxes[gr.target]
    if (side.has(gr.source) || !a || !b || back.has(`${gr.source}->${gr.target}`)) continue
    fwdOut.set(gr.source, [...(fwdOut.get(gr.source) ?? []), gr.target])
  }
  for (const list of fwdOut.values()) list.sort((m, n) => boxes[m].x + boxes[m].w / 2 - (boxes[n].x + boxes[n].w / 2))
  const fromSide: { source: string; target: string; labels: EdgeLabel[] }[] = []
  for (const gr of groups.values()) {
    if (side.has(gr.source)) fromSide.push(gr)
    else if (boxes[gr.source] && boxes[gr.target] && !back.has(`${gr.source}->${gr.target}`)) forward(gr.source, gr.target, gr.labels)
  }

  // Arrows into the same step join on one line just above it, with their labels above that line. Each at a height of its
  // own, they would cross behind a label and leave scraps of line around it.
  const runsOf = (r: P[]) => r.slice(1).flatMap((q, i) => (Math.abs(q.y - r[i].y) < 1 && Math.abs(q.x - r[i].x) > 1 ? [{ y: q.y, x0: Math.min(q.x, r[i].x), x1: Math.max(q.x, r[i].x) }] : []))
  for (const target of new Set(short.map((m) => m.le.target))) {
    const into = edges.filter((e) => e.target === target)
    if (into.length < 2) continue
    const members = short.filter((m) => m.le.target === target)
    const y = members[0].b.y - JOIN
    const others = edges.filter((e) => e.target !== target).flatMap((e) => runsOf(routeOf.get(e)!()))
    const joined = members.map(({ s, t }) => [s, { x: s.x, y }, { x: t.x, y }, t])
    if (members.some(({ s }) => s.y > y - 18)) continue
    if (joined.some((r, i) => overCard(r, members[i].a, members[i].b) || runsOf(r).some((m) => others.some((o) => Math.abs(o.y - m.y) < 10 && o.x0 < m.x1 && o.x1 > m.x0)))) continue
    for (const { le, s, pts, box, alone } of members) {
      softRun.set(pts, y)
      le.path = fwdPath(pts)
      // On its own way down, unless that is one of several side by side: then it stays on the run across.
      if (alone) le.lx = s.x
      // Close above the line, which leaves room for the card's "+" over it.
      if (alone || Math.abs(le.tx - s.x) < 1) le.ly = Math.max((s.y + y) / 2, y - 5 - box.h / 2)
      else le.ly = y
      box.x = le.lx - box.w / 2
      box.y = le.ly - box.h / 2
    }
    // A long one that comes in at nearly that height joins the same line.
    for (const e of into) {
      if (e.kind !== 'forward' || members.some((m) => m.le === e)) continue
      const route = routeOf.get(e)!()
      const n = route.length
      if (n < 4 || Math.abs(route[n - 2].y - route[n - 3].y) > 1 || Math.abs(route[n - 2].y - y) > 14) continue
      const next = route.map((q, i) => (i === n - 2 || i === n - 3 ? { x: q.x, y } : q))
      if (overCard(next, boxes[e.source], boxes[e.target])) continue
      routeOf.set(e, () => next)
      e.path = approach(next, (x) => rounded(x, 28), true)
    }
  }

  // Beside the label of the arrow in the middle, its neighbours would turn aside behind the words and seem to come out
  // of them. They turn above it instead, their own label with them.
  for (const m of short) {
    const { le, s, t, pts, a, b, box } = m
    const y = s.y + 16
    const hidden = short.some((o) => o !== m && o.le.source === le.source && atWords(o.le, { x: s.x, y: softRun.get(pts)! }) && Math.abs(t.x - o.le.lx) > o.box.w / 2)
    if (!hidden || softRun.get(pts)! <= y || overCard([s, { x: s.x, y }, { x: t.x, y }, t], a, b)) continue
    softRun.set(pts, y)
    le.path = fwdPath(pts)
    le.ly = y
    box.y = y - box.h / 2
  }

  // Side column: global-only steps, from the second row down, on whichever side widens the graph less.
  if (side.size) {
    const ys = [...new Set(main.map((n) => Math.round(boxes[n].y)))].sort((a, b) => a - b)
    let y = ys[1] ?? ys[0] ?? 40
    // Where the column goes is decided by the steps reached by global transitions alone (they were there first);
    // loose steps, added on their own, stack below them and never move them.
    const loose = new Set(looseSteps(doc))
    const anchored = [...side].filter((n) => !loose.has(n))
    const anchor = anchored.length ? anchored : [...side]
    const colW = Math.max(...anchor.map((n) => card[n].w))
    const colH = anchor.reduce((a, n) => a + card[n].h + 60, 0)
    const all = [...ext]
    // Beside whatever shares its rows, so it tucks in next to the upper part of the graph when it is wider lower down.
    const beside = all.filter((b) => b.y < y + colH && b.y + b.h > y - 20)
    const near = beside.length ? beside : all
    // With nothing else drawn yet (no start picked), the column is the whole graph.
    const X0 = all.length ? Math.min(...all.map((b) => b.x)) : 40
    const X1 = all.length ? Math.max(...all.map((b) => b.x + b.w)) : 40
    const rightX = near.length ? Math.max(...near.map((b) => b.x + b.w)) + 60 : 40
    const leftX = near.length ? Math.min(...near.map((b) => b.x)) - 60 - colW : 40
    // The side that widens the graph less, unless the column already sat somewhere: then it stays there.
    const kept = o.key ? lastSide.get(o.key) : undefined
    const onLeft = near.length > 0 && (kept ? kept === 'left' : Math.max(0, X0 - leftX) < Math.max(0, rightX + colW - X1))
    if (o.key && near.length) lastSide.set(o.key, onLeft ? 'left' : 'right')
    const x = onLeft ? leftX : rightX
    for (const n of [...anchored, ...[...side].filter((n) => loose.has(n))]) {
      for (const gr of fromSide) if (gr.source === n && gr.target !== n && boxes[gr.target] && boxes[gr.target].y < y - 1) tuck(gr)
      let bx = x
      if (loose.has(n) && anchored.length) {
        // A wider card on a left-hand column grows outward, away from the graph.
        if (onLeft) bx = x + colW - card[n].w
        // In the same column, below the cards already there: lower down if a card, label or arrow is in the
        // way, and below the whole drawing if nothing in the column is clear.
        const obstacles = all
        const clear = (top: number) =>
          !obstacles.some((b) => b.y < top + card[n].h + 20 && b.y + b.h > top - 20 && b.x < bx + card[n].w + 30 && b.x + b.w > bx - 30)
        const bottom = Math.max(...obstacles.map((b) => b.y + b.h), y)
        while (!clear(y) && y <= bottom) y += 20
        if (!clear(y)) y = bottom + 60
      }
      boxes[n] = { x: bx, y, w: card[n].w, h: card[n].h }
      ext.push(boxes[n])
      y += card[n].h + 60
    }
    for (const gr of fromSide) {
      const a = boxes[gr.source]
      const b = boxes[gr.target]
      if (!a || !b || back.has(`${gr.source}->${gr.target}`)) continue
      // Leave from the side facing the graph, enter the target's near side.
      const s = onLeft ? { x: a.x + a.w, y: a.y + a.h / 2 } : { x: a.x, y: a.y + a.h / 2 }
      const t = onLeft ? { x: b.x - 4, y: b.y + b.h / 2 } : { x: b.x + b.w + 4, y: b.y + b.h / 2 }
      const mx = (s.x + t.x) / 2
      const ls = labelSize(gr.labels)
      const others = ext.filter((o) => o !== a && o !== b)
      const hits = (r: Box, list: Box[] = others) => list.some((o) => r.x < o.x + o.w + 4 && r.x + r.w > o.x - 4 && r.y < o.y + o.h + 4 && r.y + r.h > o.y - 4)
      const segHits = (p: P, q: P) => hits({ x: Math.min(p.x, q.x), y: Math.min(p.y, q.y), w: Math.abs(q.x - p.x), h: Math.abs(q.y - p.y) })
      const labelAt = (x: number, y: number): Box => ({ x: x - ls.w / 2, y: y - ls.h / 2, w: ls.w, h: ls.h })
      // The plain curve when neither it nor its label runs over anything.
      const bez = (u: number) => {
        const v = 1 - u
        return { x: v * v * v * s.x + 3 * v * v * u * mx + 3 * v * u * u * mx + u * u * u * t.x, y: v * v * v * s.y + 3 * v * v * u * s.y + 3 * v * u * u * t.y + u * u * u * t.y }
      }
      let curveClear = !hits(labelAt(mx, (s.y + t.y) / 2), ext)
      for (let i = 1; i < 24 && curveClear; i++) {
        const q = bez(i / 24)
        if (hits({ x: q.x, y: q.y, w: 0, h: 0 })) curveClear = false
      }
      let le: LaidEdge
      if (curveClear) {
        // Ends in a short horizontal run into the card's side (see STUB).
        const curve = () => {
          const ex = t.x + (t.x > s.x ? -STUB : STUB)
          return `M ${s.x} ${s.y} C ${mx} ${s.y}, ${mx} ${t.y}, ${ex} ${t.y} L ${t.x} ${t.y}`
        }
        const lx = mx
        const ly = (s.y + t.y) / 2
        le = { id: `${gr.source}->${gr.target}`, source: gr.source, target: gr.target, kind: 'back', labels: gr.labels, path: curve(), lx, ly, tx: t.x, ty: t.y, gx: t.x, gy: t.y, tucked: false }
        retip.set(le, {
          axis: 'y',
          move: (d) => {
            t.y += d
            le.path = curve()
            le.ty = t.y
          },
        })
        ext.push(labelAt(lx, ly))
      } else {
        // Something is in the way: run down the gap between the column and the graph, then into the target
        // from the side, from above or from below, whichever is clear; else around the top of the drawing.
        const dir = onLeft ? 1 : -1
        const lane = s.x + 30 * dir
        const by = b.y + b.h / 2
        const near = onLeft ? b.x : b.x + b.w
        const cb = b.x + b.w * (onLeft ? 0.22 : 0.78)
        const s0 = { x: s.x, y: s.y }
        const s1 = { x: lane, y: s.y }
        // Through the gap above or below the target, at the first height where the run crosses nothing.
        const above = [16, 10, 22, 28].map((o): P[] => [s0, s1, { x: lane, y: b.y - o }, { x: cb, y: b.y - o }, { x: cb, y: b.y - 4 }])
        const below = [16, 10, 22, 28].map((o): P[] => [s0, s1, { x: lane, y: b.y + b.h + o }, { x: cb, y: b.y + b.h + o }, { x: cb, y: b.y + b.h + 4 }])
        const routes: P[][] = [[s0, s1, { x: lane, y: by }, { x: near - 4 * dir, y: by }], ...above, ...below]
        // Arrowheads already drawn count as obstacles too, so the run doesn't thread through them.
        const heads = edges.map((e) => ({ x: e.tx - 8, y: e.ty - 8, w: 16, h: 16 }))
        const clear = (pts: P[]) => pts.slice(1).every((q, i) => !segHits(pts[i], q) && !hits({ x: Math.min(pts[i].x, q.x), y: Math.min(pts[i].y, q.y), w: Math.abs(q.x - pts[i].x), h: Math.abs(q.y - pts[i].y) }, heads))
        let pts = routes.find(clear)
        if (!pts) {
          const top = Math.min(...ext.map((o) => o.y)) - 24
          const far = onLeft ? Math.max(...ext.map((o) => o.x + o.w)) + 30 : Math.min(...ext.map((o) => o.x)) - 30
          const farEdge = onLeft ? b.x + b.w : b.x
          pts = [s0, s1, { x: lane, y: top }, { x: far, y: top }, { x: far, y: by }, { x: farEdge + 4 * dir, y: by }]
        }
        const route = pts
        // The label goes on the first run of the route where it covers nothing, else on the longest run.
        const runs = route.slice(1).map((q, i) => ({ p: route[i], q, len: Math.hypot(q.x - route[i].x, q.y - route[i].y) }))
        const spots = runs.flatMap((r) => [0.5, 0.4, 0.6, 0.3, 0.7, 0.2, 0.8, 0.1, 0.9].map((f) => ({ x: r.p.x + (r.q.x - r.p.x) * f, y: r.p.y + (r.q.y - r.p.y) * f })))
        const cardsOnly = Object.values(boxes)
        const longest = [...runs].sort((u, v) => v.len - u.len)[0]
        // Clear of cards and labels if it can be, clear of cards at least.
        const spot =
          spots.find((q) => !hits(labelAt(q.x, q.y), ext)) ??
          spots.find((q) => !hits(labelAt(q.x, q.y), cardsOnly)) ?? { x: (longest.p.x + longest.q.x) / 2, y: (longest.p.y + longest.q.y) / 2 }
        const [p1, p2] = route.slice(-2)
        const axis = p1.y === p2.y ? 'y' : 'x'
        le = { id: `${gr.source}->${gr.target}`, source: gr.source, target: gr.target, kind: 'back', labels: gr.labels, path: backPath(route), lx: spot.x, ly: spot.y, tx: p2.x, ty: p2.y, gx: p2.x, gy: p2.y, tucked: false }
        routeOf.set(le, () => route)
        retip.set(le, {
          axis,
          move: (d) => {
            p1[axis] += d
            p2[axis] += d
            le.path = backPath(route)
            le.tx = p2.x
            le.ty = p2.y
          },
        })
        ext.push(labelAt(spot.x, spot.y))
        // The route counts toward the drawing's extent (it may run around the top), but isn't an obstacle.
        const xs = route.map((q) => q.x)
        const ys = route.map((q) => q.y)
        drawn.push({ x: Math.min(...xs), y: Math.min(...ys), w: Math.max(...xs) - Math.min(...xs), h: Math.max(...ys) - Math.min(...ys) })
      }
      edges.push(le)
    }
  }

  // Arrows from different steps can end on the same spot of a card. Spread their tips so each can be grabbed.
  const atTip = new Map<string, LaidEdge[]>()
  for (const e of edges) {
    if (!retip.has(e)) continue
    const k = `${e.target}|${Math.round(e.tx)},${Math.round(e.ty)}`
    atTip.set(k, [...(atTip.get(k) ?? []), e])
  }
  for (const list of atTip.values()) {
    if (list.length < 2) continue
    const axis = retip.get(list[0])!.axis
    const b = boxes[list[0].target]
    const len = axis === 'x' ? b.w - 60 : b.h - 20
    const gap = Math.min(22, len / (list.length - 1))
    const mid = (n: string) => (axis === 'x' ? boxes[n].x + boxes[n].w / 2 : boxes[n].y + boxes[n].h / 2)
    list.sort((a, c) => mid(a.source) - mid(c.source))
    list.forEach((e, i) => retip.get(e)!.move((i - (list.length - 1) / 2) * gap))
  }

  // Arrows down into the same step end in one trunk: the last run into it, and whatever else they share. A label stays
  // on the part only its own arrow has, and that is where the arrow is grabbed, so it's clear which one moves.
  const NEAR = 9
  const dense = (route: P[]) => {
    const out: P[] = [route[0]]
    for (let i = 1; i < route.length; i++) {
      const [p, q] = [route[i - 1], route[i]]
      const k = Math.max(1, Math.ceil(Math.hypot(q.x - p.x, q.y - p.y) / 6))
      for (let j = 1; j <= k; j++) out.push({ x: p.x + ((q.x - p.x) * j) / k, y: p.y + ((q.y - p.y) * j) / k })
    }
    return out
  }
  const onRoute = (route: P[], q: P) =>
    route.slice(1).some((c, i) => {
      const p = route[i]
      const x = Math.max(Math.min(p.x, c.x), Math.min(Math.max(p.x, c.x), q.x))
      const y = Math.max(Math.min(p.y, c.y), Math.min(Math.max(p.y, c.y), q.y))
      return Math.hypot(x - q.x, y - q.y) < NEAR
    })
  const mates = new Map<LaidEdge, P[][]>()
  const down = edges.filter((e) => e.kind === 'forward')
  for (const e of down) {
    const others = down.filter((x) => x !== e && x.target === e.target).map((x) => routeOf.get(x)!())
    if (!others.length) continue
    mates.set(e, others)
    const own = dense(routeOf.get(e)!()).filter((q) => !others.some((r) => onRoute(r, q)))
    const grab = own[own.length - 1]
    if (grab) [e.gx, e.gy] = [grab.x, grab.y]
  }
  const shared = (e: LaidEdge, q: P) => !!mates.get(e)?.some((r) => onRoute(r, q))

  // No label sits on another label or on a card: one that would slides along its own arrow to the nearest clear spot,
  // 6 px from any other label. Self-loop labels stay beside their loop; they are placed clear already.
  const GAP = 6
  const labelBox = (e: LaidEdge): Box => {
    const ls = labelSize(e.labels)
    return e.kind === 'self' ? { x: e.lx - ls.w, y: e.ly - ls.h, w: ls.w, h: ls.h } : { x: e.lx - ls.w / 2, y: e.ly - ls.h / 2, w: ls.w, h: ls.h }
  }
  const overlaps = (a: Box, b: Box, gap: number) => a.x < b.x + b.w + gap && a.x + a.w + gap > b.x && a.y < b.y + b.h + gap && a.y + a.h + gap > b.y
  const cards = Object.values(boxes)
  const placed = new Map<LaidEdge, Box>()
  const clearAt = (b: Box) => ![...placed.values()].some((p) => overlaps(b, p, GAP)) && !cards.some((c) => overlaps(b, c, 0))
  /** Slides a label along its arrow to the clear spot nearest to where it is. False when there is none. */
  const slide = (e: LaidEdge): boolean => {
    const route = routeOf.get(e)?.()
    if (e.kind === 'self' || !route) return false
    const segs = route.slice(1).map((q, i) => ({ a: route[i], q, len: Math.hypot(q.x - route[i].x, q.y - route[i].y) }))
    const total = segs.reduce((n, sg) => n + sg.len, 0)
    const at = (d: number) => {
      for (const sg of segs) {
        if (d <= sg.len) return { x: sg.a.x + ((sg.q.x - sg.a.x) * d) / (sg.len || 1), y: sg.a.y + ((sg.q.y - sg.a.y) * d) / (sg.len || 1) }
        d -= sg.len
      }
      return route[route.length - 1]
    }
    const spots: P[] = []
    for (let d = 18; d <= total - 18; d += 6) spots.push(at(d))
    spots.sort((u, v) => Math.hypot(u.x - e.lx, u.y - e.ly) - Math.hypot(v.x - e.lx, v.y - e.ly))
    const ls = labelSize(e.labels)
    const free = (q: P) => clearAt({ x: q.x - ls.w / 2, y: q.y - ls.h / 2, w: ls.w, h: ls.h })
    // Centred on its arrow if it can be, else to one side with the arrow still running through it.
    const half = labelSize(e.labels, false).w / 2
    const beside = () => [0.6 * half, -0.6 * half, half - 4, 4 - half, half].flatMap((d) => spots.map((q) => ({ x: q.x + d, y: q.y })))
    const ok = spots.find((q) => !shared(e, q) && free(q)) ?? spots.find(free) ?? beside().find(free)
    if (!ok) return false
    e.lx = ok.x
    e.ly = ok.y
    if (!e.tucked) ext.push(labelBox(e))
    return true
  }
  /**
   * The arrows that lead back up, over the finished drawing: nothing moves for them, and the bounds don't count them.
   * Each leaves its card beside its tag, runs up one clear column and goes in from the side or through the gap above.
   * The first clear way with room for its label wins: short, few corners, inside the drawing, off the others of its kind.
   */
  function tuckedArrows() {
    const X0 = Math.min(...ext.map((b) => b.x))
    const X1 = Math.max(...ext.map((b) => b.x + b.w))
    const M = 11
    const meets = (p: P, q: P, b: Box, m: number) => Math.min(p.x, q.x) < b.x + b.w + m && Math.max(p.x, q.x) > b.x - m && Math.min(p.y, q.y) < b.y + b.h + m && Math.max(p.y, q.y) > b.y - m
    const columns = [...new Set(cards.flatMap((b) => [b.x - 24, b.x - 38, b.x + b.w + 24, b.x + b.w + 38]).concat(X0 - 24, X0 - 44, X1 + 24, X1 + 44).map(Math.round))]
    /** Straight runs already drawn: the arrows down the page, then the others of their kind. */
    const drawnRuns: { p: P; q: P }[] = [...routeOf].filter(([e]) => !e.tucked).flatMap(([, r]) => { const pts = r(); return pts.slice(1).map((q, i) => ({ p: pts[i], q })) })
    const upright = (s: { p: P; q: P }) => Math.abs(s.p.x - s.q.x) < 1
    /** Two runs side by side, too close to tell apart. */
    const along = (s: { p: P; q: P }, t: { p: P; q: P }) => {
      const [v, w] = [upright(s), upright(t)]
      if (v !== w) return false
      const [a, b] = v ? (['x', 'y'] as const) : (['y', 'x'] as const)
      return Math.abs(s.p[a] - t.p[a]) < 9 && Math.min(Math.max(s.p[b], s.q[b]), Math.max(t.p[b], t.q[b])) - Math.max(Math.min(s.p[b], s.q[b]), Math.min(t.p[b], t.q[b])) > 6
    }
    /** The words of the labels placed so far. */
    const words = () => [...placed.keys()].map((e): Box => { const { w, h } = labelSize(e.labels, false); return e.kind === 'self' ? { x: e.lx - w, y: e.ly - h, w, h } : { x: e.lx - w / 2, y: e.ly - h / 2, w, h } })
    const ends = new Map<string, number>()
    for (const [source, list] of Object.entries(tags))
      list.forEach(({ target, labels }, row) => {
        const a = boxes[source]
        const b = boxes[target]
        // Beside its tag.
        const sy = a.y + a.h - 18 - (list.length - 1 - row) * TAG_ROW
        const base = { id: `${source}->${target}`, source, target, labels, tucked: true }
        if (source === target) {
          // Leaves beside its tag, comes back in beside the name.
          const ty = a.y + 22
          const [x, r] = [a.x, Math.min(16, (sy - ty) / 2)]
          const path = `M ${x} ${sy} L ${x - 26 + r} ${sy} Q ${x - 26} ${sy}, ${x - 26} ${sy - r} L ${x - 26} ${ty + r} Q ${x - 26} ${ty}, ${x - 26 + r} ${ty} L ${x - 4} ${ty}`
          const ls = labelSize(labels)
          const le: LaidEdge = { ...base, id: `${source}->self`, kind: 'self', path, lx: x - 10, ly: a.y - 4, tx: x - 4, ty, gx: x - 4, gy: ty }
          // Its label goes to the nearest clear spot around the loop: beside it, above, below, or further out.
          const at: P[] = [0, 12, 24, 36].flatMap((d) => [{ x: x - 34 - d, y: (sy + ty + ls.h) / 2 }, { x: x - 10 - d, y: a.y - 4 }, { x: x - 34, y: (sy + ty + ls.h) / 2 + d }, { x: x + ls.w - 34, y: a.y - 6 - d }, { x: x + ls.w - 34, y: a.y + a.h + 6 + ls.h + d }])
          const spot = at.find((q) => clearAt({ x: q.x - ls.w, y: q.y - ls.h, w: ls.w, h: ls.h })) ?? at[0]
          le.lx = spot.x
          le.ly = spot.y
          placed.set(le, labelBox(le))
          edges.push(le)
          return
        }
        const exits: { pts: P[]; cost: number }[] = [
          { pts: [{ x: a.x, y: sy }], cost: 0 },
          { pts: [{ x: a.x + a.w, y: sy }], cost: 0 },
          ...[0.14, 0.86].flatMap((f) => [14, 22].map((d) => ({ pts: [{ x: a.x + a.w * f, y: a.y }, { x: a.x + a.w * f, y: a.y - d }], cost: 60 }))),
          ...[0.14, 0.86].flatMap((f) => [14, 22].map((d) => ({ pts: [{ x: a.x + a.w * f, y: a.y + a.h }, { x: a.x + a.w * f, y: a.y + a.h + d }], cost: 120 }))),
        ]
        // Several into the same side of a card come in one under the other.
        const slot = (sideKey: string) => 24 + 12 * ((ends.get(`${target}|${sideKey}`) ?? 0) % 4)
        const entries: { pts: P[]; cost: number; key: string }[] = [
          { pts: [{ x: b.x - 4, y: b.y + slot('l') }], cost: 0, key: 'l' },
          { pts: [{ x: b.x + b.w + 4, y: b.y + slot('r') }], cost: 0, key: 'r' },
          ...[0.14, 0.86].flatMap((f) => [16, 24].map((d) => ({ pts: [{ x: b.x + b.w * f, y: b.y - d }, { x: b.x + b.w * f, y: b.y - 4 }], cost: 60, key: `t${f}` }))),
        ]
        const foreign = cards.filter((c) => c !== a && c !== b)
        // Far enough beside a card, or outside the drawing, for its label.
        const half = labelSize(labels).w / 2 + 8
        const lanes = [...new Set([...columns, ...cards.flatMap((c) => [c.x - half, c.x + c.w + half]).filter((x) => x > X0 && x < X1).map(Math.round), X0 - half, X1 + half])]
        const said = words()
        const ways: { pts: P[]; cost: number; key: string; outer: boolean }[] = []
        for (const out of exits)
          for (const into of entries)
            for (const c of lanes) {
              const from = out.pts[out.pts.length - 1]
              const to = into.pts[0]
              // Room to turn beside a card, and for the arrowhead.
              if ((out.pts.length === 1 && Math.abs(c - from.x) < 14) || (into.pts.length === 1 && Math.abs(c - to.x) < 20)) continue
              const pts = [...out.pts, { x: c, y: from.y }, { x: c, y: to.y }, ...into.pts].filter((p, i, l) => i === 0 || Math.abs(p.x - l[i - 1].x) + Math.abs(p.y - l[i - 1].y) > 0.5)
              let cost = out.cost + into.cost + 30 * pts.length + pts.slice(1).reduce((n, q, i) => n + Math.abs(q.x - pts[i].x) + Math.abs(q.y - pts[i].y), 0)
              if (c < X0 || c > X1) cost += 250
              ways.push({ pts, cost, key: into.key, outer: c === X0 - half || c === X1 + half })
            }
        ways.sort((u, v) => u.cost - v.cost)
        const clear = ({ pts }: { pts: P[] }) => {
          const legs = pts.slice(1).map((q, i) => [pts[i], q] as const)
          // Its own two cards: only the first and the last leg may touch them, from outside.
          return !legs.some(([p, q], i) => foreign.some((o) => meets(p, q, o, M)) || meets(p, q, a, i === 0 ? -1 : M) || meets(p, q, b, i === legs.length - 1 ? -1 : M))
        }
        /** The spot for its label nearest the middle of the way, on a straight part of it and clear of everything. */
        const ls = labelSize(labels)
        const word = labelSize(labels, false)
        const spotOn = (pts: P[], strict: boolean): P | undefined => {
          const all = dense(pts)
          const mid = all.length / 2
          return all.map((q, i) => ({ q, d: Math.abs(i - mid) })).sort((u, v) => u.d - v.d).find(({ q }) => pts.slice(1, -1).every((c) => Math.hypot(c.x - q.x, c.y - q.y) > 24) && clearAt({ x: q.x - ls.w / 2, y: q.y - ls.h / 2, w: ls.w, h: ls.h }) && !(strict && drawnRuns.some((t) => meets(t.p, t.q, { x: q.x - word.w / 2, y: q.y - word.h / 2, w: word.w, h: word.h }, 2))))?.q
        }
        /** Off the words of every label and off every other arrow, wherever there is another way. */
        const inTheWay = (pts: P[]) => {
          let cost = 0
          for (let i = 1; i < pts.length; i++) {
            const run = { p: pts[i - 1], q: pts[i] }
            for (const w of said) if (meets(run.p, run.q, w, 3)) cost += 900
            for (const t of drawnRuns) if (along(run, t)) cost += 300
          }
          return cost
        }
        let best: (typeof ways)[number] | undefined
        let spot: P | undefined
        let least = Infinity
        // The best few, then the ones outside the drawing, where there is always room for a label.
        let tried = 0
        for (const way of ways) {
          if (way.cost >= least) break
          if ((tried >= 250 && !way.outer) || !clear(way)) continue
          tried++
          const cost = way.cost + inTheWay(way.pts)
          if (cost >= least) continue
          // A label over another arrow only when no way does without, no room for it at all as the last resort.
          const on = spotOn(way.pts, true)
          const over = on ?? spotOn(way.pts, false)
          const total = cost + (on ? 0 : over ? 500 : 5000)
          if (total >= least) continue
          least = total
          best = way
          spot = over
        }
        // Walled in on every side: out below, up beside everything, in from above.
        const lane = X1 + 44
        const pts = best?.pts ?? [{ x: a.x + a.w * 0.86, y: a.y + a.h }, { x: a.x + a.w * 0.86, y: a.y + a.h + 14 }, { x: lane, y: a.y + a.h + 14 }, { x: lane, y: b.y - 16 }, { x: b.x + b.w * 0.86, y: b.y - 16 }, { x: b.x + b.w * 0.86, y: b.y - 4 }]
        const key = `${target}|${best?.key ?? 't0.86'}`
        ends.set(key, (ends.get(key) ?? 0) + 1)
        for (let i = 1; i < pts.length; i++) drawnRuns.push({ p: pts[i - 1], q: pts[i] })
        const tip = pts[pts.length - 1]
        const label = spot ?? dense(pts)[Math.floor(dense(pts).length / 2)]
        const le: LaidEdge = { ...base, kind: 'back', path: backPath(pts), lx: label.x, ly: label.y, tx: tip.x, ty: tip.y, gx: tip.x, gy: tip.y }
        routeOf.set(le, () => pts)
        if (!spot) slide(le)
        placed.set(le, labelBox(le))
        edges.push(le)
      })
  }

  // A long arrow is drawn with right angles, off the straight line dagre put its label on: the label goes to the
  // nearest spot of what is drawn, unless the arrow already runs through its words.
  for (const [e, routeNow] of routeOf) {
    const route = routeNow()
    const near = route.slice(1).map((q, i) => {
      const p = route[i]
      return { x: Math.max(Math.min(p.x, q.x), Math.min(Math.max(p.x, q.x), e.lx)), y: Math.max(Math.min(p.y, q.y), Math.min(Math.max(p.y, q.y), e.ly)) }
    })
    if (near.some((q) => atWords(e, q))) continue
    const spot = near.reduce((m, q) => (Math.hypot(q.x - e.lx, q.y - e.ly) < Math.hypot(m.x - e.lx, m.y - e.ly) ? q : m))
    e.lx = spot.x
    e.ly = spot.y
    ext.push(labelBox(e))
  }
  // Self-loops first (fixed), then the rest in drawing order, the ones that went around a card last.
  const turn = (e: LaidEdge) => (e.kind === 'self' ? 0 : detours.has(e) ? 2 : 1)
  for (const e of [...edges].sort((a, b) => turn(a) - turn(b))) {
    if (!e.labels.length) continue
    if ((!clearAt(labelBox(e)) || shared(e, { x: e.lx, y: e.ly })) && !slide(e)) {
      // A short arrow with no room of its own: it stays, and the label it covers gives way.
      const mine = labelBox(e)
      const under = [...placed].filter(([, b]) => overlaps(mine, b, GAP)).map(([o]) => o)
      placed.set(e, mine)
      for (const o of under) {
        const was = placed.get(o)!
        placed.delete(o)
        placed.set(o, slide(o) ? labelBox(o) : was)
      }
    }
    placed.set(e, labelBox(e))
  }

  tuckedArrows()

  const all = [...ext, ...drawn]
  const x0 = Math.min(...all.map((b) => b.x)) - 12
  const y0 = Math.min(...all.map((b) => b.y)) - 12
  const x1 = Math.max(...all.map((b) => b.x + b.w)) + 12
  const y1 = Math.max(...all.map((b) => b.y + b.h)) + 12
  return { boxes, edges, tags, width: x1 + 40, height: y1 + 40, bounds: { x0, y0, x1, y1 } }
}
