#
# Voice pipeline — Prosper Product Engineer Challenge
#
# The runnable voice agent: WebRTC transport + ElevenLabs STT/TTS + OpenAI LLM,
# driven by a Pipecat Flows node graph compiled by AgentBuilder. It is generic:
# the agent is data.
#
#   POST /start {"body": {agent_id, version? | draft?, inputs?, record_id?}}
#     -> app.launch.prepare_call: load the version (latest if omitted), resolve the
#        inputs (record fields, then explicit inputs), compile with a CallRecorder
#     -> FlowManager runs it; the recorder writes the Call, Turn and Event rows and
#        sends every event to the browser as an RTVI server message
#        {"type": "prosper.<event>", ...}
#   No agent_id: runs example_flow.json, unrecorded (the starter behavior).
#   A version with errors or missing required inputs: one prosper.error message, no call.
#
# This file also mounts the HTTP API (/api/...) on Pipecat's runner app at import
# time; the runner's main() adds its own routes to the same app.
#
# Run:  python bot.py   (DEV=1 enables /api/dev/...), then open http://localhost:7860/client
#

import asyncio
import json
from dataclasses import dataclass

import pipecat.processors.frameworks.rtvi.models as RTVI
from loguru import logger
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    ControlFrame,
    EndFrame,
    Frame,
    LLMRunFrame,
    OutputTransportMessageUrgentFrame,
    TTSSpeakFrame,
    UninterruptibleFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.processors.frameworks.rtvi import RTVIServerMessageFrame
from pipecat.runner.run import app as runner_app
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.elevenlabs.stt import ElevenLabsRealtimeSTTService
from pipecat.services.elevenlabs.tts import ElevenLabsTTSService
from pipecat.transports.base_transport import BaseTransport, TransportParams

# create_transport loads this on the first call, and everything else in the app stands still for as long.
from pipecat.transports.smallwebrtc import transport as _webrtc  # noqa: F401
from pipecat.turns.user_start.vad_user_turn_start_strategy import VADUserTurnStartStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.workers.runner import WorkerRunner
from pipecat_flows import FlowManager
from pipecat_flows.actions import ActionFinishedFrame

from agent_builder import AgentConfig
from app import settings, tasks
from app.launch import LaunchError, PreparedCall, prepare_call
from app.llm import create_llm, is_call_ending_error
from app.recorder import error_message
from app.server import mount, mount_frontend
from app.turns import CallerTurnStop

# Load .env next to this file, so the bot runs the same from the repo root or backend/.
settings.load_env()

# API routes + DB init/seed on startup.
mount(runner_app)

# `make demo`: serve the built frontend at / when PROSPER_FRONTEND_DIST points at a dist/
# with an index.html. Added at startup, after the runner's routes, so it shadows none of them.
if dist := settings.frontend_dist():
    mount_frontend(runner_app, dist)

# If the client never sends RTVI client-ready, flush buffered events after this long.
CLIENT_READY_FALLBACK_S = 5.0

# How long the end gate waits for the goodbye to finish playing (and be recorded).
END_DRAIN_TIMEOUT_S = 20.0


transport_params = {
    "webrtc": lambda: TransportParams(audio_in_enabled=True, audio_out_enabled=True),
}


