import { useState, type ReactElement } from 'react'
import { Tooltip as Base } from '@base-ui/react/tooltip'

/** A few words on what something means, on hover and on focus. Without a trigger of its own it is a small question mark. */
export function Hint({ text, trigger }: { text: string; trigger?: ReactElement }) {
  const [open, setOpen] = useState(false)
  // A press on the question mark shows it too: a touch screen has no hover.
  const mark = <button type="button" className="hint" aria-label={text} onClick={() => setOpen(true)}>?</button>
  return (
    <Base.Root open={open} onOpenChange={setOpen}>
      <Base.Trigger render={trigger ?? mark} delay={trigger ? 400 : 120} closeOnClick={!!trigger} />
      <Base.Portal>
        <Base.Positioner className="layer-popover" side="top" sideOffset={6} collisionPadding={8}>
          <Base.Popup className="popover hint-text">{text}</Base.Popup>
        </Base.Positioner>
      </Base.Portal>
    </Base.Root>
  )
}
