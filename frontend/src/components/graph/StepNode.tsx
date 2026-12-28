import { createContext, memo, useContext } from 'react'
import type { Node, NodeProps } from '@xyflow/react'
import { addStepAfterStep, connectSteps, deleteStep, deleteTransition, insertStepOn } from '../../commands'
import { humanize, plural, type Problem } from '../../logic'
import type { EdgeLabel } from '../../layout'
import type { Mark } from '../../preview'
import { openTransition } from '../../nav'
import { MiniCrossIcon, MiniPlusIcon } from '../../ui/Icons'
import type { DragStart } from './useArrowDrag'

export type StepData = {
  id: string
  name: string
  sub: string
  isStart: boolean
  isEnd: boolean
  endOverridden: boolean
  live: boolean
  visited: boolean
  selected: boolean
  /** The target of the global transition being hovered or selected. */
  globalTarget: boolean
  /** The step under the pointer while dragging a new or redirected arrow. */
  dropTarget: boolean
  /** A step that ends the call gets no "+": nothing after it would ever be reached. */
  canAdd: boolean
  /** Editing is open (no call running): the hover × shows. */
  editable: boolean
  problems: Problem[]
  /** Nothing leads here yet: added on its own, waiting to be wired in. */
  loose: boolean
  /** A loose step's tag: NOT CONNECTED with no transitions at all, NOT REACHED once it has a way out. */
  looseTag: string
  /** Just added: grows in. */
  grow: boolean
  /** One of a first draft's steps, which come in one by one. */
  comes: boolean
  /** Said in place of its instructions while the path that breaks a guideline is shown: where it goes wrong, or what explains it. */
  note: { says: string; wrong: boolean } | null
  /** Changed by the last edit: holds the accent ('on'), then fades ('off'). */
  accent: 'on' | 'off' | null
  /** In a previewed change: what it does to this step. */
  mark: Mark | null
  /** Steps back. Beside a previewed change: not part of it, or only where one of its arrows starts or ends. 'off': not connected to the step pointed at. 'quiet': a running call hasn't been there. */
  aside: 'far' | 'near' | 'off' | 'quiet' | null
  /** One per step this one leads back up to (or its own). */
  back: BackTagData[]
}

/** The tag standing for an arrow that isn't drawn at rest. */
export type BackTagData = { target: string; labels: EdgeLabel[]; state: 'sel' | 'lit' | null; mark: Mark | null }

/** Lets a step's bottom handle start a drag that the graph draws and resolves. */
export const DragCtx = createContext<(ev: React.PointerEvent, d: DragStart) => void>(() => {})
/** The agent whose graph this is: React Flow gives a node only its own data. */
export const AgentCtx = createContext('')

/** The "+" under a step: click adds a connected step after it, drag onto a step connects the two. */
function AddHandle({ name }: { name: string }) {
  const startDrag = useContext(DragCtx)
  const agentId = useContext(AgentCtx)
  return (
    <button
      className="step-add nodrag nopan"
      aria-label={`Add a step after ${humanize(name)}`}
      title="Add a step after this. Drag onto a step to connect."
      onClick={(e) => e.stopPropagation()}
      onPointerDown={(ev) =>
        startDrag(ev, {
          onClick: () => addStepAfterStep(agentId, name),
          onDrop: (target) => connectSteps(agentId, name, target),
        })
      }
    >
      <MiniPlusIcon />
    </button>
  )
}

/** Stops a press on a small control from reaching the canvas: no selection, no pan, no drag. */
export const keep = (e: React.SyntheticEvent) => e.stopPropagation()

/** The quiet × on a step's top-right corner, on hover: deletes through the usual rules (heal, picker, Undo). */
function DeleteBadge({ name }: { name: string }) {
  const agentId = useContext(AgentCtx)
  return (
    <button
      className="step-del nodrag nopan"
      aria-label={`Delete ${humanize(name)}`}
      title="Delete step"
      onPointerDown={keep}
      onMouseDown={keep}
      onDoubleClick={keep}
      onClick={(e) => {
        e.stopPropagation()
        deleteStep(agentId, name)
      }}
    >
      <MiniCrossIcon />
    </button>
  )
}

