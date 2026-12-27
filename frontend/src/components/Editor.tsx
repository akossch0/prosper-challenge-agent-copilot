import { useEffect, useRef, useState } from 'react'
import { saveNow } from '../commands'
import { graphChecks, otherProblems, type GraphCheck } from '../graphChecks'
import { humanize, plural, toProblems, type Problem } from '../logic'
import { nameNow } from '../news'
import { openAgents, openEditor, openSettings, openStep, openTest, stepThroughEdits } from '../nav'
import { isOpenProposal, useLock, useNextRun, useStore } from '../store'
import { CanvasIcon, ChatOnlyIcon, CheckIcon, ChevronDownIcon, ChevronLeftIcon, ChevronRightIcon, FlaskIcon, RedoIcon, SplitIcon, UndoIcon, WarnIcon } from '../ui/Icons'
import { NameField } from '../ui/NameField'
import { Popover } from '../ui/Popover'
import { useEditorKeys } from '../useEditorKeys'
import { Brand } from './Brand'
import { ThemeButton } from './ThemeButton'
import { CopilotButton } from './copilot/CopilotButton'
import { CopilotPanel } from './copilot/CopilotPanel'
import { SideNav } from './copilot/SideNav'
import { Dock } from './dock/Dock'
import { VersionsMenu } from './VersionsPanel'

/** The version the draft builds on; opens the version list. */
function VersionPill({ agentId }: { agentId: string }) {
  const rec = useStore((s) => s.agents[agentId])
  const { dirty } = useNextRun(agentId)
  if (!rec) return null
  return (
    <Popover
      label="Versions"
      className="popover versions"
      offset={{ fromTop: 36 }}
      trigger={
        <button
          className="ver-menu"
          title={rec.saving === 'error' ? 'The draft could not be saved. The next edit retries.' : dirty ? 'The draft is kept. Save makes it the next version.' : 'Saved'}
        >
          {!rec.latest ? 'no version' : `v${rec.latest.n}`}
          <ChevronDownIcon />
        </button>
      }
    >
      {(close) => <VersionsMenu agentId={agentId} onLeave={close} />}
    </Popover>
  )
}

/** Problems the check's own line says all of: only the step is named. */
const PLAIN = ['unreachable_step', 'dead_end', 'no_way_to_end']
const inWords = (p: Problem) => p.text.replace(/'(\w*[A-Za-z]\w*)'/g, (_, k: string) => humanize(k))

/** The checks of the graph, with the steps to fix under a failed one. Any other problem comes after them. */
function CheckList({ agentId, probs, close }: { agentId: string; probs: Problem[]; close: () => void }) {
  const other = otherProblems(probs)
  const row = (p: Problem, i: number) => (
    <button
      key={i}
      className="prob-row"
      onClick={() => {
        openEditor(agentId)
        if (p.step) openStep(agentId, p.step)
        else openSettings(agentId)
        close()
      }}
    >
      <span className="prob-place">
        <span>{p.step ? humanize(p.step) : 'Agent settings'}</span>
        {!(p.code && PLAIN.includes(p.code)) && <span className="muted">{inWords(p)}</span>}
      </span>
      <ChevronRightIcon />
    </button>
  )
  return (
    <ul className="gcs">
      {graphChecks(probs).map((c) => (
        <li key={c.says} className={`gc ${c.state}`}>
          <Mark state={c.state} />
          <span>{c.says}</span>
          {c.problems.map(row)}
        </li>
      ))}
      {other.length > 0 && (
        <li className="gc failed">
          <Mark state="failed" />
          <span>Other problems</span>
          {other.map(row)}
        </li>
      )}
    </ul>
  )
}

const STATE_SAID = { passed: 'Passed: ', failed: 'Failed: ', unchecked: 'Not checked: ' }
const Mark = ({ state }: { state: GraphCheck['state'] }) => (
  <span className={`gc-mark ${state}`}>
    <span className="sr-only">{STATE_SAID[state]}</span>
    {state === 'passed' ? <CheckIcon /> : state === 'failed' ? <WarnIcon size={16} /> : null}
  </span>
)

