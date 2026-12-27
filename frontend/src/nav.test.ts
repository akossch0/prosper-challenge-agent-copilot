import { describe, expect, it } from 'vitest'
import { fromHash, toHash } from './nav'
import type { Route } from './store'

describe('the page in the URL', () => {
  const pages: [Route, string][] = [
    [{ page: 'agents' }, '#/'],
    [{ page: 'editor', id: 'clinic_scheduler' }, '#/agents/clinic_scheduler'],
    [{ page: 'editor', id: 'a', tab: 'calls' }, '#/agents/a/calls'],
    [{ page: 'editor', id: 'a', tab: 'calls', callId: 'clinic-001' }, '#/agents/a/calls/clinic-001'],
    [{ page: 'editor', id: 'a/b', tab: 'calls', callId: 'c d' }, '#/agents/a%2Fb/calls/c%20d'],
  ]
  it.each(pages)('writes and reads %o', (route, hash) => {
    expect(toHash(route)).toBe(hash)
    expect(fromHash(hash)).toEqual(route)
  })
  it.each(['', '#', '#/', '#/agents', '#/nope/x', '#/new', '#/agents/%E0%A4%A'])('reads %o as the list', (hash) => {
    expect(fromHash(hash)).toEqual({ page: 'agents' })
  })
})
