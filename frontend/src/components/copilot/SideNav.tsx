import { useMemo, useState } from 'react'
import type { Chat } from '../../copilot/types'
import { openFindings, openGuidelines } from '../../nav'
import { useStore } from '../../store'
import { FlagIcon, PanelLeftIcon, PlusIcon, RadarIcon, SearchIcon, TrashIcon } from '../../ui/Icons'
import { countOf } from '../dock/tabs'
import { ChatState } from './CopilotPanel'

const DAY = 86_400_000
/** Today, this week, or earlier, by the last thing that happened in it. */
function when(c: Chat): string {
  const midnight = new Date().setHours(0, 0, 0, 0)
  const at = Date.parse(c.updated_at)
  return at >= midnight ? 'Today' : at >= midnight - 6 * DAY ? 'This week' : 'Earlier'
}

/** The side panel: a new chat, what the agent must do and what goes wrong, and this agent's chats. */
export function SideNav({ agentId, width, onClose }: { agentId: string; width: number; onClose: () => void }) {
  const c = useStore((s) => s.copilot[agentId])
  const hasChats = Object.keys(c?.chats ?? {}).length > 0
  const findings = useStore((s) => countOf(s, agentId, 'findings'))
  const [query, setQuery] = useState<string | null>(null)
  const proposals = useMemo(() => Object.values(c?.proposals ?? {}), [c?.proposals])
  const groups = useMemo(() => {
    const q = query?.trim().toLowerCase()
    const chats = Object.values(c?.chats ?? {}).filter((x) => !q || x.title.toLowerCase().includes(q)).sort((a, b) => b.updated_at.localeCompare(a.updated_at))
    const out = new Map<string, Chat[]>()
    for (const x of chats) out.set(when(x), [...(out.get(when(x)) ?? []), x])
    return [...out]
  }, [c?.chats, query])
  const s = useStore.getState()
  return (
    <nav className="sn" style={{ width }} aria-label="Copilot side panel">
      <button className="icon-btn sn-close" aria-label="Close side panel" title="Close side panel" onClick={onClose}><PanelLeftIcon /></button>
      <button className="sn-item" onClick={() => s.openChat(agentId, null)}><PlusIcon />New chat</button>
      {hasChats && <button className="sn-item" aria-pressed={query !== null} onClick={() => setQuery(query === null ? '' : null)}><SearchIcon />Search</button>}
      <button className="sn-item" onClick={openGuidelines}><FlagIcon />Guidelines</button>
      <button className="sn-item" onClick={openFindings}><RadarIcon />Findings{findings > 0 && <span className="sn-count">{findings}</span>}</button>
      {query !== null && <input className="in sm" type="search" autoFocus aria-label="Search chats" placeholder="Search chats" value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => e.key === 'Escape' && (e.stopPropagation(), setQuery(null))} />}
      <div className="sn-chats">
        {groups.map(([name, chats]) => (
          <div key={name} role="group" aria-label={name}>
            <span className="sn-lbl">{name}</span>
            {chats.map((x) => (
              <div key={x.id} className={`cp-chat ${x.id === c?.openChat ? 'on' : ''}`}>
                <button className="cp-chat-open" title={x.title} onClick={() => s.openChat(agentId, x.id)}>
                  <span className="ellipsis">{x.title}</span>
                  <ChatState chat={x} proposals={proposals} />
                </button>
                <button className="icon-btn" aria-label={`Delete ${x.title}`} title="Delete chat" onClick={() => void s.deleteChat(agentId, x.id)}><TrashIcon /></button>
              </div>
            ))}
          </div>
        ))}
        {!groups.length && hasChats && <span className="muted tiny-text sn-lbl">No chat matches.</span>}
      </div>
    </nav>
  )
}
