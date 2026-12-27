// An agent's tabs as they were left: which are open, where, how wide and which is in front. Kept in this browser, so a
// reload comes back to them. A step or transition is kept by its id: a renamed one is found, a deleted one left out.

import type { DockviewApi, SerializedDockview } from 'dockview-react'
import type { CallsAt } from '../../callScope'
import { savedKey, type TabId } from '../../dock'
import { toHash } from '../../nav'
import type { State } from '../../store'
import type { AgentDoc, Selection } from '../../types'
import { isTab, keptTabOf, selectionOf } from './tabs'

type Saved = {
  layout: SerializedDockview
  /** What was selected: a step's or transition's tab id, a global transition as `global:<id>`, or the agent. */
  sel: string | null
  calls?: CallsAt
  hash: string
}

const read = (agentId: string): Saved | null => {
  try {
    const s = JSON.parse(localStorage.getItem(savedKey(agentId)) ?? 'null') as Saved | null
    return s?.layout?.grid && s.layout.panels ? s : null
  } catch {
    return null
  }
}

const selId = (doc: AgentDoc | undefined, sel: Selection) =>
  sel?.kind === 'agent' ? 'agent' : sel?.kind === 'edge' && sel.global ? `global:${sel.id}` : keptTabOf(doc, sel)

function selOf(doc: AgentDoc, id: string | null): Selection {
  if (!id) return null
  if (id === 'agent') return { kind: 'agent' }
  if (!id.startsWith('global:')) return selectionOf(doc, id as TabId)
  const global = id.slice('global:'.length)
  return doc.global_edges.some((e) => e.id === global) ? { kind: 'edge', source: '', id: global, global: true } : { kind: 'agent' }
}

export function saveTabs(api: DockviewApi, agentId: string, s: State) {
  const doc = s.agents[agentId]?.draft
  if (!doc) return
  const saved: Saved = { layout: api.toJSON(), sel: selId(doc, s.sel), calls: s.callsAt[agentId], hash: toHash(s.route) }
  try {
    localStorage.setItem(savedKey(agentId), JSON.stringify(saved))
  } catch {
    // Private mode, or full: the tabs last for this visit.
  }
}

/** Put the tabs back. What was selected and where Calls was come with them. Null when there is nothing to put back. */
export function restoreTabs(api: DockviewApi, agentId: string, doc: AgentDoc): { sel: Selection; calls?: CallsAt } | null {
  const saved = read(agentId)
  if (!saved) return null
  const sel = selOf(doc, saved.sel)
  try {
    api.fromJSON(saved.layout)
    const had = api.panels.length
    for (const p of [...api.panels]) {
      const id = p.id as TabId
      const there = id === 'item' ? !!sel && sel.kind !== 'agent' && !(sel.kind === 'edge' && sel.global) : id.includes(':') ? !!selectionOf(doc, id) : isTab(id)
      if (!there) p.api.close()
    }
    // Everything it had is gone: start as new. Closing every tab by hand is a choice, and stays.
    if (had && !api.panels.length) return null
    return { sel, calls: saved.calls }
  } catch {
    // Saved by another version of the app.
    api.clear()
    return null
  }
}
