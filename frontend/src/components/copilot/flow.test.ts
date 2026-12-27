import { describe, expect, it } from 'vitest'
import { closed, nextWord } from './flow'

/** All words of a text, as they are added. */
function words(text: string, done = true) {
  const out: string[] = []
  for (let at = 0, to = nextWord(text, 0, done); to !== null; at = to, to = nextWord(text, at, done)) out.push(text.slice(at, to))
  return out
}

describe('an answer, word by word', () => {
  it('loses nothing', () => {
    const text = 'On v3, **13 of 17** did:\n\n- **Two** kept `a b`, see [the docs](https://x.y/z).\n2. Next - then\n\n| a | b |\n|---|---|\n| 1 | 2 |\n'
    expect(words(text).join('')).toBe(text)
  })
  it('keeps the mark of a line, a link and code with their word', () => {
    expect(words('So:\n- **Two callers** use `a b` or [the docs](https://x.y/z).')).toEqual(['So:', '\n- **Two', ' callers**', ' use', ' `a b`', ' or', ' [the docs](https://x.y/z).'])
  })
  it('waits for the rest of a word, a link and code, until nothing more comes', () => {
    expect(words('Call the cli', false)).toEqual(['Call', ' the'])
    expect(words('See [the docs](https://x', false)).toEqual(['See'])
    expect(words('See [the docs](https://x.y/z)', false)).toEqual(['See'])
    expect(words('Use `book appointment now', false)).toEqual(['Use'])
    expect(words('See [the docs', true).join('')).toBe('See [the docs')
  })
  it('does not wait forever for a bracket that stays open', () => {
    expect(words(`A [${'word '.repeat(60)}`, false).length).toBeGreaterThan(20)
  })
})

describe('the text so far', () => {
  it('is bold from the first word on', () => {
    expect(closed('On **13 of ')).toBe('On **13 of**')
    expect(closed('On **13 of 17** calls')).toBe('On **13 of 17** calls')
    expect(closed('a `**` b')).toBe('a `**` b')
  })
  it('shows a table from its first row on', () => {
    expect(closed('Look:\n\n| a | b |\n|---|')).toBe('Look:\n\n'.slice(0, -1))
    expect(closed('Look:\n\n| a | b |\n|---|---|\n| 1')).toContain('| 1')
  })
})
