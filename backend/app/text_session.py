#
# Text-mode calls: the real thing minus audio.
#
#   TextCallSession: the call engine, one per call
#     body -> prepare_call(source=...)  (same launch path as the voice bot)
#          -> Pipeline[user aggregator, probe, OpenAI LLM, probe, assistant aggregator, scripted sink]
#             in a PipelineWorker with no transport, driven by the real Flows FlowManager
#             with the compiled agent (global functions, step tools, mock dataset)
#          -> CallRecorder writes the Call/Turn/Event rows
#
#     s = TextCallSession(body, source="test", meta={"mode": "text"})
#     s.prepare()                      # LaunchError for a refused start, nothing written
#     out = await s.start()            # agent's opening; out = {call_id, agent_turns, events, ended, outcome}
#     out = await s.say("hi")          # what happened since the last call
#     out = await s.end()              # final (idempotent)
#
#   Two drivers: harness/runner.py (an LLM caller playing a scenario) and app/text_calls.py
#   (the API, a person typing).
#
# A caller turn is injected as LLMMessagesAppendFrame(user message, run_llm=True), the
# same thing the user aggregator does with a finished transcription. The agent's text
# comes from the assistant aggregator's on_assistant_turn_stopped (as in bot.py).
#
# Scripted speech (tts_say, end_conversation text) has no TTS here. The action queues a
# ScriptedSpeechFrame through the pipeline, and the line is recorded (and added to the
# context) when that frame reaches the end, as voice speaks it: a post action's goodbye
# comes after the reply to the LLMRunFrame Flows queued before running the post actions.
#
# "The agent's turn is over" = no inference in flight (every LLMContextFrame that went
# into the LLM has its LLMFullResponseEndFrame), no function call in progress, no
# Flows transition pending, and nothing happened for `grace_s`. The grace covers the
# hops between a function result and the next inference (tool result -> re-inference,
# transition -> new node -> LLMRunFrame). Latency numbers exclude the grace.
#
# The call ends when the agent enters an end step (Flows' end_conversation post action
# sends EndFrame and the worker finishes), the caller hangs up, max_turns caller turns
# were sent, or the overall timeout hits.
#

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Optional

from pipecat.frames.frames import (
    DataFrame,
    EndFrame,
    ErrorFrame,
    Frame,
    FunctionCallCancelFrame,
    FunctionCallInProgressFrame,
    FunctionCallResultFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMMessagesAppendFrame,
    LLMTextFrame,
    MetricsFrame,
)
from pipecat.metrics.metrics import LLMUsageMetricsData
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.workers.runner import WorkerRunner
from pipecat_flows import FlowManager

from agent_builder.schema import AgentConfig

from .costs import EMPTY_USAGE
from .launch import prepare_call
from .llm import create_llm, is_call_ending_error

DEFAULT_GRACE_S = 1.0
DEFAULT_SETTLE_TIMEOUT_S = 90.0


# ---- turn tracking --------------------------------------------------------------------


class _Tracker:
    def __init__(self) -> None:
        self.pending_inferences = 0
        self.function_calls: set[str] = set()
        self.last_activity = time.monotonic()
        self.errors: list[str] = []  # errors that end the call (fatal, or from the LLM)
        self.warnings: list[str] = []  # recoverable ErrorFrames from other processors
        self.scripted_pending = 0  # ScriptedSpeechFrames queued, not yet at the end
        self.usage = dict(EMPTY_USAGE)
        self.inferences = 0
        # Current agent turn.
        self.turn_started = time.monotonic()
        self.first_text_at: Optional[float] = None
        self.last_end_at: Optional[float] = None
        self.turn_inferences = 0

    def touch(self) -> None:
        self.last_activity = time.monotonic()

    def begin_turn(self) -> None:
        self.turn_started = time.monotonic()
        self.first_text_at = None
        self.last_end_at = None
        self.turn_inferences = 0
        self.touch()

    def turn_metrics(self) -> dict:
        def rel(t: Optional[float]) -> Optional[float]:
            return None if t is None else round(t - self.turn_started, 3)

        return {
            "ttft_s": rel(self.first_text_at),
            "reply_s": rel(self.last_end_at),
            "inferences": self.turn_inferences,
        }


