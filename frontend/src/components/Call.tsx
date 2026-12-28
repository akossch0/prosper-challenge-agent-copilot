import { useLayoutEffect, useMemo, useRef, type UIEvent } from 'react'
import type { CallRow } from '../api'
import { callTitle, callWhen, callWho } from '../callList'
import type { Finding } from '../copilot/types'
import { judgedCall, lineAt, lineSaying } from '../judged'
import { fmtDuration, humanize, plainNames } from '../logic'
import { openFinding, openTestCaller, openVersion, showCallOnGraph } from '../nav'
import { callRowMode, ranOnLabel, useCallers, useStore } from '../store'
import { ChevronDownIcon, ChevronUpIcon, FlaskIcon, GraphIcon } from '../ui/Icons'
import { useClock } from '../ui/useClock'
import { CallMark, PageTop } from './Calls'
import { CallFacts, Transcript, Typing } from './Transcript'

type Back = { back: string; onBack: () => void }

/** The shape of a transcript while it loads, so nothing moves when it comes. */
function CallWait() {
  return (
    <div className="transcript call-wait" role="status" aria-label="Loading the call">
      {[1, 2, 3, 4, 5, 6].map((i) => <span key={i} className={`bubble ${i % 2 ? 'agent' : 'caller'}`} />)}
    </div>
  )
}

/** Keeps the newest line in view while a call goes on, unless the reader has scrolled up. */
function useFollow(live: boolean, news: number | undefined) {
  const end = useRef<HTMLDivElement>(null)
  const follows = useRef(true)
  useLayoutEffect(() => {
    if (live && follows.current) end.current?.scrollIntoView({ block: 'end' })
  }, [live, news])
  const onScroll = (e: UIEvent<HTMLElement>) => {
    if (live && end.current) follows.current = end.current.getBoundingClientRect().top < e.currentTarget.getBoundingClientRect().bottom + 20
  }
  return { end, onScroll }
}

/** The call asked for isn't there: say so instead of showing another one. */
export function NoCall({ back, onBack }: Back) {
  return (
    <div className="dock-page calls-page">
      <div className="page cl-page">
        <PageTop back={back} onBack={onBack} title="This call doesn't exist" facts="It may have been deleted, or it belongs to another agent." />
      </div>
    </div>
  )
}

/**
 * One call: how it went, its transcript, and at its side what came out of it. `caller`: the test caller on the phone.
 * `place`: which of its calls this is, in a change. `live`: it is going on, and followed.
 */
export function CallPage({ call: cur, live, back, before, after, caller, place, findings, inVersion }: {
  call: CallRow
  live: boolean
  back: Back
  before?: () => void
  after?: () => void
  caller?: { id: string | null; name?: string }
  place?: string
  findings: Finding[]
  inVersion: boolean
}) {
  const agentId = cur.agent_id
  const saved = useStore((s) => s.traces[cur.id])
  // Only one that was kept can be shown.
  const seed = useCallers(agentId).find((x) => x.id === caller?.id)
  const trace = saved?.trace
  const renameAt = saved?.renameAt ?? 0
  const judged = judgedCall(cur)
  const asked = useStore((s) => (s.callLine?.callId === cur.id ? s.callLine : null))
  const line = useMemo(() => {
    if (!trace || !asked) return null
    const said = asked.quote ? lineSaying(trace.events, asked.quote) : null
    return said ?? lineAt(trace.events, asked.event ?? null)
  }, [trace, asked])
  const page = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    if (line !== null) page.current?.querySelector('[data-asked]')?.scrollIntoView({ block: 'center' })
  }, [line, asked])
  const last = trace?.events.at(-1)
  const { end, onScroll } = useFollow(live, trace?.events.length)
  useClock(live)
  const at = trace?.path.at(-1)
  const began = Date.parse(cur.started_at)
  const real = !caller && cur.source === 'mock_production'
  const facts = live ? (
    <>
      <span className="call-live"><span className="dot" />{trace?.ended ? 'Checking how it went' : 'On the phone'}</span>
      {place && <span>{place}</span>}
      <span>{fmtDuration(Math.max(0, Date.now() - began))}</span>
      {at && <span>At {humanize(at)}</span>}
    </>
  ) : (
    <>
      {judged && <span className={`cl-went ${judged.passed ? 'tc-good' : 'tc-bad'}`}><CallMark state={judged.passed ? 'good' : 'bad'} label="" />{judged.passed ? 'Went well' : 'Went wrong'}</span>}
      {place && <span>{place}</span>}
      {!caller && <span className="ink">{real ? (callWho(cur) ?? 'No name given') : `You, by ${callRowMode(cur)}`}</span>}
      {!place && <span>{callWhen(began)}</span>}
      {cur.duration_s != null && <span title="Length of the call">{fmtDuration(cur.duration_s * 1000)}</span>}
    </>
  )
  return (
    <div className="dock-page calls-page" ref={page} onScroll={onScroll}>
      <div className="page cl-page">
        <PageTop
          {...back}
          title={caller ? (caller.name ?? seed?.name ?? 'Test caller') : callTitle(cur)}
          facts={facts}
          steps={
            <div className="cl-steps">
              <button className="pib" aria-label="Previous call" title="Previous call" disabled={!before} onClick={before}><ChevronUpIcon /></button>
              <button className="pib" aria-label="Next call" title="Next call" disabled={!after} onClick={after}><ChevronDownIcon size={18} /></button>
            </div>
          }
          acts={
            <>
              {seed && <button className="btn2 sm with-icon" onClick={() => openTestCaller(seed.id)}><FlaskIcon />Show test caller</button>}
              <button className="btn2 sm with-icon" title={live ? 'Follow this call on the graph' : "Light this call's path on the graph"} onClick={() => void showCallOnGraph(agentId, cur.id)}><GraphIcon />Show on graph</button>
            </>
          }
        />
        <div className="cl-call">
          <div className="call-main">
            {trace ? <Transcript agentId={agentId} events={trace.events} renameAt={renameAt} judged={judged} line={line} /> : <CallWait />}
            {live && trace && !trace.ended && <Typing who={last?.type === 'turn' && last.who === 'agent' ? 'caller' : 'agent'} />}
            <div ref={end} className="call-end" />
          </div>
          <CallFacts trace={live ? undefined : trace} who={real ? callWho(cur) : null}>
            {findings.length > 0 && <div><dt>{findings.length > 1 ? 'Findings' : 'Finding'}</dt>{findings.map((f) => <dd key={f.id}><button className="link" onClick={() => openFinding(f.id)}>{plainNames(f.title)}</button></dd>)}</div>}
            {cur.version_number !== null && !inVersion && <div><dt>Version</dt><dd><button className="link" onClick={() => openVersion(cur.version_number!)}>v{cur.version_number}</button></dd></div>}
            {cur.version_number === null && !place && <div><dt>Version</dt><dd>{ranOnLabel(null, !!cur.meta?.proposal_id)}</dd></div>}
          </CallFacts>
        </div>
      </div>
    </div>
  )
}
