/** Fixtures for the unit tests: small documents and the real baselines. */
import clinic from '../../backend/baselines/clinic_scheduler.json'
import claims from '../../backend/baselines/claim_status_caller.json'
import reminder from '../../backend/baselines/appointment_reminder.json'
import { edge, step } from './defaults'
import type { AgentDoc, Edge } from './types'

/** a → b → c(end), with every id readable. */
export function chain(): AgentDoc {
  const st = (name: string, edges: Edge[] = [], end = false) => ({ ...step(name, `Do ${name}.`, edges, end), id: `s_${name}` })
  const tr = (id: string, fn: string, target: string) => ({ ...edge(fn, '', target, {}, []), id })
  return {
    name: 'Chain',
    direction: 'incoming',
    initial_node: 'a',
    nodes: [st('a', [tr('t_ab', 'to_b', 'b')]), st('b', [tr('t_bc', 'to_c', 'c')]), st('c', [], true)],
    persona: '',
    voice_id: '',
    model: 'm',
    global_edges: [],
    guidelines: [],
    inputs: [],
    meta: {},
  }
}

/** A baseline file as the editor would hold it: ids in document order, every optional list present. */
function filled(raw: unknown): AgentDoc {
  const d = structuredClone(raw) as AgentDoc
  let i = 0
  const fix = (e: Edge) => Object.assign(e, { id: e.id ?? `t${i++}` })
  d.global_edges = (d.global_edges ?? []).map(fix)
  for (const n of d.nodes) {
    n.id ??= `s${i++}`
    n.tools ??= []
    n.edges = (n.edges ?? []).map(fix)
  }
  return d
}

export const baselines: Record<string, () => AgentDoc> = {
  clinic_scheduler: () => filled(clinic),
  claim_status_caller: () => filled(claims),
  appointment_reminder: () => filled(reminder),
}
