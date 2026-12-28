import { useEffect, useRef, useState, type ReactNode } from 'react'
import { callAgain, toggleCall } from '../commands'
import type { Seed } from '../api'
import type { Proposal } from '../copilot/types'
import { filled } from '../callers'
import { ago, fmtDuration, humanize, isOutgoing } from '../logic'
import { judgedRun } from '../judged'
import { openCall, showCallOnGraph } from '../nav'
import { callRunning, callTarget, firstDraftOf, coveringRecords, currentStep, modeLabel, ranOnLabel, requiredInputs, targetOf, useNextRun, useStore, type LiveCall } from '../store'
import { IconBtn } from '../ui/IconBtn'
import { BackIcon, ChevronRightIcon, GraphIcon, PhoneIcon, TrashIcon } from '../ui/Icons'
import { testCallers } from '../testCalls'
import { useClock } from '../ui/useClock'
import { CallerCard } from './CallerCard'
import { CallSummary, Transcript, Typing } from './Transcript'

const duration = (c: LiveCall) => fmtDuration((c.endedAt ?? Date.now()) - c.startedAt)

/**
 * The Test tab: a list of the test callers, and a page for the call that is going on. A call plays out on its page live
 * and is reviewed there when it ends. Back leads to the list, also during a call, which goes on meanwhile. The Calls tab
 * keeps the full history.
 */
export function TestPanel({ agentId }: { agentId: string }) {
  const call = useStore((s) => (s.call?.agentId === agentId ? s.call : null))
  const away = useStore((s) => s.callAway)
  if (call && !away) {
    if (!call.ended) return <LiveCallView call={call} />
    return call.error ? <CallFailure call={call} /> : <CallResult call={call} />
  }
  return (
    <div className="page fd-page tc-list">
      <CallSetup agentId={agentId} />
      {call && <Running call={call} />}
      <Callers agentId={agentId} />
    </div>
  )
}

/** Your own call, going on while the list is on screen. */
function Running({ call }: { call: LiveCall }) {
  const renames = useStore((s) => s.renames[call.agentId])
  useClock(true)
  return (
    <button className="tc-running" onClick={() => useStore.getState().backToCall()}>
      <span className="dot" />
      <span className="strong">{callName(call)}</span>
      <span className="muted ellipsis">{duration(call)}{call.trace.active ? `, at ${humanize(currentStep(renames, call.renameAt, call.active))}` : ''}</span>
      <span className="tc-open">Open<ChevronRightIcon /></span>
    </button>
  )
}

/** The top of a call's page: the way back, its name and what can be done with it, and one line about it. */
function CallTop({ call, acts, children }: { call: LiveCall; acts?: ReactNode; children?: ReactNode }) {
  return (
    <>
      <button className="tc-back" aria-label="Back to Test" title={call.ended || call.watched ? 'Back to the list' : 'Back to the list. Your call goes on'} onClick={() => useStore.getState().closeCall()}><BackIcon />Test</button>
      <div className="tc-top">
        <div className="fd-head">
          <h2 className="ser h2" title={callName(call)}>{callName(call)}</h2>
          {acts}
        </div>
        {children}
      </div>
    </>
  )
}

type Tone = 'good' | 'bad' | 'none' | 'running' | 'call'
/** The round mark of how a call went, as on the Findings tab. */
function Mark({ tone }: { tone: Tone }) {
  if (tone === 'running') return <span className="fd-mark"><span className="fd-spin" /></span>
  if (tone === 'call') return <span className="fd-mark tc-phone"><PhoneIcon /></span>
  return (
    <span className={`fd-mark ${tone === 'good' ? 'resolved' : tone === 'bad' ? 'back' : 'suggested'}`}>
      <svg viewBox="0 0 18 18" aria-hidden>
        <circle className="ring" cx="9" cy="9" r="7.5" />
        {tone === 'good' && <path d="m5.7 9.2 2.2 2.2 4.4-4.6" />}
        {tone === 'bad' && <path d="m6.5 6.5 5 5m0-5-5 5" />}
      </svg>
    </span>
  )
}

/** What a call is called in the panel: who called, or "Test call". */
const callName = (c: LiveCall) => c.caller?.name ?? 'Test call'

