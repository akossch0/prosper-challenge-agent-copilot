import type { ReactElement, ReactNode, RefObject } from 'react'
import { Menu as Base } from '@base-ui/react/menu'

/** A menu of actions. Controlled, so a right-click elsewhere can open it too; it always hangs from `anchor`. */
export function Menu(props: { open: boolean; onOpenChange: (open: boolean) => void; trigger: ReactElement; anchor: RefObject<HTMLElement | null>; align?: 'start' | 'end'; children: ReactNode }) {
  return (
    <Base.Root open={props.open} onOpenChange={props.onOpenChange} modal={false}>
      <Base.Trigger render={props.trigger} />
      <Base.Portal>
        <Base.Positioner className="layer-menu" anchor={props.anchor} side="bottom" align={props.align ?? 'end'} sideOffset={({ anchor }) => 38 - anchor.height}>
          <Base.Popup className="menu">{props.children}</Base.Popup>
        </Base.Positioner>
      </Base.Portal>
    </Base.Root>
  )
}

export function MenuItem({ danger, onClick, children }: { danger?: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <Base.Item render={<button />} nativeButton className={`menu-item ${danger ? 'danger' : ''}`} onClick={onClick}>
      {children}
    </Base.Item>
  )
}
