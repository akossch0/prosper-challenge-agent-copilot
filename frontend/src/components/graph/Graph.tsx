import { useCallback, useMemo, useRef } from 'react'
import { Panel, ReactFlow, ReactFlowProvider, useViewportStore, ViewportPortal, type Node } from '@xyflow/react'
import { addLooseStep, deleteTransition, insertStepOn, redirectTransitions } from '../../commands'
import { looseSteps, type LaidEdge } from '../../layout'
import { endsCall, findStep, humanize, toProblems } from '../../logic'
import { akey } from '../../motion'
import { mergeForPreview } from '../../preview'
import { openCall, openGlobalTransition, openSettings, openStep, openTransition, openFromNotes } from '../../nav'
import { currentStep, outcomeLine, previewOn, useStore } from '../../store'
import { ProposedNote } from '../ProposedNote'
import { AddStepIcon, FitIcon, GearIcon, MiniCrossIcon, MiniPlusIcon } from '../../ui/Icons'
import { ArrowMarkers, Arrows } from './Arrows'
import { DeletePicker } from './DeletePicker'
import { AgentCtx, DragCtx, keep, StepNode, type StepData } from './StepNode'
import { LevelSlider, useLevel } from './level'
import { useArrowDrag } from './useArrowDrag'
import { takenEdges } from '../../trace'
import { useArriving } from './arriving'
import { hideBreaking, useBreaking } from './breaking'
import { MIN_ZOOM, SMALL, useCamera } from './useCamera'
import { useEditMotion } from './useEditMotion'
import { usePointed } from './usePointed'
import './graph.css'

const nodeTypes = { step: StepNode }