class RTVIEmitter:
    """Sends recorder messages as RTVI server messages.

    Messages are buffered until the client says it is ready (RTVI client-ready),
    so call_started and the first step_entered are not lost.
    """

    def __init__(self) -> None:
        self.worker: PipelineWorker | None = None
        self.ready = False
        self._buffer: list[dict] = []
        self._fallback: asyncio.Task | None = None
        self.on_flushed = None  # optional async callback after the first flush
        # When set, messages go through this async callable instead of worker.queue_frame.
        # A voice call sends them from its CallEndGate: the worker stops reading its queue
        # as soon as it takes an EndFrame, long before the goodbye has played and been recorded.
        self.direct = None

    def attach(self, worker: PipelineWorker) -> None:
        self.worker = worker

        @worker.rtvi.event_handler("on_client_ready")
        async def _on_client_ready(rtvi):
            await self.flush()

    def arm_fallback(self) -> None:
        async def _later():
            await asyncio.sleep(CLIENT_READY_FALLBACK_S)
            if not self.ready:
                logger.warning("No RTVI client-ready received; sending buffered events anyway")
                await self.flush()

        self._fallback = asyncio.create_task(_later())

    async def flush(self) -> None:
        if self.ready:
            return
        self.ready = True
        if self._fallback and not self._fallback.done() and self._fallback is not asyncio.current_task():
            self._fallback.cancel()
        buffered, self._buffer = self._buffer, []
        for message in buffered:
            await self._send(message)
        if self.on_flushed:
            await self.on_flushed()

    async def __call__(self, message: dict) -> None:
        if self.ready:
            await self._send(message)
        else:
            self._buffer.append(message)

    async def _send(self, message: dict) -> None:
        if self.direct is not None:
            await self.direct(message)
        elif self.worker is not None:
            await self.worker.queue_frame(RTVIServerMessageFrame(data=message))


@dataclass
class EndMarkerFrame(ControlFrame):
    """Pushed by CallEndGate ahead of the held EndFrame; reaching the pipeline's end means
    everything before it (the goodbye audio, the assistant turn) got through."""


class CallEndGate(FrameProcessor):
    """Sits right before transport.output. When the EndFrame of a finished call (end step ->
    end_conversation) gets here, it holds it, lets the goodbye play out and be recorded
    (EndMarkerFrame), ends the record, then lets the EndFrame through. Every recorder
    message of a voice call goes out from here (push_server_message), so the transport is
    still open for all of them, call_ended included."""

    def __init__(self, on_end):
        super().__init__(name="CallEndGate")
        self._on_end = on_end
        self._drained: asyncio.Event | None = None

    def marker_reached_end(self) -> None:
        if self._drained is not None:
            self._drained.set()

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, EndFrame) and direction == FrameDirection.DOWNSTREAM:
            logger.info("CallEndGate: EndFrame arrived; holding it until the goodbye has drained")
            try:
                self._drained = asyncio.Event()
                await self.push_frame(EndMarkerFrame())
                try:
                    await asyncio.wait_for(self._drained.wait(), timeout=END_DRAIN_TIMEOUT_S)
                    logger.info("CallEndGate: the goodbye drained")
                except TimeoutError:
                    logger.warning("The goodbye did not drain in time; ending the call record anyway")
                await asyncio.sleep(0.2)  # turn handlers run as tasks
                await self._on_end(self)
                logger.info("CallEndGate: call record ended; letting the EndFrame through")
            except Exception:  # the record must not block the pipeline from ending
                logger.exception("Ending the call record failed")
        await self.push_frame(frame, direction)

    async def push_server_message(self, message: dict) -> None:
        envelope = RTVI.ServerMessage(data=message).model_dump(exclude_none=True)
        await self.push_frame(OutputTransportMessageUrgentFrame(message=envelope))


class ScriptedSpeechFinishedFrame(ActionFinishedFrame, UninterruptibleFrame):
    """Flows' tts_say completion marker, kept through interruptions: Flows waits for it
    before it finishes setting the step, so a caller talking over the scripted line must
    not drop it (the transition would hang)."""


SPEECH_CHECK_S = 8.0  # a reply with no speech this long after it began counts as a speech failure
END_SPEECH_WAIT_S = 15.0  # how long the end of a call waits for the goodbye to be spoken
END_HARD_STOP_S = 30.0  # after the EndFrame, how long before the call is cancelled outright


class SpeechWatch:
    """The bot's speech, from Bot{Started,Stopped}SpeakingFrame reaching the pipeline's end."""

    def __init__(self) -> None:
        self._started = False
        self._done = asyncio.Event()
        self.last_started_at: float | None = None  # loop time the bot last started speaking

    def mark(self) -> None:
        """From now on, wait for a new stretch of speech to start and stop."""
        self._started = False
        self._done.clear()

    def on_frame(self, frame: Frame) -> None:
        if isinstance(frame, BotStartedSpeakingFrame):
            self._started = True
            self._done.clear()
            self.last_started_at = asyncio.get_running_loop().time()
        elif isinstance(frame, BotStoppedSpeakingFrame) and self._started:
            self._done.set()

    async def spoken(self) -> None:
        await self._done.wait()