/** How the graph does on its checks: a tick, or the number of problems. All of them on hover or a click. */
function ChecksPill({ agentId }: { agentId: string }) {
  const known = useStore((s) => s.agents[agentId]?.problems)
  const probs = toProblems(known)
  // Empty only because its first draft is being made, or waits to be applied: no problem of anybody's.
  const drafting = useStore((s) => {
    const c = s.copilot[agentId]
    return !s.agents[agentId]?.draft.nodes.length && (Object.values(c?.proposals ?? {}).some(isOpenProposal) || Object.values(c?.chats ?? {}).some((x) => x.run?.status === 'running'))
  })
  if (!known || drafting) return null
  return (
    <Popover
      label="Graph checks"
      className="popover checks"
      offset={{ fromTop: 36 }}
      hover
      trigger={
        probs.length ? (
          <button className="pill pill-warn"><WarnIcon />{plural(probs.length, 'problem')}</button>
        ) : (
          <button className="checks-ok" aria-label="All graph checks pass"><CheckIcon /></button>
        )
      }
    >
      {(close) => <CheckList agentId={agentId} probs={probs} close={close} />}
    </Popover>
  )
}

/** Its name. A double-click changes it in place: an edit like any other, so Undo takes it back. */
function AgentName({ agentId, name }: { agentId: string; name: string }) {
  const locked = !!useLock(agentId)
  const [editing, setEditing] = useState(false)
  if (!editing || locked)
    return <span className="agent-name" title={locked ? undefined : 'Double-click to rename'} onDoubleClick={() => setEditing(!locked)}>{name}</span>
  return (
    <NameField
      className="agent-rename"
      name={name}
      onDone={(next) => {
        if (next) useStore.getState().update(agentId, (d) => (d.name = next))
        setEditing(false)
      }}
    />
  )
}

function TopBar({ agentId }: { agentId: string }) {
  const rec = useStore((s) => s.agents[agentId])
  const calling = useLock(agentId) === 'call'
  const { dirty, n } = useNextRun(agentId)
  // The Versions tab has Save itself, on the draft's row. An agent without steps has no such row.
  const versions = useStore((s) => !s.dockHidden && s.shownTabs.includes('versions') && !!s.agents[agentId]?.draft.nodes.length)
  const copilot = useStore((s) => s.copilotOpen)
  const working = useStore((s) => Object.values(s.copilot[agentId]?.chats ?? {}).some((c) => c.run?.status === 'running'))
  const summary = useStore((s) => s.list?.find((a) => a.id === agentId))
  const { setCopilotOpen } = useStore.getState()
  if (!rec) return null
  const doc = rec.draft
  return (
    <header className="topbar">
      <CopilotButton on={copilot} working={working} title={copilot ? 'Close the copilot' : 'Open the copilot'} onClick={() => setCopilotOpen(!copilot)} />
      <span className="brand-sep" aria-hidden />
      <Brand />
      <span className="brand-sep" aria-hidden />
      <button className="back-btn" aria-label="Back to agents" title="Back to agents" onClick={openAgents}>
        <ChevronLeftIcon />
      </button>
      <AgentName key={agentId} agentId={agentId} name={nameNow(doc.name, summary)} />
      <VersionPill agentId={agentId} />
      <ChecksPill agentId={agentId} />
      <div className="grow" />
      {/* Left of the buttons, so none of them moves when it comes. */}
      {rec.saving === 'error' && <span className="not-saved small" title="The draft could not be saved. The next edit retries.">Not saved</span>}
      <button className="hist-btn" aria-label="Undo" title="Undo ⌘Z" disabled={calling || !rec.past.length} onClick={() => stepThroughEdits(agentId, 'undo')}>
        <UndoIcon />
      </button>
      <button className="hist-btn" aria-label="Redo" title="Redo ⇧⌘Z" disabled={calling || !rec.future.length} onClick={() => stepThroughEdits(agentId, 'redo')}>
        <RedoIcon />
      </button>
      <button className="btn2 sm with-icon" title="Test calls and callers" onClick={() => openTest(agentId)}>
        {calling ? <span className="live-dot" title="A call is running" /> : <FlaskIcon />}
        Test
      </button>
      {dirty && versions ? (
        <span className="muted small saved-word save-slot">Unsaved edits</span>
      ) : dirty ? (
        <button className="btn2 sm save-slot" title="Save (⌘S)" onClick={() => void saveNow(agentId)}>
          Save v{n}
        </button>
      ) : (
        <span className="muted small saved-word save-slot">{rec.saving === 'error' ? '' : 'Saved'}</span>
      )}
      <LayoutSwitch />
      <ThemeButton />
    </header>
  )
}

