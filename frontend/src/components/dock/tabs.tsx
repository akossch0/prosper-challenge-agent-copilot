// What each tab is called, its icon, and what it shows. A tab's id says everything about it (dock.ts).

import type { ReactNode } from 'react'
import type { TabId } from '../../dock'
import { findStep, getEdge, humanize, stableJson } from '../../logic'
import { previewOn, useLock, useStore, type Place, type State } from '../../store'
import type { AgentDoc, Selection } from '../../types'
import { FlagIcon, FlaskIcon, GearIcon, GraphIcon, HistoryIcon, InstructionsIcon, PhoneIcon, RadarIcon, ToolsIcon, TransitionsIcon } from '../../ui/Icons'
import { CallsTab } from '../Calls'
import { Graph } from '../graph/Graph'
import { ProposedNote } from '../ProposedNote'
import { ProposedStep } from '../ProposedStep'
import { AgentSettingsPanel } from '../Settings'
import { StepPanel } from '../StepPanel'
import { TestPanel } from '../Test'
import { TransitionPanel } from '../TransitionPanel'
import { VersionsPanel } from '../VersionsPanel'
import { toLookAt } from '../../findings'
import { FindingsPanel } from './Findings'
import { ToolsPanel } from './Tools'
import { GuidelinesPanel } from './Guidelines'

/** A step or a transition, however it was named: by the selection, or by the id in a tab's id. */
type Item = { kind: 'step'; id: string; name: string } | { kind: 'edge'; id: string; source: string; name: string } | null

function itemOf(doc: AgentDoc | undefined, tab: TabId, sel: Selection): Item {
  if (!doc) return null
  if (tab === 'item') {
    if (sel?.kind === 'step') return { kind: 'step', id: findStep(doc, sel.name)?.id ?? sel.name, name: sel.name }
    const e = sel?.kind === 'edge' && !sel.global ? getEdge(doc, sel.source, sel.id) : undefined
    if (sel?.kind !== 'edge' || sel.global) return null
    return e ? { kind: 'edge', id: e.id, source: sel.source, name: e.function } : { kind: 'step', id: findStep(doc, sel.source)?.id ?? sel.source, name: sel.source }
  }
  const [kind, id] = tab.split(':')
  if (kind === 'step') {
    const st = doc.nodes.find((n) => n.id === id)
    return st ? { kind: 'step', id, name: st.name } : null
  }
  const from = doc.nodes.find((n) => n.edges.some((e) => e.id === id))
  return from ? { kind: 'edge', id, source: from.name, name: from.edges.find((e) => e.id === id)!.function } : null
}

/** The selection a kept tab stands for. */
export function selectionOf(doc: AgentDoc | undefined, tab: TabId): Selection {
  const it = itemOf(doc, tab, null)
  return !it ? null : it.kind === 'step' ? { kind: 'step', name: it.name } : { kind: 'edge', source: it.source, id: it.id }
}
/** The id the selected step or transition has as a tab of its own. */
export function keptTabOf(doc: AgentDoc | undefined, sel: Selection): TabId | null {
  const it = itemOf(doc, 'item', sel)
  return it && `${it.kind}:${it.id}`
}

const NAMES: Record<string, { name: string; icon: ReactNode }> = {
  graph: { name: 'Graph', icon: <GraphIcon /> },
  calls: { name: 'Calls', icon: <PhoneIcon /> },
  versions: { name: 'Versions', icon: <HistoryIcon /> },
  guidelines: { name: 'Guidelines', icon: <FlagIcon /> },
  findings: { name: 'Findings', icon: <RadarIcon /> },
  tools: { name: 'Tools', icon: <ToolsIcon /> },
  test: { name: 'Test', icon: <FlaskIcon /> },
  settings: { name: 'Agent settings', icon: <GearIcon /> },
}
/** What the + menu offers, in its order. Editors open from the graph. */
export const MENU: TabId[] = ['graph', 'test', 'calls', 'guidelines', 'findings', 'tools', 'settings', 'versions']
/** Whether this app still has such a tab (one that isn't an editor). */
export const isTab = (id: string) => MENU.includes(id as TabId)
export const tabName = (tab: TabId) => NAMES[tab]?.name ?? 'Step'
export const tabIcon = (tab: TabId) => NAMES[tab]?.icon

