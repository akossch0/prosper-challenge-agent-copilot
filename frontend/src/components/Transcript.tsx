/**
 * The pieces of a call's transcript, shared by the call detail and the Test tab: step dividers, one-sentence
 * tool uses, agent and caller lines, and the summary rail. `compact` is the denser variant for narrow panels.
 */
import { useMemo, useState, type ReactNode } from 'react'
import { openStep, pointAtStep } from '../nav'
import { currentStep, useStore } from '../store'
import { findStep, humanize } from '../logic'
import { keyValues, toolSentence, valueWords, type ToolIcon } from '../toolSentence'
import type { TraceEvent } from '../types'
import type { Trace } from '../trace'
import { byLine, type Judged, type Line } from '../judged'
import { ChevronDownIcon, DashIcon, WarnIcon } from '../ui/Icons'

/** A trace link to something deleted since the call: say so rather than doing nothing. */
const goneToast = () => useStore.getState().flashToast('That step was deleted since this call.')

/** Open a step of today's draft. From the Test tab (`inTest`) it is only selected on the graph, so the live transcript stays in view. */
const show = (agentId: string, step: string, inTest?: boolean) => (inTest ? pointAtStep(step) : openStep(agentId, step))

const kv = (o: Record<string, unknown>) =>
  Object.entries(o)
    .map(([k, v]) => `${humanize(k)}: ${valueWords(v)}`)
    .join(' · ')

/** The record's id at the end of a sentence (" · appt-7097") stays in the details. */
const withoutId = (rest: string | undefined) => rest?.replace(/ · \S+$/, '')

/** "Patient · Full name" is "Full name", "Slots 1 · Time" is "Slots 1 time". */
const plainKey = (k: string) => k.replace(/^\D+ · /, '').replace(/ · (.)/g, (_, c: string) => ` ${c.toLowerCase()}`)

/** Small line icons for tool sentences. */
export function ToolGlyph({ icon }: { icon: ToolIcon }) {
  const paths: Record<ToolIcon, React.ReactNode> = {
    search: (
      <>
        <circle cx="11" cy="11" r="7" />
        <path d="m20 20-3.5-3.5" />
      </>
    ),
    calendar: (
      <>
        <rect x="3" y="5" width="18" height="16" rx="2.5" />
        <path d="M8 3v4M16 3v4M3 10h18" />
      </>
    ),
    cancel: (
      <>
        <rect x="3" y="5" width="18" height="16" rx="2.5" />
        <path d="M8 3v4M16 3v4M3 10h18M10 14l4 4M14 14l-4 4" />
      </>
    ),
    claim: (
      <>
        <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
        <path d="M14 3v5h5M9 13h6M9 17h4" />
      </>
    ),
    tool: <path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L4 17l3 3 5.3-5.3a4 4 0 0 0 5.4-5.4l-2.5 2.5-2.5-2.5z" />,
  }
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" className="tool-glyph">
      {paths[icon]}
    </svg>
  )
}

/** One tool use as a plain sentence. Clicking expands what went in and what came back; from there its step opens. */
export function ToolLine({ agentId, e, step, there, inTest }: { agentId: string; e: Extract<TraceEvent, { type: 'tool' }>; step: string; there: boolean; inTest: boolean }) {
  const [open, setOpen] = useState(false)
  const t = toolSentence(e.tool, e.args, e.result)
  const rows = (title: string, v: unknown) => {
    const list = keyValues(v)
    return list.length ? (
      <div className="tool-kv-group">
        <span className="lbl" style={{ margin: 0 }}>{title}</span>
        <dl className="tool-kv">
          {list.map(([k, x], i) => (
            <div key={i}>
              <dt>{inTest ? k : plainKey(k)}</dt>
              <dd>{x}</dd>
            </div>
          ))}
        </dl>
      </div>
    ) : null
  }
  return (
    <div className={`tool-line ${t.did ? 'did' : ''} ${t.miss ? 'miss' : ''}`}>
      <button className="tool-sentence" aria-expanded={open} title="Show what went in and what came back" onClick={() => setOpen(!open)}>
        <ToolGlyph icon={t.icon} />
        <span>
          {t.lead ? `${t.lead} ` : ''}
          {t.strong && <strong>{t.strong}</strong>}
          {inTest ? t.rest : withoutId(t.rest)}
        </span>
        {!inTest && <ChevronDownIcon />}
      </button>
      {open && (
        <div className="tool-detail">
          {rows('Asked with', e.args)}
          {rows('Got back', e.result)}
          {e.result === undefined && <span className="muted small">Still running.</span>}
          {step && (
            <button className="link small" onClick={() => (there ? show(agentId, step, inTest) : goneToast())}>
              Open {humanize(step)} in the editor
            </button>
          )}
        </div>
      )}
    </div>
  )
}

