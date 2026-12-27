import { useEffect, useRef, useState } from 'react'
import { ContextMenu } from '@base-ui/react/context-menu'
import { DockviewReact, type DockviewApi, type DockviewTheme, type IDockviewHeaderActionsProps, type IDockviewPanelHeaderProps, type IDockviewPanelProps, type PositionResolver } from 'dockview-react'
import 'dockview-react/dist/styles/dockview.css'
import { attachDock, opensBeside, setFrontTab, type TabId } from '../../dock'
import { openCalls, upToList } from '../../nav'
import { useLock, useStore, type State } from '../../store'
import { ExpandIcon, HideRightIcon, MiniCrossIcon, PlusIcon, ShrinkIcon } from '../../ui/Icons'
import { Menu, MenuItem } from '../../ui/Menu'
import { restoreTabs, saveTabs } from './saved'
import { countOf, keptTabOf, MENU, selectionOf, TabBody, tabIcon, tabName, useTabLabel } from './tabs'

type Params = { agentId: string }
/** The width an editor opens at beside the graph, and the least it is squeezed to. */
const SIDE_W = 420
const SIDE_MIN = 360
const MAIN_MIN = 300

const THEME: DockviewTheme = { name: 'prosper', className: 'dockview-theme-prosper', dndPanelOverlay: 'group' }

/** Where a dragged tab would go: to the edge it is closest to, else into the group. Dockview itself tries left first, so near a corner it picked the farther edge. */
const NEAREST: PositionResolver = {
  resolve: ({ x, y, width, height, zones, event }) => {
    // Of the whole area only the last pixels count: a tab dropped there gets its full height or width.
    const whole = event.currentTarget instanceof Element && event.currentTarget.classList.contains('dock')
    const [w, h] = whole ? [10, 10] : [width * 0.2, height * 0.2]
    const [near] = (
      [
        ['left', x / w],
        ['right', (width - x) / w],
        ['top', y / h],
        ['bottom', (height - y) / h],
      ] as const
    )
      .filter(([zone, far]) => far < 1 && zones.has(zone))
      .sort((a, b) => a[1] - b[1])
    if (near) return { position: near[0], edge: false }
    return zones.has('center') ? { position: 'center', edge: false } : null
  },
}

const tabId = (p: { id: string }) => p.id as TabId

// ---- where tabs go ----

/** The group editors open in: one that has some already, else one beside the graph's, else none yet. */
function sideGroup(api: DockviewApi) {
  const graph = api.getPanel('graph')?.group
  const others = api.groups.filter((g) => g !== graph)
  return others.find((g) => g.panels.some((p) => opensBeside(tabId(p)))) ?? others[0]
}

/** The least each group is squeezed to, lower when the window has no room for all of them side by side. */
function fitGroups(api: DockviewApi, width = api.width, height = api.height) {
  if (!width || api.hasMaximizedGroup()) return
  const want = (g: DockviewApi['groups'][number]) => (g.activePanel && opensBeside(tabId(g.activePanel)) ? SIDE_MIN : MAIN_MIN)
  const columns = new Map<number, number>()
  for (const g of api.groups) {
    const x = Math.round(g.element.getBoundingClientRect().left)
    columns.set(x, Math.max(columns.get(x) ?? 0, want(g)))
  }
  const room = Math.min(1, width / [...columns.values()].reduce((a, w) => a + w, 0))
  let changed = false
  for (const g of api.groups) {
    const least = Math.floor(want(g) * room)
    if (g.minimumWidth === least) continue
    g.api.setConstraints({ minimumWidth: least })
    changed = true
  }
  if (changed) api.layout(width, height, true)
}

