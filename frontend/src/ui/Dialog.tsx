import { useRef, type ReactNode } from 'react'
import { Dialog as Base } from '@base-ui/react/dialog'

/** A modal over the page. Escape, the backdrop and `onClose` close it; focus stays inside, starting on the dialog itself. */
export function Dialog({ label, onClose, children }: { label: string; onClose: () => void; children: ReactNode }) {
  const popup = useRef<HTMLDivElement>(null)
  return (
    <Base.Root open onOpenChange={(open) => !open && onClose()}>
      <Base.Portal>
        <Base.Viewport className="modal-back">
          <Base.Popup ref={popup} className="modal" aria-label={label} initialFocus={() => popup.current?.querySelector<HTMLElement>('[autofocus]') ?? popup.current}>
            {children}
          </Base.Popup>
        </Base.Viewport>
      </Base.Portal>
    </Base.Root>
  )
}
