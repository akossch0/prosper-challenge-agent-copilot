import { useEffect, useRef, useState, type MouseEvent } from 'react'
import { hex8 } from '../../defaults'
import type { GuidelineCheck, GuidelineEdit, GuidelineLine } from '../../copilot/types'
import { ago, humanize, plainNames, plural, rewordGuideline } from '../../logic'
import { prefersReducedMotion } from '../../motion'
import { openFindingsOf, openStep } from '../../nav'
import { previewOn, previewShown, useLock, useStore } from '../../store'
import { IconBtn } from '../../ui/IconBtn'
import { ArrowRightIcon, ChevronRightIcon, CopilotIcon, PencilIcon, PlusIcon, ShieldIcon, TrashIcon, WarnIcon } from '../../ui/Icons'
import { CHECK, EditText } from '../copilot/EditRows'
import { RawNotes } from '../copilot/Notes'

/** Can this agent break it? A mark on the lines code checked, always at the same place. Only what needs a person has words too. */
function Mark({ line: { status, summary } }: { line: GuidelineLine }) {
  if (status === 'enforced') return <span className="gl-state good" title="Can't be broken: no path through the graph breaks it"><span className="sr-only">Can't be broken</span><ShieldIcon /></span>
  if (status === 'not_enforced') return <span className="gl-state warn" title="Can be broken"><span className="gl-word">Can be broken</span><WarnIcon /></span>
  if (status === 'broken') return <span className="gl-state warn" title={`Check needs repair. ${plainNames(summary)}`}><span className="gl-word">Check needs repair</span><WarnIcon /></span>
  return <span className="gl-state"><span className="sr-only">Not checked</span></span>
}

const capital = (s: string) => s[0].toUpperCase() + s.slice(1)
/** Things that count as the same here: any of them will do. `lead`: the words that lead to them, on the same line. */
const Boxes = ({ names, lead }: { names: string[]; lead?: string }) =>
  names.map((n, i) => (
    <span key={i} className="gl-hop">
      {i > 0 ? 'or' : lead && <>{lead}<ArrowRightIcon /></>}
      <span className="gl-box">{capital(plainNames(n))}</span>
    </span>
  ))

const LEAD = { before: 'comes before', leads_to: 'must lead to', never_after: 'is never followed by' }

/** What a check asks of every path, drawn: this before that, that after this, never, at most so often, always a way there. */
function Path({ check: { rule, path } }: { check: GuidelineCheck }) {
  const { a, b, when } = path
  if (rule.type === 'always_reachable') return <div className="gl-path"><Boxes names={a} lead="Every step has a way to" /></div>
  return (
    <div className="gl-path">
      <Boxes names={a} />
      {rule.type === 'leads_to' && when.length > 0 && <>and<Boxes names={when} /></>}
      {rule.type === 'max_retries' ? `at most ${plural(rule.max ?? 0, 'time')}` : <Boxes names={b} lead={LEAD[rule.type]} />}
    </div>
  )
}

/** A line a proposed change adds, rewords or takes away. What it is checked for otherwise stays under it. */
function ProposedLine({ edit, line }: { edit: GuidelineEdit; line?: GuidelineLine }) {
  const touched = new Set(edit.checks.map((c) => c.id))
  return (
    <li className="gl" style={{ counterSet: `gl ${edit.number}` }} data-proposed={edit.change}>
      <div className="gl-main">
        <span className="gl-text"><EditText before={edit.before} after={edit.after} whole /></span>
        {edit.change !== 'removed' && line?.checks.filter((c) => !touched.has(c.rule.id)).map((c) => <Path key={c.rule.id} check={c} />)}
        {edit.checks.map((c) => (
          <div key={c.id} className="gl-path">{CHECK[c.change]} {plainNames(c.text)}</div>
        ))}
      </div>
    </li>
  )
}

