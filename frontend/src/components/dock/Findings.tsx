import { useEffect, useRef, useState, type MouseEvent } from 'react'
import { PreviewCard } from '@base-ui/react/preview-card'
import type { Finding, FindingsPage } from '../../copilot/types'
import { sectionsOf, shownCount, statusLine, stepsOf, type SectionId } from '../../findings'
import { ago, plainNames, plural } from '../../logic'
import { openCallGroup, openChange, openGuideline, openGuidelines } from '../../nav'
import { useStore } from '../../store'
import { IconBtn } from '../../ui/IconBtn'
import { ChevronRightIcon, MoreIcon, RadarIcon, RefreshIcon } from '../../ui/Icons'
import { Menu, MenuItem } from '../../ui/Menu'

/** The round mark of where a finding stands. */
function Mark({ f, section }: { f: Finding; section: SectionId }) {
  if (section === 'investigating') return <span className="fd-mark"><span className="fd-spin" /></span>
  const tone = f.came_back ? 'back' : f.closed_by === 'not_found' ? 'gone' : section
  return (
    <span className={`fd-mark ${tone}`}>
      <svg viewBox="0 0 18 18" aria-hidden>
        <circle className="ring" cx="9" cy="9" r="7.5" />
        {section === 'review' && <circle className="core" cx="9" cy="9" r="3.5" />}
        {section === 'watching' && <path d="M9 5v4l2.5 1.5" />}
        {section === 'resolved' && <path d={f.closed_by === 'not_found' ? 'M6 9h6' : 'm5.7 9.2 2.2 2.2 4.4-4.6'} />}
        {section === 'dismissed' && <path d="m6.5 6.5 5 5m0-5-5 5" />}
      </svg>
    </span>
  )
}

/** The mark, which turns into a tick box under the pointer or the focus: ticked, a finding is done. */
function Tick({ agentId, f, section }: { agentId: string; f: Finding; section: SectionId }) {
  const done = f.closed_by === 'person' && section === 'resolved'
  // What the calls or the last run closed has no word to take back.
  if (section === 'dismissed' || (section === 'resolved' && !done)) return <Mark f={f} section={section} />
  const tick = async (e: MouseEvent<HTMLButtonElement>) => {
    const next = e.detail === 0 ? nextRow(e.currentTarget) : null // pressed with the keyboard
    await say(agentId, f, done ? 'open' : 'resolved')
    next?.querySelector<HTMLElement>('button')?.focus()
  }
  return (
    <button className="fd-tick" role="checkbox" aria-checked={done} aria-label={`Done: ${plainNames(f.title)}`} title={done ? 'Not done' : 'Mark as done'} onClick={(e) => void tick(e)}>
      <Mark f={f} section={section} />
      <span className={`fd-box ${done ? 'on' : ''}`}><svg viewBox="0 0 18 18" aria-hidden><path d="m5.2 9.3 2.5 2.5 5.1-5.3" /></svg></span>
    </button>
  )
}

const nextRow = (el: Element) => {
  const row = el.closest('li')
  return row?.nextElementSibling ?? row?.previousElementSibling ?? null
}

/** A person's word on a finding, with a way back. */
async function say(agentId: string, f: Finding, status: 'open' | 'resolved' | 'dismissed') {
  const s = useStore.getState()
  if (!(await s.setFinding(agentId, f.id, status))) return
  // Taken back: nothing is left to undo.
  if (status === 'open') return useStore.setState({ toast: null, toastUndo: null, toastLink: null })
  s.flashToast(status === 'resolved' ? 'Marked as done' : 'Dismissed', undefined, { label: 'Undo', go: () => void s.setFinding(agentId, f.id, 'open') })
}

/** What went wrong, against which guideline, and how far it has come once somebody had it looked into. */
function Story({ f, page, onCalls, onGuideline }: { f: Finding; page: FindingsPage; onCalls: () => void; onGuideline: () => void }) {
  const [found, ...rest] = stepsOf(f, page)
  return (
    <>
      <dl className="fd-story">
        {f.guideline && <><dt>Your guideline</dt><dd>{f.guideline}</dd></>}
        {f.check && <><dt>What should happen</dt><dd>{plainNames(f.check)}</dd></>}
        <dt>Where it went wrong</dt><dd>{found.text}{found.more && `. ${found.more}`}</dd>
      </dl>
      {rest.length > 0 && (
        <ol className="fd-steps">
          {rest.map((step, i) => (
            <li key={i} className={step.state}>
              <span>{step.text}</span>
              {step.more && <span className="muted">{plainNames(step.more)}</span>}
            </li>
          ))}
        </ol>
      )}
      <div className="row" style={{ gap: 16 }}>
        <button className="cp-link" onClick={onCalls}>See the {plural(shownCount(f, page.newest_version), 'call')}</button>
        {f.guideline && f.guideline_id && <button className="cp-link" onClick={onGuideline}>Open the guideline</button>}
      </div>
    </>
  )
}