/** How many of the thing a tab lists, for its label and the menus. */
export function countOf(s: State, agentId: string, tab: TabId): number {
  if (tab === 'guidelines') return ((s.agents[agentId]?.draft.guidelines as unknown[] | undefined) ?? []).length
  if (tab === 'tools') return s.tools.length
  if (tab === 'findings') return toLookAt(s.findings[agentId])
  return 0
}

export function useTabLabel(agentId: string, tab: TabId): { name: string; icon: ReactNode; count: number } {
  const count = useStore((s) => (tab === 'findings' ? countOf(s, agentId, tab) : 0))
  const name = useStore((s) => {
    if (NAMES[tab]) return NAMES[tab].name
    const it = itemOf(s.agents[agentId]?.draft, tab, s.sel)
    return it ? humanize(it.name) : 'Deleted'
  })
  const edge = useStore((s) => !NAMES[tab] && itemOf(s.agents[agentId]?.draft, tab, s.sel)?.kind === 'edge')
  return { name, icon: NAMES[tab]?.icon ?? (edge ? <TransitionsIcon /> : <InstructionsIcon />), count }
}

/** The editor of a step or a transition: the selected one, or the one the tab was kept for. What the change on the graph
 * adds or edits is shown as proposed there, and edited in the change. */
function ItemEditor({ agentId, tab }: { agentId: string; tab: TabId }) {
  const doc = useStore((s) => s.agents[agentId]?.draft)
  const sel = useStore((s) => (tab === 'item' ? s.sel : null))
  const change = useStore((s) => previewOn(s, agentId, 'graph'))
  const it = itemOf(doc, tab, sel)
  if (!doc || !it) return <div className="panel-body muted small">This was deleted. Undo brings it back.</div>
  const step = it.kind === 'edge' ? it.source : it.name
  const theirs = change && findStep(change.config, step)
  if (!findStep(doc, step) || (theirs && stableJson(change.base.nodes.find((n) => n.id === theirs.id)) !== stableJson(theirs)))
    return <ProposedStep key={`proposed:${theirs?.id}`} agentId={agentId} name={step} />
  // Keyed by id: a rename keeps the panel, its open sections and the focus.
  if (it.kind === 'edge') return <TransitionPanel key={it.id} agentId={agentId} source={it.source} id={it.id} />
  return <StepPanel key={it.id} agentId={agentId} name={it.name} />
}

/** A tab that can show a proposed change says so in a row of its own, above what scrolls. */
function WithProposed({ agentId, place, children }: { agentId: string; place: Place; children: ReactNode }) {
  const on = useStore((s) => !!previewOn(s, agentId, place))
  return (
    <div className="dock-col">
      {on && <div className="proposed-strip" role="status"><ProposedNote /></div>}
      {children}
    </div>
  )
}

function Editing({ agentId, children }: { agentId: string; children: ReactNode }) {
  const live = useLock(agentId) === 'call'
  return (
    <div className="dock-side">
      {live && <div className="lock-note">Editing is locked until the call ends.</div>}
      {children}
    </div>
  )
}

export function TabBody({ agentId, tab }: { agentId: string; tab: TabId }) {
  const global = useStore((s) => (tab === 'settings' && s.sel?.kind === 'edge' && s.sel.global ? s.sel.id : undefined))
  switch (tab) {
    case 'graph':
      return <main className="ed-main"><Graph agentId={agentId} /></main>
    case 'calls':
      return <CallsTab agentId={agentId} />
    case 'versions':
      return <div className="dock-page"><div className="page versions-page"><h2 className="ser h2">Versions</h2><VersionsPanel agentId={agentId} /></div></div>
    case 'guidelines':
      return <WithProposed agentId={agentId} place="guidelines"><div className="dock-page"><GuidelinesPanel agentId={agentId} /></div></WithProposed>
    case 'findings':
      return <div className="dock-page"><FindingsPanel agentId={agentId} /></div>
    case 'tools':
      return <div className="dock-page"><ToolsPanel agentId={agentId} /></div>
    case 'test':
      return <div className="dock-side"><TestPanel agentId={agentId} /></div>
    case 'settings':
      return (
        <WithProposed agentId={agentId} place="settings">
          <Editing agentId={agentId}>
            <div className="panel-body"><AgentSettingsPanel agentId={agentId} openGlobal={global} /></div>
          </Editing>
        </WithProposed>
      )
    default:
      return <Editing agentId={agentId}><ItemEditor agentId={agentId} tab={tab} /></Editing>
  }
}