/** The agent's lines with a proposed change in them: each at its own number, new ones where they will be. */
function ProposedLines({ agentId, lines, edits, on }: { agentId: string; lines: GuidelineLine[]; edits: GuidelineEdit[]; /** On screen now. */ on: boolean }) {
  const list = useRef<HTMLOListElement>(null)
  useEffect(() => {
    if (on) list.current?.querySelector('[data-proposed]')?.scrollIntoView({ block: 'center', behavior: prefersReducedMotion() ? 'auto' : 'smooth' })
  }, [on])
  const known = new Map(edits.map((e) => [e.id, e]))
  const rows = [
    ...lines.map((line, i) => ({ id: line.id, number: i + 1, line, edit: known.get(line.id) })),
    ...edits.filter((e) => e.change === 'added').map((edit) => ({ id: edit.id, number: edit.number, line: undefined, edit })),
  ].sort((a, b) => a.number - b.number)
  return (
    <ol className="gls proposed" ref={list}>
      {rows.map(({ id, number, line, edit }) => (edit ? <ProposedLine key={id} edit={edit} line={line} /> : line && <Line key={id} agentId={agentId} line={line} number={number} />))}
    </ol>
  )
}

/** A line's words, being typed where they stand. Enter saves them, Escape leaves everything as it was. */
function Writing({ text = '', save, onSave, onClose }: { text?: string; /** What the button says. */ save: string; onSave: (text: string) => void; onClose: () => void }) {
  const [typed, setTyped] = useState(text)
  // One line of the clinic's page is one paragraph, also when it was pasted as several.
  const said = typed.replace(/\s+/g, ' ').trim()
  const done = () => {
    if (!said) return
    if (said !== text) onSave(said)
    onClose()
  }
  return (
    <>
      <textarea
        className="in gl-in"
        rows={1}
        aria-label="Guideline"
        value={typed}
        autoFocus
        onFocus={(e) => e.target.setSelectionRange(typed.length, typed.length)}
        onChange={(e) => setTyped(e.target.value)}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing) return
          if (e.key === 'Escape') {
            e.stopPropagation()
            onClose()
          } else if (e.key === 'Enter') {
            e.preventDefault()
            done()
          }
        }}
      />
      <div className="gl-btns">
        <button className="btn2 sm" onClick={onClose}>Cancel</button>
        <button className="btn sm" disabled={!said} onClick={done}>{save}</button>
      </div>
    </>
  )
}

/** Hand something about one line to the copilot, in a chat of its own. */
function tellCopilot(agentId: string, text: string) {
  const s = useStore.getState()
  s.setCopilotOpen(true)
  s.openChat(agentId, null)
  void s.sendChat(agentId, text)
}

/** The last row: a new line, typed where it will stand. */
function AddLine({ agentId, number, onAdded, start = false, onClose }: { agentId: string; number: number; onAdded: (id: string) => void; /** Typing already. */ start?: boolean; onClose?: () => void }) {
  const [writing, setWriting] = useState(start)
  const locked = !!useLock(agentId)
  const button = useRef<HTMLButtonElement>(null)
  const close = () => {
    setWriting(false)
    onClose?.()
    requestAnimationFrame(() => button.current?.focus())
  }
  const add = (text: string) => {
    const id = `gl_${hex8()}`
    useStore.getState().update(agentId, (d) => void d.guidelines.push({ id, text, checks: [], meta: {} }))
    onAdded(id)
  }
  if (writing && !locked) return <div className="gl" style={{ counterSet: `gl ${number}` }}><Writing save="Add" onSave={add} onClose={close} /></div>
  return <button className="gl-add" ref={button} disabled={locked} onClick={() => setWriting(true)}><PlusIcon /><span>Add a guideline</span></button>
}

