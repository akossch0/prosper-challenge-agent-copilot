import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { actionResult, actionTitle, doing, headline, kinds, subagentRows, type Kind } from '../../copilot/activity'
import type { Subagent, ToolItem } from '../../copilot/types'
import { fmtDuration } from '../../logic'
import { openCall, openCallGroup, openStep } from '../../nav'
import { useStore } from '../../store'
import { ChevronDownSmIcon, ChevronRightIcon, CopilotIcon, WarnIcon } from '../../ui/Icons'
import { Ring } from '../../ui/Ring'

const asText = (x: unknown) => (typeof x === 'string' ? x : JSON.stringify(x, null, 2))
const hasInput = (x: unknown) => !!x && (typeof x !== 'object' || Object.keys(x).length > 0)

/** The calls a line is about, one click away: one opens, several open as a list. */
function CallsLink({ agentId, ids, label }: { agentId: string; ids: string[]; label: string }) {
  if (!ids.length) return null
  return (
    <button className="cp-link" onClick={() => (ids.length === 1 ? openCall(agentId, ids[0]) : openCallGroup(agentId, { kind: 'set', ids, label }))}>
      {ids.length === 1 ? 'Open call' : `Open ${ids.length} calls`}
    </button>
  )
}

const useStepName = (agentId: string) => {
  const doc = useStore((s) => s.agents[agentId]?.draft)
  return useCallback((id: string) => doc?.nodes.find((n) => n.id === id)?.name, [doc])
}

/** A line that opens. The arrow stands in front, and what is behind it comes below. */
function Opens({ title, result, link, failed, oneLine, className = '', children }: { title: string; result?: string | null; link?: ReactNode; failed?: boolean; oneLine?: boolean; className?: string; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <div className={`cp-did ${failed ? 'failed' : ''} ${oneLine && !open ? 'alone' : ''} ${className}`}>
        <button className="cp-did-text" aria-expanded={open} title={oneLine && !open && result ? result : undefined} onClick={() => setOpen(!open)}>
          {open ? <ChevronDownSmIcon /> : <ChevronRightIcon />}
          <span className="cp-tool-title">{title}</span>
          {result && <span className={failed ? 'cp-did-bad' : ''}>{result}</span>}
        </button>
        {link}
      </div>
      {open && children}
    </>
  )
}

/** What went in and what came back. */
const Raw = ({ item }: { item: ToolItem }) => (
  <div className="cp-raw">
    <span className="lbl">Tool</span><code>{item.tool}</code>
    {hasInput(item.input) && <><span className="lbl">Asked for</span><pre>{asText(item.input)}</pre></>}
    {item.output && <><span className="lbl">Got back</span><pre>{item.output}</pre></>}
  </div>
)

/** One thing it did, in words, with a way to the call or the step it is about. Opens to what went in and what came back. */
function Did({ item, agentId, alone }: { item: ToolItem; agentId: string; /** Not in a list: one line, as the one it folds into. */ alone?: boolean }) {
  const stepName = useStepName(agentId)
  const title = actionTitle(item, stepName)
  // Of a call or a step it read, the size says nothing: the thing itself is one click away.
  const result = item.status !== 'failed' && ['read_call', 'read_step'].includes(item.tool) ? null : actionResult(item, title)
  const calls = item.refs?.call_ids ?? []
  const step = item.refs?.step_ids?.length === 1 ? stepName(item.refs.step_ids[0]) : undefined
  return (
    <Opens
      title={title}
      result={result}
      failed={item.status === 'failed'}
      oneLine={alone}
      link={calls.length > 0 ? <CallsLink agentId={agentId} ids={calls} label={title} /> : step && <button className="cp-link" onClick={() => openStep(agentId, step)}>Open step</button>}
    >
      <Raw item={item} />
    </Opens>
  )
}

/** Things of one kind. Several open to one line each. */
function DidKind({ kind, agentId }: { kind: Kind; agentId: string }) {
  if (kind.items.length === 1) return <Did item={kind.items[0]} agentId={agentId} />
  return (
    <Opens title={kind.title} result={kind.result} failed={kind.items.some((i) => i.status === 'failed')} link={kind.callIds.length > 0 && <CallsLink agentId={agentId} ids={kind.callIds} label={kind.title} />}>
      <div className="cp-did-each">{kind.items.map((i) => <Did key={i.id} item={i} agentId={agentId} />)}</div>
    </Opens>
  )
}

/** The newest of the values, each on screen long enough to read: the tools come in bursts, far faster than that. */
function useCalm(value: string, least = 900): string {
  const [shown, setShown] = useState(value)
  const since = useRef(0)
  useEffect(() => {
    if (value === shown) return
    // A burst counts as one: its first tool alone never shows.
    const t = setTimeout(() => {
      since.current = performance.now()
      setShown(value)
    }, Math.max(180, least - (performance.now() - since.current)))
    return () => clearTimeout(t)
  }, [value, shown, least])
  return shown
}

/** How long something that runs has taken, once that is worth a word. */
function Seconds({ from, least = 5000 }: { from: string; least?: number }) {
  const [ms, setMs] = useState(() => Date.now() - Date.parse(from))
  useEffect(() => {
    const t = setInterval(() => setMs(Date.now() - Date.parse(from)), 1000)
    return () => clearInterval(t)
  }, [from])
  return ms >= least && <span className="cp-live-time" aria-hidden>{ms < 60_000 ? `${Math.floor(ms / 1000)} s` : fmtDuration(ms)}</span>
}

/** What it did between two messages, in one line that stays where it is. While it works the line says what it is
 *  at, next to the turning icon; after that, what it looked into. Open, it lists everything, and new things join at the end. */
