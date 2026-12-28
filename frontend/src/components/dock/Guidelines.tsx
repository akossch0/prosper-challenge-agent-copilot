import { useEffect, useLayoutEffect, useRef, useState, type MouseEvent } from 'react'
import { hex8 } from '../../defaults'
import type { GuidelineCheck, GuidelineEdit, GuidelineLine, PathThing } from '../../copilot/types'
import { ago, humanize, plainNames, plural, rewordGuideline } from '../../logic'
import { prefersReducedMotion } from '../../motion'
import { openFindingsOf, openStep } from '../../nav'
import { previewShown, useLock, useStore } from '../../store'
import { IconBtn } from '../../ui/IconBtn'
import { ArrowRightIcon, ChevronRightIcon, CopilotIcon, PencilIcon, PlusIcon, NeverIcon, ShieldIcon, ToolsIcon, TrashIcon, WarnIcon } from '../../ui/Icons'
import { CHECK, EditText } from '../copilot/EditRows'
import { Tag, useProposalEdit, type ProposalEdit } from '../proposed'
import { showBreaking } from '../graph/breaking'
import { RawNotes } from '../copilot/Notes'

const ICON = { step: null, transition: <ArrowRightIcon size={14} />, tool: <ToolsIcon />, other: null }
const KIND = { step: 'Step', transition: 'Transition', tool: 'Tool', other: 'Event' }
/** A thing a check is about, in the shape of its kind: a step is a card, a transition a pill with an arrow, a tool has a wrench. */
const Thing = ({ thing: { kind, name, does } }: { thing: PathThing }) => (
  <span className={`gl-thing is-${kind}`} title={KIND[kind]}>
    {ICON[kind]}
    {capital(plainNames(name))}
    {does && <small>{does}</small>}
  </span>
)
const Things = ({ of }: { of: PathThing[] }) => <span className="gl-things">{of.map((x, i) => <Thing key={i} thing={x} />)}</span>

const capital = (s: string) => s[0].toUpperCase() + s.slice(1)

/** What a check asks of what stands before and after it, and what is so when a path breaks it. */
const ASKS = { before: 'must come before', leads_to: 'always leads to', never_after: 'is never followed by', always_reachable: 'has a way to' }
const BROKEN = { before: 'can be skipped', leads_to: 'may not lead to', never_after: 'can be followed by', always_reachable: 'may have no way to' }

/** A check, drawn: the things it is about, and between them the rule. Green: no path through the graph breaks it. */
function Path({ check: { rule, path, graph }, writing, onShow }: { check: GuidelineCheck; /** The agent isn't finished, so its paths say nothing yet. */ writing?: boolean; /** Plays the path that breaks it on the graph. */ onShow?: () => void }) {
  const { a, b, when } = path
  const state = writing ? '' : graph.status === 'enforced' ? 'good' : graph.status === 'not_enforced' ? 'warn' : ''
  const words = state === 'warn' ? BROKEN : ASKS
  const [icon, title] = state === 'warn' ? [<WarnIcon size={16} />, 'Can be broken'] : [rule.type === 'never_after' ? <NeverIcon /> : <ShieldIcon />, state && "Can't be broken: no path through the graph breaks it"]
  const gate = (text: string, last?: boolean) => (
    <span className={`gl-gate ${state} ${last ? 'last' : ''}`} title={title || undefined}>
      {icon}
      {text}
      {title && <span className="sr-only">{title}</span>}
    </span>
  )
  const times = plural(rule.max ?? 0, 'time')
  // Where it doesn't fit side by side it goes from top to bottom.
  const root = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const el = root.current!
    const fit = () => {
      el.classList.remove('tall')
      const middle = (x: Element) => x.getBoundingClientRect().top + x.getBoundingClientRect().height / 2
      const parts = [...el.children].filter((x) => !x.matches('.gl-show')).map(middle)
      el.classList.toggle('tall', Math.max(...parts) - Math.min(...parts) > 8)
    }
    const seen = new ResizeObserver(fit)
    seen.observe(el.parentElement!)
    fit()
    return () => seen.disconnect()
  })
  return (
    <div className="gl-path" ref={root}>
      {rule.type === 'always_reachable' ? <span>Every step</span> : <Things of={a} />}
      {rule.type === 'leads_to' && when.length > 0 && <><span className="gl-and">and</span><Things of={when} /></>}
      {rule.type === 'max_retries' ? gate(state === 'warn' ? `can go over ${times}` : `at most ${times}`, true) : gate(words[rule.type])}
      {rule.type !== 'max_retries' && <Things of={rule.type === 'always_reachable' ? a : b} />}
      {onShow && <button className="cp-link gl-show" onClick={onShow}>Show how it breaks</button>}
    </div>
  )
}

