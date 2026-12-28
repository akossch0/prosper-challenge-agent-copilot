// The Calls tab, in three levels that never share the space: a list (real or test calls), a group out of it (a finding's,
// a version's or a change's calls), and one call. `‹` leads one level up, to where the reader was.

import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { CallRow } from '../api'
import { callTitle, callWhen, callWho, matches, searchCalls } from '../callList'
import { callIdsOf, callsOfCaller, callsOfFinding, changeState, findingsOf, firstOfCaller, isGroup, isReal, listOf, nameOf, placeOf, scopeOf, testedChanges, testLines, type CallScope, type Group, type Kind, type TestLine } from '../callScope'
import { timeLeft } from '../copilot/checks'
import type { Proposal } from '../copilot/types'
import { judgedCall } from '../judged'
import { plainNames, plural } from '../logic'
import { openCall, openCallGroup, openCallList, openChange, openFinding, openTest, openVersion } from '../nav'
import { callRowMode, useCallers, useStore } from '../store'
import { testCallers, type CallerCalls, type CallsOn, type CallState } from '../testCalls'
import { BackIcon, ChevronRightIcon, DashIcon, HistoryIcon, PencilIcon, PersonIcon, RadarIcon, SearchIcon, TickIcon, WarnIcon, XIcon } from '../ui/Icons'
import { CallPage, NoCall } from './Call'
import { CallerCard } from './CallerCard'

export const SAID: Record<CallState, string> = { good: 'Went well', bad: 'Went wrong', unknown: 'Not known how it went', live: 'On the phone' }
/** How a call went. */
export function CallMark({ state, label = SAID[state] }: { state: CallState; label?: string }) {
  return <span className={`cl-mark ${state}`} role="img" aria-label={label}>{state === 'good' ? <TickIcon /> : state === 'bad' ? <WarnIcon size={16} /> : state === 'live' ? <span className="fd-spin" /> : <DashIcon />}</span>
}

const EMPTY: never[] = []
/** All an agent's calls, and what puts them in groups. */
function useCalls(agentId: string) {
  const calls = useStore((s) => s.calls[agentId])
  const proposals = useStore((s) => s.copilot[agentId]?.proposals)
  const page = useStore((s) => s.findings[agentId])
  const all = useStore((s) => s.seeds)
  const seeds = useMemo(() => [agentId, ...Object.keys(proposals ?? {})].flatMap((key) => all[key] ?? []), [agentId, all, proposals])
  const rows = useMemo(() => new Map((calls ?? EMPTY).map((c) => [c.id, c])), [calls])
  // A change whose calls were deleted has nothing to list.
  const changes = useMemo(() => testedChanges(proposals).filter((p) => p.gate?.calls === 'running' || callIdsOf(p).some((id) => rows.has(id))), [proposals, rows])
  return { calls, rows, proposals, changes, page, seeds }
}
type Data = ReturnType<typeof useCalls>

/** Brings in what isn't there yet, and what comes in while test callers are on the phone. */
function useFresh(agentId: string, { calls, rows, changes, page, seeds }: Data) {
  const open = useStore((s) => s.route.page === 'editor' && s.route.tab === 'calls')
  useEffect(() => {
    if (open) void useStore.getState().loadChanges(agentId)
  }, [agentId, open])
  useEffect(() => {
    if (!page) void useStore.getState().loadFindings(agentId)
  }, [agentId, page])
  const running = changes.some((p) => p.gate?.calls === 'running')
  useEffect(() => {
    if (!running) return
    const t = setInterval(() => void useStore.getState().loadChanges(agentId), 3000)
    return () => clearInterval(t)
  }, [agentId, running])
  const live = new Set(changes.flatMap(testCallers).flatMap((c) => c.sides).flatMap((x) => x.calls).filter((c) => c.state === 'live').map((c) => c.id))
  const wanted = [...changes.flatMap(callIdsOf), ...seeds.flatMap((x) => [x.last_run?.live_call_id, x.last_run?.running ? null : x.last_run?.call_id])]
  const missing = wanted.filter((id) => id && (!rows.has(id) || (!live.has(id) && !rows.get(id)!.outcome))).join()
  useEffect(() => {
    if (calls && missing) void useStore.getState().loadCalls(agentId)
    // Only what is missing asks again, not every answer.
  }, [agentId, missing, !calls])
}

