import { useEffect, useRef, useState } from 'react'
import { openStarted } from '../nav'
import { useStore, type Direction } from '../store'
import { setDirection, useTyped, useTypedStore } from '../typed'
import { CopilotIcon, PlusIcon } from '../ui/Icons'
import { Menu, MenuItem } from '../ui/Menu'
import { AgentRow, DIRECTIONS } from './Agents'
import { Brand } from './Brand'
import { ThemeButton } from './ThemeButton'
import { Composer } from './copilot/Composer'
import { SampleNotes } from './copilot/StartHere'

/** A list this long is searched; a shorter one is read. */
const SEARCHED = 8

/** The list before it is there: rows of the same size, so nothing moves when it comes. */
function Waiting() {
  return (
    <>
      <span className="sr-only" role="status">Loading agents</span>
      {[0, 1, 2].map((i) => (
        <div key={i} className="a-row a-wait slow-note" aria-hidden>
          <span className="a-thumb" />
          <span className="a-text"><i /><i /></span>
        </div>
      ))}
    </>
  )
}

/** The box that starts a new agent. The first message makes it; leaving before that leaves nothing behind. */
function StartBox() {
  const direction = useTypedStore((s) => s.direction)
  const typed = useTyped(null)
  const box = useRef<HTMLTextAreaElement>(null)
  useEffect(() => {
    useStore.getState().loadCopilotModels()
    box.current?.focus({ preventScroll: true })
  }, [])
  const send = async (text: string, notes: typeof typed.notes) => {
    const id = await useStore.getState().startAgent({ direction, text, notes })
    if (!id) return false
    setDirection('incoming')
    // Whoever left meanwhile stays where they went: the agent is in the list.
    if (useStore.getState().route.page === 'agents') openStarted(id)
    return true
  }
  const choice = (
    <>
      <div className="seg cp-dir" role="radiogroup" aria-label="Calls">
        {(Object.keys(DIRECTIONS) as Direction[]).map((d) => (
          <button key={d} role="radio" aria-checked={direction === d} title={DIRECTIONS[d][1]} className={direction === d ? 'on' : ''} onClick={() => setDirection(d)}>{DIRECTIONS[d][0]}</button>
        ))}
      </div>
      {typed.notes.length === 0 && <SampleNotes quiet onPick={(n, ask) => (typed.setNotes(() => n), !typed.text.trim() && typed.setText(ask), box.current?.focus())} />}
    </>
  )
  return <Composer agentId={null} box={box} started={false} running={false} {...typed} empty onSend={send} choice={choice} />
}

/** The first page: say what the next agent should do, see what needs you, and every agent there is. */
export function StartPage() {
  const list = useStore((s) => s.list)
  const listError = useStore((s) => s.listError)
  const { setDialog, loadList } = useStore.getState()
  const [q, setQ] = useState('')
  const [menu, setMenu] = useState(false)
  const byHand = useRef<HTMLButtonElement>(null)
  const rows = (list ?? []).filter((a) => `${a.name} ${a.drafted_name ?? ''}`.toLowerCase().includes(q.toLowerCase()))
  const working = !!list?.some((a) => a.news?.kind === 'working')
  // While the copilot works somewhere, the page keeps up with it.
  useEffect(() => {
    if (!working) return
    const t = setInterval(() => void loadList(), 3000)
    return () => clearInterval(t)
  }, [working, loadList])
  useEffect(() => {
    const again = () => void loadList()
    window.addEventListener('focus', again)
    return () => window.removeEventListener('focus', again)
  }, [loadList])

  return (
    <main className="start-page">
      <section className="st-hero" aria-label="New agent">
        <div className="st-deco" aria-hidden><CopilotIcon size={660} /></div>
        <header className="st-bar">
          <Brand />
          <div className="grow" />
          <ThemeButton />
        </header>
        <div className="st-in">
          <h1 className="ser st-ask"><span className="st-sign"><CopilotIcon size={78} /></span><span>What should your<br />next agent do?</span></h1>
          <StartBox />
        </div>
      </section>
      <section className="st-in st-agents" aria-label="Agents">
        <div className="row" style={{ gap: 10 }}>
          <h2>Agents</h2>
          <div className="grow" />
          {(!!q || (list?.length ?? 0) >= SEARCHED) && <input className="in sm" style={{ width: 180 }} placeholder="Search" aria-label="Search agents" value={q} onChange={(e) => setQ(e.target.value)} />}
          <Menu open={menu} onOpenChange={setMenu} anchor={byHand} trigger={<button ref={byHand} className="btn2 sm with-icon" title="A new agent without the copilot"><PlusIcon />Create by hand</button>}>
            <MenuItem onClick={() => setDialog({ kind: 'newAgent', how: 'blank' })}>Empty agent</MenuItem>
            {!!list?.length && <MenuItem onClick={() => setDialog({ kind: 'newAgent', how: 'dup' })}>Duplicate an agent</MenuItem>}
            <MenuItem onClick={() => setDialog({ kind: 'newAgent', how: 'json' })}>Import JSON</MenuItem>
          </Menu>
        </div>
        <div className="card a-list">
          {rows.map((a) => <AgentRow key={a.id} id={a.id} />)}
          {!list && !listError && <Waiting />}
          {listError && !list && (
            <div className="row" style={{ padding: 20, gap: 12 }}>
              <span className="muted" title={listError}>Couldn't load the agents.</span>
              <button className="btn2 sm" onClick={() => void loadList()}>Retry</button>
            </div>
          )}
          {list && rows.length === 0 && <div className="muted" style={{ padding: 20 }}>{list.length ? 'No agents match.' : 'No agents yet.'}</div>}
        </div>
      </section>
    </main>
  )
}
