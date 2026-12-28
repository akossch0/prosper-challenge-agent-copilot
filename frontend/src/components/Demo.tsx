import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { savedKey } from '../dock'
import { openChatOf, openEditor, openFindings, openGuidelines, openStart, openTest } from '../nav'
import { SAMPLE_ASK, sampleNotes } from '../notes'
import { useStore } from '../store'
import { forgetSteps } from '../store/agents'
import { Dialog } from '../ui/Dialog'
import { ArrowRightIcon, CheckIcon, CopyIcon, FlaskIcon } from '../ui/Icons'
import { Popover } from '../ui/Popover'

/**
 * The demo menu: a flask button that shows when the pointer is in the bottom right corner opens a small panel with the
 * parts of the demo in their order. The first makes an agent, the next three are about that agent, the last is about
 * Clinic Scheduler and its calls.
 */
/** The agent of the last part (backend/app/demo.py). */
const AGENT = 'clinic_scheduler'
const SEEDED = [AGENT, 'claim_status_caller', 'appointment_reminder']
const COPIES = ['Notes', 'Email', 'Prompt']

function DemoLink({ label, hint, off, onClick }: { label: string; hint: string; off?: boolean; onClick: () => void }) {
  return (
    <button className="demo-go" disabled={off} title={off ? 'Create an agent first' : undefined} onClick={onClick}>
      <span className="col" style={{ gap: 2, minWidth: 0 }}>
        <span className="strong">{label}</span>
        <span className="muted small">{hint}</span>
      </span>
      <ArrowRightIcon size={16} />
    </button>
  )
}

function Demos({ close }: { close: () => void }) {
  const [texts, setTexts] = useState<string[]>([])
  const [copied, setCopied] = useState<number | null>(null)
  // The agent made in the first part: the one on screen, else the one changed last.
  const made = useStore((s) => {
    const own = (id: string) => !SEEDED.includes(id)
    return s.route.page === 'editor' && own(s.route.id) ? s.route.id : s.list?.find((a) => own(a.id))?.id
  })
  const { setDialog, flashToast, loadList } = useStore.getState()
  useEffect(() => void loadList(), [loadList])
  // Read ahead: a browser only lets a click copy what is there at once.
  useEffect(() => void sampleNotes().then((notes) => setTexts([...notes.map((n) => n.text), SAMPLE_ASK])), [])
  const to = (go: () => void) => () => {
    close()
    go()
  }
  const copy = (i: number) =>
    navigator.clipboard.writeText(texts[i]).then(
      () => setCopied(i),
      () => flashToast("Couldn't copy. The browser refused."),
    )
  const finished = () =>
    api.finishedBuild().then(
      ({ agent_id, chat_id }) => {
        void loadList()
        openChatOf(agent_id, chat_id)
      },
      (e: Error) => flashToast(`Couldn't open it. ${e.message}`),
    )
  const fixed = async () => {
    try {
      await useStore.getState().flushDraft(AGENT)
      if ((await api.demoInUse()).in_use) setDialog({ kind: 'startOver', withFix: true })
      else await startOver(true)
    } catch (e) {
      flashToast(`Couldn't open it. ${(e as Error).message}`)
    }
  }
  return (
    <>
      <div className="col">
        <DemoLink label="1. Create with the copilot" hint="From meeting notes and an email." onClick={to(() => openStart())} />
        <div className="demo-more">
          {COPIES.map((label, i) => (
            <button key={label} className="nt-chip" disabled={!texts[i]} title={`Copy: ${label}`} onClick={() => void copy(i)}>{copied === i ? <CheckIcon /> : <CopyIcon />}{label}</button>
          ))}
          <button className="link" title="The same notes, built earlier, with the change waiting to be applied" onClick={to(finished)}>Open a finished build</button>
        </div>
      </div>
      <DemoLink label="2. Guidelines, checks, findings" hint="What the clinic wants, and how it is checked." off={!made} onClick={to(() => { openEditor(made!); openGuidelines() })} />
      <DemoLink label="3. Test it with a call" hint="Talk to the new agent, or type." off={!made} onClick={to(() => { openEditor(made!); openTest(made!) })} />
      <DemoLink label="4. Edit by hand" hint="The new agent's steps and arrows." off={!made} onClick={to(() => openEditor(made!))} />
      <div className="col">
        <DemoLink label="5. Improve with the copilot" hint="Clinic Scheduler and what its calls show." onClick={to(() => { openEditor(AGENT); openFindings() })} />
        <div className="demo-more">
          <button className="link" onClick={to(() => setDialog({ kind: 'startOver' }))}>Start over</button>
          <button className="link" title="Its worst problem, fixed earlier, with the change waiting to be applied" onClick={to(() => void fixed())}>Open a finished build</button>
        </div>
      </div>
    </>
  )
}

/** Clinic Scheduler as it starts, or with the finished fix on it. Throws when it was refused. */
async function startOver(withFix: boolean) {
  await useStore.getState().flushDraft(AGENT)
  const chat = withFix ? (await api.finishedFix()).chat_id : (await api.startOver(), null)
  // What this browser kept of the agent goes too (its chats are in the list), and the page loads anew. Without the
  // agent in the store, leaving the page writes none of it back.
  useStore.getState().openChat(AGENT, chat)
  if (chat) useStore.getState().setCopilotOpen(true)
  const { [AGENT]: _, ...agents } = useStore.getState().agents
  useStore.setState({ agents })
  forgetSteps(AGENT)
  localStorage.removeItem(savedKey(AGENT))
  location.hash = `#/agents/${AGENT}`
  location.reload()
}

export function StartOverDialog({ withFix = false }: { withFix?: boolean }) {
  const { setDialog, flashToast } = useStore.getState()
  const [busy, setBusy] = useState(false)
  const start = async () => {
    setBusy(true)
    try {
      await startOver(withFix)
    } catch (e) {
      setDialog(null)
      flashToast(`Not started over. ${(e as Error).message}`)
    }
  }
  return (
    <Dialog label="Start over" onClose={() => setDialog(null)}>
      <h2 className="ser modal-title">Start Clinic Scheduler over?</h2>
      <p className="muted" style={{ margin: 0 }}>
        It goes back to version 3 with its original calls{withFix && ', and the finished build opens on that'}. Your edits, later versions and test calls are deleted, and its findings are reset. Its chats stay.
      </p>
      <div className="row end" style={{ gap: 8 }}>
        <button className="btn2" onClick={() => setDialog(null)}>Cancel</button>
        <button className="btn" disabled={busy} onClick={() => void start()}>{withFix ? 'Start over and open it' : 'Start over'}</button>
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
