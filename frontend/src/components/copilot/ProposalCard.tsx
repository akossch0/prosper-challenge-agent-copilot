import { useEffect, useState, type ReactNode } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { accepted, appliedRows, canTest, cardState, fixRequest, goesWrong, planOf, priceOf, timeLeft } from '../../copilot/checks'
import type { CheckRow, Edits, Proposal } from '../../copilot/types'
import { showTab } from '../../dock'
import { plainNames } from '../../logic'
import { openCall, openCallGroup, useTestCallsShown } from '../../nav'
import { isOpenProposal, useLock, useStore, type Place } from '../../store'
import { previewShown } from '../../store/preview'
import { testCallers } from '../../testCalls'
import { Hint } from '../../ui/Hint'
import { ChevronDownSmIcon, ChevronRightIcon, WarnIcon } from '../../ui/Icons'
import { Ring } from '../../ui/Ring'
import { ChangeParts, Places, type ShowIn } from './ChangeParts'
import { CheckLine } from './CheckLine'
import { EditRows } from './EditRows'

function Fold({ title, children }: { title: ReactNode; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="cc-fold">
      <button className="cc-fold-btn" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? <ChevronDownSmIcon /> : <ChevronRightIcon />}
        {title}
      </button>
      {open && <div className="cc-fold-body">{children}</div>}
    </div>
  )
}

const Warning = ({ children }: { children: ReactNode }) => (
  <div className="cc-box">
    <WarnIcon />
    <div>{children}</div>
  </div>
)

/** The results of the checks, one line each. One that found something opens the call that shows it, the others all calls of
 *  the change. */
function Checks({ p, rows }: { p: Proposal; rows: CheckRow[] }) {
  const { callId } = useTestCallsShown(p.agent_id, p.id)
  const tested = testCallers(p).length > 0
  return (
    <ul className="ck-rows" aria-label="Checks">
      {rows.map((r) => {
        const wrong = r.state === 'problem' ? r.calls[0] : undefined
        const opens = !!wrong || (tested && (r.calls.length > 0 || r.state === 'running'))
        const open = () => {
          const change = { kind: 'change', id: p.id } as const
          if (wrong) openCall(p.agent_id, wrong.call_id, wrong.at == null ? null : { event: wrong.at }, { scope: change })
          else openCallGroup(p.agent_id, change)
        }
        const inside = (
          <>
            <CheckLine row={r} />
            {opens && <span className="ck-go"><ChevronRightIcon /></span>}
          </>
        )
        const on = !!callId && r.calls.some((c) => c.call_id === callId)
        return (
          <li key={r.id} className={`ck ${r.state} ${on ? 'on' : ''}`}>
            {opens ? <button className="ck-in" aria-current={on || undefined} onClick={open}>{inside}</button> : <div className="ck-in">{inside}</div>}
          </li>
        )
      })}
    </ul>
  )
}

const PLACES: Place[] = ['graph', 'guidelines', 'settings']

/** Where the change can be seen: a press goes there. Hide, above each place, is what takes it off. */
function useShowIn(agentId: string, p: Proposal | undefined): ShowIn | null {
  const on = useStore(useShallow((s) => (p ? PLACES.filter((place) => previewShown(s, p.id, place)) : [])))
  if (!p || p.clashes.length || p.in_draft === false) return null
  const { showPreview, select } = useStore.getState()
  if (isOpenProposal(p)) return { on, press: (place) => void showPreview(agentId, p.id, place) }
  return { on: [], press: (place) => (place === 'settings' ? select({ kind: 'agent' }) : showTab(place)) }
}

/** A change can come with a guideline of its own, proposed apart from it. Both are on this card. */
const editsOf = (p: Proposal, dep: Proposal | undefined): Edits =>
  dep && dep.state !== 'discarded' && dep.state !== 'replaced' ? { agent: p.edits.agent, guidelines: [...dep.edits.guidelines.filter((g) => !p.edits.guidelines.some((x) => x.id === g.id)), ...p.edits.guidelines] } : p.edits

