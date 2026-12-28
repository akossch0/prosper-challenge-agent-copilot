// What a user can do to an agent, with the wording of its toast: used by the graph, the panels and the keyboard.
// Pure document edits are in logic.ts; these wrap them in one undo step, the selection that follows and a message.

import { api } from './api'
import { addStep, addStepAfter, connect, deleteStepHealed, endsCall, findStep, getEdge, humanize, incoming, insertStep, nameClash, nameKey, plural, retarget, tooLong, waysOut } from './logic'
import { openGuideline, openSettings, openStep, openTest, openTransition } from './nav'
import { lockReason, nextRun, targetOf, useStore, type LiveCall } from './store'
import type { AgentDoc, Edge } from './types'

// ---- steps and transitions ----

/** Make a step (`make` returns its name), select it and put the cursor in its name field. */
function addAndSelect(agentId: string, make: (d: AgentDoc) => string | null) {
  const s = useStore.getState()
  let created: string | null = null
  s.update(agentId, (d) => {
    created = make(d)
  })
  if (!created) return
  useStore.setState({ focusStep: created })
  openStep(agentId, created)
}
export const addLooseStep = (agentId: string) => addAndSelect(agentId, addStep)
export const addStepAfterStep = (agentId: string, name: string) => addAndSelect(agentId, (d) => addStepAfter(d, name))
export const insertStepOn = (agentId: string, source: string, edgeId: string) => addAndSelect(agentId, (d) => insertStep(d, source, edgeId))

/** A new transition between two steps (or from a step to itself), selected. */
export function connectSteps(agentId: string, from: string, to: string) {
  let id: string | null = null
  useStore.getState().update(agentId, (d) => {
    id = connect(d, from, to)
  })
  if (id) openTransition(agentId, from, id)
}

/** Point an arrow's transitions at another step. */
export function redirectTransitions(agentId: string, source: string, ids: string[], target: string) {
  const s = useStore.getState()
  s.update(agentId, (d) => retarget(d, source, ids, target))
  openTransition(agentId, source, ids[0])
  // A shared arrow moves all its transitions: say so, since only one gets selected.
  if (ids.length > 1) s.flashToast(`${plural(ids.length, 'transition')} now go to ${humanize(target)}.`, agentId)
}

/**
 * What a typed transition name becomes: its key, or why it can't be used. Null when nothing would change.
 * Names are unique within a step across its transitions, the globals and its tools (`source` null: a global).
 */
export function checkTransitionName(doc: AgentDoc, source: string | null, e: Edge, typed: string): { name: string } | { error: string } | null {
  const name = nameKey(typed)
  if (!name) return { error: "Name can't be empty." }
  if (name === e.function) return null
  const error = tooLong(name) ?? nameClash(doc, source, name, e)
  return error ? { error } : { name }
}

/** Remove one transition (by id). Used by the editor's button and the Delete key. */
export function deleteTransition(agentId: string, source: string, id: string, global?: boolean) {
  const s = useStore.getState()
  const doc = s.agents[agentId]?.draft
  const e = doc && getEdge(doc, source, id, global)
  if (!e || lockReason(s, agentId)) return
  s.update(agentId, (d) => {
    const list = global ? d.global_edges : findStep(d, source)?.edges
    if (!list) return
    const i = list.findIndex((x) => x.id === id)
    if (i >= 0) list.splice(i, 1)
  })
  if (global) openSettings(agentId)
  else openStep(agentId, source)
  s.flashToast(`Deleted ${humanize(e.function)}.`, agentId)
}

/**
 * Delete a step without ever blocking. One way out: everything that led here (globals and the start too) goes there,
 * so deleting a step you just inserted gives back the original graph. No way out (a dead end, or a step that ends
 * the call with no transitions): it goes straight away and the transitions into it are removed, with Undo.
 * Several ways out, or ending the call with transitions left: the one-line picker on the canvas asks where things go.
 * The start step keeps its own rule: the picker asks which step starts unless it has exactly one way out.
 */
export function deleteStep(agentId: string, name: string) {
  const s = useStore.getState()
  const doc = s.agents[agentId]?.draft
  const st = doc && findStep(doc, name)
  if (!doc || !st || lockReason(s, agentId)) return
  const into = incoming(doc, name)
  const outs = waysOut(st)
  if (!into.length) return commitDelete(agentId, name, null)
  const isStart = into.some((r) => r.kind === 'start')
  // No way out and not the start: nowhere to send what led here, so it's removed. Undo brings it back.
  if (outs.length === 0 && !isStart) return commitDelete(agentId, name, null)
  // A step that hangs up (Ends the call, or an after-step end action) always asks.
  if (outs.length === 1 && !endsCall(st)) return commitDelete(agentId, name, outs[0])
  // Nothing else left to point at: the agent becomes empty.
  if (doc.nodes.length === 1) return commitDelete(agentId, name, null)
  openStep(agentId, name)
  s.setPendingDelete({ agentId, step: name })
}

