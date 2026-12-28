// Moving between surfaces, by intent: "open this step", "open this call". Components call these and never touch the
// route or the dock. An intent focuses its tab, or adds it (dock.ts).
//
// The page is also in the URL, so reload, back and forward work:
//   #/                                the start page: a box for a new agent, and the agents
//   #/agents/<id>                     an agent's graph
//   #/agents/<id>/calls[/<call id>]   its calls, one opened. `?finding=…`: out of those of a finding (callScope.ts)
// In the hash, because the backend serves the app at / next to its own routes. New surfaces add their part to
// `toHash` and `fromHash`; anything else about the page stays out of the URL.

import { fromQuery, isGroup, listOf, scopeOf, toQuery, type CallsAt, type Group, type Kind } from './callScope'
import { frontTab, leftAt, showTab, type TabId } from './dock'
import { isOpenProposal, placesOf, useStore, type Route } from './store'
import { carryTyped } from './typed'
import type { Selection } from './types'

export function toHash(r: Route): string {
  if (r.page === 'agents') return '#/'
  const parts = ['agents', r.id, ...(r.tab === 'calls' ? ['calls', ...(r.callId ? [r.callId] : [])] : [])]
  return `#/${parts.map(encodeURIComponent).join('/')}${r.tab === 'calls' ? toQuery(r) : ''}`
}

