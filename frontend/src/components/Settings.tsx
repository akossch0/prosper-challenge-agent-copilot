import { useEffect, useRef, useState } from 'react'
import { openGlobalTransition } from '../nav'
import type { AgentEdit, SettingEdit } from '../copilot/types'
import { prefersReducedMotion } from '../motion'
import { previewOn, previewShown, useLock, useStore } from '../store'
import type { Edge } from '../types'
import { MODELS, VOICES } from '../defaults'
import { humanize, isOutgoing, newEdge, toKey, tooLong, usesDetail } from '../logic'
import { Hint } from '../ui/Hint'
import { IconBtn } from '../ui/IconBtn'
import { ChevronDownSmIcon, ChevronRightIcon, XIcon } from '../ui/Icons'
import { EditText, Field } from './copilot/EditRows'
import { TransitionEditor, TransitionRow } from './TransitionPanel'

/** A model by the name the copilot's picker gives it, "GPT-6.1 Terra". */
const modelName = (id: string) => id.replace(/^gpt-([\d.]+)-([a-z])(\w*)$/, (_, n: string, a: string, rest: string) => `GPT-${n} ${a.toUpperCase()}${rest}`)

const Was = ({ value }: { value: string }) => <div className="proposed-was">Was {value}</div>

type Detail = Exclude<AgentEdit, SettingEdit>
/** An input or a global transition a proposed change adds, edits or takes away: as it would be, and what it was. */
function ProposedItem({ edit, note }: { edit: Detail; note?: string }) {
  return (
    <div className={`proposed-item ${edit.change}`} data-proposed>
      <span className="strong">{humanize(edit.name)}</span>
      {note && <span className="small">{note}</span>}
      {edit.renamed_from && <Was value={humanize(edit.renamed_from)} />}
      {edit.kind === 'transition' && edit.was_to && <Was value={`to ${humanize(edit.was_to.name)}`} />}
      {edit.fields.map((f) => <Field key={f.field} f={f} />)}
    </div>
  )
}

