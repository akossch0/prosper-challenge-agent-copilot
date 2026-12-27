"""Recorder ordering rules and text-mode scripted speech (no DB, no network)."""

from pipecat.frames.frames import EndFrame

from app.recorder import CallRecorder


def recorder(emitted):
    async def emit(msg):
        emitted.append(msg)

    return CallRecorder(agent_id="a", version_number=1, end_steps={"b"}, emitter=emit, persist=False)


async def test_nothing_follows_call_ended():
    out: list[dict] = []
    rec = recorder(out)
    await rec.start()
    await rec.on_step("a")
    await rec.end(reason="client_disconnected")
    # A reply cut off by the cancel arrives after the end: dropped.
    assert await rec.turn("agent", "Sorry, I was saying") is None
    await rec.on_step("b")
    await rec.error("x", "late")
    assert out[-1]["type"] == "prosper.call_ended"
    assert [m["type"] for m in out].count("prosper.call_ended") == 1
    assert rec.path == ["a"]


async def test_agent_reply_belongs_to_the_step_it_started_on():
    out: list[dict] = []
    rec = recorder(out)
    await rec.start()
    await rec.on_step("a")
    rec.agent_turn_started()
    await rec.on_step("b")  # a transition in the same response
    msg = await rec.turn("agent", "Let me check that.")
    assert msg["step"] == "a"
    rec.agent_turn_started()
    assert (await rec.turn("agent", "Goodbye."))["step"] == "b"
    assert (await rec.turn("caller", "Bye."))["step"] == "b"


class FakeLLM:
    """Builds a processor that answers every LLMContextFrame with `replies` (in order), late."""

    @staticmethod
    def make(replies, delay=0.2):
        import asyncio

        from pipecat.frames.frames import (
            LLMContextFrame,
            LLMFullResponseEndFrame,
            LLMFullResponseStartFrame,
            LLMTextFrame,
        )
        from pipecat.processors.frame_processor import FrameProcessor

        replies = list(replies)

        class _LLM(FrameProcessor):
            async def process_frame(self, frame, direction):
                await super().process_frame(frame, direction)
                if isinstance(frame, LLMContextFrame):
                    await asyncio.sleep(delay)
                    text = replies.pop(0) if replies else "..."
                    await self.push_frame(LLMFullResponseStartFrame())
                    await self.push_frame(LLMTextFrame(text))
                    await self.push_frame(LLMFullResponseEndFrame())
                    return
                await self.push_frame(frame, direction)

        return _LLM()


async def run_text_session(doc, replies, drive):
    """A TextCallSession on a real pipeline and FlowManager with a fake LLM; `drive(session, fm)`."""
    import asyncio

    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.worker import PipelineWorker
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
    from pipecat.workers.runner import WorkerRunner
    from pipecat_flows import FlowManager

    from agent_builder import compile_agent
    from app.text_session import TextCallSession, _ScriptedSpeechSink

    out: list[dict] = []
    rec = CallRecorder(agent_id="a", version_number=1, end_steps={"b"}, emitter=None, persist=False)

    async def emit(msg):
        out.append(msg)

    rec.emitter = emit
    compiled = compile_agent(doc, hooks=rec)
    session = TextCallSession({"agent_id": "a"})
    aggregators = LLMContextAggregatorPair(LLMContext())
    session._aggregators = aggregators
    pipeline = Pipeline(
        [aggregators.user(), FakeLLM.make(replies), aggregators.assistant(), _ScriptedSpeechSink(session._on_scripted)]
    )
    worker = PipelineWorker(pipeline, enable_rtvi=False)
    fm = FlowManager(
        llm=None, context_aggregator=aggregators, worker=worker, global_functions=compiled.global_functions
    )
    session.recorder, session.worker, session.flow_manager = rec, worker, fm

    @aggregators.assistant().event_handler("on_assistant_turn_started")
    async def _started(_a):
        rec.agent_turn_started()

    @aggregators.assistant().event_handler("on_assistant_turn_stopped")
    async def _stopped(_a, message):
        await rec.turn("agent", message.content)

    fm.register_action("tts_say", session._say_action)
    fm.register_action("end_conversation", session._end_action)
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    task = asyncio.create_task(runner.run())
    await asyncio.sleep(0.2)
    await rec.start()
    await compiled.initialize(fm)
    await drive(session, fm, compiled)
    try:
        await asyncio.wait_for(task, timeout=10)
    finally:
        if not task.done():
            await worker.cancel()
    return out, aggregators.assistant().context


