"""The compiled nodes against the real Pipecat Flows FlowManager (no LLM, no network)."""

from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat_flows import FlowManager

from agent_builder import compile_agent
from tests.helpers import RecordingHooks, minimal


def flow_manager(compiled):
    aggregators = LLMContextAggregatorPair(LLMContext())
    worker = PipelineWorker(Pipeline([aggregators.user(), aggregators.assistant()]), enable_rtvi=False)
    return FlowManager(
        llm=None, context_aggregator=aggregators, worker=worker, global_functions=compiled.global_functions
    )


async def test_real_flows_records_steps_when_nodes_are_set():
    hooks = RecordingHooks()
    compiled = compile_agent(minimal(), hooks=hooks)
    fm = flow_manager(compiled)
    await compiled.initialize(fm)
    assert hooks.events == [("step", "a")]
    fm._context_aggregator.user()._context.add_message({"role": "user", "content": "Hi."})
    _, nxt = await compiled.initial_node["functions"][0].handler({"x": "1"}, fm)
    assert hooks.events == [("step", "a")]  # not yet: Flows sets the node after the result
    await fm.set_node_from_config(nxt)
    assert hooks.events[1:] == [("transition", "a", "b", "go_b", {"x": "1"}, False), ("step", "b")]
    assert fm.state == {"x": "1"} and fm.current_node == "b"


async def test_real_flows_refuses_a_transition_before_the_other_person_speaks():
    """First-turn guard: with only the agent's instructions in context, a step transition and
    a global transition are both refused and the call stays on the step."""
    hooks = RecordingHooks()
    doc = minimal(global_edges=[{"function": "emergency", "description": "Emergency.", "target": "b"}])
    compiled = compile_agent(doc, hooks=hooks)
    fm = flow_manager(compiled)
    await compiled.initialize(fm)
    funcs = {f.name: f for f in compiled.initial_node["functions"]}
    for fn in (funcs["go_b"], compiled.global_functions[0]):
        result, nxt = await fn.handler({"x": "1"}, fm)
        assert nxt is None and result["status"] == "refused" and "Wait for their answer" in result["reason"]
    assert hooks.events == [("step", "a")] and fm.current_node == "a" and fm.state == {}
    # An assistant line alone is not the other person speaking.
    fm._context_aggregator.user()._context.add_message({"role": "assistant", "content": "Hello?"})
    assert (await funcs["go_b"].handler({}, fm))[0]["status"] == "refused"
    fm._context_aggregator.user()._context.add_message({"role": "user", "content": "Yes, speaking."})
    result, nxt = await funcs["go_b"].handler({"x": "1"}, fm)
    assert result["status"] == "success" and nxt["name"] == "b"


async def test_text_mode_tts_say_does_not_block_setting_the_node():
    """Flows waits after a tts_say for its action to finish; the text-mode override must
    not leave that wait hanging."""
    import asyncio

    from app.recorder import CallRecorder
    from app.text_session import TextCallSession

    doc = minimal()
    doc["nodes"][0]["pre_actions"] = [{"type": "tts_say", "text": "This call may be recorded."}]
    out = []

    async def emit(msg):
        out.append(msg)

    rec = CallRecorder(agent_id="a", version_number=1, end_steps={"b"}, emitter=emit, persist=False)
    compiled = compile_agent(doc, hooks=rec)
    fm = flow_manager(compiled)
    session = TextCallSession({"agent_id": "a"})
    session.recorder, session.worker, session.flow_manager = rec, fm._worker, fm
    session._aggregators = fm._context_aggregator
    fm.register_action("tts_say", session._say_action)
    await rec.start()
    queued = []
    from app.text_session import ScriptedSpeechFrame

    async def queue_frame(frame, *args, **kwargs):
        queued.append(frame)
        if isinstance(frame, ScriptedSpeechFrame):  # it reaches the end of the pipeline a bit later
            asyncio.get_running_loop().call_later(0.05, lambda: asyncio.ensure_future(session._on_scripted(frame)))

    fm._worker.queue_frame = queue_frame
    await asyncio.wait_for(compiled.initialize(fm), timeout=5)
    # The line is queued in order; Flows finishes setting the node once it was recorded.
    spoken = [(f.text, f.step) for f in queued if isinstance(f, ScriptedSpeechFrame)]
    assert spoken == [("This call may be recorded.", "a")]
    assert [m["text"] for m in out if m["type"] == "prosper.turn"] == ["This call may be recorded."]