/** A step as a thin divider, carrying what the transition into it collected. It opens the step. */
export function StepDivider({ agentId, step, openAs, there, via, inTest = false }: { agentId: string; step: string; openAs: string; there: boolean; via: Extract<TraceEvent, { type: 'transition' }> | null; inTest?: boolean }) {
  const got = via && Object.keys(via.args).length ? kv(via.args) : ''
  const how = via?.global ? `via ${humanize(via.fn)}` : ''
  const extra = [how, got].filter(Boolean).join(' · ')
  if (!inTest) {
    // What was collected is in the summary. Where it was collected is one hover away.
    const values = Object.entries(via?.args ?? {}).map(([k, v]) => `${humanize(k)}: ${valueWords(v)}`)
    const title = [there ? `Open ${humanize(openAs)}` : 'Deleted since this call', ...(values.length ? ['Collected just before:', ...values] : [])].join('\n')
    return (
      <button className="step-div" title={title} onClick={() => (there ? show(agentId, openAs, inTest) : goneToast())}>
        <span className="step-div-name">{humanize(step)}</span>
        {how && <span className="step-div-got">{how}</span>}
      </button>
    )
  }
  return (
    <button className="step-div" title={there ? `Open ${humanize(openAs)}` : 'Deleted since this call'} onClick={() => (there ? show(agentId, openAs, inTest) : goneToast())}>
      <span className="step-div-name">{humanize(step).toUpperCase()}</span>
      {extra && <span className="step-div-got">· {extra}</span>}
    </button>
  )
}

/** What was found at a line: what went wrong, then what was only clumsy. */
function Notes({ line }: { line: Line | undefined }) {
  return (
    <>
      {line?.problems.map((text) => (
        <p key={text} className="line-note bad"><WarnIcon size={16} /><span><span className="sr-only">Went wrong: </span>{text}</span></p>
      ))}
      {line?.remarks.map((text) => (
        <p key={text} className="line-note" title="A remark. The call still went well."><DashIcon /><span><span className="sr-only">Remark: </span>{text}</span></p>
      ))}
    </>
  )
}

/** A line with what was found at it, or the one the call was opened at. */
function NotedLine({ line, asked, children }: { line: Line | undefined; asked: boolean; children: React.ReactNode }) {
  return (
    <div className={`noted ${line?.problems.length ? 'bad' : ''} ${asked ? 'asked' : ''}`} data-asked={asked || undefined}>
      {children}
      <Notes line={line} />
    </div>
  )
}

/** Whose answer is on its way. */
export const Typing = ({ who }: { who: 'agent' | 'caller' }) => (
  <div className={`bubble tc-typing ${who}`} aria-label={who === 'agent' ? 'The agent is answering' : 'The caller is answering'}><i /><i /><i /></div>
)

/**
 * The transcript: agent and caller lines, steps as thin dividers carrying what the transition into them collected,
 * and each tool use as one sentence. Agent lines and dividers open their step in the editor.
 */