/** Agent settings, shown in the inspector. Global transitions are edited here too: `openGlobal` is the one opened. */
export function AgentSettingsPanel({ agentId, openGlobal }: { agentId: string; openGlobal?: string }) {
  const doc = useStore((s) => s.agents[agentId]?.draft)
  const update = useStore((s) => s.update)
  const setHoverGlobal = useStore((s) => s.setHoverGlobal)
  const locked = !!useLock(agentId)
  const proposed = useStore((s) => previewOn(s, agentId, 'settings'))
  const inView = useStore((s) => !!proposed && previewShown(s, proposed.proposalId) === 'settings')
  const root = useRef<HTMLFieldSetElement>(null)
  useEffect(() => {
    if (inView) root.current?.querySelector('[data-proposed]')?.scrollIntoView({ block: 'center', behavior: prefersReducedMotion() ? 'auto' : 'smooth' })
  }, [inView, proposed?.proposalId])
  // A highlighted global target never outlives the panel.
  useEffect(() => () => useStore.getState().setHoverGlobal(null), [])
  if (!doc) return null
  const rows = proposed?.edits.agent ?? []
  const next = proposed?.config ?? doc
  const setting = (id: string) => rows.find((r): r is SettingEdit => r.kind === 'setting' && r.id === id)
  /** A field with its proposed value in it, to look at. The others stay the draft's. */
  const field = (id: string) => (setting(id) ? { className: 'in proposed', disabled: true, 'data-proposed': true } : { className: 'in' })
  const was = (id: string, name = (v: string) => v) => {
    const row = setting(id)
    return row && <Was value={row.before ? name(row.before) : 'empty'} />
  }
  /** What is shown for a field: from the change where it has it. */
  const from = (id: string) => (setting(id) ? next : doc)
  const persona = setting('persona')
  const globals = new Map(rows.flatMap((r) => (r.kind === 'transition' && !r.from ? [[r.id, r] as const] : [])))
  const goesTo = (e: Edge | undefined) => e && `Goes to ${humanize(e.target)}`
  return (
    <>
    <fieldset className="lock-set ag-set" disabled={locked} ref={root}>
      <div>
        <label className="lbl" htmlFor="ag-name">Name</label>
        <input id="ag-name" {...field('name')} value={from('name').name} onChange={(e) => update(agentId, (d) => (d.name = e.target.value), 'ag-name')} />
        {was('name')}
      </div>
      <div>
        <div className="lbl-row">
          <label className="lbl" htmlFor="ag-persona">Persona</label>
          <Hint text="Who the agent is and how it speaks. It applies to every step." />
        </div>
        {persona ? <div id="ag-persona" className="in proposed text" data-proposed><EditText before={persona.before} after={persona.after} whole /></div> : <textarea id="ag-persona" className="in" rows={Math.min(14, Math.max(4, Math.ceil(doc.persona.length / 44) + 1))} value={doc.persona} onChange={(e) => update(agentId, (d) => (d.persona = e.target.value), 'ag-persona')} />}
      </div>
      <div>
        <label className="lbl" htmlFor="ag-voice">Voice</label>
        <div className="row" style={{ gap: 6 }}>
          <select id="ag-voice" {...field('voice_id')} value={from('voice_id').voice_id} onChange={(e) => update(agentId, (d) => (d.voice_id = e.target.value))}>
            {!VOICES.some((v) => v.id === from('voice_id').voice_id) && <option value={from('voice_id').voice_id}>Custom ({from('voice_id').voice_id.slice(0, 6)}…)</option>}
            {VOICES.map((v) => (
              <option key={v.id} value={v.id}>{v.label.replace(' · ', ', ')}</option>
            ))}
          </select>
        </div>
        {was('voice_id')}
      </div>
      <div className="grid2">
        <div>
          <label className="lbl" htmlFor="ag-model">Model</label>
          <select id="ag-model" {...field('model')} value={from('model').model} onChange={(e) => update(agentId, (d) => (d.model = e.target.value))}>
            {!MODELS.includes(from('model').model) && <option value={from('model').model}>{modelName(from('model').model)}</option>}
            {MODELS.map((m) => (
              <option key={m} value={m}>{modelName(m)}</option>
            ))}
          </select>
          {was('model', modelName)}
        </div>
        <div>
          <label className="lbl" htmlFor="ag-start">Start step</label>
          <select id="ag-start" {...field('initial_node')} value={from('initial_node').initial_node} onChange={(e) => update(agentId, (d) => (d.initial_node = e.target.value))}>
            {!from('initial_node').nodes.some((n) => n.name === from('initial_node').initial_node) && <option value={from('initial_node').initial_node}>None picked</option>}
            {from('initial_node').nodes.map((n) => (
              <option key={n.name} value={n.name}>{humanize(n.name)}</option>
            ))}
          </select>
          {was('initial_node', humanize)}
        </div>
      </div>
      {/* Incoming agents learn everything by asking: they have no details known before the call. */}
      {isOutgoing(doc) && <KnownDetails agentId={agentId} edits={rows} />}
      <div>
        <div className="lbl-row">
          <span className="lbl">Global transitions</span>
          <Hint text="The agent can take these from any step, for things a caller may ask at any time, like speaking to a person." />
        </div>
        <div className="col" style={{ gap: 8 }}>
          {doc.global_edges.length === 0 && !doc.nodes.length && <div className="muted small">Add a step first. A global transition goes to a step.</div>}
          {doc.global_edges.map((g) =>
            globals.has(g.id) ? (
              <ProposedItem key={g.id} edit={globals.get(g.id)!} note={goesTo(next.global_edges.find((e) => e.id === g.id))} />
            ) : openGlobal === g.id ? (
              <div key={g.id} className="tr-open">
                <TransitionEditor key={g.id} agentId={agentId} source="" id={g.id} global />
              </div>
            ) : (
              <TransitionRow
                key={g.id}
                e={g}
                onHover={(on) => !openGlobal && setHoverGlobal(on ? g.id : null)}
                onClick={() => openGlobalTransition(agentId, g.id)}
              />
            ),
          )}
          {[...globals.values()].filter((r) => r.change === 'added').map((r) => <ProposedItem key={r.id} edit={r} note={goesTo(next.global_edges.find((e) => e.id === r.id))} />)}
        </div>
        {/* A global transition needs a step to go to: with none yet, there's nothing to add. */}
        {doc.nodes.length > 0 && <button
          className="link"
          onClick={() => {
            let id = ''
            update(agentId, (d) => {
              const e = newEdge(d, null, 'any_to')
              id = e.id
              d.global_edges.push(e)
            })
            openGlobalTransition(agentId, id)
          }}
        >
          + Add a global transition
        </button>}
      </div>
    </fieldset>
    {/* Read-only, so it stays open to look at and copy while a call locks editing. */}
    <AgentJson agentId={agentId} />
    </>
  )
}

/**
 * An outgoing agent's details known before the call (its call inputs): one row per detail with its label, its
 * {{token}} and ✕. Removing one that instructions still use says where first.
 */
