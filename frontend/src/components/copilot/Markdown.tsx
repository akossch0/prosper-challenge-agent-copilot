import { createContext, memo, useContext, type ReactNode } from 'react'
import { tableOf } from '../../copilot/table'
import { findStep, humanize, plainNames } from '../../logic'
import { openCall, openStep } from '../../nav'
import { useStore } from '../../store'

/** The stored call a word names: its whole id, or just its number ("099"). */
function callNamed(word: string, agentId: string): string | null {
  if (/^[a-z][a-z_]*-\d{3}$/.test(word)) return word
  if (!/^\d{3}$/.test(word)) return null
  return useStore.getState().calls[agentId]?.find((c) => c.id.endsWith(`-${word}`))?.id ?? null
}

const isStep = (name: string, agentId: string) => {
  const doc = useStore.getState().agents[agentId]?.draft
  return !!doc && !!findStep(doc, name)
}

/** While an answer flows in, each word is an element of its own: it fades in when it is added, and not again. */
const Flowing = createContext(false)
function Words({ children }: { children: string }) {
  if (!useContext(Flowing)) return children
  return children.split(/(?<=\s)(?=\S)/).map((w, i) => <span key={i} className="flow">{w}</span>)
}

/** Bold, italics, code, links, and calls, which open. */
function inline(text: string, agentId: string): ReactNode[] {
  const out: ReactNode[] = []
  const re = /\*\*(.+?)\*\*|`([^`]+)`|\*([^*\s][^*]*)\*|\[([^\]]+)\]\((https?:[^)\s]+)\)|\b([a-z][a-z_]*-\d{3}|(?<=\bcalls? )\d{3})\b/g
  let at = 0
  for (const m of text.matchAll(re)) {
    if (m.index > at) out.push(<Words key={`t${at}`}>{plainNames(text.slice(at, m.index))}</Words>)
    const key = m.index
    const word = m[6] ?? m[2]
    const call = word ? callNamed(word, agentId) : null
    if (call) out.push(<button key={key} className="cp-ref flow" title={call} onClick={() => openCall(agentId, call)}>{word}</button>)
    else if (m[6]) out.push(m[6])
    else if (m[1]) out.push(<strong key={key}>{inline(m[1], agentId)}</strong>)
    else if (m[2] && (m[2].includes('_') ? /^[a-z0-9_]+$/.test(m[2]) : isStep(m[2], agentId))) {
      // A name from the agent: its steps open, the rest reads as a name.
      const name = m[2]
      out.push(isStep(name, agentId) ? <button key={key} className="cp-ref flow" onClick={() => openStep(agentId, name)}>{humanize(name)}</button> : <strong key={key} className="flow">{humanize(name)}</strong>)
    } else if (m[2]) out.push(<code key={key} className="flow">{m[2]}</code>)
    else if (m[3]) out.push(<em key={key}><Words>{plainNames(m[3])}</Words></em>)
    else out.push(<a key={key} className="flow" href={m[5]} target="_blank" rel="noreferrer">{m[4]}</a>)
    at = m.index + m[0].length
  }
  if (at < text.length) out.push(<Words key={`t${at}`}>{plainNames(text.slice(at))}</Words>)
  return out
}

/** One paragraph, list, table, heading or code block. Memoised: while a message streams only its last block is new. `known`: the calls are loaded, so their numbers become links. */
const Block = memo(function Block({ src, agentId, known }: { src: string; agentId: string; known: boolean }) {
  if (src.startsWith('```')) return <pre>{src.replace(/^```.*\n?/, '').replace(/\n?```\s*$/, '')}</pre>
  const lines = src.split('\n')
  const head = /^#{1,6}\s+(.*)$/.exec(lines[0])
  if (head) return <><p><strong>{inline(head[1], agentId)}</strong></p>{lines.length > 1 && <Block src={lines.slice(1).join('\n')} agentId={agentId} known={known} />}</>
  const table = tableOf(lines)
  if (table) {
    return (
      <table>
        <thead><tr>{table.head.map((t, i) => <th key={i}>{inline(t, agentId)}</th>)}</tr></thead>
        <tbody>{table.rows.map((r, i) => <tr key={i} className="flow">{r.map((t, j) => <td key={j}>{inline(t, agentId)}</td>)}</tr>)}</tbody>
      </table>
    )
  }
  const bullet = /^\s*[-*]\s+/
  const number = /^\s*\d+[.)]\s+/
  for (const [mark, Tag] of [[bullet, 'ul'], [number, 'ol']] as const) {
    const first = lines.findIndex((l) => mark.test(l))
    if (first < 0) continue
    const items: string[] = []
    // A line without its own mark continues the item above it.
    for (const l of lines.slice(first)) mark.test(l) ? items.push(l.replace(mark, '')) : (items[items.length - 1] += ` ${l.trim()}`)
    return <>{first > 0 && <p key="p">{inline(lines.slice(0, first).join(' '), agentId)}</p>}<Tag>{items.map((t, i) => <li key={i}>{inline(t, agentId)}</li>)}</Tag></>
  }
  return <><p key="p">{inline(src, agentId)}</p></>
})

/** Blank lines separate blocks, except inside a code fence. */
function blocks(text: string): string[] {
  const out: string[] = []
  let cur: string[] = []
  let fence = false
  const push = () => {
    if (cur.length) out.push(cur.join('\n'))
    cur = []
  }
  for (const l of text.split('\n')) {
    if (l.startsWith('```')) {
      if (!fence) push()
      cur.push(l)
      if (fence) push()
      fence = !fence
    } else if (!fence && !l.trim()) push()
    else cur.push(l)
  }
  push()
  return out
}

/** A change's id means nothing to anybody, and its card is right there. */
const withoutIds = (text: string) => text.replace(/\b[A-Z]\w+ proposal: `?p_[0-9a-f]{6,}`?\.?/g, '').replace(/\s*\(`?p_[0-9a-f]{6,}`?\)/g, '').replace(/`?\bp_[0-9a-f]{6,}`?/g, 'the change')

/** The little markdown a copilot message uses. */
export const Markdown = memo(function Markdown({ text, agentId, flowing = false }: { text: string; agentId: string; /** It is coming in. */ flowing?: boolean }) {
  const known = useStore((s) => !!s.calls[agentId])
  return (
    <Flowing.Provider value={flowing}>
      <div className={`cp-md ${flowing ? 'flowing' : ''}`}>{blocks(withoutIds(text)).map((b, i) => <Block key={i} src={b} agentId={agentId} known={known} />)}</div>
    </Flowing.Provider>
  )
})