/** A change to the agent: what callers notice, what it edits, how it was checked, and the decision. */
export function ProposalCard({ agentId, id }: { agentId: string; id: string }) {
  const p = useStore((s) => s.copilot[agentId]?.proposals[id])
  const dep = useStore((s) => (p?.depends_on ? s.copilot[agentId]?.proposals[p.depends_on] : undefined))
  const partner = useStore((s) => (p?.needs_proposal ? s.copilot[agentId]?.proposals[p.needs_proposal] : undefined))
  const previewed = useStore((s) => s.preview?.proposalId === id)
  const applying = useStore((s) => s.applying)
  const running = useStore((s) => (p ? s.copilot[agentId]?.chats[p.chat_id]?.run?.status === 'running' : false))
  const locked = !!useLock(agentId)
  const draft = useStore((s) => s.agents[agentId]?.draft)
  const show = useShowIn(agentId, p)
  const [busy, setBusy] = useState(false)
  // An edit under the preview: put the change on the new draft once the typing stops.
  useEffect(() => {
    if (!previewed) return
    const t = setTimeout(() => void useStore.getState().refreshPreview(agentId), 600)
    return () => clearTimeout(t)
  }, [previewed, draft, agentId])
  if (!p) return null

  const s = useStore.getState()
  const title = plainNames(p.title)
  const edits = editsOf(p, dep)
  const why = p.why && plainNames(p.why)
  // Of a change to the settings or the guidelines alone, the words themselves say it.
  const drawn = edits.agent.some((e) => e.kind === 'step' || e.kind === 'transition')
  const notice = p.kind === 'restore' ? why : drawn && plainNames(p.aim || p.effect)
  const state = cardState(p)
  const frame = { id: `change-${id}`, 'aria-label': `Change: ${p.title}`, 'data-state': state }

  if (state === 'discarded' || state === 'replaced')
    return (
      <section {...frame} className="cc closed">
        <Fold title={<span className="ellipsis">{state === 'discarded' ? 'Discarded' : 'Revised'}: {title}</span>}>
          <div className="cc-sec">
            {why && <p>{why}</p>}
            <EditRows edits={edits} />
          </div>
        </Fold>
      </section>
    )

  const off = busy || !!applying
  const act = async (f: () => Promise<unknown>) => {
    setBusy(true)
    await f()
    setBusy(false)
  }
  const wait = locked ? 'Wait until the test call ends' : undefined
  const fix = fixRequest(p)
  const askForFix = (main = false) => fix && !running && <button className={`${main ? 'btn' : 'btn2'} sm`} disabled={off} onClick={() => void act(() => s.sendChat(agentId, fix, isOpenProposal(p) ? id : undefined))}>Ask for a fix</button>

  if (state === 'applied') {
    const gone = p.in_draft === false
    const rows = gone ? [] : appliedRows(p)
    const known = goesWrong(p) && !gone
    const undo = p.undo && <button className="btn2 sm" disabled={off || locked} title={wait} onClick={() => void act(() => s.undoProposal(agentId, id))}>Undo</button>
    const fixIt = askForFix()
    return (
      <section {...frame} className="cc">
        <div className="cc-sec">
          <h3>{title}</h3>
          <p className="cc-applied">Applied{p.version ? ` as v${p.version}` : ''}{gone ? ', no longer in the agent' : known ? ' with a known problem' : ''}</p>
          {notice && <p className="cc-notice">{notice}</p>}
          <Places edits={edits} show={show} />
        </div>
        <ChangeParts edits={edits} show={show} />
        {rows.length > 0 && <div className="cc-sec"><Checks p={p} rows={rows} /></div>}
        {!gone && (undo || fixIt) && <div className="cc-foot"><div className="cc-actions">{undo}{fixIt}</div></div>}
      </section>
    )
  }

  const redo = () => void act(() => s.sendChat(agentId, `Redo "${p.title}" on my current draft, and keep my edits.`, id))
  const apply = () => void s.applyProposal(agentId, id, { keep: true, accept: accepted(p.gate, p.estimate) })
  const test = () => void act(() => s.testProposal(agentId, id))
  const left = state === 'checking' && timeLeft(p.gate?.progress?.seconds_left)
  const wrong = goesWrong(p)
  const fixFirst = wrong && !canTest(p) && askForFix(true)
  return (
    <section {...frame} className="cc">
      <div className="cc-sec">
        <h3>{title}</h3>
        {p.clashes.length > 0 && <Warning>This no longer fits your draft. {p.clashes.map((c) => plainNames(c.text)).join(' ')}</Warning>}
        {p.changes_your_edits.length > 0 && <Warning>{p.changes_your_edits.map((c) => <p key={`${c.id}${c.field}`}>{plainNames(c.text)}</p>)}</Warning>}
        {state === 'building' && <span className="cc-writing">{running && <Ring />}{running ? 'Still writing it…' : 'Not finished. It waits for your answer.'}</span>}
        {state !== 'clash' && state !== 'building' && notice && <p className="cc-notice">{notice}</p>}
        {state !== 'clash' && <Places edits={edits} show={show} />}
      </div>
      {state !== 'clash' && state !== 'building' && (
        <>
          <ChangeParts edits={edits} show={show} callers={draft && !draft.nodes.length ? p.new_callers : undefined} />
          {p.checks.length > 0 && <div className="cc-sec"><Checks p={p} rows={p.checks} /></div>}
        </>
      )}
      {state !== 'building' && (
        <div className="cc-foot">
          <div className="cc-actions">
            {fixFirst}
            {state === 'clash' ? (
              <button className="btn sm" disabled={off || running} onClick={redo}>Redo on my draft</button>
            ) : partner ? (
              <span className="muted">Goes in with "{plainNames(partner.title)}"</span>
            ) : (
              <button className={`${fixFirst ? 'btn2' : 'btn'} sm`} disabled={off || locked} title={wait} onClick={apply}>{applying === id ? 'Applying…' : wrong ? 'Apply anyway' : 'Apply'}</button>
            )}
            {state === 'checking' && <button className="btn2 sm" disabled={off} onClick={() => void act(() => s.stopTest(agentId, id))}>Stop</button>}
            {left && <span className="muted">{left}</span>}
            {state === 'ready' && (canTest(p) ? <Hint text={planOf(p.estimate!)} trigger={<button className="btn2 sm" disabled={off} onClick={test}>Test with calls<span className="cc-price">{priceOf(p.estimate!)}</span></button>} /> : !fixFirst && askForFix())}
            <button className="cc-quiet last" disabled={off} onClick={() => void act(() => s.discardProposal(agentId, id))}>Discard</button>
          </div>
        </div>
      )}
    </section>
  )
}
