import { checkTransitionName, deleteTransition } from '../commands'
import { editEdge, getEdge, humanize, retarget, toKey, tooLong } from '../logic'
import { openSettings, openStep } from '../nav'
import { useLock, useStore } from '../store'
import type { Edge } from '../types'
import { CommitInput } from '../ui/CommitInput'
import { IconBtn } from '../ui/IconBtn'
import { AsteriskIcon, BackIcon, ChevronDownSmIcon, ChevronRightIcon, PlusIcon, TrashIcon, XIcon } from '../ui/Icons'
import { Section } from '../ui/Section'

const WHEN_PLACEHOLDER = 'Describe when the agent should take this transition.'

/** A collapsed transition row: its name, then the description, the target and what it collects. */
export function TransitionRow({ e, onClick, onHover }: { e: Edge; onClick: () => void; onHover?: (on: boolean) => void }) {
  const collects = Object.keys(e.properties).map(humanize).join(', ')
  return (
    <button className="tr-row" onClick={onClick} onMouseEnter={() => onHover?.(true)} onMouseLeave={() => onHover?.(false)}>
      <span className="tr-line">
        <span className="strong tr-name">{humanize(e.function)}</span>
        <ChevronRightIcon />
      </span>
      {e.description ? <span className="muted small ellipsis">{e.description}</span> : <span className="dim small">No description yet</span>}
      <span className="small ellipsis">
        <span className="muted">Goes to </span>
        <span className="strong">{humanize(e.target)}</span>
      </span>
      {collects && (
        <span className="small ellipsis">
          <span className="muted">Collects </span>
          <span className="strong">{collects}</span>
        </span>
      )}
    </button>
  )
}

/** An opened transition: the way back names the step it leaves, then its name, When, Goes to and Collects. */
export function TransitionPanel({ agentId, source, id }: { agentId: string; source: string; id: string }) {
  const doc = useStore((s) => s.agents[agentId]?.draft)
  const update = useStore((s) => s.update)
  const locked = !!useLock(agentId)
  const e = doc && getEdge(doc, source, id)
  if (!e) return null
  return (
    <div className="panel-body pstep">
      <button className="pback" onClick={() => openStep(agentId, source)}>
        <BackIcon />
        {humanize(source)}
      </button>
      <fieldset className="lock-set" disabled={locked}>
        <div>
          <span title={e.function}>
            <CommitInput
              ariaLabel="Transition name"
              className="ptitle"
              mono={false}
              value={humanize(e.function)}
              onCommit={(v) => {
                if (v.trim() === humanize(e.function)) return null
                const r = checkTransitionName(doc, source, e, v)
                if (r && 'name' in r) update(agentId, (d) => editEdge(d, source, id, false, (x) => (x.function = r.name)))
                return r && 'error' in r ? r.error : null
              }}
            />
          </span>
        </div>
        <TransitionBody agentId={agentId} source={source} id={id} />
      </fieldset>
      <div className="pfoot">
        <IconBtn label="Delete transition" tone="danger" disabled={locked} onClick={() => deleteTransition(agentId, source, id)}>
          <TrashIcon />
        </IconBtn>
      </div>
    </div>
  )
}

