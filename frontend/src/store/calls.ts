// Calls: the live one (voice or text), the stored ones and their traces, the test callers, and the path lit on
// the graph.

import { showTab } from '../dock'
import { api, ApiError, Unreachable, type ProsperMessage } from '../api'
import { judgedRun } from '../judged'
import { isOutgoing, same } from '../logic'
import { applyMessage, emptyTrace, fromStored, takenEdges, traceFromStored } from '../trace'
import type { AgentDoc } from '../types'
import type { VoiceHandle } from '../voice'
import { callErrorText, failure, message } from './errors'
import { blockingProblems, callRunning, coveringRecords, requiredInputs, sourceLabel } from './selectors'
import type { CallFailure, GetState, LitPath, LiveCall, SetState, State } from './types'

let flashTimer: ReturnType<typeof setTimeout> | null = null
/** Bumps on every start, so a slow start that was superseded never lands on the newer call. */
let callSeq = 0
let voice: VoiceHandle | null = null
const seedTimers: Record<string, ReturnType<typeof setTimeout>> = {}
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms))

/**
 * How long what a message shows on the graph has to itself, in ms: the arrow is travelled, then its step lights up. A
 * typed or simulated call sends a whole reply at once, which would otherwise jump over the steps in between.
 */
const beat = (m: ProsperMessage) => {
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return 0
  return m.type === 'prosper.transition' && !m.global ? 420 : m.type === 'prosper.step_entered' ? 220 : 0
}

/** The path a finished call lights on the graph, or null when it took no step. */
function litPath(c: LiveCall, endedAt: number, callId: string | undefined, end: { outcome: string | null; step: string | null }): LitPath | null {
  const t = c.trace
  if (!t.path.length) return null
  return {
    agentId: c.agentId,
    callId,
    renameAt: c.renameAt,
    steps: t.path,
    edges: takenEdges(t),
    durationMs: t.ended?.duration_s != null ? t.ended.duration_s * 1000 : endedAt - c.startedAt,
    outcome: t.ended?.outcome ?? end.outcome,
    endStep: t.ended?.end_step ?? end.step,
  }
}

/** A call that starts is in the Test tab, and lights its way on the graph beside it. */
const showCall = () => {
  showTab('graph')
  showTab('test')
}

