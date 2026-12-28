// The one proposed change that is shown in place: on the graph, in the guidelines and in the agent's settings, wherever it
// has something to show. A change that arrives moves no tab; asked for (`showPreview`), its tab comes up.

import { copilotApi } from '../copilot/api'
import type { Proposal } from '../copilot/types'
import { showTab } from '../dock'
import { message } from './errors'
import type { GetState, Place, SetState, State } from './types'

type Rows = { agent: { kind: string; from?: unknown }[]; guidelines: unknown[] }

/** Where a change has something to show. A transition available from every step is edited in the settings. */
export function placesOf(edits: Rows | null | undefined): Place[] {
  if (!edits) return ['graph']
  const drawn = edits.agent.filter((r) => r.kind === 'step' || (r.kind === 'transition' && !!r.from)).length
  const all: [Place, number][] = [['graph', drawn], ['guidelines', edits.guidelines.length], ['settings', edits.agent.length - drawn]]
  return all.filter(([, n]) => n).map(([place]) => place)
}

/** The change shown in one place of an agent, if it has something to show there. One that is still empty is on the graph. */
export const previewOn = (s: State, agentId: string, place: Place) => {
  if (s.preview?.agentId !== agentId) return null
  const places = placesOf(s.preview.edits)
  return (places.length ? places.includes(place) : place === 'graph') ? s.preview : null
}

/** Whether a change is on screen in one place right now: not hidden, its tab open and in front. */
export const previewShown = (s: State, proposalId: string, place: Place) =>
  s.preview?.proposalId === proposalId && !!previewOn(s, s.preview.agentId, place) && !s.dockHidden && s.shownTabs.includes(place)

const isOpen = (p: Proposal) => p.state === 'building' || p.state === 'checking' || p.state === 'ready'

/** Changes the user hid: they don't come back by themselves. */
const hidden = new Set<string>()
let seq = 0

export const previewSlice = (set: SetState, get: GetState) => {
  const load = async (agentId: string, proposalId: string) => {
    const mine = ++seq
    try {
      const base = get().agents[agentId]?.draft
      const p = await (await copilotApi()).proposal(proposalId)
      if (mine !== seq) return
      const cur = get().copilot[agentId]?.proposals[proposalId]
      if (!p.config || !base || !cur || !isOpen(cur)) return set({ preview: null })
      const before = get().preview?.proposalId === proposalId ? get().preview : null
      const places = placesOf(p.edits)
      const firstSteps = !base.nodes.length && !!p.config.nodes.length && !before?.config.nodes.length
      // A new agent is written guidelines first.
      const firstLines = cur.state === 'building' && !before && !base.nodes.length && !p.config.nodes.length && places.includes('guidelines')
      // Each is shown once, next to the chat: the guidelines, then the graph that is made from them.
      if (firstLines && (get().dockHidden || get().shownTabs.includes('graph'))) showTab('guidelines')
      if (firstSteps && (get().dockHidden || (before && placesOf(before.edits).includes('guidelines') && get().shownTabs.includes('guidelines')))) showTab('graph')
      set({ preview: { agentId, proposalId, base, config: p.config, edits: p.edits, lines: p.lines ?? [], problems: p.problems ?? [] } })
    } catch (e) {
      if (mine === seq) get().flashToast(`Couldn't show the change. ${message(e)}`)
    }
  }

  return {
    preview: null,
    shownTabs: [],
    showPreview: async (agentId, proposalId, on) => {
      hidden.delete(proposalId)
      const place = on ?? placesOf(get().copilot[agentId]?.proposals[proposalId]?.edits)[0] ?? 'graph'
      // The settings are the agent's own editor: opened like from its button.
      if (place === 'settings') get().select({ kind: 'agent' })
      else showTab(place)
      if (get().preview?.proposalId !== proposalId) await load(agentId, proposalId)
    },
    hidePreview: () => {
      const p = get().preview
      if (p) hidden.add(p.proposalId)
      get().dropPreview()
    },
    dropPreview: () => {
      seq++
      set({ preview: null })
    },
    offerPreview: (agentId, proposalId) => {
      if (!hidden.has(proposalId)) void load(agentId, proposalId)
    },
    refreshPreview: async (agentId) => {
      const p = get().preview
      if (p?.agentId !== agentId || get().applying) return
      // The server puts the change on the stored draft: store ours first.
      await get().flushDraft(agentId)
      if (get().preview?.proposalId === p.proposalId && !get().applying) void load(agentId, p.proposalId)
    },
  } satisfies Partial<State>
}
