import { Fragment, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { textDiff, type Part } from '../../copilot/change'
import { agentRows, fieldView, firstRows } from '../../copilot/edits'
import type { AgentEdit, EditField, Edits, GuidelineEdit, SettingEdit, TransitionEdit } from '../../copilot/types'
import { humanize, plainNames } from '../../logic'
import { ArrowRightIcon, ChevronDownSmIcon, ChevronRightIcon } from '../../ui/Icons'

/** One part of a change under its name. */
function EditSection({ name, children }: { name: string; children: ReactNode }) {
  return (
    <div className="ed-sec" role="group" aria-label={name}>
      <div className="ed-head">{name}</div>
      {children}
    </div>
  )
}

function Chip({ name, is = '', pill }: { name: string; is?: '' | 'added' | 'changed' | 'removed'; pill?: boolean }) {
  const text = humanize(name)
  return <span className={`ed-chip ${is} ${pill ? 'pill' : ''}`}>{is === 'removed' ? <del>{text}</del> : is === 'added' ? <ins>{text}</ins> : text}</span>
}
const Arrow = () => <ArrowRightIcon size={14} />

/** The old text against the new, with only what differs marked. `whole`: with all that stayed. */
export function EditText({ before, after, whole }: { before: string | null; after: string | null; whole?: boolean }) {
  const parts = useMemo(() => textDiff(plainNames(before ?? ''), plainNames(after ?? ''), whole), [before, after, whole])
  return <Parts parts={parts} />
}

const Parts = ({ parts }: { parts: Part[] }) =>
  parts.map((x, i) => (
    <Fragment key={i}>
      {i > 0 && ' '}
      {x.is === 'old' ? <del>{x.text}</del> : x.is === 'new' ? <ins>{x.text}</ins> : x.text}
    </Fragment>
  ))

const lengthOf = (parts: Part[]) => parts.reduce((n, x) => n + x.text.length, 0)

/** About three lines of the card. */
const LONG = 160

/** A text that changed. A long one starts with its first lines: of the new text when it was written anew, else of what differs. */
function TextField({ label, before, after, whole }: { label: string; before: string; after: string; whole?: boolean }) {
  const [all, setAll] = useState(false)
  const parts = useMemo(() => textDiff(plainNames(before), plainNames(after)), [before, after])
  const long = !whole && lengthOf(parts) > LONG
  const anew = parts.length === 2 && parts[0].is === 'old'
  return (
    <div>
      <span className="ed-label">{label}</span>
      <p className={long && !all ? 'ed-short' : ''}><Parts parts={long && !all && anew ? parts.slice(1) : parts} /></p>
      {long && <button className="cp-link ed-all" aria-label={`${all ? 'Show less' : 'Show all'} of ${label}`} aria-expanded={all} onClick={() => setAll(!all)}>{all ? 'Show less' : 'Show all'}</button>}
    </div>
  )
}

/** What one field was and is. `whole`: a long text in full. */
export function Field({ f, whole }: { f: EditField; whole?: boolean }) {
  const view = fieldView(f)
  if (view.as === 'text') return <TextField label={f.label} before={view.before} after={view.after} whole={whole} />
  return (
    <div className="ed-line">
      {f.label}
      {view.as === 'items' ? view.items.map((x, i) => <Chip key={i} name={x.name} is={x.change} />) : <Values before={view.before} after={view.after} />}
    </div>
  )
}

const Values = ({ before, after }: { before: string | null; after: string | null }) => (
  <>
    {before && <><Chip name={before} is="removed" /><Arrow /></>}
    {after ? <Chip name={after} is="changed" /> : 'none'}
  </>
)

/** Where it leaves from, its name, where it goes, and where it went before: one line that wraps between those. */
function Transition({ e }: { e: TransitionEdit }) {
  return (
    <div className="ed-line">
      {e.from ? <Chip name={e.from.name} /> : 'From any step'}
      <Chip name={e.name} is={e.change} pill />
      <span className="ed-bit"><Arrow /><Chip name={e.to.name} /></span>
      {e.was_to && <span className="ed-bit">instead of <Chip name={e.was_to.name} is={e.was_to.removed ? 'removed' : ''} />{e.was_to.removed && ' which is removed'}</span>}
      {e.renamed_from && <span className="ed-bit">was called <Chip name={e.renamed_from} is="removed" pill /></span>}
    </div>
  )
}

/** Longer than a name: a text, compared word by word. */
const isText = (e: SettingEdit) => e.id === 'persona' || (e.before ?? '').length + (e.after ?? '').length > 80

/** A line that opens to what is behind it. `start`: it is open already. */
export function Opens({ line, start = false, children }: { line: ReactNode; start?: boolean; children: ReactNode }) {
  const [open, setOpen] = useState(start)
  return (
    <>
      <button className="ed-open" aria-expanded={open} onClick={() => setOpen(!open)}>
        {line}
        <span className="ed-go">{open ? <ChevronDownSmIcon /> : <ChevronRightIcon />}</span>
      </button>
      {open && children}
    </>
  )
}

/** `short`: among more rows, what changed inside a step or a transition is named, and opens. */
export function AgentRow({ e, short }: { e: AgentEdit; short: boolean }) {
  if (e.kind === 'setting')
    return <li>{isText(e) ? <Field f={{ field: e.id, label: e.label, before: e.before, after: e.after }} /> : <div className="ed-line">{e.label}<Values before={e.before} after={e.after} /></div>}</li>
  const name = e.kind !== 'transition' && (
    <>
      {e.kind === 'input' && 'Known before the call'}
      {e.renamed_from && <><Chip name={e.renamed_from} is="removed" /><Arrow /></>}
      <Chip name={e.name} is={e.change} />
      {e.change !== 'changed' && `is ${e.change}`}
    </>
  )
  const folds = short && e.fields.length > 0
  const what = <span className="ed-what ellipsis">{e.fields.map((f) => f.label.toLowerCase()).join(', ')}</span>
  const fields = e.fields.map((f) => <Field key={f.field} f={f} whole={folds} />)
  return (
    <li>
      {e.kind === 'transition' ? <Transition e={e} /> : !folds && <div className="ed-line">{name}</div>}
      {folds ? <Opens line={<>{name}{what}</>}>{fields}</Opens> : fields}
    </li>
  )
}

export const CHECK = { added: 'Now checked:', changed: 'Its check changed:', removed: 'No longer checked:' }

/** About two lines of the card. */
const LONG_GUIDELINE = 84

/** `short`: among more rows a long one starts with two lines of what differs, and opens. */
export function GuidelineRow({ g, short }: { g: GuidelineEdit; short: boolean }) {
  const [open, setOpen] = useState(false)
  const parts = useMemo(() => textDiff(plainNames(g.before ?? ''), plainNames(g.after ?? ''), true), [g])
  const text = useRef<HTMLSpanElement>(null)
  const [clipped, setClipped] = useState(false)
  // An edited one leaves out what stayed. Any other is cut only where its two lines end, which depends on the width.
  const brief = short && g.change === 'changed' && lengthOf(parts) > LONG_GUIDELINE
  const long = brief || (short && (clipped || open))
  const cut = short && !open ? 'ed-short two' : ''
  useLayoutEffect(() => {
    const el = text.current
    if (!el || !cut) return
    const look = () => setClipped(el.scrollHeight > el.clientHeight + 1)
    look()
    const seen = new ResizeObserver(look)
    seen.observe(el)
    return () => seen.disconnect()
  }, [cut, parts])
  return (
    <li className="ed-gl">
      {/* The number is the place in today's list, which a new one doesn't have. */}
      <span className="ed-n">{g.change === 'added' ? <ins aria-label="Added">+</ins> : g.number}</span>
      <span className="grow">
        <span ref={text} className={cut}>{brief && !open ? <EditText before={g.before} after={g.after} /> : <Parts parts={parts} />}</span>
        {g.before === g.after && g.checks.map((c) => <span key={c.id} className="ed-label">{CHECK[c.change]} {plainNames(c.text)}</span>)}
      </span>
      {long && <button className="ed-go" aria-label={`${g.change === 'added' ? 'New guideline' : `Guideline ${g.number}`} in full`} aria-expanded={open} onClick={() => setOpen(!open)}>{open ? <ChevronDownSmIcon /> : <ChevronRightIcon />}</button>}
    </li>
  )
}

/** With more rows than this, each says less about itself until it is opened. */
const FEW = 2

export function Rows<T extends AgentEdit | GuidelineEdit>({ rows, of, children }: { rows: T[]; of: string; children: (row: T, short: boolean) => ReactNode }) {
  const [all, setAll] = useState(false)
  const { first, more } = firstRows(rows)
  const label = all ? 'Show fewer' : `Show all ${rows.length}`
  return (
    <>
      <ul className="ed-rows">{(all ? rows : first).map((r) => <Fragment key={`${'kind' in r ? r.kind : ''}${r.id}`}>{children(r, rows.length > FEW)}</Fragment>)}</ul>
      {more > 0 && <button className="cp-link ed-all" aria-label={`${label} ${of}`} aria-expanded={all} onClick={() => setAll(!all)}>{label}</button>}
    </>
  )
}

/** What a change edits: the agent's part and the guidelines, each only when it has some. */
export function EditRows({ edits }: { edits: Edits }) {
  return (
    <>
      {edits.agent.length > 0 && (
        <EditSection name="Agent">
          <Rows rows={agentRows(edits)} of="edits of the agent">{(e, short) => <AgentRow e={e} short={short} />}</Rows>
        </EditSection>
      )}
      {edits.guidelines.length > 0 && (
        <EditSection name="Guidelines">
          <Rows rows={edits.guidelines} of="guidelines">{(g, short) => <GuidelineRow g={g} short={short} />}</Rows>
        </EditSection>
      )}
    </>
  )
}