/** What the shapes stand for. */
const Shapes = ({ lines }: { lines: GuidelineLine[] }) => (
  <span className="gl-shapes" aria-hidden>
    {(['step', 'transition', 'tool', 'other'] as const).filter((k) => lines.some((l) => l.checks.some(({ path }) => [...path.a, ...path.b, ...path.when].some((x) => x.kind === k)))).map((kind) => <Thing key={kind} thing={{ kind, name: KIND[kind], does: '' }} />)}
  </span>
)

/** When a line was first here and how long it waited for the ones before it: kept, so coming back to the tab plays nothing again. */
const came = new Map<string, { at: number; late: number }>()
function comingIn(ids: string[]): Map<string, number> {
  const now = Date.now()
  ids.filter((id) => !came.has(id)).forEach((id, i) => came.set(id, { at: now, late: i * 220 }))
  return new Map(ids.flatMap((id) => (now < came.get(id)!.at + came.get(id)!.late + 400 ? [[id, came.get(id)!.late]] : [])))
}

/** The agent's lines as a proposed change would have them: the same as once it is applied, with what is new marked. */
function ProposedLines({ agentId, edit, on, writing }: { agentId: string; edit: ProposalEdit; /** On screen now. */ on: boolean; /** The copilot isn't done with it. */ writing: boolean }) {
  const list = useRef<HTMLOListElement>(null)
  useEffect(() => {
    if (on) list.current?.querySelector('[data-proposed]')?.scrollIntoView({ block: 'center', behavior: prefersReducedMotion() ? 'auto' : 'smooth' })
  }, [on])
  const { lines, edits: { guidelines: edits }, base } = edit.preview
  // A new agent's lines, as they are written: they come in one after the other.
  const late = writing && !base.guidelines.length && !prefersReducedMotion() ? comingIn(lines.map((l) => l.id)) : null
  const rows = lines.map((line, i) => (
    <Line key={line.id} agentId={agentId} line={line} number={i + 1} edit={edit} change={edits.find((e) => e.id === line.id)} writing={writing} late={late?.get(line.id)} />
  ))
  // One that goes stays to be seen where it was.
  edits
    .filter((e) => e.change === 'removed')
    .sort((a, b) => a.number - b.number)
    .forEach((e, i) =>
      rows.splice(Math.min(e.number - 1 + i, rows.length), 0, (
        <li key={e.id} className="gl gone" data-proposed="removed">
          <div className="gl-main"><span className="gl-text"><del>{e.before}</del><Tag is="removed" /></span></div>
        </li>
      )),
    )
  return <ol className="gls proposed" ref={list}>{rows}</ol>
}

/** A line's words, being typed where they stand. Enter saves them, Escape leaves everything as it was. */
function Writing({ text = '', save, onSave, onClose }: { text?: string; /** What the button says. */ save: string; onSave: (text: string) => unknown; onClose: () => void }) {
  const [typed, setTyped] = useState(text)
  // One line of the clinic's page is one paragraph, also when it was pasted as several.
  const said = typed.replace(/\s+/g, ' ').trim()
  const done = async () => {
    if (!said) return
    // Not saved: what was typed stays.
    if (said !== text && (await onSave(said)) === false) return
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
            void done()
          }
        }}
      />
      <div className="gl-btns">
        <button className="btn2 sm" onClick={onClose}>Cancel</button>
        <button className="btn sm" disabled={!said} onClick={() => void done()}>{save}</button>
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
function AddLine({ agentId, number, edit, onAdded, start = false, onClose }: { agentId: string; number: number; /** Of a proposed change: the line goes into that. */ edit?: ProposalEdit; onAdded: (id: string) => void; /** Typing already. */ start?: boolean; onClose?: () => void }) {
  const [writing, setWriting] = useState(start)
  const locked = !!useLock(agentId) || !!edit?.off
  const button = useRef<HTMLButtonElement>(null)
  const close = () => {
    setWriting(false)
    onClose?.()
    requestAnimationFrame(() => button.current?.focus())
  }
  const add = async (text: string) => {
    const id = `gl_${hex8()}`
    if (edit) return edit.save({ op: 'add_guideline', id, text })
    useStore.getState().update(agentId, (d) => void d.guidelines.push({ id, text, checks: [], meta: {} }))
    onAdded(id)
  }
  if (writing && !locked) return <div className="gl" style={{ counterSet: `gl ${number}` }}><Writing save="Add" onSave={add} onClose={close} /></div>
  return <button className="gl-add" ref={button} disabled={locked} onClick={() => setWriting(true)}><PlusIcon /><span>Add a guideline</span></button>
}

