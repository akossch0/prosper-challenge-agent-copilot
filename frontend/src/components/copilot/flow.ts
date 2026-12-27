import { useEffect, useRef, useState } from 'react'

// An answer comes in uneven bursts. Here it flows at an even pace instead: whole words, faster the more of them wait.
// Each word fades in as it is added (.flow in styles.css).

/** Characters per millisecond: at least this, and what waits is caught up with over about CATCH_UP ms. */
const SLOWEST = 0.05
const CATCH_UP = 420
/** With something below it already (a tool's line, a change), the rest comes this fast, so that doesn't get pushed down for long. */
const HURRY = 120
/** The last word has faded in by then. */
const FADED = 260

/** A word with what belongs to it: the mark of its line before it, a link or code as a whole, the space after it. */
const WORD = /\s*(?:(?:[-*]|\d+[.)]|#{1,6}|\|)[ \t]+)*(?:\**(?:\[[^\]\n]*\]\([^)\s]*\)|`[^`\n]+`)\S*|\S+)(?=\s|$)/y
const UNFINISHED = /\s*(?:[-*]|\d+[.)])?\s*\**(?:\[[^\]\n]*(?:\]\([^)\s]*)?|`[^`\n]*)$/y

/** Where the next word ends, or null while it isn't all there. `done`: nothing more comes. */
export function nextWord(text: string, from: number, done: boolean): number | null {
  if (from >= text.length) return null
  if (!done) {
    UNFINISHED.lastIndex = from
    if (UNFINISHED.test(text) && text.length - from < 160) return null
  }
  WORD.lastIndex = from
  const m = WORD.exec(text)
  const to = m ? from + m[0].length : text.length
  return done || to < text.length ? to : null
}

/** The text so far, as if it ended here: bold is bold from its first word on, and a table waits for its first row. */
export function closed(text: string): string {
  const lines = text.split('\n')
  let table = lines.length
  while (table > 0 && lines[table - 1].startsWith('|')) table--
  if (table < lines.length && lines.length - table < 3) return lines.slice(0, table).join('\n')
  const last = text.slice(text.lastIndexOf('\n\n') + 1).replace(/`[^`\n]*`/g, '')
  return (last.match(/\*\*/g)?.length ?? 0) % 2 ? `${text.trimEnd()}**` : text
}

const still = () => document.hidden || matchMedia('(prefers-reduced-motion: reduce)').matches

/** What to show of an answer now. Text that was there when the chat was opened is there at once. */
export function useFlow(text: string, streaming: boolean, followed: boolean): { text: string; flowing: boolean } {
  const [shown, setShown] = useState(text.length)
  const [flowing, setFlowing] = useState(streaming)
  const now = useRef({ text, streaming, followed })
  now.current = { text, streaming, followed }
  useEffect(() => {
    if (!flowing) return
    let at = shown
    let last = performance.now()
    let budget = 0
    let ended = 0
    const step = (t: number) => {
      const { text, streaming, followed } = now.current
      const was = at
      if (still()) at = text.length
      budget += (t - last) * Math.max(SLOWEST, (text.length - at) / (followed ? HURRY : CATCH_UP))
      last = t
      for (let to = nextWord(text, at, !streaming); ; to = nextWord(text, at, !streaming)) {
        // Nothing to say yet: what comes next doesn't come all at once for it.
        if (to === null) budget = 0
        if (to === null || to - at > budget) break
        budget -= to - at
        at = to
      }
      if (at !== was) setShown(at)
      if (streaming || at < text.length) ended = 0
      else ended ||= t
      if (ended && t - ended > FADED) return setFlowing(false)
      frame = requestAnimationFrame(step)
    }
    let frame = requestAnimationFrame(step)
    // A hidden tab draws no frames: all of it is there when it is looked at again.
    const onHidden = () => document.hidden && setShown((at = now.current.text.length))
    document.addEventListener('visibilitychange', onHidden)
    return () => {
      cancelAnimationFrame(frame)
      document.removeEventListener('visibilitychange', onHidden)
    }
  }, [flowing]) // eslint-disable-line react-hooks/exhaustive-deps
  return flowing ? { text: closed(text.slice(0, shown)), flowing } : { text, flowing }
}
