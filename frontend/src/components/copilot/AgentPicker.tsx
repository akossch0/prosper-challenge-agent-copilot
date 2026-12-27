import { nameNow, newsLine, shownName, toneOf } from '../../news'
import { openInBox, openStart } from '../../nav'
import { useStore } from '../../store'
import { CheckIcon, ChevronDownIcon } from '../../ui/Icons'
import { Popover } from '../../ui/Popover'

/** Which agent the box is about, `null` for a new one. Picking another opens it with what is typed. */
export function AgentPicker({ agentId, side }: { agentId: string | null; side: 'top' | 'bottom' }) {
  const list = useStore((s) => s.list) ?? []
  const agent = list.find((a) => a.id === agentId)
  const draftName = useStore((s) => (agentId ? s.agents[agentId]?.draft.name : undefined))
  const name = draftName ? nameNow(draftName, agent) : agent ? shownName(agent) : 'New agent'
  return (
    <Popover
      label="Agent"
      className="popover cp-agents"
      side={side}
      offset={6}
      onOpen={() => void useStore.getState().loadList()}
      trigger={
        <button className="cp-pick" aria-label={`Agent: ${name}`} title="Which agent this is about">
          <span className="ellipsis">{name}</span>
          <ChevronDownIcon />
        </button>
      }
    >
      {(close) => {
        const pick = (go: () => void) => () => {
          close()
          go()
        }
        // As the model picker next to it: names, and a check on the one that is picked. A dot only where something is new.
        return (
          <>
            <button className="menu-item" aria-pressed={!agentId} onClick={pick(() => agentId && openStart(agentId))}><span className="grow">New agent</span>{!agentId && <CheckIcon />}</button>
            {list.length > 0 && <hr />}
            {list.map((a) => (
              <button key={a.id} className="menu-item" title={newsLine(a)} aria-pressed={a.id === agentId} onClick={pick(() => a.id !== agentId && openInBox(a.id, agentId))}>
                <span className="ellipsis">{shownName(a)}</span>
                {toneOf(a) && <i className={`a-dot ${toneOf(a)}`} />}
                <span className="grow" />
                {a.id === agentId && <CheckIcon />}
              </button>
            ))}
          </>
        )
      }}
    </Popover>
  )
}