function KnownDetails({ agentId, edits }: { agentId: string; /** Of a proposed change. */ edits: AgentEdit[] }) {
  const doc = useStore((s) => s.agents[agentId]?.draft)
  const update = useStore((s) => s.update)
  const [adding, setAdding] = useState(false)
  const [label, setLabel] = useState('')
  const [removing, setRemoving] = useState<string | null>(null)
  if (!doc) return null
  const key = toKey(label)
  const clash = key && doc.inputs.some((x) => x.name === key) ? `${humanize(key)} is already a detail.` : null
  const problem = clash ?? (key ? tooLong(key) : null)
  const remove = (name: string) => {
    update(agentId, (d) => (d.inputs = d.inputs.filter((x) => x.name !== name)))
    setRemoving(null)
  }
  const add = () => {
    if (!key || problem) return
    update(agentId, (d) => d.inputs.push({ name: key, label: label.trim(), description: null, required: true }))
    setLabel('')
    setAdding(false)
  }
  const changed = new Map(edits.flatMap((r) => (r.kind === 'input' ? [[r.id, r] as const] : [])))
  const example = doc.inputs[0]?.name ?? 'patient_name'
  return (
    <div>
      <div className="lbl-row">
        <span className="lbl">Known before the call</span>
        <Hint text={`What the agent knows about the person when the call starts. Use a detail in any instruction, like {{${example}}}.`} />
      </div>
      <div className="known">
        {doc.inputs.map((inp) => {
          const edit = changed.get(inp.name)
          if (edit) return <ProposedItem key={inp.name} edit={edit} />
          const used = removing === inp.name ? usesDetail(doc, inp.name) : []
          return (
            <div key={inp.name} className="known-row-wrap">
              <div className="known-row">
                <span className="grow" title={inp.description ?? undefined}>{inp.label || humanize(inp.name)}</span>
                <code className="tok">{`{{${inp.name}}}`}</code>
                <IconBtn label={`Remove ${inp.label || humanize(inp.name)}`} onClick={() => (usesDetail(doc, inp.name).length ? setRemoving(inp.name) : remove(inp.name))}>
                  <XIcon />
                </IconBtn>
              </div>
              {used.length > 0 && (
                <div className="known-warn" role="alert">
                  <span>
                    {used.join(', ')} still {used.length === 1 ? 'uses' : 'use'} <code className="tok">{`{{${inp.name}}}`}</code>. Without it, they can’t run.
                  </span>
                  <span className="row" style={{ gap: 10 }}>
                    <button className="link muted" onClick={() => setRemoving(null)}>Keep</button>
                    <button className="btn sm danger" onClick={() => remove(inp.name)}>Remove detail</button>
                  </span>
                </div>
              )}
            </div>
          )
        })}
        {[...changed.values()].filter((r) => r.change === 'added').map((r) => <ProposedItem key={r.id} edit={r} />)}
        {adding ? (
          <div className="known-add">
            <input
              className="in"
              autoFocus
              aria-label="Detail name"
              placeholder="Like Insurance member ID"
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') add()
                if (e.key === 'Escape') {
                  e.stopPropagation()
                  setAdding(false)
                  setLabel('')
                }
              }}
            />
            <div className="row" style={{ gap: 8 }}>
              <span className="muted small grow">{problem ? <span className="err-text">{problem}</span> : key && <code className="tok">{`{{${key}}}`}</code>}</span>
              <button className="link muted" onClick={() => { setAdding(false); setLabel('') }}>Cancel</button>
              <button className="btn sm" disabled={!key || !!problem} onClick={add}>Add detail</button>
            </div>
          </div>
        ) : (
          <button className="link known-more" onClick={() => setAdding(true)}>+ Add a detail</button>
        )}
      </div>
    </div>
  )
}

/** The whole agent as JSON, globals and inputs included: read-only, to look at and copy. Collapsed by default. */
function AgentJson({ agentId }: { agentId: string }) {
  const doc = useStore((s) => s.agents[agentId]?.draft)
  const [open, setOpen] = useState(false)
  if (!doc) return null
  // The draft exactly as the backend stores it: ids and meta included.
  const text = JSON.stringify(doc, null, 2)
  return (
    <div className="col ag-json" style={{ gap: 10 }}>
      <button className="link muted" style={{ alignSelf: 'flex-start' }} aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? <ChevronDownSmIcon /> : <ChevronRightIcon />} Agent JSON
      </button>
      {open && (
        <>
          <pre className="code-area code-view agent-json" aria-label="Agent JSON" tabIndex={0}>{text}</pre>
          <div className="row end">
            <button
              className="btn2 sm"
              onClick={() =>
                navigator.clipboard
                  .writeText(text)
                  .then(() => useStore.getState().flashToast('Copied the agent JSON.'))
                  .catch(() => useStore.getState().flashToast("Couldn't copy. Select the text instead."))
              }
            >
              Copy JSON
            </button>
          </div>
        </>
      )}
    </div>
  )
}