/**
 * "↩ Ask intent" on a card: a way back up. Pointing at it draws the arrow (Graph listens for that); it does what the
 * arrow's label does. With several transitions behind it, a click selects the first, and each has its buttons on the arrow.
 */
function BackTag({ step, tag, editable }: { step: string; tag: BackTagData; editable: boolean }) {
  const agentId = useContext(AgentCtx)
  const { target, labels, state, mark } = tag
  const names = labels.map((l) => l.label).join(', ')
  const only = labels.length === 1 ? labels[0] : null
  return (
    <div className={`back-row nodrag nopan ${mark ?? ''}`} data-target={target} onClick={keep} onDoubleClick={keep}>
      <button className={`back-tag ${state ?? ''}`} title={names} aria-label={`${names}, back to ${humanize(target)}`} onClick={() => openTransition(agentId, step, labels[0].id.replace(/^old:/, ''))}>
        <span aria-hidden>↩ </span>
        {target === step ? 'Try again' : humanize(target)}
      </button>
      {editable && only && (
        <>
          <button className="edge-plus" aria-label={`Insert a step on ${only.label}`} title="Insert a step here" onClick={() => insertStepOn(agentId, step, only.id)}>
            <MiniPlusIcon />
          </button>
          <button className="edge-del" aria-label={`Delete ${only.label}`} title="Delete transition" onClick={() => deleteTransition(agentId, step, only.id)}>
            <MiniCrossIcon />
          </button>
        </>
      )}
    </div>
  )
}

export const StepNode = memo(({ data: d }: NodeProps<Node<StepData>>) => {
  // One word for each mark.
  const words = { added: 'Added', changed: 'Changed', removed: 'Removed', start: 'Start', end: 'Ends call', loose: d.looseTag[0] + d.looseTag.slice(1).toLowerCase(), replaced: 'The actions after this step replace the hang-up.' }
  // A loose step's only problem is that nothing reaches it: its tag says that instead of a count.
  const counted = d.loose ? d.problems.filter((p) => p.code !== 'unreachable_step') : d.problems
  const warn = counted.length > 0
  return (
    <div className={`step-wrap ${d.selected ? 'is-sel' : ''} ${d.grow ? 'grow' : ''} ${d.comes ? 'comes' : ''} ${d.accent ? `accent-${d.accent}` : ''}`}>
      <div className={`step ${d.selected ? 'is-sel' : ''} ${d.globalTarget || d.dropTarget ? 'is-target' : ''} ${d.live ? 'is-live' : ''} ${d.visited ? 'is-visited' : ''} ${d.loose ? 'loose' : ''} ${d.note ? (d.note.wrong ? 'is-wrong' : 'is-why') : ''} ${d.mark ?? ''} ${d.aside ?? ''} ${humanize(d.name).length > 26 ? 'long' : ''}`} title={d.problems.length ? d.problems.map((p) => p.text).join('\n') : undefined}>
        <div className="step-head">
          <span className="strong step-name">{humanize(d.name)}</span>
          <span className="step-tags">
            {d.mark && <span className={`tag mark-tag ${d.mark}`}>{words[d.mark]}</span>}
            {d.isStart && !d.live && <span className="tag end-tag start">{words.start}</span>}
            {d.live && <span className="tag live"><span className="live-dot" />LIVE</span>}
            {d.isEnd &&
              (d.endOverridden ? (
                <span className="tag off" title={words.replaced}>{words.end}</span>
              ) : (
                <span className="tag end-tag">{words.end}</span>
              ))}
            {d.loose && <span className="tag loose-tag">{words.loose}</span>}
            {warn && <span className="tag warn" aria-label={plural(counted.length, 'problem')}>⚠ {counted.length}</span>}
          </span>
        </div>
        <div key={d.note?.says} className={`step-sub ${d.note ? 'step-note' : d.sub ? '' : 'dim'}`}>{d.note?.says || d.sub || 'No instructions yet'}</div>
      </div>
      {d.back.length > 0 && (
        <div className="back-tags">
          {d.back.map((t) => <BackTag key={t.target} step={d.name} tag={t} editable={d.editable} />)}
        </div>
      )}
      {d.canAdd && <AddHandle name={d.name} />}
      {d.editable && <DeleteBadge name={d.name} />}
    </div>
  )
})