function Line({ agentId, line: l, number, fresh }: { agentId: string; line: GuidelineLine; number: number; /** Typed just now: it has no check, and the copilot could write one. */ fresh?: boolean }) {
  const [open, setOpen] = useState(false)
  const [doing, setDoing] = useState<'edit' | 'delete' | null>(null)
  const [asking, setAsking] = useState(false)
  const pencil = useRef<HTMLSpanElement>(null)
  const locked = !!useLock(agentId)
  const was = useStore((s) => s.agents[agentId]?.draft.guidelines.find((g) => g.id === l.id)?.meta.reworded_from as string | undefined)
  const doc = useStore((s) => s.agents[agentId]?.draft)
  const asked = useStore((s) => s.guidelineFocus === l.id)
  const chat = useStore((s) => (l.chat_id ? s.copilot[agentId]?.chats[l.chat_id] : undefined))
  const found = useStore((s) => s.findings[agentId]?.findings.filter((f) => f.guideline_id === l.id && f.group !== 'resolved' && f.group !== 'dismissed').length ?? 0)
  const row = useRef<HTMLLIElement>(null)
  useEffect(() => {
    if (!asked) return
    setOpen(true)
    useStore.setState({ guidelineFocus: null })
    // Once it is open and its tab is on screen.
    requestAnimationFrame(() => requestAnimationFrame(() => row.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })))
  }, [asked])
  const s = useStore.getState()
  const steps = (l.produced?.step_ids ?? []).flatMap((id) => doc?.nodes.find((x) => x.id === id)?.name ?? [])
  const more = !doing && (l.checks.length > 0 || steps.length > 0)
  const working = chat?.run?.status === 'running'
  const openChat = () => {
    s.setCopilotOpen(true)
    s.openChat(agentId, l.chat_id!)
  }
  // The whole line opens it. Not a press on a button in it, and not one that selects text.
  const press = (e: MouseEvent<HTMLElement>) => {
    if (!(e.target as Element).closest('button, .gl-more') && getSelection()?.isCollapsed !== false) setOpen(!open)
  }
  const editing = doing === 'edit' && !locked
  const removing = doing === 'delete' && !locked
  const stopEditing = () => {
    setDoing(null)
    requestAnimationFrame(() => pencil.current?.querySelector('button')?.focus())
  }
  const remove = () => {
    s.update(agentId, (d) => {
      d.guidelines = d.guidelines.filter((g) => g.id !== l.id)
    })
    s.flashToast(`Deleted guideline ${number}.`, agentId)
  }
  const fits = () =>
    s.update(agentId, (d) => {
      delete d.guidelines.find((g) => g.id === l.id)?.meta.reworded_from
    })
  const ask = (text: string) => {
    setAsking(true)
    tellCopilot(agentId, text)
  }
  const checks = l.checks.length === 1 ? 'check' : 'checks'
  const judges = 'The copilot reads some of the calls and judges them, also on wording and tone'
  return (
    <li
      className={`gl ${more ? 'more' : ''} ${editing || removing ? 'doing' : ''}`}
      style={{ counterSet: `gl ${number}` }}
      ref={row}
      onClick={more ? press : undefined}
      onKeyDown={(e) => e.key === 'Escape' && removing && setDoing(null)}
      onBlur={(e) => removing && !e.currentTarget.contains(e.relatedTarget) && setDoing(null)}
    >
      <div className="gl-main">
        {editing && <Writing text={l.text} save="Save" onSave={(text) => s.update(agentId, (d) => rewordGuideline(d, l.id, text))} onClose={stopEditing} />}
        {!editing && <button className="gl-text" aria-expanded={more ? open : undefined} disabled={!more} onClick={() => setOpen(!open)}>{l.text}{more && <ChevronRightIcon />}</button>}
        {removing && <div className="gl-links">Delete this guideline{l.checks.length > 0 && ` and its ${checks}`}?</div>}
        {!removing && l.checks.map((c) => <Path key={c.rule.id} check={c} />)}
        {!doing && was !== undefined && l.checks.length > 0 && (
          <div className="gl-links">
            <span>{l.checks.length === 1 ? 'Does the check still fit?' : 'Do the checks still fit?'}</span>
            <button className="cp-link" disabled={locked} onClick={fits}>{l.checks.length === 1 ? 'It fits' : 'They fit'}</button>
            {!asking && <button className="cp-link" onClick={() => ask(`I reworded a guideline. Before: "${was}" Now: "${l.text}" Does its ${checks} still fit? If not, propose the change.`)}>Update {l.checks.length === 1 ? 'it' : 'them'} with the copilot</button>}
          </div>
        )}
        {!doing && fresh && !asking && !l.checks.length && (
          <div className="gl-links"><button className="cp-link" onClick={() => ask(`I added a guideline: "${l.text}" Write a check for it, if code can check it.`)}>Write a check with the copilot</button></div>
        )}
        {!doing && (found > 0 || chat) && (
          <div className="gl-links">
            {found > 0 && <button className="cp-link" onClick={() => openFindingsOf(l.id)}>{plural(found, 'finding')}</button>}
            {chat && <button className="cp-link" title={!working ? `Checked ${ago(Date.parse(chat.updated_at))}` : undefined} onClick={openChat}>{working ? 'The copilot is checking it' : "See the copilot's check"}</button>}
          </div>
        )}
        {open && !doing && (
          <div className="gl-more">
            {/* Whether it can be broken is on the line already: here is why. */}
            {l.checks.map((c) => <p key={c.rule.id}>{plainNames(c.graph.status !== 'enforced' && c.graph.reason ? c.graph.reason : c.answers.graph)}</p>)}
            {steps.length > 0 && <div className="row wrap" style={{ gap: 6 }}>Handled in {steps.map((name) => <button key={name} className="chip" onClick={() => openStep(agentId, name)}>{humanize(name)}</button>)}</div>}
          </div>
        )}
      </div>
      {removing && (
        <div className="gl-btns">
          <button className="btn2 sm" onClick={remove}>Delete</button>
          <button className="btn2 sm" autoFocus onClick={() => setDoing(null)}>Keep</button>
        </div>
      )}
      {!editing && !removing && (
        <div className="gl-end">
          <Mark line={l} />
          <span className="gl-acts" ref={pencil}>
            {!working && (
              <button className="pib" aria-label="Check with the copilot" title={!l.checks.length ? `Code can't check this one. ${judges}` : judges} onClick={() => void s.checkGuideline(agentId, l)}><CopilotIcon size={16} /></button>
            )}
            <IconBtn label="Edit" disabled={locked} onClick={() => setDoing('edit')}><PencilIcon /></IconBtn>
            <IconBtn label="Delete" disabled={locked} onClick={() => setDoing('delete')}><TrashIcon /></IconBtn>
          </span>
        </div>
      )}
    </li>
  )
}