function addTab(api: DockviewApi, agentId: string, id: TabId, group?: DockviewApi['groups'][number]) {
  const params: Params = { agentId }
  const panel = { id, component: 'tab', params, title: tabName(id), minimumWidth: opensBeside(id) ? SIDE_MIN : MAIN_MIN }
  if (group) return api.addPanel({ ...panel, position: { referenceGroup: group } })
  const graph = api.getPanel('graph')
  if (!opensBeside(id)) {
    const main = graph?.group ?? api.activeGroup
    return api.addPanel(main ? { ...panel, position: { referenceGroup: main } } : panel)
  }
  const side = sideGroup(api)
  if (side) return api.addPanel({ ...panel, position: { referenceGroup: side } })
  // With another tab over the graph there is nothing to keep in view: the settings are one more tab there.
  const over = graph?.group ?? api.activeGroup
  if (id === 'settings' && over && over.activePanel !== graph) return api.addPanel({ ...panel, position: { referenceGroup: over } })
  const beside = graph ?? api.activePanel
  return api.addPanel(beside ? { ...panel, position: { referencePanel: beside.id, direction: 'right' }, initialWidth: Math.min(SIDE_W, Math.round(api.width * 0.55)) } : panel)
}

/** Bring a tab to the front, or open it. */
function openTab(api: DockviewApi, agentId: string, wanted: TabId, group?: DockviewApi['groups'][number]) {
  const s = useStore.getState()
  if (s.dockHidden) s.setDockHidden(false)
  let id = wanted
  if (id === 'item') {
    // Kept open as a tab of its own already: that one is it.
    const kept = keptTabOf(s.agents[agentId]?.draft, s.sel)
    if (kept && api.getPanel(kept)) {
      id = kept
      api.getPanel('item')?.api.close()
    }
  }
  const panel = api.getPanel(id) ?? addTab(api, agentId, id, group)
  // A tab in a group that Expand has hidden: back to all groups.
  if (api.hasMaximizedGroup() && !panel.group.api.isMaximized()) api.exitMaximizedGroup()
  panel.api.setActive()
}

/** Keep the selected step or transition open as a tab of its own; the next one selected opens beside it. */
function keepItem(api: DockviewApi, agentId: string) {
  const s = useStore.getState()
  const item = api.getPanel('item')
  const id = keptTabOf(s.agents[agentId]?.draft, s.sel)
  if (!item || !id) return
  if (!api.getPanel(id)) api.addPanel({ id, component: 'tab', params: { agentId }, title: tabName(id), position: { referencePanel: 'item', direction: 'within', index: item.group.panels.indexOf(item) } })
  item.api.close()
  api.getPanel(id)?.api.setActive()
}

// ---- its parts ----

/** What a right-click on a tab offers. Mounted when it opens, so it knows the group as it is then. */
function TabMenu({ api, id, agentId }: { api: DockviewApi; id: TabId; agentId: string }) {
  const panel = api.getPanel(id)
  if (!panel) return null
  const others = panel.group.panels.filter((p) => p !== panel)
  return (
    <>
      {id === 'item' && <ContextMenu.Item className="menu-item" onClick={() => keepItem(api, agentId)}>Keep open</ContextMenu.Item>}
      <ContextMenu.Item className="menu-item" disabled={!others.length} onClick={() => panel.api.moveTo({ group: panel.group, position: 'right' })}>Open to the side</ContextMenu.Item>
      <ContextMenu.Item className="menu-item" onClick={() => panel.api.close()}>Close</ContextMenu.Item>
      <ContextMenu.Item className="menu-item" disabled={!others.length} onClick={() => others.forEach((p) => p.api.close())}>Close others</ContextMenu.Item>
    </>
  )
}

/** The faded ends of a strip with more tabs than fit (styles.css). */
const FADE = 20

