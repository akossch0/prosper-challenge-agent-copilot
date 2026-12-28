import { useEffect, useLayoutEffect, useMemo, useRef } from 'react'
import { blocks, proposes } from '../../copilot/activity'
import { isFake } from '../../copilot/api'
import { cardKey, placeCards } from '../../copilot/place'
import type { Chat, Proposal } from '../../copilot/types'
import { isOpenProposal, isShownWithAnother, useStore } from '../../store'
import { useTyped } from '../../typed'
import { ChevronDownIcon, CopilotIcon, PanelLeftIcon, PlusIcon, TrashIcon, XIcon } from '../../ui/Icons'
import { Popover } from '../../ui/Popover'
import { Activity, Subagents } from './Activity'
import { Composer } from './Composer'
import { ItemView } from './Items'
import { SampleNotes, StartHere } from './StartHere'
import { ProposalCard } from './ProposalCard'

const NONE: never[] = []

/** What a chat is at, or waits for. Null: nothing. */
function waitsFor(c: Chat, proposals: Proposal[], change: string): string | null {
  if (c.run?.status === 'running') return 'Working'
  const mine = proposals.filter((p) => p.chat_id === c.id && isOpenProposal(p))
  if (mine.some((p) => p.state === 'checking')) return 'Checking a change'
  return mine.length ? change : null
}

/** The second line of a chat in a list: only when it is at work or waits for somebody. */
export function ChatState({ chat, proposals }: { chat: Chat; proposals: Proposal[] }) {
  const state = waitsFor(chat, proposals, 'Change to review')
  return state && <span className="muted tiny-text">{state}</span>
}

function ChatList({ agentId, close }: { agentId: string; close: () => void }) {
  const c = useStore((s) => s.copilot[agentId])
  const chats = useMemo(() => Object.values(c?.chats ?? {}).sort((a, b) => b.updated_at.localeCompare(a.updated_at)), [c?.chats])
  const proposals = Object.values(c?.proposals ?? {})
  if (!chats.length) return <div className="muted small" style={{ padding: 10 }}>No chats about this agent yet.</div>
  return chats.map((x) => (
    <div key={x.id} className={`cp-chat ${x.id === c?.openChat ? 'on' : ''}`}>
      <button
        className="cp-chat-open"
        onClick={() => {
          useStore.getState().openChat(agentId, x.id)
          close()
        }}
      >
        <span className="ellipsis">{x.title}</span>
        <ChatState chat={x} proposals={proposals} />
      </button>
      <button className="icon-btn" aria-label={`Delete ${x.title}`} title="Delete chat" onClick={() => void useStore.getState().deleteChat(agentId, x.id)}><TrashIcon /></button>
    </div>
  ))
}

const money = (n: number) => (n < 0.01 ? '<$0.01' : `$${n.toFixed(2)}`)

function Head({ agentId, onClose, onNav }: { agentId: string; onClose?: () => void; onNav?: () => void }) {
  // Not known yet counts as yes: the arrow doesn't come in late.
  const hasChats = useStore((s) => s.copilot[agentId]?.status !== 'ready' || Object.keys(s.copilot[agentId].chats).length > 0)
  const chat = useStore((s) => {
    const c = s.copilot[agentId]
    return c?.openChat ? c.chats[c.openChat] : undefined
  })
  const cost = chat?.usage && (chat.usage.cost_usd !== null || chat.usage.simulation_cost_usd !== null) ? (chat.usage.cost_usd ?? 0) + (chat.usage.simulation_cost_usd ?? 0) : null
  const spent = cost ? `Copilot ${money(chat!.usage.cost_usd ?? 0)}, test calls ${money(chat!.usage.simulation_cost_usd ?? 0)}` : ''
  // The side panel has the chats and "New chat" already, and without chats there is nothing to open.
  return (
    <div className="cp-head">
      {onNav && <button className="icon-btn" aria-label="Open side panel" title="Open side panel" onClick={onNav}><PanelLeftIcon /></button>}
      {!onNav || !hasChats ? <span className="cp-title"><span className="ellipsis">{chat?.title ?? 'New chat'}</span></span> : <Popover
        label="Chats"
        className="popover cp-chats"
        offset={6}
        trigger={
          <button className="cp-title" title="This agent's chats">
            <span className="ellipsis">{chat?.title ?? 'New chat'}</span>
            <ChevronDownIcon />
          </button>
        }
      >
        {(close) => <ChatList agentId={agentId} close={close} />}
      </Popover>}
      <span className="grow" />
      {!!cost && <span className="muted tiny-text" title={spent}>{money(cost)}</span>}
      {onNav && chat && <button className="icon-btn" aria-label="New chat" title="New chat" onClick={() => useStore.getState().openChat(agentId, null)}><PlusIcon /></button>}
      {onClose && <button className="icon-btn" aria-label="Close copilot" title="Close" onClick={onClose}><XIcon /></button>}
    </div>
  )
}