def end_call_action(worker: PipelineWorker, tts: FrameProcessor, speech: SpeechWatch):
    """end_conversation for voice: end the call once the goodbye has been spoken.

    Flows' built-in queues the EndFrame at once, right behind the end step's reply. The
    ElevenLabs TTS then waits at most ~3 s for that reply's audio: slower audio is dropped,
    and since it pauses its input after a reply until the bot stops speaking, the EndFrame
    stays stuck behind a pause that never lifts (no audio played). The call never ends and
    its record stays unfinished. Here the EndFrame waits for the goodbye to be spoken (or
    END_SPEECH_WAIT_S), the TTS input is resumed in case nothing played, and a call that
    still has not finished END_HARD_STOP_S later is cancelled (its record then ends in the
    run's finally).
    """
    tasks: set[asyncio.Task] = set()

    async def finish() -> None:
        try:
            await asyncio.wait_for(speech.spoken(), timeout=END_SPEECH_WAIT_S)
        except TimeoutError:
            logger.warning("The goodbye was not heard within the wait; ending the call anyway")
        await tts.resume_processing_frames()
        await worker.queue_frame(EndFrame())
        await asyncio.sleep(END_HARD_STOP_S)
        if not worker.has_finished():
            logger.warning("The call did not finish after its EndFrame; cancelling it")
            await worker.cancel()

    async def end(action: dict, flow_manager: FlowManager) -> None:
        speech.mark()
        if action.get("text"):
            await worker.queue_frame(
                TTSSpeakFrame(text=action["text"], append_to_context=action.get("append_text_to_context", True))
            )
        task = asyncio.create_task(finish())
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    return end


class ReplyRecovery:
    """Re-runs an agent reply that a caller turn with no words cut off.

    A user turn that starts (and interrupts the agent) but ends without a transcript leaves
    nothing to answer: the agent's cancelled reply is gone and no inference runs, so the line
    goes silent until the caller speaks again (17 s of dead air in a test call).
    """

    def __init__(self, queue_frame) -> None:
        self._queue_frame = queue_frame
        self.cut_off = False  # the last agent reply was interrupted and nothing answered since

    def on_agent_reply_stopped(self, interrupted: bool) -> None:
        self.cut_off = bool(interrupted)

    async def on_caller_turn_stopped(self, content: str | None) -> bool:
        """True if the turn had no words and the agent's cut-off reply was run again."""
        if (content or "").strip():
            self.cut_off = False  # the caller said something: the normal inference answers it
            return False
        if not self.cut_off:
            return False
        self.cut_off = False
        logger.info("A caller turn with no words cut off the agent's reply; running the reply again")
        await self._queue_frame(LLMRunFrame())
        return True


def tts_say_action(worker: PipelineWorker):
    """The tts_say action for voice: Flows' built-in, with an uninterruptible finish marker."""

    async def say(action: dict, flow_manager: FlowManager) -> None:
        text = action.get("text")
        if not text:
            return
        manager = flow_manager._action_manager
        manager._increment_ongoing_actions_count()
        await worker.queue_frame(TTSSpeakFrame(text=text, append_to_context=action.get("append_text_to_context", True)))
        await worker.queue_frame(ScriptedSpeechFinishedFrame())

    return say


def end_gate(emitter: RTVIEmitter, recorder, end_kwargs) -> CallEndGate:
    """The CallEndGate of a voice call; the emitter sends through it from now on."""

    async def end_at_gate(_gate: CallEndGate) -> None:
        if recorder.ended:
            return
        if not emitter.ready:  # the call is over before the client said ready: send what we have
            await emitter.flush()
        await recorder.end(**end_kwargs())

    gate = CallEndGate(end_at_gate)
    emitter.direct = gate.push_server_message
    return gate