export const callsSlice = (set: SetState, get: GetState) => {
  /** Patch the live call this token started. A finished call is final: late answers never change it. */
  const setCall = (patch: Partial<LiveCall>, token: number) => {
    const c = get().call
    if (c && !c.ended && token === callSeq) set({ call: { ...c, ...patch } })
  }

  /** Messages waiting for their beat, oldest first. */
  let queue: { m: ProsperMessage; token: number }[] = []
  let beatTimer: ReturnType<typeof setTimeout> | null = null
  let settled: (() => void)[] = []

  const play = () => {
    while (!beatTimer && queue.length) {
      const { m, token } = queue.shift()!
      const ms = apply(m, token) ? beat(m) : 0
      if (ms)
        beatTimer = setTimeout(() => {
          beatTimer = null
          play()
        }, ms)
    }
    if (queue.length || beatTimer) return
    const waiting = settled
    settled = []
    waiting.forEach((go) => go())
  }

  /** Show what is still waiting at once: the call is over, or another one starts. */
  const playOut = () => {
    if (beatTimer) clearTimeout(beatTimer)
    beatTimer = null
    const rest = queue
    queue = []
    rest.forEach(({ m, token }) => apply(m, token))
    play()
  }

  /** The call is over: keep its trace, light its path, refresh the Calls tab. */
  const finish = (token: number, error?: CallFailure, judged?: LiveCall['judged']) => {
    playOut()
    const c = get().call
    if (!c || c.ended || token !== callSeq) return
    const endedAt = Date.now()
    if (voice) {
      const v = voice
      voice = null
      void v.hangUp()
    }
    const t = c.trace
    const savedId = t.callId ?? undefined
    // The path stays lit only on the graph the call ran (the draft can change under a test caller's call).
    const a = get().agents[c.agentId]
    const fits = !!a && !!c.ran && same(c.ran, a.draft)
    const path = fits && litPath(c, endedAt, savedId, { outcome: 'hung_up', step: t.path[t.path.length - 1] })
    // Somebody who went back to the list stays there. A failure is shown.
    const away = get().callAway && !error
    set({
      callAway: false,
      call: away ? null : { ...c, ended: true, endedAt, flash: null, savedId, error, awaiting: false, sending: undefined, judged },
      lit: path ? { ...path, title: c.caller?.name } : get().lit,
      ...(savedId ? { traces: { ...get().traces, [savedId]: { trace: t, renameAt: c.renameAt, config: c.ran } } } : {}),
    })
    // The stored copy has what the browser may have missed (a voice call's call_ended after hang-up).
    if (savedId) setTimeout(() => void get().loadCalls(c.agentId), 400)
    if (away && savedId) get().flashToast('The call has ended', undefined, { label: 'View', go: () => get().go({ page: 'editor', id: c.agentId, tab: 'calls', callId: savedId }) })
  }

  /** Apply call messages to the live call, each in its beat. Resolves once all of them show. */
  const ingest = (msgs: ProsperMessage[], token: number) => {
    queue.push(...msgs.map((m) => ({ m, token })))
    return new Promise<void>((done) => {
      settled.push(done)
      play()
    })
  }

  /** One message; a refused start, an error end or `call_ended` finishes the call. False: it changed nothing. */
  const apply = (m: ProsperMessage, token: number): boolean => {
    const c = get().call
    if (!c || c.ended || token !== callSeq) return false
    const trace = applyMessage(c.trace, m)
    if (trace === c.trace) return false
    const patch: Partial<LiveCall> = { trace, active: trace.active ?? c.active }
    const last = trace.events[trace.events.length - 1]
    if (m.type === 'prosper.transition' && last?.type === 'transition' && last.id) {
      patch.flash = { source: last.from, id: last.id }
      if (flashTimer) clearTimeout(flashTimer)
      flashTimer = setTimeout(() => {
        const cc = get().call
        if (cc) set({ call: { ...cc, flash: null } })
      }, 1400)
    }
    set({ call: { ...c, ...patch } })
    // A test caller's call isn't over until it is judged (watchCaller).
    if (c.watched) return true
    if (trace.refused) finish(token, failure('refused', trace.refused.message, trace.refused.problems))
    else if (trace.ended) {
      const err = trace.ended.outcome === 'error' ? [...trace.events].reverse().find((e) => e.type === 'error') : undefined
      finish(token, trace.ended.outcome === 'error' ? failure('failed', err?.type === 'error' ? callErrorText(err.code, err.message) : trace.ended.reason ?? undefined) : undefined)
    }
    return true
  }

  /** A failed request during a call: the backend went away, or the live text call is gone. */
  const callRequestFailed = (e: unknown, token: number) => {
    if (e instanceof Unreachable) return finish(token, failure(get().call?.trace.callId ? 'dropped' : 'unreachable'))
    if (e instanceof ApiError && e.status === 404) return finish(token, failure('dropped'))
    const coded = e instanceof ApiError ? e.coded : null
    if (coded) return finish(token, failure('refused', coded.message, coded.problems))
    finish(token, failure('failed', message(e)))
  }

  return {
    calls: {},
    traces: {},
    callLine: null,
    noCall: {},
    callsAt: {},
    searchCalls: (id, q) => {
      const { route, callsAt } = get()
      const at = { ...callsAt[id], q: q || undefined }
      // The address follows without a step in the browser's history for each letter.
      set({ callsAt: { ...callsAt, [id]: at }, ...(route.page === 'editor' && route.id === id && route.tab === 'calls' ? { route: { ...route, ...at }, replaceUrl: true } : {}) })
    },
    seeds: {},
    call: null,
    callAway: false,
    lit: null,
    callMode: 'voice',
    lastRecord: {},
    setRecord: (agentId, record) => set({ lastRecord: { ...get().lastRecord, [agentId]: record } }),
    loadCalls: async (id) => {
      try {
        set({ calls: { ...get().calls, [id]: await api.calls(id, true) } })
      } catch {
        /* the Calls tab keeps what it had */
      }
    },
    lightCall: async (agentId, callId) => {
      const s = get()
      if (!s.traces[callId]) await s.loadTrace(callId)
      const saved = get().traces[callId]
      const a = get().agents[agentId]
      const find = () => get().calls[agentId]?.find((c) => c.id === callId)
      if (!find()) await get().loadCalls(agentId)
      const row = find()
      if (!saved || !a) return false
      const t = saved.trace
      // The graph it ran on, to match its steps to today's by id (names can change since).
      const n = row?.version_number ?? t.version
      let ran: AgentDoc | null = saved.config ?? (a.latest && a.latest.n === n ? a.latest.doc : null)
      if (!ran && n) {
        try {
          ran = (await api.version(agentId, n)).config as AgentDoc
        } catch {
          ran = null
        }
      }
      const draft = get().agents[agentId]?.draft ?? a.draft
      const byId = new Map(draft.nodes.map((x) => [x.id, x.name]))
      const nowName = (name: string) => {
        const id = ran?.nodes.find((x) => x.name === name)?.id
        if (id) return byId.get(id) ?? null
        return draft.nodes.some((x) => x.name === name) ? name : null
      }
      const leadsTo = new Map(draft.nodes.flatMap((x) => x.edges.map((e) => [e.id, e.target])))
      // Steps and arrows that no longer exist are skipped, and arrows that lead somewhere else now.
      const steps = t.path.map(nowName).filter((x): x is string => !!x)
      const edges = t.events.flatMap((e) => {
        if (e.type !== 'transition' || e.global || !e.id || leadsTo.get(e.id) !== nowName(e.to)) return []
        const source = nowName(e.from)
        return source ? [{ source, id: e.id }] : []
      })
      const end = t.ended?.end_step ?? row?.end_step ?? t.path[t.path.length - 1]
      // The path is drawn on the draft, so a proposed change makes way for it.
      if (get().preview?.agentId === agentId) get().hidePreview()
      set({
        lit: {
          agentId,
          callId,
          at: Date.now(),
          // Names are already today's.
          renameAt: get().renames[agentId]?.length ?? 0,
          steps,
          edges,
          title: row ? sourceLabel(row, get().seeds[agentId]) : 'Call',
          ranOn: ran && !same(ran, draft) ? (saved.config ? 'draft' : n ?? undefined) : undefined,
          durationMs: (t.ended?.duration_s ?? row?.duration_s ?? 0) * 1000,
          outcome: t.ended?.outcome ?? row?.outcome ?? null,
          endStep: end ? nowName(end) : null,
        },
      })
      return true
    },
    loadTrace: async (callId) => {
      try {
        const d = await api.call(callId)
        const have = get().traces[callId]
        set({ traces: { ...get().traces, [callId]: { trace: traceFromStored(d.events), renameAt: have?.renameAt ?? get().renames[d.call.agent_id]?.length ?? 0, row: d.call, config: d.config } } })
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return set({ noCall: { ...get().noCall, [callId]: true } })
        get().flashToast(`Couldn't load the call. ${message(e)}`)
      }
    },
    loadSeeds: async (id) => {
      clearTimeout(seedTimers[id])
      try {
        const list = await api.seeds(id)
        set({ seeds: { ...get().seeds, [id]: list } })
        // Their calls are made in the background: look again until they are over.
        if (list.some((x) => x.last_run?.running)) seedTimers[id] = setTimeout(() => void get().loadSeeds(id), 1500)
      } catch {
        /* keeps the last list */
      }
    },
    runSeeds: async (id, seedIds) => {
      try {
        // They call the draft as it is on screen.
        await get().flushDraft(id)
        const now = new Map((await api.runSeeds(id, seedIds)).map((x) => [x.id, x]))
        set({ seeds: { ...get().seeds, [id]: (get().seeds[id] ?? []).map((x) => now.get(x.id) ?? x) } })
        if (seedIds?.length === 1) void get().watchCaller(id, seedIds[0])
      } catch (e) {
        get().flashToast(`Couldn't start the call. ${message(e)}`)
      }
      void get().loadSeeds(id)
    },
    watchCaller: async (id, seedId) => {
      const ran = get().agents[id]?.draft
      const seed = get().seeds[id]?.find((x) => x.id === seedId)
      // Your own call keeps the panel and the graph; the caller goes on in the background.
      if (!ran || !seed || callRunning(get())) return
      playOut()
      const token = ++callSeq
      const before = seed.last_run?.call_id
      if (get().preview?.agentId === id) get().hidePreview()
      set({
        lit: null,
        callAway: false,
        call: { agentId: id, version: null, ran, trace: emptyTrace(), active: ran.initial_node, flash: null, startedAt: Date.now(), ended: false, renameAt: get().renames[id]?.length ?? 0, mode: 'text', caller: { id: seed.id, name: seed.name }, watched: true },
      })
      showCall()
      // One that has been going for a while is joined where it is, not played again from its start.
      let joined = false
      const watching = () => token === callSeq && !!get().call && !get().call!.ended
      const lastRun = () => get().seeds[id]?.find((x) => x.id === seedId)?.last_run
      let callId: string | null = null
      try {
        while (watching()) {
          const run = lastRun()
          callId ??= run?.live_call_id ?? null
          if (run && !run.running) {
            // Over. The call it was on before is not this one: then it never got through.
            if (!run.call_id || run.call_id === before) return finish(token, failure('failed', 'The test caller could not call.'))
            callId = run.call_id
          }
          if (callId) {
            const d = await api.call(callId)
            if (!watching()) return
            const c = get().call!
            if (!c.trace.callId) set({ call: { ...c, startedAt: Date.parse(d.call.started_at), trace: { ...c.trace, callId } } })
            const shown = ingest(d.events.map(fromStored), token)
            if (!joined && Date.now() - Date.parse(d.call.started_at) > 3000) playOut()
            joined = true
            await shown
          }
          if (!watching()) return
          if (run && !run.running) return finish(token, undefined, judgedRun(run))
          await wait(500)
          await get().loadSeeds(id)
        }
      } catch (e) {
        callRequestFailed(e, token)
      }
    },
    putSeed: (id, seed) => {
      const list = get().seeds[id]
      if (list) set({ seeds: { ...get().seeds, [id]: list.some((x) => x.id === seed.id) ? list.map((x) => (x.id === seed.id ? seed : x)) : [...list, seed] } })
    },
    deleteSeed: async (id, seedId) => {
      try {
        await api.deleteSeed(seedId)
        set({ seeds: { ...get().seeds, [id]: (get().seeds[id] ?? []).filter((x) => x.id !== seedId) } })
      } catch (e) {
        get().flashToast(`Not removed. ${message(e)}`)
      }
    },
    startCall: async (id, record) => {
      const r = get().agents[id]
      if (!r) return
      // An outgoing agent calls about a record whose fields cover its details: the one picked, else the last one used.
      if (isOutgoing(r.draft) && requiredInputs(r.draft).length) {
        const ok = coveringRecords(r.draft, get().records)
        if (!ok.some((x) => x.id === record)) record = ok.find((x) => x.id === get().lastRecord[id])?.id ?? ok[0]?.id
        if (!record) {
          // Records still loading (or none fits): the backend would refuse the call for missing inputs.
          get().flashToast(get().records.length ? 'No record covers this agent’s inputs.' : 'The records are still loading. Try again in a moment.')
          return
        }
        set({ lastRecord: { ...get().lastRecord, [id]: record } })
      } else record = undefined
      showCall()
      // A call that's still running (on this or another agent) ends first.
      if (callRunning(get())) await get().hangUp()
      playOut()
      const token = ++callSeq
      const mode = get().callMode
      const renameAt = get().renames[id]?.length ?? 0
      // It runs on the draft, so a proposed change makes way for it.
      if (get().preview?.agentId === id) get().hidePreview()
      set({ lit: null, callAway: false, call: { agentId: id, version: null, trace: emptyTrace(), active: r.draft.initial_node, flash: null, startedAt: Date.now(), ended: false, renameAt, record, mode } })
      // It runs on the draft as it is on screen.
      await get().flushDraft(id)
      if (token !== callSeq || get().call?.ended) return
      const now = get().agents[id]
      if (!now || now.saving === 'error') return finish(token, failure('unreachable'))
      const errors = blockingProblems(now)
      if (errors.length) return finish(token, failure('refused', `${errors[0].message} Your edits are kept in the draft.`, errors))
      setCall({ ran: now.draft, startedAt: Date.now() }, token)
      if (mode === 'text') {
        try {
          const res = await api.startTextCall(id, { draft: true, ...(record ? { record_id: record } : {}) })
          // Hung up (or superseded) before the backend answered: end the call there too, or it stays live.
          if (token !== callSeq || get().call?.ended) {
            if (!res.ended) await api.endTextCall(res.call_id).catch(() => undefined)
            return void get().loadCalls(id)
          }
          await ingest(res.events, token)
          setCall({ awaiting: !res.ended }, token)
        } catch (e) {
          callRequestFailed(e, token)
        }
        return
      }
      let byUser = false
      // The WebRTC client is big: it loads on the first voice call only.
      let voiceMod: typeof import('../voice') | null = null
      try {
        voiceMod = await import('../voice')
        const h = await voiceMod.startVoice(
          { agent_id: id, draft: true, ...(record ? { record_id: record } : {}) },
          {
            onMessage: (m) => void ingest([m], token),
            onDisconnected: () => {
              playOut()
              const c = get().call
              if (byUser || !c || c.ended || token !== callSeq) return
              finish(token, c.trace.refused ? undefined : failure('dropped'))
            },
            onMicError: () => finish(token, failure('mic')),
          },
        )
        if (token !== callSeq || get().call?.ended) return void h.hangUp()
        voice = {
          hangUp: async () => {
            byUser = true
            await h.hangUp()
          },
        }
      } catch (e) {
        finish(token, failure(voiceMod ? voiceMod.classifyStartError(e) : 'unreachable'))
      }
    },
    hangUp: async () => {
      const c = get().call
      if (!c || c.ended) return
      const token = callSeq
      if (c.mode === 'text' && c.trace.callId) {
        try {
          const res = await api.endTextCall(c.trace.callId)
          void ingest(res.events, token)
        } catch {
          /* gone already: end it here */
        }
      }
      // A voice call: the browser leaves and the backend records the hang-up (its call_ended never reaches us).
      finish(token)
    },
    sendText: async (text) => {
      const c = get().call
      const t = text.trim()
      if (!c || c.ended || !c.awaiting || !t || !c.trace.callId) return
      const token = callSeq
      setCall({ awaiting: false, sending: t }, token)
      try {
        const res = await api.sendText(c.trace.callId, t)
        setCall({ sending: undefined }, token)
        await ingest(res.events, token)
        setCall({ awaiting: !res.ended }, token)
      } catch (e) {
        setCall({ sending: undefined }, token)
        callRequestFailed(e, token)
      }
    },
    setCallMode: (callMode) => set({ callMode }),
    backToCall: () => set({ callAway: false }),
    closeCall: () => {
      // Back to the list ends nothing: your own call goes on, and is a strip there. A test caller goes on by itself.
      if (callRunning(get())) return set({ callAway: true })
      if (get().call?.watched && !get().call?.ended) callSeq++
      set({ call: null })
    },
  } satisfies Partial<State>
}
