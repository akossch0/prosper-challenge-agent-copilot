import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { VersionSummary } from '../api'
import { saveNow } from '../commands'
import { copilotApi } from '../copilot/api'
import { knownThen } from '../copilot/checks'
import type { ChangeRecord, Proposal } from '../copilot/types'
import { agoInWords, plural } from '../logic'
import { isReal } from '../callScope'
import { openCallGroup, openVersion } from '../nav'
import { useLock, useNextRun, useStore } from '../store'
import { ChevronDownIcon, ChevronRightIcon } from '../ui/Icons'
import { NameField } from '../ui/NameField'
import { CheckLine } from './copilot/CheckLine'
import { EditRows } from './copilot/EditRows'

/** An applied change, also while the copilot is closed. Undefined until known, null when its chat was deleted. */
function useChange(agentId: string, id: string): Proposal | null | undefined {
  const here = useStore((s) => s.copilot[agentId]?.proposals[id])
  const [found, setFound] = useState<Proposal | null>()
  useEffect(() => {
    if (here) return
    let on = true
    void copilotApi().then((a) => a.proposal(id)).catch(() => null).then((p) => on && setFound(p))
    return () => void (on = false)
  }, [here, id])
  return here ?? found
}

/** An applied change behind a version: what was known about it then, and the chat it came from. */
function Change({ agentId, r, titled }: { agentId: string; r: ChangeRecord; titled: boolean }) {
  const p = useChange(agentId, r.proposal_id)
  const s = useStore.getState()
  if (p === undefined) return null
  return (
    <>
      {titled && <span className="strong">{r.title}</span>}
      <ul className="ck-rows">
        {knownThen(r, p).map((x) => <li key={x.id} className={`ck ck-in ${x.state}`}><CheckLine row={x} /></li>)}
      </ul>
      {p && r.chat_id && <button className="cp-link" onClick={() => (s.setCopilotOpen(true), s.openChat(agentId, r.chat_id))}>Open the chat</button>}
    </>
  )
}

/** One line of the list. `children`: what opens under it. */
function Row({ n, title, meta, end, open, onToggle, children }: { n: string; title: ReactNode; meta: ReactNode; end?: ReactNode; open: boolean; onToggle: (() => void) | null; children?: ReactNode }) {
  return (
    <li className={`mv ${open ? 'open' : ''}`}>
      <div className="mv-row">
        <span className="mv-n">{n}</span>
        <div className="mv-main">
          {typeof title === 'string' && onToggle ? <button className="mv-msg" aria-expanded={open} onClick={onToggle}>{title}</button> : <span className="mv-msg">{title}</span>}
          <span className="mv-meta">{meta}</span>
        </div>
        {end}
        <span className="mv-chevron" aria-hidden>{onToggle && (open ? <ChevronDownIcon /> : <ChevronRightIcon />)}</span>
      </div>
      {open && <div className="mv-body">{children}</div>}
    </li>
  )
}

/** What is in the draft and in no version yet. */
function DraftRow({ agentId, n }: { agentId: string; n: number }) {
  const [open, setOpen] = useState(false)
  const draft = useStore((s) => s.agents[agentId]?.draft)
  const found = useStore((s) => s.draftEdits[agentId])
  const first = useStore((s) => !s.agents[agentId]?.latest)
  // Asked again once an edit has settled.
  useEffect(() => {
    const t = setTimeout(() => void useStore.getState().loadDraftEdits(agentId), useStore.getState().draftEdits[agentId] ? 700 : 0)
    return () => clearTimeout(t)
  }, [agentId, draft])
  const count = found?.count ?? 0
  const title = first ? 'Not saved yet' : count ? plural(count, 'unsaved edit') : 'Unsaved edits'
  const meta = (
    <>
      {found?.message ?? '\u00a0'}
      {!!found?.errors && <span className="err-text"> {plural(found.errors, 'error')} to fix before saving</span>}
    </>
  )
  return (
    <Row n="Draft" title={title} meta={meta} open={open && count > 0} onToggle={count ? () => setOpen(!open) : null} end={<button className="btn sm" onClick={() => void saveNow(agentId)}>Save v{n}</button>}>
      {found?.edits && <EditRows edits={found.edits} />}
    </Row>
  )
}