/** When to take it, Goes to and Collects: the opened transition panel's sections, and agent settings' global ones. */
function TransitionBody({ agentId, source, id, global }: { agentId: string; source: string; id: string; global?: boolean }) {
  const doc = useStore((s) => s.agents[agentId]?.draft)!
  const update = useStore((s) => s.update)
  const e = getEdge(doc, source, id, global)
  if (!e) return null
  const key = `${global ? 'g' : source}:${id}`
  const set = (f: (e: Edge, list: Edge[]) => void, ck?: string) => update(agentId, (d) => editEdge(d, source, id, global, f), ck ? `${key}:${ck}` : undefined)
  const fields = Object.entries(e.properties)
  const addField = () =>
    set((x) => {
      let n = 'field'
      let i = 2
      while (x.properties[n]) n = `field_${i++}`
      x.properties[n] = { type: 'string', description: '' }
      x.required.push(n)
    })
  const target = (
    <select className="in nodrag" aria-label="Goes to" value={e.target} onChange={(ev) => update(agentId, (d) => retarget(d, source, [id], ev.target.value, global))}>
      {!doc.nodes.some((n) => n.name === e.target) && <option value={e.target}>{humanize(e.target)} (missing)</option>}
      {doc.nodes.map((n) => (
        <option key={n.name} value={n.name}>
          {humanize(n.name)}
          {n.name === source ? ' (this step)' : ''}
        </option>
      ))}
    </select>
  )
  return (
    <div className="psecs">
      <Section id="tr.when" title="When to take it" initial summary={e.description}>
        <textarea className="in nodrag" rows={2} aria-label="When to take it" placeholder={WHEN_PLACEHOLDER} value={e.description} onChange={(ev) => set((x) => (x.description = ev.target.value), 'desc')} />
      </Section>
      <section className="psec">
        <div className="psec-head tr-goes">
          <span className="psec-title">Goes to</span>
          {target}
        </div>
      </section>
      <Section
        id="tr.collects"
        title="Collects"
        initial
        summary={fields.map(([name]) => humanize(name)).join(', ')}
        action={
          <IconBtn label="Add a field" tone="add" onClick={addField}>
            <PlusIcon />
          </IconBtn>
        }
      >
        <div className="col" style={{ gap: 8 }}>
          {fields.length === 0 && <div className="muted small">Nothing yet.</div>}
          {fields.map(([name, f]) => {
            const req = e.required.includes(name)
            return (
              <div key={name} className="fcard">
                <div className="fcard-head">
                  <input
                    key={name}
                    aria-label="Field name"
                    className="fcard-name nodrag"
                    title={name}
                    defaultValue={humanize(name)}
                    onBlur={(ev) => {
                      const nv = toKey(ev.target.value)
                      if (!nv || nv === name || e.properties[nv] || tooLong(nv)) {
                        ev.target.value = humanize(name)
                        return
                      }
                      set((x) => {
                        const entries = Object.entries(x.properties).map(([k, v]) => (k === name ? [nv, v] : [k, v]))
                        x.properties = Object.fromEntries(entries)
                        x.required = x.required.map((r) => (r === name ? nv : r))
                      })
                    }}
                    onKeyDown={(ev) => ev.key === 'Enter' && (ev.target as HTMLInputElement).blur()}
                  />
                  <select
                    aria-label="Field type"
                    className="fcard-type nodrag"
                    value={f.enum ? 'choice' : f.type}
                    onChange={(ev) =>
                      set((x) => {
                        const t = ev.target.value
                        if (t === 'choice') x.properties[name] = { ...x.properties[name], type: 'string', enum: x.properties[name].enum ?? ['option_a', 'option_b'] }
                        else x.properties[name] = { type: t, description: x.properties[name].description }
                      })
                    }
                  >
                    <option value="string">Text</option>
                    <option value="number">Number</option>
                    <option value="boolean">Yes / no</option>
                    <option value="choice">Choice</option>
                  </select>
                  <IconBtn
                    label={req ? 'Required: click to make it optional' : 'Optional: click to make it required'}
                    tone={req ? 'on' : undefined}
                    onClick={() => set((x) => (x.required = req ? x.required.filter((r) => r !== name) : [...x.required, name]))}
                  >
                    <AsteriskIcon />
                  </IconBtn>
                  <IconBtn
                    label={`Remove ${humanize(name)}`}
                    onClick={() =>
                      set((x) => {
                        delete x.properties[name]
                        x.required = x.required.filter((r) => r !== name)
                      })
                    }
                  >
                    <XIcon />
                  </IconBtn>
                </div>
                <input aria-label="Field description" className="fcard-desc nodrag" placeholder="What it is" value={f.description ?? ''} onChange={(ev) => set((x) => (x.properties[name].description = ev.target.value), `fd:${name}`)} />
                {f.enum && (
                  <input
                    key={f.enum.join(', ')}
                    aria-label="Choices"
                    title="Choices, separated by commas"
                    className="fcard-desc mono nodrag"
                    defaultValue={f.enum.join(', ')}
                    onBlur={(ev) => {
                      const list = [...new Set(ev.target.value.split(',').map((s) => s.trim()).filter(Boolean))]
                      // A choice field needs at least one choice.
                      if (!list.length) {
                        ev.target.value = f.enum!.join(', ')
                        return
                      }
                      ev.target.value = list.join(', ')
                      set((x) => (x.properties[name].enum = list))
                    }}
                  />
                )}
              </div>
            )
          })}
        </div>
      </Section>
    </div>
  )
}

/** A global transition opened in agent settings: its name, then the same sections and Delete. */
export function TransitionEditor({ agentId, source, id, global }: { agentId: string; source: string; id: string; global?: boolean }) {
  const doc = useStore((s) => s.agents[agentId]?.draft)
  const update = useStore((s) => s.update)
  if (!doc) return null
  const e = getEdge(doc, source, id, global)
  if (!e) return null
  const rename = (v: string) => {
    // Unchanged words never rename (the key may not round-trip through its plain name).
    if (v.trim() === humanize(e.function)) return null
    const r = checkTransitionName(doc, global ? null : source, e, v)
    if (r && 'name' in r) update(agentId, (d) => editEdge(d, source, id, global, (x) => (x.function = r.name)))
    return r && 'error' in r ? r.error : null
  }
  return (
    <div className="tr-edit">
      <div className="tr-edit-head">
        <div className="grow"><CommitInput ariaLabel="Transition name" className="ptitle" mono={false} value={humanize(e.function)} onCommit={rename} /></div>
        <IconBtn label="Collapse transition" onClick={() => openSettings(agentId)}>
          <ChevronDownSmIcon />
        </IconBtn>
      </div>
      <TransitionBody agentId={agentId} source={source} id={id} global={global} />
      <div className="pfoot">
        <IconBtn label="Delete transition" tone="danger" onClick={() => deleteTransition(agentId, source, id, global)}>
          <TrashIcon />
        </IconBtn>
      </div>
    </div>
  )
}
