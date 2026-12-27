// What went wrong, in words the UI can show.

import { Unreachable } from '../api'
import type { ServerProblem } from '../types'
import type { CallErrorKind, CallFailure } from './types'

export const message = (e: unknown) => (e instanceof Unreachable ? "Couldn't reach the backend. Is it running?" : e instanceof Error ? e.message : String(e))

/** The error came from the language model, in a text call (`llm_error`) or a voice call (its pipeline's error). */
export const isModelError = (code: string, text: string) => code === 'llm_error' || /^(llm_error: )?Error during completion/.test(text)

/** An error that ended a call. A model error arrives as the service's raw answer: the call's transcript keeps that. */
export const callErrorText = (code: string, text: string) => {
  if (!isModelError(code, text)) return text
  return /insufficient_quota|credit_balance/.test(text) ? "The model didn't answer: the OpenAI account has no credits left. Add credits, then retry." : "The model didn't answer."
}

const CALL_ERRORS: Record<'mic' | 'unreachable' | 'dropped', { title: string; text: string }> = {
  mic: { title: 'Microphone blocked', text: 'The browser blocked the microphone. Allow mic access for this page, then retry.' },
  unreachable: { title: 'Agent not reachable', text: "Couldn't reach the voice agent. Check that the backend is running (make dev), then retry." },
  dropped: { title: 'Call dropped', text: 'The connection dropped mid-call. What was said so far is saved.' },
}

export const failure = (kind: CallErrorKind, text?: string, problems?: ServerProblem[]): CallFailure => {
  if (kind === 'mic' || kind === 'unreachable' || kind === 'dropped') return { kind, ...CALL_ERRORS[kind] }
  if (kind === 'refused') return { kind, title: "Can't start the call", text: text ?? 'The backend refused the call.', problems }
  return { kind, title: 'The call failed', text: text ?? 'The agent stopped with an error.' }
}
