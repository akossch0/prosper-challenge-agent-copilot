import { describe, expect, it } from 'vitest'
import * as L from './logic'
import { edge } from './defaults'
import { chain } from './testing'
import type { AgentDoc } from './types'

const targets = (d: ReturnType<typeof chain>) => Object.fromEntries(d.nodes.map((n) => [n.name, n.edges.map((e) => e.target)]))

describe('names', () => {
  it('turns keys into words and words into keys', () => {
    expect(L.humanize('verify_identity')).toBe('Verify identity')
    expect(L.toKey('  Verify Identity! ')).toBe('verify_identity')
    expect(L.plural(1, 'step')).toBe('1 step')
    expect(L.plural(2, 'CALL', 'CALLS')).toBe('2 CALLS')
  })

  it('keeps the capitals typed, and gives them back', () => {
    for (const typed of ['Greeting QA', 'NPI check', 'Verify identity', 'Verify Identity', 'Check DOB', 'A', 'QA']) expect(L.humanize(L.nameKey(typed))).toBe(typed)
    expect(L.nameKey('Greeting QA')).toBe('greeting_QA')
    expect(L.nameKey('NPI check')).toBe('NPI_check')
    // Names without inner capitals become all lowercase.
    expect(L.nameKey('  Verify identity! ')).toBe('verify_identity')
  })

  it('treats names that differ only in capitals as the same name', () => {
    const d = chain()
    expect(L.renameStep(d, 'b', 'Check QA')).toBeNull()
    expect(d.nodes[0].edges[0].target).toBe('check_QA')
    expect(L.renameStep(d, 'c', 'check qa')).toMatch(/already exists/)
    expect(L.nameClash(d, 'a', 'TO_B')).toMatch(/already has a transition/)
    // Only the capitals of its own name: allowed, and a made-up transition name follows.
    L.connect(d, 'a', 'check_QA')
    expect(d.nodes[0].edges[1].function).toBe('go_to_check_QA')
    expect(L.renameStep(d, 'check_QA', 'Check qa')).toBeNull()
    expect(d.nodes[0].edges[1]).toMatchObject({ function: 'go_to_check_qa', target: 'check_qa' })
    expect(L.connect(d, 'a', 'check_qa')).toBeTruthy()
    expect(d.nodes[0].edges[2].function).toBe('go_to_check_qa_2')
  })

  it('refuses a transition name that clashes with a sibling, a tool or a global', () => {
    const d = chain()
    d.nodes[0].tools.push('lookup_claim')
    d.global_edges.push(edge('emergency', '', 'c', {}, []))
    expect(L.nameClash(d, 'a', 'to_b')).toMatch(/already has a transition/)
    expect(L.nameClash(d, 'a', 'to_b', d.nodes[0].edges[0])).toBeNull()
    expect(L.nameClash(d, 'a', 'lookup_claim')).toMatch(/already has a tool/)
    expect(L.nameClash(d, 'a', 'emergency')).toMatch(/global transition/)
    expect(L.nameClash(d, null, 'to_c')).toMatch(/^B already/)
    expect(L.toolClash(d, 'a', 'to_b')).toMatch(/already has a transition/)
  })
})

describe('steps', () => {
  it('renames a step and every reference, including the names the editor made up', () => {
    const d = chain()
    L.connect(d, 'c', 'a')
    d.global_edges.push(edge('any_to_a', '', 'a', {}, []))
    expect(L.renameStep(d, 'a', 'Start here')).toBeNull()
    expect(d.initial_node).toBe('start_here')
    expect(d.nodes[2].edges[0]).toMatchObject({ function: 'go_to_start_here', target: 'start_here' })
    expect(d.global_edges[0]).toMatchObject({ function: 'any_to_start_here', target: 'start_here' })
    expect(L.renameStep(d, 'b', 'c')).toMatch(/already exists/)
    expect(L.renameStep(d, 'b', ' ')).toMatch(/empty/)
    expect(L.renameStep(d, 'b', 'x'.repeat(65))).toMatch(/64 characters/)
  })

  it('undoes an insert on an arrow by deleting the inserted step', () => {
    const d = chain()
    const before = L.clone(d)
    expect(L.insertStep(d, 'a', 't_ab')).toBe('new_step')
    expect(targets(d)).toEqual({ a: ['new_step'], new_step: ['b'], b: ['c'], c: [] })
    L.deleteStepHealed(d, 'new_step', 'b')
    expect(L.same(d, before)).toBe(true)
  })

  it('deletes a step by moving or removing what led to it, and moves the start', () => {
    const removed = chain()
    L.deleteStepHealed(removed, 'b', null)
    expect(targets(removed)).toEqual({ a: [], c: [] })
    const start = chain()
    L.deleteStepHealed(start, 'a', 'b')
    expect(start.initial_node).toBe('b')
  })

  it('lists what points into a step', () => {
    const d = chain()
    d.global_edges.push({ ...edge('stop', '', 'a', {}, []), id: 'g' })
    expect(L.incoming(d, 'a')).toEqual([{ kind: 'start' }, { kind: 'global', id: 'g', fn: 'stop' }])
    expect(L.incoming(d, 'b')).toEqual([{ kind: 'edge', source: 'a', id: 't_ab', fn: 'to_b' }])
    expect(L.waysOut(d.nodes[0])).toEqual(['b'])
  })

  it('adds steps with free names', () => {
    const d = chain()
    expect(L.addStep(d)).toBe('new_step')
    expect(L.addStepAfter(d, 'a')).toBe('new_step_2')
    expect(d.nodes.map((n) => n.name)).toEqual(['a', 'new_step_2', 'b', 'c', 'new_step'])
  })

  it('knows when a step hangs up', () => {
    const d = chain()
    expect(L.endsCall(d.nodes[2])).toBe(true)
    d.nodes[2].post_actions = [{ type: 'tts_say' }]
    expect(L.endsCall(d.nodes[2])).toBe(false)
    d.nodes[2].post_actions.push({ type: 'end_conversation' })
    expect(L.endsCall(d.nodes[2])).toBe(true)
  })
})

