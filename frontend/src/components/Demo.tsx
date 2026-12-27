import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { savedKey } from '../dock'
import { openChatOf, openEditor, openFindings, openStart } from '../nav'
import { demoNotes, type NewNote } from '../notes'
import { useStore } from '../store'
import { forgetSteps } from '../store/agents'
import { Dialog } from '../ui/Dialog'
import { ArrowRightIcon, CheckIcon, CopyIcon, FlaskIcon } from '../ui/Icons'
import { Popover } from '../ui/Popover'

/**
 * The demo menu: a flask button that shows when the pointer is in the bottom right corner opens a small panel with the
 * three demos, each at its start.
 */
/** The agent of the third demo (backend/app/demo.py). */
const AGENT = 'clinic_scheduler'
const NOTES = ['Transcript', 'Email', 'Chat']

function DemoLink({ label, hint, onClick }: { label: string; hint: string; onClick: () => void }) {
  return (
    <button className="demo-go" onClick={onClick}>
      <span className="col" style={{ gap: 2, minWidth: 0 }}>
        <span className="strong">{label}</span>
        <span className="muted small">{hint}</span>
      </span>
      <ArrowRightIcon size={16} />
    </button>
  )
}

function Demos({ close }: { close: () => void }) {
  const [notes, setNotes] = useState<NewNote[]>([])
  const [copied, setCopied] = useState<number | null>(null)
  const { setDialog, flashToast } = useStore.getState()
  // Read ahead: a browser only lets a click copy what is there at once.
  useEffect(() => void demoNotes().then(setNotes), [])
  const to = (go: () => void) => () => {
    close()
    go()
  }
  const copy = (i: number) =>
    navigator.clipboard.writeText(notes[i].text).then(
      () => setCopied(i),
      () => flashToast("Couldn't copy. The browser refused."),
    )
  const finished = () =>
    api.finishedBuild().then(
      ({ agent_id, chat_id }) => {
        void useStore.getState().loadList()
        openChatOf(agent_id, chat_id)
      },
      (e: Error) => flashToast(`Couldn't open it. ${e.message}`),
    )
  return (
    <>
      <DemoLink label="1. Build by hand" hint="A new, empty agent." onClick={to(() => setDialog({ kind: 'newAgent', how: 'blank' }))} />
      <div className="col">
        <DemoLink label="2. Create with the copilot" hint="Paste what a clinic sent." onClick={to(() => openStart())} />
        <div className="demo-more">
          {NOTES.map((label, i) => (
            <button key={label} className="nt-chip" disabled={!notes[i]} title={notes[i] && `Copy: ${notes[i].title}`} onClick={() => void copy(i)}>{copied === i ? <CheckIcon /> : <CopyIcon />}{label}</button>
          ))}
          <button className="link" title="The same notes, built earlier, with the change waiting to be applied" onClick={to(finished)}>Open a finished build</button>
        </div>
      </div>
      <div className="col">
        <DemoLink label="3. Improve with the copilot" hint="Clinic Scheduler and what its calls show." onClick={to(() => { openEditor(AGENT); openFindings() })} />
        <div className="demo-more">
          <button className="link" onClick={to(() => setDialog({ kind: 'startOver' }))}>Start over</button>
        </div>
      </div>
    </>
  )
}

export function StartOverDialog() {
  const { setDialog, flushDraft, flashToast } = useStore.getState()
  const [busy, setBusy] = useState(false)
  const start = async () => {
    setBusy(true)
    try {
      await flushDraft(AGENT)
      await api.startOver()
    } catch (e) {
      setDialog(null)
      return flashToast(`Not started over. ${(e as Error).message}`)
    }
    // What this browser kept of the agent goes too (its chats are in the list), and the page loads anew. Without the
    // agent in the store, leaving the page writes none of it back.
    useStore.getState().openChat(AGENT, null)
    const { [AGENT]: _, ...agents } = useStore.getState().agents
    useStore.setState({ agents })
    forgetSteps(AGENT)
    localStorage.removeItem(savedKey(AGENT))
    location.hash = `#/agents/${AGENT}`
    location.reload()
  }
  return (
    <Dialog label="Start over" onClose={() => setDialog(null)}>
      <h2 className="ser modal-title">Start Clinic Scheduler over?</h2>
      <p className="muted" style={{ margin: 0 }}>
        It goes back to version 3 with its original calls. Your edits, later versions and test calls are deleted, and its findings are reset. Its chats stay.
      </p>
      <div className="row end" style={{ gap: 8 }}>
        <button className="btn2" onClick={() => setDialog(null)}>Cancel</button>
        <button className="btn" disabled={busy} onClick={() => void start()}>Start over</button>
      </div>
    </Dialog>
  )
}

export function DemoSwitcher() {
  const button = useRef<HTMLButtonElement>(null)
  return (
    <div className="demo">
      <Popover
        label="Demo views"
        className="demo-panel"
        layer="layer-demo"
        side="top"
        align="end"
        offset={8}
        // Escape would leave the keyboard's focus on it, and with that the button on screen.
        onClose={() => button.current?.blur()}
        trigger={
          <button ref={button} className="demo-btn" aria-label="Demo views" title="Demo views">
            <FlaskIcon />
          </button>
        }
      >
        {(close) => <Demos close={close} />}
      </Popover>
    </div>
  )
}