export function Activity({ items, agentId, live }: { items: ToolItem[]; agentId: string; live: boolean }) {
  const [open, setOpen] = useState(false)
  const done = items.filter((i) => i.status !== 'running')
  const running = items.findLast((i) => i.status === 'running')
  const now = useCalm(doing(items, useStepName(agentId)))
  if (!live && done.length === 1) return <div className="cp-acts"><Did item={done[0]} agentId={agentId} alone /></div>
  if (!live && !done.length) return null
  return (
    <div className="cp-acts">
      <button className={`cp-line ${live ? 'live' : ''}`} aria-expanded={open} onClick={() => setOpen(!open)}>
        {live ? <span className="cp-spin" role="img" aria-label="The copilot is working"><CopilotIcon size={22} /></span> : open ? <ChevronDownSmIcon /> : <ChevronRightIcon />}
        <span key={live ? now : 'done'} className="cp-tool-title cp-in">{live ? now : headline(done)}</span>
        {live && running && <Seconds key={running.id} from={running.at} />}
        {live && done.length > 0 && <span className="cp-line-arrow">{open ? <ChevronDownSmIcon /> : <ChevronRightIcon />}</span>}
      </button>
      {open && done.length > 0 && <div className="cp-acts-kinds">{kinds(done).map((k) => <DidKind key={k.key} kind={k} agentId={agentId} />)}</div>}
    </div>
  )
}

const Chevron = ({ open }: { open: boolean }) => (open ? <ChevronDownSmIcon /> : <ChevronRightIcon />)

/** One piece of the work: who it is about, the answer in a word, and the call. Opens to the question, the answer and the line it rests on. */
function SubagentRow({ x, agentId }: { x: Subagent; agentId: string }) {
  const [open, setOpen] = useState(false)
  const done = x.status === 'done'
  const inside = (
    <>
      {done ? <Chevron open={open} /> : <span className={`sa-slot ${x.status}`}>{x.status === 'failed' ? <WarnIcon size={16} /> : <Ring still={x.status !== 'running'} />}</span>}
      <span className="sa-who ellipsis" title={x.title}>{x.title}</span>
      <span className={open ? '' : 'ellipsis'} title={done ? (x.label ?? undefined) : undefined}>{done ? x.label : x.status === 'failed' ? (x.found ?? 'Did not finish') : x.status === 'stopped' ? 'Stopped' : x.status === 'running' && x.started_at && <Seconds from={x.started_at} least={1000} />}</span>
    </>
  )
  const { call_id } = x
  return (
    <>
      <div className="sa-row">
        {done ? <button className="sa-in" aria-expanded={open} onClick={() => setOpen(!open)}>{inside}</button> : <span className="sa-in">{inside}</span>}
        {call_id && (done || x.status === 'failed') && <button className="cp-link" onClick={() => openCall(agentId, call_id)}>{x.number ? `Call ${x.number}` : 'Open call'}</button>}
      </div>
      {open && (
        <div className="sa-more">
          <span className="lbl">Asked</span>
          <p>{x.asked}</p>
          {x.found && <><span className="lbl">Found</span><p>{x.found}</p></>}
          {x.quote && (call_id ? <button className="sa-quote" title="Show it in the call" onClick={() => openCall(agentId, call_id, { quote: x.quote! })}>{x.quote}</button> : <p className="sa-quote">{x.quote}</p>)}
        </div>
      )}
    </>
  )
}

/** Several with the same answer. */
function SubagentGroup({ title, label, group, agentId }: { title: string; label: string; group: Subagent[]; agentId: string }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <div className="sa-row"><button className="sa-in" aria-expanded={open} onClick={() => setOpen(!open)}><Chevron open={open} /><span className="sa-who ellipsis" title={title}>{title}</span><span className={open ? '' : 'ellipsis'} title={label}>{label}</span></button></div>
      {open && <div className="sa-each">{group.map((x) => <SubagentRow key={x.id} x={x} agentId={agentId} />)}</div>}
    </>
  )
}

/** Work that is done side by side, in one line that stays where it is: how far it is, then what came of it. It opens to a
 *  row for each piece. `live`: the copilot waits for it. Otherwise it goes on meanwhile, and a small ring turns here. */
export function Subagents({ item, agentId, live }: { item: ToolItem; agentId: string; live: boolean }) {
  const [open, setOpen] = useState(false)
  const all = item.subagents ?? []
  const running = item.status === 'running'
  const title = all.length ? item.title : actionTitle(item)
  const ended = all.filter((x) => x.status !== 'waiting' && x.status !== 'running').length
  const result = all.length ? item.summary : actionResult(item, title)
  return (
    <div className="cp-acts">
      <button className={`cp-line ${live ? 'live' : ''}`} aria-expanded={open} onClick={() => setOpen(!open)}>
        {live ? <span className="cp-spin" role="img" aria-label="The copilot is working"><CopilotIcon size={22} /></span> : running ? <span className="sa-slot"><Ring /></span> : <Chevron open={open} />}
        <span>
          <span className="cp-tool-title">{title}</span>
          {!running && result && <span className={`sa-sum ${item.status === 'failed' ? 'cp-did-bad' : ''}`}>{result}</span>}
        </span>
        {running && <span className="cp-live-time">{ended ? `${ended} done` : <Seconds from={item.at} />}</span>}
        {running && <span className="cp-line-arrow"><Chevron open={open} /></span>}
      </button>
      {open && all.length > 0 && (
        <div className="sa-each">
          {subagentRows(all, running).map((r) => ('one' in r ? <SubagentRow key={r.key} x={r.one} agentId={agentId} /> : <SubagentGroup key={r.key} title={r.title} label={r.label} group={r.group} agentId={agentId} />))}
        </div>
      )}
      {open && !all.length && <Raw item={item} />}
    </div>
  )
}
