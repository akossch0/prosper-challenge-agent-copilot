import { expect, test } from 'vitest'
import { textDiff } from './change'

test('only what differs in a text is marked', () => {
  const say = (a: string, b: string) => textDiff(a, b).map((p) => (p.is === 'old' ? `-${p.text}-` : p.is === 'new' ? `+${p.text}+` : p.text)).join(' ')
  expect(say('Ask for the name and the day.', 'Ask for the name and the date.')).toBe('Ask for the name and the -day.- +date.+')
  const long = Array.from({ length: 30 }, (_, i) => `w${i}`).join(' ')
  expect(say(long, `${long} end`)).toBe('… w24 w25 w26 w27 w28 w29 +end+')
  expect(textDiff(long, `${long} end`, true).map((p) => p.text)).toEqual([long, 'end'])
  expect(say('one two three', 'four five six')).toBe('-one two three- +four five six+')
})