/** The page a hash names. Anything unreadable is the list. */
export function fromHash(hash: string): Route {
  const [path, query = ''] = hash.split('?')
  let parts: string[]
  try {
    parts = path.replace(/^#?\/?/, '').split('/').map(decodeURIComponent)
  } catch {
    return { page: 'agents' }
  }
  const [root, id, tab, callId] = parts
  if (root !== 'agents' || !id) return { page: 'agents' }
  return tab === 'calls' ? { page: 'editor', id, tab, callId: callId || undefined, ...fromQuery(query) } : { page: 'editor', id }
}

/** Tabs that stand on their own and that the address doesn't name. */
const PAGES: TabId[] = ['findings', 'guidelines', 'versions', 'tools', 'test']

/** Open the page the URL names, then keep the two in step. Returns a function that stops it. */
export function syncUrl(): () => void {
  const first = fromHash(location.hash)
  if (first.page === 'editor') {
    // Straight to the agent: no list on screen while it loads.
    useStore.setState({ route: first })
    useStore.getState().go(first, { replace: true, asLeft: leftAt(first.id) === location.hash })
  }
  let popping = false
  const write = (r: Route, replace: boolean, prev?: Route) => {
    const hash = toHash(r)
    // The same calls asked for again, from a tab the address doesn't name: that is a way back too.
    const again = !replace && !popping && !!prev && toHash(prev) === hash && PAGES.includes(frontTab()!)
    if (hash === (location.hash || '#/') && !again) return
    // Back leads to the tab this page was left on.
    if (!replace) history.replaceState({ tab: frontTab() }, '')
    history[replace ? 'replaceState' : 'pushState'](null, '', hash)
  }
  write(useStore.getState().route, true)
  const stop = useStore.subscribe((s, prev) => s.route !== prev.route && write(s.route, s.replaceUrl, prev.route))
  // Back, forward, or a hash typed by hand.
  const onPop = (e: PopStateEvent) => {
    const tab = (e.state as { tab?: TabId } | null)?.tab
    popping = true
    useStore.getState().go(fromHash(location.hash), { popped: true, tab: tab && PAGES.includes(tab) ? tab : undefined })
    popping = false
  }
  window.addEventListener('popstate', onPop)
  return () => {
    stop()
    window.removeEventListener('popstate', onPop)
  }
}

export const openAgents = () => useStore.getState().go({ page: 'agents' })
/** The agent, on its graph. */
export function openEditor(agentId: string) {
  useStore.getState().go({ page: 'editor', id: agentId })
  showTab('graph')
}
/** The box for a new agent, on the start page. `from`: the agent whose box says so; what is typed there comes along. */
export function openStart(from?: string) {
  useStore.getState().go({ page: 'agents' }, { along: () => from && carryTyped(from, null) })
  document.querySelector<HTMLElement>('.st-hero textarea')?.focus()
}
/** The agent with the copilot open. `alone`: its chat has the whole width, until there is something to draw. */
function openWithCopilot(agentId: string, alone: boolean, first?: () => void) {
  const s = useStore.getState()
  // Not openEditor: showing a tab would bring the tabs back.
  s.go(
    { page: 'editor', id: agentId },
    {
      along: () => {
        first?.()
        s.setCopilotOpen(true)
        s.setDockHidden(alone)
      },
    },
  )
}
/** An agent picked in the box: a new chat with what is typed, beside its tabs. */
export const openInBox = (agentId: string, from: string | null) =>
  openWithCopilot(agentId, false, () => {
    carryTyped(from, agentId)
    useStore.getState().openChat(agentId, null)
  })
/** The first message is sent. */
export const openStarted = (agentId: string) => openWithCopilot(agentId, true)
/** An empty agent that is there already, to build with the copilot. */
export const openFromNotes = (agentId: string) => openWithCopilot(agentId, true, () => useStore.getState().openChat(agentId, null))
/** An agent with one of its chats. */
export const openChatOf = (agentId: string, chatId: string) => openWithCopilot(agentId, false, () => useStore.getState().openChat(agentId, chatId))
/** An agent with the copilot starting on one of its findings, as from the Findings tab. */
export const openInvestigating = (agentId: string, finding: { id: string; title: string }) =>
  useStore.getState().go({ page: 'editor', id: agentId }, {
    along: () => {
      useStore.getState().setDockHidden(false)
      void useStore.getState().investigate(agentId, finding)
    },
  })
/** A change to decide on: its card from its title, and what it changes on the graph. */
export async function openChange(agentId: string, chatId: string, changeId: string) {
  openEditor(agentId)
  const s = useStore.getState()
  if (s.copilot[agentId]?.openChat !== chatId) s.openChat(agentId, chatId)
  s.setCopilotOpen(true)
  const p = useStore.getState().copilot[agentId]?.proposals[changeId]
  if (p && isOpenProposal(p) && !p.clashes.length && placesOf(p.edits).includes('graph')) void s.showPreview(agentId, changeId, 'graph')
  await showCard(changeId)
}
/** The chat from a change's title. The chat first goes to its end, and the card fills: it is held there until both are done. */
export async function showCard(changeId: string) {
  let still = 0
  let height = -1
  let held = true
  const letGo = () => (held = false)
  window.addEventListener('wheel', letGo, { once: true, passive: true })
  window.addEventListener('pointerdown', letGo, { once: true })
  for (let i = 0; i < 80 && still < 8 && held; i++) {
    await new Promise((r) => setTimeout(r, 40))
    const card = document.getElementById(`change-${changeId}`)
    if (!card) continue
    still = card.offsetHeight === height ? still + 1 : 0
    height = card.offsetHeight
    // Of an open one the checks and buttons count, at the end of the chat.
    if (held) card.scrollIntoView({ block: card.closest('.cp-open') ? 'end' : 'start' })
  }
  window.removeEventListener('wheel', letGo)
  window.removeEventListener('pointerdown', letGo)
}
const goCalls = (agentId: string, at: CallsAt, instead = false) => useStore.getState().go({ page: 'editor', id: agentId, tab: 'calls', scope: at.scope, callId: at.callId, q: at.q }, { replace: instead })
/** The Calls tab, where it was left. */
export const openCalls = (agentId: string) => goCalls(agentId, useStore.getState().callsAt[agentId] ?? {})
/** The list of real or of test calls. A search goes along. */
export const openCallList = (agentId: string, kind: Kind) => goCalls(agentId, { scope: { kind }, q: useStore.getState().callsAt[agentId]?.q })
/** From a group or a call to the list it is part of. */
export function upToList(agentId: string) {
  const s = useStore.getState()
  const at = s.callsAt[agentId] ?? {}
  const calls = s.calls[agentId] ?? []
  if (at.callId || (at.scope && isGroup(at.scope))) openCallList(agentId, listOf(scopeOf(at, calls, []), calls))
}
/** The calls of a finding, a version or a change, or some that somebody named. */
export const openCallGroup = (agentId: string, scope: Group) => goCalls(agentId, { scope })
/** One call. `at`: opened at that event, or where somebody says that. `from`: the list or group it is opened in, else the one it lies in.
 *  `instead`: of the call on screen, so the browser's Back still leads to the list. */
export function openCall(agentId: string, callId: string, at?: { event?: number; quote?: string } | null, from?: CallsAt, instead = false) {
  useStore.setState({ callLine: at ? { callId, ...at } : null })
  goCalls(agentId, { ...from, callId }, instead)
}
/** Whether the test calls of a change are on screen, and which one is open. */
export function useTestCallsShown(agentId: string, proposalId: string): { shown: boolean; callId: string | null } {
  const at = useStore((s) => (s.route.page === 'editor' && s.route.id === agentId && s.route.tab === 'calls' && !s.dockHidden && s.route.scope?.kind === 'change' && s.route.scope.id === proposalId ? s.route : null))
  return { shown: !!at, callId: at?.callId ?? null }
}

/** The testing ground. Starts nothing. */
export const openTest = (_agentId: string) => showTab('test')
/** One test caller, in the list of its tab. A call that is going on there goes on. */
export function openTestCaller(seedId: string) {
  useStore.getState().closeCall()
  useStore.setState({ callerFocus: seedId })
  showTab('test')
}
export const openVersions = () => showTab('versions')
/** One version, opened on its tab. */
export function openVersion(n: number) {
  useStore.setState({ versionFocus: n })
  openVersions()
}
export const openGuidelines = () => showTab('guidelines')
/** One guideline, opened on its tab. */
export function openGuideline(id: string) {
  useStore.setState({ guidelineFocus: id })
  openGuidelines()
}
export const openFindings = () => showTab('findings')
/** One finding, or what broke a guideline, on the Findings tab. */
export function openFindingsOf(id: string) {
  useStore.setState({ findingFocus: id })
  openFindings()
}

/** One finding, on its tab. */
export const openFinding = openFindingsOf

/** Its editor, beside the graph. */
function openSelection(_agentId: string, sel: Selection) {
  showTab('graph')
  useStore.getState().select(sel)
}
export const openStep = (agentId: string, name: string) => openSelection(agentId, { kind: 'step', name })
export const openTransition = (agentId: string, source: string, id: string) => openSelection(agentId, { kind: 'edge', source, id })
/** A global transition is edited in the agent's settings. */
export const openGlobalTransition = (agentId: string, id: string) => openSelection(agentId, { kind: 'edge', source: '', id, global: true })
export const openSettings = (agentId: string) => openSelection(agentId, { kind: 'agent' })

/** Select a step on the graph without leaving the test call that is showing. */
export function pointAtStep(name: string) {
  showTab('graph', 'test')
  useStore.getState().select({ kind: 'step', name }, { quiet: true })
}
/** Undo or redo from the top bar: the graph shows what it did, unless an editor has the whole pane. */
export function stepThroughEdits(agentId: string, way: 'undo' | 'redo') {
  showTab('graph', 'item')
  useStore.getState()[way](agentId)
}

/** Bring a step into view on the graph, without selecting it. `close`: and near enough to read. */
export function revealOnGraph(agentId: string, name: string, close?: boolean) {
  openEditor(agentId)
  useStore.getState().setReveal(agentId, name, close)
}

/** Light a stored call's path on the graph. */
export async function showCallOnGraph(agentId: string, callId: string) {
  if (await useStore.getState().lightCall(agentId, callId)) openEditor(agentId)
}

/** The read-only list of tools, with one of them open. */
export function openTools(tool: string | null) {
  useStore.setState({ toolsFocus: tool })
  showTab('tools')
}