/** Keeps the newest line in view, until the user scrolls up to read. `sent` is their last message: a new one leads back to the end.
 *  An open change is the last thing there, so its checks and buttons are what stays in view of a long one. */
function useStickToEnd(key: unknown, sent: unknown) {
  const scroll = useRef<HTMLDivElement>(null)
  const inner = useRef<HTMLDivElement>(null)
  const stuck = useRef(true)
  const last = useRef({ top: 0, height: 0 })
  const end = (el: HTMLElement) => el.scrollHeight - el.clientHeight
  useLayoutEffect(() => {
    stuck.current = true
    const el = scroll.current
    if (!el || !inner.current) return
    const down = () => {
      if (stuck.current) el.scrollTop = end(el)
      last.current = { top: el.scrollTop, height: el.scrollHeight }
    }
    down()
    const ro = new ResizeObserver(down)
    ro.observe(inner.current)
    ro.observe(el)
    return () => ro.disconnect()
  }, [key, sent])
  const onScroll = () => {
    const el = scroll.current
    if (!el) return
    // Only moving up lets go. Content that grew, or shrank as lines folded into one, moves the view too, and doesn't.
    if (el.scrollTop < last.current.top - 2 && el.scrollHeight === last.current.height) stuck.current = false
    if (end(el) - el.scrollTop < 40) stuck.current = true
    last.current = { top: el.scrollTop, height: el.scrollHeight }
  }
  /** While an answer is coming in the height changes all the time: the wheel itself says that somebody wants to read. */
  const onWheel = (e: { deltaY: number }) => {
    if (e.deltaY < 0) stuck.current = false
  }
  /** Something is opened in the chat: what it adds goes below it, and it stays where it was clicked. A decision on a change
   *  leads to its end, where the buttons are. */
  const onClick = (e: { target: EventTarget }) => {
    const at = e.target as Element
    if (at.closest('[aria-expanded]')) stuck.current = false
    else if (at.closest('.cp-open .cc-actions button')) stuck.current = true
  }
  return { scroll, inner, onScroll, onWheel, onClick }
}

