import { describe, expect, it } from 'vitest'
import { atWords, fullBounds, labelSize, layout, looseSteps, sideSteps, TAG_ROW, type Box, type Layout } from './layout'
import { addStep, addStepAfter, findStep } from './logic'
import { mergeForPreview } from './preview'
import { baselines, chain } from './testing'

const sizeOf = () => ({ w: 250, h: 66 })
const overlap = (a: Box, b: Box) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h

/** Every arrow that crosses a card other than its own two, sampled along the corners and runs of its path. */
function overCards(lay: Layout): string[] {
  return lay.edges.flatMap((e) => {
    if (e.kind !== 'forward') return []
    const n = [...e.path.matchAll(/-?[\d.]+/g)].map(Number)
    const pts = Array.from({ length: n.length / 2 }, (_, i) => ({ x: n[2 * i], y: n[2 * i + 1] }))
    const spots = pts.slice(1).flatMap((q, i) => Array.from({ length: 21 }, (_, k) => ({ x: pts[i].x + ((q.x - pts[i].x) * k) / 20, y: pts[i].y + ((q.y - pts[i].y) * k) / 20 })))
    const hit = Object.entries(lay.boxes).find(([name, b]) => name !== e.source && name !== e.target && spots.some((p) => p.x > b.x && p.x < b.x + b.w && p.y > b.y && p.y < b.y + b.h))
    return hit ? [`${e.id} over ${hit[0]}`] : []
  })
}

/** Straight pieces of an arrow that are neither level nor upright. Corners are curves, so there should be none. */
function slanted(lay: Layout): string[] {
  return lay.edges.flatMap((e) => {
    let at = { x: 0, y: 0 }
    const bad: string[] = []
    for (const [, cmd, rest] of e.path.matchAll(/([MLQC])([^MLQC]*)/g)) {
      const n = [...rest.matchAll(/-?[\d.]+/g)].map(Number)
      const to = { x: n[n.length - 2], y: n[n.length - 1] }
      if (cmd === 'L' && Math.abs(to.x - at.x) > 1 && Math.abs(to.y - at.y) > 1) bad.push(`${e.id}: ${Math.round(at.x)},${Math.round(at.y)} to ${Math.round(to.x)},${Math.round(to.y)}`)
      at = to
    }
    return bad
  })
}

describe.each(Object.keys(baselines))('%s', (id) => {
  const lay = layout(baselines[id](), { sizeOf, key: `test-${id}` })

  it('is laid out exactly as before', () => {
    expect(lay).toMatchSnapshot()
  })

  it('runs no arrow over a card it does not belong to', () => {
    expect(overCards(lay)).toEqual([])
  })

  it('draws every straight run level or upright', () => {
    expect(slanted(lay)).toEqual([])
  })

  it('has no overlapping cards, and an arrow per connected pair', () => {
    const boxes = Object.values(lay.boxes)
    boxes.forEach((a, i) => boxes.slice(i + 1).forEach((b) => expect(overlap(a, b)).toBe(false)))
    const pairs = new Set(baselines[id]().nodes.flatMap((n) => n.edges.map((e) => `${n.name}->${e.target}`)))
    expect(lay.edges).toHaveLength(pairs.size)
  })
})

it('ranks a chain downwards', () => {
  const { boxes } = layout(chain(), { sizeOf })
  expect(boxes.a.y).toBeLessThan(boxes.b.y)
  expect(boxes.b.y).toBeLessThan(boxes.c.y)
})

it('puts a step nothing leads to at the side', () => {
  const d = chain()
  addStep(d)
  expect(looseSteps(d)).toEqual(['new_step'])
  expect(sideSteps(d)).toEqual(['new_step'])
})

it('keeps the order of siblings when an unrelated step is added', () => {
  const d = baselines.clinic_scheduler()
  const order = (names: string[]) => {
    const { boxes } = layout(d, { sizeOf, key: 'sticky' })
    return [...names].sort((a, b) => boxes[a].x - boxes[b].x)
  }
  const siblings = ['find_existing_for_cancel', 'find_existing_for_reschedule', 'book_reason']
  const before = order(siblings)
  addStepAfter(d, 'pick_slot')
  expect(order(siblings)).toEqual(before)
})

it('a proposed step two rows down is reached around the cards between, with every label clear', () => {
  const cur = baselines.clinic_scheduler()
  layout(cur, { sizeOf, key: 'preview' })
  const next = structuredClone(cur)
  const pick = findStep(next, 'pick_slot')!
  next.nodes.push({ ...structuredClone(pick), id: 's_move', name: 'move_appointment', edges: [{ ...structuredClone(pick.edges[0]), id: 't_moved', function: 'appointment_moved' }] })
  findStep(next, 'find_existing_for_reschedule')!.edges[0].target = 'move_appointment'
  const lay = layout(mergeForPreview(cur, next).doc, { sizeOf, key: 'preview' })
  expect(overCards(lay)).toEqual([])
})