/** Apply a step delete: incoming transitions go to `dest` (or are removed when null); the start moves to `newStart` or `dest`. */
export function commitDelete(agentId: string, name: string, dest: string | null, newStart?: string) {
  const s = useStore.getState()
  const doc = s.agents[agentId]?.draft
  if (!doc) return
  const into = incoming(doc, name)
  const moved = into.filter((r) => r.kind !== 'start').length
  const globals = into.flatMap((r) => (r.kind === 'global' ? [humanize(r.fn)] : []))
  // A transition from the destination itself becomes a self-loop.
  const loops = dest ? into.flatMap((r) => (r.kind === 'edge' && r.source === dest ? [humanize(r.fn)] : [])) : []
  const wasStart = doc.initial_node === name
  let start = ''
  s.update(agentId, (d) => {
    deleteStepHealed(d, name, dest, newStart)
    start = d.initial_node
  })
  s.setPendingDelete(null)
  s.select(null)
  const g = globals.length ? ` (including ${globals.join(', ')}, from any step)` : ''
  // One transition is named ("Patient verified now goes to Book reason"); several are counted.
  const one = moved === 1 ? into.find((r) => r.kind !== 'start') : undefined
  const subject = one && 'fn' in one ? `${humanize(one.fn)}${one.kind === 'global' ? ' (from any step)' : ''}` : `${plural(moved, 'transition')}${g}`
  const what = !moved ? '' : dest ? ` ${subject} now ${moved === 1 ? 'goes' : 'go'} to ${humanize(dest)}.` : ` Removed ${plural(moved, 'transition')} into it${g}.`
  const loop = loops.length ? ` ${loops.join(', ')} now ${loops.length === 1 ? 'loops' : 'loop'} back to ${humanize(dest!)} itself.` : ''
  const starts = wasStart && start ? ` Calls now start at ${humanize(start)}.` : ''
  s.flashToast(`Deleted ${humanize(name)}.${what}${loop}${starts}`, agentId)
}

// ---- versions and test calls ----

/** Commit a name field that's still being typed in (names commit on blur), keeping focus where it was. */
function commitPendingEdit() {
  const el = document.activeElement as HTMLElement | null
  if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA')) {
    el.blur()
    if (el.isConnected) el.focus()
  }
}

/** Make the draft the next version (⌘S), and say how it went. */
export async function saveNow(agentId: string) {
  commitPendingEdit()
  const s = useStore.getState()
  if (!s.agents[agentId] || !nextRun(s.agents[agentId]).dirty) return s.flashToast('Nothing new to save')
  // Every version is runnable: the backend refuses a draft with errors, and Save says why.
  const v = await s.saveVersion(agentId)
  if ('error' in v) {
    const more = (v.problems?.length ?? 0) - 1
    return s.flashToast(`Not saved. ${v.error}${more > 0 ? ` (and ${plural(more, 'more problem')})` : ''} Your edits are kept in the draft.`)
  }
  s.flashToast(`Saved as v${v.n}`)
  // It is saved whatever the check says. Not knowing says nothing.
  const [first, ...more] = await api.versionBreaks(agentId, v.n).then((r) => r.breaks, () => [])
  const { route } = useStore.getState()
  if (!first || route.page !== 'editor' || route.id !== agentId) return
  // One line: a long guideline is cut, and the button shows all of it.
  const most = more.length ? 54 : 66
  const text = first.text.replace(/\.$/, '')
  const name = `“${text.length > most ? `${text.slice(0, most - 1).trimEnd()}…` : text}”`
  const breaks = more.length ? `${more.length + 1} guidelines, first ${name}` : `a guideline: ${name}`
  s.flashToast(`Saved as v${v.n}. It breaks ${breaks}`, undefined, { label: 'See it', go: () => openGuideline(first.id) })
}

/**
 * Start a call from the current setup, or end the running one (the Start call button and ⌘↵ anywhere in the editor).
 * The Test tab opens either way; a draft with errors shows its reason there.
 */
export function toggleCall(agentId: string) {
  const s = useStore.getState()
  if (lockReason(s, agentId) === 'call') return void s.hangUp()
  openTest(agentId)
  const on = targetOf(s, agentId)
  if (!on) return
  // An agent with errors can't take a call. Call setup says why inline; the toast covers ⌘↵.
  const errs = on.errors
  if (errs.length) return s.flashToast(`Can't start a call. ${errs[0].message}${on.proposalId ? '' : ' Your edits are kept in the draft.'}`)
  void s.startCall(agentId, s.lastRecord[agentId])
}

/** ⌘↵: like the button, with a name still being typed counted in. */
export function callNow(agentId: string) {
  commitPendingEdit()
  toggleCall(agentId)
}

/** Same setup as the call just made: its mode and record. */
export function callAgain(c: LiveCall) {
  const s = useStore.getState()
  s.closeCall()
  s.setCallMode(c.mode)
  if (c.record) s.setRecord(c.agentId, c.record)
  void s.startCall(c.agentId, c.record)
}
