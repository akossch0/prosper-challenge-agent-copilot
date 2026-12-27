// The tabs on the right, by intent: "show the calls", "show the test panel". The store and nav.ts call showTab; the
// dock on screen (components/dock/Dock.tsx) carries it out. Asked for before the dock is there, it waits for it.

export type TabKind = 'graph' | 'calls' | 'versions' | 'guidelines' | 'findings' | 'tools' | 'test' | 'settings' | 'item'
/** `item` is the editor of whatever is selected on the graph. `step:<id>` and `edge:<id>` are ones the user kept open. */
export type TabId = TabKind | `step:${string}` | `edge:${string}`

/** False: this dock is of an agent that is being left. */
type Show = (tab: TabId, keep?: TabId) => boolean
let show: Show | null = null
let waiting: TabId[] = []

/** `keep`: a tab that must stay in view, so nothing opens over it. */
export function showTab(tab: TabId, keep?: TabId) {
  if (!show?.(tab, keep)) waiting = [...waiting.filter((t) => t !== tab), tab]
}

/** The tab last in front, for the browser's Back: most tabs aren't in the address. */
let front: TabId | null = null
export const frontTab = () => front
export const setFrontTab = (tab: TabId | null) => void (front = tab)

/** The dock is up (once its tabs are in). Returns a function that detaches it. */
export function attachDock(handler: Show): () => void {
  show = handler
  const asked = waiting
  waiting = []
  asked.forEach((tab) => showTab(tab))
  return () => {
    if (show === handler) show = null
  }
}

/** Where an agent's tabs are kept between visits (components/dock/saved.ts). */
export const savedKey = (agentId: string) => `prosper.dock.${agentId}`
/** The address the agent was left at, if its tabs were kept. */
export function leftAt(agentId: string): string | null {
  try {
    return JSON.parse(localStorage.getItem(savedKey(agentId)) ?? 'null')?.hash ?? null
  } catch {
    return null
  }
}

/** Editors and the test panel open beside the graph, so it stays in view (the settings only while it is in view). The rest open over it. */
export const opensBeside = (tab: TabId) => tab === 'test' || tab === 'settings' || tab === 'item' || tab.includes(':')
