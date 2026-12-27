import { useEffect, useMemo, useRef, useState } from 'react'

/** The step (by id) under the pointer or with the focus. On an arrow or a tag: where it starts, and its target. */
export type Pointed = { step: string; target: string | null }

/** Time to get from a card or its tag to the label or the tip of the arrow it drew, over whatever lies between. */
const LINGER = 400
/** Resting on another card or arrow this long points at that one instead: passing over it on the way doesn't. */
const SETTLE = 220

/** What is pointed at, by listening on the whole canvas. While `held` (a drag under way) nothing changes. */
export function usePointed(held: boolean) {
  const [pointed, setPointed] = useState<Pointed | null>(null)
  const heldNow = useRef(held)
  heldNow.current = held
  const now = useRef<Pointed | null>(null)
  const leaving = useRef<ReturnType<typeof setTimeout>>(undefined)
  const settling = useRef<ReturnType<typeof setTimeout>>(undefined)
  useEffect(() => () => [leaving.current, settling.current].forEach(clearTimeout), [])
  const point = useMemo(() => {
    const set = (p: Pointed | null) => {
      if (heldNow.current) return
      clearTimeout(leaving.current)
      clearTimeout(settling.current)
      now.current = p
      setPointed(p)
    }
    const leave = () => {
      clearTimeout(settling.current)
      clearTimeout(leaving.current)
      leaving.current = setTimeout(() => set(null), LINGER)
    }
    // A card that slid under a pointer at rest (an edit moved it) isn't pointed at, until the pointer moves on it.
    let at = ''
    let slid = false
    const to = (ev: React.SyntheticEvent) => {
      if (ev.type === 'pointerover') {
        const { clientX, clientY } = ev as React.PointerEvent
        slid = at === `${clientX},${clientY}`
        at = `${clientX},${clientY}`
        if (slid) return
      }
      if (heldNow.current) return
      const el = ev.target as Element
      const arrow = el.closest('[data-from]')
      // A click leaves the focus on a label. Only the keyboard points with it.
      if (arrow && ev.type === 'focus' && !el.matches(':focus-visible')) return
      const step = arrow?.getAttribute('data-from') ?? el.closest('.react-flow__node')?.getAttribute('data-id')
      // An arrow it lit: that stays lit on the way over it.
      if (arrow?.hasAttribute('data-lit')) clearTimeout(leaving.current)
      else if (now.current && (arrow || !step)) leave()
      if (!step) return clearTimeout(settling.current)
      const next = { step, target: el.closest('[data-target]')?.getAttribute('data-target') ?? null }
      const was = now.current
      if (was?.step === step && was.target === next.target) {
        clearTimeout(settling.current)
        return clearTimeout(leaving.current)
      }
      // The first one, one on the same card, or the focus counts at once. Another card or arrow may only be on the way.
      if (!was || (was.step === step && !arrow) || ev.type === 'focus') return set(next)
      clearTimeout(settling.current)
      settling.current = setTimeout(() => set(next), SETTLE)
    }
    const move = (ev: React.PointerEvent) => {
      const same = at === `${ev.clientX},${ev.clientY}`
      at = `${ev.clientX},${ev.clientY}`
      if (!slid || same) return
      slid = false
      to(ev)
    }
    return { onPointerOver: to, onPointerMove: move, onPointerLeave: () => now.current && leave(), onFocus: to, onBlur: leave }
  }, [])
  return { pointed, point }
}