/** The clinic's page: what it wants, in its order and its words, and for each line whether this agent can break it. */
export function GuidelinesPanel({ agentId }: { agentId: string }) {
  const known = useStore((s) => s.guidelines[agentId])
  const draft = useStore((s) => s.agents[agentId]?.draft)
  // The draft has the lines and their words, at once. What the backend found out about each follows.
  const lines = known && draft?.guidelines.map((g): GuidelineLine => ({ ...(known.find((l) => l.id === g.id) ?? { status: null, summary: '', broken_calls: [], checks: [] }), id: g.id, text: g.text }))
  const [fresh, setFresh] = useState<string[]>([])
  const [first, setFirst] = useState(false)
  const proposed = useStore((s) => previewOn(s, agentId, 'guidelines'))
  const locked = !!useLock(agentId)
  const inView = useStore((s) => !!proposed && previewShown(s, proposed.proposalId) === 'guidelines')
  // The answer is about the draft: ask again once an edit has settled.
  useEffect(() => {
    const t = setTimeout(() => void useStore.getState().loadGuidelines(agentId), useStore.getState().guidelines[agentId] ? 900 : 0)
    return () => clearTimeout(t)
  }, [agentId, draft])
  useEffect(() => void useStore.getState().loadFindings(agentId), [agentId])
  const askCopilot = () => {
    const s = useStore.getState()
    s.setCopilotOpen(true)
    s.openChat(agentId, null)
    // Once it is on screen. It may be open already: the cursor in its box shows where to go.
    requestAnimationFrame(() => requestAnimationFrame(() => document.querySelector<HTMLElement>('.copilot textarea')?.focus()))
  }
  return (
    <div className="page fd-page">
      <h2 className="ser h2">Guidelines</h2>
      {!lines && <div className="gl-wait"><span className="sr-only">Loading</span><i /><i /><i /><i /><i /></div>}
      {lines?.length === 0 && !proposed && !first && (
        <div className="gl-none">
          <p className="muted">No guidelines yet.</p>
          <div className="row wrap" style={{ gap: 6 }}>
            <button className="btn2 sm with-icon" onClick={askCopilot}><CopilotIcon size={16} />Write them with the copilot</button>
            <button className="btn2 sm" disabled={locked} onClick={() => setFirst(true)}>Add one</button>
          </div>
        </div>
      )}
      {lines && proposed && <ProposedLines key={proposed.proposalId} agentId={agentId} lines={lines} edits={proposed.edits.guidelines} on={inView} />}
      {!!lines?.length && !proposed && <ol className="gls">{lines.map((l, i) => <Line key={l.id} agentId={agentId} line={l} number={i + 1} fresh={fresh.includes(l.id)} />)}</ol>}
      {lines && (lines.length > 0 || first) && <AddLine agentId={agentId} number={lines.length + 1} start={first} onAdded={(id) => setFresh([...fresh, id])} onClose={() => setFirst(false)} />}
      <RawNotes agentId={agentId} />
    </div>
  )
}
