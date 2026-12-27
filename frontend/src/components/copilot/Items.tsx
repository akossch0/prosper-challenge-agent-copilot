import { memo } from 'react'
import type { Item, TextItem, ToolItem } from '../../copilot/types'
import { useStore } from '../../store'
import { WarnIcon } from '../../ui/Icons'
import { choices } from './choices'
import { useFlow } from './flow'
import { Markdown } from './Markdown'
import { SentNote } from './Notes'

/** It asks which way to go: an answer is one click, or typed in the box below. */
function Choices({ text, options, agentId }: { text: string; options: string[]; agentId: string }) {
  return (
    <div className="col" style={{ gap: 8 }}>
      <Markdown text={text} agentId={agentId} />
      {options.map((o, i) => (
        <button key={o} className="cp-choice" onClick={() => void useStore.getState().sendChat(agentId, o)}>
          <span className="muted">{i + 1}</span>
          {o}
        </button>
      ))}
    </div>
  )
}

/** What the copilot says, as it comes in. */
function Answer({ item, agentId, last, followed }: { item: TextItem; agentId: string; last: boolean; followed: boolean }) {
  const { text, flowing } = useFlow(item.text, item.status === 'streaming', followed)
  const asked = last && !flowing && item.status === 'done' ? choices(text) : null
  if (asked) return <Choices {...asked} agentId={agentId} />
  return text ? <Markdown text={text} agentId={agentId} flowing={flowing} /> : null
}

/** The button beside it says how to go on. */
const withoutHowTo = (text: string) => text.replace(/ Send (your message again|a message) to go on\.$/, '')

export const ItemView = memo(function ItemView({ item, agentId, last, followed, onContinue }: { item: Exclude<Item, ToolItem>; agentId: string; /** Nothing came after it: its Retry still makes sense. */ last: boolean; /** Something is below it already. */ followed: boolean; onContinue: (code: string) => void }) {
  if (item.type === 'user')
    return (
      <div className="cp-user">
        {item.text}
        {item.notes?.map((n) => <SentNote key={n.id} note={n} />)}
      </div>
    )
  if (item.type === 'text') return <Answer item={item} agentId={agentId} last={last} followed={followed} />
  const stopped = item.code === 'stopped'
  return (
    <div className={`cp-notice ${item.code === 'error' ? 'bad' : ''}`}>
      {item.code === 'error' && <WarnIcon />}
      <span>{stopped ? 'Stopped by you. Nothing was changed.' : item.code === 'limit' ? 'The copilot reached its limit for one answer.' : withoutHowTo(item.text)}</span>
      {last && !stopped && <button className="btn2 sm" onClick={() => onContinue(item.code)}>{item.code === 'error' ? 'Try again' : 'Continue'}</button>}
    </div>
  )
})
