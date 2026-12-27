import { useRef, useState } from 'react'
import { ChevronRightIcon, DuplicateIcon, MoreIcon } from '../ui/Icons'
import { Dialog } from '../ui/Dialog'
import { Menu, MenuItem } from '../ui/Menu'
import { NameField } from '../ui/NameField'
import { useStore, type Direction } from '../store'
import { api, type AgentSummary } from '../api'
import { ago, plainNames, plural } from '../logic'
import { needsYou, shownName, toneOf, versionOf, type News } from '../news'
import { openChatOf, openEditor, openInvestigating } from '../nav'
import { Thumb } from './Thumb'

export const DIRECTIONS: Record<Direction, [name: string, means: string]> = {
  incoming: ['Incoming', "People call this agent. You can't change this later."],
  outgoing: ['Outgoing', "This agent calls people, about one record. You can't change this later."],
}

/** Download the agent's draft document as the backend stores it. */
async function download(agentId: string, name: string) {
  const s = useStore.getState()
  try {
    await s.flushDraft(agentId)
    const doc = await api.agentJson(agentId)
    const blob = new Blob([JSON.stringify(doc, null, 2)], { type: 'application/json' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `${name.toLowerCase().replace(/[^a-z0-9]+/g, '_')}.json`
    a.click()
    URL.revokeObjectURL(a.href)
  } catch (e) {
    s.flashToast(`Couldn't download. ${(e as Error).message}`)
  }
}

/** What to do about an agent's news, in the words of the Findings tab. */
function nextStep(id: string, news: News | null): { name: string; go: () => void } | null {
  if (!news || news.kind === 'unchecked') return null
  if (news.kind === 'finding' && news.group === 'suggested' && (!news.chat_id || news.came_back)) return { name: 'Investigate', go: () => openInvestigating(id, news) }
  const chat = news.chat_id
  if (!chat) return null
  const review = news.kind === 'change' || (news.kind === 'finding' && news.group === 'ready_to_review')
  return { name: review ? 'Review' : 'Open the chat', go: () => openChatOf(id, chat) }
}

/** An agent's news as what it is about, and the short facts beside it. Nothing new says nothing. */
function newsParts({ news, outline }: AgentSummary): string[] {
  if (!news) return outline.steps ? [] : ['No steps yet']
  if (news.kind === 'working') return [news.on === 'tests' ? 'Test calls are running' : 'The copilot is working on it']
  if (news.kind === 'unchecked') return [`${plural(news.calls, 'call')} not checked yet`]
  if (news.kind === 'finding') return [plainNames(news.title), ...(news.came_back ? ['Came back'] : []), news.of ? `${news.calls} of ${news.of} calls` : plural(news.calls, 'call')]
  return [news.first ? 'First draft' : plainNames(news.title), news.kind === 'change' ? 'Ready to review' : 'Waits for your answer']
}

function News({ r }: { r: AgentSummary }) {
  const [what, ...facts] = newsParts(r)
  if (!what) return null
  return (
    <span className={`a-news ${needsYou(r) ? 'hot' : ''}`}>
      {toneOf(r) && <i className={`a-dot ${toneOf(r)}`} />}
      <span className="ellipsis" title={what}>{what}</span>
      {facts.map((f) => <span key={f} className="a-fact">{f}</span>)}
    </span>
  )
}

/** One agent: its graph in small, its name and version, what is new, and what to do about it. The other actions appear on hover or focus. */
export function AgentRow({ id }: { id: string }) {
  const r = useStore((s) => s.list?.find((a) => a.id === id))
  const { setDialog, renameAgent } = useStore.getState()
  const [menu, setMenu] = useState(false)
  const menuAnchor = useRef<HTMLSpanElement>(null)
  const [editing, setEditing] = useState(false)
  const clickTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  if (!r) return null
  // Before the first draft is applied, the agent itself is empty: that is no problem of the draft.
  const pc = r.first_draft ? 0 : r.problem_count
  const shown = shownName(r)
  const next = nextStep(id, r.news)
  // The agent itself is still empty: its first draft is in the chat.
  const open = () => (r.first_draft && next ? next.go() : openEditor(id))
  const startRename = () => setEditing(true)
  const finishRename = (name: string | null) => {
    if (name) void renameAgent(id, name)
    setEditing(false)
  }
  return (
    <div
      className={`a-row ${menu ? 'menu-open' : ''}`}
      role="link"
      tabIndex={0}
      aria-label={`Open ${shown}`}
      onClick={() => !editing && open()}
      onKeyDown={(e) => e.key === 'Enter' && e.target === e.currentTarget && open()}
      onContextMenu={(e) => {
        e.preventDefault()
        setMenu(true)
      }}
    >
      <Thumb outline={r.outline} />
      <span className="a-text">
        <span className="a-main">
          {editing ? (
            <NameField className="sm a-rename" name={shown} onDone={finishRename} />
          ) : (
            <span
              className="strong a-name"
              title="Double-click to rename"
              onClick={(e) => {
                // Wait a beat so a double-click can rename instead of opening.
                e.stopPropagation()
                if (clickTimer.current) clearTimeout(clickTimer.current)
                clickTimer.current = setTimeout(open, 220)
              }}
              onDoubleClick={(e) => {
                e.stopPropagation()
                if (clickTimer.current) clearTimeout(clickTimer.current)
                startRename()
              }}
            >
              {shown}
            </span>
          )}
          {!!r.latest_version && <span className="muted small" title={`Last edit ${ago(Date.parse(r.updated_at))}`}>{versionOf(r)}</span>}
          {pc > 0 && <span className="pill tiny pill-warn" aria-label={plural(pc, 'problem')} title={plural(pc, 'problem')}>⚠ {pc}</span>}
        </span>
        <News r={r} />
      </span>
      <span className="a-end">
        <span className="a-actions" onClick={(e) => e.stopPropagation()}>
          <button className="icon-btn" aria-label={`Duplicate ${shown}`} title="Duplicate" onClick={() => setDialog({ kind: 'newAgent', how: 'dup', from: id })}><DuplicateIcon /></button>
          <span className="rel" ref={menuAnchor}>
            <Menu open={menu} onOpenChange={setMenu} anchor={menuAnchor} trigger={<button className="icon-btn" aria-label={`More actions for ${shown}`} title="More"><MoreIcon /></button>}>
              <MenuItem onClick={startRename}>Rename</MenuItem>
              <MenuItem onClick={() => void download(id, shown)}>Download JSON</MenuItem>
              <MenuItem danger onClick={() => setDialog({ kind: 'confirmDeleteAgent', id })}>Delete</MenuItem>
            </Menu>
          </span>
        </span>
      </span>
      {next && (
        <button
          className="btn2 sm a-next"
          onClick={(e) => {
            e.stopPropagation()
            next.go()
          }}
        >
          {next.name}
        </button>
      )}
      <span className="a-go" aria-hidden><ChevronRightIcon /></span>
    </div>
  )
}

const HOW = {
  blank: 'Empty agent',
  dup: 'Duplicate an agent',
  json: 'Import JSON',
} as const
const MAKE = { blank: 'Create agent', dup: 'Duplicate agent', json: 'Import agent' } as const

/** A new agent made by hand. With the copilot, it starts in the box on the start page. */
export function NewAgentDialog({ how, from: preset }: { how: keyof typeof HOW; from?: string }) {
  const list = useStore((s) => s.list) ?? []
  const { setDialog, createAgent } = useStore.getState()
  const recent = [...list].sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at))[0]?.id
  const [from, setFrom] = useState(preset && list.some((a) => a.id === preset) ? preset : recent)
  const [name, setName] = useState('')
  const [json, setJson] = useState('')
  const [direction, setDirection] = useState<Direction>('incoming')
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const source = list.find((a) => a.id === from)
  const fromName = source && shownName(source)
  const title = HOW[how]
  const create = async () => {
    setErr(null)
    let body: Parameters<typeof createAgent>[0]
    if (how === 'dup') {
      if (!from || !fromName) return setErr('Pick an agent to duplicate.')
      body = { mode: 'duplicate', from_agent_id: from, name: name.trim() || `${fromName} copy` }
    } else if (how === 'blank') body = { mode: 'blank', name: name.trim() || undefined, direction }
    else {
      let config: unknown
      try {
        config = JSON.parse(json)
      } catch (x) {
        return setErr(`That isn't valid JSON. ${(x as Error).message}`)
      }
      body = { mode: 'import', config, name: name.trim() || undefined }
    }
    setBusy(true)
    try {
      const id = await createAgent(body)
      setDialog(null)
      openEditor(id)
    } catch (x) {
      setErr((x as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Dialog label={title} onClose={() => setDialog(null)}>
      <h2 className="ser modal-title">{title}</h2>
      {how === 'dup' && (
        <div>
          <label className="lbl" htmlFor="na-from">Agent</label>
          <select id="na-from" className="in" value={from} onChange={(e) => setFrom(e.target.value)}>
            {list.map((a) => <option key={a.id} value={a.id}>{shownName(a)}</option>)}
          </select>
        </div>
      )}
      <div>
        <label className="lbl" htmlFor="na-name">Name</label>
        <input id="na-name" className="in" autoFocus={how !== 'json'} onKeyDown={(e) => e.key === 'Enter' && !busy && void create()} placeholder={how === 'dup' ? `${fromName ?? 'Agent'} copy` : how === 'json' ? 'Name from the JSON' : 'Untitled agent'} value={name} onChange={(e) => setName(e.target.value)} />
      </div>
      {how === 'blank' && (
        <div>
          <span className="lbl" id="na-calls">Calls</span>
          <div className="seg na-dir" role="radiogroup" aria-labelledby="na-calls">
            {(Object.keys(DIRECTIONS) as Direction[]).map((d) => (
              <button key={d} type="button" role="radio" aria-checked={direction === d} title={DIRECTIONS[d][1]} className={direction === d ? 'on' : ''} onClick={() => setDirection(d)}>{DIRECTIONS[d][0]}</button>
            ))}
          </div>
        </div>
      )}
      {how === 'json' && (
        <div>
          <label className="lbl" htmlFor="na-json">JSON</label>
          <textarea id="na-json" className="in mono" rows={7} wrap="off" value={json} onChange={(e) => setJson(e.target.value)} />
        </div>
      )}
      {err && <div className="err">{err}</div>}
      <div className="row end" style={{ gap: 8 }}>
        <button className="btn2" onClick={() => setDialog(null)}>Cancel</button>
        <button className="btn" disabled={busy} title={how === 'dup' ? 'Copies the graph, settings and test callers. Calls and versions start fresh.' : undefined} onClick={() => void create()}>{MAKE[how]}</button>
      </div>
    </Dialog>
  )
}

export function DeleteAgentDialog({ id }: { id: string }) {
  const r = useStore((s) => s.list?.find((a) => a.id === id))
  const { setDialog, deleteAgent } = useStore.getState()
  if (!r) return null
  return (
    <Dialog label="Delete agent" onClose={() => setDialog(null)}>
      <h2 className="ser modal-title">Delete {shownName(r)}?</h2>
      <p className="muted" style={{ margin: 0 }}>
        Its versions and calls are deleted too. This can't be undone.
      </p>
      <div className="row end" style={{ gap: 8 }}>
        <button className="btn2" onClick={() => setDialog(null)}>Cancel</button>
        <button className="btn danger" onClick={() => { setDialog(null); void deleteAgent(id) }}>Delete agent</button>
      </div>
    </Dialog>
  )
}
