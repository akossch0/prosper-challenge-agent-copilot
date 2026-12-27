import { useState, type ReactElement, type ReactNode } from 'react'
import { Popover as Base } from '@base-ui/react/popover'

/**
 * A panel that opens from its trigger and closes on Escape, a click outside or a second press. It never moves the
 * focus by itself, so the shortcuts of the area behind it keep working. `children` gets a function that closes it.
 */
export function Popover(props: {
  label: string
  trigger: ReactElement
  className: string
  side?: 'top' | 'bottom'
  align?: 'start' | 'end'
  /** From the trigger's edge, or from its top (`fromTop`), so the panel doesn't move with the trigger's height. */
  offset: number | { fromTop: number }
  layer?: string
  /** Opens while the pointer is on the trigger too. A click then keeps it open. */
  hover?: boolean
  onOpen?: () => void
  onClose?: () => void
  children: (close: () => void) => ReactNode
}) {
  const [open, setOpen] = useState(false)
  const { offset } = props
  return (
    <Base.Root
      open={open}
      onOpenChange={(next) => {
        if (next) props.onOpen?.()
        else props.onClose?.()
        setOpen(next)
      }}
    >
      <Base.Trigger render={props.trigger} openOnHover={props.hover} delay={150} closeDelay={150} />
      <Base.Portal>
        <Base.Positioner
          className={props.layer ?? 'layer-popover'}
          side={props.side ?? 'bottom'}
          align={props.align ?? 'start'}
          sideOffset={typeof offset === 'number' ? offset : ({ anchor }) => offset.fromTop - anchor.height}
        >
          <Base.Popup className={props.className} aria-label={props.label} initialFocus={false} finalFocus={false}>
            {props.children(() => setOpen(false))}
          </Base.Popup>
        </Base.Positioner>
      </Base.Portal>
    </Base.Root>
  )
}
