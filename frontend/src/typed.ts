// What is typed in the box and not sent yet, per agent. The start page's box is for an agent that doesn't exist yet;
// what it holds survives a reload in this browser tab.

import { create } from 'zustand'
import type { NewNote } from './notes'
import type { Direction } from './store'

type Typed = { text: string; notes: NewNote[] }
type Kept = { by: Record<string, Typed>; direction: Direction }
const NOTHING: Typed = { text: '', notes: [] }
const KEPT = 'prosper.start'
/** The key of the start page's box. */
const START = ''

export const useTypedStore = create<Kept>((): Kept => {
  try {
    const kept = JSON.parse(sessionStorage.getItem(KEPT) ?? 'null') as (Typed & { direction: Direction }) | null
    if (kept) return { by: { [START]: { text: kept.text, notes: kept.notes } }, direction: kept.direction }
  } catch {
    // Private mode: a reload starts anew.
  }
  return { by: {}, direction: 'incoming' }
})
useTypedStore.subscribe(({ by, direction }) => {
  try {
    sessionStorage.setItem(KEPT, JSON.stringify({ ...(by[START] ?? NOTHING), direction }))
  } catch {
    // Too long, or private mode.
  }
})

const put = (key: string, f: (t: Typed) => Typed) => useTypedStore.setState((s) => ({ by: { ...s.by, [key]: f(s.by[key] ?? NOTHING) } }))

/** The box of an agent, or of the start page (null). */
export function useTyped(agentId: string | null) {
  const key = agentId ?? START
  const { text, notes } = useTypedStore((s) => s.by[key]) ?? NOTHING
  return {
    text,
    notes,
    setText: (text: string) => put(key, (t) => ({ ...t, text })),
    setNotes: (f: (n: NewNote[]) => NewNote[]) => put(key, (t) => ({ ...t, notes: f(t.notes) })),
  }
}

export const setDirection = (direction: Direction) => useTypedStore.setState({ direction })

/** Another agent is picked in the box: what is typed goes along, after what waits there. */
export function carryTyped(from: string | null, to: string | null) {
  const [a, b] = [from ?? START, to ?? START]
  const typed = useTypedStore.getState().by[a]
  if (a === b || !typed || (!typed.text.trim() && !typed.notes.length)) return
  // A note that was saved already was saved with the other agent.
  put(b, (t) => ({ text: [t.text, typed.text].filter((x) => x.trim()).join('\n'), notes: [...t.notes, ...typed.notes.map(({ title, text }) => ({ title, text }))] }))
  put(a, () => NOTHING)
}