function Tab({ api, containerApi, params }: IDockviewPanelHeaderProps<Params>) {
  const id = tabId(api)
  const { agentId } = params
  const { name, icon, count } = useTabLabel(agentId, id)
  const live = useLock(agentId) === 'call'
  const close = () => api.close()
  // Dockview's accessible name for a tab is its title.
  useEffect(() => api.setTitle(name), [api, name])
  // The tab in front stays whole when its strip gets narrower or another tab opens.
  const inFront = useRef(false)
  const el = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const strip = el.current?.closest('.dv-tabs-container')
    if (!strip) return
    const show = () => {
      const tab = el.current?.closest('.dv-active-tab')
      if (!tab) return
      const [t, s] = [tab.getBoundingClientRect(), strip.getBoundingClientRect()]
      // Clear of the strip's faded ends too.
      if (t.right > s.right - FADE) strip.scrollLeft += t.right - s.right + FADE
      else if (t.left < s.left + FADE) strip.scrollLeft -= s.left - t.left + FADE
    }
    const seen = new ResizeObserver(show)
    seen.observe(strip)
    // Its own width too: its name can change.
    seen.observe(el.current!)
    const on = api.onDidActiveChange(() => requestAnimationFrame(show))
    return () => {
      seen.disconnect()
      on.dispose()
    }
  }, [api, name])
  return (
    <ContextMenu.Root>
      <ContextMenu.Trigger
        render={
          <div
            ref={el}
            className={`dock-tab ${id === 'item' ? 'passing' : ''} ${name.length > 10 ? 'long' : ''}`}
            title={id === 'item' ? `${name}. Follows what you select. Double-click to keep it open.` : name}
            onDoubleClick={() => id === 'item' && keepItem(containerApi, agentId)}
            // Pressed while it is in front already, Calls goes up to its list.
            onPointerDown={() => (inFront.current = api.isActive)}
            onClick={() => id === 'calls' && inFront.current && upToList(agentId)}
            onMouseDown={(e) => e.button === 1 && e.preventDefault()}
            onAuxClick={(e) => e.button === 1 && close()}
          />
        }
      >
        <span className="dock-tab-icon">{icon}</span>
        <span className="dock-tab-name">{name}</span>
        {id === 'test' && live && <span className="live-dot" title="A call is running" />}
        {count > 0 && <span className="dock-tab-count">{count}</span>}
        <button
          className="dock-tab-close"
          tabIndex={-1}
          aria-label={`Close ${name}`}
          title="Close"
          onPointerDown={(e) => e.stopPropagation()}
          onClick={(e) => {
            e.stopPropagation()
            close()
          }}
        >
          <MiniCrossIcon />
        </button>
      </ContextMenu.Trigger>
      <ContextMenu.Portal>
        <ContextMenu.Positioner className="layer-menu">
          <ContextMenu.Popup className="menu">
            <TabMenu api={containerApi} id={id} agentId={agentId} />
          </ContextMenu.Popup>
        </ContextMenu.Positioner>
      </ContextMenu.Portal>
    </ContextMenu.Root>
  )
}

/** The menu's rows, mounted while it is open: the count is worked out only then. */
function Rows({ agentId, api, group }: { agentId: string; api: DockviewApi; group: DockviewApi['groups'][number] }) {
  const findings = useStore((s) => countOf(s, agentId, 'findings'))
  return MENU.map((id) => {
    const at = api.getPanel(id)
    // Only a number that waits for somebody, what to look at in Findings.
    const note = at ? 'open' : id === 'findings' ? findings || '' : ''
    return (
      <MenuItem key={id} onClick={() => openTab(api, agentId, id, at ? undefined : group)}>
        <span className="dock-menu-row">{tabIcon(id)}<span className="grow">{tabName(id)}</span><span className="muted">{note}</span></span>
      </MenuItem>
    )
  })
}

/** The + after a group's tabs: opens a tab in that group, or goes to it where it is. */
function AddTab({ containerApi, group }: IDockviewHeaderActionsProps) {
  const agentId = useAgentOf(containerApi)
  const [open, setOpen] = useState(false)
  const anchor = useRef<HTMLButtonElement>(null)
  if (!agentId) return null
  return (
    <Menu
      open={open}
      onOpenChange={setOpen}
      anchor={anchor}
      align="start"
      trigger={<button ref={anchor} className="dock-act" aria-label="Open a tab" title="Open a tab"><PlusIcon /></button>}
    >
      <Rows agentId={agentId} api={containerApi} group={group} />
    </Menu>
  )
}

/** The dock's agent, from any of its tabs (a group's header isn't told). */
const agents = new WeakMap<object, string>()
const useAgentOf = (api: DockviewApi) => agents.get(api) ?? null

/** Re-render when groups come, go, move or are expanded. */
function useLayoutOf(api: DockviewApi) {
  const [, bump] = useState(0)
  useEffect(() => {
    const on = [api.onDidLayoutChange(() => bump((n) => n + 1)), api.onDidMaximizedGroupChange(() => bump((n) => n + 1))]
    return () => on.forEach((d) => d.dispose())
  }, [api])
}

