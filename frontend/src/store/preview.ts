// The one proposed change that is shown in place: on the graph, in the guidelines or in the agent's settings.
// A change that arrives is ready in its place without moving any tab; asked for (`showPreview`), its tab comes up.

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

/** Where a change is on screen right now. Null when it isn't: hidden, or its tab is closed or behind another. */
export const previewShown = (s: State, proposalId: string): Place | null =>
  s.preview?.proposalId === proposalId && !s.dockHidden && s.shownTabs.includes(s.preview.on) ? s.preview.on : null

/** The change shown in one place of an agent, if it is that one's turn. */
export const previewOn = (s: State, agentId: string, place: Place) => (s.preview?.agentId === agentId && s.preview.on === place ? s.preview : null)

const isOpen = (p: Proposal) => p.state === 'building' || p.state === 'checking' || p.state === 'ready'

/** Changes the user hid: they don't come back by themselves. */
const hidden = new Set<string>()
let seq = 0

export const previewSlice = (set: SetState, get: GetState) => {
  const load = async (agentId: string, proposalId: string, on?: Place) => {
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
      const wanted = on ?? (firstSteps ? 'graph' : before?.on)
      const place = wanted && places.includes(wanted) ? wanted : (places[0] ?? 'graph')
      // The first steps of a new agent are shown on the graph, which comes in next to the chat, once.
      if (get().dockHidden && firstSteps) get().setDockHidden(false)
      set({ preview: { agentId, proposalId, on: place, base, config: p.config, edits: p.edits, problems: p.problems ?? [] } })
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
      const now = get().preview
      if (now?.proposalId === proposalId) set({ preview: { ...now, on: place } })
      else await load(agentId, proposalId, place)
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
