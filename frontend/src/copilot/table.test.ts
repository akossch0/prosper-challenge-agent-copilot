import { expect, test } from 'vitest'
import { tableOf } from './table'

test('a table the copilot writes is one, also while its rows still come in', () => {
  const lines = ['| Call | How it ended |', '|---|:---|', '| `111` | Front desk |', '| `113` |']
  expect(tableOf(lines)).toEqual({ head: ['Call', 'How it ended'], rows: [['`111`', 'Front desk'], ['`113`']] })
  expect(tableOf(lines.slice(0, 2))?.rows).toEqual([])
})

test('a line with a bar, or a list, is not a table', () => {
  expect(tableOf(['Morning | afternoon'])).toBeNull()
  expect(tableOf(['One | two', '- three'])).toBeNull()
})
