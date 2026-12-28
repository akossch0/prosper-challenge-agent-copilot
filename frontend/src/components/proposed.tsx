// What a proposed change and its edits by hand share, wherever it is shown: they go into the change, not into the draft.

import { useCallback, useEffect, useRef, useState, type ChangeEvent } from 'react'
import type { EditBase, Op } from '../copilot/types'
import { previewOn, useLock, useStore, type Place } from '../store'

export type Save = (op: Op) => Promise<boolean>

/** A text that is saved once the typing stops, or when the field is left. Not saved: it goes back to what it was. */
export function useTyped(value: string, save: (text: string) => Promise<boolean>) {
  const [mine, setMine] = useState<string | null>(null)
  const at = useRef({ value, sent: value, now: null as string | null, timer: 0, save })
  at.current.value = value
  at.current.save = save
  const flush = useCallback(() => {
    const h = at.current
    clearTimeout(h.timer)
    if (h.now === null || h.now === h.sent) return
    h.sent = h.now
    void h.save(h.now).then((ok) => {
      if (ok) return
      h.sent = h.value
      h.now = null
      setMine(null)
    })
  }, [])
  useEffect(() => {
    const h = at.current
    if (h.now !== null && h.now !== value) return // still typing
    h.sent = value
    h.now = null
    setMine(null)
  }, [value])
  useEffect(() => flush, [flush])
  return {
    value: mine ?? value,
    onChange: (e: ChangeEvent<HTMLTextAreaElement | HTMLInputElement>) => {
      const h = at.current
      setMine((h.now = e.target.value))
      clearTimeout(h.timer)
      h.timer = window.setTimeout(flush, 600)
    },
    onBlur: flush,
  }
}

/** The change shown in one place, and what it takes to edit it there. Null: none is. */
export function useProposalEdit(agentId: string, place: Place) {
  const preview = useStore((s) => previewOn(s, agentId, place))
  const p = useStore((s) => (preview ? s.copilot[agentId]?.proposals[preview.proposalId] : undefined))
  const running = useStore((s) => (p ? s.copilot[agentId]?.chats[p.chat_id]?.run?.status === 'running' : false))
  const applying = useStore((s) => !!s.applying)
  const locked = !!useLock(agentId)
  if (!preview || !p) return null
  const wait = p.state === 'building' || running ? 'You can edit this once the copilot is done.' : p.state === 'checking' ? 'You can edit this once the test calls are done.' : null
  return {
    preview,
    p,
    /** Why it can't be edited right now, if that is for a while. */
    wait,
    off: !!wait || locked || applying || p.kind === 'restore',
    /** Whether guidelines can be edited in it: a change of an older kind has only steps or only guidelines. */
    lines: p.kind === 'change' || p.kind === 'build',
    /** The agent has nothing yet: all of it is new. */
    first: !preview.base.nodes.length,
    save: ((op) => useStore.getState().editProposal(agentId, p.id, [op])) as Save,
  }
}
export type ProposalEdit = NonNullable<ReturnType<typeof useProposalEdit>>

const TAG = { added: 'New', changed: 'Changed', removed: 'Removed' }
/** What a change does to the thing beside it. */
export const Tag = ({ is }: { is: EditBase['change'] }) => <span className={`tag ${is}`}>{TAG[is]}</span>