/** The right end of a group's tabs: Expand, and on the rightmost group Hide panel, which hides every group. */
function GroupActions({ api, containerApi, group }: IDockviewHeaderActionsProps) {
  useLayoutOf(containerApi)
  const full = api.isMaximized()
  const right = (g: typeof group) => g.element.getBoundingClientRect()
  const visible = containerApi.groups.filter((g) => !containerApi.hasMaximizedGroup() || g.api.isMaximized())
  const last = visible.reduce((a, g) => (right(g).right > right(a).right + 1 || (Math.abs(right(g).right - right(a).right) <= 1 && right(g).top < right(a).top) ? g : a), visible[0])
  const several = containerApi.groups.length > 1
  return (
    <div className="dock-acts">
      {several && (
        <button className="dock-act" aria-label={full ? 'Show all groups' : 'Expand'} title={full ? 'Show all groups' : 'Expand this group'} aria-pressed={full} onClick={() => (full ? api.exitMaximized() : api.maximize())}>
          {full ? <ShrinkIcon /> : <ExpandIcon />}
        </button>
      )}
      {(last?.id ?? group.id) === group.id && (
        <button className="dock-act" aria-label="Hide panel" title="Hide the tabs, keep the chat" onClick={() => useStore.getState().setDockHidden(true)}>
          <HideRightIcon />
        </button>
      )}
    </div>
  )
}

/** Every tab closed: the same list as the + menu. */
function Nothing({ containerApi }: { containerApi: DockviewApi }) {
  const agentId = useAgentOf(containerApi)
  return (
    <div className="dock-none">
      <div className="menu" role="group" aria-label="Open a tab">
        {agentId && MENU.map((id) => <button key={id} className="menu-item" onClick={() => openTab(containerApi, agentId, id)}><span className="dock-menu-row">{tabIcon(id)}{tabName(id)}</span></button>)}
      </div>
    </div>
  )
}

const components = { tab: ({ api, params }: IDockviewPanelProps<Params>) => <TabBody agentId={params.agentId} tab={tabId(api)} /> }

/**
 * An agent's tabs: groups that split, drag and expand. Every tab stays rendered while it is hidden or moved
 * (`always`), so the graph keeps its camera, a call goes on, and typed text stays.
 */
