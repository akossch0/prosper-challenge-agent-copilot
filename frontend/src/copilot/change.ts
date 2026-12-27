// An old text against the new one.

export type Part = { text: string; is: 'same' | 'old' | 'new' | 'cut' }
/** Unchanged words between two changes that are too few to be worth keeping apart. */
const ISLAND = 3
/** With less than this in common, word by word only makes two texts unreadable: the old one, then the new. */
const ALIKE = 0.4
/** Unchanged words shown on each side of a change. */
const AROUND = 6

/** What was taken out and what came in, word by word, with a little of what stayed around it, or with all of it (`whole`). */
export function textDiff(before: string, after: string, whole = false): Part[] {
  const [a, b] = [before.split(/\s+/).filter(Boolean), after.split(/\s+/).filter(Boolean)]
  const n = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0))
  for (let i = a.length - 1; i >= 0; i--) for (let j = b.length - 1; j >= 0; j--) n[i][j] = a[i] === b[j] ? n[i + 1][j + 1] + 1 : Math.max(n[i + 1][j], n[i][j + 1])
  if (n[0][0] < ALIKE * Math.max(a.length, b.length)) return [...(a.length ? [{ text: before, is: 'old' as const }] : []), ...(b.length ? [{ text: after, is: 'new' as const }] : [])]
  type Run = { same: string[]; old: string[]; new: string[] }
  const runs: Run[] = [{ same: [], old: [], new: [] }]
  for (let i = 0, j = 0; i < a.length || j < b.length; ) {
    const last = runs[runs.length - 1]
    if (i < a.length && j < b.length && a[i] === b[j]) {
      if (last.old.length || last.new.length) runs.push({ same: [a[i]], old: [], new: [] })
      else last.same.push(a[i])
      i++
      j++
    } else if (j >= b.length || (i < a.length && n[i + 1][j] >= n[i][j + 1])) last.old.push(a[i++])
    else last.new.push(b[j++])
  }
  const merged: Run[] = []
  for (const r of runs) {
    const prev = merged[merged.length - 1]
    if (prev && (r.old.length || r.new.length) && r.same.length <= ISLAND && (prev.old.length || prev.new.length)) {
      prev.old.push(...r.same, ...r.old)
      prev.new.push(...r.same, ...r.new)
    } else merged.push(r)
  }
  const out: Part[] = []
  merged.forEach((r, k) => {
    const [first, lastRun] = [k === 0, k === merged.length - 1 && !r.old.length && !r.new.length]
    const [head, tail] = [first ? 0 : AROUND, lastRun ? 0 : AROUND]
    if (!whole && r.same.length > head + tail + 3) {
      if (head) out.push({ text: r.same.slice(0, head).join(' '), is: 'same' })
      out.push({ text: '…', is: 'cut' })
      if (tail) out.push({ text: r.same.slice(-tail).join(' '), is: 'same' })
    } else if (r.same.length) out.push({ text: r.same.join(' '), is: 'same' })
    if (r.old.length) out.push({ text: r.old.join(' '), is: 'old' })
    if (r.new.length) out.push({ text: r.new.join(' '), is: 'new' })
  })
  return out
}
