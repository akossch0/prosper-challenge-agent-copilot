import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react'
import type { Layout } from '../../layout'
import { diffLayouts, DRAW, DRAW_DELAY, ease, GLIDE, HOLD, polyline, prefersReducedMotion, sample, type Motion } from '../../motion'
import { useStore } from '../../store'
import type { AgentDoc } from '../../types'

/**
 * Plays an edit: compares each new layout with the last one drawn (motion.ts) and animates the difference. Nothing
 * plays before the first frame (`framed`). `draft` is what is edited: while it stays the same, `doc` only shows or hides
 * a proposed change, which moves but isn't lit up as an edit. `swapping` counts whole-draft swaps, which crossfade instead.
 */
export function useEditMotion(agentId: string, wrap: RefObject<HTMLDivElement | null>, { doc, draft, lay, framed }: { doc: AgentDoc | undefined; draft: AgentDoc | undefined; lay: Layout | null; framed: RefObject<boolean> }) {
  const [motion, setMotion] = useState<Motion | null>(null)
  const swapAt = useStore((s) => (s.swap?.agentId === agentId ? s.swap.at : 0))
  const [swapping, setSwapping] = useState(0)

  // Compare each new layout with the last one drawn and play the difference.
  const prevSnap = useRef<{ agentId: string; doc: AgentDoc; draft: AgentDoc | undefined; lay: Layout; swapAt: number } | null>(null)
  const seq = useRef(0)
  /** What each arrow shows mid-bend, so a new edit bends on from there. */
  const shown = useRef(new Map<string, string>())
  const frames = useRef(new Set<number>())
  const timers = useRef(new Set<ReturnType<typeof setTimeout>>())
  const probe = useRef<SVGPathElement>(null)
  const later = (fn: () => void, ms: number) => {
    const t = setTimeout(() => {
      timers.current.delete(t)
      fn()
    }, ms)
    timers.current.add(t)
  }
  useEffect(
    () => () => {
      for (const t of timers.current) clearTimeout(t)
      for (const f of frames.current) cancelAnimationFrame(f)
    },
    [],
  )
  useLayoutEffect(() => {
    const p = prevSnap.current
    if (!doc || !lay) {
      prevSnap.current = null
      return
    }
    prevSnap.current = { agentId, doc, draft, lay, swapAt }
    if (!p || p.lay === lay || p.agentId !== agentId || !framed.current) return
    if (p.swapAt !== swapAt) {
      // A whole new draft (a restored version): crossfade, no per-change motion.
      setMotion(null)
      setSwapping((n) => n + 1)
      return
    }
    const reduce = prefersReducedMotion()
    const m = diffLayouts(p, { doc, lay }, ++seq.current)
    if (p.draft === draft) {
      m.accentSteps.clear()
      m.accentEdges.clear()
    }
    if (reduce) {
      // No movement: the accent alone says what changed.
      m.grow.clear()
      m.draw.clear()
      m.drawn.clear()
      m.newLabels.clear()
      m.tween.clear()
      m.cardGhosts = []
      m.edgeGhosts = []
    }
    setMotion(m)
    const root = wrap.current
    if (!reduce && root && probe.current) {
      const pathOf = (k: string) => root.querySelector<SVGPathElement>(`path.edge-path[data-k="${CSS.escape(k)}"]`)
      // Bend surviving arrows: sample the old and new shapes at the same fractions of their length and blend.
      for (const [k, from0] of m.tween) {
        const el = pathOf(k)
        if (!el) continue
        const to = el.getAttribute('d') ?? ''
        const a = sample(probe.current, shown.current.get(k) ?? from0)
        const b = sample(probe.current, to)
        const t0 = performance.now()
        const step = (now: number) => {
          const u = Math.min(1, (now - t0) / GLIDE)
          const e = ease(u)
          const d = u >= 1 ? to : polyline(a.map(([x, y], i) => [x + (b[i][0] - x) * e, y + (b[i][1] - y) * e]))
          // A newer edit may have replaced this arrow's shape: stop, it bends on from here.
          if (el.dataset.tween !== String(m.seq)) return
          el.setAttribute('d', d)
          if (u < 1) {
            shown.current.set(k, d)
            const f = requestAnimationFrame(step)
            frames.current.add(f)
          } else shown.current.delete(k)
        }
        el.dataset.tween = String(m.seq)
        el.setAttribute('d', shown.current.get(k) ?? from0)
        frames.current.add(requestAnimationFrame(step))
      }
      // Draw new arrows from source to target, arrowhead last.
      for (const k of m.draw) {
        const el = pathOf(k)
        if (!el) continue
        el.dataset.tween = String(m.seq)
        el.dataset.draw = String(m.seq)
        shown.current.delete(k)
        el.setAttribute('pathLength', '1')
        el.style.strokeDasharray = '1 1'
        el.style.strokeDashoffset = '1'
        el.setAttribute('marker-end', '')
        later(() => {
          if (el.dataset.draw !== String(m.seq)) return
          el.style.transition = `stroke-dashoffset ${DRAW}ms ease-in-out`
          el.style.strokeDashoffset = '0'
        }, DRAW_DELAY)
        later(() => {
          if (el.dataset.draw !== String(m.seq)) return
          el.style.transition = ''
          el.style.strokeDasharray = ''
          el.style.strokeDashoffset = ''
          el.removeAttribute('pathLength')
          el.setAttribute('marker-end', el.dataset.marker ?? 'url(#arr)')
        }, DRAW_DELAY + DRAW)
      }
    }
    if (m.draw.size) later(() => setMotion((x) => (x?.seq === m.seq ? { ...x, draw: new Set() } : x)), DRAW_DELAY + DRAW)
    // Ghosts and the grow class go once played; the accent holds, then fades.
    later(() => setMotion((x) => (x?.seq === m.seq ? { ...x, cardGhosts: [], edgeGhosts: [], grow: new Set(), newLabels: new Set() } : x)), DRAW_DELAY + DRAW + 300)
    later(() => setMotion((x) => (x?.seq === m.seq ? { ...x, accent: 'off' } : x)), HOLD)
    later(() => setMotion((x) => (x?.seq === m.seq ? null : x)), HOLD + 900)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lay])

  return { motion, swapping, probe }
}