export function Dock({ agentId }: { agentId: string }) {
  const [api, setApi] = useState<DockviewApi | null>(null)
  const dock = useRef<HTMLDivElement>(null)

  // A drag given up with Escape ends where it started: the area under the pointer isn't told, and dockview leaves it marked.
  useEffect(() => {
    let over: EventTarget | null = null
    const enter = (e: DragEvent) => (over = e.target)
    const end = () => {
      if (dock.current?.querySelector('.dv-drop-target-dropzone')) over?.dispatchEvent(new DragEvent('dragleave', { bubbles: true }))
    }
    window.addEventListener('dragenter', enter, true)
    window.addEventListener('dragend', end)
    return () => {
      window.removeEventListener('dragenter', enter, true)
      window.removeEventListener('dragend', end)
    }
  }, [])

  useEffect(() => {
    if (!api) return
    const here = (s: State) => s.route.page === 'editor' && s.route.id === agentId
    const state = useStore.getState
    // On the way to another agent this dock is still up: what is asked for then is for the next one.
    const off = attachDock((id, keep) => {
      if (!here(state())) return false
      const kept = keep && api.getPanel(keep)
      if (kept?.api.isActive && kept.api.isVisible && (kept.group.api.isMaximized() || kept.group === api.getPanel(id)?.group)) return true
      openTab(api, agentId, id)
      return true
    })
    const on = [
      // A kept editor in front is what the graph shows as selected; Calls in front is in the URL.
      api.onDidActivePanelChange(({ panel }) => {
        if (!panel) return
        const id = tabId(panel)
        const s = state()
        if (id.includes(':')) {
          const sel = selectionOf(s.agents[agentId]?.draft, id)
          if (sel && keptTabOf(s.agents[agentId]?.draft, s.sel) !== id) s.select(sel, { quiet: true })
        }
        const r = s.route
        if (r.page !== 'editor' || r.id !== agentId) return
        if (id === 'calls' && r.tab !== 'calls') openCalls(agentId)
        if (id === 'graph' && r.tab === 'calls') s.go({ page: 'editor', id: agentId })
        setFrontTab(id)
      }),
      api.onDidRemovePanel((panel) => {
        const s = state()
        const global = s.sel?.kind === 'agent' || (s.sel?.kind === 'edge' && s.sel.global)
        const kept = keptTabOf(s.agents[agentId]?.draft, s.sel)
        if (panel.id === 'item' && !global && !(kept && api.getPanel(kept))) s.select(null)
        if (panel.id === 'settings' && global) s.select(null)
      }),
    ]
    // Nothing selected any more (Escape, a click on the canvas): its editor goes. Leaving the agent clears the selection too, but its tabs are kept.
    const stop = useStore.subscribe((s, prev) => {
      if (s.sel === prev.sel || !here(s)) return
      const global = (x: typeof s.sel) => x?.kind === 'agent' || (x?.kind === 'edge' && !!x.global)
      if (!s.sel || global(s.sel)) api.getPanel('item')?.api.close()
      if (!s.sel && global(prev.sel)) api.getPanel('settings')?.api.close()
    })
    // Left as they are now, a reload brings them back.
    let timer: ReturnType<typeof setTimeout> | undefined
    const save = (s = state()) => {
      clearTimeout(timer)
      timer = undefined
      if (here(s)) saveTabs(api, agentId, s)
    }
    const later = () => (timer ??= setTimeout(save, 200))
    const seen = () => {
      const now = api.groups.filter((g) => !api.hasMaximizedGroup() || g.api.isMaximized()).flatMap((g) => g.activePanel?.id ?? [])
      const before = state().shownTabs
      if (now.join() === before.join()) return
      useStore.setState({ shownTabs: now })
      // Another page took the graph's place: the editor that follows the graph goes with it. One kept open stays.
      const [graph, item] = [api.getPanel('graph'), api.getPanel('item')]
      if (before.includes('graph') && !now.includes('graph') && !api.hasMaximizedGroup() && graph && item && item.group !== graph.group) state().select(null)
    }
    seen()
    on.push(api.onDidActivePanelChange(seen), api.onDidLayoutChange(seen), api.onDidMaximizedGroupChange(seen))
    on.push(api.onDidLayoutChange(later), api.onDidMaximizedGroupChange(later), api.onDidLayoutChange(() => fitGroups(api)))
    fitGroups(api)
    // The window, or the copilot beside it, changed size: no layout change is reported for that.
    const sized = new ResizeObserver(([e]) => fitGroups(api, e.contentRect.width, e.contentRect.height))
    sized.observe(dock.current!)
    const chosen = useStore.subscribe((s, prev) => {
      if (!here(s)) here(prev) && save(prev)
      else if (s.sel !== prev.sel || s.callsAt !== prev.callsAt) later()
    })
    const hidden = () => save()
    window.addEventListener('pagehide', hidden)
    return () => {
      if (timer) save()
      window.removeEventListener('pagehide', hidden)
      chosen()
      sized.disconnect()
      off()
      stop()
      on.forEach((d) => d.dispose())
      useStore.setState({ shownTabs: [] })
    }
  }, [api, agentId])

  return (
    <div ref={dock}>
      <DockviewReact
        className="dock"
        theme={THEME}
        components={components}
        defaultTabComponent={Tab}
        leftHeaderActionsComponent={AddTab}
        rightHeaderActionsComponent={GroupActions}
        watermarkComponent={Nothing}
        defaultRenderer="always"
        disableFloatingGroups
        dropPositionResolver={NEAREST}
        onReady={({ api: ready }) => {
          agents.set(ready, agentId)
          const s = useStore.getState()
          const left = restoreTabs(ready, agentId, s.agents[agentId].draft)
          if (left) {
            // Something asked for on the way here wins over what was selected before.
            if (left.sel && !s.sel) s.select(left.sel, { quiet: true })
            if (left.calls && !s.callsAt[agentId]) useStore.setState({ callsAt: { ...s.callsAt, [agentId]: left.calls } })
          } else {
            addTab(ready, agentId, 'graph')
            addTab(ready, agentId, 'calls')
            ready.getPanel('graph')!.api.setActive()
          }
          setApi(ready)
        }}
      />
    </div>
  )
}

