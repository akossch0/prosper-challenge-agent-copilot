// Calls: the live one (voice or text), the stored ones and their traces, the test callers, and the path lit on
// the graph.

import { showTab } from '../dock'
import { api, ApiError, Unreachable, type ProsperMessage } from '../api'
import { judgedRun } from '../judged'
import { isOutgoing, same } from '../logic'
import { applyMessage, emptyTrace, fromStored, takenEdges, traceFromStored } from '../trace'
import type { AgentDoc } from '../types'
import type { CallRow } from '../api'
import type { Proposal } from '../copilot/types'
import type { VoiceHandle } from '../voice'
import { callErrorText, failure, message } from './errors'
import { callerOnPhone, callersOf, callRunning, coveringRecords, requiredInputs, sourceLabel, targetOf } from './selectors'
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
    proposalId: c.proposalId,
    renameAt: c.renameAt,
    steps: t.path,
    edges: takenEdges(t),
    durationMs: t.ended?.duration_s != null ? t.ended.duration_s * 1000 : endedAt - c.startedAt,
    outcome: t.ended?.outcome ?? end.outcome,
    endStep: t.ended?.end_step ?? end.step,
  }
}

/** The proposed change a call ran on, while that is still to be decided. A "before" call ran without it. */
function changeOf(row: CallRow | undefined, proposals: Record<string, Proposal> | undefined): Proposal | null {
  const p = proposals?.[String(row?.meta?.proposal_id ?? '')]
  return p && row?.meta?.side !== 'before' && (p.state === 'checking' || p.state === 'ready') && !p.clashes.length ? p : null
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
    const now = c.proposalId ? get().preview?.config : get().agents[c.agentId]?.draft
    const fits = !!now && !!c.ran && same(c.ran, now)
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
      if (!get().calls[agentId]?.some((c) => c.id === callId)) await get().loadCalls(agentId)
      const rowOf = () => get().calls[agentId]?.find((c) => c.id === callId) ?? get().traces[callId]?.row
      const a = get().agents[agentId]
      if (!get().traces[callId] || !a) return false
      // It is drawn on what it ran on: a proposed change nobody decided on yet, else the draft.
      const change = changeOf(rowOf(), get().copilot[agentId]?.proposals)
      if (change) {
        await get().showPreview(agentId, change.id, 'graph')
        if (get().preview?.proposalId !== change.id) return false
      } else {
        if (!a.draft.nodes.length) {
          get().flashToast('The agent this call ran on is gone, so there is no graph to show it on.')
          return false
        }
        if (get().preview?.agentId === agentId) get().hidePreview()
      }
      // The graph it ran on, to match its steps to those on screen by id (names can change since).
      const { trace, config } = get().traces[callId]
      const n = rowOf()?.version_number ?? trace.version
      let ran: AgentDoc | null = config ?? (a.latest && a.latest.n === n ? a.latest.doc : null)
      if (!ran && n) ran = await api.version(agentId, n).then((v) => v.config as AgentDoc, () => null)
      // Hidden meanwhile, the change stays what the call is on.
      let on = get().preview?.config ?? a.draft
      const draw = () => {
        const { trace: t } = get().traces[callId]
        const row = rowOf()
        const { preview, agents } = get()
        if (!change) on = agents[agentId]?.draft ?? on
        else if (preview?.proposalId === change.id) on = preview.config
        const doc = on
        const byId = new Map(doc.nodes.map((x) => [x.id, x.name]))
        const nowName = (name: string) => {
          const id = ran?.nodes.find((x) => x.name === name)?.id
          if (id) return byId.get(id) ?? null
          return doc.nodes.some((x) => x.name === name) ? name : null
        }
        const leadsTo = new Map(doc.nodes.flatMap((x) => x.edges.map((e) => [e.id, e.target])))
        // Steps and arrows that no longer exist are skipped, and arrows that lead somewhere else now.
        const steps = t.path.map(nowName).filter((x): x is string => !!x)
        const edges = t.events.flatMap((e) => {
          if (e.type !== 'transition' || e.global || !e.id || leadsTo.get(e.id) !== nowName(e.to)) return []
          const source = nowName(e.from)
          return source ? [{ source, id: e.id }] : []
        })
        const end = t.ended?.end_step ?? row?.end_step ?? t.path[t.path.length - 1]
        const live = !t.ended && callerOnPhone(get(), agentId, callId)
        const caller = change?.gate?.seeds.find((x) => [...(x.after?.live ?? []), ...(x.after?.call_ids ?? [])].includes(callId))?.name
        set({
          lit: {
            agentId,
            callId,
            proposalId: change?.id,
            at: Date.now(),
            // Names are already today's.
            renameAt: get().renames[agentId]?.length ?? 0,
            steps,
            edges,
            live: live ? ((end && nowName(end)) || doc.initial_node) : undefined,
            title: caller ?? (row ? sourceLabel(row, callersOf(get(), agentId)) : 'Call'),
            ranOn: ran && !same(ran, doc) ? (config ? 'draft' : n ?? undefined) : undefined,
            durationMs: (t.ended?.duration_s ?? row?.duration_s ?? 0) * 1000,
            outcome: t.ended?.outcome ?? row?.outcome ?? null,
            endStep: end ? nowName(end) : null,
          },
        })
        return live
      }
      const follow = async () => {
        const mine = () => get().lit?.callId === callId && !!get().lit?.live
        while (mine()) {
          await wait(700)
          if (!mine()) return
          await get().loadTrace(callId)
          if (mine()) draw()
        }
      }
      if (draw()) void follow()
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
    loadSeeds: async (id, proposalId) => {
      const key = proposalId ?? id
      clearTimeout(seedTimers[key])
      try {
        const list = await api.seeds(id, proposalId)
        set({ seeds: { ...get().seeds, [key]: list } })
        // Their calls are made in the background: look again until they are over.
        if (list.some((x) => x.last_run?.running)) seedTimers[key] = setTimeout(() => void get().loadSeeds(id, proposalId), 1500)
      } catch {
        /* keeps the last list */
      }
    },
    runSeeds: async (id, seedIds) => {
      const proposalId = targetOf(get(), id)?.proposalId
      const key = proposalId ?? id
      try {
        // They call what is on screen: the draft, or the proposed change on it.
        await get().flushDraft(id)
        if (proposalId && !(await get().editsSaved())) return
        const now = new Map((await api.runSeeds(id, seedIds, proposalId)).map((x) => [x.id, x]))
        set({ seeds: { ...get().seeds, [key]: (get().seeds[key] ?? []).map((x) => now.get(x.id) ?? x) } })
        if (seedIds?.length === 1) void get().watchCaller(id, seedIds[0])
      } catch (e) {
        get().flashToast(`Couldn't start the call. ${message(e)}`)
      }
      void get().loadSeeds(id, proposalId)
    },
    watchCaller: async (id, seedId) => {
      const on = targetOf(get(), id)
      const ran = on?.doc
      const key = on?.proposalId ?? id
      const seed = get().seeds[key]?.find((x) => x.id === seedId)
      // Your own call keeps the panel and the graph; the caller goes on in the background.
      if (!ran || !seed || callRunning(get())) return
      playOut()
      const token = ++callSeq
      const before = seed.last_run?.call_id
      if (!on.proposalId && get().preview?.agentId === id) get().hidePreview()
      set({
        lit: null,
        callAway: false,
        call: { agentId: id, version: null, ran, proposalId: on.proposalId, trace: emptyTrace(), active: ran.initial_node, flash: null, startedAt: Date.now(), ended: false, renameAt: get().renames[id]?.length ?? 0, mode: 'text', caller: { id: seed.id, name: seed.name }, watched: true },
      })
      showCall()
      // One that has been going for a while is joined where it is, not played again from its start.
      let joined = false
      const watching = () => token === callSeq && !!get().call && !get().call!.ended
      const lastRun = () => get().seeds[key]?.find((x) => x.id === seedId)?.last_run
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
          await get().loadSeeds(id, on.proposalId)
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
        set({ seeds: Object.fromEntries(Object.entries(get().seeds).map(([key, list]) => [key, list.filter((x) => x.id !== seedId)])) })
      } catch (e) {
        get().flashToast(`Not removed. ${message(e)}`)
      }
    },
    startCall: async (id, record) => {
      const on = targetOf(get(), id)
      if (!on) return
      const { doc, proposalId } = on
      // An outgoing agent calls about a record whose fields cover its details: the one picked, else the last one used.
      if (isOutgoing(doc) && requiredInputs(doc).length) {
        const ok = coveringRecords(doc, get().records)
        if (!ok.some((x) => x.id === record)) record = ok.find((x) => x.id === get().lastRecord[id])?.id ?? ok[0]?.id
        if (!record) {
          // Records still loading (or none fits): the backend would refuse the call for missing inputs.
          get().flashToast(get().records.length ? 'No record covers this agent’s inputs.' : 'The records are still loading. Try again in a moment.')
          return
        }
        set({ lastRecord: { ...get().lastRecord, [id]: record } })
      } else record = undefined
      if (proposalId) void get().showPreview(id, proposalId, 'graph')
      showCall()
      // A call that's still running (on this or another agent) ends first.
      if (callRunning(get())) await get().hangUp()
      playOut()
      const token = ++callSeq
      const mode = get().callMode
      const renameAt = get().renames[id]?.length ?? 0
      // It is drawn on what it runs on: a change that is still being written makes way for a call to the draft.
      if (!proposalId && get().preview?.agentId === id) get().hidePreview()
      set({ lit: null, callAway: false, call: { agentId: id, version: null, proposalId, trace: emptyTrace(), active: doc.initial_node, flash: null, startedAt: Date.now(), ended: false, renameAt, record, mode } })
      // It runs on the agent as it is on screen.
      await get().flushDraft(id)
      const saved = !proposalId || (await get().editsSaved())
      if (token !== callSeq || get().call?.ended) return
      const now = targetOf(get(), id)
      if (!now || !saved || get().agents[id].saving === 'error') return finish(token, failure('unreachable'))
      if (now.proposalId !== proposalId) return finish(token, failure('failed', 'The proposed change is no longer showing.'))
      if (now.errors.length) return finish(token, failure('refused', `${now.errors[0].message}${proposalId ? '' : ' Your edits are kept in the draft.'}`, now.errors))
      setCall({ ran: now.doc, startedAt: Date.now() }, token)
      const what = proposalId ? { proposal_id: proposalId } : { draft: true as const }
      if (mode === 'text') {
        try {
          const res = await api.startTextCall(id, { ...what, ...(record ? { record_id: record } : {}) })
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
          { agent_id: id, ...what, ...(record ? { record_id: record } : {}) },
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
