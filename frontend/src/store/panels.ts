// What the Guidelines and Findings tabs show: read from the backend, which works both out.

import { api } from '../api'
import type { FindingsPage, GuidelineLine } from '../copilot/types'
import { message } from './errors'
import type { GetState, SetState, State } from './types'

export const panelsSlice = (set: SetState, get: GetState) =>
  ({
    guidelines: {},
    findings: {},
    notes: {},
    checking: null,
    loadGuidelines: async (id) => {
      try {
        // About the draft as it is on screen.
        await get().flushDraft(id)
        const { lines } = await api.guidelines(id)
        set({ guidelines: { ...get().guidelines, [id]: lines as GuidelineLine[] } })
      } catch (e) {
        get().flashToast(`Couldn't check the guidelines. ${message(e)}`)
      }
    },
    loadNotes: async (id) => {
      try {
        const rows = await api.notes(id)
        set({ notes: { ...get().notes, [id]: rows } })
      } catch (e) {
        get().flashToast(`Couldn't load the notes. ${message(e)}`)
      }
    },
    addNote: async (id, { title, text }) => {
      try {
        const n = await api.addNote(id, { title, text })
        set({ notes: { ...get().notes, [id]: [...(get().notes[id] ?? []), n] } })
        return n
      } catch (e) {
        get().flashToast(`Couldn't add the note. ${message(e)}`)
        return null
      }
    },
    loadFindings: async (id) => {
      try {
        const page: FindingsPage = await api.findings(id)
        set({ findings: { ...get().findings, [id]: page } })
      } catch (e) {
        get().flashToast(`Couldn't load the findings. ${message(e)}`)
      }
    },
    checkCalls: async (id) => {
      set({ checking: id })
      try {
        const page = await api.checkCalls(id)
        set({ findings: { ...get().findings, [id]: page } })
      } catch (e) {
        get().flashToast(`The calls weren't checked. ${message(e)}`)
      }
      set({ checking: null })
    },
    setFinding: async (id, findingId, status) => {
      try {
        const f = await api.setFinding(findingId, status)
        get().putFinding(id, f)
        return true
      } catch (e) {
        get().flashToast(message(e))
        return false
      }
    },
    putFinding: (id, f) => {
      const page = get().findings[id]
      if (page) set({ findings: { ...get().findings, [id]: { ...page, findings: page.findings.map((x) => (x.id === f.id ? f : x)) } } })
    },
  }) satisfies Partial<State>
