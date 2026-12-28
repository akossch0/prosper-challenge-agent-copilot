import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from 'react'
import { useReactFlow } from '@xyflow/react'
import { fullBounds, labelSize, layout, looseSteps, type Box, type Layout } from '../../layout'
import { endsCall, findStep, humanize, type Problem } from '../../logic'
import { ease, prefersReducedMotion } from '../../motion'
import { useStore, type LitPath } from '../../store'
import type { AgentDoc, Selection } from '../../types'
import { useLevel, type Level } from './level'

/** The lowest zoom you can reach by hand. */
export const MIN_ZOOM = 0.2
/** A graph too tall to show whole (see FIT_MIN_ZOOM_W) keeps this zoom, so text stays easy to read: it is top-aligned and scrolls. */
const FIT_MIN_ZOOM = 0.85
/**
 * Automatic fit goes down to this to show the whole graph, so an agent of up to about 15 steps (side lanes included) still shows
 * whole beside the inspector. Only a wider drawing keeps this zoom, centres on the step in focus and says that
 * some steps are off screen.
 */
const FIT_MIN_ZOOM_W = 0.68
/** At Outline names grow as you zoom out, so there the whole graph can show from further away. */
const FIT_MIN_ZOOM_OUTLINE = 0.4
const fitZoom = (availW: number, availH: number, bw: number, bh: number, min: number) =>
  Math.max(min, Math.min(availW / bw, availH / bh >= min ? availH / bh : FIT_MIN_ZOOM, 1))
/** Below the first zoom 12 px text can't be read: arrows are drawn heavier, and at Outline names are larger. More so below the second. */
export const SMALL = [0.65, 0.5]
const TOOLBAR = 60
/** Room kept free at the bottom while the delete picker is open, so it never covers a card. */
const PICKER_H = 64

/**
 * Card width (its height is 66, more with tags: see layout): 250, wider for a long name next to its tags (START, ENDS CALL, NOT CONNECTED, a problem count), up to 360.
 * Only what the document decides counts, so the layout never shifts during a call.
 */
function cardW(doc: AgentDoc, name: string, probs: Problem[]) {
  const st = findStep(doc, name)
  const loose = looseSteps(doc).includes(name)
  const counted = probs.some((p) => p.step === name && !(loose && p.code === 'unreachable_step'))
  const tags = (doc.initial_node === name ? 64 : 0) + (st && (st.end || endsCall(st)) ? 88 : 0) + (counted ? 46 : 0) + (loose ? (st?.edges.length ? 100 : 112) : 0)
  return Math.min(360, Math.max(250, Math.ceil(humanize(name).length * 7.9 + tags + 34)))
}

type Bounds = Layout['bounds']
type Viewport = { x: number; y: number; zoom: number }

/** The canvas and the drawing, in px: what a fit has to work with. `picker`: the delete picker takes the bottom. */
function room(el: HTMLElement, b: Bounds, picker: boolean) {
  const W = el.clientWidth
  const H = el.clientHeight - (picker ? PICKER_H : 0)
  const side = 24
  return { W, H, side, availW: W - 2 * side, availH: H - TOOLBAR - 24, bw: b.x1 - b.x0, bh: b.y1 - b.y0 }
}

/** What lies over the bottom of the canvas: the bar of global transitions at the left, the slider at the right. Before they are drawn: about their size. */
function corners(el: HTMLElement, doc: AgentDoc | undefined) {
  const at = el.getBoundingClientRect()
  const [bar, slider] = ['.globals', '.graph-level'].map((c) => el.querySelector(c)?.getBoundingClientRect())
  const top = el.clientHeight - 50
  const right = { top: slider?.width ? slider.top - at.top : top, x0: slider?.width ? slider.left - at.left : el.clientWidth - 176, x1: Infinity }
  if (bar?.width) return [{ top: bar.top - at.top, x0: 0, x1: bar.right - at.left }, right]
  if (!doc?.global_edges.length) return [right]
  return [{ top, x0: 0, x1: 134 + doc.global_edges.reduce((w, g) => w + humanize(g.function).length * 5.6 + 24, 0) }, right]
}

/**
 * The room the whole graph has to give up at the bottom so that no card is under those: 0 when none would be.
 * `v` is where the graph would be shown.
 */
