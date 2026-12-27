import { expect, test } from 'vitest'
import { choices } from './choices'

test('a question with numbered answers becomes choices, a plain list does not', () => {
  expect(choices('My change cancels it. Which do you want?\n\n1. Cancel it\n2. Leave it')).toEqual({ text: 'My change cancels it. Which do you want?', options: ['Cancel it', 'Leave it'] })
  expect(choices('I did two things:\n1. Read it\n2. Fixed it')).toBeNull()
  expect(choices('Shall I go on?')).toBeNull()
})
