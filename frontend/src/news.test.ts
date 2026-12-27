import { describe, expect, it } from 'vitest'
import type { AgentSummary } from './api'
import { needsYou, newsLine, rowsOf, shownName, type News } from './news'

const agent = (news: News | null, rest: Partial<AgentSummary> = {}): AgentSummary => ({ id: 'a', name: 'A', latest_version: 1, updated_at: '', problem_count: 0, drafted_name: null, first_draft: false, outline: { steps: 2, arrows: [[0, 1]] }, news, ...rest })
const finding: News = { kind: 'finding', id: 'f', title: 'Appointment cancelled before one was booked', group: 'suggested', came_back: false, chat_id: null, calls: 13, of: 17, more: 0 }

describe('the news line', () => {
  it.each<[AgentSummary, string, boolean]>([
    [agent(finding), 'Appointment cancelled before one was booked · 13 of 17 calls', true],
    [agent({ ...finding, came_back: true, of: null, calls: 1, more: 2 }), 'Came back · Appointment cancelled before one was booked · 1 call · 2 more', true],
    [agent({ kind: 'change', chat_id: 'c', title: 'Lakeside', first: true }), 'First draft ready to review', true],
    [agent({ kind: 'unfinished', chat_id: 'c', title: 'Lakeside', first: true }), 'First draft not finished, waits for you', true],
    [agent({ kind: 'working', chat_id: 'c', on: 'tests' }), 'Test calls are running', false],
    [agent({ kind: 'unchecked', calls: 165 }), '165 calls not checked yet', false],
    [agent(null), 'Nothing new', false],
    [agent(null, { outline: { steps: 0, arrows: [] } }), 'No steps yet', false],
  ])('%#', (a, line, waits) => {
    expect(newsLine(a)).toBe(line)
    expect(needsYou(a)).toBe(waits)
  })
  it('names an agent after its first draft', () => {
    expect(shownName(agent(null, { drafted_name: 'Cedar Grove' }))).toBe('Cedar Grove')
  })
})

describe('the small graph', () => {
  it('puts each step in its row and leaves out arrows that lead back', () => {
    expect(rowsOf({ steps: 5, arrows: [[0, 1], [0, 2], [1, 3], [2, 3], [3, 0]] })).toEqual({ rows: [[0], [1, 2], [3]], down: [[0, 1], [0, 2], [1, 3], [2, 3]] })
    expect(rowsOf({ steps: 0, arrows: [] })).toEqual({ rows: [], down: [] })
  })
})
