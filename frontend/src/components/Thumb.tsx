import type { AgentSummary } from '../api'
import { rowsOf } from '../news'

const W = 74
const H = 36

/** The agent's graph, too small to read: how big it is and where it branches. */
export function Thumb({ outline }: { outline: AgentSummary['outline'] }) {
  const { rows, down } = rowsOf(outline)
  const at = new Map<number, { x: number; y: number }>()
  rows.forEach((steps, r) => steps.forEach((s, i) => at.set(s, { x: ((i + 0.5) * W) / steps.length, y: rows.length > 1 ? 2 + (r * (H - 4)) / (rows.length - 1) : H / 2 })))
  const wide = Math.max(1, ...rows.map((s) => s.length))
  const w = Math.min(8, W / wide - 1.5)
  const h = Math.min(3, (H / Math.max(rows.length, 1)) * 0.62)
  return (
    <span className="a-thumb" aria-hidden>
      <svg viewBox={`0 0 ${W} ${H}`}>
        {down.map(([a, b], i) => {
          const [p, q] = [at.get(a)!, at.get(b)!]
          return <path key={i} d={`M${p.x} ${p.y}V${(p.y + q.y) / 2}H${q.x}V${q.y}`} />
        })}
        {[...at].map(([s, { x, y }]) => <rect key={s} className={s ? '' : 'first'} x={x - w / 2} y={y - h / 2} width={w} height={h} rx={h / 3} />)}
      </svg>
    </span>
  )
}