function CallSetup({ agentId }: { agentId: string }) {
  const rec = useStore((s) => s.agents[agentId])
  const records = useStore((s) => s.records)
  const recordsFailed = useStore((s) => s.recordsFailed)
  const mode = useStore((s) => s.callMode)
  const last = useStore((s) => s.lastRecord[agentId])
  const busy = useStore(callRunning)
  const mine = useStore((s) => callRunning(s) && s.call!.agentId === agentId)
  const { n, dirty } = useNextRun(agentId)
  const preview = useStore((s) => (s.preview?.agentId === agentId ? s.preview : null))
  const state = useStore((s) => (preview ? s.copilot[agentId]?.proposals[preview.proposalId]?.state : undefined))
  const waiting = useStore((s) => firstDraftOf(s, agentId))
  const { setCallMode, setRecord } = useStore.getState()
  const on = callTarget(rec, preview, state)
  if (!rec || !on) return null
  const { doc, errors, proposalId } = on
  // An empty draft can't be called, but the agent the copilot proposed for it can, once it is showing.
  const first = !rec.draft.nodes.length && !proposalId ? waiting : undefined
  // Only an outgoing agent calls about a record; an incoming one learns everything by asking.
  const need = isOutgoing(doc) ? requiredInputs(doc) : []
  const options = coveringRecords(doc, records)
  const record = options.find((r) => r.id === last)?.id ?? options[0]?.id
  const picked = options.find((r) => r.id === record)
  const noRecord = need.length > 0 && records.length > 0 && options.length === 0
  const loadingRecords = need.length > 0 && records.length === 0
  const details = picked && need.map((i) => `${i.label || humanize(i.name)}: ${picked.fields[i.name]}`).join('\n')
  return (
    <section className="tc-setup" aria-label="New call">
      <div className="fd-head">
        <h2 className="ser h2">Test</h2>
        {!mine && <><div className="seg" role="radiogroup" aria-label="Mode">
          {(['voice', 'text'] as const).map((m) => (
            <button key={m} role="radio" aria-checked={mode === m} className={mode === m ? 'on' : ''} title={m === 'voice' ? 'Talk to the agent' : 'Type the caller’s turns. Same agent.'} onClick={() => setCallMode(m)}>
              {modeLabel(m)}
            </button>
          ))}
        </div>
        <button className="btn sm" disabled={errors.length > 0 || noRecord || loadingRecords || busy} title={busy ? 'One call at a time' : proposalId ? 'Calls the proposed change (⌘↵)' : `Calls the draft as it is now${dirty ? '' : `, which is v${n}`} (⌘↵)`} onClick={() => toggleCall(agentId)}>
          Start call
        </button></>}
      </div>
      {!mine && proposalId && <span className="muted small">{rec.draft.nodes.length ? 'Calls the proposed change. To call your draft, press Hide on the graph.' : 'Calls the proposed first draft.'}</span>}
      {!mine && need.length > 0 && !noRecord && (
        <div className="col" style={{ gap: 4, minWidth: 0 }}>
          <label className="setup-k" htmlFor="call-about">Call about</label>
          {options.length > 0 ? (
            <select id="call-about" className="in sm" title={details} value={record} onChange={(e) => setRecord(agentId, e.target.value)}>
              {options.map((r) => (
                <option key={r.id} value={r.id}>{r.label}</option>
              ))}
            </select>
          ) : (
            <span className="muted small">
              {records.length ? (
                'No record has every detail this agent needs.'
              ) : recordsFailed ? (
                <>
                  Couldn't load the records.{' '}
                  <button className="btn2 sm" onClick={() => void useStore.getState().loadRefs()}>
                    Retry
                  </button>
                </>
              ) : (
                'Loading records…'
              )}
            </span>
          )}
        </div>
      )}
      {first && (
        <span className="muted small">
          {first.state === 'building' ? 'The copilot is still writing this agent.' : <>The first draft isn't applied yet. <button className="link small" onClick={() => void useStore.getState().showPreview(agentId, first.id, 'graph')}>Show it to call it</button></>}
        </span>
      )}
      {errors.length > 0 && !first && (
        <div className="call-error" role="alert">
          Can't start a call: {errors.map((p) => p.message).join(' ')}
        </div>
      )}
      {noRecord && <div className="call-error" role="alert">No record covers {need.map((i) => humanize(i.name)).join(', ')}. Change the details known before the call to ones the mock data has.</div>}
    </section>
  )
}

/** The live call: status line, the transcript streaming in, and End call or the caller's input. A test caller's call is only followed. */
function LiveCallView({ call }: { call: LiveCall }) {
  const renames = useStore((s) => s.renames[call.agentId])
  const hangUp = useStore((s) => s.hangUp)
  const scroller = useRef<HTMLDivElement>(null)
  useClock(true)
  const n = call.trace.events.length
  useEffect(() => {
    const el = scroller.current
    if (el) el.scrollTop = el.scrollHeight
  }, [n, call.awaiting, call.sending, call.trace.ended])
  const connected = call.trace.events.length > 0 || !!call.trace.callId
  // The speech service returned no audio for a reply (the backend's speech_failed error).
  const voiceFailed = call.trace.events.find((e) => e.type === 'error' && e.code === 'speech_failed')
  const at = `at ${humanize(currentStep(renames, call.renameAt, call.active))}`
  // What the strip on the list says.
  const meta = `${duration(call)}, ${at}`
  // Whose turn it is, where only text goes back and forth. After a test caller's last line nobody answers.
  const last = call.trace.events[n - 1]
  const speaking = !last || call.mode === 'voice' || call.trace.ended ? null : call.watched && last.type === 'turn' && last.who === 'agent' ? 'caller' : call.watched || (!call.awaiting && !!call.trace.callId) ? 'agent' : null
  return (
    <div className="page call-panel">
      <CallTop call={call} acts={!call.watched && <button className="btn2 sm" title="End the call (⌘↵)" onClick={() => void hangUp()}>End call</button>}>
        <span className="tc-meta"><span className="dot" />{connected ? meta : 'Connecting…'}</span>
      </CallTop>
      {voiceFailed && voiceFailed.type === 'error' && (
        <div className="call-error" role="alert">
          Agent voice failed: {voiceFailed.message}
        </div>
      )}
      <div className="call-scroll" ref={scroller}>
        <Transcript agentId={call.agentId} events={call.trace.events} renameAt={call.renameAt} inTest pending={call.sending} compact />
        {speaking && <Typing who={speaking} />}
        {call.trace.events.length === 0 && call.mode === 'voice' && (
          <div className="muted small">Allow the microphone if the browser asks.</div>
        )}
      </div>
      {call.mode === 'text' && !call.watched && <CallerInput awaiting={!!call.awaiting} />}
    </div>
  )
}

/** Text calls: the caller's turn, typed. Enabled once the agent has spoken. */
function CallerInput({ awaiting }: { awaiting: boolean }) {
  const sendText = useStore((s) => s.sendText)
  const [v, setV] = useState('')
  const ref = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (awaiting) ref.current?.focus()
  }, [awaiting])
  const send = () => {
    if (!v.trim()) return
    void sendText(v)
    setV('')
  }
  return (
    <form
      className="caller-input"
      onSubmit={(e) => {
        e.preventDefault()
        send()
      }}
    >
      <input ref={ref} className="in" aria-label="What the caller says" placeholder={awaiting ? 'Type what the caller says' : 'The agent is speaking…'} disabled={!awaiting} value={v} onChange={(e) => setV(e.target.value)} />
      <button className="btn sm" type="submit" disabled={!awaiting || !v.trim()}>Send</button>
    </form>
  )
}

