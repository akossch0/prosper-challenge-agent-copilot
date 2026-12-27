import { flushSync } from 'react-dom'

let last = 0
/** The next page, until the browser has taken its picture of this one and lets it in. */
let pending: (() => void) | null = null

/** Somebody went on before the next page was in. It comes in now, or with `drop` not at all. */
export function settleGlide(drop?: boolean) {
  const change = pending
  pending = null
  if (!drop) change?.()
}

/**
 * From one page to another in one movement: the box and the copilot's sign move to where they are on the next one
 * (styles.css, "From page to page"). A browser that can't do that, or somebody who wants less motion, gets the next
 * page at once.
 */
export function glide(change: () => void) {
  if (typeof document === 'undefined' || !document.startViewTransition || document.hidden || matchMedia('(prefers-reduced-motion: reduce)').matches) return change()
  const root = document.documentElement
  const mine = ++last
  root.dataset.glide = ''
  pending = change
  const t = document.startViewTransition(() => {
    if (pending === change) flushSync(() => settleGlide())
    // Nowhere for the box to go (the chat is closed): it fades with its page.
    if (![...document.querySelectorAll('.cp-compose')].some((el) => el.checkVisibility())) root.dataset.glide = 'alone'
  })
  // Skipped, because another one began: that one takes over.
  t.ready.catch(() => undefined)
  void t.finished.finally(() => {
    if (mine === last) delete root.dataset.glide
  })
}
