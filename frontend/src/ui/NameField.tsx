import { useState } from 'react'

/** A name or a line while it is changed in place. Enter or leaving takes it, Escape doesn't; an empty one changes nothing. */
export function NameField({ name, className, label = 'Agent name', max, onDone }: { name: string; className: string; label?: string; max?: number; onDone: (name: string | null) => void }) {
  const [value, setValue] = useState(name)
  const next = value.trim()
  const take = () => onDone(next && next !== name ? next : null)
  return (
    <input
      className={`in ${className}`}
      autoFocus
      aria-label={label}
      maxLength={max}
      value={value}
      onFocus={(e) => e.target.select()}
      onClick={(e) => e.stopPropagation()}
      onChange={(e) => setValue(e.target.value)}
      onKeyDown={(e) => {
        e.stopPropagation()
        if (e.key === 'Enter') take()
        if (e.key === 'Escape') onDone(null)
      }}
      onBlur={take}
    />
  )
}