// ---- a page that keeps its place ----

type Place = { q: string; shown: number; top: number }
const FIRST = 20
/** How far each list was read, for the way back from a call. */
const places = new Map<string, Place>()

function usePlace(key: string, q = '') {
  const kept = places.get(key)
  const [shown, setShown] = useState(kept?.q === q ? kept.shown : FIRST)
  const scroller = useRef<HTMLDivElement>(null)
  const keep = (patch: Partial<Place>) => places.set(key, { shown: FIRST, top: 0, ...places.get(key), ...patch, q })
  const was = useRef(q)
  useLayoutEffect(() => {
    if (was.current !== q) {
      // Another search is another list.
      was.current = q
      setShown(FIRST)
      keep({ shown: FIRST, top: 0 })
      if (scroller.current) scroller.current.scrollTop = 0
    } else if (kept?.q === q && scroller.current) scroller.current.scrollTop = kept.top
  }, [q])
  return {
    shown,
    more: () => {
      setShown(shown + 50)
      keep({ shown: shown + 50 })
    },
    page: { ref: scroller, onScroll: () => keep({ top: scroller.current!.scrollTop }) },
  }
}

const More = ({ of, place }: { of: number; place: ReturnType<typeof usePlace> }) => (of > place.shown ? <button className="link cl-more" onClick={place.more}>Show more</button> : null)

/** The way up, a title, one line about it and what can be done with it. */
export function PageTop({ back, onBack, title, facts, acts, steps }: { back: string; onBack: () => void; title: string; facts?: ReactNode; acts?: ReactNode; steps?: ReactNode }) {
  const up = <button className="cl-back" onClick={onBack}><BackIcon /><span className="ellipsis">{back}</span></button>
  return (
    <>
      {steps && <div className="cl-bar">{up}{steps}</div>}
      <header className={`cl-top ${steps ? 'one' : ''}`}>
        {!steps && up}
        <h2 className="ser h2">{title}</h2>
        {facts && <div className="cl-facts">{facts}</div>}
        {acts && <div className="cl-acts">{acts}</div>}
      </header>
    </>
  )
}

// ---- rows ----

const Go = () => <span className="cl-go"><ChevronRightIcon /></span>

/** What happened, with whom, when. `flag`: it is in a finding. */
function RealRow({ call: c, flag, onOpen }: { call: CallRow; flag?: boolean; onOpen: () => void }) {
  const who = callWho(c) ?? (isReal(c) ? 'No name given' : 'Test call')
  return (
    <li className="cl real">
      <button className="cl-title" onClick={onOpen}>
        <span className="ellipsis">{callTitle(c)}</span>
        {flag && <span className="cl-mark bad" role="img" aria-label="In a finding" title="In a finding"><WarnIcon size={16} /></span>}
      </button>
      <span className="cl-who ellipsis">{who}</span>
      <time className="cl-when">{callWhen(Date.parse(c.started_at))}</time>
      <Go />
    </li>
  )
}

const callerOf = (c: CallRow) => c.scenario_id ?? (typeof c.meta?.seed === 'string' ? c.meta.seed : null)
export const isCaller = (c: CallRow) => c.source === 'simulated' || !!callerOf(c)

function ChangeLine({ agentId, line }: { agentId: string; line: Extract<TestLine, { kind: 'change' }> }) {
  const { change: p, ids, at } = line
  const g = p.gate!
  const running = g.calls === 'running'
  const state = changeState(p)
  return (
    <li className="cl test">
      <CallMark state={state} label={running ? 'Calls are running' : undefined} />
      <button className="cl-title" onClick={() => openCallGroup(agentId, { kind: 'change', id: p.id })}><span className="ellipsis">{plainNames(p.title)}</span></button>
      <span className="cl-who">Change, {running ? `${g.progress.done} of ${plural(g.progress.total, 'call')}` : plural(ids.length, 'call')}</span>
      <time className="cl-when">{running ? 'now' : callWhen(at)}</time>
      <Go />
    </li>
  )
}

