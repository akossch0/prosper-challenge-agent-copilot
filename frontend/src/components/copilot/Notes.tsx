import { useEffect, useMemo, useState } from 'react'
import { PreviewCard } from '@base-ui/react/preview-card'
import { api, type NoteRow } from '../../api'
import { partsOf, type NewNote } from '../../notes'
import { useStore } from '../../store'
import { Dialog } from '../../ui/Dialog'
import { FileIcon, MiniCrossIcon, PlusIcon } from '../../ui/Icons'

const size = (n: { chars: number }) => `${n.chars.toLocaleString('en-US')} characters`

/** A note to read: who said what in a conversation, paragraphs in anything else. */
function NoteText({ title, text }: { title: string; text: string }) {
  const parts = useMemo(() => partsOf(text, title), [text, title])
  return parts.map((p, i) =>
    'who' in p ? (
      <div key={i} className={`nt-turn ${p.who ? 'first' : ''}`}>
        <span className="strong">{p.who}</span>
        <span>{p.text}</span>
        {p.time && <span className="muted">{p.time}</span>}
      </div>
    ) : (
      <p key={i} className={p.head ? 'muted' : undefined}>{p.text}</p>
    ),
  )
}

/** A note about to be sent. Its text comes up over it, to check that it is the right one. */
export function GoingNote({ note, side, onRemove }: { note: NewNote; side: 'top' | 'bottom'; onRemove: () => void }) {
  return (
    <span className="nt-chip">
      <PreviewCard.Root>
        <PreviewCard.Trigger delay={250} closeDelay={120} render={<span className="nt-name" tabIndex={0} />}>
          <FileIcon />
          <span className="ellipsis">{note.title}</span>
        </PreviewCard.Trigger>
        <PreviewCard.Portal>
          <PreviewCard.Positioner className="layer-popover" side={side} align="start" sideOffset={10} alignOffset={-10} collisionPadding={12} collisionAvoidance={{ fallbackAxisSide: 'none' }}>
            <PreviewCard.Popup className="popover nt-card">
              <span className="strong">{note.title}</span>
              <div className="nt-text" tabIndex={0}><NoteText title={note.title} text={note.text} /></div>
            </PreviewCard.Popup>
          </PreviewCard.Positioner>
        </PreviewCard.Portal>
      </PreviewCard.Root>
      <button className="nt-x" aria-label={`Remove ${note.title}`} title="Remove" onClick={onRemove}><MiniCrossIcon /></button>
    </span>
  )
}

/** A note's text, loaded when somebody wants to read it. */
function useNoteText(id: string, wanted: boolean) {
  const [text, setText] = useState<string | null>(null)
  useEffect(() => {
    if (!wanted || text !== null) return
    let here = true
    api.note(id).then(
      (n) => here && setText(n.text),
      () => here && setText("The note didn't load."),
    )
    return () => void (here = false)
  }, [id, wanted, text])
  return text
}

/** A note that went with a message: one line, opened to read it as it was given. */
export function SentNote({ note }: { note: NoteRow }) {
  const [open, setOpen] = useState(false)
  const text = useNoteText(note.id, open)
  return (
    <div className="nt-sent">
      <button className="nt-line" aria-expanded={open} title={size(note)} onClick={() => setOpen(!open)}>
        <FileIcon />
        <span className="ellipsis strong">{note.title}</span>
        <span className="muted">{open ? 'Hide' : 'Show'}</span>
      </button>
      {open && <div className="nt-text">{text === null ? 'Loading…' : <NoteText title={note.title} text={text} />}</div>}
    </div>
  )
}

function ReadNote({ note, onClose }: { note: NoteRow; onClose: () => void }) {
  const text = useNoteText(note.id, true)
  return (
    <Dialog label={note.title} onClose={onClose}>
      <h2 className="ser modal-title">{note.title}</h2>
      <div className="nt-text tall" tabIndex={0}>{text === null ? 'Loading…' : <NoteText title={note.title} text={text} />}</div>
      <div className="row end"><button className="btn2" onClick={onClose}>Close</button></div>
    </Dialog>
  )
}

function AddNote({ agentId, onClose }: { agentId: string; onClose: () => void }) {
  const [title, setTitle] = useState('')
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const add = async () => {
    setBusy(true)
    if (await useStore.getState().addNote(agentId, { title: title.trim() || 'Note', text })) onClose()
    else setBusy(false)
  }
  return (
    <Dialog label="Add a note" onClose={onClose}>
      <h2 className="ser modal-title">Add a note</h2>
      <input className="in" aria-label="Title" placeholder="Title, for example “Front desk email”" value={title} onChange={(e) => setTitle(e.target.value)} />
      <textarea className="in nt-paste" aria-label="Text" rows={8} placeholder="Paste the text" value={text} onChange={(e) => setText(e.target.value)} />
      <div className="row end" style={{ gap: 8 }}>
        <button className="btn2" onClick={onClose}>Cancel</button>
        <button className="btn" disabled={busy || !text.trim()} onClick={() => void add()}>Add note</button>
      </div>
    </Dialog>
  )
}

/** What the clinic sent, kept as given, below the lines made from it. */
export function RawNotes({ agentId }: { agentId: string }) {
  const notes = useStore((s) => s.notes[agentId])
  const [open, setOpen] = useState<NoteRow | 'add' | null>(null)
  useEffect(() => void useStore.getState().loadNotes(agentId), [agentId])
  return (
    <div className="col nt-raw" style={{ gap: 6 }}>
      <h3 className="fd-sec">Notes from the clinic</h3>
      <div className="row wrap" style={{ gap: 6 }}>
        {notes?.map((n) => (
          <button key={n.id} className="nt-chip" title={n.title} onClick={() => setOpen(n)}><FileIcon /><span className="ellipsis">{n.title}</span></button>
        ))}
        <button className="nt-chip add" title="Nothing changes in the agent. The copilot can read it when you ask for something." onClick={() => setOpen('add')}><PlusIcon />Add a note</button>
      </div>
      {open === 'add' ? <AddNote agentId={agentId} onClose={() => setOpen(null)} /> : open && <ReadNote note={open} onClose={() => setOpen(null)} />}
    </div>
  )
}