class _Probe(FrameProcessor):
    """Watches frames around the LLM. `pre` sits before it, `post` right after it."""

    def __init__(self, tracker: _Tracker, position: str):
        super().__init__(name=f"HarnessProbe[{position}]")
        self._t = tracker
        self._position = position

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        t = self._t
        if isinstance(frame, LLMContextFrame):
            # Into the LLM: downstream from the user aggregator, upstream from the assistant one.
            if (self._position == "pre" and direction == FrameDirection.DOWNSTREAM) or (
                self._position == "post" and direction == FrameDirection.UPSTREAM
            ):
                t.pending_inferences += 1
                t.touch()
        elif self._position == "post" and direction == FrameDirection.DOWNSTREAM:
            if isinstance(frame, LLMFullResponseStartFrame):
                t.inferences += 1
                t.turn_inferences += 1
                t.touch()
            elif isinstance(frame, LLMFullResponseEndFrame):
                t.pending_inferences = max(0, t.pending_inferences - 1)
                t.last_end_at = time.monotonic()
                t.touch()
            elif isinstance(frame, LLMTextFrame):
                if frame.text and frame.text.strip() and t.first_text_at is None:
                    t.first_text_at = time.monotonic()
                t.touch()
            elif isinstance(frame, FunctionCallInProgressFrame):
                t.function_calls.add(frame.tool_call_id)
                t.touch()
            elif isinstance(frame, (FunctionCallResultFrame, FunctionCallCancelFrame)):
                t.function_calls.discard(frame.tool_call_id)
                t.touch()
            elif isinstance(frame, MetricsFrame):
                for d in frame.data:
                    if isinstance(d, LLMUsageMetricsData):
                        t.usage["prompt_tokens"] += d.value.prompt_tokens or 0
                        t.usage["cached_tokens"] += d.value.cache_read_input_tokens or 0
                        t.usage["written_tokens"] += d.value.cache_creation_input_tokens or 0
                        t.usage["completion_tokens"] += d.value.completion_tokens or 0
                        t.usage["total_tokens"] += d.value.total_tokens or 0
        if isinstance(frame, ErrorFrame):
            (t.errors if is_call_ending_error(frame) else t.warnings).append(str(frame.error))
            t.touch()
        await self.push_frame(frame, direction)


@dataclass
class ScriptedSpeechFrame(DataFrame):
    """A scripted line (tts_say, end_conversation text), recorded when it reaches the end."""

    text: str = ""
    step: Optional[str] = None
    append_to_context: bool = True
    # A tts_say: Flows waits for it (as for its own built-in) until the line reached the end.
    finishes_action: bool = False


class _ScriptedSpeechSink(FrameProcessor):
    """Last in the text pipeline: hands each ScriptedSpeechFrame to the session."""

    def __init__(self, on_scripted):
        super().__init__(name="ScriptedSpeechSink")
        self._on_scripted = on_scripted

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, ScriptedSpeechFrame) and direction == FrameDirection.DOWNSTREAM:
            await self._on_scripted(frame)
            return
        await self.push_frame(frame, direction)


# ---- the call engine -------------------------------------------------------------------