function TestRow({ call: c, live, onOpen }: { call: CallRow; live: boolean; onOpen: () => void }) {
  const caller = useCallers(c.agent_id).find((x) => x.id === callerOf(c))
  const judged = judgedCall(c)
  const mine = !isCaller(c)
  const state: CallState = live ? 'live' : judged ? (judged.passed ? 'good' : 'bad') : 'unknown'
  const title = <button className="cl-title" onClick={onOpen}><span className="ellipsis">{mine ? callTitle(c) : (caller?.name ?? 'Test caller')}</span></button>
  return (
    <li className="cl test">
      {mine && !live ? <span className="cl-mark"><PersonIcon /></span> : <CallMark state={state} />}
      {caller ? <CallerCard className="cl-over" side="bottom" agentId={c.agent_id} caller={caller} result={judged && { said: SAID[state], bad: !judged.passed, why: judged.problems.map((p) => p.text) }}>{title}</CallerCard> : title}
      <span className="cl-who">{mine ? `You, by ${callRowMode(c)}` : 'Test caller'}</span>
      <time className="cl-when">{live ? 'now' : callWhen(Date.parse(c.started_at))}</time>
      <Go />
    </li>
  )
}

/** One side of a caller's calls: how they went, together. */
function Side({ on, name }: { on: CallsOn | undefined; name: string }) {
  if (!on) return <span className="cl-side" />
  const total = on.calls.length + on.connecting + on.waiting
  const went = on.calls.filter((c) => c.state === 'good').length
  const over = on.calls.filter((c) => c.state !== 'live').length
  const going = on.connecting > 0 || over < on.calls.length
  if (!going && on.waiting === total) return <span className="cl-side"><span className="cl-mark" role="img" aria-label={`${name}: waiting`}><i /></span></span>
  const state: CallState = going || on.waiting ? 'live' : on.calls.some((c) => c.state === 'bad') ? 'bad' : on.calls.every((c) => c.state === 'good') ? 'good' : 'unknown'
  const count = `${state === 'live' ? over : went} of ${total}`
  return (
    <span className="cl-side" title={state === 'live' ? `${count} done` : state === 'unknown' ? SAID.unknown : `${count} went well`}>
      <CallMark state={state} label={`${name}: ${SAID[state].toLowerCase()}`} />
      {state !== 'unknown' && count}
    </span>
  )
}

function ChangeCallerRow({ agentId, proposal, c, rows }: { agentId: string; proposal: Proposal; c: CallerCalls; rows: Data['rows'] }) {
  const caller = useStore((s) => s.seeds[agentId]?.find((x) => x.id === c.id)) ?? proposal.new_callers?.find((x) => x.id === c.id)
  const id = firstOfCaller(c)
  const row = id ? rows.get(id) : undefined
  const problems = row ? judgedCall(row)?.problems ?? [] : []
  // It opens at the first thing that went wrong in it.
  const open = () => id && openCall(agentId, id, { event: problems[0]?.at ?? undefined }, { scope: { kind: 'change', id: proposal.id } })
  const name = id ? <button className="cl-title" onClick={open}><span>{c.name}</span></button> : <span className="cl-title"><span>{c.name}</span></span>
  return (
    <li className="cl by-caller">
      <CallerCard className="cl-over" side="bottom" agentId={agentId} caller={caller} result={problems.length ? { said: SAID.bad, bad: true, why: problems.map((p) => p.text) } : null}>{name}</CallerCard>
      <Side name="Before" on={c.sides.find((x) => x.side === 'before')} />
      <Side name="After" on={c.sides.find((x) => x.side === 'after')} />
      {id ? <Go /> : <span />}
    </li>
  )
}

// ---- pages ----

const Wait = () => (
  <ul className="cls cl-wait" role="status" aria-label="Loading calls">{[1, 2, 3, 4, 5, 6, 7, 8].map((i) => <li key={i} className="cl real"><i /><i /><i /></li>)}</ul>
)

