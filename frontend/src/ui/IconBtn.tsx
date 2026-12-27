/** A small icon button with a tooltip. `pressed`: it switches something, and that is on. */
export function IconBtn(props: { label: string; onClick: () => void; children: React.ReactNode; tone?: 'add' | 'danger' | 'on'; pressed?: boolean; disabled?: boolean }) {
  return (
    <button className={`pib ${props.tone ?? (props.pressed ? 'on' : '')}`} aria-pressed={props.pressed} aria-label={props.label} title={props.label} disabled={props.disabled} onClick={props.onClick}>
      {props.children}
    </button>
  )
}
