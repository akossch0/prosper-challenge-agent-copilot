import { useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from 'react'
import { useStore } from '../../store'
import { askOf, isLong, readFiles, titleOf, type NewNote } from '../../notes'
import { ArrowUpIcon, CheckIcon, ChevronDownIcon, StopIcon } from '../../ui/Icons'
import { Popover } from '../../ui/Popover'
import { AgentPicker } from './AgentPicker'
import { GoingNote } from './Notes'

/** A paperclip: a plus already means a new chat and a new tab. */
const AttachIcon = () => (
  <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48" />
  </svg>
)

function ModelPicker({ agentId, side }: { agentId: string | null; side: 'top' | 'bottom' }) {
  const list = useStore((s) => s.copilotModels)
  const chosen = useStore((s) => {
    const c = agentId ? s.copilot[agentId] : undefined
    return (c?.openChat ? c.chats[c.openChat]?.model : s.copilotModel) ?? s.copilotModels?.default
  })
  if (!list) return null
  return (
    <Popover
      label="Model"
      className="popover cp-models"
      side={side}
      align="end"
      offset={6}
      trigger={
        <button className="cp-pick" title="The model the copilot uses in this chat">
          {list.models.find((m) => m.id === chosen)?.label ?? chosen}
          <ChevronDownIcon />
        </button>
      }
    >
      {(close) =>
        list.models.map((m) => (
          <button
            key={m.id}
            className="menu-item row between"
            aria-pressed={m.id === chosen}
            onClick={() => {
              void useStore.getState().setChatModel(agentId, m.id)
              close()
            }}
          >
            {m.label}
            {m.id === chosen && <CheckIcon />}
          </button>
        ))
      }
    </Popover>
  )
}

/**
 * The message box, and under it which agent it is about and the model. Enter sends, Shift+Enter breaks the line; while
 * the copilot works the button stops it. A long text pasted in, a file dropped or picked, goes along as a note, kept as
 * given. `empty`: the agent has no steps yet. Without an agent, `onSend` makes one, and `choice` is what has to be
 * known for that.
 */
export function Composer({ agentId, box, started, running, text, setText, notes, setNotes, empty, onSend, choice }: { agentId: string | null; box: RefObject<HTMLTextAreaElement | null>; /** The chat has messages already. */ started: boolean; running: boolean; text: string; setText: (t: string) => void; notes: NewNote[]; setNotes: (f: (n: NewNote[]) => NewNote[]) => void; empty: boolean; onSend: (text: string, notes: NewNote[]) => Promise<boolean>; choice?: ReactNode }) {
  const [sending, setSending] = useState(false)
  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 180)}px`
  }, [text, box])
  const send = async () => {
    const t = text.trim()
    if ((!t && !notes.length) || running || sending) return
    setSending(true)
    setText('')
    setNotes(() => [])
    const sent = await onSend(t || askOf(empty), notes)
    // Not sent: the words and the notes come back.
    if (!sent) {
      setText(t)
      setNotes(() => notes)
    }
    setSending(false)
  }
  const attach = async (files: Iterable<File>) => {
    const { notes: read, refused } = await readFiles(files)
    setNotes((n) => [...n, ...read])
    if (refused.length) useStore.getState().flashToast(`Only text files can be read, not ${refused.join(', ')}. Paste the text instead.`)
  }
  const picker = useRef<HTMLInputElement>(null)
  const stop = () => {
    const id = agentId && useStore.getState().copilot[agentId]?.openChat
    if (id) void useStore.getState().stopChat(id)
  }
  // The start page has its list under the box, a chat has its messages over it.
  const side = agentId ? 'top' : 'bottom'
  return (
    <div className="cp-box">
      <div
        className="cp-compose"
        onDragOver={(e) => e.dataTransfer.types.includes('Files') && e.preventDefault()}
        onDrop={(e) => {
          if (!e.dataTransfer.files.length) return
          e.preventDefault()
          void attach([...e.dataTransfer.files])
        }}
      >
        {notes.length > 0 && (
          <div className="nt-going">
            {notes.map((n, i) => <GoingNote key={i} note={n} side={side} onRemove={() => setNotes((all) => all.filter((x) => x !== n))} />)}
          </div>
        )}
        <textarea
          ref={box}
          rows={2}
          value={text}
          aria-label="Message the copilot"
          placeholder={running ? 'Reply when it is done…' : started ? 'Reply to the copilot…' : !agentId || empty ? 'Describe it, or paste notes, an email or a transcript' : 'Describe a problem or a change…'}
          onChange={(e) => setText(e.target.value)}
          onPaste={(e) => {
            if (e.clipboardData.files.length && !e.clipboardData.getData('text')) {
              e.preventDefault()
              return void attach([...e.clipboardData.files])
            }
            const pasted = e.clipboardData.getData('text')
            if (!isLong(pasted)) return
            e.preventDefault()
            setNotes((n) => [...n, { title: titleOf(pasted), text: pasted }])
          }}
          onKeyDown={(e) => {
            if (e.key === 'Escape') return e.stopPropagation()
            if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing) return
            e.preventDefault()
            // ⌘↵ sends here too; elsewhere in the editor it starts a call.
            e.stopPropagation()
            void send()
          }}
        />
        <div className="row between">
          <span className="row" style={{ gap: 4 }}>
            <button className="cp-attach" aria-label="Add notes" title="Add notes: text files, or paste a long text" onClick={() => picker.current?.click()}><AttachIcon /></button>
            <input
              ref={picker}
              type="file"
              multiple
              hidden
              accept=".txt,.md,.csv,.eml,.vtt,.srt,.json,text/*"
              onChange={(e) => {
                void attach([...(e.target.files ?? [])])
                e.target.value = ''
              }}
            />
          </span>
          {running ? (
            <button className="cp-send" aria-label="Stop" title="Stop" onClick={stop}><StopIcon /></button>
          ) : (
            <button className="cp-send" aria-label="Send" title="Send" disabled={(!text.trim() && !notes.length) || sending} onClick={() => void send()}><ArrowUpIcon /></button>
          )}
        </div>
      </div>
      <div className="cp-under">
        <AgentPicker agentId={agentId} side={side} />
        {choice}
        <span className="grow" />
        <ModelPicker agentId={agentId} side={side} />
      </div>
    </div>
  )
}