async def test_text_mode_post_action_goodbye_follows_the_end_step_reply():
    """Voice says the end step's LLM reply first and the end_conversation text after it."""
    import asyncio

    from tests.helpers import minimal

    doc = minimal()
    doc["nodes"][0]["pre_actions"] = [{"type": "tts_say", "text": "This call may be recorded."}]
    doc["nodes"][1]["post_actions"] = [{"type": "end_conversation", "text": "Goodbye."}]

    async def drive(session, fm, compiled):
        await asyncio.sleep(0.6)  # the opening reply
        fm._context_aggregator.user()._context.add_message({"role": "user", "content": "Hi."})
        _, nxt = await compiled.initial_node["functions"][0].handler({"x": "1"}, fm)
        await fm.set_node_from_config(nxt)

    out, context = await run_text_session(doc, ["Hello.", "Thank you for calling."], drive)
    turns = [(m["text"], m["step"]) for m in out if m["type"] == "prosper.turn"]
    assert turns == [
        ("This call may be recorded.", "a"),
        ("Hello.", "a"),
        ("Thank you for calling.", "b"),
        ("Goodbye.", "b"),
    ]
    said = [m.get("content") for m in context.get_messages() if m.get("role") == "assistant"]
    assert said[-2:] == ["Thank you for calling.", "Goodbye."]


async def run_voice_end(frames, *, ready=True, before_gate=()):
    """A recorder on step b (an end step) behind bot.end_gate, as run_bot wires it, on
    Pipeline[*before_gate, gate, Sink]; queues `frames`. Returns what reached the sink."""
    import asyncio

    from pipecat.frames.frames import OutputTransportMessageUrgentFrame, TextFrame
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.worker import PipelineWorker
    from pipecat.processors.frame_processor import FrameProcessor
    from pipecat.workers.runner import WorkerRunner

    import bot

    seen: list[str] = []
    out: list[dict] = []
    rec = recorder(out)
    emitter = bot.RTVIEmitter()
    emitter.ready = ready
    rec.emitter = emitter

    class Sink(FrameProcessor):  # transport.output, then the assistant aggregator
        async def process_frame(self, frame, direction):
            await super().process_frame(frame, direction)
            if isinstance(frame, OutputTransportMessageUrgentFrame):
                seen.append(frame.message["data"]["type"])
            elif isinstance(frame, EndFrame):
                seen.append("EndFrame")
            elif isinstance(frame, TextFrame):
                asyncio.create_task(rec.turn("agent", frame.text))  # a turn handler task
            await self.push_frame(frame, direction)

    gate = bot.end_gate(emitter, rec, lambda: {"reason": "pipeline_ended"})
    worker = PipelineWorker(Pipeline([*before_gate, gate, Sink()]), enable_rtvi=False)
    emitter.worker = worker
    worker.add_reached_downstream_filter((bot.EndMarkerFrame,))

    @worker.event_handler("on_frame_reached_downstream")
    async def _reached(_w, frame):
        if isinstance(frame, bot.EndMarkerFrame):
            gate.marker_reached_end()

    await rec.start()
    await rec.on_step("b")
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    task = asyncio.create_task(runner.run())
    await asyncio.sleep(0.2)
    if ready:
        seen.clear()
    await worker.queue_frames(frames)
    await asyncio.wait_for(task, timeout=10)
    return seen, rec


async def test_voice_end_gate_sends_call_ended_before_the_end_frame():
    """CallEndGate holds the EndFrame until what came before it drained, ends the record,
    pushes call_ended as an RTVI server message, and only then lets the EndFrame through."""
    seen, rec = await run_voice_end([EndFrame()])
    assert seen[-2:] == ["prosper.call_ended", "EndFrame"]
    assert rec.ended and rec.outcome == "completed"


