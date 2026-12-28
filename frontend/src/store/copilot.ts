// The copilot: an agent's chats, their messages and the changes it proposes. The one shown in place is preview.ts.
// Tokens arrive faster than the screen draws: they are collected and written once per frame (see `flushText`).

import { api, ApiError } from '../api'
import { copilotApi } from '../copilot/api'
import type { Chat, ChatFull, CopilotEvent, Item, Proposal } from '../copilot/types'
import { stableJson } from '../logic'
import { message } from './errors'
import { lockReason } from './selectors'
import type { ChatLog, CopilotAgent, GetState, SetState, State } from './types'

const OPEN_KEY = 'prosper.copilot.open'
/** The chat has the whole width, the tabs are hidden. */
const ALONE_KEY = 'prosper.copilot.alone'
const readOn = (key: string) => {
  try {
    return localStorage.getItem(key) === '1'
  } catch {
    return false
  }
}
const writeOn = (key: string, on: boolean) => {
  try {
    localStorage.setItem(key, on ? '1' : '0')
  } catch {
    // Private mode: it lasts for this visit.
  }
}

/** The chat on screen, per agent, so a reload comes back to it. For this browser tab. */
const chatKey = (agentId: string) => `prosper.copilot.chat.${agentId}`
const rememberChat = (agentId: string, chatId: string | null) => {
  try {
    if (chatId) sessionStorage.setItem(chatKey(agentId), chatId)
    else sessionStorage.removeItem(chatKey(agentId))
  } catch {
    // Private mode: a reload starts at a new chat.
  }
}
const recallChat = (agentId: string) => {
  try {
    return sessionStorage.getItem(chatKey(agentId))
  } catch {
    return null
  }
}

const EMPTY: CopilotAgent = { status: 'loading', error: null, chats: {}, openChat: null, proposals: {} }
/** A change nobody has decided on yet. */
export const isOpenProposal = (p: Proposal) => p.state === 'building' || p.state === 'checking' || p.state === 'ready'
/** The guideline a change was made for is shown on the change's card, not on one of its own. */
export const isShownWithAnother = (p: Proposal, all: Record<string, Proposal>) => Object.values(all).some((x) => x.depends_on === p.id && x.chat_id === p.chat_id)

// ---- outside React state: nothing renders from these ----
type Conn = { close: () => void }
const conns: Record<string, Conn> = {}
/** Per chat, the last event its loaded messages include; and the events that came while they were loading. */
const chatSeq: Record<string, number> = {}
const waiting: Record<string, CopilotEvent[]> = {}
/** Text that arrived since the last frame, per item. */
const pendingText: Record<string, { chatId: string; text: string }> = {}
let frame = 0
/** The user's edits to a change that are on their way, one after the other: what comes next waits for them. */
let edits: Promise<boolean> = Promise.resolve(true)