async def on_error_frame(worker: PipelineWorker, recorder, errors: list[str], frame) -> None:
    """An ErrorFrame reached the start of the pipeline (worker on_pipeline_error)."""
    if is_call_ending_error(frame):
        errors.append(str(frame.error))
        await recorder.error("pipeline_error", str(frame.error))
        if not frame.fatal:  # Pipecat cancels on fatal errors only; a failed LLM request ends the call too
            await worker.queue_frame(EndFrame())
    else:  # a recoverable service warning: recorded, the call goes on
        await recorder.error("service_warning", str(frame.error), fatal=False)


async def run_bot(
    transport: BaseTransport, runner_args: RunnerArguments, call: PreparedCall, emitter: RTVIEmitter
) -> None:
    config = call.config
    recorder = call.recorder
    logger.info(f"Starting '{config.name}' with {len(config.nodes)} nodes (model {config.model})")

    stt = ElevenLabsRealtimeSTTService(api_key=settings.elevenlabs_api_key())
    tts = ElevenLabsTTSService(
        api_key=settings.elevenlabs_api_key(),
        settings=ElevenLabsTTSService.Settings(voice=config.voice_id),
    )
    llm = create_llm(config.model, ask_first=call.compiled.ask_first, fast=settings.voice_fast())

    context = LLMContext()
    context_aggregator = LLMContextAggregatorPair(
        context,
        # A user turn starts from voice activity only. Pipecat's default also starts one from a
        # partial transcript, which cut off agent replies with no speech detected at all.
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(),
            user_turn_strategies=UserTurnStrategies(
                start=[VADUserTurnStartStrategy()],
                stop=[CallerTurnStop(turn_analyzer=LocalSmartTurnAnalyzerV3())],
            ),
        ),
    )

    errors: list[str] = []  # fatal or LLM ErrorFrames (they do not raise): any one makes the call an error
    end_reason = {"reason": "pipeline_ended"}

    def end_args() -> dict:
        if errors:
            return {"outcome": "error", "reason": errors[-1]}
        return dict(end_reason)

    gate = end_gate(emitter, recorder, lambda: {"flow_state": flow_manager.state, **end_args()})
    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            context_aggregator.user(),
            llm,
            tts,
            gate,
            transport.output(),
            context_aggregator.assistant(),
        ]
    )

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        idle_timeout_secs=runner_args.pipeline_idle_timeout_secs,
    )
    emitter.attach(worker)

    @worker.event_handler("on_pipeline_error")
    async def on_pipeline_error(_worker, frame):
        await on_error_frame(worker, recorder, errors, frame)

    flow_manager = FlowManager(
        llm=llm,
        context_aggregator=context_aggregator,
        worker=worker,
        transport=transport,
        global_functions=call.compiled.global_functions,
    )
    flow_manager.register_action("tts_say", tts_say_action(worker))
    speech = SpeechWatch()
    flow_manager.register_action("end_conversation", end_call_action(worker, tts, speech))
    # After FlowManager, which sets the worker's reached-downstream filter.
    worker.add_reached_downstream_filter((EndMarkerFrame, BotStartedSpeakingFrame, BotStoppedSpeakingFrame))

    @worker.event_handler("on_frame_reached_downstream")
    async def on_reached_end(_worker, frame):
        if isinstance(frame, EndMarkerFrame):
            gate.marker_reached_end()
        speech.on_frame(frame)

    # Transcript: what was added to the context for the caller, what the agent said.
    recovery = ReplyRecovery(worker.queue_frame)

    @context_aggregator.user().event_handler("on_user_turn_stopped")
    async def on_caller_turn_stopped(aggregator, strategy, message):
        await recovery.on_caller_turn_stopped(getattr(message, "content", None))

    @context_aggregator.user().event_handler("on_user_turn_message_added")
    async def on_user_turn(aggregator, message):
        await recorder.turn("caller", message.content)

    # ElevenLabs answers a refused request (a voice the plan cannot use, no quota) with an
    # empty "final" message and no audio, and Pipecat reports nothing: the reply shows as text
    # but is never heard. Each reply must start speech within SPEECH_CHECK_S, else the call
    # records one non-fatal speech_failed error (live in the call panel, kept in the trace).
    speech_failure_reported = False
    speech_checks: set[asyncio.Task] = set()

    async def check_spoken(began_at: float) -> None:
        nonlocal speech_failure_reported
        await asyncio.sleep(SPEECH_CHECK_S)
        if speech_failure_reported or recorder.ended:
            return
        if speech.last_started_at is None or speech.last_started_at < began_at:
            speech_failure_reported = True
            await recorder.error(
                "speech_failed",
                "The agent's reply was not spoken: the speech service returned no audio. "
                "Check the agent's voice (the free ElevenLabs plan refuses library voices) and the quota.",
                fatal=False,
            )

    reply_began_at = {"t": 0.0}

    @context_aggregator.assistant().event_handler("on_assistant_turn_started")
    async def on_assistant_reply(aggregator):
        recorder.agent_turn_started()
        reply_began_at["t"] = asyncio.get_running_loop().time()

    @context_aggregator.assistant().event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn(aggregator, message):
        recovery.on_agent_reply_stopped(getattr(message, "interrupted", False))
        await recorder.turn("agent", message.content)
        if (message.content or "").strip():  # a reply with words must be heard
            task = asyncio.create_task(check_spoken(reply_began_at["t"]))
            speech_checks.add(task)
            task.add_done_callback(speech_checks.discard)

    # Frames pushed before the pipeline has started are dropped ("before StartFrame"), which
    # lost the greeting and the first live events when the services connected slowly. The
    # call starts once the client is connected AND the pipeline is up.
    pipeline_started = asyncio.Event()

    @worker.event_handler("on_pipeline_started")
    async def on_pipeline_started(_worker, *_args):
        pipeline_started.set()

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        try:
            await asyncio.wait_for(pipeline_started.wait(), timeout=30)
        except TimeoutError:
            logger.warning("The pipeline did not start within 30 s; starting the call anyway")
        logger.info("Client connected and pipeline started — starting the call at the initial step")
        emitter.arm_fallback()
        await recorder.start()
        await call.compiled.initialize(flow_manager)

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        # Only stop the pipeline here. The record ends in the finally below, once the run is
        # over, so a reply cut off by the cancel is recorded before call_ended, never after.
        end_reason["reason"] = "client_disconnected"
        await worker.cancel()

    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)
    try:
        await runner.run()
    except Exception as e:
        logger.exception("Pipeline failed")
        await recorder.end("error", flow_state=flow_manager.state, reason=str(e))
        raise
    finally:
        # Normally already ended at the CallEndGate (end step); otherwise (disconnect, idle
        # timeout, ...) once here, after the pipeline has stopped.
        await recorder.end(flow_state=flow_manager.state, **end_args())


