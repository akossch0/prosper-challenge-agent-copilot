import { useEffect, useRef, useState } from 'react'
import { connectSteps, deleteStep } from '../commands'
import { endsCall, findStep, humanize, renameStep, toolClash, toProblems } from '../logic'
import { openTools, openTransition, revealOnGraph } from '../nav'
import { useLock, useStore } from '../store'
import type { AgentDoc } from '../types'
import { CommitInput } from '../ui/CommitInput'
import { Hint } from '../ui/Hint'
import { IconBtn } from '../ui/IconBtn'
import {
  BracesIcon,
  CheckIcon,
  ChevronDownSmIcon,
  ChevronRightIcon,
  LocateIcon,
  PencilIcon,
  PlusIcon,
  TrashIcon,
  WarnIcon,
  XIcon,
} from '../ui/Icons'
import { Section, Toggle, useSection } from '../ui/Section'
import { TransitionRow } from './TransitionPanel'

const INSTRUCTIONS_PLACEHOLDER = 'Describe what this step should do.'

function useDoc(agentId: string) {
  return useStore((s) => s.agents[agentId]?.draft)
}

/** The "+" on Transitions asks where the new one goes first, so no arrow appears that nobody asked for. */
function AddTransition({ doc, name, onPick, onCancel }: { doc: AgentDoc; name: string; onPick: (target: string) => void; onCancel: () => void }) {
  const setOpen = (v: boolean) => !v && onCancel()
  // Other steps first, in graph order; the step itself last (a transition that stays, like a retry).
  const targets = [...doc.nodes.filter((n) => n.name !== name), ...doc.nodes.filter((n) => n.name === name)]
  return (
    <div className="row add-tr" style={{ gap: 8, alignItems: 'center', marginTop: 8 }}>
      <span className="muted small">Goes to</span>
      <select
        className="in sm"
        aria-label="New transition goes to"
        autoFocus
        value=""
        onChange={(e) => {
          if (!e.target.value) return
          setOpen(false)
          onPick(e.target.value)
        }}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            e.stopPropagation()
            setOpen(false)
          }
        }}
      >
        <option value="">Choose a step…</option>
        {targets.map((n) => (
          <option key={n.name} value={n.name}>
            {n.name === name ? `${humanize(n.name)} (stays here)` : humanize(n.name)}
          </option>
        ))}
      </select>
      <button className="link muted" onClick={() => setOpen(false)}>
        Cancel
      </button>
    </div>
  )
}

function Instructions({ agentId, name }: { agentId: string; name: string }) {
  const doc = useDoc(agentId)!
  const update = useStore((s) => s.update)
  const st = findStep(doc, name)!
  const msgs = st.task_messages.length ? st.task_messages : [{ role: 'developer', content: '' }]
  return (
    <Section
      id="step.instructions"
      title="Instructions"
      initial
      summary={st.task_messages[0]?.content}
      action={
        <IconBtn label="Add an instruction" tone="add" onClick={() => update(agentId, (d) => findStep(d, name)!.task_messages.push({ role: 'developer', content: '' }))}>
          <PlusIcon />
        </IconBtn>
      }
    >
      <div className="col" style={{ gap: 8 }}>
        {msgs.map((m, i) => (
          <div key={i} className="rel">
            <textarea
              aria-label={`Instruction ${i + 1}`}
              className="in nodrag"
              rows={3}
              placeholder={INSTRUCTIONS_PLACEHOLDER}
              value={m.content}
              onChange={(e) =>
                update(agentId, (d) => {
                  const s = findStep(d, name)!
                  if (!s.task_messages[i]) s.task_messages[i] = { role: 'developer', content: '' }
                  s.task_messages[i].content = e.target.value
                }, `tm:${name}:${i}`)
              }
            />
            {st.task_messages.length > 1 && (
              <button className="icon-btn corner" aria-label="Remove instruction" title="Remove instruction" onClick={() => update(agentId, (d) => findStep(d, name)!.task_messages.splice(i, 1))}>
                <XIcon />
              </button>
            )}
          </div>
        ))}
      </div>
    </Section>
  )
}

