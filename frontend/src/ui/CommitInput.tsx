import { useEffect, useRef, useState } from 'react'

/** A text field that commits on blur / Enter (used for names, which cascade). */
export function CommitInput(props: { value: string; onCommit: (v: string) => string | null; className?: string; id?: string; ariaLabel?: string; autoFocus?: boolean; placeholder?: string; mono?: boolean }) {
  const [v, setV] = useState(props.value)
  const [err, setErr] = useState<string | null>(null)
  const ref = useRef<HTMLInputElement>(null)
  useEffect(() => {
    setV(props.value)
    setErr(null)
  }, [props.value])
  useEffect(() => {
    if (!props.autoFocus) return
    // A tab that is just opening can't take the focus yet: try again until it does.
    let tries = 0
    const focus = () => {
      ref.current?.focus()
      if (document.activeElement === ref.current) ref.current?.select()
      else if (tries++ < 20) frame = requestAnimationFrame(focus)
    }
    let frame = requestAnimationFrame(focus)
    return () => cancelAnimationFrame(frame)
  }, [props.autoFocus])
  const commit = () => {
    const e = props.onCommit(v)
    setErr(e)
    if (e) setV(props.value)
  }
  return (
    <>
      <input
        ref={ref}
        id={props.id}
        aria-label={props.ariaLabel}
        placeholder={props.placeholder}
        className={`in ${props.mono === false ? '' : 'mono'} nodrag ${props.className ?? ''}`}
        value={v}
        data-pristine={v === props.value}
        onChange={(e) => setV(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === 'Enter') (e.target as HTMLInputElement).blur()
          if (e.key === 'Escape') {
            setV(props.value)
            ;(e.target as HTMLInputElement).blur()
          }
        }}
      />
      {err && <div className="err" ref={(el) => void el?.scrollIntoView({ block: 'nearest' })}>{err}</div>}
    </>
  )
}