async def test_voice_goodbye_turn_emitted_during_the_drain_precedes_call_ended():
    from pipecat.frames.frames import TextFrame

    seen, _ = await run_voice_end([TextFrame("Goodbye."), EndFrame()])
    assert seen == ["prosper.turn", "prosper.call_ended", "EndFrame"]


async def test_voice_turn_recorded_before_the_end_frame_reaches_the_gate_is_sent():
    """The worker stops reading its queue once it takes the EndFrame, while TTS still holds
    it: a turn recorded in that window must still reach the browser."""
    import asyncio

    from pipecat.processors.frame_processor import FrameProcessor

    holder = {}

    class SlowTTS(FrameProcessor):  # holds the EndFrame while the goodbye plays
        async def process_frame(self, frame, direction):
            await super().process_frame(frame, direction)
            if isinstance(frame, EndFrame):
                await holder["rec"].turn("agent", "Goodbye.")
                await asyncio.sleep(0.1)
            await self.push_frame(frame, direction)

    import bot

    original = bot.end_gate

    def capture(emitter, rec, end_kwargs):
        holder["rec"] = rec
        return original(emitter, rec, end_kwargs)

    bot.end_gate = capture
    try:
        seen, _ = await run_voice_end([EndFrame()], before_gate=[SlowTTS()])
    finally:
        bot.end_gate = original
    assert seen == ["prosper.turn", "prosper.call_ended", "EndFrame"]


async def test_voice_call_ending_before_client_ready_still_delivers_call_ended():
    seen, rec = await run_voice_end([EndFrame()], ready=False)
    assert rec.ended
    assert seen[0] == "prosper.call_started" and seen[-2:] == ["prosper.call_ended", "EndFrame"]


async def test_voice_llm_error_ends_the_call():
    """A failed LLM request is a non-fatal ErrorFrame (Pipecat does not stop the pipeline):
    the bot records it and ends the call."""
    from pipecat.frames.frames import ErrorFrame

    import bot
    from app.llm import create_llm

    queued = []

    class Worker:
        async def queue_frame(self, frame):
            queued.append(frame)

    out: list[dict] = []
    rec = recorder(out)
    await rec.start()
    errors: list[str] = []
    await bot.on_error_frame(
        Worker(), rec, errors, ErrorFrame(error="timeout", processor=create_llm("gpt-4o", api_key="t"))
    )
    assert errors == ["timeout"] and [type(f) for f in queued] == [EndFrame]
    assert out[-1]["type"] == "prosper.error" and out[-1]["code"] == "pipeline_error"


async def test_voice_tts_say_finish_marker_survives_interruptions():
    """Flows waits for the tts_say finish marker before it finishes setting a step; a caller
    talking over the line must not drop it (the transition would hang)."""
    from pipecat.frames.frames import TTSSpeakFrame, UninterruptibleFrame
    from pipecat_flows.actions import ActionFinishedFrame

    import bot
    from agent_builder import compile_agent
    from tests.helpers import minimal
    from tests.test_flows_integration import flow_manager

    fm = flow_manager(compile_agent(minimal()))
    queued = []

    class Worker:
        async def queue_frame(self, frame):
            queued.append(frame)

    await bot.tts_say_action(Worker())({"type": "tts_say", "text": "Hello."}, fm)
    assert isinstance(queued[0], TTSSpeakFrame) and queued[0].text == "Hello."
    assert isinstance(queued[1], ActionFinishedFrame) and isinstance(queued[1], UninterruptibleFrame)
    assert fm._action_manager._ongoing_actions_count == 1