/** A chat: messages, what the copilot did between them, and its changes. */
function Messages({ agentId, chatId, running }: { agentId: string; chatId: string; running: boolean }) {
  const log = useStore((s) => s.chatLogs[chatId])
  const all = useStore((s) => s.copilot[agentId]?.proposals)
  const started = useStore((s) => s.copilot[agentId]?.chats[chatId]?.run?.started_at)
  const cards = useMemo(
    () =>
      Object.values(all ?? {})
        .filter((p) => p.chat_id === chatId && !isShownWithAnother(p, all!))
        // A guideline proposed by itself mostly belongs to a change, on the change's card: it waits until that is known.
        .filter((p) => !(running && (p.kind === 'rules' || p.kind === 'guidelines') && isOpenProposal(p) && p.created_at >= (started ?? ''))),
    [all, chatId, running, started],
  )
  const order = log?.order ?? NONE
  const byId = log?.byId
  const items = useMemo(() => order.map((id) => byId![id]), [order, byId])
  const lastItem = items[items.length - 1]
  const { scroll, inner, onScroll, onWheel, onClick } = useStickToEnd(chatId, items.findLast((i) => i.type === 'user')?.id)
  const placed = useMemo(() => placeCards(items, cards), [items, cards])
  // A change that was proposed is on a card: no line has to say so.
  const parts = blocks(items, (i) => proposes(i) && i.status === 'ok' && !!i.refs?.proposal_id && !!all?.[i.refs.proposal_id])
  /** What it is at right now carries the turning icon. */
  const end = running ? parts[parts.length - 1] : undefined
  const live = end?.type === 'actions' ? end.id : end?.type === 'subagents' && !end.item.background && end.item.status === 'running' ? end.item.id : null
  const onContinue = (code: string) => {
    const said = items.filter((i) => i.type === 'user')
    const text = code !== 'error' ? 'Continue.' : said[said.length - 1]?.text
    if (text) void useStore.getState().sendChat(agentId, text)
  }
  const card = (p: Proposal) => <div key={cardKey(p, cards)} className={`cp-item ${isOpenProposal(p) ? 'cp-open' : ''}`}><ProposalCard agentId={agentId} id={p.id} /></div>
  /** The cards between two blocks, also after an item that has no line of its own. */
  const rest = { ...placed.after }
  const cardsBefore = (b: (typeof parts)[number] | null) => {
    const upTo = b ? order.indexOf(b.type === 'actions' ? b.id : b.item.id) : order.length
    const ids = Object.keys(rest).filter((id) => order.indexOf(id) < upTo)
    return ids.flatMap((id) => {
      const here = rest[id]
      delete rest[id]
      return here.map(card)
    })
  }
  return (
    <div className="cp-scroll" ref={scroll} onScroll={onScroll} onWheel={onWheel} onClick={running ? undefined : onClick}>
      <div className="cp-items" ref={inner} role="log" aria-label="Chat">
        {log?.status === 'error' && <div className="cp-notice bad"><span>The chat didn't load.</span><button className="cp-link" onClick={() => useStore.getState().openChat(agentId, chatId)}>Try again</button></div>}
        {/* One list, so a card that changes its place is moved, and keeps what is open in it. */}
        {[
          ...parts.flatMap((b) => [
            ...cardsBefore(b),
            b.type === 'actions' ? (
              <div key={b.id} className="cp-item"><Activity items={b.items} agentId={agentId} live={b.id === live} /></div>
            ) : b.type === 'subagents' ? (
              <div key={b.item.id} className="cp-item"><Subagents item={b.item} agentId={agentId} live={b.item.id === live} /></div>
            ) : (
              <div key={b.item.id} className="cp-item">
                {b.item.type !== 'tool' && <ItemView item={b.item} agentId={agentId} last={!running && b.item === lastItem} followed={b !== parts[parts.length - 1] || !!placed.after[b.item.id] || (!running && placed.last.length > 0)} onContinue={onContinue} />}
              </div>
            ),
          ]),
          ...cardsBefore(null),
          running && !live && <div key="working" className="cp-spin" role="img" aria-label="The copilot is working"><CopilotIcon size={22} /></div>,
          ...placed.last.map(card),
        ]}
      </div>
    </div>
  )
}

/** True for any agent with calls, so none names a problem or a call. */
const STARTERS = ['Find what goes wrong most often and propose a fix.', 'Where do most callers hang up, and why?', 'Which calls went wrong this week?']

/** The copilot for one agent: its chats, the messages and the box to write in. Mounts anywhere. `onNav` opens the side panel. */
export function CopilotPanel({ agentId, onClose, onNav }: { agentId: string; onClose?: () => void; onNav?: () => void }) {
  const c = useStore((s) => s.copilot[agentId])
  const chatId = c?.openChat ?? null
  const running = !!chatId && c?.chats[chatId]?.run?.status === 'running'
  const { text, setText, notes, setNotes } = useTyped(agentId)
  /** No steps yet: the first thing to do is to say what the agent is for. */
  const empty = useStore((s) => s.agents[agentId]?.draft.nodes.length === 0)
  const noCalls = useStore((s) => s.calls[agentId]?.length === 0)
  const start = empty && !chatId && c?.status !== 'error'
  const box = useRef<HTMLTextAreaElement>(null)
  useEffect(() => useStore.getState().connectCopilot(agentId), [agentId])
  return (
    <section className={`copilot ${start ? 'start' : ''}`} aria-label="Copilot">
      <Head agentId={agentId} onClose={onClose} onNav={onNav} />
      {isFake && (
        <div className="cp-fake">
          <span>Scripted copilot, for trying the screens.</span>
          <button className="cp-link" title="Back to version 1 of the agent and the starting chats" onClick={() => void import('../../copilot/fake').then((m) => m.startOver(agentId))}>Start over</button>
        </div>
      )}
      {c?.status === 'error' ? (
        <div className="cp-empty">
          <p>{c.error}</p>
          <button className="btn2 sm" onClick={() => useStore.getState().connectCopilot(agentId)}>Try again</button>
        </div>
      ) : chatId ? (
        <Messages key={chatId} agentId={agentId} chatId={chatId} running={running} />
      ) : empty ? (
        <StartHere />
      ) : (
        <div className="cp-empty">
          <CopilotIcon size={24} />
          <p>The copilot proposes changes. You apply them.</p>
          {!noCalls && STARTERS.map((t) => <button key={t} className="cp-starter" onClick={() => (setText(t), box.current?.focus())}>{t}</button>)}
        </div>
      )}
      {c?.status !== 'error' && <Composer agentId={agentId} box={box} started={!!chatId} running={running} text={text} setText={setText} notes={notes} setNotes={setNotes} empty={empty} onSend={(t, going) => useStore.getState().sendChat(agentId, t, undefined, going)} />}
      {start && notes.length === 0 && (
        <SampleNotes onPick={(n, ask) => (setNotes(() => n), !text.trim() && setText(ask), box.current?.focus())} />
      )}
    </section>
  )
}
