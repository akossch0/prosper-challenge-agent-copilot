import { useCallback, useState, type RefObject } from 'react'
import { useStore } from '../../store'

export type DragStart = { onClick?: () => void; onDrop: (target: string) => void }

/** Dragging a new arrow from a step's "+", or an arrow's tip onto another step. A press without a move is a click. */
export function useArrowDrag(agentId: string, wrap: RefObject<HTMLDivElement | null>) {
  /** A drag in progress from a step's handle or an arrow's tip, in px inside the graph area. */
  const [drag, setDrag] = useState<{ x0: number; y0: number; x: number; y: number; over: string | null } | null>(null)

  const startDrag = useCallback((ev: React.PointerEvent, d: DragStart) => {
    if (ev.button !== 0 || !wrap.current) return
    ev.stopPropagation()
    ev.preventDefault()
    const r = wrap.current.getBoundingClientRect()
    const x0 = ev.clientX - r.left
    const y0 = ev.clientY - r.top
    let moved = false
    // Nodes are keyed by step id (so a rename glides instead of remounting); drops name the step.
    const stepAt = (cx: number, cy: number) => {
      const id = document.elementFromPoint(cx, cy)?.closest('.react-flow__node')?.getAttribute('data-id')
      return (id && useStore.getState().agents[agentId]?.draft.nodes.find((n) => n.id === id)?.name) || null
    }
    // The pointer lands on a card after a drag: swallow the click that follows, so it doesn't select the step
    // instead of what the drop selected (a self-loop dropped on its own card).
    const swallow = (e: MouseEvent) => {
      e.stopPropagation()
      e.preventDefault()
    }
    const move = (e: PointerEvent) => {
      if (!moved && Math.hypot(e.clientX - ev.clientX, e.clientY - ev.clientY) < 5) return
      moved = true
      setDrag({ x0, y0, x: e.clientX - r.left, y: e.clientY - r.top, over: stepAt(e.clientX, e.clientY) })
    }
    const up = (e: PointerEvent) => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      setDrag(null)
      if (!moved) return d.onClick?.()
      window.addEventListener('click', swallow, { capture: true, once: true })
      setTimeout(() => window.removeEventListener('click', swallow, { capture: true }), 0)
      const t = stepAt(e.clientX, e.clientY)
      if (t) d.onDrop(t)
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
  }, [agentId, wrap])

  return { drag, startDrag }
}