/** A row says one thing under its title: how far its fix is, else the guideline, and that it is new. */
function oneLine(f: Finding, text: string) {
  const [first, more] = text.split(' · ')
  if (first.startsWith('New on') && f.guideline) return <><span className="fd-new">{first}</span> {f.guideline}</>
  if (f.group === 'ready_to_review') return f.fix ? first : (f.guideline ?? '')
  return more && f.guideline ? f.guideline : first
}

function Row({ agentId, f, page, section }: { agentId: string; f: Finding; page: FindingsPage; section: SectionId }) {
  const [card, setCard] = useState(false)
  const [menu, setMenu] = useState(false)
  const more = useRef<HTMLButtonElement>(null)
  const s = useStore.getState()
  const count = shownCount(f, page.newest_version)
  const { alarm, text } = statusLine(f, page)
  const openCalls = (all = false) => {
    setCard(false)
    openCallGroup(agentId, { kind: 'finding', id: f.id, ...(all && { all }) })
  }
  const openGuide = () => {
    setCard(false)
    openGuideline(f.guideline_id!)
  }
  const openChat = () => {
    s.setCopilotOpen(true)
    s.openChat(agentId, f.chat_id)
  }
  const row = useRef<HTMLLIElement>(null)
  const asked = useStore((s) => !!s.findingFocus && (s.findingFocus === f.id || s.findingFocus === f.guideline_id))
  useEffect(() => {
    if (!asked) return
    row.current?.closest('details')?.setAttribute('open', '')
    // Once its tab is on screen, and every other finding of that guideline has opened its group too.
    requestAnimationFrame(() => requestAnimationFrame(() => {
      row.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
      useStore.setState({ findingFocus: null })
    }))
  }, [asked])
  const suggested = section === 'suggested' || section === 'older'
  const action =
    section === 'review'
      ? { name: 'Review', go: () => (f.fix && f.chat_id ? void openChange(agentId, f.chat_id, f.fix.id) : openChat()) }
      : section === 'dismissed'
        ? { name: 'Put back', go: () => void say(agentId, f, 'open') }
        : suggested && (!f.chat_id || f.came_back)
          ? { name: 'Investigate', go: () => void s.investigate(agentId, f) }
          : f.chat_id
            ? { name: 'Open the chat', go: openChat }
            : null
  const always = section === 'review'
  // The whole row does what its title does. Its buttons, and the menu and card that open from it, have their own clicks.
  const onRow = (e: MouseEvent<HTMLLIElement>) => {
    const at = e.target as Element
    if (e.currentTarget.contains(at) && !at.closest('button') && !closing.current && getSelection()?.isCollapsed !== false) openCalls()
  }
  // A press beside an open menu closes that menu, and does nothing else.
  const closing = useRef(false)
  return (
    <li ref={row} className={`fd ${menu ? 'menu-open' : ''}`} data-section={section} onPointerDownCapture={() => (closing.current = !!document.querySelector('[role="menu"]'))} onClick={onRow}>
      <Tick agentId={agentId} f={f} section={section} />
      <div className="fd-main">
        <PreviewCard.Root open={card} onOpenChange={setCard}>
          <PreviewCard.Trigger delay={450} closeDelay={120} render={<button className="fd-title" onClick={() => openCalls()} />}>{plainNames(f.title)}</PreviewCard.Trigger>
          <PreviewCard.Portal>
            <PreviewCard.Positioner className="layer-popover" side="bottom" align="start" sideOffset={26} collisionPadding={12}>
              <PreviewCard.Popup className="popover fd-card"><Story f={f} page={page} onCalls={() => openCalls()} onGuideline={openGuide} /></PreviewCard.Popup>
            </PreviewCard.Positioner>
          </PreviewCard.Portal>
        </PreviewCard.Root>
        <span className="fd-line">{alarm && <span className="cc-bad">{alarm}</span>}{oneLine(f, text)}</span>
      </div>
      <div className="fd-end">
        <span className="fd-count">{plural(count, 'call')}<ChevronRightIcon /></span>
        <div className="fd-acts">
          {action && <button className={`btn2 sm ${always ? 'always' : ''}`} onClick={action.go}>{action.name}</button>}
          <Menu open={menu} onOpenChange={setMenu} anchor={more} trigger={<button ref={more} className={`pib ${always ? 'always' : ''}`} aria-label={`More for ${plainNames(f.title)}`}><MoreIcon /></button>}>
            <span className="fd-touch"><MenuItem onClick={() => setCard(true)}>Details</MenuItem></span>
            <MenuItem onClick={() => openCalls(f.calls.length > count)}>{f.calls.length > count ? `Open all ${f.calls.length} calls` : 'Open the calls'}</MenuItem>
            {section !== 'dismissed' && section !== 'resolved' && <MenuItem onClick={() => void say(agentId, f, 'dismissed')}>Dismiss</MenuItem>}
          </Menu>
        </div>
      </div>
    </li>
  )
}