class TextCallSession:
    """One text-mode call. The caller's lines come from whoever drives it."""

    def __init__(
        self,
        body: dict,
        *,
        config: Optional[AgentConfig] = None,
        source: str = "test",
        scenario_id: Optional[str] = None,
        model: Optional[str] = None,
        meta: Optional[dict] = None,
        dataset: Optional[dict] = None,
        grace_s: float = DEFAULT_GRACE_S,
        settle_timeout_s: float = DEFAULT_SETTLE_TIMEOUT_S,
    ):
        self.body = body
        self.config = config  # an agent that is not a saved version (app/launch.py)
        self.source = source
        self.scenario_id = scenario_id
        self.model_override = model
        self.meta = {"mode": "text", **(meta or {})}
        self.dataset = dataset  # the mock records, when they are not today's
        self.grace_s = grace_s
        self.settle_timeout_s = settle_timeout_s

        self.events: list[dict] = []  # every message, as the voice UI gets them over RTVI
        self._cursor = 0
        self.tracker = _Tracker()
        self.prepared = None
        self.recorder = None
        self.model: Optional[str] = None
        self.flow_manager: Optional[FlowManager] = None
        self.worker: Optional[PipelineWorker] = None
        self._run_task: Optional[asyncio.Task] = None
        self.done = False  # the call is over (end step, pipeline ended, error); end() not yet called
        self.done_outcome: Optional[str] = None
        self.done_reason: Optional[str] = None
        self.closed = False
        self.last_used = time.monotonic()

    async def _collect(self, message: dict) -> None:
        self.events.append(message)

    # ---- lifecycle ------------------------------------------------------------------------

    def prepare(self) -> None:
        """Resolve and compile. Raises LaunchError (refused start); nothing is written then."""
        if self.prepared is not None:
            return
        self.prepared = prepare_call(
            self.body,
            config=self.config,
            emitter=self._collect,
            source=self.source,
            scenario_id=self.scenario_id,
            meta=self.meta,
            dataset=self.dataset,
        )
        self.recorder = self.prepared.recorder
        self.model = self.model_override or self.prepared.config.model
        self.recorder.model = self.model

    @property
    def call_id(self) -> Optional[str]:
        return self.recorder.call_id if self.recorder else None

    async def start(self) -> dict:
        """Start the pipeline, create the call, let the agent open. Returns since()."""
        self.prepare()
        llm = create_llm(self.model, ask_first=self.prepared.compiled.ask_first)
        aggregators = LLMContextAggregatorPair(LLMContext())
        self._aggregators = aggregators
        pipeline = Pipeline(
            [
                aggregators.user(),
                _Probe(self.tracker, "pre"),
                llm,
                _Probe(self.tracker, "post"),
                aggregators.assistant(),
                _ScriptedSpeechSink(self._on_scripted),
            ]
        )
        self.worker = PipelineWorker(
            pipeline,
            params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
            enable_rtvi=False,
            idle_timeout_secs=None,
        )
        self.flow_manager = FlowManager(
            llm=llm,
            context_aggregator=aggregators,
            worker=self.worker,
            global_functions=self.prepared.compiled.global_functions,
        )
        started = asyncio.Event()

        @self.worker.event_handler("on_pipeline_started")
        async def _on_started(_worker, _frame):
            started.set()

        @aggregators.assistant().event_handler("on_assistant_turn_started")
        async def _on_agent_reply(_aggregator):
            self.recorder.agent_turn_started()

        @aggregators.assistant().event_handler("on_assistant_turn_stopped")
        async def _on_agent_text(_aggregator, message):
            await self.recorder.turn("agent", message.content)

        # No TTS here: scripted speech (tts_say, end_conversation text) becomes an agent
        # turn and an assistant message, as the voice agent would say it.
        self.flow_manager.register_action("tts_say", self._say_action)
        self.flow_manager.register_action("end_conversation", self._end_action)

        runner = WorkerRunner(handle_sigint=False)
        await runner.add_workers(self.worker)
        self._run_task = asyncio.create_task(runner.run(), name=f"text-call-{self.scenario_id or 'typed'}")
        await asyncio.wait_for(started.wait(), timeout=15)
        await self.recorder.start()
        self.tracker.begin_turn()
        await self.prepared.compiled.initialize(self.flow_manager)
        await self._settle()
        return self.since()

    async def say(self, text: str) -> dict:
        """One caller line: record it, hand it to the agent, wait for the agent's turn to end."""
        self.last_used = time.monotonic()
        if self.done or self.closed:
            return self.since()
        msg = await self.recorder.turn("caller", text)
        if msg is None:  # empty line: nothing to say
            return self.since()
        self.tracker.begin_turn()
        await self.worker.queue_frame(
            LLMMessagesAppendFrame(messages=[{"role": "user", "content": msg["text"]}], run_llm=True)
        )
        await self._settle()
        self.last_used = time.monotonic()
        return self.since()

    async def end(self, outcome: Optional[str] = None, reason: Optional[str] = None) -> dict:
        """Stop the pipeline and finish the call record (once). Returns since()."""
        if self.closed or self.recorder is None:
            return self.since()
        self.closed = True
        self._mark_done(outcome, reason)
        outcome = outcome if outcome is not None else self.done_outcome
        reason = reason or self.done_reason
        task = self._run_task
        if task is not None:
            if self.recorder.reached_end and not task.done():
                # end_conversation queued an EndFrame; give the pipeline a moment to drain.
                try:
                    await asyncio.wait_for(asyncio.shield(task), timeout=10)
                except (TimeoutError, Exception):
                    pass
            if not task.done():
                await self.worker.cancel(reason="text call finished")
                try:
                    await asyncio.wait_for(task, timeout=10)
                except (TimeoutError, Exception):
                    task.cancel()
        state = dict(self.flow_manager.state) if self.flow_manager else None
        await self.recorder.end(outcome, flow_state=state, reason=reason)
        return self.since()

    async def _speak(self, action: dict, *, finishes_action: bool = False) -> bool:
        text = (action.get("text") or "").strip()
        if not text:
            return False
        self.tracker.scripted_pending += 1
        await self.worker.queue_frame(
            ScriptedSpeechFrame(
                text=text,
                step=self.recorder.current_step,
                append_to_context=action.get("append_text_to_context", True),
                finishes_action=finishes_action,
            )
        )
        return True

    async def _on_scripted(self, frame: ScriptedSpeechFrame) -> None:
        """A scripted line reached the end of the pipeline: everything before it was said."""
        try:
            assistant = self._aggregators.assistant()
            # The agent reply before it is recorded by an event-handler task: let it land first.
            pending = [
                t for name, t in list(getattr(assistant, "_event_tasks", ())) if name == "on_assistant_turn_stopped"
            ]
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            await self.recorder.turn("agent", frame.text, step=frame.step)
            if frame.append_to_context:
                assistant.context.add_message({"role": "assistant", "content": frame.text})
        finally:
            self.tracker.scripted_pending = max(0, self.tracker.scripted_pending - 1)
            if frame.finishes_action:
                self.flow_manager._action_manager._decrement_ongoing_actions_count()
            self.tracker.touch()

    async def _say_action(self, action: dict, flow_manager) -> None:
        # Flows waits after a tts_say until its ongoing-actions count drops to zero; its
        # built-in counts the line until it has been played. Same here: until the line is in
        # the transcript and the context, so the step's opening request sees it.
        manager = flow_manager._action_manager
        manager._increment_ongoing_actions_count()
        if not await self._speak(action, finishes_action=True):
            manager._decrement_ongoing_actions_count()

    async def _end_action(self, action: dict, _flow_manager) -> None:
        await self._speak(action)
        await self.worker.queue_frame(EndFrame())

    # ---- reading ----------------------------------------------------------------------------

    def since(self) -> dict:
        """What happened since the last since(): {call_id, agent_turns, events, ended, outcome}."""
        new, self._cursor = self.events[self._cursor :], len(self.events)
        return {
            "call_id": self.call_id,
            "agent_turns": [
                {"turn_seq": e["turn_seq"], "text": e["text"], "step": e.get("step")}
                for e in new
                if e.get("type") == "prosper.turn" and e.get("role") == "agent"
            ],
            "events": new,
            "ended": self.done or self.closed,
            "outcome": self.recorder.outcome if self.recorder else None,
        }

    def transcript(self) -> list[dict]:
        return [{"role": e["role"], "text": e["text"]} for e in self.events if e.get("type") == "prosper.turn"]

    # ---- internals ----------------------------------------------------------------------------

    def _mark_done(self, outcome: Optional[str], reason: Optional[str]) -> None:
        if not self.done:
            self.done, self.done_outcome, self.done_reason = True, outcome, reason

    async def _wait_settled(self) -> None:
        deadline = time.monotonic() + self.settle_timeout_s
        t = self.tracker
        while True:
            if self._run_task.done():
                return
            busy = (
                t.pending_inferences > 0
                or t.scripted_pending > 0
                or bool(t.function_calls)
                or self._aggregators.assistant().has_function_calls_in_progress
                or getattr(self.flow_manager, "_pending_transition", None) is not None
            )
            if not busy and time.monotonic() - t.last_activity >= self.grace_s:
                return
            if time.monotonic() > deadline:
                raise TimeoutError("the agent did not finish its turn in time")
            await asyncio.sleep(0.05)

    async def _settle(self) -> None:
        """Wait for the agent's turn to end, then note whether the call is over."""
        try:
            await self._wait_settled()
        except TimeoutError as e:
            await self.recorder.error("timeout", str(e))
            self._mark_done("error", f"timeout: {e}")
            return
        if self.tracker.errors:
            await self.recorder.error("llm_error", self.tracker.errors[-1])
            self._mark_done("error", "llm_error: " + self.tracker.errors[-1])
        elif self.recorder.reached_end or self._run_task.done():
            self._mark_done(None, "end_step_reached" if self.recorder.reached_end else "pipeline_ended")