/** The same call once more: by the same test caller, or with your own setup. */
const runAgain = (call: LiveCall) => (call.caller ? void useStore.getState().runSeeds(call.agentId, [call.caller.id]) : callAgain(call))

/** After the call: how it went, what was collected, and the transcript to review. */
function CallResult({ call }: { call: LiveCall }) {
  const scroller = useRef<HTMLDivElement>(null)
  // It stays at its last words.
  useEffect(() => {
    const el = scroller.current
    if (el) el.scrollTop = el.scrollHeight
  }, [call.savedId])
  const end = call.trace.ended
  const secs = end?.duration_s != null ? end.duration_s * 1000 : (call.endedAt ?? Date.now()) - call.startedAt
  const again = () => runAgain(call)
  // Somebody written for a change is only there while it shows.
  const here = useStore((s) => !call.caller || !!s.seeds[targetOf(s, call.agentId)?.proposalId ?? call.agentId]?.some((x) => x.id === call.caller!.id))
  return (
    <div className="page call-panel">
      <CallTop
        call={call}
        acts={
          <>
            {call.savedId && <IconBtn label="Show on graph" onClick={() => void showCallOnGraph(call.agentId, call.savedId!)}><GraphIcon /></IconBtn>}
            {here && <button className="btn2 sm" onClick={(e) => e.detail < 2 && again()}>Run again</button>}
          </>
        }
      >
        <span className="tc-meta">
          {call.judged && <Mark tone={call.judged.passed ? 'good' : 'bad'} />}
          {call.judged && <span className={call.judged.passed ? 'tc-good' : 'tc-bad'}>{call.judged.passed ? 'Went well' : 'Went wrong'}</span>}
          <span>{ranOnLabel(call.version, !!call.proposalId)}</span>
          <span>{fmtDuration(secs)}</span>
          {call.savedId && <button className="link small" onClick={() => openCall(call.agentId, call.savedId!)}>Open in Calls</button>}
        </span>
      </CallTop>
      <details className="tc-sum">
        <summary className="fd-sec">Summary<ChevronRightIcon /></summary>
        <CallSummary trace={call.trace} />
      </details>
      <div className="call-scroll" ref={scroller}>
        <Transcript agentId={call.agentId} events={call.trace.events} renameAt={call.renameAt} inTest compact judged={call.judged} />
      </div>
    </div>
  )
}