/** The list while it loads: the shape of what comes. */
const Loading = () => (
  <div className="page fd-page fd-wait">
    <h2 className="ser h2">Findings</h2>
    <span className="sr-only">Loading</span>
    <ul className="fds" aria-hidden>{[0, 1, 2].map((i) => <li key={i} className="fd"><i /><span><i /><i /></span></li>)}</ul>
  </div>
)

/** Guidelines that production calls broke. The calls are checked when asked; nothing is looked into by itself. */
export function FindingsPanel({ agentId }: { agentId: string }) {
  const page = useStore((s) => s.findings[agentId])
  const checking = useStore((s) => s.checking === agentId)
  const guidelines = useStore((s) => (s.agents[agentId]?.draft.guidelines as unknown[] | undefined)?.length ?? 0)
  useEffect(() => void useStore.getState().loadFindings(agentId), [agentId])
  const check = () => void useStore.getState().checkCalls(agentId)
  if (!page) return <Loading />
  // Nothing to check against, or nothing to check: a button that checks would find nothing.
  if (!page.findings.length && !guidelines)
    return (
      <div className="page fd-none">
        <strong>This agent has no guidelines yet</strong>
        <span className="muted">Findings are the calls that broke one.</span>
        <button className="btn sm" onClick={openGuidelines}>Open Guidelines</button>
      </div>
    )
  if (!page.findings.length && page.newest_version === null) return <div className="page fd-none"><strong>No real calls to check yet</strong></div>
  if (!page.last_run)
    return (
      <div className="page fd-none">
        <strong>The calls haven't been checked yet</strong>
        <span className="muted">Each one is checked against this agent's guidelines, for free.</span>
        <button className="btn sm" disabled={checking} onClick={check}>{checking ? 'Checking…' : 'Check the calls'}</button>
      </div>
    )
  if (!page.last_run)
    return (
      <div className="page fd-none">
        <RadarIcon />
        <strong>Did any call break a guideline?</strong>
        <span className="muted">Code goes through this agent's production calls and checks each one against its guidelines. It takes a second and costs nothing.</span>
        <button className="btn sm" disabled={checking} onClick={check}>{checking ? 'Checking…' : 'Check the calls'}</button>
      </div>
    )
  const { calls } = page.last_run
  return (
    <div className="page fd-page">
      <div className="fd-head">
        <h2 className="ser h2">Findings</h2>
        <span className="muted small" title={plural(calls, 'call')}>{checking ? 'Checking…' : `Checked ${ago(Date.parse(page.last_run.at))}`}</span>
        <IconBtn label="Check the calls again. It's free" disabled={checking} onClick={check}><RefreshIcon /></IconBtn>
      </div>
      {!page.findings.length && <p className="muted" title="It can't tell whether what was said was right.">No call broke a guideline that code can check.</p>}
      {sectionsOf(page).map(({ id, name, folded, findings }) => {
        // An open group shows how many it has by itself.
        const head = <>{name} {folded && <span className="fd-n">{findings.length}</span>}</>
        const rows = <ul className="fds">{findings.map((f) => <Row key={f.id} agentId={agentId} f={f} page={page} section={id} />)}</ul>
        return folded ? <details key={id}><summary className="fd-sec">{head}<ChevronRightIcon /></summary>{rows}</details> : <section key={id}><h3 className="fd-sec">{head}</h3>{rows}</section>
      })}
    </div>
  )
}
