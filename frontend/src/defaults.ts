import type { Edge, FieldSchema, Step } from './types'

/** 8 random hex digits, the shape of the backend's own ids (backend/agent_builder/ids.py). */
export const hex8 = () => Array.from(crypto.getRandomValues(new Uint8Array(4)), (b) => b.toString(16).padStart(2, '0')).join('')
export const newStepId = () => `step_${hex8()}`
export const newEdgeId = () => `tr_${hex8()}`

/** A new step with every field the backend's canonical JSON has, so the draft round-trips unchanged. */
export const step = (name: string, task: string, edges: Edge[] = [], end = false): Step => ({
  id: newStepId(),
  name,
  task_messages: [{ role: 'developer', content: task }],
  role_message: null,
  edges,
  pre_actions: [],
  post_actions: [],
  end,
  tools: [],
  meta: {},
})

export const edge = (
  fn: string,
  description: string,
  target: string,
  props: Record<string, FieldSchema> = {},
  required: string[] = Object.keys(props),
): Edge => ({ id: newEdgeId(), function: fn, description, target, properties: props, required, requires: [], meta: {} })

/** ElevenLabs premade voices: the free plan refuses library voices (such as Rachel) via the API. */
export const VOICES = [
  { id: 'XrExE9yKIg1WjnnlVkGX', label: 'Matilda · warm' },
  { id: 'pNInz6obpgDQGcFmaJgB', label: 'Adam · calm' },
  { id: 'EXAVITQu4vr4xnSDxMaL', label: 'Sarah · reassuring' },
]
/** The default model. */
export const DEFAULT_MODEL = 'gpt-6.1-terra'
export const MODELS = [DEFAULT_MODEL, 'gpt-6-luna']