/** A width that is dragged, and kept between visits. */
function useWidth(key: string, first: number, min: number, max: number) {
  const clamp = (w: number) => Math.round(Math.max(min, Math.min(max, w)))
  const [width, setWidth] = useState(() => clamp(Number(localStorage.getItem(key)) || first))
  useEffect(() => localStorage.setItem(key, String(width)), [key, width])
  return { width, min, max, set: (w: number) => setWidth(clamp(w)) }
}

/** Dragged, or moved with the arrow keys, it sets the width of what is left of it. */
const Divider = ({ label, of }: { label: string; of: ReturnType<typeof useWidth> }) => (
  <div
    className="cp-divider"
    role="separator"
    aria-orientation="vertical"
    aria-label={label}
    aria-valuenow={of.width}
    aria-valuemin={of.min}
    aria-valuemax={of.max}
    tabIndex={0}
    onKeyDown={(e) => (e.key === 'ArrowLeft' || e.key === 'ArrowRight') && of.set(of.width + (e.key === 'ArrowLeft' ? -20 : 20))}
    onPointerDown={(e) => {
      e.preventDefault()
      e.currentTarget.setPointerCapture(e.pointerId)
    }}
    onPointerMove={(e) => e.currentTarget.hasPointerCapture(e.pointerId) && of.set(e.clientX - e.currentTarget.previousElementSibling!.getBoundingClientRect().left)}
  />
)

const NAV_KEY = 'prosper.copilot.nav'

/** The left side: the side panel and the chat, each with a divider to drag. `wide`: the tabs are hidden, the chat has it all. */
function CopilotSide({ agentId, hidden, wide }: { agentId: string; hidden: boolean; wide: boolean }) {
  const chat = useWidth('prosper.copilot.width', 400, 340, 640)
  const list = useWidth('prosper.copilot.nav.width', 211, 160, 320)
  // On a small window the graph needs the room more than the list of chats does.
  const navFits = () => (localStorage.getItem(NAV_KEY) ?? (window.innerWidth >= 1700 ? '1' : '0')) === '1'
  const [nav, setNav] = useState(navFits)
  useEffect(() => {
    const on = () => setNav(navFits())
    window.addEventListener('resize', on)
    return () => window.removeEventListener('resize', on)
  }, [])
  // The side panel and the tab menu say how many there are, also while the tab is closed.
  useEffect(() => void useStore.getState().loadFindings(agentId), [agentId])
  const showNav = (on: boolean) => {
    setNav(on)
    localStorage.setItem(NAV_KEY, on ? '1' : '0')
  }
  return (
    // Hidden, it stays: what was typed is still there, and the copilot goes on.
    <div className={`cp-left ${wide ? 'wide' : ''}`} style={hidden ? { display: 'none' } : undefined}>
      {nav && <SideNav agentId={agentId} width={list.width} onClose={() => showNav(false)} />}
      {nav && <Divider label="Resize the side panel" of={list} />}
      <div className="cp-side" style={wide ? undefined : { width: chat.width }}>
        <CopilotPanel key={agentId} agentId={agentId} onNav={nav ? undefined : () => showNav(true)} onClose={() => useStore.getState().setCopilotOpen(false)} />
      </div>
      {!wide && <Divider label="Resize the copilot" of={chat} />}
    </div>
  )
}