export function Transcript({ agentId, events, renameAt, inTest = false, pending, compact = false, judged, line = null }: { agentId: string; events: TraceEvent[]; renameAt: number; inTest?: boolean; pending?: string; compact?: boolean; judged?: Judged | null; /** The line that was asked for. */ line?: number | null }) {
  const doc = useStore((s) => s.agents[agentId]?.draft)
  const renames = useStore((s) => s.renames[agentId])
  // The call keeps the names it ran with; links go to the step under today's name (only renames made since the call count).
  const now = (name: string) => currentStep(renames, renameAt, name)
  const { lines, loose } = useMemo(() => byLine(events, judged), [events, judged])
  const items: React.ReactNode[] = []
  const put = (i: number, node: React.ReactNode) =>
    items.push(lines.has(i) || line === i ? <NotedLine key={i} line={lines.get(i)} asked={line === i}>{node}</NotedLine> : node)
  let via: Extract<TraceEvent, { type: 'transition' }> | null = null
  events.forEach((e, i) => {
    if (e.type === 'transition') {
      via = e
      return
    }
    if (e.type === 'step') {
      const step = now(e.step)
      const there = !!doc && !!findStep(doc, step)
      const t = via as Extract<TraceEvent, { type: 'transition' }> | null
      via = null
      put(i, <StepDivider key={i} agentId={agentId} step={e.step} openAs={step} there={there} via={t} inTest={inTest} />)
      return
    }
    if (e.type === 'error') {
      put(
        i,
        <div key={i} className="marker" role="note">
          <span className="strong">{e.code === 'speech_failed' ? 'Agent voice failed' : 'Error'}</span>{' '}
          <span className="muted">{e.code === 'speech_failed' ? 'the call went on' : e.fatal ? e.code : `${e.code}, the call went on`}</span>
          {e.message && <span className="marker-args">{e.message}</span>}
        </div>,
      )
      return
    }
    if (e.type === 'tool') {
      const step = e.step ? now(e.step) : ''
      put(i, <ToolLine key={i} agentId={agentId} e={e} step={step} there={!!doc && !!step && !!findStep(doc, step)} inTest={inTest} />)
      return
    }
    const at = e.step ?? ''
    const step = now(at)
    const exists = e.who === 'agent' && doc && !!at && findStep(doc, step)
    const gone = e.who === 'agent' && doc && !!at && !exists
    put(
      i,
      exists ? (
        <button key={i} className="bubble agent linked" title={`Open ${humanize(step)}`} onClick={() => show(agentId, step, inTest)}>
          {e.text}
        </button>
      ) : gone ? (
        <button key={i} className="bubble agent" title="Deleted since this call" onClick={() => goneToast()}>
          {e.text}
        </button>
      ) : (
        <div key={i} className={`bubble ${e.who}`}>{e.text}</div>
      ),
    )
  })
  return (
    <div className={`transcript ${compact ? 'compact' : ''}`}>
      <Notes line={loose} />
      {items}
      {pending && (
        <div className="bubble caller" style={{ opacity: 0.6 }}>
          {pending}
        </div>
      )}
    </div>
  )
}

/** What came out of a test call, folded above its transcript. */
export function CallSummary({ trace }: { trace: Trace }) {
  const { collected, did } = outOf(trace)
  const end = trace.ended?.end_step ?? trace.path[trace.path.length - 1]
  return (
    <aside className="call-rail compact" aria-label="Call summary">
      <div>
        <span className="lbl">COLLECTED</span>
        {collected.length ? <dl className="rail-kv">{collected.map(([k, v]) => <div key={k}><dt>{humanize(k)}</dt><dd>{valueWords(v)}</dd></div>)}</dl> : <span className="muted small">Nothing.</span>}
      </div>
      <div>
        <span className="lbl">DID</span>
        {did.length ? (
          <div className="col" style={{ gap: 6 }}>{did.map((t, i) => <span key={i} className="small rail-did"><ToolGlyph icon={t.icon} />{t.strong}{t.rest}</span>)}</div>
        ) : (
          <span className="muted small">No bookings or cancellations.</span>
        )}
      </div>
      <div>
        <span className="lbl">ENDED IN</span>
        <span className="small">{end ? humanize(end) : 'Not finished'}</span>
      </div>
    </aside>
  )
}

/** What a call collected and what it did. */
const outOf = (trace: Trace) => ({
  collected: Object.entries(trace.collected),
  did: trace.events.flatMap((e) => (e.type === 'tool' ? [toolSentence(e.tool, e.args, e.result)] : [])).filter((t) => t.did),
})

/** The side of a stored call: what it belongs to (`children`), what was collected, and what it did.
 *  `who`: the caller's name, when it is said elsewhere on the page. */
export function CallFacts({ trace, who, children }: { trace: Trace | undefined; who?: string | null; children?: ReactNode }) {
  const { collected: all, did } = trace ? outOf(trace) : { collected: [], did: [] }
  const collected = all.filter(([, v]) => v !== who)
  return (
    <aside className="cl-aside" aria-label="Call summary">
      <dl>
        {children}
        {collected.map(([k, v]) => <div key={k}><dt>{humanize(k)}</dt><dd>{valueWords(v)}</dd></div>)}
        {did.length > 0 && <div><dt>Appointments</dt>{did.map((t, i) => <dd key={i}>{t.strong}{withoutId(t.rest)}</dd>)}</div>}
      </dl>
    </aside>
  )
}
