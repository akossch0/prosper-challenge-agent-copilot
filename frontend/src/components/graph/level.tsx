import { Panel } from '@xyflow/react'
import { create } from 'zustand'

/** How much the graph shows. Only this decides it, never the zoom. */
export const LEVELS = ['outline', 'steps', 'everything'] as const
export type Level = (typeof LEVELS)[number]
const NAMES: Record<Level, string> = { outline: 'Outline', steps: 'Steps', everything: 'Everything' }

const KEY = 'prosper.graph.level'
const saved = (): Level => {
  try {
    return LEVELS.find((l) => l === localStorage.getItem(KEY)) ?? 'steps'
  } catch {
    return 'steps'
  }
}

/** One setting for all agents, remembered in this browser. */
export const useLevel = create<{ level: Level }>(() => ({ level: saved() }))
const setLevel = (level: Level) => {
  useLevel.setState({ level })
  try {
    localStorage.setItem(KEY, level)
  } catch {
    // Private window: it holds until the page is closed.
  }
}

/** The slider at the bottom right of the graph. */
export function LevelSlider() {
  const level = useLevel((s) => s.level)
  return (
    <Panel position="bottom-right" className="graph-level">
      <span className="graph-level-name" aria-hidden>
        {NAMES[level]}
      </span>
      <input type="range" min={0} max={2} step={1} value={LEVELS.indexOf(level)} aria-label="Level of detail" aria-valuetext={NAMES[level]} title="Level of detail" onChange={(e) => setLevel(LEVELS[Number(e.target.value)])} />
    </Panel>
  )
}