function TransitionsSection({ agentId, name }: { agentId: string; name: string }) {
  const doc = useDoc(agentId)!
  const st = findStep(doc, name)!
  const [adding, setAdding] = useState(false)
  // Nothing comes after a step that ends the call, so there is nothing to add.
  const ends = endsCall(st)
  return (
    <Section
      id="step.transitions"
      title="Transitions"
      initial={false}
      summary={st.edges.map((e) => humanize(e.function)).join(', ')}
      action={
        !ends && (
          <IconBtn label="Add a transition" tone="add" onClick={() => setAdding(true)}>
            <PlusIcon />
          </IconBtn>
        )
      }
    >
      <div className="col" style={{ gap: 8 }}>
        {st.edges.length === 0 && <div className="muted small">{ends ? 'Ends the call here.' : 'None yet.'}</div>}
        {st.edges.map((e) => (
          <TransitionRow key={e.id} e={e} onClick={() => openTransition(agentId, name, e.id)} />
        ))}
        {adding && !ends && (
          <AddTransition
            key={name}
            doc={doc}
            name={name}
            onCancel={() => setAdding(false)}
            onPick={(target) => {
              setAdding(false)
              connectSteps(agentId, name, target)
            }}
          />
        )}
      </div>
    </Section>
  )
}

/** Every tool, those of the step turned on. `onPick` gets the whole new list. */
export function ToolPicks({ doc, name, onPick }: { doc: AgentDoc; name: string; onPick: (tools: string[]) => void }) {
  const tools = useStore((s) => s.tools)
  const st = findStep(doc, name)!
  // The backend's mock tools, plus any this step names that it doesn't know (validation flags those).
  const names = [...tools.map((t) => t.name), ...st.tools.filter((k) => !tools.some((t) => t.name === k))]
  return (
    <div className="tool-picks">
      {names.map((key) => {
        const on = st.tools.includes(key)
        return (
          <button
            key={key}
            className={`tool-pick ${on ? 'on' : ''}`}
            aria-pressed={on}
            title={tools.find((x) => x.name === key)?.description}
            onClick={() => {
              // A tool can't share its name with a transition of this step or a global transition.
              const clash = on ? null : toolClash(doc, name, key)
              if (clash) return useStore.getState().flashToast(`${humanize(key)} not turned on. ${clash}`)
              onPick(on ? st.tools.filter((k) => k !== key) : names.filter((k) => k === key || st.tools.includes(k)))
            }}
          >
            <span className="tool-mark" aria-hidden>{on ? <CheckIcon /> : <PlusIcon />}</span>
            {humanize(key)}
          </button>
        )
      })}
    </div>
  )
}

/** The mock tools this step may call. */
function Tools({ agentId, name }: { agentId: string; name: string }) {
  const doc = useDoc(agentId)!
  const update = useStore((s) => s.update)
  const st = findStep(doc, name)!
  return (
    <Section id="step.tools" title="Tools" initial={false} summary={st.tools.map(humanize).join(', ')}>
      <ToolPicks doc={doc} name={name} onPick={(tools) => update(agentId, (d) => void (findStep(d, name)!.tools = tools))} />
      <button className="link small" style={{ marginTop: 8 }} onClick={() => openTools(st.tools[0] ?? null)}>
        See all tools
      </button>
    </Section>
  )
}

/** Says that a row opens, and whether it is. */
const Fold = ({ open }: { open: boolean }) => <span className="brow-fold">{open ? <ChevronDownSmIcon /> : <ChevronRightIcon />}</span>

type Act = { type: 'tts_say'; text: string } | { type: 'end_conversation' }