/** A search in the title's own line. It opens with the glass and closes when it is left empty. */
function Search({ agentId, q }: { agentId: string; q: string }) {
  const [open, setOpen] = useState(false)
  const set = (text: string) => useStore.getState().searchCalls(agentId, text)
  if (!open && !q) return <button className="pib" aria-label="Search calls" title="Search calls" onClick={() => setOpen(true)}><SearchIcon /></button>
  const close = () => {
    set('')
    setOpen(false)
  }
  return (
    <span className="cl-find">
      <SearchIcon />
      <input
        className="in sm"
        type="search"
        aria-label="Search calls"
        placeholder="Name, date or outcome"
        autoFocus={open}
        value={q}
        onChange={(e) => set(e.target.value)}
        onKeyDown={(e) => e.key === 'Escape' && close()}
        onBlur={() => !q && setOpen(false)}
      />
      {q && <button className="pib" aria-label="Clear the search" title="Clear the search" onClick={close}><XIcon /></button>}
    </span>
  )
}

function ListPage({ agentId, kind, q, data }: { agentId: string; kind: Kind; q: string; data: Data }) {
  const { calls, changes, page, seeds, rows } = data
  const place = usePlace(placeOf(agentId, { kind }), q)
  const real = useMemo(() => searchCalls((calls ?? EMPTY).filter(isReal), q, seeds), [calls, q, seeds])
  const tests = useMemo(() => linesFound(testLines(calls ?? EMPTY, changes), q, data), [calls, changes, q, rows, seeds])
  const mine = useStore((s) => (s.call?.agentId === agentId && !s.call.ended ? s.call.trace.callId : null))
  const n = kind === 'real' ? real.length : tests.length
  const scope: CallScope = { kind }
  return (
    <div className="dock-page calls-page" {...place.page}>
      <div className="page cl-page">
        <header className="cl-head">
          {(['real', 'test'] as const).map((k) => (
            <button key={k} className="ser h2" aria-pressed={k === kind} onClick={() => openCallList(agentId, k)}>{k === 'real' ? 'Real calls' : 'Test calls'}</button>
          ))}
          <span className="grow" />
          <Search agentId={agentId} q={q} />
        </header>
        {!calls ? <Wait /> : n === 0 ? (
          q ? <p className="muted">No calls match.</p> : kind === 'real' ? <p className="muted">No real calls yet.</p> : (
            <div className="cl-none"><p className="muted">No test calls yet.</p><button className="btn2 sm" onClick={() => openTest(agentId)}>Test the agent</button></div>
          )
        ) : (
          <ul className="cls">
            {kind === 'real'
              ? real.slice(0, place.shown).map((c) => <RealRow key={c.id} call={c} flag={findingsOf(page, c.id).length > 0} onOpen={() => openCall(agentId, c.id, null, { scope, q: q || undefined })} />)
              : tests.slice(0, place.shown).map((x) =>
                  x.kind === 'change' ? <ChangeLine key={x.change.id} agentId={agentId} line={x} /> : <TestRow key={x.call.id} call={x.call} live={x.call.id === mine || onPhone(x.call.id, data)} onOpen={() => (x.call.id === mine ? backToMine() : openCall(agentId, x.call.id, null, { scope, q: q || undefined }))} />,
                )}
          </ul>
        )}
        <More of={n} place={place} />
      </div>
    </div>
  )
}

/** Your own call goes on where it is: beside the graph. */
function backToMine() {
  useStore.getState().backToCall()
  openTest('')
}

/** A test caller is on this call right now, or its result is being checked. */
const onPhone = (id: string, { changes, seeds }: Data) =>
  seeds.some((x) => x.last_run?.running && x.last_run.live_call_id === id) || changes.some((p) => testCallers(p).some((c) => c.sides.some((x) => x.calls.some((y) => y.id === id && y.state === 'live'))))

/** The test calls a search leaves: a change by its title, its callers or anything in its calls. */
function linesFound(lines: TestLine[], q: string, { rows, seeds }: Data): TestLine[] {
  if (!q.trim()) return lines
  return lines.filter((x) =>
    x.kind === 'call'
      ? searchCalls([x.call], q, seeds).length
      : matches([x.change.title, ...testCallers(x.change).map((c) => c.name)].join('\n'), q) || searchCalls(x.ids.flatMap((id) => rows.get(id) ?? []), q, seeds).length,
  )
}