function GraphInner({ agentId }: { agentId: string }) {
  const mine = useStore((s) => s.agents[agentId]?.draft)
  // A proposed change takes the draft's place on the canvas. Only looking: the draft itself is edited without it.
  const preview = useStore((s) => previewOn(s, agentId, 'graph'))
  const merged = useMemo(() => (preview ? mergeForPreview(preview.base, preview.config) : null), [preview])
  const building = useStore((s) => !!preview && s.copilot[agentId]?.proposals[preview.proposalId]?.state === 'building')
  const draft = merged?.doc ?? mine
  // On a first draft every step and arrow is new. Marking them all would say nothing, so it is drawn like any agent.
  const firstDraft = !!preview && !preview.base.nodes.length
  const marks = firstDraft ? undefined : merged?.marks
  const { shown: arrived, adding } = useArriving(firstDraft ? preview.proposalId : null, draft, building)
  const ownProblems = useStore((s) => s.agents[agentId]?.problems)
  const serverProblems = preview ? preview.problems : ownProblems
  const sel = useStore((s) => s.sel)
  const hoverGlobal = useStore((s) => s.hoverGlobal)
  const setHoverGlobal = useStore((s) => s.setHoverGlobal)
  const going = useStore((s) => (s.call && s.call.agentId === agentId && !s.call.ended ? s.call : null))
  // A call is drawn only on what it ran on, the draft or that proposed change: it never went the way of the other.
  // It is back when that is.
  const call = going && going.proposalId === preview?.proposalId ? going : null
  const lit = useStore((s) => (s.lit?.agentId === agentId && s.lit.proposalId === previewOn(s, agentId, 'graph')?.proposalId && !(s.call && !s.call.ended) ? s.lit : null))
  const select = useStore((s) => s.select)
  const renames = useStore((s) => s.renames[agentId])
  // Editing is locked while a call runs: no "+", no arrow tips to drag.
  const locked = (!!going && !going.watched) || !!preview
  // The path that breaks a guideline gives way to a call, to a stored call's path and to a previewed change.
  const walk = useBreaking(agentId, mine, !!going || !!preview || !!lit)
  // A call keeps the step names it ran with; a step renamed since still lights up under its new name.
  const callNow = useCallback((n: string) => currentStep(renames, call?.renameAt ?? 0, n), [renames, call?.renameAt])
  // A running call lights the way it has come so far, a finished one its whole path.
  const path = useMemo(
    () => (call ? { renameAt: call.renameAt, steps: call.trace.path, edges: takenEdges(call.trace) } : walk ? { renameAt: 0, steps: walk.steps, edges: walk.edges } : lit),
    [call?.trace, call?.renameAt, lit, walk], // eslint-disable-line react-hooks/exhaustive-deps
  )
  const now = useCallback((n: string) => currentStep(renames, path?.renameAt ?? 0, n), [renames, path?.renameAt])
  const liveStep = call ? callNow(call.active) : (lit?.live ?? null)
  /** A call is on its way on this graph: one of yours, or a test caller's that is followed. */
  const onPhone = !!call || !!lit?.live
  const wrap = useRef<HTMLDivElement>(null)

  // A global transition shows by highlighting its target step: on hover, and while it's selected.
  const shownGlobal = hoverGlobal ?? (sel?.kind === 'edge' && sel.global ? sel.id : null)
  const globalTarget = shownGlobal ? draft?.global_edges.find((g) => g.id === shownGlobal)?.target : undefined

  const probs = useMemo(() => (building ? [] : toProblems(serverProblems)), [serverProblems, building])

  const { drag, startDrag } = useArrowDrag(agentId, wrap)
  const frame = useMemo(() => {
    if (!merged || !preview) return null
    const { doc: d, marks: m } = merged
    const changed = new Set(d.nodes.filter((n) => m.steps.has(n.id)).map((n) => n.name))
    // Both ends of every arrow that changes are part of it.
    for (const n of d.nodes) for (const e of n.edges) if (m.edges.has(e.id)) changed.add(n.name).add(e.target)
    const around = new Set(changed)
    for (const n of d.nodes) for (const e of n.edges) if (changed.has(n.name) || changed.has(e.target)) around.add(n.name).add(e.target)
    return { key: preview.proposalId, changed: [...changed], around: [...around], arrows: m.edges }
  }, [merged, preview])
  const level = useLevel((s) => s.level)
  const { doc, lay, framed, framedRef, initVp, offscreen, fitAll } = useCamera(agentId, wrap, { draft, probs, sel, focus: globalTarget ?? liveStep, live: liveStep, lit, now, frame: arrived ? null : frame, level, whole: !!arrived, walk })
  const { pointed, point } = usePointed(!!drag || (!!walk && !walk.ended))
  /** How far zoomed out: only how large and how heavy things are drawn depends on it, never what is shown. */
  const small = useViewportStore((s) => SMALL.filter((z) => s.transform[2] < z).length)
  const { motion, swapping, probe } = useEditMotion(agentId, wrap, { doc, draft: mine, lay, framed: framedRef })

  const loose = useMemo(() => new Set(doc ? looseSteps(doc).filter((n) => marks?.steps.get(findStep(doc, n)!.id) !== 'removed') : []), [doc, marks])

  // Beside a proposed change: where its arrows start and end steps back less than the rest.
  const near = useMemo(() => new Set(doc && marks ? doc.nodes.flatMap((n) => n.edges.filter((e) => marks.edges.has(e.id)).flatMap((e) => [n.name, e.target])) : []), [doc, marks])

  const at = (pointed && doc?.nodes.find((n) => n.id === pointed.step)?.name) || null
  const only = pointed?.target ?? null
  /** An arrow of the step pointed at, in or out. On an arrow or a tag: just that one. */
  const pointedAt = useCallback((e: { source: string; target: string }) => !!at && (only ? e.source === at && e.target === only : e.source === at || e.target === at), [at, only])
  /** The steps those arrows connect: the rest fades. Not during a drag, which can end on any step. */
  const kept = useMemo(() => (at && lay && !drag ? new Set([at, ...lay.edges.filter(pointedAt).flatMap((e) => [e.source, e.target])]) : null), [at, lay, drag, pointedAt])

  const nodes = useMemo<Node[]>(() => {
    if (!doc || !lay) return []
    const visited = new Set((path?.steps ?? []).map(now))
    return doc.nodes.filter((n) => !arrived || arrived.has(n.id)).map((n) => {
      const b = lay.boxes[n.name]
      const problems = probs.filter((p) => p.step === n.name)
      const selected = sel?.kind === 'step' && sel.name === n.name
      const mark = marks?.steps.get(n.id) ?? null
      // What is marked never fades.
      const strong = selected || !!mark || problems.length > 0 || visited.has(n.name) || liveStep === n.name || globalTarget === n.name || !!motion?.accentSteps.has(n.id)
      return {
        id: n.id,
        type: 'step',
        position: { x: b.x, y: b.y },
        width: b.w,
        height: b.h,
        draggable: false,
        selectable: false,
        data: {
          name: n.name,
          sub: n.task_messages[0]?.content ?? '',
          isStart: doc.initial_node === n.name,
          // What a call does, not just the checkbox: after-step actions decide when they're set.
          isEnd: n.end || endsCall(n),
          endOverridden: n.post_actions.length > 0 && !endsCall(n),
          canAdd: !endsCall(n) && !preview,
          mark,
          comes: !!arrived,
          note: walk?.notes.get(n.name) ?? null,
          aside: kept ? (strong || kept.has(n.name) ? null : 'off') : (onPhone || walk) && !strong && !walk?.notes.has(n.name) ? 'quiet' : !marks || mark || visited.has(n.name) || liveStep === n.name ? null : near.has(n.name) ? 'near' : 'far',
          // Only at Steps: at Everything the arrows are there, at Outline a card is just its name.
          back: (level === 'steps' ? (lay.tags[n.name] ?? []) : []).map((t) => ({
            ...t,
            state: t.labels.some((l) => sel?.kind === 'edge' && !sel.global && sel.id === l.id) ? 'sel' : t.labels.some((l) => path?.edges.some((x) => now(x.source) === n.name && x.id === l.id)) ? 'lit' : null,
            mark: (marks && (['added', 'changed', 'removed'] as const).find((m) => t.labels.some((l) => marks.edges.get(l.id) === m))) ?? null,
          })),
          editable: !locked,
          live: liveStep === n.name,
          visited: visited.has(n.name),
          selected,
          globalTarget: globalTarget === n.name,
          dropTarget: drag?.over === n.name,
          problems,
          id: n.id,
          loose: loose.has(n.name),
          looseTag: n.edges.length ? 'NOT REACHED' : 'NOT CONNECTED',
          grow: !!motion?.grow.has(n.id),
          accent: motion?.accentSteps.has(n.id) ? motion.accent : null,
        } satisfies StepData,
      }
    })
  }, [doc, lay, liveStep, path, now, probs, sel, globalTarget, drag?.over, loose, motion, locked, preview, marks, near, kept, level, onPhone, arrived?.size, walk]) // eslint-disable-line react-hooks/exhaustive-deps

  // A first draft on its way here: no empty graph for a moment before it.
  const coming = useStore((s) => s.copilotOpen && (s.list?.find((a) => a.id === agentId)?.first_draft ?? true))

  if (!doc) return null
  const settingsBtn = (on: boolean) => (
    <button className={`ib ${on ? 'on' : ''}`} aria-label="Agent settings" title="Agent settings" aria-pressed={on} onClick={() => (on ? select(null) : openSettings(agentId))}>
      <GearIcon />
    </button>
  )
  const agentSel = sel?.kind === 'agent' || (sel?.kind === 'edge' && !!sel.global)
  if (!lay)
    return (
      <div ref={wrap} className="graph-wrap">
        <div className="graph-tools graph-tools-abs">
          <div className="tool-pill">{settingsBtn(agentSel)}</div>
        </div>
        <div className={`graph-empty ${coming ? 'late' : ''}`}>
          <button
            className="btn"
            onClick={() => addLooseStep(agentId)}
          >
            Add the first step
          </button>
          <button className="btn2" onClick={() => openFromNotes(agentId)}>Build from notes</button>
        </div>
      </div>
    )
  const fitName = 'Show whole graph'
  const flash = call?.flash ? { ...call.flash, source: callNow(call.flash.source) } : null
  /** The arrow the call takes right now. */
  const isFlash = (e: LaidEdge) => (!!walk?.taken && walk.taken.source === e.source && e.labels.some((l) => l.id === walk.taken!.id)) || !!flash && flash.source === e.source && e.labels.some((l) => l.id === flash.id)
  const litEdge = (source: string, id: string) => !!path?.edges.some((x) => now(x.source) === source && x.id === id)
  const selEdge = (id: string) => sel?.kind === 'edge' && !sel.global && sel.id === id
  const isOn = (e: LaidEdge) => isFlash(e) || e.labels.some((l) => selEdge(l.id) || litEdge(e.source, l.id))
  const marked = (e: LaidEdge) => !!marks && e.labels.some((l) => marks.edges.has(l.id))
  const accented = (e: LaidEdge) => !!motion?.accentEdges.has(akey(e))
  /** Lit: a step it connects, or its tag, is pointed at. Or it leads back up from the selected step, where it isn't drawn otherwise. */
  const peeked = (e: LaidEdge) => pointedAt(e) || (e.tucked && level !== 'everything' && sel?.kind === 'step' && sel.name === e.source)
  // Below Everything an arrow that leads back up is drawn while it's lit, selected, on a call's path, or part of a change.
  const stepId = new Map(doc.nodes.map((n) => [n.name, n.id]))
  const there = (e: LaidEdge) => !arrived || (arrived.has(stepId.get(e.source) ?? '') && arrived.has(stepId.get(e.target) ?? ''))
  const edges = lay.edges.filter(there).filter((e) => !e.tucked || level === 'everything' || peeked(e) || isOn(e) || marked(e) || accented(e))
  /** At Outline a label shows only where its arrow says something. */
  const labelled = (e: LaidEdge) => level !== 'outline' || isOn(e) || marked(e) || peeked(e) || accented(e)
  /** Which arrow a part of it belongs to, for usePointed. */
  const arrowAttrs = (e: LaidEdge) => ({ 'data-from': doc.nodes.find((n) => n.name === e.source)?.id, 'data-target': e.target, 'data-lit': pointedAt(e) || undefined })
  /** Fades while something elsewhere is pointed at. */
  const faded = (e: LaidEdge) => !!kept && !peeked(e) && !isOn(e) && !marked(e) && !accented(e)
  /** Not on the way a running call has come. */
  const quiet = (e: LaidEdge) => (onPhone || !!walk) && !faded(e) && !peeked(e) && !isOn(e)
  return (
    <div ref={wrap} className={`graph-wrap ${locked ? 'locked' : ''} ${framed ? 'framed' : ''} ${arrived ? 'comes-in' : ''} ${walk && !walk.ended ? 'walking' : ''} ${level} ${small ? `zoomed-${small}` : ''}`} {...point}>
      {swapping > 0 && <div key={swapping} className="graph-swap" aria-hidden />}
      <ArrowMarkers />
      <AgentCtx.Provider value={agentId}>
        <DragCtx.Provider value={startDrag}>
          {initVp && (
            <ReactFlow
              defaultViewport={initVp}
              nodes={nodes}
              edges={[]}
              nodeTypes={nodeTypes}
              nodesDraggable={false}
              nodesConnectable={false}
              elementsSelectable={false}
              minZoom={MIN_ZOOM}
              maxZoom={1.6}
              panOnScroll
              proOptions={{ hideAttribution: true }}
              onNodeClick={(_, n) => openStep(agentId, (n.data as StepData).name)}
              onPaneClick={() => select(null)}
            >
              {/* While a call runs, a thin brand-gradient ring travels around the canvas: above the cards, under the toolbar
                  (same layer, earlier in the page), and never in the way of the pointer. */}
              <div className={`call-glow ${onPhone ? 'on' : ''}`} aria-hidden>
                <div className="call-glow-soft" />
                <div className="call-glow-ring" />
              </div>
              <ViewportPortal>
                <Arrows inPlace={!!arrived} lay={lay} edges={edges} peeked={peeked} faded={faded} quiet={quiet} motion={motion} probe={probe} isOn={isOn} taken={isFlash} takenKey={path?.edges.length ?? 0} marks={marks} attrs={arrowAttrs} onClick={() => select(null)} />
                {edges
                  .filter((e) => e.labels.length)
                  .map((e) => (
                    <div key={`l-${akey(e)}`} {...arrowAttrs(e)} className={`edge-labels ${e.kind} ${e.kind === 'self' ? 'self-tb' : ''} ${e.tucked ? 'tucked' : ''} ${peeked(e) ? 'hot' : ''} ${labelled(e) ? '' : 'away'} ${faded(e) ? 'off' : quiet(e) ? 'quiet' : marks && !marked(e) && !isOn(e) && !peeked(e) ? 'far' : ''}`} style={{ left: e.lx, top: e.ly }}>
                      {e.labels.map((l) => {
                        const isSel = selEdge(l.id)
                        const isFlash = flash && flash.source === e.source && flash.id === l.id
                        // Selected wins over the lit path.
                        const state = isSel ? 'sel' : isFlash ? 'flash' : litEdge(e.source, l.id) ? 'lit' : ''
                        const acc = motion?.accentEdges.has(akey(e)) ? `accent-${motion.accent}` : ''
                        // A new transition's label waits for its arrow to draw.
                        const arrive = motion?.newLabels.has(l.id) ? (motion.drawn.has(akey(e)) ? 'arrive-late' : 'arrive') : ''
                        return (
                          <div key={l.id} className={`edge-chip-row ${arrive} ${marks?.edges.get(l.id) ?? ''}`}>
                            <button className={`edge-chip ${state} ${acc}`} onClick={() => openTransition(agentId, e.source, l.id.replace(/^old:/, ''))} title={findStep(doc, e.source)?.edges.find((x) => x.id === l.id)?.description}>
                              {l.label}
                            </button>
                            {!preview && <button
                              className="edge-plus"
                              aria-label={`Insert a step on ${l.label}`}
                              title="Insert a step here"
                              onClick={() => insertStepOn(agentId, e.source, l.id)}
                            >
                              <MiniPlusIcon />
                            </button>}
                            {!locked && (
                              <button
                                className="edge-del nodrag nopan"
                                aria-label={`Delete ${l.label}`}
                                title="Delete transition"
                                onPointerDown={keep}
                                onMouseDown={keep}
                                onClick={(ev) => {
                                  ev.stopPropagation()
                                  deleteTransition(agentId, e.source, l.id)
                                }}
                              >
                                <MiniCrossIcon />
                              </button>
                            )}
                          </div>
                        )
                      })}
                    </div>
                  ))}
                {/* The selected arrow's tip comes last, so where tips touch it's the one you grab. */}
                {!preview && [...edges].sort((a, b) => Number(a.labels.some((l) => selEdge(l.id))) - Number(b.labels.some((l) => selEdge(l.id)))).map((e) => {
                  // With one of its transitions selected, only that one moves; otherwise the whole arrow does.
                  const picked = e.labels.find((l) => selEdge(l.id))
                  const ids = picked ? [picked.id] : e.labels.map((l) => l.id)
                  return (
                    <div
                      key={`t-${akey(e)}`}
                      className={`edge-tip nodrag nopan ${picked ? 'sel' : ''}`}
                      {...arrowAttrs(e)}
                      style={picked ? { left: e.tx, top: e.ty } : { left: e.gx, top: e.gy }}
                      title="Drag onto another step to redirect"
                      onPointerDown={(ev) =>
                        startDrag(ev, {
                          onDrop: (target) => {
                            if (target === e.target) return
                            redirectTransitions(agentId, e.source, ids, target)
                          },
                        })
                      }
                    />
                  )
                })}
                {motion?.cardGhosts.map((g) => (
                  <div key={`g-${g.key}`} className="step-ghost" style={{ left: g.box.x, top: g.box.y, width: g.box.w, height: g.box.h }} aria-hidden>
                    <div className="step">
                      <div className="step-head">
                        <span className="strong step-name">{humanize(g.name)}</span>
                      </div>
                      <div className={`step-sub ${g.sub ? '' : 'dim'}`}>{g.sub || 'No instructions yet'}</div>
                    </div>
                  </div>
                ))}
              </ViewportPortal>

              <Panel position="top-left">
                <div className="graph-tools">
                  {/* One quiet pill: add first, then the view and the agent. */}
                  <div className="tool-pill" role="toolbar" aria-label="Canvas">
                    {!locked && (
                      <>
                        <button
                          className="ib"
                          aria-label="Add a step"
                          title="Add a step"
                          onClick={() => addLooseStep(agentId)}
                        >
                          <AddStepIcon />
                        </button>
                        <span className="tool-sep" aria-hidden />
                      </>
                    )}
                    <button
                      className="ib"
                      aria-label={fitName}
                      title={fitName}
                      onClick={fitAll}
                    >
                      <FitIcon />
                    </button>
                    {settingsBtn(agentSel)}
                  </div>
                  {/* While the copilot writes and checks a first draft, only what comes in is worth a word. */}
                  {preview && building && adding && <span className="preview-chip"><span key={adding} className="adding">Adding <strong>{humanize(adding)}</strong></span></span>}
                  {preview && !(arrived && building) && <span className="preview-chip"><ProposedNote first={firstDraft} /></span>}
                  {walk && <span className="preview-chip breaking-chip" title={walk.reason ?? undefined}><span>{walk.text}</span><button className="link" onClick={hideBreaking}>Hide</button></span>}
                  {offscreen && <button className="btn2 fit-all" onClick={fitAll}>{fitName}</button>}
                  {lit && lit.agentId === agentId && (
                    <span className="last-call-chip">
                      <button
                        className="last-call-open"
                        title={lit.callId ? 'Open this call' : 'The call was not saved'}
                        disabled={!lit.callId}
                        onClick={() => lit.callId && openCall(agentId, lit.callId)}
                      >
                        <span className="last-call-name">{lit.title ?? 'Last call'}</span>
                        <span className="last-call-how">{lit.live ? 'On the phone' : outcomeLine(lit.outcome, lit.endStep ? now(lit.endStep) : lit.endStep)}</span>
                        {lit.ranOn && <span className="last-call-how">Ran on {lit.ranOn === 'draft' ? 'another draft' : `v${lit.ranOn}`}</span>}
                      </button>
                      <button className="last-call-clear" aria-label="Clear the last call’s highlight" title="Clear the highlight" onClick={() => useStore.setState({ lit: null })}>
                        <MiniCrossIcon />
                      </button>
                    </span>
                  )}
                </div>
              </Panel>
              {/* Global transitions sit in the bottom-left corner, apart from the toolbar's chips and hints. */}
              {doc.global_edges.length > 0 && (
                <Panel position="bottom-left">
                    <div className="globals">
                      <span className="lbl" style={{ margin: 0 }}>From any step</span>
                      {doc.global_edges.map((g) => {
                        const on = shownGlobal === g.id
                        return (
                          <button
                            key={g.id}
                            className={`edge-chip global ${on ? 'sel' : ''} ${marks?.edges.get(g.id) ?? ''}`}
                            onMouseEnter={() => setHoverGlobal(g.id)}
                            onMouseLeave={() => setHoverGlobal(null)}
                            onFocus={() => setHoverGlobal(g.id)}
                            onBlur={() => setHoverGlobal(null)}
                            onClick={() => openGlobalTransition(agentId, g.id.replace(/^old:/, ''))}
                            title={`From any step to ${humanize(g.target)}`}
                          >
                            {humanize(g.function)}
                          </button>
                        )
                      })}
                    </div>
                </Panel>
              )}
              <LevelSlider />
            </ReactFlow>
          )}
        </DragCtx.Provider>
      </AgentCtx.Provider>
      {drag && (
        <svg className="drag-line" aria-hidden>
          <line x1={drag.x0} y1={drag.y0} x2={drag.x} y2={drag.y} />
          <circle cx={drag.x} cy={drag.y} r={4} />
        </svg>
      )}
      <DeletePicker agentId={agentId} canvas={wrap} />
    </div>
  )
}

export function Graph(props: { agentId: string }) {
  // A fresh canvas per agent: it opens at its own fitted viewport, with nothing carried over to animate.
  return (
    <ReactFlowProvider key={props.agentId}>
      <GraphInner {...props} />
    </ReactFlowProvider>
  )
}
