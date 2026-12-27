// What is on screen: the page, the selection, the side panel, dialogs, the toast and the demo switches.
// Components go through nav.ts to move between surfaces, not through `go` and `select` directly.

import { showTab } from '../dock'
import { glide, settleGlide } from '../glide'
import type { GetState, Route, SetState, State } from './types'

/** An agent being opened: the page switches once its data has loaded. */
let pendingOpen: Route | null = null
let toastSeq = 0
const GONE = "That agent doesn't exist."

export const uiSlice = (set: SetState, get: GetState) =>
  ({
    route: { page: 'agents' },
    sel: null,
    hoverGlobal: null,
    dialog: null,
    toast: null,
    toastUndo: null,
    toastLink: null,
    guidelineFocus: null,
    versionFocus: null,
    callerFocus: null,
    findingFocus: null,
    pendingDelete: null,
    focusStep: null,
    toolsFocus: null,
    reveal: null,
    fitGraph: null,
    setReveal: (agentId, name, close) => set({ reveal: { agentId, name, at: Date.now(), close } }),

    replaceUrl: false,
    go: (route, opts) => {
      // Opening an agent that isn't loaded yet keeps the current page until its data is in, then switches:
      // no blank frame between the click and the framed graph. A later go() wins over a pending one.
      pendingOpen = null
      // Back and forward name the page by its address, so one that was still on its way there is skipped.
      settleGlide(opts?.popped)
      if (route.page === 'editor' && !get().agents[route.id] && !get().loadError[route.id] && (get().route.page !== 'editor' || opts?.along)) {
        const mine = route
        pendingOpen = mine
        void get().loadAgent(route.id).then((r) => {
          if (pendingOpen !== mine) return
          if (r !== 'gone') return get().go(mine, opts)
          get().go({ page: 'agents' }, { replace: true })
          get().flashToast(GONE)
        })
        return
      }
      const prev = get().route
      // A toast (and its Undo) belongs to the agent it was raised on: leaving that agent clears it.
      const sameAgent = prev.page === 'editor' && route.page === 'editor' && prev.id === route.id
      // Leaving an agent writes its pending edits now.
      const written = prev.page === 'editor' && !sameAgent ? get().flushDraft(prev.id) : Promise.resolve()
      let opened = {}
      if (route.page === 'editor' && route.tab === 'calls') {
        const { scope, callId, q } = route
        opened = { callsAt: { ...get().callsAt, [route.id]: { scope, callId, q } } }
      }
      // Another tab of the same agent: what is selected stays.
      const change = () => {
        opts?.along?.()
        set({ route, replaceUrl: !!opts?.replace, ...(opts?.popped ? { dialog: null } : {}), ...opened, ...(sameAgent ? {} : { sel: null, hoverGlobal: null, pendingDelete: null, toast: null, toastUndo: null }) })
        if (route.page === 'editor') {
          // On a reload the tabs come back as they were left, and a call's own link brings Calls to the front.
          const front = route.tab === 'calls' && !opts?.asLeft ? 'calls' : sameAgent && !opts?.replace ? 'graph' : null
          if (front) showTab(front)
          // Back in an agent with a call (live, or its result): the Test tab shows it.
          else if (get().call?.agentId === route.id) showTab('test')
          if (opts?.tab) showTab(opts.tab)
        }
      }
      // Between two agents only the box moves along, when it is what was used.
      if (opts?.replace || sameAgent || (prev.page === route.page && !(opts?.along && route.page === 'editor'))) change()
      else glide(change)
      // Read once they are in, or the list would show the agent as it was.
      if (route.page === 'agents') void written.then(() => get().loadList())
      if (route.page === 'editor' && !get().agents[route.id])
        void get().loadAgent(route.id).then((r) => {
          if (r !== 'gone' || get().route !== route) return
          get().go({ page: 'agents' }, { replace: true })
          get().flashToast(GONE)
        })
      if (route.page === 'editor' && route.tab === 'calls') void get().loadCalls(route.id)
    },
    select: (sel, opts) => {
      set({ sel, hoverGlobal: sel?.kind === 'edge' && sel.global ? sel.id : null })
      if (sel && !opts?.quiet) showTab(sel.kind === 'agent' || (sel.kind === 'edge' && sel.global) ? 'settings' : 'item')
    },
    setHoverGlobal: (hoverGlobal) => set({ hoverGlobal }),
    setDialog: (dialog) => set({ dialog }),
    flashToast: (t, undoAgent, link) => {
      // Keyed by a counter, not the text: an older toast's timer never clears a newer one that reads the same.
      const n = ++toastSeq
      set({ toast: t, toastUndo: undoAgent ?? null, toastLink: link ?? null })
      setTimeout(() => toastSeq === n && set({ toast: null, toastUndo: null, toastLink: null }), link ? 10_000 : undoAgent ? 5000 : t.length > 90 ? 4500 : 2200)
    },
    // The picker and the toast share the bottom of the canvas: an open picker replaces the toast.
    setPendingDelete: (pendingDelete) => set(pendingDelete ? { pendingDelete, toast: null, toastUndo: null } : { pendingDelete }),
  }) satisfies Partial<State>