type Named = { call: CallRow; event?: number }
/** The calls of a group that is no change, the newest first. */
function callsIn(scope: Group, { calls, rows, page }: Data): Named[] {
  if (scope.kind === 'version') return (calls ?? []).filter((c) => c.version_number === scope.n && isReal(c)).map((call) => ({ call }))
  const found = scope.kind === 'finding' ? page?.findings.find((f) => f.id === scope.id) : undefined
  const named = scope.kind === 'set' ? scope.ids.map((id) => ({ id, event: undefined })) : found ? callsOfFinding(found, page!, scope.kind === 'finding' && scope.all).map((c) => ({ id: c.call_id, event: c.seq ?? undefined })) : []
  return named.flatMap(({ id, event }) => (rows.has(id) ? [{ call: rows.get(id)!, event }] : [])).sort((a, b) => b.call.started_at.localeCompare(a.call.started_at))
}

function GroupPage({ agentId, scope, data }: { agentId: string; scope: Group; data: Data }) {
  const { calls, rows, proposals, page } = data
  const place = usePlace(placeOf(agentId, scope))
  const up = listOf(scope, calls ?? EMPTY)
  const change = scope.kind === 'change' ? proposals?.[scope.id] : undefined
  const callers = change && testCallers(change)
  const named = scope.kind === 'change' ? EMPTY : callsIn(scope, data)
  // What it is about may still be on its way.
  const waiting = !calls || (scope.kind === 'finding' && !page) || (scope.kind === 'change' && !proposals)
  const act =
    scope.kind === 'finding' && page?.findings.some((f) => f.id === scope.id) ? <button className="btn2 sm with-icon" onClick={() => openFinding(scope.id)}><RadarIcon />Show finding</button>
    : scope.kind === 'version' ? <button className="btn2 sm with-icon" onClick={() => openVersion(scope.n)}><HistoryIcon />Show version</button>
    : change ? <button className="btn2 sm with-icon" onClick={() => void openChange(agentId, change.chat_id, change.id)}><PencilIcon />Show change</button>
    : undefined
  const g = change?.gate
  const facts = g?.calls === 'running' ? (timeLeft(g.progress.seconds_left) ?? `${g.progress.done} of ${g.progress.total} done`) : g?.calls === 'stopped' || g?.calls === 'error' ? 'Stopped before they were done' : undefined
  return (
    <div className="dock-page calls-page" {...place.page}>
      <div className="page cl-page">
        <PageTop back={nameOf({ kind: up }, page, proposals)} onBack={() => openCallList(agentId, up)} title={waiting && scope.kind !== 'version' && scope.kind !== 'set' ? '\u00a0' : nameOf(scope, page, proposals)} facts={facts} acts={act} />
        {waiting ? <Wait /> : scope.kind === 'change' ? (
          callers?.length ? (
            <ul className="cls">
              <li className="cl by-caller head" aria-hidden><span /><span>Before</span><span>After</span><span /></li>
              {callers.map((c) => <ChangeCallerRow key={c.id} agentId={agentId} proposal={change!} c={c} rows={rows} />)}
            </ul>
          ) : <p className="muted">No calls yet.</p>
        ) : named.length ? (
          <ul className="cls">{named.slice(0, place.shown).map(({ call, event }) => <RealRow key={call.id} call={call} onOpen={() => openCall(agentId, call.id, { event }, { scope })} />)}</ul>
        ) : <p className="muted">No calls here any more.</p>}
        <More of={named.length} place={place} />
      </div>
    </div>
  )
}

/** The calls ⌃ and ⌄ go through: those of the list or group this one was opened from. Of a change, its caller's. */
function neighbours(scope: CallScope, q: string, callId: string, data: Data): Named[] {
  if (scope.kind === 'real') return searchCalls((data.calls ?? []).filter(isReal), q, data.seeds).map((call) => ({ call }))
  if (scope.kind === 'test') return linesFound(testLines(data.calls ?? [], data.changes), q, data).flatMap((x) => (x.kind === 'call' ? [{ call: x.call }] : []))
  if (isGroup(scope) && scope.kind !== 'change') return callsIn(scope, data)
  if (!isGroup(scope) || scope.kind !== 'change') return []
  const p = data.proposals?.[scope.id]
  const c = p && testCallers(p).find((x) => x.sides.some((y) => y.calls.some((z) => z.id === callId)))
  return c ? callsOfCaller(c).flatMap(({ id }) => (data.rows.has(id) ? [{ call: data.rows.get(id)!, event: judgedCall(data.rows.get(id)!)?.problems[0]?.at ?? undefined }] : [])) : []
}

