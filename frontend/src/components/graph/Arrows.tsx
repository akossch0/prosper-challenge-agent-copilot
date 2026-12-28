import type { RefObject } from 'react'
import type { LaidEdge, Layout } from '../../layout'
import { akey, type Motion } from '../../motion'
import type { Marks } from '../../preview'

/** The arrowheads. They live outside the canvas so every arrow can use them. */
export function ArrowMarkers() {
  return (
    <svg width="0" height="0" style={{ position: 'absolute' }} aria-hidden>
      <defs>
        <marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="11" markerHeight="11" markerUnits="userSpaceOnUse" orient="auto-start-reverse">
          <path d="M 0 0 L 10 5 L 0 10 z" className="arr-tip rest" />
        </marker>
        {([['added', 18], ['changed', 18], ['removed', 11]] as const).map(([m, size]) => (
          <marker key={m} id={`arr-${m}`} viewBox="0 0 10 10" refX="8" refY="5" markerWidth={size} markerHeight={size} markerUnits="userSpaceOnUse" orient="auto-start-reverse">
            <path d="M 0 0 L 10 5 L 0 10 z" className={`arr-tip ${m}`} />
          </marker>
        ))}
        <marker id="arr-on" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="11" markerHeight="11" markerUnits="userSpaceOnUse" orient="auto-start-reverse">
          <path d="M 0 0 L 10 5 L 0 10 z" style={{ fill: 'var(--blue)' }} />
        </marker>
      </defs>
    </svg>
  )
}

/** Every arrow of the layout, plus the ghosts of the ones an edit just removed. `probe` measures paths for the bend. */
export function Arrows({ lay, edges, peeked, faded, quiet, motion, probe, isOn, taken, takenKey, marks, attrs, onClick, inPlace }: { /** Steps come in one by one, and their arrows draw after them. */ inPlace?: boolean; /** The arrows to draw: without the ones that lead back up, unless asked for. */ edges: LaidEdge[]; /** Lit because a step it connects, or its tag, is pointed at. */ peeked: (e: LaidEdge) => boolean; /** Steps back while another step is pointed at. */ faded: (e: LaidEdge) => boolean; /** Steps back a little while a call takes another way. */ quiet: (e: LaidEdge) => boolean; /** A previewed change: what it does to each transition. */ marks?: Marks; lay: Layout; motion: Motion | null; probe: RefObject<SVGPathElement | null>; isOn: (e: LaidEdge) => boolean; /** The arrow a running call takes right now. */ taken: (e: LaidEdge) => boolean; /** Another one each time, also when it takes the same arrow again. */ takenKey: number; attrs: (e: LaidEdge) => object; /** A click beside a label is one on the canvas. */ onClick: () => void }) {
  const weight = (e: LaidEdge) => (isOn(e) || peeked(e) ? 2 : marks && e.labels.some((l) => marks.edges.get(l.id)) ? 1 : 0)
  return (
    <svg className="edge-layer" width={lay.width} height={lay.height} style={{ position: 'absolute', left: 0, top: 0, overflow: 'visible' }}>
      {/* Measures paths for the bend; never drawn. */}
      <path ref={probe} d="M0 0" style={{ display: 'none' }} />
      {motion?.edgeGhosts.map((g) => (
        <path key={g.key} d={g.path} pathLength={g.retract ? 1 : undefined} className={`edge-path ${g.kind} ghost ${g.retract ? 'retract' : 'fade'}`} markerEnd={g.retract ? undefined : 'url(#arr)'} />
      ))}
      {/* The ones that say something come last: where arrows share a trunk, theirs is the one you see. */}
      {[...edges].sort((a, b) => weight(a) - weight(b)).map((e) => {
          const k = akey(e)
          const on = isOn(e)
          const peek = !on && peeked(e)
          const acc = motion?.accentEdges.has(k) ? motion.accent : null
          // An arrow shared by several transitions shows the one that says most.
          const mark = marks && (['added', 'changed', 'removed'] as const).find((m) => e.labels.some((l) => marks.edges.get(l.id) === m) && (m !== 'removed' || e.labels.every((l) => marks.edges.get(l.id) === m)))
          const cls = `edge-path ${mark ?? ''} ${e.kind} ${e.tucked ? 'tucked' : ''} ${on ? 'on' : ''} ${peek ? 'peek' : ''} ${faded(e) ? 'off' : quiet(e) ? 'quiet' : marks && !mark && !on && !peek ? 'far' : ''} ${taken(e) ? 'flash' : ''} ${acc ? `accent-${acc}` : ''}`
          const marker = mark ? `url(#arr-${mark})` : on || peek || acc === 'on' ? 'url(#arr-on)' : 'url(#arr)'
          // Keyed by its first transition, so an arrow that changes target is the same element and bends.
          return <path key={k} data-k={k} pathLength={inPlace ? 1 : undefined} data-marker={marker} d={e.path} className={cls} markerEnd={motion?.draw.has(k) ? undefined : marker} />
        })}
      {/* What the pointer meets: wider than the line, and always in the same order, so lighting one doesn't swap them. */}
      {edges.map((e) => <path key={`hit-${akey(e)}`} d={e.path} className="edge-hit" {...attrs(e)} onClick={onClick} />)}
      {edges.filter(taken).map((e) => <path key={`run-${takenKey}`} d={e.path} pathLength={1} className="edge-run" />)}
    </svg>
  )
}