/** Behaviour: ends the call, the agent persona (with a per-step override) and the actions before and after. */
function Behaviour({ agentId, name }: { agentId: string; name: string }) {
  const doc = useDoc(agentId)!
  const update = useStore((s) => s.update)
  const st = findStep(doc, name)!
  const overridden = st.post_actions.length > 0
  // A step that leads on can't end the call as well.
  const leadsOn = st.edges.length > 0 && !endsCall(st)
  const overriding = st.role_message != null
  const [personaOpen, setPersonaOpen] = useState(false)
  const [actsOpen, setActsOpen] = useSection('step.actions', false)
  const isStart = doc.initial_node === name
  const acts = [...st.pre_actions, ...st.post_actions] as Act[]
  const speaks = acts.some((a) => a.type === 'tts_say')
  const hangsUp = acts.some((a) => a.type === 'end_conversation')
  const actsSummary = speaks && hangsUp ? 'Speaks, hangs up' : speaks ? 'Speaks' : hangsUp ? 'Hangs up' : ''
  const edit = (k: 'pre_actions' | 'post_actions', f: (list: Act[]) => void, ck?: string) => update(agentId, (d) => f(findStep(d, name)![k] as Act[]), ck)
  return (
    <Section id="step.behaviour" title="Behaviour" initial>
      <div className="brow">
        <span className="brow-k">
          Ends the call
          {overridden && <>&nbsp;<Hint text="The actions after this step decide whether the call ends." /></>}
        </span>
        <input
          type="checkbox"
          role="switch"
          className="pswitch"
          aria-label="Ends the call"
          title={overridden ? 'Overridden: the after-step actions decide what happens next.' : leadsOn && !st.end ? 'Delete its transitions first' : undefined}
          disabled={overridden || (leadsOn && !st.end)}
          checked={st.end}
          onChange={(e) => update(agentId, (d) => (findStep(d, name)!.end = e.target.checked))}
        />
      </div>
      <div className="brow">
        <span className="brow-k">Start of the call</span>
        <input
          type="checkbox"
          role="switch"
          className="pswitch"
          aria-label="Start of the call"
          title={isStart ? 'Calls start here. Pick another start step to change it.' : 'Make calls start here'}
          disabled={isStart}
          checked={isStart}
          onChange={() => update(agentId, (d) => (d.initial_node = name))}
        />
      </div>
      <div className="brow">
        {overriding ? (
          // Its text is always open: nothing to fold.
          <span className="brow-k">Persona for this step</span>
        ) : (
          <Toggle className="brow-k brow-link" open={personaOpen} onToggle={() => setPersonaOpen(!personaOpen)}>
            Agent persona
            <Fold open={personaOpen} />
          </Toggle>
        )}
        <IconBtn
          label={overriding ? 'Use the agent persona again' : 'Change it for this step'}
          onClick={() => {
            update(agentId, (d) => (findStep(d, name)!.role_message = overriding ? null : d.persona))
            setPersonaOpen(true)
          }}
        >
          {overriding ? <XIcon /> : <PencilIcon />}
        </IconBtn>
      </div>
      {personaOpen && !overriding && <div className="persona-text open brow-body" style={{ userSelect: 'text' }}>{doc.persona}</div>}
      {overriding && (
        <div className="brow-body">
          <textarea className="in nodrag" rows={3} aria-label="Persona for this step" placeholder="Empty: the agent persona applies." value={st.role_message ?? ''} onChange={(e) => update(agentId, (d) => (findStep(d, name)!.role_message = e.target.value), `rm:${name}`)} />
        </div>
      )}
      <div className="brow">
        <Toggle className="brow-k brow-link" open={actsOpen} onToggle={() => setActsOpen(!actsOpen)}>
          Actions before and after
          <Fold open={actsOpen} />
        </Toggle>
        {!actsOpen && <span className="psec-sum">{actsSummary}</span>}
      </div>
      {actsOpen && (
        <div className="col brow-body" style={{ gap: 12 }}>
          {(['pre_actions', 'post_actions'] as const).map((k) => {
            const list = st[k] as Act[]
            return (
              <div key={k} className="col" style={{ gap: 6 }}>
                <label className="lbl" style={{ margin: 0 }}>{k === 'pre_actions' ? 'Before the step runs' : 'After the step runs'}</label>
                {list.map((a, i) => (
                  <div key={i} className="act-row">
                    {a.type === 'tts_say' ? (
                      <>
                        <span className="act-k">Say</span>
                        <input className="in sm nodrag" aria-label="What to say" placeholder="What the agent says" value={a.text} onChange={(e) => edit(k, (l) => ((l[i] as { text: string }).text = e.target.value), `act:${name}:${k}:${i}`)} />
                      </>
                    ) : (
                      <span className="act-k grow">Hang up</span>
                    )}
                    <button className="icon-btn" aria-label="Remove action" title="Remove action" onClick={() => edit(k, (l) => void l.splice(i, 1))}>
                      <XIcon />
                    </button>
                  </div>
                ))}
                <div className="row" style={{ gap: 12 }}>
                  <button className="link" onClick={() => edit(k, (l) => void l.push({ type: 'tts_say', text: 'One moment, please.' }))}>+ Add a spoken line</button>
                  {k === 'post_actions' && !leadsOn && !list.some((a) => a.type === 'end_conversation') && (
                    <button className="link" onClick={() => edit(k, (l) => void l.push({ type: 'end_conversation' }))}>+ Add a hang-up</button>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      )}
    </Section>
  )
}

/** The step's JSON, read-only, behind the braces button in the footer. */
function StepJson({ agentId, name }: { agentId: string; name: string }) {
  const doc = useDoc(agentId)!
  const st = findStep(doc, name)!
  const text = JSON.stringify(st, null, 2)
  // It opens at the bottom of the panel, where only its first lines would show.
  const box = useRef<HTMLDivElement>(null)
  // In braces: newer browsers return a promise here, and React would take it for the effect's cleanup.
  useEffect(() => {
    box.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  }, [])
  return (
    <div className="col" style={{ gap: 10 }} ref={box}>
      <pre className="code-area code-view agent-json" aria-label="Step JSON" tabIndex={0}>{text}</pre>
      <div className="row end">
        <button
          className="btn2 sm"
          onClick={() =>
            navigator.clipboard
              .writeText(text)
              .then(() => useStore.getState().flashToast('Copied the step JSON.'))
              .catch(() => useStore.getState().flashToast("Couldn't copy. Select the text instead."))
          }
        >
          Copy JSON
        </button>
      </div>
    </div>
  )
}

/** A step's problem in one plain line: the common ones by name, others with their quoted keys made readable. */
const STEP_PROBLEM: Record<string, string> = {
  unreachable_step: 'Not reachable from the start',
  dead_end: 'No way forward, and it doesn’t end the call',
  no_way_to_end: 'Stuck in a loop: no way to end the call',
  end_step_has_transitions: 'Ends the call, so its transitions are never used',
}
const plainProblem = (p: { code?: string; text: string }) => (p.code && STEP_PROBLEM[p.code]) ?? p.text.replace(/'([A-Za-z0-9_]+)'/g, (_, k: string) => humanize(k))

/** The step inspector: problem bar, name, collapsible sections, and JSON and Delete in the footer. */
export function StepPanel({ agentId, name }: { agentId: string; name: string }) {
  const doc = useDoc(agentId)
  const update = useStore((s) => s.update)
  const locked = !!useLock(agentId)
  const serverProblems = useStore((s) => s.agents[agentId]?.problems)
  const [jsonOpen, setJsonOpen] = useSection('step.json', false)
  // Focus the name right after a "+" insert.
  const [focusName] = useState(() => useStore.getState().focusStep === name)
  useEffect(() => {
    if (focusName) useStore.setState({ focusStep: null })
  }, [focusName])
  const st = doc && findStep(doc, name)
  if (!doc || !st) return null
  const probs = toProblems(serverProblems).filter((p) => p.step === name)
  return (
    <div className="panel-body pstep">
      {probs.length > 0 && (
        <div className="pwarn">
          <span className="pwarn-icon"><WarnIcon /></span>
          <span className="pwarn-text">
            {probs.map((p) => <span key={plainProblem(p)}>{plainProblem(p)}</span>)}
          </span>
          <IconBtn label="Show on graph" onClick={() => revealOnGraph(agentId, name)}>
            <LocateIcon />
          </IconBtn>
        </div>
      )}
      <fieldset className="lock-set" disabled={locked}>
        <CommitInput
          ariaLabel="Step name"
          className="ptitle"
          mono={false}
          autoFocus={focusName}
          value={humanize(st.name)}
          onCommit={(v) => {
            // Unchanged words never rename (the key may not round-trip through its plain name).
            if (v.trim() === humanize(st.name)) return null
            // The selection follows the rename in the store; the panel stays mounted, so the next click lands.
            let err: string | null = null
            update(agentId, (d) => {
              err = renameStep(d, name, v)
            })
            // The field goes back to the old name: say why, so it's still clear after focus has moved on.
            if (err) useStore.getState().flashToast(`Name not changed. ${err}`)
            else if (useStore.getState().toast?.startsWith('Name not changed')) useStore.setState({ toast: null })
            return err
          }}
        />
        <div className="psecs">
          <Instructions agentId={agentId} name={name} />
          <TransitionsSection agentId={agentId} name={name} />
          <Tools agentId={agentId} name={name} />
          <Behaviour agentId={agentId} name={name} />
        </div>
      </fieldset>
      {jsonOpen && <StepJson agentId={agentId} name={name} />}
      <div className="pfoot">
        <IconBtn label={jsonOpen ? 'Hide step JSON' : 'Step JSON'} tone={jsonOpen ? 'on' : undefined} onClick={() => setJsonOpen(!jsonOpen)}>
          <BracesIcon />
        </IconBtn>
        <IconBtn label="Delete step" tone="danger" disabled={locked} onClick={() => deleteStep(agentId, name)}>
          <TrashIcon />
        </IconBtn>
      </div>
    </div>
  )
}