async def run_error_session(
    transport: BaseTransport, runner_args: RunnerArguments, emitter: RTVIEmitter, message: dict
) -> None:
    """A refused start: deliver one prosper.error message, then end the session."""
    worker = PipelineWorker(
        Pipeline([transport.input(), transport.output()]),
        idle_timeout_secs=runner_args.pipeline_idle_timeout_secs,
    )
    emitter.attach(worker)

    async def end_after_flush():
        await asyncio.sleep(0.5)  # let the data channel deliver the message
        await worker.queue_frame(EndFrame())

    emitter.on_flushed = end_after_flush
    await emitter(message)

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        emitter.arm_fallback()

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        await worker.cancel()

    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)
    await runner.run()


async def bot(runner_args: RunnerArguments):
    """Entry point invoked by the Pipecat dev runner (and Pipecat Cloud)."""
    transport = await create_transport(runner_args, transport_params)
    emitter = RTVIEmitter()
    body = runner_args.body if isinstance(runner_args.body, dict) else {}
    try:
        call = prepare_call(
            body,
            emitter=emitter,
            source="test",
            meta={"mode": "voice"},
            fallback_config=AgentConfig.from_dict(json.loads(settings.EXAMPLE_FLOW.read_text())),
        )
    except LaunchError as e:
        logger.warning(f"Refusing to start the call: [{e.code}] {e.message}")
        await run_error_session(transport, runner_args, emitter, error_message(e.code, e.message, **e.details))
        return
    with tasks.holding(call.recorder.agent_id, "voice", call.recorder):
        await run_bot(transport, runner_args, call, emitter)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
