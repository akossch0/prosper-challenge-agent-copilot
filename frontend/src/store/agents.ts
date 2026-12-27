// Agents and their documents: the list, the open drafts with undo and autosave, and their versions.

import { stillIn } from '../copilot/checks'
import { api, ApiError, type Draft } from '../api'
import { clone, describeEdit, detectRename, findStep, same } from '../logic'
import type { AgentDoc, Selection, ServerProblem } from '../types'
import { message } from './errors'
import { lockReason } from './selectors'
import type { AgentRecord, GetState, SetState, State } from './types'

/** The same selection after a step rename. */
function renameSel(sel: Selection, r: { from: string; to: string }): Selection {
  if (sel?.kind === 'step' && sel.name === r.from) return { ...sel, name: r.to }
  if (sel?.kind === 'edge' && !sel.global && sel.source === r.from) return { ...sel, source: r.to }
  return sel
}

/** A selection that still points at something in this document, or the nearest thing that does. */
function repairSel(doc: AgentDoc, sel: Selection): Selection {
  if (!sel || sel.kind === 'agent') return sel
  if (sel.kind === 'step') return findStep(doc, sel.name) ? sel : null
  if (sel.global) return doc.global_edges.some((e) => e.id === sel.id) ? sel : { kind: 'agent' }
  const st = findStep(doc, sel.source)
  if (!st) return null
  return st.edges.some((e) => e.id === sel.id) ? sel : { kind: 'step', name: sel.source }
}

// ---- autosave bookkeeping (outside React state: nothing renders from it) ----
const saveTimers: Record<string, ReturnType<typeof setTimeout>> = {}
const inflight: Record<string, Promise<void>> = {}
/** The draft as the backend last stored it, per agent. */
const lastSaved: Record<string, AgentDoc> = {}
/** The draft revision our edits are based on, per agent. A save names it, so it can't overwrite somebody else's change. */
const revisions: Record<string, number> = {}
/** How often a save was refused because the draft had moved on, per agent. */
const conflicts: Record<string, number> = {}
const AUTOSAVE_MS = 500

// ---- undo coalescing: typing in one field is one undo step ----
let lastKey: string | null = null
let lastAt = 0

// ---- undo over a reload: this tab keeps the steps, and they count only for the draft they lead to ----
type Steps = Pick<AgentRecord, 'draft' | 'past' | 'future'>
const stepsKey = (id: string) => `prosper.undo.${id}`
const KEPT_STEPS = 20

/** Nothing to undo in this tab any more: the agent was put back to how it starts. */
export const forgetSteps = (id: string) => sessionStorage.removeItem(stepsKey(id))

function keepSteps({ id, draft, past, future }: AgentRecord) {
  try {
    if (!past.length && !future.length) return sessionStorage.removeItem(stepsKey(id))
    sessionStorage.setItem(stepsKey(id), JSON.stringify({ draft, past: past.slice(-KEPT_STEPS), future: future.slice(0, KEPT_STEPS) } satisfies Steps))
  } catch {
    // No room or no storage: after a reload there is nothing to undo.
  }
}

function keptSteps(id: string, draft: AgentDoc): Pick<Steps, 'past' | 'future'> {
  try {
    const kept = JSON.parse(sessionStorage.getItem(stepsKey(id)) ?? 'null') as Steps | null
    if (kept && same(kept.draft, draft)) return { past: kept.past, future: kept.future }
  } catch {
    // The same.
  }
  return { past: [], future: [] }
}

/** What the backend said about a draft, for when Undo or Redo brings it back: no wrong warnings until it answers again. */
const problemsOf = new WeakMap<AgentDoc, ServerProblem[]>()