function OpenCall({ agentId, callId, scope, q, data }: { agentId: string; callId: string; scope: CallScope; q: string; data: Data }) {
  const { page, proposals, rows, changes } = data
  const saved = useStore((s) => s.traces[callId])
  const gone = useStore((s) => !!s.noCall[callId])
  const found = rows.get(callId) ?? saved?.row
  const call = found?.agent_id === agentId ? found : undefined
  const live = onPhone(callId, data)
  // The stored trace is the source of truth: read each time a call is opened. One on the phone is followed to its result.
  useEffect(() => {
    let next: ReturnType<typeof setTimeout> | undefined
    let over = false
    const look = async () => {
      await useStore.getState().loadTrace(callId)
      if (live && !over) next = setTimeout(look, 700)
    }
    void look()
    return () => {
      over = true
      clearTimeout(next)
    }
  }, [callId, live])
  const near = useMemo(() => neighbours(scope, q, callId, data), [scope, q, callId, data.calls, data.changes, data.page, data.proposals, data.seeds])
  const back = { back: nameOf(scope, page, proposals), onBack: () => (isGroup(scope) ? openCallGroup(agentId, scope) : openCallList(agentId, scope.kind)) }
  const change = scope.kind === 'change' ? proposals?.[scope.id] : changes.find((p) => callIdsOf(p).includes(callId))
  const caller = change && testCallers(change).find((c) => c.sides.some((x) => x.calls.some((y) => y.id === callId)))
  const nth = caller && callsOfCaller(caller).find((c) => c.id === callId)
  const i = near.findIndex((x) => x.call.id === callId)
  const go = (n: Named) => openCall(agentId, n.call.id, { event: n.event }, { scope, q: q || undefined }, true)
  if (!call) return gone || found ? <NoCall {...back} /> : <div className="dock-page calls-page"><div className="page cl-page"><PageTop {...back} title={'\u00a0'} /><Wait /></div></div>
  return (
    <CallPage
      key={call.id}
      call={call}
      live={live}
      back={back}
      before={i > 0 ? () => go(near[i - 1]) : undefined}
      after={i >= 0 && i < near.length - 1 ? () => go(near[i + 1]) : undefined}
      caller={isCaller(call) || caller ? { id: caller?.id ?? callerOf(call), name: caller?.name } : undefined}
      place={nth && `${nth.side === 'after' ? 'After' : 'Before'}, ${nth.n} of ${nth.of}`}
      findings={scope.kind === 'finding' || !isReal(call) ? EMPTY : findingsOf(page, call.id)}
      inVersion={scope.kind === 'version'}
    />
  )
}

/** The agent's Calls tab. */
export function CallsTab({ agentId }: { agentId: string }) {
  const at = useStore((s) => s.callsAt[agentId])
  const data = useCalls(agentId)
  useFresh(agentId, data)
  const known = useStore((s) => !!s.agents[agentId])
  const row = useStore((s) => (at?.callId ? s.traces[at.callId]?.row : undefined))
  if (!known) return null
  const { calls, changes } = data
  const scope = scopeOf(at ?? {}, row && !data.rows.has(row.id) ? [...(calls ?? EMPTY), row] : (calls ?? EMPTY), changes)
  const q = at?.q ?? ''
  if (at?.callId) return <OpenCall agentId={agentId} callId={at.callId} scope={scope} q={q} data={data} />
  return isGroup(scope) ? <GroupPage key={placeOf(agentId, scope)} agentId={agentId} scope={scope} data={data} /> : <ListPage key={scope.kind} agentId={agentId} kind={scope.kind} q={q} data={data} />
}
