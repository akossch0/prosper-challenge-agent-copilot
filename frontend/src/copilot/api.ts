// The copilot's routes and its event stream. `copilotApi()` is the one switch between
// the server and the scripted fake: open the app with ?copilot=fake (or ?copilot=real), remembered in this browser.

import { req, type Saved } from '../api'
import type { Accepted, Chat, ChatFull, CopilotEvent, CopilotModel, Op, Proposal, ProposalFull, Snapshot, StreamAt } from './types'

const enc = encodeURIComponent

export type Applied = Saved & { proposal: Proposal; applied: string[] }

export type CopilotApi = {
  models: () => Promise<{ default: string; models: CopilotModel[] }>
  snapshot: (agentId: string) => Promise<Snapshot>
  /** Every event after `from`, missed ones first. Returns a function that closes it. */
  stream: (agentId: string, from: StreamAt, onEvent: (e: CopilotEvent) => void) => () => void
  createChat: (agentId: string, body: { title?: string; model?: string }) => Promise<Chat>
  chat: (chatId: string) => Promise<ChatFull>
  updateChat: (chatId: string, body: { title?: string; pinned?: boolean; model?: string }) => Promise<Chat>
  deleteChat: (chatId: string) => Promise<void>
  /** `proposal_id`: the message asks to redo or fix that proposal. */
  send: (chatId: string, body: { text: string; proposal_id?: string; note_ids?: string[] }) => Promise<unknown>
  stop: (chatId: string) => Promise<unknown>
  /** Null: look into it with an ordinary message. */
  investigate: ((findingId: string, body: { model?: string }) => Promise<{ chat: Chat }>) | null
  /** Have it read calls and say whether they keep a guideline. Null: with an ordinary message. */
  checkGuideline: ((agentId: string, guidelineId: string, body: { model?: string }) => Promise<{ chat: Chat }>) | null
  proposal: (id: string) => Promise<ProposalFull>
  /** The user's own edits to what it proposes, as ops of it. */
  editProposal: (id: string, ops: Op[]) => Promise<Proposal>
  /** `keep`: with its guideline check and its caller. `accept`: what the user saw was skipped or failed. */
  apply: (id: string, body: { keep: boolean; accept: Accepted[] }) => Promise<Applied>
  /** Puts back the draft from before it. */
  undo: (id: string) => Promise<Applied>
  discard: (id: string) => Promise<Proposal>
  /** Run its test calls, on the change on the draft as it is now. */
  test: (id: string) => Promise<Proposal>
  stopTest: (id: string) => Promise<Proposal>
}

const server: CopilotApi = {
  models: () => req('GET', '/api/copilot/models'),
  snapshot: (id) => req('GET', `/api/agents/${enc(id)}/copilot`),
  stream: (id, from, onEvent) => {
    // A dropped EventSource reconnects by itself and names the last event it got.
    const es = new EventSource(`/api/agents/${enc(id)}/copilot/stream?stream=${enc(from.id)}&after=${from.seq}`)
    es.onmessage = (m) => onEvent(JSON.parse(m.data) as CopilotEvent)
    return () => es.close()
  },
  createChat: (id, body) => req('POST', `/api/agents/${enc(id)}/chats`, body),
  chat: (id) => req('GET', `/api/chats/${enc(id)}`),
  updateChat: (id, body) => req('PATCH', `/api/chats/${enc(id)}`, body),
  deleteChat: (id) => req('DELETE', `/api/chats/${enc(id)}`),
  send: (id, body) => req('POST', `/api/chats/${enc(id)}/messages`, body),
  investigate: (id, body) => req('POST', `/api/findings/${enc(id)}/investigate`, body),
  checkGuideline: (agentId, id, body) => req('POST', `/api/agents/${enc(agentId)}/guidelines/${enc(id)}/check`, body),
  stop: (id) => req('POST', `/api/chats/${enc(id)}/stop`),
  proposal: (id) => req('GET', `/api/proposals/${enc(id)}`),
  editProposal: (id, ops) => req('POST', `/api/proposals/${enc(id)}/edit`, { ops }),
  apply: (id, body) => req('POST', `/api/proposals/${enc(id)}/apply`, body),
  undo: (id) => req('POST', `/api/proposals/${enc(id)}/undo`),
  discard: (id) => req('POST', `/api/proposals/${enc(id)}/discard`),
  test: (id) => req('POST', `/api/proposals/${enc(id)}/test`),
  stopTest: (id) => req('POST', `/api/proposals/${enc(id)}/test/stop`),
}

const KEY = 'prosper.copilot'
function readSwitch(): boolean {
  try {
    const asked = new URLSearchParams(location.search).get('copilot')
    if (asked === 'fake' || asked === 'real') localStorage.setItem(KEY, asked)
    return localStorage.getItem(KEY) === 'fake'
  } catch {
    return false
  }
}
/** The scripted copilot answers instead of the server. For development and the tests. */
export const isFake = typeof window !== 'undefined' && readSwitch()

let fake: Promise<CopilotApi> | null = null
export const copilotApi = (): Promise<CopilotApi> => (isFake ? (fake ??= import('./fake').then((m) => m.fakeCopilot)) : Promise.resolve(server))
