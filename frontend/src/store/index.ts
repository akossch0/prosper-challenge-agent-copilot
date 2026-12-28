import { useMemo } from 'react'
import { create } from 'zustand'
import type { Seed } from '../api'
import { agentsSlice } from './agents'
import { callsSlice } from './calls'
import { copilotSlice } from './copilot'
import { panelsSlice } from './panels'
import { previewSlice } from './preview'
import { refsSlice } from './refs'
import { lockReason, nextRun } from './selectors'
import type { State } from './types'
import { uiSlice } from './ui'

export { isOpenProposal, isShownWithAnother } from './copilot'
export { placesOf, previewOn, previewShown } from './preview'
export * from './selectors'
export type * from './types'

/** One store, one file per concern. A slice may read and write the others through `get` and `set`. */
export const useStore = create<State>()((set, get) => ({
  ...agentsSlice(set, get),
  ...callsSlice(set, get),
  ...uiSlice(set, get),
  ...copilotSlice(set, get),
  ...panelsSlice(set, get),
  ...previewSlice(set, get),
  ...refsSlice(set),

  init: () => {
    void (async () => {
      // The backend may still be starting (`make dev`): retry quietly before showing the error.
      for (let attempt = 0; attempt < 15; attempt++) {
        await get().loadList()
        if (!get().listError) return
        await new Promise((r) => setTimeout(r, 2000))
      }
    })()
    void get().loadRefs()
  },
}))

/** Why this agent can't be edited right now, or null. */
export const useLock = (agentId: string) => useStore((s) => lockReason(s, agentId))

/** The version a call or run started now would run on, and whether starting saves the draft as it. */
export function useNextRun(agentId: string) {
  const rec = useStore((s) => s.agents[agentId])
  return useMemo(() => nextRun(rec), [rec])
}

/** Every test caller of an agent, with those written for a change whose list was never asked for. */
export function useCallers(agentId: string): Omit<Seed, 'last_run'>[] {
  const seeds = useStore((s) => s.seeds)
  const proposals = useStore((s) => s.copilot[agentId]?.proposals)
  return useMemo(() => [...[agentId, ...Object.keys(proposals ?? {})].flatMap((key) => seeds[key] ?? []), ...Object.values(proposals ?? {}).flatMap((p) => p.new_callers ?? [])], [agentId, seeds, proposals])
}
