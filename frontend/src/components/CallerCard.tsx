import { useRef, useState, type ReactNode } from 'react'
import { PreviewCard } from '@base-ui/react/preview-card'
import { filled, goodWhen, type Caller } from '../callers'
import { humanize } from '../logic'
import { useStore } from '../store'

/** How a call of theirs went, said under who they are. */
export type CallerResult = { said: string; bad: boolean; why: string[] }

/** Comes up over a test caller: who calls, what they want, what they know, and what makes it a good call. */
export function CallerCard({ agentId, caller, result, side = 'left', className, children }: { agentId: string; caller: Caller | undefined; result: CallerResult | null; side?: 'left' | 'bottom'; className: string; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  // A click opens a call beside it: the card is out of the way until the pointer comes back.
  const clicked = useRef(false)
  const away = () => {
    clicked.current = true
    setOpen(false)
  }
  if (!caller) return <div className={className}>{children}</div>
  return (
    <PreviewCard.Root open={open} onOpenChange={(x) => setOpen(x && !clicked.current)}>
      <PreviewCard.Trigger delay={350} closeDelay={80} render={<div className={className} onClick={away} onMouseLeave={() => (clicked.current = false)} />}>{children}</PreviewCard.Trigger>
      <PreviewCard.Portal>
        <PreviewCard.Positioner className="layer-popover" side={side} align="start" sideOffset={12} collisionPadding={12}>
          <PreviewCard.Popup className="popover fd-card who-card"><Who agentId={agentId} caller={caller} result={result} /></PreviewCard.Popup>
        </PreviewCard.Positioner>
      </PreviewCard.Portal>
    </PreviewCard.Root>
  )
}

function Who({ agentId, caller, result }: { agentId: string; caller: Caller; result: CallerResult | null }) {
  const record = useStore((s) => s.records.find((r) => r.id === caller.record_id))
  const steps = useStore((s) => (s.preview?.agentId === agentId ? s.preview.config : s.agents[agentId]?.draft)?.nodes)
  const good = goodWhen(caller, steps ?? [])
  const facts = Object.entries(caller.facts ?? {})
  const row = (name: string, lines: string[]) => lines.length > 0 && (
    <>
      <dt>{name}</dt>
      <dd>{lines.map((x) => <span key={x}>{x}</span>)}</dd>
    </>
  )
  return (
    <>
      <span className="strong">{caller.name}</span>
      <dl className="who-facts">
        {row('Caller', [filled(caller.caller, record)])}
        {row('Wants', [filled(caller.goal, record)])}
        {row('Knows', facts.map(([k, v]) => `${humanize(k)}: ${filled(v, record)}`))}
        {row('Good call', good)}
      </dl>
      {result && (
        <div className="who-result">
          <span className={result.bad ? 'cc-bad' : 'muted'}>{result.said}</span>
          {result.why.map((x) => <span key={x}>{x}</span>)}
        </div>
      )}
    </>
  )
}