/** Pairs of labels, or a label and a card, that cover each other. */
function covered(lay: Layout): string[] {
  const labels = lay.edges.filter((e) => e.labels.length).map((e) => {
    const { w, h } = labelSize(e.labels)
    return { id: e.id, ...(e.kind === 'self' ? { x: e.lx - w, y: e.ly - h } : { x: e.lx - w / 2, y: e.ly - h / 2 }), w, h }
  })
  const cards = Object.entries(lay.boxes).map(([id, b]) => ({ id, ...b }))
  return labels.flatMap((l, i) => [...labels.slice(i + 1), ...cards].filter((o) => overlap(l, o)).map((o) => `${l.id} on ${o.id}`))
}

it.each(Object.keys(baselines))('%s: the ways back up are tags, and take no room', (id) => {
  const doc = baselines[id]()
  const lay = layout(doc, { sizeOf, key: `tags-${id}` })
  const tucked = lay.edges.filter((e) => e.tucked)
  expect(tucked.map((e) => `${e.source}->${e.target}`).sort()).toEqual(Object.entries(lay.tags).flatMap(([from, tags]) => tags.map((t) => `${from}->${t.target}`)).sort())
  for (const [name, tags] of Object.entries(lay.tags)) expect(lay.boxes[name].h).toBe(66 + TAG_ROW * tags.length)
  // The drawing ends at its cards and the arrows drawn at rest.
  const boxes = Object.values(lay.boxes)
  const rest = lay.edges.filter((e) => !e.tucked).flatMap((e) => [...along(e.path).map((q) => q.x), e.lx - labelSize(e.labels).w / 2, e.lx + labelSize(e.labels).w / 2])
  expect(lay.bounds.x0).toBeGreaterThanOrEqual(Math.min(...boxes.map((b) => b.x), ...rest) - 13)
  expect(lay.bounds.x1).toBeLessThanOrEqual(Math.max(...boxes.map((b) => b.x + b.w), ...rest) + 13)
})

it.each(Object.keys(baselines))('%s: with the ways back up drawn, no arrow runs through the words of another', (id) => {
  const lay = layout(baselines[id](), { sizeOf, key: `drawn-${id}` })
  const bad = lay.edges.flatMap((e) =>
    lay.edges.filter((o) => o !== e && (o.tucked || e.tucked) && along(e.path).some((q) => {
      const { w, h } = labelSize(o.labels, false)
      const [cx, cy] = o.kind === 'self' ? [o.lx - w / 2, o.ly - h / 2] : [o.lx, o.ly]
      return Math.abs(q.x - cx) < w / 2 - 2 && Math.abs(q.y - cy) < h / 2 - 2
    })).map((o) => `${e.id} through ${o.id}`))
  expect(bad).toEqual([])
  // Nor along a card: it only touches the two it connects, where it starts and ends.
  for (const e of lay.edges.filter((e) => e.kind === 'back')) {
    const pts = along(e.path)
    const [from, to] = [pts[0], pts[pts.length - 1]]
    for (const q of pts) {
      if (Math.min(Math.hypot(q.x - from.x, q.y - from.y), Math.hypot(q.x - to.x, q.y - to.y)) < 24) continue
      for (const b of Object.values(lay.boxes)) expect(q.x > b.x - 6 && q.x < b.x + b.w + 6 && q.y > b.y - 6 && q.y < b.y + b.h + 6, `${e.id} at ${q.x},${q.y}`).toBe(false)
    }
  }
  // And the bounds for showing all of it take it all in.
  const b = fullBounds(lay)
  for (const e of lay.edges) for (const q of along(e.path)) expect(q.x >= b.x0 && q.x <= b.x1 && q.y >= b.y0 && q.y <= b.y1).toBe(true)
})

it('arrows into the same step join on one line, below their labels', () => {
  const lay = layout(baselines.appointment_reminder(), { sizeOf, key: 'join' })
  const into = lay.edges.filter((e) => e.target === 'closing' && !e.tucked)
  const top = lay.boxes.closing.y
  expect(into.length).toBeGreaterThan(2)
  for (const e of into) {
    const runs = [...e.path.matchAll(/Q [\d.-]+ ([\d.-]+)/g)].map((m) => Number(m[1]))
    if (runs.length) expect(top - runs[runs.length - 1]).toBeCloseTo(24, 0)
    expect(e.ly + labelSize(e.labels).h / 2).toBeLessThanOrEqual(top - 24)
  }
})