describe('transitions', () => {
  it('retargets, renaming only names the editor made up', () => {
    const d = chain()
    const auto = L.connect(d, 'a', 'b')!
    L.retarget(d, 'a', ['t_ab', auto], 'c')
    expect(d.nodes[0].edges.map((e) => [e.function, e.target])).toEqual([['to_b', 'c'], ['go_to_c', 'c']])
  })
})

describe('describing edits', () => {
  const after = (fn: (d: ReturnType<typeof chain>) => void) => {
    const d = chain()
    fn(d)
    return L.describeEdit(chain(), d)
  }
  it('says what changed in a few words', () => {
    expect(after((d) => void L.renameStep(d, 'b', 'middle'))).toBe('renamed B to Middle')
    expect(after((d) => L.deleteStepHealed(d, 'b', 'c'))).toBe('deleted B')
    expect(after((d) => void L.addStep(d))).toBe('added New step')
    expect(after((d) => L.retarget(d, 'a', ['t_ab'], 'c'))).toBe('pointed To b at C')
    expect(after((d) => void (d.initial_node = 'b'))).toBe('made B the start')
    expect(after((d) => void (d.nodes[0].task_messages[0].content = 'x'))).toBe('edited A')
    expect(after((d) => void (d.persona = 'x'))).toBe('edited the agent settings')
  })
  it('detects a single rename', () => {
    const d = chain()
    L.renameStep(d, 'b', 'middle')
    expect(L.detectRename(chain(), d)).toEqual({ from: 'b', to: 'middle' })
    expect(L.detectRename(chain(), chain())).toBeNull()
  })
})

it('compares documents whatever their key order', () => {
  expect(L.stableJson({ b: 1, a: { d: 1, c: 2 } })).toBe('{"a":{"c":2,"d":1},"b":1}')
  expect(L.fmtDuration(75_400)).toBe('1:15')
})

it('names in a sentence read as names, call ids stay', () => {
  expect(L.plainNames('After appointment_found in pick_slot, see clinic_scheduler-099.')).toBe('After Appointment found in Pick slot, see clinic_scheduler-099.')
})

describe('guidelines by hand', () => {
  const doc = () => ({ ...chain(), guidelines: [{ id: 'gl_1', text: 'Confirm who calls.', checks: [{ id: 'r1' }], meta: {} }, { id: 'gl_2', text: 'Be brief.', checks: [], meta: {} }] })
  const after = (edit: (d: AgentDoc) => void) => {
    const d = doc()
    edit(d)
    return d
  }
  it('remembers the words its checks were written for, until they are back', () => {
    const d = after((d) => L.rewordGuideline(d, 'gl_1', 'Know who calls.'))
    expect(d.guidelines[0]).toMatchObject({ text: 'Know who calls.', meta: { reworded_from: 'Confirm who calls.' } })
    L.rewordGuideline(d, 'gl_1', 'Ask who calls.')
    expect(d.guidelines[0].meta).toEqual({ reworded_from: 'Confirm who calls.' })
    L.rewordGuideline(d, 'gl_1', 'Confirm who calls.')
    expect(d).toEqual(doc())
  })
  it('asks nothing about a line without a check', () => {
    expect(after((d) => L.rewordGuideline(d, 'gl_2', 'Be short.')).guidelines[1].meta).toEqual({})
  })
  it('says what Undo takes back', () => {
    expect(L.describeEdit(doc(), after((d) => L.rewordGuideline(d, 'gl_2', 'Be short.')))).toBe('edited guideline 2')
    expect(L.describeEdit(doc(), after((d) => void d.guidelines.shift()))).toBe('deleted guideline 1')
    expect(L.describeEdit(doc(), after((d) => void d.guidelines.push({ id: 'gl_3', text: 'Smile.', checks: [], meta: {} })))).toBe('added guideline 3')
  })
})