/** Chat only, split, or tabs only. */
function LayoutSwitch() {
  const copilot = useStore((s) => s.copilotOpen)
  const hidden = useStore((s) => s.dockHidden)
  const { setCopilotOpen, setDockHidden } = useStore.getState()
  const now = !copilot ? 'tabs' : hidden ? 'chat' : 'split'
  const set = (to: typeof now) => {
    setCopilotOpen(to !== 'tabs')
    setDockHidden(to === 'chat')
  }
  const all = [['chat', 'Chat only', <ChatOnlyIcon key="c" />], ['split', 'Chat and tabs', <SplitIcon key="s" />], ['tabs', 'Tabs only', <CanvasIcon key="t" />]] as const
  return (
    <div className="seg layout-seg" role="radiogroup" aria-label="Layout">
      {all.map(([id, name, icon]) => (
        <button key={id} role="radio" aria-checked={now === id} aria-label={name} title={name} className={now === id ? 'on' : ''} onClick={() => set(id)}>{icon}</button>
      ))}
    </div>
  )
}

/** An agent on its way: the app bar is there already, so nothing jumps when the rest comes. One that didn't load says so. */
function NotYet({ agentId, error }: { agentId: string; error?: string }) {
  const copilot = useStore((s) => s.copilotOpen)
  const { setCopilotOpen, loadAgent } = useStore.getState()
  return (
    <div className="editor">
      <header className="topbar">
        {!error && <CopilotButton on={copilot} title={copilot ? 'Close the copilot' : 'Open the copilot'} onClick={() => setCopilotOpen(!copilot)} />}
        {!error && <span className="brand-sep" aria-hidden />}
        <Brand />
        <span className="brand-sep" aria-hidden />
        <button className="back-btn" aria-label="Back to agents" title="Back to agents" onClick={openAgents}>
          <ChevronLeftIcon />
        </button>
        <div className="grow" />
        <ThemeButton />
      </header>
      <main className="calls-empty">
        {error ? (
          <>
            <h2 className="ser h2">This agent didn't load</h2>
            <p className="muted">{error}</p>
            <button className="btn2" onClick={() => void loadAgent(agentId)}>Retry</button>
          </>
        ) : (
          <p className="muted slow-note">Loading the agent…</p>
        )}
      </main>
    </div>
  )
}

export function Editor({ agentId }: { agentId: string }) {
  const doc = useStore((s) => !!s.agents[agentId]?.draft)
  const loadError = useStore((s) => s.loadError[agentId])
  const copilot = useStore((s) => s.copilotOpen)
  const chatOnly = useStore((s) => s.dockHidden)
  // The copilot starts when it is first opened, and stays from then on.
  const [started, setStarted] = useState(copilot)
  if (copilot && !started) setStarted(true)

  const root = useRef<HTMLDivElement>(null)
  useEditorKeys(agentId, root)

  if (!doc) return <NotYet agentId={agentId} error={loadError} />
  return (
    <div className="editor" ref={root}>
      <TopBar agentId={agentId} />
      <div className="ed-body">
        {started && <CopilotSide agentId={agentId} hidden={!copilot} wide={chatOnly} />}
        {/* Under a chat that has the whole width, the tabs keep their size and state. */}
        <div className={`dock-wrap ${chatOnly ? 'covered' : ''}`} inert={chatOnly}>
          <Dock key={agentId} agentId={agentId} />
        </div>
      </div>
    </div>
  )
}
