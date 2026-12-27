// Where a chat's cards go: an open change is always last. One that was decided on, or that a newer one took the place of,
// stays with the turn it belongs to.

import type { Item, Proposal } from './types'

const isOpen = (p: Proposal) => p.state === 'building' || p.state === 'checking' || p.state === 'ready'

export type Placed = { /** By the item a card comes right after. */ after: Record<string, Proposal[]>; last: Proposal[] }

export function placeCards(items: Item[], cards: Proposal[]): Placed {
  const out: Placed = { after: {}, last: [] }
  const upTo = (at: string) => items.findLastIndex((i) => Date.parse(i.at) <= Date.parse(at))
  /** The last item of the turn an item is in. */
  const endOf = (from: number) => {
    const next = items.findIndex((i, n) => n > from && i.type === 'user')
    return next < 0 ? items.length - 1 : next - 1
  }
  for (const p of [...cards].sort((a, b) => Number(isOpen(a)) - Number(isOpen(b)) || a.created_at.localeCompare(b.created_at))) {
    const made = items.findLastIndex((i) => i.type === 'tool' && i.refs?.proposal_id === p.id)
    // It stood below everything until it was applied: there it stays.
    const from = p.record ? upTo(p.record.applied_at) : made >= 0 ? made : upTo(p.created_at)
    const at = endOf(from)
    if (isOpen(p) || at === items.length - 1) out.last.push(p)
    else (out.after[items[at]?.id ?? ''] ??= []).push(p)
  }
  return out
}

/** One key for a change and those it took the place of, so that revising moves the card and doesn't make a new one. */
export function cardKey(p: Proposal, cards: Proposal[]): string {
  if (p.state === 'replaced') return `${p.id}-was`
  let first = p
  for (let n = 0; n < cards.length; n++) {
    const before = cards.find((x) => x.replaced_by === first.id)
    if (!before) break
    first = before
  }
  return first.id
}
