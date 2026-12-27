// Reference data every agent shares: the mock tools and the mock records.

import { api } from '../api'
import type { SetState, State } from './types'

export const refsSlice = (set: SetState) =>
  ({
    tools: [],
    records: [],
    recordsFailed: false,
    loadRefs: async () => {
      // `make dev` opens the page before the backend is up (it seeds on start), so a first failure is normal.
      set({ recordsFailed: false })
      for (let attempt = 0; attempt < 15; attempt++) {
        try {
          const [tools, records] = await Promise.all([api.tools(), api.records()])
          set({ tools, records })
          return
        } catch {
          await new Promise((r) => setTimeout(r, 2000))
        }
      }
      set({ recordsFailed: true })
    },
  }) satisfies Partial<State>