function underBar(el: HTMLElement, doc: AgentDoc | undefined, boxes: Box[], v: Viewport) {
  const hit = corners(el, doc).filter((c) => boxes.some((b) => b.x * v.zoom + v.x < c.x1 + 6 && (b.x + b.w) * v.zoom + v.x > c.x0 - 6 && (b.y + b.h) * v.zoom + v.y > c.top - 6))
  return Math.max(0, ...hit.map((c) => el.clientHeight - c.top + 10 - 24))
}

/** How long the camera takes to bring an edit's card into view, before the edit plays. */
const PAN = 220
/** A previewed change shows with the steps around it down to this zoom, where a step's name can still be read. */
const FRAME_MIN_ZOOM = 0.6

/**
 * What the canvas shows and from where: the drawn document (which waits for a pan before an edit plays), its layout,
 * the first fit, and every later pan. `focus` is the step the UI points at when none is selected.
 */
export function useCamera(
  agentId: string,
  wrap: RefObject<HTMLDivElement | null>,
  { draft, probs, sel, focus, live, lit, now, frame, level, whole, walk }: { /** Steps are coming in one by one: all of the drawing shows from the start. */ whole: boolean; /** The path that breaks a guideline, on its way. */ walk: { at: number; all: string[]; end: string[]; steps: string[]; ended: boolean } | null; /** How much is shown: a fit takes in the arrows that lead back up only where they are drawn. */ level: Level; /** The step a running call is in. */ live: string | null; /** The steps a previewed change is about, and those with their direct neighbours: framed when the preview turns on. `arrows`: its transitions, by id. */ frame: { key: string; changed: string[]; around: string[]; arrows: Map<string, unknown> } | null; draft: AgentDoc | undefined; probs: Problem[]; sel: Selection; focus: string | null | undefined; lit: LitPath | null; now: (step: string) => string },
) {
  const rf = useReactFlow()
  /** The step a delete is waiting on: its picker takes the bottom of the canvas. */
  const pending = useStore((s) => (s.pendingDelete?.agentId === agentId ? s.pendingDelete.step : null))
  const selStep = sel?.kind === 'step' ? sel.name : sel?.kind === 'edge' && !sel.global ? sel.source : null

  // ---- camera ----
  // Opening an agent frames it once; after that only the Fit button re-fits. An edit keeps the pan and zoom. When the
  // card it adds (or the step it selects) would land off screen, the view first pans the least distance that shows
  // it, and the edit plays once it has: the drawing shown here waits for that pan.
  const [framed, setFramed] = useState(false)
  const framedRef = useRef(false)
  framedRef.current = framed
  const sizeOf = useCallback((d: AgentDoc) => (n: string) => ({ w: cardW(d, n, probs), h: 66 }), [probs])
  /** Where a pan under way will end. A second one starts from there: one on top of the other ends in the same place every time. */
  const aim = useRef<{ v: Viewport; until: number } | null>(null)
  const moveTo = useCallback(
    (v: Viewport, opts?: { duration: number; ease?: (t: number) => number }) => {
      aim.current = opts ? { v, until: performance.now() + opts.duration } : null
      void rf.setViewport(v, opts)
    },
    [rf],
  )
  const viewNow = useCallback(() => (aim.current && performance.now() < aim.current.until ? aim.current.v : rf.getViewport()), [rf])
  /** The viewport that shows these boxes with the least pan from where it is now, or null if they already show. */
  const panToShow = useCallback(
    (bs: Box[], picker = false) => {
      const el = wrap.current
      if (!el || !bs.length) return null
      const v = viewNow()
      const W = el.clientWidth
      const H = el.clientHeight - (picker ? PICKER_H : 0)
      const z = v.zoom
      const x0 = Math.min(...bs.map((b) => b.x)) * z + v.x
      const x1 = Math.max(...bs.map((b) => b.x + b.w)) * z + v.x
      const y0 = Math.min(...bs.map((b) => b.y)) * z + v.y
      const y1 = Math.max(...bs.map((b) => b.y + b.h + 14)) * z + v.y
      const L = 24
      const R = W - 24
      const T = TOOLBAR + 8
      // Above the bar of global transitions and the slider.
      const B = H - (picker ? 24 : 64)
      const shift = (a0: number, a1: number, lo: number, hi: number) => (a0 < lo ? lo - a0 : a1 > hi ? Math.max(hi - a1, lo - a0) : 0)
      const dx = shift(x0, x1, L, R)
      const dy = shift(y0, y1, T, B)
      if (Math.abs(dx) < 1 && Math.abs(dy) < 1) return null
      return { x: v.x + dx, y: v.y + dy, zoom: z }
    },
    [viewNow, wrap],
  )
  /** The document to draw as of now: the draft, or a previewed change. */
  const latestDraft = useRef(draft)
  latestDraft.current = draft
  const [view, setView] = useState<{ agentId: string; doc: AgentDoc | undefined; panTo?: Viewport }>({ agentId, doc: draft })
  if (view.agentId !== agentId) setView({ agentId, doc: draft })
  else if (view.doc !== draft && !view.panTo) {
    let panTo: Viewport | null = null
    // A previewed change is framed by itself (below).
    if (view.doc && draft?.nodes.length && framedRef.current && !frame && !whole) {
      // The cards to keep in view: the steps this edit added, else the selected step, else a selected arrow's ends.
      const had = new Set(view.doc.nodes.map((n) => n.id))
      const st = useStore.getState().sel
      const names = draft.nodes.filter((n) => !had.has(n.id)).map((n) => n.name)
      if (!names.length && st?.kind === 'step' && findStep(draft, st.name)) names.push(st.name)
      // A selected arrow (one just drawn or redirected): both its ends.
      if (!names.length && st?.kind === 'edge' && !st.global) {
        const e = findStep(draft, st.source)?.edges.find((x) => x.id === st.id)
        if (e) names.push(st.source, e.target)
      }
      if (names.length) {
        const L = layout(draft, { key: agentId, sizeOf: sizeOf(draft) })
        panTo = panToShow(names.map((n) => L.boxes[n]).filter(Boolean))
      }
    }
    setView(panTo ? { ...view, panTo } : { agentId, doc: draft })
  }
  const doc = view.agentId === agentId ? view.doc : draft
  useEffect(() => {
    if (!view.panTo) return
    const reduce = prefersReducedMotion()
    moveTo(view.panTo, reduce ? undefined : { duration: PAN, ease })
    const t = setTimeout(() => setView({ agentId, doc: latestDraft.current }), reduce ? 0 : PAN + 20)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view.panTo])
  const lay = useMemo(() => (doc?.nodes.length ? layout(doc, { key: agentId, sizeOf: sizeOf(doc) }) : null), [doc, sizeOf, agentId])

  // ---- fitting ----
  // With no step selected, keep in view the step the UI points at: a global's target, the live step, or the start.
  const focusStep = selStep ?? focus ?? doc?.initial_node ?? null
  const pickedEdge = sel?.kind === 'edge' && !sel.global ? { source: sel.source, id: sel.id } : null
  const bounds = useMemo(() => (lay && level === 'everything' ? fullBounds(lay) : lay?.bounds), [lay, level])
  const latest = useRef({ lay, bounds, level, focusStep, pending, selEdge: pickedEdge, selStep, live })
  latest.current = { lay, bounds, level, focusStep, pending, selEdge: pickedEdge, selStep, live }

  const fitBounds = useCallback(
    (b: Bounds) => {
      const el = wrap.current
      if (!el) return
      const { lay: L, pending: p } = latest.current
      const { W, side, availW, availH: full, bw, bh } = room(el, b, !!p)
      // Never above 1, so text is the same size on every agent.
      // The Fit button shows the whole graph, however small; automatic fits (fitView) keep text readable.
      const show = (availH: number): Viewport => {
        const z = Math.max(MIN_ZOOM, Math.min(availW / bw, availH / bh, 1))
        const x = bw * z <= availW ? (W - bw * z) / 2 - b.x0 * z : side - b.x0 * z
        const y = bh * z <= availH ? TOOLBAR + (availH - bh * z) / 2 - b.y0 * z : TOOLBAR - b.y0 * z
        return { x, y, zoom: z }
      }
      const v = show(full)
      const less = L && !p ? underBar(el, latestDraft.current, Object.values(L.boxes), v) : 0
      moveTo(less ? show(full - less) : v, { duration: 200 })
    },
    [moveTo, wrap],
  )

  /** Steps left out of the automatic fit (the drawing is wider than the canvas even at the lowest automatic zoom). */
  const [offscreen, setOffscreen] = useState(false)

  /**
   * Fit everything at a readable zoom. When even the lowest automatic zoom can't show the whole width, keep the step
   * in focus (the selected one, else the start) and as much of its neighbourhood as fits, and say some are off screen.
   */
  const fitView = useCallback(
    (): Viewport | null => {
      const { lay: L, bounds: b, level: lv, focusStep: s, pending: p, selEdge: se } = latest.current
      const el = wrap.current
      if (!L || !b || !el?.clientWidth) return null
      const min = lv === 'outline' ? FIT_MIN_ZOOM_OUTLINE : FIT_MIN_ZOOM_W
      const { W, H, side, availW, availH, bw, bh } = room(el, b, !!p)
      const z = fitZoom(availW, availH, bw, bh, min)
      const d = latestDraft.current
      const wide = bw * z > availW + 1
      setOffscreen(wide)
      const clampY = (y: number) => Math.min(TOOLBAR - b.y0 * z, Math.max(H - 24 - b.y1 * z, y))
      const span = (bs: Box[]) => ({
        x0: Math.min(...bs.map((x) => x.x)),
        x1: Math.max(...bs.map((x) => x.x + x.w)),
        y0: Math.min(...bs.map((x) => x.y)),
        y1: Math.max(...bs.map((x) => x.y + x.h)),
      })
      const f = s ? L.boxes[s] : undefined
      if (!wide) {
        // Everything fits across: centre it. A tall graph scrolls to the focus step.
        const x = (W - bw * z) / 2 - b.x0 * z
        if (bh * z > availH) return { x, y: clampY(f ? TOOLBAR + 40 - f.y * z : TOOLBAR - b.y0 * z), zoom: z }
        const v = { x, y: TOOLBAR + (availH - bh * z) / 2 - b.y0 * z, zoom: z }
        // Clear of what lies over the bottom corners, if that takes only a little more zoom.
        const h = availH - (p ? 0 : underBar(el, d, Object.values(L.boxes), v))
        const z1 = Math.min(z, h / bh)
        if (h === availH || z1 < min - 0.03) return v
        return { x: (W - bw * z1) / 2 - b.x0 * z1, y: TOOLBAR + (h - bh * z1) / 2 - b.y0 * z1, zoom: z1 }
      }
      // What must stay in view: the step in focus and, with an arrow selected, its label and both ends.
      const must: Box[] = f ? [f] : []
      const picked = se ? L.edges.find((e) => e.source === se.source && e.labels.some((l) => l.id === se.id)) : undefined
      if (picked) {
        const ls = labelSize(picked.labels)
        must.push(picked.kind === 'self' ? { x: picked.lx - ls.w, y: picked.ly - ls.h, w: ls.w, h: ls.h } : { x: picked.lx - ls.w / 2, y: picked.ly - ls.h / 2, w: ls.w, h: ls.h })
        for (const n of [picked.source, picked.target]) if (L.boxes[n]) must.push(L.boxes[n])
      }
      // The neighbourhood of the focus step: the steps it leads to and from, and the lanes of its arrows.
      const near: Box[] = [...must]
      if (s && d && f) {
        const names = new Set([s])
        for (const e of findStep(d, s)?.edges ?? []) names.add(e.target)
        for (const n of d.nodes) if (n.edges.some((e) => e.target === s)) names.add(n.name)
        for (const n of names) if (L.boxes[n]) near.push(L.boxes[n])
        for (const e of L.edges)
          if (e.kind === 'back' && !e.tucked && (e.source === s || e.target === s)) {
            const ls = labelSize(e.labels)
            near.push({ x: e.lx - ls.w / 2, y: e.ly - ls.h / 2, w: ls.w, h: ls.h })
          }
      }
      const cards = Object.values(L.boxes)
      const fits = (bs: Box[]) => bs.length > 0 && (span(bs).x1 - span(bs).x0) * z <= availW
      // Candidates, best first: every card (centred on the drawing), the neighbourhood, what must stay, the step alone.
      const allCards = [...cards, ...must]
      const frame = fits(allCards) ? { bs: allCards, centre: (b.x0 + b.x1) / 2 } : fits(near) ? { bs: near } : fits(must) ? { bs: must } : f ? { bs: [f] } : null
      // Never scrolled past the drawing's own edges, and the framed boxes kept within [24, W - 24].
      let lo = W - side - b.x1 * z
      let hi = side - b.x0 * z
      let pref = (W - bw * z) / 2 - b.x0 * z
      if (frame) {
        const sp = span(frame.bs)
        lo = Math.max(lo, side - sp.x0 * z)
        hi = Math.min(hi, W - side - sp.x1 * z)
        pref = W / 2 - (frame.centre ?? (sp.x0 + sp.x1) / 2) * z
      }
      const x = Math.max(lo, Math.min(hi, pref))
      let y: number
      if (bh * z <= availH) y = TOOLBAR + (availH - bh * z) / 2 - b.y0 * z
      else if (frame?.bs === allCards) y = clampY(f ? TOOLBAR + 40 - f.y * z : TOOLBAR - b.y0 * z)
      else {
        const ny = span(near.length ? near : [{ x: 0, y: b.y0, w: 0, h: 0 }])
        const n0 = ny.y0 - 40
        const n1 = ny.y1 + 40
        y = clampY((n1 - n0) * z <= availH ? TOOLBAR + (availH - (n1 - n0) * z) / 2 - n0 * z : TOOLBAR - n0 * z)
      }
      return { x, y, zoom: z }
    },
    [agentId, wrap],
  )

  // Frame an agent once, when it opens (or gets its first step). The canvas is measured first, then React Flow
  // mounts already at the fitted viewport, both before the browser paints: the first frame is the framed graph.
  // (The graph remounts per agent, so this also covers switching agents, and no motion plays on mount.)
  const [initVp, setInitVp] = useState<Viewport | null>(null)
  // Opened behind another tab, it has no size yet: it is framed once it shows.
  const [sized, setSized] = useState(false)
  useLayoutEffect(() => {
    const el = wrap.current
    if (!el || sized) return
    if (el.clientWidth) return setSized(true)
    const ro = new ResizeObserver(() => el.clientWidth && setSized(true))
    ro.observe(el)
    return () => ro.disconnect()
  }, [sized, wrap, lay])
  useLayoutEffect(() => {
    if (!lay || initVp || !sized) return
    const v = fitView()
    if (!v) return
    setInitVp(v)
    setFramed(true)
  }, [lay, initVp, fitView, sized])

  /** The zoom at which these cards fill the canvas, with room around them for their arrows. Never above full size. */
  const around = (bs: Box[]) => ({ x0: Math.min(...bs.map((b) => b.x)) - 30, x1: Math.max(...bs.map((b) => b.x + b.w)) + 30, y0: Math.min(...bs.map((b) => b.y)) - 24, y1: Math.max(...bs.map((b) => b.y + b.h)) + 24 })
  const zoomOn = (bs: Box[]) => {
    const { availW, availH, bw, bh } = room(wrap.current!, around(bs), false)
    return Math.max(MIN_ZOOM, Math.min(availW / bw, availH / bh, 1))
  }
  const frameBoxes = (bs: Box[]) => {
    const el = wrap.current
    if (!el || !bs.length) return
    const { x0, x1, y0, y1 } = around(bs)
    const { W, H } = room(el, { x0, x1, y0, y1 }, false)
    const zoom = zoomOn(bs)
    setOffscreen(false)
    moveTo({ x: (W - (x0 + x1) * zoom) / 2, y: (TOOLBAR + H - 24 - (y0 + y1) * zoom) / 2, zoom }, { duration: 260 })
  }

  // A first draft coming in: all of it, also after more was written. Where its cards get too small to read, only names show.
  useEffect(() => {
    if (!whole || !framed) return
    // The canvas takes no move until it has mounted. The first step comes in after this.
    const t = setTimeout(() => {
      const all = latest.current.bounds
      if (!all || !wrap.current) return
      const { availW, availH, bw, bh } = room(wrap.current, all, false)
      if (Math.min(availW / bw, availH / bh) < FIT_MIN_ZOOM_W) useLevel.setState({ level: 'outline' })
      setOffscreen(false)
      fitBounds(all)
    }, 60)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [whole, framed, doc?.nodes.length])

  // The path that breaks a guideline: all of it from the start, so nothing moves while it is walked. Too long for that,
  // the view goes along and ends where it goes wrong.
  const goesAlong = useRef(false)
  useEffect(() => {
    if (!walk || !framed) return
    const t = setTimeout(() => {
      const L = latest.current.lay
      if (!L || !wrap.current) return
      const boxes = (names: string[]) => names.map((n) => L.boxes[n]).filter((b): b is Box => !!b)
      const here = boxes(walk.steps.slice(-1))
      if (!walk.steps.length) {
        goesAlong.current = zoomOn(boxes(walk.all)) < FRAME_MIN_ZOOM
        return frameBoxes(boxes(goesAlong.current ? walk.all.slice(0, 3) : walk.all))
      }
      if (!goesAlong.current) return
      if (walk.ended) return frameBoxes(zoomOn(boxes(walk.end)) >= FRAME_MIN_ZOOM ? boxes(walk.end) : here)
      const v = panToShow(here)
      if (v) moveTo(v, { duration: PAN, ease })
    }, 40)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [walk?.at, walk?.steps.length, walk?.ended, framed])

  // The step panel's Show on graph: bring the step into view (pan only if needed) and pulse its accent.
  const reveal = useStore((s) => (s.reveal?.agentId === agentId ? s.reveal : null))
  useEffect(() => {
    if (!reveal || !framed) return
    const t = setTimeout(() => {
      const b = latest.current.lay?.boxes[reveal.name]
      if (b && reveal.close) return frameBoxes([b])
      const v = b && panToShow([b])
      if (v) moveTo(v, { duration: 200 })
    }, 40)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reveal?.at, framed])

  // A running call: the view follows it from step to step, with the least pan.
  useEffect(() => {
    if (!live || !framed) return
    const t = setTimeout(() => {
      const b = latest.current.lay?.boxes[live]
      const v = b && panToShow([b])
      if (v) moveTo(v, { duration: 200 })
    }, 60)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live, framed])

  // An applied change may have grown the graph anywhere: show all of it.
  const fitAt = useStore((s) => (s.fitGraph?.agentId === agentId ? s.fitGraph.at : 0))
  useEffect(() => {
    if (!fitAt || !framed) return
    const t = setTimeout(() => {
      if (!latest.current.lay) return
      fitBounds(latest.current.bounds!)
      setOffscreen(false)
    }, PAN + 60)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fitAt])

  // A call's path shown on the graph: pan only if part of it is off screen. Asked for on a stored
  // call and too long for the canvas as it is, the graph gets small enough to show all of it.
  // One that goes on is followed from step to step instead, as above.
  const litKey = lit && !lit.live ? `${lit.callId ?? ''}|${lit.at ?? ''}|${lit.steps.join('>')}` : ''
  useEffect(() => {
    if (!litKey || !framed) return
    const t = setTimeout(() => {
      const L = latest.current.lay
      const bs = (useStore.getState().lit?.steps ?? []).map((n) => L?.boxes[now(n)]).filter((b): b is Box => !!b)
      const v = panToShow(bs)
      if (!v) return
      const [el, y0, y1] = [wrap.current!, Math.min(...bs.map((b) => b.y)), Math.max(...bs.map((b) => b.y + b.h))]
      const [x0, x1] = [Math.min(...bs.map((b) => b.x)), Math.max(...bs.map((b) => b.x + b.w))]
      const fits = (x1 - x0) * v.zoom <= el.clientWidth - 48 && (y1 - y0) * v.zoom <= el.clientHeight - TOOLBAR - 86
      if (fits) return moveTo(v, { duration: 200 })
      if (lit?.at && latest.current.bounds) return fitBounds(latest.current.bounds)
      // A call that just ended: where it ended stays in view.
      const end = panToShow(bs.slice(-1))
      if (end) moveTo(end, { duration: 200 })
    }, 40)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [litKey, framed])

  // A previewed change is framed once, when it turns on (and when it grows a step): never while it stays the same.
  // It fills the canvas, with the steps next to it, or without them where that would be too small to read. Off again:
  // the whole graph.
  const frameKey = frame?.changed.length ? `${frame.key}|${frame.changed.length}` : ''
  const wasFramed = useRef(false)
  const frameChange = useRef<() => void>(() => {})
  frameChange.current = () => {
    // One of its steps was asked for by name.
    if (reveal?.close && Date.now() - reveal.at < 600) return
    const L = latest.current.lay
    if (!L || !wrap.current) return
    const boxes = (names: string[]) => names.map((n) => L.boxes[n]).filter((b): b is Box => !!b)
    // Its arrows can go around the steps: their names are in the picture too.
    const names = L.edges.filter((e) => frame && e.labels.some((l) => frame.arrows.has(l.id))).map((e) => {
      const { w, h } = labelSize(e.labels)
      return { x: e.lx - w / 2, y: e.ly - h / 2, w, h }
    })
    const [all, changed] = [frame?.around, frame?.changed].map((steps) => [...boxes(steps ?? []), ...names])
    if (!changed.length) {
      setOffscreen(false)
      return fitBounds(latest.current.bounds!)
    }
    frameBoxes(zoomOn(all) >= FRAME_MIN_ZOOM ? all : changed)
  }
  useEffect(() => {
    if (!framed || (!frameKey && !wasFramed.current)) return
    wasFramed.current = !!frameKey
    const t = setTimeout(() => frameChange.current(), 60)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [frameKey, framed])

  // The delete picker takes the bottom of the canvas: make room for it, and give it back when it closes.
  useEffect(() => {
    if (!pending) return
    const t = setTimeout(() => {
      const b = latest.current.lay?.boxes[pending]
      const v = b && panToShow([b], true)
      if (v) moveTo(v, { duration: 200 })
    }, 30)
    return () => clearTimeout(t)
  }, [pending, panToShow, moveTo])

  // Re-fit when the graph area changes size (inspector opens or closes).
  useEffect(() => {
    const el = wrap.current
    if (!el) return
    let w = el.clientWidth
    let h = el.clientHeight
    let copilot = useStore.getState().copilotOpen
    let t: ReturnType<typeof setTimeout> | null = null
    const ro = new ResizeObserver(() => {
      // Behind another tab it has no size: nothing to do until it shows again.
      if (!el.clientWidth || (Math.abs(el.clientWidth - w) < 2 && Math.abs(el.clientHeight - h) < 2)) return
      const { bounds: all, live: calling } = latest.current
      const at = viewNow()
      const whole = !!all && all.x0 * at.zoom + at.x >= -1 && all.x1 * at.zoom + at.x <= w + 1 && all.y0 * at.zoom + at.y >= -1 && all.y0 * at.zoom + at.y < h / 2
      w = el.clientWidth
      h = el.clientHeight
      if (t) clearTimeout(t)
      // Beside the copilot room is short: with no step in focus, the whole graph stays in view.
      const s = useStore.getState()
      const beside = (s.copilotOpen || copilot) && !latest.current.selStep && !latest.current.live
      copilot = s.copilotOpen
      // And one that was in view from side to side, at its top, stays so: as it opens, a tall one goes on below.
      if (beside || (whole && !calling && !latest.current.selStep)) {
        t = setTimeout(() => {
          frameChange.current()
          setOffscreen(false)
        }, 40)
        return
      }
      // A tab opened or closed beside it: keep the zoom, and pan only if the step in focus (the selected one, or the
      // one a live call is in) went out of view.
      let tries = 0
      const show = () => {
        const { lay: L, selStep, live: at } = latest.current
        const s = selStep ?? at
        const b = s ? L?.boxes[s] : undefined
        // A step just added is drawn once the first pan is over.
        if (s && !b && tries++ < 10) return void (t = setTimeout(show, 40))
        const v = b && panToShow([b])
        if (v) moveTo(v, { duration: 200 })
      }
      t = setTimeout(show, 40)
    })
    ro.observe(el)
    return () => {
      ro.disconnect()
      if (t) clearTimeout(t)
    }
  }, [panToShow, moveTo, wrap])

  /** The Fit button. */
  const fitAll = () => {
    if (!bounds) return
    fitBounds(bounds)
    setOffscreen(false)
  }

  return { doc, lay, framed, framedRef, initVp, offscreen, fitAll }
}
