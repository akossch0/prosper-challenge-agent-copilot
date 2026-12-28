import type { ReactNode } from 'react'
import { findStep, humanize } from '../logic'
import type { AgentDoc, Edge } from '../types'
import { Section } from '../ui/Section'
import { useProposalEdit, useTyped, type Save } from './proposed'
import { ToolPicks } from './StepPanel'

/** A transition in a change: when it is taken and where it goes. */
export function ProposedTransition({ doc, source, e, save, tag }: { doc: AgentDoc; /** Null: from any step. */ source: string | null; e: Edge; save: Save; /** What the change does to it. */ tag?: ReactNode }) {
  const when = useTyped(e.description, (text) => save({ op: 'set_guard', transition: e.id, text }))
  const name = humanize(e.function)
  return (
    <div className="prop-tr" role="group" aria-label={name}>
      <span className="strong">{name}{tag}</span>
      <textarea className="in nodrag" rows={2} aria-label={`When to take ${name}`} placeholder="Describe when the agent should take this transition." {...when} />
      <label className="prop-goes">
        <span className="muted small">Goes to</span>
        <select className="in sm nodrag" aria-label={`${name} goes to`} value={doc.nodes.find((n) => n.name === e.target)?.id ?? ''} onChange={(ev) => void save({ op: 'retarget_transition', transition: e.id, target: ev.target.value })}>
          {doc.nodes.map((n) => (
            <option key={n.id} value={n.id}>
              {humanize(n.name)}
              {n.name === source ? ' (this step)' : ''}
            </option>
          ))}
        </select>
      </label>
      {!!e.requires?.length && <span className="muted small">Only after {e.requires.map((r) => humanize(r).toLowerCase()).join(' and ')} went through.</span>}
    </div>
  )
}

/** A step as the change on the graph would have it. Edits here go into the change, not into the draft. */
export function ProposedStep({ agentId, name }: { agentId: string; name: string }) {
  const edit = useProposalEdit(agentId, 'graph')
  const doc = edit?.preview.config
  const st = doc && findStep(doc, name)
  const id = st?.id ?? ''
  const save: Save = (op) => edit!.save(op)
  const text = useTyped(st?.task_messages.map((m) => m.content).join('\n\n') ?? '', (t) => save({ op: 'set_instructions', step: id, text: t }))
  if (!edit || !doc || !st) return <div className="panel-body muted small">This was deleted. Undo brings it back.</div>
  return (
    <div className="panel-body pstep">
      <span className="pill proposed-pill">Proposed, not applied</span>
      <h2 className="ser h2" style={{ margin: 0 }}>{humanize(st.name)}</h2>
      {edit.wait && <div className="muted small">{edit.wait}</div>}
      <fieldset className="lock-set" disabled={edit.off}>
        <div className="psecs">
          <Section id="prop.instructions" title="Instructions" initial summary={text.value}>
            <textarea className="in nodrag" rows={6} aria-label="Proposed instructions" placeholder="Describe what this step should do." {...text} />
          </Section>
          <Section id="prop.transitions" title="Transitions" initial summary={st.edges.map((e) => humanize(e.function)).join(', ')}>
            <div className="col" style={{ gap: 18 }}>
              {st.edges.length === 0 && <div className="muted small">Ends the call here.</div>}
              {st.edges.map((e) => <ProposedTransition key={e.id} doc={doc} source={st.name} e={e} save={save} />)}
            </div>
          </Section>
          <Section id="prop.tools" title="Tools" initial summary={st.tools.map(humanize).join(', ')}>
            <ToolPicks doc={doc} name={st.name} onPick={(tools) => void save({ op: 'set_tools', step: st.id, tools })} />
          </Section>
        </div>
      </fieldset>
    </div>
  )
}