/** A call that failed: the plain reason and a Retry, inside the Test tab. */
function CallFailure({ call }: { call: LiveCall }) {
  const err = call.error!
  // These three say in their text what their title says.
  const titled = err.kind === 'refused' || err.kind === 'failed'
  const where = call.trace.active ?? call.active
  const again = () => runAgain(call)
  return (
    <section className="page fd-page" aria-label="Call failed">
      <CallTop call={call} acts={<button className="btn2 sm" onClick={again}>Retry</button>}>
        {call.savedId && <span className="tc-meta">
          Stopped after {duration(call)} in {humanize(where)}
          <button className="link small" onClick={() => openCall(call.agentId, call.savedId!)}>Open in Calls</button>
        </span>}
      </CallTop>
      <div className="call-error" role="alert">
        {titled && <><span className="strong">{err.title}.</span>{' '}</>}{err.text}
        {err.problems && err.problems.length > 1 && (
          <ul style={{ margin: '6px 0 0', paddingLeft: 18 }}>
            {err.problems.slice(1).map((p, i) => (
              <li key={i}>{p.message}</li>
            ))}
          </ul>
        )}
      </div>
    </section>
  )
}

/** `change`: what they call while it is showing. Null: the draft. */
function CallerRow({ agentId, seed, blocked, change }: { agentId: string; seed: Seed; blocked: boolean; change: Proposal | null }) {
  const record = useStore((s) => s.records.find((r) => r.id === seed.record_id))
  const [removing, setRemoving] = useState(false)
  const { runSeeds, deleteSeed, watchCaller } = useStore.getState()
  const onCard = change && cardRun(change, seed.id)
  // Their own call to the change, unless its card has them on the phone again. Without one, what the card's calls said.
  const mine = !onCard?.running && seed.last_run
  const run = mine || onCard || seed.last_run
  const open = run?.running && run === onCard ? (run.live_call_id ? () => openCall(agentId, run.live_call_id!) : null) : run?.running ? () => void watchCaller(agentId, seed.id) : run?.call_id ? () => openCall(agentId, run.call_id!, { event: judgedRun(run)?.problems[0]?.at ?? undefined }) : null
  const said = run?.running ? 'Calling' : !run?.call_id ? 'Not called yet' : `${run.passed ? 'Went well' : 'Went wrong'}${run.on_draft ? '' : change ? ', before the last edit' : ', on an older draft'}`
  const row = useRef<HTMLLIElement>(null)
  const asked = useStore((s) => s.callerFocus === seed.id)
  useEffect(() => {
    if (!asked) return
    // Once its tab is on screen.
    requestAnimationFrame(() => requestAnimationFrame(() => {
      row.current?.scrollIntoView({ block: 'nearest' })
      row.current?.classList.add('asked')
      useStore.setState({ callerFocus: null })
    }))
  }, [asked])
  const tone: Tone = run?.running ? 'running' : !run?.call_id ? 'none' : run.passed ? 'good' : 'bad'
  const why = run?.running ? [] : (judgedRun(run)?.problems ?? []).map((p) => p.text)
  // Only an older draft is worth a word more than when, and a call that was not made needs none.
  const when = !run?.call_id ? '' : run.on_draft ? run.at && ago(Date.parse(run.at)) : change ? 'before the edit' : 'older draft'
  return (
    <li
      ref={row}
      onAnimationEnd={(e) => e.currentTarget.classList.remove('asked')}
      className={`fd ${removing ? 'menu-open' : ''}`}
      onKeyDown={(e) => e.key === 'Escape' && setRemoving(false)}
      onBlur={(e) => !e.currentTarget.contains(e.relatedTarget) && setRemoving(false)}
    >
      <span>
        <Mark tone={tone} />
        <span className="sr-only">{said}</span>
      </span>
      <CallerCard className="fd-main" agentId={agentId} caller={seed} result={{ said: run?.call_id && !run.running ? `Last call: ${said.toLowerCase()}` : said, bad: tone === 'bad', why }}>
        {open ? <button className="fd-title" onClick={open}>{seed.name}</button> : <span className="fd-title">{seed.name}</span>}
        <span className="fd-line">{removing ? 'Remove this caller for good?' : filled(seed.goal, record)}</span>
      </CallerCard>
      <div className="fd-end">
        <span className="fd-count">{run?.running ? 'Calling…' : when}{open && <ChevronRightIcon />}</span>
        <span className="fd-acts">
          {removing ? (
            <>
              <button className="btn2 sm" onClick={() => void deleteSeed(agentId, seed.id)}>Remove</button>
              <button className="btn2 sm" autoFocus onClick={() => setRemoving(false)}>Keep</button>
            </>
          ) : (
            <>
              {run?.running ? (
                <button className="btn2 sm" aria-label={`Watch ${seed.name}`} disabled={!open} onClick={open ?? undefined}>Watch</button>
              ) : (
                <button className="btn2 sm" aria-label={`Run ${seed.name}`} disabled={blocked} title={`Calls ${change ? 'the proposed change' : 'your draft'} once, as text`} onClick={() => void runSeeds(agentId, [seed.id])}>Run</button>
              )}
              {/* One written for the change is saved with it, or goes with it. */}
              {!change?.new_callers?.some((x) => x.id === seed.id) && <IconBtn label={`Remove ${seed.name}`} onClick={() => setRemoving(true)}><TrashIcon /></IconBtn>}
            </>
          )}
        </span>
      </div>
    </li>
  )
}

