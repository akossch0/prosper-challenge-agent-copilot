import { useEffect, useState, type RefObject } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { commitDelete } from '../../commands'
import { findStep, humanize, incoming, waysOut } from '../../logic'
import { useStore } from '../../store'

const cancel = () => useStore.getState().setPendingDelete(null)

/**
 * The one-line picker for a delete that can't repair itself: where the transitions that led here go
 * (or remove them), and which step starts when this one did. It sits at the bottom of the canvas and waits: only its
 * buttons and Escape close it.
 */
export function DeletePicker({ agentId, canvas }: { agentId: string; canvas: RefObject<HTMLElement | null> }) {
  const pending = useStore((s) => (s.pendingDelete?.agentId === agentId ? s.pendingDelete.step : null))
  const doc = useStore((s) => s.agents[agentId]?.draft)
  const st = doc && pending ? findStep(doc, pending) : undefined
  const [dest, setDest] = useState('')
  const others = doc && st ? doc.nodes.filter((n) => n.name !== st.name).map((n) => n.name) : []
  const outs = st ? waysOut(st) : []
  const first = outs[0] ?? others[0] ?? ''
  useEffect(() => setDest(first), [pending, first])
  if (!doc || !st) return null
  const into = incoming(doc, st.name)
  const n = into.filter((r) => r.kind !== 'start').length
  const isStart = into.some((r) => r.kind === 'start')
  const target = others.includes(dest) ? dest : first
  // Global transitions are named: removing or moving one changes agent settings, not just this step's neighbours.
  const globals = into.flatMap((r) => (r.kind === 'global' ? [humanize(r.fn)] : []))
  const globalNote = globals.length ? ` (${globals.join(', ')}, from any step)` : ''
  // A step with no way out never gets here (it's deleted straight away), unless it's the start.
  // One sentence, that ends in the step picked.
  const send = n ? `Send ${n} incoming transition${n === 1 ? '' : 's'}${globalNote}${isStart ? ' and the start' : ''} to` : 'Start calls from'
  const does = (
    <>
      <button className="btn sm danger" onClick={() => commitDelete(agentId, st.name, target)}>
        Delete step
      </button>
      {n > 0 && (
        <button className="btn2 sm" onClick={() => commitDelete(agentId, st.name, null, isStart ? target : undefined)}>
          Delete transition{n === 1 ? '' : 's'}{isStart ? ', start there' : ' too'}
        </button>
      )}
      <button className="link muted" onClick={cancel}>
        Cancel
      </button>
    </>
  )
  return (
    <Dialog.Root open modal={false} disablePointerDismissal onOpenChange={(open) => !open && cancel()}>
      <Dialog.Portal container={canvas}>
        <Dialog.Popup className="del-picker" aria-label={`Delete ${humanize(st.name)}`} initialFocus={false}>
          <span className="strong">Delete {humanize(st.name)}?</span>
          <span className="muted">{send}</span>
          <select className="in sm" aria-label="Where they go" value={target} onChange={(e) => setDest(e.target.value)}>
            {others.map((o) => (
              <option key={o} value={o}>
                {humanize(o)}
              </option>
            ))}
          </select>
          <span className="del-does">{does}</span>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
