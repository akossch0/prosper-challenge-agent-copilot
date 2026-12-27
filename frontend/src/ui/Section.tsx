import { useState } from 'react'
import { ChevronDownSmIcon, ChevronRightIcon } from './Icons'

/** Each collapsible section's open state, remembered for this browser session. */
export function useSection(key: string, initial: boolean): [boolean, (v: boolean) => void] {
  const sk = `prosper.section.${key}`
  const [open, setOpen] = useState(() => {
    try {
      const v = sessionStorage.getItem(sk)
      return v === null ? initial : v === '1'
    } catch {
      return initial
    }
  })
  return [
    open,
    (v) => {
      setOpen(v)
      try {
        sessionStorage.setItem(sk, v ? '1' : '0')
      } catch {
        // Private mode: open state lasts until the panel closes.
      }
    },
  ]
}

/** Folds something open. No <button>: those stop working in a form that is locked, and what it shows can still be read. */
export function Toggle({ className, open, onToggle, children }: { className: string; open: boolean; onToggle: () => void; children: React.ReactNode }) {
  return (
    <div
      role="button"
      tabIndex={0}
      className={className}
      aria-expanded={open}
      onClick={onToggle}
      onKeyDown={(e) => {
        if (e.key !== 'Enter' && e.key !== ' ') return
        e.preventDefault()
        onToggle()
      }}
    >
      {children}
    </div>
  )
}

/** A collapsible section: chevron and short name; on the right a summary while it is closed, an action while it is open. */
export function Section(props: {
  id: string
  title: string
  initial: boolean
  summary?: string
  action?: React.ReactNode
  children: React.ReactNode
}) {
  const [open, setOpen] = useSection(props.id, props.initial)
  return (
    <section className="psec">
      <div className="psec-head">
        <Toggle className="psec-toggle" open={open} onToggle={() => setOpen(!open)}>
          <span className="psec-chev">{open ? <ChevronDownSmIcon /> : <ChevronRightIcon />}</span>
          <span className="psec-title">{props.title}</span>
        </Toggle>
        <span className="psec-right">
          {open ? props.action : props.summary && <span className="psec-sum">{props.summary}</span>}
        </span>
      </div>
      {open && <div className="psec-body">{props.children}</div>}
    </section>
  )
}