export const agentsSlice = (set: SetState, get: GetState) => {
  if (typeof window !== 'undefined') window.addEventListener('pagehide', () => Object.values(get().agents).forEach(keepSteps))

  /** Undo or Redo took an applied change out, or put it back: the graph grew or shrank anywhere, so show all of it. */
  const fitIfChangeMoved = (id: string, from: AgentDoc, to: AgentDoc) => {
    const applied = Object.values(get().copilot[id]?.proposals ?? {}).filter((p) => p.state === 'applied')
    if (applied.some((p) => stillIn(p, from) !== stillIn(p, to))) set({ fitGraph: { agentId: id, at: Date.now() } })
  }

  const setRec = (id: string, patch: Partial<AgentRecord>) => {
    const r = get().agents[id]
    if (r) set({ agents: { ...get().agents, [id]: { ...r, ...patch } } })
  }

  const scheduleSave = (id: string) => {
    clearTimeout(saveTimers[id])
    saveTimers[id] = setTimeout(() => void flush(id), AUTOSAVE_MS)
  }

  /** Save the draft now, after any save already in flight, so writes land in order. */
  const flush = (id: string): Promise<void> => {
    clearTimeout(saveTimers[id])
    delete saveTimers[id]
    const p = (inflight[id] ?? Promise.resolve()).then(async () => {
      const r = get().agents[id]
      if (!r || (lastSaved[id] && same(lastSaved[id], r.draft))) return
      const sent = r.draft
      setRec(id, { saving: 'saving' })
      try {
        const res = await api.saveDraft(id, sent, revisions[id])
        lastSaved[id] = res.draft.config
        revisions[id] = res.draft.revision
        const now = get().agents[id]
        // The backend's canonical copy wins when nothing was typed meanwhile (it fills defaults and ids).
        const adopt = now && now.draft === sent && !same(res.draft.config, sent)
        problemsOf.set(sent, res.problems)
        problemsOf.set(res.draft.config, res.problems)
        setRec(id, { problems: res.problems, saving: 'idle', ...(adopt ? { draft: res.draft.config } : {}) })
        const list = get().list
        if (list) set({ list: list.map((a) => (a.id === id ? { ...a, name: res.draft.config.name, problem_count: res.problems.length } : a)) })
      } catch (e) {
        const theirs = e instanceof ApiError ? e.staleDraft : null
        if (theirs) return takeTheirs(id, theirs)
        setRec(id, { saving: 'error' })
        get().flashToast(`Couldn't save the draft. ${message(e)} Your edits are kept here; the next edit retries.`)
      }
    })
    inflight[id] = p.catch(() => undefined)
    return p
  }

  /** The newest version is this one now. */
  const madeVersion = (id: string, n: number, doc: AgentDoc) => {
    setRec(id, { latest: { n, doc } })
    if (get().versions[id]) void get().loadVersions(id)
    const list = get().list
    if (list) set({ list: list.map((a) => (a.id === id ? { ...a, latest_version: n } : a)) })
  }

  /** Show this draft instead of ours. Ours is one Undo away. */
  const adopt = (id: string, draft: Draft, problems?: ServerProblem[]) => {
    const r = get().agents[id]
    lastSaved[id] = draft.config
    revisions[id] = draft.revision
    if (!r) return
    lastKey = null
    const fr = followRename(id, r.draft, draft.config)
    set({
      agents: { ...get().agents, [id]: { ...r, draft: draft.config, past: [...r.past, { doc: r.draft }].slice(-100), future: [], saving: 'idle', ...(problems ? { problems } : {}) } },
      lit: clearLit(id),
      ...fr,
      ...repair(id, draft.config, fr.sel !== undefined ? fr.sel : get().sel),
    })
  }

  /** The draft changed somewhere else first (another tab, an applied change). Show that one; ours is one Undo away. */
  const takeTheirs = (id: string, theirs: Draft) => {
    conflicts[id] = (conflicts[id] ?? 0) + 1
    adopt(id, theirs)
    if (!get().agents[id]) return
    get().flashToast('This draft was changed somewhere else, so that version is shown. Undo brings yours back.', id)
    api.agent(id).then((d) => {
      setRec(id, { problems: d.problems })
      const v = d.latest_version
      if (v && v.number !== get().agents[id]?.latest?.n) madeVersion(id, v.number, v.config)
    }, () => undefined)
  }

  const clearLit = (id: string) => (get().lit?.agentId === id ? null : get().lit)

  /**
   * When an edit, undo or redo renames a step: the selection follows it (same panel, so focus and tab stay),
   * and the rename is remembered so a running call and saved traces still find the step.
   */
  const followRename = (id: string, prev: AgentDoc, next: AgentDoc): Partial<State> => {
    const r = detectRename(prev, next)
    if (!r) return {}
    return { sel: renameSel(get().sel, r), renames: { ...get().renames, [id]: [...(get().renames[id] ?? []), r] } }
  }

  /** A delete picker waiting on a step that this edit removed or renamed would act on the wrong step: drop it. */
  const keepPending = (id: string, next: AgentDoc) => {
    const p = get().pendingDelete
    return p && p.agentId === id && !findStep(next, p.step) ? null : p
  }

  /** After undo or redo: a selection or hover on something that's gone falls back to what still exists. */
  const repair = (id: string, next: AgentDoc, sel: Selection): Partial<State> => {
    const hg = get().hoverGlobal
    return { sel: repairSel(next, sel), hoverGlobal: hg && next.global_edges.some((e) => e.id === hg) ? hg : null, pendingDelete: keepPending(id, next) }
  }

  return {
    list: null,
    listError: null,
    agents: {},
    loadError: {},
    versions: {},
    renames: {},
    swap: null,
    loadList: async () => {
      try {
        set({ list: await api.agents(), listError: null })
      } catch (e) {
        set({ listError: message(e) })
      }
    },
    loadAgent: async (id) => {
      try {
        const d = await api.agent(id)
        const latest = d.latest_version ? { n: d.latest_version.number, doc: d.latest_version.config } : null
        lastSaved[id] = d.draft.config
        problemsOf.set(d.draft.config, d.problems)
        revisions[id] = d.draft.revision
        const { [id]: _gone, ...loadError } = get().loadError
        set({
          loadError,
          agents: {
            ...get().agents,
            [id]: { id, draft: d.draft.config, latest, ...keptSteps(id, d.draft.config), problems: d.problems, saving: 'idle' },
          },
        })
        void get().loadSeeds(id)
        void get().loadCalls(id)
        return 'ok'
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return 'gone'
        set({ loadError: { ...get().loadError, [id]: message(e) } })
        return 'failed'
      }
    },
    update: (id, fn, coalesceKey) => {
      const r = get().agents[id]
      // Editing is locked while a call runs on this agent.
      if (!r || lockReason(get(), id)) return
      const next = clone(r.draft)
      fn(next)
      if (same(next, r.draft)) return
      const now = Date.now()
      // Keyed by agent too: the same field typed in another agent is never folded into this one's undo step.
      const key = coalesceKey ? `${id}|${coalesceKey}` : null
      const coalesce = key && lastKey === key && now - lastAt < 1200
      lastKey = key
      lastAt = now
      const past = coalesce ? r.past : [...r.past, { doc: r.draft }].slice(-100)
      // A later edit takes over: the toast's Undo would no longer undo what it names.
      set({ agents: { ...get().agents, [id]: { ...r, draft: next, past, future: [] } }, lit: clearLit(id), toastUndo: null, pendingDelete: keepPending(id, next), ...followRename(id, r.draft, next) })
      scheduleSave(id)
    },
    undo: (id) => {
      const r = get().agents[id]
      if (!r?.past.length || lockReason(get(), id)) return
      const prev = r.past[r.past.length - 1]
      lastKey = null
      const fr = followRename(id, r.draft, prev.doc)
      const what = describeEdit(prev.doc, r.draft)
      set({
        agents: { ...get().agents, [id]: { ...r, draft: prev.doc, problems: problemsOf.get(prev.doc) ?? r.problems, past: r.past.slice(0, -1), future: [{ doc: r.draft }, ...r.future] } },
        lit: clearLit(id),
        ...(get().toastUndo === id ? { toast: null } : {}),
        toastUndo: null,
        ...fr,
        ...repair(id, prev.doc, fr.sel !== undefined ? fr.sel : get().sel),
        pendingDelete: null,
      })
      fitIfChangeMoved(id, r.draft, prev.doc)
      get().flashToast(`Undone: ${what}.`)
      scheduleSave(id)
    },
    redo: (id) => {
      const r = get().agents[id]
      if (!r?.future.length || lockReason(get(), id)) return
      const nx = r.future[0]
      lastKey = null
      const fr = followRename(id, r.draft, nx.doc)
      const what = describeEdit(r.draft, nx.doc)
      set({
        agents: { ...get().agents, [id]: { ...r, draft: nx.doc, problems: problemsOf.get(nx.doc) ?? r.problems, past: [...r.past, { doc: r.draft }], future: r.future.slice(1) } },
        lit: clearLit(id),
        ...fr,
        ...repair(id, nx.doc, fr.sel !== undefined ? fr.sel : get().sel),
      })
      fitIfChangeMoved(id, r.draft, nx.doc)
      get().flashToast(`Redone: ${what}.`)
      scheduleSave(id)
    },
    undoableTo: (id, before, after) => {
      const r = get().agents[id]
      if (r && !r.past.length && same(r.draft, after) && !same(before, after)) setRec(id, { past: [{ doc: before }] })
    },
    flushDraft: (id) => flush(id),
    applyToDraft: async (id, run) => {
      const before = conflicts[id]
      await flush(id)
      // Our last edit wasn't stored (somebody else's is on screen now, or the server is away): don't build on it.
      if (conflicts[id] !== before || get().agents[id]?.saving === 'error') return null
      // In line with the saves: one typed meanwhile waits, then meets the new draft.
      const p = (inflight[id] ?? Promise.resolve()).then(async () => {
        const sent = get().agents[id]?.draft
        const res = await run()
        const late = get().agents[id]?.draft !== sent
        adopt(id, res.draft, res.problems)
        const made = res.version?.number ?? res.saved_before
        if (made) madeVersion(id, made, res.version || !sent ? res.draft.config : sent)
        if (late) get().flashToast('Applied. What you typed meanwhile is one Undo away.', id)
        return res
      })
      inflight[id] = p.then(() => undefined, () => undefined)
      return p
    },
    draftMoved: async (id, revision) => {
      await inflight[id]
      const known = (n: number) => (revisions[id] ?? Infinity) >= n
      if (known(revision)) return
      const d = await api.agent(id).catch(() => null)
      const r = get().agents[id]
      // With edits of ours on their way, their save finds out and says so.
      if (!d || !r || known(d.draft.revision) || !lastSaved[id] || !same(r.draft, lastSaved[id])) return
      takeTheirs(id, d.draft)
    },
    saveVersion: async (id) => {
      // Typing after a save starts a new undo step, so one undo never reaches back past what was saved.
      lastKey = null
      try {
        const before = conflicts[id]
        await flush(id)
        if (conflicts[id] !== before) return { error: 'The draft was changed somewhere else. Look it over, then save again.' }
        if (get().agents[id]?.saving === 'error') return { error: "The draft isn't saved yet, so it can't become a version." }
        const { version } = await api.createVersion(id)
        madeVersion(id, version.number, version.config)
        return { n: version.number }
      } catch (e) {
        const coded = e instanceof ApiError ? e.coded : null
        if (coded?.problems) setRec(id, { problems: [...coded.problems, ...(get().agents[id]?.problems ?? []).filter((p) => p.severity !== 'error')] })
        const first = coded?.problems?.[0]
        return { error: first ? first.message : message(e), problems: coded?.problems }
      }
    },
    loadVersions: async (id) => {
      try {
        set({ versions: { ...get().versions, [id]: await api.versions(id) } })
      } catch (e) {
        get().flashToast(`Couldn't load the versions. ${message(e)}`)
      }
    },
    draftEdits: {},
    loadDraftEdits: async (id) => {
      await flush(id)
      const edits = await api.draftEdits(id).catch(() => null)
      if (edits) set({ draftEdits: { ...get().draftEdits, [id]: edits } })
    },
    rewordVersion: async (id, n, text) => {
      try {
        const v = await api.rewordVersion(id, n, text)
        set({ versions: { ...get().versions, [id]: (get().versions[id] ?? []).map((x) => (x.number === n ? v : x)) } })
      } catch (e) {
        get().flashToast(`Not changed. ${message(e)}`)
      }
    },
    restoreVersion: async (id, n) => {
      if (lockReason(get(), id)) return
      const was = get().agents[id]?.latest?.n
      try {
        const res = await get().applyToDraft(id, async () => {
          const put = await api.restoreVersion(id, n)
          set({ swap: { agentId: id, at: Date.now() } })
          return put
        })
        if (!res) return
        set({ sel: null, hoverGlobal: null, pendingDelete: null, fitGraph: { agentId: id, at: Date.now() } })
        if (!res.version && !res.version_skipped) return get().flashToast(`The draft is v${n} already.`)
        const before = res.saved_before ?? was
        const back = res.saved_before ? `Your edits are in v${before}.` : before && before !== n ? `Restore v${before} to undo it.` : ''
        get().flashToast(`Back to v${n}. ${res.version ? back : res.version_skipped}`.trim())
      } catch (e) {
        get().flashToast(`Couldn't restore v${n}. ${message(e)}`)
      }
    },
    createAgent: async (body) => {
      // A duplicate copies the source's stored draft: write its pending edits first.
      if (body.from_agent_id) await flush(body.from_agent_id)
      const d = await api.createAgent(body)
      void get().loadList()
      return d.agent.id
    },
    renameAgent: async (id, name) => {
      if (lockReason(get(), id)) return get().flashToast('Editing is locked while the call runs.')
      await flush(id)
      try {
        const before = revisions[id]
        const d = await api.rename(id, name)
        if (before !== undefined && d.draft.revision !== before + 1) return takeTheirs(id, d.draft)
        lastSaved[id] = d.draft.config
        revisions[id] = d.draft.revision
        // An open agent takes the new name without an undo step: the backend renamed its draft.
        const r = get().agents[id]
        if (r) setRec(id, { draft: { ...r.draft, name: d.draft.config.name } })
        const list = get().list
        if (list) set({ list: list.map((a) => (a.id === id ? { ...a, name: d.agent.name, updated_at: d.agent.updated_at } : a)) })
      } catch (e) {
        get().flashToast(`Not renamed. ${message(e)}`)
      }
    },
    deleteAgent: async (id) => {
      if (get().call?.agentId === id && !get().call!.ended) await get().hangUp()
      clearTimeout(saveTimers[id])
      try {
        await api.deleteAgent(id)
      } catch (e) {
        get().flashToast(`Not deleted. ${message(e)}`)
        return
      }
      const { [id]: _a, ...agents } = get().agents
      set({ agents, lit: clearLit(id), call: get().call?.agentId === id ? null : get().call, list: (get().list ?? []).filter((a) => a.id !== id) })
      get().flashToast('Agent deleted')
    },
  } satisfies Partial<State>
}