export const copilotSlice = (set: SetState, get: GetState) => {
  const patchAgent = (id: string, patch: Partial<CopilotAgent>) => set((s) => ({ copilot: { ...s.copilot, [id]: { ...(s.copilot[id] ?? EMPTY), ...patch } } }))
  const patchLog = (chatId: string, f: (l: ChatLog) => ChatLog) => set((s) => (s.chatLogs[chatId] ? { chatLogs: { ...s.chatLogs, [chatId]: f(s.chatLogs[chatId]) } } : {}))
  const putChat = (agentId: string, chat: Chat) => {
    const c = get().copilot[agentId]
    if (c) patchAgent(agentId, { chats: { ...c.chats, [chat.id]: chat } })
  }
  const putItem = (chatId: string, item: Item) => patchLog(chatId, (l) => ({ ...l, order: l.byId[item.id] ? l.order : [...l.order, item.id], byId: { ...l.byId, [item.id]: item } }))

  const flushText = () => {
    frame = 0
    const logs = { ...get().chatLogs }
    for (const [id, { chatId, text }] of Object.entries(pendingText)) {
      const l = logs[chatId]
      const it = l?.byId[id]
      if (it?.type === 'text') logs[chatId] = { ...l, byId: { ...l.byId, [id]: { ...it, text: it.text + text } } }
      delete pendingText[id]
    }
    set({ chatLogs: logs })
  }
  const addText = (chatId: string, id: string, text: string) => {
    pendingText[id] = { chatId, text: (pendingText[id]?.text ?? '') + text }
    // A hidden tab draws no frames: write straight away there.
    if (document.hidden) flushText()
    else frame ||= requestAnimationFrame(flushText)
  }

  const onProposal = (agentId: string, p: Proposal) => {
    const c = get().copilot[agentId]
    if (!c) return
    const before = c.proposals[p.id]
    patchAgent(agentId, { proposals: { ...c.proposals, [p.id]: p } })
    // The first draft names the agent: the top bar and the picker read it from the list.
    const names = (x?: Proposal) => x?.ops.filter((o) => o.op === 'set_name').length ?? 0
    if (p.kind === 'build' && names(p) !== names(before)) void get().loadList()
    const shown = get().preview
    if (shown?.proposalId === p.id) {
      if (!isOpenProposal(p) || p.clashes?.length) {
        // While it is being applied it stays, until the draft itself is it.
        if (get().applying !== p.id) get().dropPreview()
      } else if (stableJson(p.ops) !== stableJson(before?.ops)) get().offerPreview(agentId, p.id)
    } else if (c.openChat === p.chat_id && !before && isOpenProposal(p)) get().offerPreview(agentId, p.id)
  }

  const onEvent = (agentId: string, e: CopilotEvent) => {
    if (e.type === 'reset') return void load(agentId)
    if (e.type === 'draft.changed') return void get().draftMoved(agentId, e.revision)
    if (e.type === 'proposal.updated') return onProposal(agentId, e.proposal)
    if (e.type === 'seed.updated') return get().putSeed(e.proposal_id ?? agentId, e.seed)
    if (e.type === 'finding.updated') return get().putFinding(agentId, e.finding)
    if (e.type === 'findings.changed') return void get().loadFindings(agentId)
    const id = e.chat_id
    if (!id) return
    if (e.type === 'chat.updated') return putChat(agentId, e.chat)
    if (e.type === 'chat.deleted') return dropChat(agentId, id)
    if (e.type === 'run.started' || e.type === 'run.ended') {
      const chat = get().copilot[agentId]?.chats[id]
      if (chat) putChat(agentId, { ...chat, run: e.run })
      return
    }
    // Kinds this version doesn't know.
    if (e.type !== 'item.started' && e.type !== 'item.updated' && e.type !== 'item.completed' && e.type !== 'item.delta') return
    // Messages: only for a chat that is open here; its own load brings the rest.
    if (waiting[id]) return void waiting[id].push(e)
    if (!get().chatLogs[id] || e.seq <= (chatSeq[id] ?? 0)) return
    chatSeq[id] = e.seq
    if (e.type === 'item.delta') return addText(id, e.item_id, e.text)
    delete pendingText[e.item.id]
    putItem(id, e.item)
  }

  const dropChat = (agentId: string, chatId: string) => {
    const c = get().copilot[agentId]
    if (!c) return
    const { [chatId]: _c, ...chats } = c.chats
    const { [chatId]: _l, ...chatLogs } = get().chatLogs
    const proposals = Object.fromEntries(Object.entries(c.proposals).filter(([, p]) => p.chat_id !== chatId))
    patchAgent(agentId, { chats, proposals, openChat: c.openChat === chatId ? null : c.openChat })
    const shown = get().preview
    set({ chatLogs })
    if (shown?.agentId === agentId && !proposals[shown.proposalId]) get().dropPreview()
  }

  const loadChat = async (agentId: string, chatId: string) => {
    if (waiting[chatId]) return
    waiting[chatId] = []
    if (!get().chatLogs[chatId]) set((s) => ({ chatLogs: { ...s.chatLogs, [chatId]: { status: 'loading', order: [], byId: {} } } }))
    let full: ChatFull | null = null
    try {
      full = await (await copilotApi()).chat(chatId)
    } catch (e) {
      patchLog(chatId, (l) => ({ ...l, status: 'error' }))
      get().flashToast(`Couldn't load the chat. ${message(e)}`)
    }
    const missed = waiting[chatId] ?? []
    delete waiting[chatId]
    if (!full) return
    chatSeq[chatId] = full.stream.seq
    const items = [...full.items].sort((a, b) => a.order - b.order)
    set((s) => ({ chatLogs: { ...s.chatLogs, [chatId]: { status: 'ready', order: items.map((i) => i.id), byId: Object.fromEntries(items.map((i) => [i.id, i])) } } }))
    putChat(agentId, full.chat)
    for (const e of missed) onEvent(agentId, e)
  }

  /** A chat the server has just started: it comes up with its first message in it, never empty first. */
  const openMade = async (agentId: string, chat: Chat) => {
    putChat(agentId, chat)
    await loadChat(agentId, chat.id)
    get().openChat(agentId, chat.id)
    get().setCopilotOpen(true)
  }

  /** The newest change of a chat still waiting for a decision is shown, unless it was hidden. */
  const previewNewest = (agentId: string, chatId: string) => {
    const c = get().copilot[agentId]
    const p = Object.values(c?.proposals ?? {})
      .filter((x) => x.chat_id === chatId && isOpenProposal(x) && !x.clashes?.length)
      .sort((a, b) => b.created_at.localeCompare(a.created_at))[0]
    if (p) get().offerPreview(agentId, p.id)
  }

  /** The snapshot, then the stream from there on. */
  const load = async (agentId: string) => {
    conns[agentId]?.close()
    const mine: Conn = { close: () => undefined }
    let closed = false
    mine.close = () => void (closed = true)
    conns[agentId] = mine
    if (get().copilot[agentId]?.status !== 'ready') patchAgent(agentId, { status: 'loading', error: null })
    try {
      const a = await copilotApi()
      const snap = await a.snapshot(agentId)
      if (closed) return
      const known = get().copilot[agentId]
      const openChat = known?.status === 'ready' ? known.openChat : recallChat(agentId)
      // A chat made while this was on its way isn't in it.
      const chats = { ...(known?.status === 'ready' ? {} : known?.chats), ...Object.fromEntries(snap.chats.map((c) => [c.id, c])) }
      patchAgent(agentId, {
        status: 'ready',
        error: null,
        chats,
        proposals: Object.fromEntries(snap.proposals.map((p) => [p.id, p])),
        openChat: openChat && chats[openChat] ? openChat : null,
      })
      const stop = a.stream(agentId, snap.stream, (e) => !closed && onEvent(agentId, e))
      mine.close = () => {
        closed = true
        stop()
      }
      // Applied before this page was opened: it can be undone all the same.
      const last = snap.proposals.filter((p) => p.state === 'applied' && p.record).sort((x, y) => (y.applied_revision ?? 0) - (x.applied_revision ?? 0))[0]
      if (last?.applied_revision === snap.draft_revision && !get().agents[agentId]?.past.length) {
        const full = await a.proposal(last.id).catch(() => null)
        if (closed) return
        if (full?.before && full.config) get().undoableTo(agentId, full.before, full.config)
      }
      const again = get().copilot[agentId]?.openChat
      if (again) {
        await loadChat(agentId, again)
        previewNewest(agentId, again)
      } else if (get().preview?.agentId === agentId) get().dropPreview()
    } catch (e) {
      if (closed) return
      const missing = e instanceof ApiError && e.status === 404
      patchAgent(agentId, { status: 'error', error: missing ? "This server doesn't have the copilot yet." : message(e) })
    }
  }

  /** Run a request on a change; the answer (and the stream) carries its new state. */
  const act = async (agentId: string, f: () => Promise<Proposal>) => {
    try {
      onProposal(agentId, await f())
      return true
    } catch (e) {
      get().flashToast(message(e))
      return false
    }
  }

  return {
    copilotOpen: readOn(OPEN_KEY),
    dockHidden: readOn(OPEN_KEY) && readOn(ALONE_KEY),
    // Without the tabs there is the chat: one of the two always shows.
    setDockHidden: (hidden) => {
      if (hidden && !get().copilotOpen) get().setCopilotOpen(true)
      set({ dockHidden: hidden })
      writeOn(ALONE_KEY, hidden)
    },
    copilot: {},
    chatLogs: {},
    copilotModels: null,
    copilotModel: null,
    applying: null,
    setCopilotOpen: (open) => {
      set({ copilotOpen: open, ...(open ? {} : { dockHidden: false }) })
      if (!open) get().dropPreview()
      writeOn(OPEN_KEY, open)
      if (!open) writeOn(ALONE_KEY, false)
    },
    connectCopilot: (agentId) => {
      void load(agentId)
      get().loadCopilotModels()
      return () => {
        conns[agentId]?.close()
        delete conns[agentId]
        get().dropPreview()
      }
    },
    loadChanges: async (agentId) => {
      if (conns[agentId]) return
      const snap = await copilotApi().then((a) => a.snapshot(agentId)).catch(() => null)
      if (snap && !conns[agentId]) patchAgent(agentId, { proposals: Object.fromEntries(snap.proposals.map((p) => [p.id, p])) })
    },
    loadCopilotModels: () => {
      if (get().copilotModels) return
      void copilotApi()
        .then((a) => a.models())
        .then((m) => set({ copilotModels: m }))
        .catch(() => undefined)
    },
    openChat: (agentId, chatId) => {
      patchAgent(agentId, { openChat: chatId })
      rememberChat(agentId, chatId)
      get().dropPreview()
      if (!chatId) return
      void loadChat(agentId, chatId)
      previewNewest(agentId, chatId)
    },
    sendChat: async (agentId, text, proposalId, notes = []) => {
      try {
        if (!(await edits)) return false
        const a = await copilotApi()
        for (const n of notes) {
          n.id ??= (await get().addNote(agentId, n))?.id
          if (!n.id) return false
        }
        let chatId = get().copilot[agentId]?.openChat ?? null
        if (!chatId) {
          const model = get().copilotModel ?? undefined
          const chat = await a.createChat(agentId, { model })
          chatId = chat.id
          putChat(agentId, chat)
          set((s) => ({ chatLogs: { ...s.chatLogs, [chat.id]: s.chatLogs[chat.id] ?? { status: 'ready', order: [], byId: {} } } }))
          patchAgent(agentId, { openChat: chatId })
          rememberChat(agentId, chatId)
        }
        // The copilot works on the draft as it is on screen.
        await get().flushDraft(agentId)
        await a.send(chatId, { text, ...(proposalId ? { proposal_id: proposalId } : {}), ...(notes.length ? { note_ids: notes.map((n) => n.id!) } : {}) })
        return true
      } catch (e) {
        get().flashToast(`Not sent. ${message(e)}`)
        return false
      }
    },
    startAgent: async ({ name, direction, text, notes }) => {
      let id: string
      try {
        id = await get().createAgent({ mode: 'blank', name, direction })
      } catch (e) {
        get().flashToast(`Not sent. ${message(e)}`)
        return null
      }
      const loaded = await get().loadAgent(id)
      if (loaded !== 'ok') get().flashToast("Not sent. The new agent didn't load.")
      else if (await get().sendChat(id, text, undefined, notes)) return id
      // Nobody asked for an empty agent. Its notes went with it: the next try saves them again.
      for (const n of notes) delete n.id
      await api.deleteAgent(id).catch(() => undefined)
      void get().loadList()
      return null
    },
    investigate: async (agentId, f) => {
      const a = await copilotApi()
      try {
        if (!a.investigate) {
          get().setCopilotOpen(true)
          get().openChat(agentId, null)
          await get().sendChat(agentId, `Look into this finding: ${f.title}`)
          return
        }
        const { chat } = await a.investigate(f.id, { model: get().copilotModel ?? undefined })
        await openMade(agentId, chat)
        void get().loadFindings(agentId)
      } catch (e) {
        get().flashToast(`Couldn't start on it. ${message(e)}`)
      }
    },
    checkGuideline: async (agentId, line) => {
      const a = await copilotApi()
      try {
        // It is about the draft as it is on screen.
        await get().flushDraft(agentId)
        if (!a.checkGuideline) {
          get().setCopilotOpen(true)
          get().openChat(agentId, null)
          await get().sendChat(agentId, `Check this guideline: ${line.text}`)
          return
        }
        const { chat } = await a.checkGuideline(agentId, line.id, { model: get().copilotModel ?? undefined })
        await openMade(agentId, chat)
        void get().loadGuidelines(agentId)
      } catch (e) {
        get().flashToast(`Couldn't start on it. ${message(e)}`)
      }
    },
    stopChat: async (chatId) => {
      try {
        await (await copilotApi()).stop(chatId)
      } catch (e) {
        get().flashToast(message(e))
      }
    },
    deleteChat: async (agentId, chatId) => {
      try {
        await (await copilotApi()).deleteChat(chatId)
        dropChat(agentId, chatId)
      } catch (e) {
        get().flashToast(`Not deleted. ${message(e)}`)
      }
    },
    setChatModel: async (agentId, model) => {
      set({ copilotModel: model })
      const chatId = agentId && get().copilot[agentId]?.openChat
      if (!agentId || !chatId) return
      try {
        putChat(agentId, await (await copilotApi()).updateChat(chatId, { model }))
      } catch (e) {
        get().flashToast(message(e))
      }
    },
    applyProposal: async (agentId, proposalId, body) => {
      if (lockReason(get(), agentId)) return get().flashToast('Editing is locked while the call runs.')
      if (get().applying) return
      set({ applying: proposalId })
      try {
        if (!(await edits)) return set({ applying: null })
        const res = await get().applyToDraft(agentId, async () => (await copilotApi()).apply(proposalId, body))
        set({ applying: null })
        get().dropPreview()
        if (!res) return
        onProposal(agentId, res.proposal)
        if (res.version_skipped) get().flashToast(`Applied. ${res.version_skipped}`)
        // It may have kept its caller.
        void get().loadSeeds(agentId)
        set({ fitGraph: { agentId, at: Date.now() } })
      } catch (e) {
        set({ applying: null })
        // The draft moved while this was on its way: nothing was applied. The card says what to do next.
        const moved = e instanceof ApiError && ['stale_draft', 'clash', 'not_accepted'].includes(e.coded?.code ?? '')
        if (moved) await get().draftMoved(agentId, Infinity)
        get().flashToast(`Not applied. ${message(e)}`)
        void load(agentId)
      }
    },
    undoProposal: async (agentId, proposalId) => {
      if (lockReason(get(), agentId)) return get().flashToast('Editing is locked while the call runs.')
      try {
        const res = await get().applyToDraft(agentId, async () => (await copilotApi()).undo(proposalId))
        if (!res) return
        onProposal(agentId, res.proposal)
        get().flashToast(`Undone. ${res.version_skipped ?? (res.version ? `The agent is back as it was, as v${res.version.number}.` : '')}`.trim())
        set({ fitGraph: { agentId, at: Date.now() } })
      } catch (e) {
        get().flashToast(`Not undone. ${message(e)}`)
        void load(agentId)
      }
    },
    editsSaved: () => edits,
    editProposal: (agentId, proposalId, ops) => {
      const mine = edits.then(async () => {
        await get().flushDraft(agentId)
        const a = await copilotApi()
        const ok = await act(agentId, () => a.editProposal(proposalId, ops))
        // One that failed stops only what was already waiting for it.
        if (edits === mine) edits = Promise.resolve(true)
        return ok
      })
      return (edits = mine)
    },
    discardProposal: async (agentId, proposalId) => {
      const c = get().copilot[agentId]
      const dep = c?.proposals[proposalId]?.depends_on
      const a = await copilotApi()
      if (!(await act(agentId, () => a.discard(proposalId)))) return
      // Its guideline was proposed for it, on the same card: both go.
      if (dep && c.proposals[dep] && isOpenProposal(c.proposals[dep])) await act(agentId, () => a.discard(dep))
    },
    testProposal: async (agentId, proposalId) => {
      // The calls run on the change on the draft as it is on screen.
      await get().flushDraft(agentId)
      if (!(await edits)) return
      const a = await copilotApi()
      await act(agentId, () => a.test(proposalId))
    },
    stopTest: async (agentId, proposalId) => {
      const a = await copilotApi()
      await act(agentId, () => a.stopTest(proposalId))
    },
  } satisfies Partial<State>
}