/** Points along a drawn path, a few px apart. */
function along(path: string): { x: number; y: number }[] {
  const out: { x: number; y: number }[] = []
  let at = { x: 0, y: 0 }
  for (const [, cmd, rest] of path.matchAll(/([MLQC])([^MLQC]*)/g)) {
    const n = [...rest.matchAll(/-?[\d.]+/g)].map(Number)
    const pts = [at, ...Array.from({ length: n.length / 2 }, (_, i) => ({ x: n[2 * i], y: n[2 * i + 1] }))]
    at = pts[pts.length - 1]
    if (cmd === 'M') continue
    const steps = Math.ceil(pts.slice(1).reduce((d, q, i) => d + Math.hypot(q.x - pts[i].x, q.y - pts[i].y), 0) / 4) || 1
    for (let k = 0; k <= steps; k++) {
      let row = pts
      while (row.length > 1) row = row.slice(1).map((q, i) => ({ x: row[i].x + ((q.x - row[i].x) * k) / steps, y: row[i].y + ((q.y - row[i].y) * k) / steps }))
      out.push(row[0])
    }
  }
  return out
}

/** Labels whose own arrow doesn't run through the words. */
const strays = (lay: Layout) =>
  lay.edges
    .filter((e) => e.labels.length && e.kind !== 'self' && !along(e.path).some((q) => atWords(e, q)))
    .map((e) => `${e.id} at ${Math.round(e.lx)},${Math.round(e.ly)}`)

it.each(Object.keys(baselines))('%s: every label is on its own arrow, wherever any one arrow is led', (id) => {
  const doc = baselines[id]()
  const bad = strays(layout(doc, { sizeOf, key: `led-${id}` }))
  for (const n of doc.nodes)
    for (const e of n.edges)
      for (const to of doc.nodes) {
        const key = `led-${e.id}-${to.name}`
        layout(doc, { sizeOf, key })
        const next = structuredClone(doc)
        findStep(next, n.name)!.edges.find((x) => x.id === e.id)!.target = to.name
        bad.push(...strays(layout(next, { sizeOf, key })).map((x) => `${n.name}.${e.function} to ${to.name}: ${x}`))
      }
  expect(bad).toEqual([])
})

it.each(Object.keys(baselines))('%s: no label is covered after deleting any one arrow', (id) => {
  const doc = baselines[id]()
  const bad: string[] = []
  for (const n of doc.nodes)
    for (const e of n.edges) {
      const key = `delete-${e.id}`
      layout(doc, { sizeOf, key })
      const next = structuredClone(doc)
      const from = findStep(next, n.name)!
      from.edges = from.edges.filter((x) => x.id !== e.id)
      bad.push(...covered(layout(next, { sizeOf, key })).map((x) => `without ${n.name}.${e.function}: ${x}`))
    }
  expect(bad).toEqual([])
})

it.each(Object.keys(baselines))('%s: no arrow turns aside behind the label of its neighbour', (id) => {
  const lay = layout(baselines[id](), { sizeOf, key: `turn-${id}` })
  const forward = lay.edges.filter((e) => e.kind === 'forward')
  const bad = forward.flatMap((e) => {
    const [, x, y] = e.path.match(/Q ([\d.-]+) ([\d.-]+)/) ?? []
    return x === undefined ? [] : forward.filter((o) => o !== e && o.source === e.source && atWords(o, { x: Number(x), y: Number(y) })).map((o) => `${e.id} behind ${o.id}`)
  })
  expect(bad).toEqual([])
})

it('an arrow led to another step and back leaves the graph as it was', () => {
  const d = baselines.clinic_scheduler()
  const before = layout(d, { sizeOf, key: 'there-and-back' })
  const book = findStep(d, 'ask_intent')!.edges.find((e) => e.function === 'book_appointment')!
  book.target = 'transfer'
  layout(d, { sizeOf, key: 'there-and-back' })
  book.target = 'book_reason'
  expect(layout(d, { sizeOf, key: 'there-and-back' })).toEqual(before)
})

describe('arrows that lead back up keep their corners and their label', () => {
  const labelled = (lay: Layout) =>
    lay.edges.filter((e) => e.kind === 'back').map((e) => {
      const n = [...e.path.matchAll(/-?[\d.]+/g)].map(Number)
      const xs = n.filter((_, i) => i % 2 === 0)
      return e.lx >= Math.min(...xs) - 1 && e.lx <= Math.max(...xs) + 1
    })

  it('after redirecting an arrow and back', () => {
    const d = baselines.clinic_scheduler()
    const book = findStep(d, 'ask_intent')!.edges.find((e) => e.function === 'book_appointment')!
    layout(d, { sizeOf, key: 'redirect' })
    for (const target of ['find_slots', 'pick_slot', 'transfer', 'book_reason']) {
      book.target = target
      const lay = layout(d, { sizeOf, key: 'redirect' })
      expect([target, slanted(lay)]).toEqual([target, []])
      expect(labelled(lay)).not.toContain(false)
    }
  })

  it('after changing the start step', () => {
    const d = baselines.claim_status_caller()
    for (const n of d.nodes) {
      d.initial_node = n.name
      const lay = layout(d, { sizeOf, key: 'start' })
      expect([n.name, slanted(lay)]).toEqual([n.name, []])
      expect(labelled(lay)).not.toContain(false)
    }
  })
})