/** How a caller's calls to a change went, by the change's own test calls: as if they were one. */
function cardRun(change: Proposal, id: string): Seed['last_run'] {
  const calls = testCallers(change).find((c) => c.id === id)?.sides.find((x) => x.side === 'after')
  if (!calls) return null
  const live = calls.calls.find((c) => c.state === 'live')
  const shown = calls.calls.find((c) => c.state === 'bad') ?? calls.calls.find((c) => c.state === 'good')
  const running = !!live || calls.connecting + calls.waiting > 0
  if (!running && !shown) return null
  const said = change.gate?.seeds.find((x) => x.seed_id === id)?.after?.calls?.find((c) => c.call_id === shown?.id)
  return { call_id: shown?.id ?? null, passed: shown ? shown.state === 'good' : null, failed_checks: said?.failed_checks ?? [], at: null, on_draft: true, running, live_call_id: live?.id ?? null }
}

/** Simulated callers, saved with the agent: every change can be tried on them. They call the draft in the background, or
 * the proposed change that is showing. */
function Callers({ agentId }: { agentId: string }) {
  const saved = useStore((s) => s.seeds[agentId])
  const change = useStore((s) => (s.preview?.agentId === agentId ? s.copilot[agentId]?.proposals[s.preview.proposalId] : undefined)) ?? null
  const ofChange = useStore((s) => (change ? s.seeds[change.id] : undefined))
  const blocked = useStore((s) => (targetOf(s, agentId)?.errors.length ?? 0) > 0) || (!!change && (change.state !== 'ready' || change.clashes.length > 0))
  // Whether a last call was on the agent as it is now changes with every edit.
  const doc = useStore((s) => targetOf(s, agentId)?.doc)
  const written = change?.new_callers ?? []
  // Until its own list is here, who they are is known. Those written for it come first.
  const all = change ? (ofChange ?? [...written.map((x) => ({ ...x, last_run: null })), ...(saved ?? []).map((x) => ({ ...x, last_run: null }))]) : saved
  const isNew = (x: Seed) => written.some((w) => w.id === x.id)
  const list = all && [...all.filter(isNew), ...all.filter((x) => !isNew(x))]
  const changeId = change?.id
  const tested = change?.gate?.calls
  useEffect(() => {
    if (changeId) void useStore.getState().loadSeeds(agentId, changeId)
  }, [agentId, changeId, tested])
  useEffect(() => {
    const t = setTimeout(() => void useStore.getState().loadSeeds(agentId, changeId), 900)
    return () => clearTimeout(t)
  }, [agentId, changeId, doc])
  return (
    <section aria-label="Test callers">
      <div className="tc-sec">
        <span className="fd-sec">Test callers</span>
        {!!list?.length && <button className="link" disabled={blocked || list.every((x) => x.last_run?.running)} title={`${list.length} calls to ${change ? 'the proposed change' : 'your draft'}, one from each`} onClick={() => void useStore.getState().runSeeds(agentId)}>Run all</button>}
      </div>
      {!list && <span className="muted small">Loading…</span>}
      {list && !list.length && <span className="muted small">None yet. When the copilot fixes a problem, it can keep the caller who had it.</span>}
      <ul className="fds">{list?.map((x) => <CallerRow key={x.id} agentId={agentId} seed={x} blocked={blocked} change={change} />)}</ul>
    </section>
  )
}
