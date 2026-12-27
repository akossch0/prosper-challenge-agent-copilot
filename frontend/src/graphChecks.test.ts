import { expect, it } from 'vitest'
import py from '../../backend/agent_builder/validation.py?raw'
import { GRAPH_CHECKS, graphChecks, otherProblems } from './graphChecks'

const problems = (...codes: string[]) => codes.map((code) => ({ level: 'warn' as const, text: code, code }))
const states = (...codes: string[]) => new Map(graphChecks(problems(...codes)).map((c) => [c.says, c.state]))

it('names only codes the backend has', () => {
  for (const code of GRAPH_CHECKS.flatMap((c) => c.codes)) expect(py).toContain(`    "${code}",\n`)
})

it('fails the check a problem belongs to and passes the others', () => {
  const s = states('dead_end')
  expect(s.get('Every step leads on or ends the call')).toBe('failed')
  expect([...s.values()].filter((x) => x === 'passed')).toHaveLength(s.size - 1)
})

it('gives no tick for what was not looked at', () => {
  const start = states('missing_start')
  expect([start.get('Every step can be reached from the start'), start.get('Every loop has a way out'), start.get('Every step leads on or ends the call')]).toEqual(['unchecked', 'unchecked', 'passed'])
  expect([...states('no_steps').values()].filter((x) => x === 'passed')).toEqual([])
})

it('hides no problem: what belongs to no check is left over', () => {
  expect(otherProblems(problems('dead_end', 'unknown_tool')).map((p) => p.code)).toEqual(['unknown_tool'])
})