type LineProps = {
  agentId: string
  line: GuidelineLine
  number: number
  /** Typed just now: it has no check, and the copilot could write one. */
  fresh?: boolean
  /** The proposed change it is shown in: edits go into that. */
  edit?: ProposalEdit
  /** What that change does to it. */
  change?: GuidelineEdit
  /** The copilot is still writing the change. */
  writing?: boolean
  /** Comes in after this many ms. */
  late?: number
}

function Line({ agentId, line: l, number, fresh, edit, change, writing, late }: LineProps) {
  const [open, setOpen] = useState(false)
  const [doing, setDoing] = useState<'edit' | 'delete' | null>(null)
  const [asking, setAsking] = useState(false)
  const pencil = useRef<HTMLSpanElement>(null)
  const lock = useLock(agentId)
  const locked = !!lock || !!edit?.off
  const inCall = lock === 'call'
  const draft = useStore((s) => s.agents[agentId]?.draft)
  const doc = edit?.preview.config ?? draft
  const was = doc?.guidelines.find((g) => g.id === l.id)?.meta.reworded_from as string | undefined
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
  const reword = (text: string) => (edit ? edit.save({ op: 'reword_guideline', guideline: l.id, text }) : s.update(agentId, (d) => rewordGuideline(d, l.id, text)))
  const remove = () => {
    if (edit) return void edit.save({ op: 'remove_guideline', guideline: l.id }).then(() => setDoing(null))
    s.update(agentId, (d) => {
      d.guidelines = d.guidelines.filter((g) => g.id !== l.id)
    })
    s.flashToast(`Deleted guideline ${number}.`, agentId)
  }
  const fits = () =>
    edit ? void edit.save({ op: 'reword_guideline', guideline: l.id, text: l.text, fits: true }) :
    s.update(agentId, (d) => {
      delete d.guidelines.find((g) => g.id === l.id)?.meta.reworded_from
    })
  const ask = (text: string) => {
    setAsking(true)
    if (edit) void s.sendChat(agentId, text, edit.p.id)
    else tellCopilot(agentId, text)
  }
  const checks = l.checks.length === 1 ? 'check' : 'checks'
  const judges = 'The copilot reads some of the calls and judges them, also on wording and tone'
  return (
    <li
      className={`gl ${more ? 'more' : ''} ${editing || removing ? 'doing' : ''} ${late === undefined ? '' : 'comes'}`}
      style={{ counterSet: `gl ${number}`, animationDelay: late === undefined ? undefined : `${late}ms` }}
      data-proposed={change?.change}
      ref={row}
      onClick={more ? press : undefined}
      onKeyDown={(e) => e.key === 'Escape' && removing && setDoing(null)}
      onBlur={(e) => removing && !e.currentTarget.contains(e.relatedTarget) && setDoing(null)}
    >
      <div className="gl-main">
        {editing && <Writing text={l.text} save="Save" onSave={reword} onClose={stopEditing} />}
        {!editing && <button className="gl-text" aria-expanded={more ? open : undefined} disabled={!more} onClick={() => setOpen(!open)}>{change?.change === 'changed' ? <EditText before={change.before} after={change.after} whole /> : l.text}{more && <ChevronRightIcon />}{change && <Tag is={change.change} />}</button>}
        {removing && <div className="gl-links">Delete this guideline{l.checks.length > 0 && ` and its ${checks}`}?</div>}
        {!removing && l.checks.map((c) => <Path key={c.rule.id} check={c} writing={writing} onShow={c.breaks && !inCall && !edit ? () => showBreaking({ agentId, text: l.text, reason: c.graph.reason, path: c.graph.path ?? [], breaks: c.breaks! }) : undefined} />)}
        {!doing && was !== undefined && l.checks.length > 0 && (
          <div className="gl-links">
            <span>{l.checks.length === 1 ? 'Does the check still fit?' : 'Do the checks still fit?'}</span>
            <button className="cp-link" disabled={locked} onClick={fits}>{l.checks.length === 1 ? 'It fits' : 'They fit'}</button>
            {!asking && <button className="cp-link" onClick={() => ask(`I reworded a guideline. Before: "${was}" Now: "${l.text}" Does its ${checks} still fit? If not, propose the change.`)}>Update {l.checks.length === 1 ? 'it' : 'them'} with the copilot</button>}
          </div>
        )}
        {change?.checks.filter((c) => c.change === 'removed').map((c) => <div key={c.id} className="gl-path">{CHECK.removed} {plainNames(c.text)}</div>)}
        {!doing && l.checks.length === 0 && l.covered !== undefined && !fresh && !writing && <div className="gl-path none">Not checked by code</div>}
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
          {l.status === 'broken' && <span className="gl-state warn" title={plainNames(l.summary)}><span className="gl-word">Check needs repair</span><WarnIcon /></span>}
          {(!edit || edit.lines) && <span className="gl-acts" ref={pencil}>
            {!working && !edit && (
              <button className="pib" aria-label="Check with the copilot" title={!l.checks.length ? `Code can't check this one. ${judges}` : judges} onClick={() => void s.checkGuideline(agentId, l)}><CopilotIcon size={16} /></button>
            )}
            <IconBtn label="Edit" disabled={locked} onClick={() => setDoing('edit')}><PencilIcon /></IconBtn>
            <IconBtn label="Delete" disabled={locked} onClick={() => setDoing('delete')}><TrashIcon /></IconBtn>
          </span>}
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
  const edit = useProposalEdit(agentId, 'guidelines')
  const proposed = edit?.preview
  const locked = !!useLock(agentId)
  const writing = edit?.p.state === 'building'
  const inView = useStore((s) => !!proposed && previewShown(s, proposed.proposalId, 'guidelines'))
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
      <div className="gl-top">
        <h2 className="ser h2">Guidelines</h2>
        <Shapes lines={(edit ? edit.preview.lines : lines) ?? []} />
      </div>
      {!lines && !edit && <div className="gl-wait"><span className="sr-only">Loading</span><i /><i /><i /><i /><i /></div>}
      {lines?.length === 0 && !proposed && !first && (
        <div className="gl-none">
          <p className="muted">No guidelines yet.</p>
          <div className="row wrap" style={{ gap: 6 }}>
            <button className="btn2 sm with-icon" onClick={askCopilot}><CopilotIcon size={16} />Write them with the copilot</button>
            <button className="btn2 sm" disabled={locked} onClick={() => setFirst(true)}>Add one</button>
          </div>
        </div>
      )}
      {edit && <ProposedLines key={edit.p.id} agentId={agentId} edit={edit} on={inView} writing={writing} />}
      {/* A change of an older kind has only steps or only guidelines in it. */}
      {edit?.lines && !writing && <AddLine key="proposed" agentId={agentId} number={edit.preview.lines.length + 1} edit={edit} onAdded={() => {}} />}
      {!!lines?.length && !edit && <ol className="gls">{lines.map((l, i) => <Line key={l.id} agentId={agentId} line={l} number={i + 1} fresh={fresh.includes(l.id)} />)}</ol>}
      {lines && !edit && (lines.length > 0 || first) && <AddLine agentId={agentId} number={lines.length + 1} start={first} onAdded={(id) => setFresh([...fresh, id])} onClose={() => setFirst(false)} />}
      <RawNotes agentId={agentId} />
    </div>
  )
}