function VersionRow({ agentId, v, latest, dirty }: { agentId: string; v: VersionSummary; latest: boolean; dirty: boolean }) {
  const locked = !!useLock(agentId)
  const asked = useStore((s) => s.versionFocus === v.number)
  const calls = useStore((s) => s.calls[agentId]?.filter((c) => c.version_number === v.number && isReal(c)).length ?? 0)
  const [open, setOpen] = useState(false)
  const [wording, setWording] = useState(false)
  const [busy, setBusy] = useState(false)
  const row = useRef<HTMLDivElement>(null)
  const s = useStore.getState()
  useEffect(() => {
    if (!asked) return
    setOpen(true)
    useStore.setState({ versionFocus: null })
    requestAnimationFrame(() => requestAnimationFrame(() => row.current?.scrollIntoView({ block: 'nearest' })))
  }, [asked])
  const restore = async () => {
    setBusy(true)
    await s.restoreVersion(agentId, v.number)
    setBusy(false)
  }
  const reword = (text: string | null) => {
    setWording(false)
    if (text) void s.rewordVersion(agentId, v.number, text)
  }
  const rows = (v.edits?.agent.length ?? 0) + (v.edits?.guidelines.length ?? 0)
  return (
    <Row
      n={`v${v.number}`}
      title={wording ? <NameField className="mv-reword" label={`Message of v${v.number}`} name={v.message} max={200} onDone={reword} /> : v.message}
      meta={`${v.author === 'copilot' ? 'Copilot' : 'You'}, ${agoInWords(Date.parse(v.created_at))}`}
      open={open}
      onToggle={() => setOpen(!open)}
      end={
        <>
          {latest && !(open && dirty) && <span className="mv-now">Current</span>}
          {(!latest || (open && dirty)) && (
            <button className="btn2 sm mv-restore" disabled={locked || busy} title={locked ? 'Editing is locked while the call runs' : `Makes a new version that is the same as v${v.number}`} onClick={() => void restore()}>Restore</button>
          )}
        </>
      }
    >
      <div ref={row} className="mv-edits">
        {rows > 0 && <EditRows edits={v.edits!} />}
        {v.edits && !rows && <p className="mv-none">Nothing in the agent or its guidelines changed.</p>}
      </div>
      <div className="mv-foot">
        {v.changes.map((r) => <Change key={r.proposal_id} agentId={agentId} r={r} titled={v.changes.length > 1} />)}
        {calls > 0 && <button className="cp-link" onClick={() => openCallGroup(agentId, { kind: 'version', n: v.number })}>See the {plural(calls, 'call')}</button>}
        {!wording && <button className="cp-link" onClick={() => setWording(true)}>Reword the message</button>}
      </div>
    </Row>
  )
}

/** How many versions a long list starts with. */
const FIRST = 10

/** Its versions, newest first, loaded again when there is a new one. */
function useVersions(agentId: string) {
  const versions = useStore((s) => s.versions[agentId])
  const latest = useStore((s) => s.agents[agentId]?.latest?.n)
  useEffect(() => void useStore.getState().loadVersions(agentId), [agentId, latest])
  return { latest, versions: versions && [...versions].sort((a, b) => b.number - a.number) }
}

const Loading = ({ rows }: { rows: number }) => (
  <>
    <span className="sr-only" role="status">Loading versions</span>
    <ul className="mvs mvs-wait" aria-hidden>{Array.from({ length: rows }, (_, i) => <li key={i} className="mv"><div className="mv-row"><i /><i /></div></li>)}</ul>
  </>
)

/** The Versions tab: the draft, then every version with what it changed and a way back to it. */
export function VersionsPanel({ agentId }: { agentId: string }) {
  const { versions, latest } = useVersions(agentId)
  const { dirty, n } = useNextRun(agentId)
  const empty = useStore((s) => !s.agents[agentId]?.draft.nodes.length)
  const [all, setAll] = useState(false)
  const asked = useStore((s) => s.versionFocus)
  const hidden = !!asked && !!versions && !versions.slice(0, FIRST).some((v) => v.number === asked)
  if (hidden && !all) setAll(true)
  if (!versions) return <Loading rows={Math.min(latest ?? 1, FIRST)} />
  // One more row takes no more room than the button would.
  const shown = all || versions.length <= FIRST + 1 ? versions : versions.slice(0, FIRST)
  if (!versions.length && empty) return <p className="muted small mv-none">No versions yet. Saving makes the first one.</p>
  return (
    <>
      <ul className="mvs">
        {dirty && <DraftRow agentId={agentId} n={n} />}
        {shown.map((v) => <VersionRow key={v.number} agentId={agentId} v={v} latest={v.number === latest} dirty={dirty} />)}
      </ul>
      {shown.length < versions.length && <button className="link mvs-more" onClick={() => setAll(true)}>Show {versions.length - shown.length} more</button>}
    </>
  )
}

/** The same list behind the version in the top bar: a row leads to it on the tab. */
export function VersionsMenu({ agentId, onLeave }: { agentId: string; onLeave: () => void }) {
  const { versions, latest } = useVersions(agentId)
  if (!versions) return <Loading rows={Math.min(latest ?? 1, 4)} />
  if (!versions.length) return <p className="muted small mv-none">No versions yet. Saving makes the first one.</p>
  return (
    <ul className="mvs small">
      {versions.map((v) => (
        <li key={v.number}>
          <button className="mv-pick" onClick={() => (openVersion(v.number), onLeave())}>
            <span className="mv-n">v{v.number}</span>
            <span className="mv-main">
              <span className="mv-msg">{v.message}</span>
              <span className="mv-meta">{v.author === 'copilot' ? 'Copilot' : 'You'}, {agoInWords(Date.parse(v.created_at))}</span>
            </span>
            {v.number === latest && <span className="mv-now">Current</span>}
          </button>
        </li>
      ))}
    </ul>
  )
}