async def test_voice_end_waits_for_the_goodbye_then_unsticks_the_tts(monkeypatch):
    """end_conversation (voice) queues the EndFrame only after the goodbye was spoken, resumes
    the TTS input (paused after a reply until the bot stops speaking), and cancels a call that
    still does not finish."""
    import asyncio

    from pipecat.frames.frames import BotStartedSpeakingFrame, BotStoppedSpeakingFrame, EndFrame, TTSSpeakFrame

    import bot

    monkeypatch.setattr(bot, "END_SPEECH_WAIT_S", 0.5)
    monkeypatch.setattr(bot, "END_HARD_STOP_S", 0.2)

    class Worker:
        def __init__(self):
            self.queued, self.cancelled = [], False

        async def queue_frame(self, frame):
            self.queued.append(frame)

        def has_finished(self):
            return False

        async def cancel(self):
            self.cancelled = True

    class Tts:
        resumed = 0

        async def resume_processing_frames(self):
            Tts.resumed += 1

    worker, speech = Worker(), bot.SpeechWatch()
    end = bot.end_call_action(worker, Tts(), speech)
    await end({"type": "end_conversation", "text": "Goodbye."}, None)
    assert [type(f) for f in worker.queued] == [TTSSpeakFrame]  # no EndFrame yet
    speech.on_frame(BotStoppedSpeakingFrame())  # an older reply ending does not count
    await asyncio.sleep(0.1)
    assert not any(isinstance(f, EndFrame) for f in worker.queued)
    speech.on_frame(BotStartedSpeakingFrame())
    speech.on_frame(BotStoppedSpeakingFrame())
    await asyncio.sleep(0.05)
    assert isinstance(worker.queued[-1], EndFrame) and Tts.resumed == 1
    await asyncio.sleep(0.3)
    assert worker.cancelled  # never finished: cancelled outright

    # Nothing is ever spoken (the TTS failed): the call still ends after the wait.
    worker2 = Worker()
    await bot.end_call_action(worker2, Tts(), bot.SpeechWatch())({"type": "end_conversation"}, None)
    await asyncio.sleep(0.6)
    assert isinstance(worker2.queued[-1], EndFrame)


async def test_reply_recovery_reruns_a_reply_cut_off_by_a_wordless_turn():
    """A caller turn with no words that cut off the agent's reply runs that reply again; a turn
    with words, or one after a reply that finished, does not."""
    from pipecat.frames.frames import LLMRunFrame

    import bot

    queued = []

    async def queue(frame):
        queued.append(frame)

    r = bot.ReplyRecovery(queue)
    assert await r.on_caller_turn_stopped("") is False  # nothing was cut off
    r.on_agent_reply_stopped(interrupted=True)
    assert await r.on_caller_turn_stopped("Hello?") is False and not queued  # words: normal inference
    r.on_agent_reply_stopped(interrupted=True)
    assert await r.on_caller_turn_stopped(None) is True and isinstance(queued[-1], LLMRunFrame)
    assert await r.on_caller_turn_stopped("") is False and len(queued) == 1  # once per cut-off
    r.on_agent_reply_stopped(interrupted=False)
    assert await r.on_caller_turn_stopped("  ") is False and len(queued) == 1


async def test_partial_transcript_does_not_start_a_user_turn_with_vad_only_start():
    """With start=[VAD] (as bot.py sets it) a partial transcript alone starts no user turn, so it
    cannot interrupt the agent; Pipecat's default would."""
    from pipecat.frames.frames import InterimTranscriptionFrame, VADUserStartedSpeakingFrame
    from pipecat.turns.types import ProcessFrameResult
    from pipecat.turns.user_start.transcription_user_turn_start_strategy import TranscriptionUserTurnStartStrategy
    from pipecat.turns.user_start.vad_user_turn_start_strategy import VADUserTurnStartStrategy

    interim = InterimTranscriptionFrame(text="uh", user_id="u", timestamp="t")
    started = []

    async def mark(*_a, **_k):
        started.append(True)

    vad = VADUserTurnStartStrategy()
    vad.trigger_user_turn_started = mark
    assert await vad.process_frame(interim) == ProcessFrameResult.CONTINUE and not started
    assert await vad.process_frame(VADUserStartedSpeakingFrame()) == ProcessFrameResult.STOP and started

    default = TranscriptionUserTurnStartStrategy()
    default.trigger_user_turn_started = mark
    started.clear()
    await default.process_frame(interim)
    assert started  # the default strategy would have started a turn from the partial
