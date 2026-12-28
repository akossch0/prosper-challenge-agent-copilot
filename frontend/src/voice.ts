// A real voice test call over WebRTC, through Pipecat's JS client and the runner's /start (backend/bot.py).
// Live call events arrive as RTVI server messages whose data.type is "prosper.*".

import { PipecatClient } from '@pipecat-ai/client-js'
import { SmallWebRTCTransport } from '@pipecat-ai/small-webrtc-transport'
import type { ProsperMessage } from './api'

export type VoiceFailure = 'mic' | 'unreachable'

export type VoiceCallbacks = {
  onMessage: (m: ProsperMessage) => void
  /** The connection closed (the bot ended the call, or it dropped). */
  onDisconnected: () => void
  /** The microphone failed after connecting. */
  onMicError: () => void
}

export type VoiceHandle = { hangUp: () => Promise<void> }

/** Why starting failed: the mic (blocked, missing) or the backend (not running, refused the request). */
export function classifyStartError(e: unknown): VoiceFailure {
  const err = e as { name?: string; type?: string; message?: string } | null
  const text = `${err?.name ?? ''} ${err?.type ?? ''} ${err?.message ?? ''}`
  if (/NotAllowed|NotSupported|Overconstrained|Permission|permissions|NotFound|not-found|in-use|NotReadable|undefined-mediadevices|microphone/i.test(text)) return 'mic'
  return 'unreachable'
}

/** The bot's audio track plays through one hidden <audio> element. */
function playTrack(track: MediaStreamTrack) {
  let el = document.getElementById('bot-audio') as HTMLAudioElement | null
  if (!el) {
    el = document.createElement('audio')
    el.id = 'bot-audio'
    el.autoplay = true
    document.body.appendChild(el)
  }
  el.srcObject = new MediaStream([track])
  void el.play().catch(() => undefined)
}

/**
 * Start the call: POST /start {transport, body: {agent_id, draft: true, record_id}}, then the WebRTC offer through
 * /sessions/{id}/api/offer. Resolves once connected; rejects when the mic or the backend fails.
 */
export async function startVoice(body: { agent_id: string; draft?: true; proposal_id?: string; record_id?: string }, cb: VoiceCallbacks): Promise<VoiceHandle> {
  const origin = window.location.origin
  const client = new PipecatClient({
    transport: new SmallWebRTCTransport({ offerUrlTemplate: `${origin}/sessions/:sessionId/api/offer` }),
    enableMic: true,
    enableCam: false,
    callbacks: {
      onServerMessage: (data: unknown) => {
        const m = data as ProsperMessage | null
        if (m && typeof m.type === 'string' && m.type.startsWith('prosper.')) cb.onMessage(m)
      },
      onTrackStarted: (track, participant) => {
        if (!participant?.local && track.kind === 'audio') playTrack(track)
      },
      onDisconnected: () => cb.onDisconnected(),
      onDeviceError: () => cb.onMicError(),
    },
  })
  // Ask for the mic first, so a blocked mic says so instead of failing somewhere in the connect.
  if (!navigator.mediaDevices?.getUserMedia) throw new Error('microphone: this page has no access to media devices')
  await navigator.mediaDevices.getUserMedia({ audio: true }).then((s) => s.getTracks().forEach((t) => t.stop()))
  await client.startBotAndConnect({ endpoint: `${origin}/start`, requestData: { transport: 'webrtc', body } })
  return {
    hangUp: async () => {
      await client.disconnect().catch(() => undefined)
    },
  }
}
