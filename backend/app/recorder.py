#
# CallRecorder: the one place a call's record is written, shared by the voice bot
# and the text harness.
#
#   recorder = CallRecorder(agent_id=..., version_number=..., source="test",
#                           inputs=..., model=..., end_steps={...}, emitter=emit)
#   compiled = AgentBuilder(cfg, inputs=..., hooks=recorder).compile()  # may raise: no call row yet
#   await recorder.start()                       # Call row + prosper.call_started
#   await compiled.initialize(flow_manager)      # prosper.step_entered
#   await recorder.turn("caller", "hi")          # Turn row + prosper.turn
#   ...
#   await recorder.end(flow_state=flow_manager.state)   # prosper.call_ended (idempotent)
#
# It is a BuilderHooks, so the compiled flow reports steps, transitions and tool calls
# straight into it. Every message goes to the DB as an Event row (turns also as Turn
# rows) and then to the async emitter as {"type": "prosper.<event>", ...}; the voice
# bot's emitter sends RTVI server messages, the harness can log or collect them.
#

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable, Iterable
from typing import Any, Optional

from loguru import logger
from sqlalchemy.exc import IntegrityError

from agent_builder.builder import BuilderHooks

from . import store, trace
from .db import session_scope, utcnow

Emitter = Callable[[dict], Awaitable[None]]


async def _noop_emitter(_message: dict) -> None:
    return None


def end_steps_of(config: Any) -> set[str]:
    """Names of the end steps of an AgentConfig."""
    return {n.name for n in config.nodes if n.end}


class CallRecorder(BuilderHooks):
    """Records one call (Call, Turn and Event rows) and forwards every event to an emitter."""

    def __init__(
        self,
        *,
        agent_id: Optional[str],
        version_number: Optional[int],
        source: str = "test",
        inputs: Optional[dict] = None,
        model: Optional[str] = None,
        scenario_id: Optional[str] = None,
        meta: Optional[dict] = None,
        end_steps: Optional[Iterable[str]] = None,
        emitter: Optional[Emitter] = None,
        persist: bool = True,
    ):
        self.agent_id = agent_id
        self.version_number = version_number
        self.source = source
        self.inputs = dict(inputs or {})
        self.model = model
        self.scenario_id = scenario_id
        self.meta = dict(meta or {})
        self.end_steps = set(end_steps or ())
        self.emitter: Emitter = emitter or _noop_emitter
        self.persist = persist

        self.call_id: Optional[str] = None
        self.current_step: Optional[str] = None
        self.path: list[str] = []  # steps entered, in order
        self.collected: dict[str, Any] = {}
        self.side_effects: list[dict] = []  # what tools changed, also Call.meta["side_effects"]
        self.outcome: Optional[str] = None
        self.started = False
        self.ended = False
        self._event_seq = 0
        self._turn_seq = 0
        self._t0: Optional[float] = None
        # The step the agent was on when its current reply started (a transition in the
        # same response must not move the reply to the next step).
        self._speaking_step: Optional[str] = None
        # The Call row was deleted mid-call (its agent was deleted): stop writing, keep emitting.
        self._row_gone = False

    # ---- lifecycle --------------------------------------------------------------------
    async def start(self) -> Optional[str]:
        """Create the Call row and emit call_started. Returns the call id (None if not persisted)."""
        if self.started:
            return self.call_id
        self.started = True
        self._t0 = time.monotonic()
        if self.persist:
            with session_scope() as s:
                call = store.create_call(
                    s,
                    agent_id=self.agent_id,
                    version_number=self.version_number,
                    source=self.source,
                    inputs=self.inputs,
                    model=self.model,
                    persona=self.scenario_id,
                    meta=self.meta,
                )
                self.call_id = call.id
        await self.event(
            "call_started",
            {
                "agent_id": self.agent_id,
                "version": self.version_number,
                "source": self.source,
                "model": self.model,
                "inputs": self.inputs,
            },
        )
        return self.call_id

    def _write(self, fn: Callable[[Any], Any]) -> Any:
        """Run one DB write for this call; a deleted call row turns persistence off (warning)."""
        if not (self.persist and self.call_id) or self._row_gone:
            return None
        try:
            with session_scope() as s:
                return fn(s)
        except (IntegrityError, store.NotFound) as e:
            self._row_gone = True
            logger.warning(f"call {self.call_id} no longer exists (agent deleted?); not recording further: {e}")
            return None

    @property
    def reached_end(self) -> bool:
        return any(step in self.end_steps for step in self.path)

    async def end(
        self,
        outcome: Optional[str] = None,
        *,
        flow_state: Optional[dict] = None,
        reason: Optional[str] = None,
    ) -> None:
        """Finish the call once. Outcome defaults to completed (an end step was reached) or hung_up."""
        if self.ended or not self.started:
            return
        self.ended = True
        if outcome is None:
            outcome = "completed" if self.reached_end else "hung_up"
        self.outcome = outcome
        collected = {**self.collected, **(dict(flow_state) if flow_state else {})}
        self.collected = collected
        duration = round(time.monotonic() - self._t0, 3) if self._t0 is not None else None
        end_step = self.current_step
        if self.persist and self.call_id:
            meta = {"path": list(self.path), "side_effects": _jsonable(self.side_effects)}
            if flow_state is not None:
                meta["flow_state"] = _jsonable(flow_state)
            if reason:
                meta["end_reason"] = reason
            finished = self._write(
                lambda s: (
                    store.finish_call(
                        s,
                        self.call_id,
                        outcome=outcome,
                        end_step=end_step,
                        collected=_jsonable(collected),
                        meta=meta,
                    ).duration_s
                )
            )
            if finished is not None:
                duration = finished
        data = {
            "outcome": outcome,
            "end_step": end_step,
            "duration_s": duration,
            "collected": _jsonable(collected),
            "path": list(self.path),
        }
        if reason:
            data["reason"] = reason
        await self.event("call_ended", data)

    # ---- generic event ----------------------------------------------------------------
    async def event(self, type_: str, data: Optional[dict] = None, *, step: Optional[str] = None) -> Optional[dict]:
        """Write an Event row and emit {"type": "prosper.<type_>", ...}. Returns the message.

        Once the call has ended (call_ended sent), nothing else is written or emitted: None.
        """
        if self.ended and type_ != "call_ended":
            logger.debug(f"call {self.call_id} already ended; dropping {type_}")
            return None
        self._event_seq += 1
        step = step if step is not None else self.current_step
        payload = _jsonable(dict(data or {}))
        at = utcnow()
        self._write(
            lambda s: store.add_event(s, self.call_id, seq=self._event_seq, type=type_, step=step, data=payload)
        )
        message = trace.message(type_, payload, call_id=self.call_id, seq=self._event_seq, at=at, step=step)
        try:
            await self.emitter(message)
        except Exception as e:  # a broken channel must not break the call record
            logger.warning(f"emitter failed for {message['type']}: {e}")
        return message

    async def error(self, code: str, message: str, **details: Any) -> Optional[dict]:
        return await self.event("error", {"code": code, "message": message, **details})

    def agent_turn_started(self) -> None:
        """The agent started a reply: its text belongs to the step it is on now."""
        self._speaking_step = self.current_step

    async def turn(self, role: str, text: str, *, step: Optional[str] = None) -> Optional[dict]:
        """A transcript line: role is "agent" or "caller". Empty text, or a call already ended, is ignored.

        `step` pins the line to a step (scripted speech); by default an agent line goes to the
        step its reply started on, a caller line to the current step.
        """
        if step is not None:
            pass
        elif role == "agent":
            step = self.current_step
            if self._speaking_step is not None:
                step = self._speaking_step
            self._speaking_step = None
        else:
            step = self.current_step
        text = (text or "").strip()
        if not text or self.ended:
            return None
        self._turn_seq += 1
        self._write(lambda s: store.add_turn(s, self.call_id, seq=self._turn_seq, role=role, text=text, step=step))
        return await self.event("turn", {"turn_seq": self._turn_seq, "role": role, "text": text}, step=step)

    # ---- BuilderHooks -----------------------------------------------------------------
    async def on_step(self, step: str) -> None:
        if self.ended:
            return
        self.current_step = step
        self.path.append(step)
        await self.event("step_entered", {"end": step in self.end_steps}, step=step)

    async def on_transition(
        self,
        *,
        from_step: Optional[str],
        to_step: str,
        function: str,
        fields: dict,
        is_global: bool,
        transition_id: Optional[str] = None,
    ) -> None:
        if self.ended:
            return
        self.collected.update(fields or {})
        await self.event(
            "transition",
            {
                "from": from_step,
                "to": to_step,
                "function": function,
                "transition_id": transition_id,
                "fields": fields,
                "global": is_global,
            },
            step=from_step,
        )

    async def on_transition_refused(
        self,
        *,
        step: Optional[str],
        function: str,
        transition_id: Optional[str],
        code: str,
        missing: list[str],
    ) -> None:
        await self.event(
            "transition_refused",
            {"function": function, "transition_id": transition_id, "code": code, "missing": list(missing)},
            step=step,
        )

    async def on_tool_call(self, *, step: str, tool: str, args: dict) -> None:
        await self.event("tool_call", {"tool": tool, "args": args}, step=step)

    async def on_tool_result(self, *, step: str, tool: str, result: dict) -> None:
        await self.event("tool_result", {"tool": tool, "result": result}, step=step)

    async def on_side_effect(self, *, step: str, tool: str, effect: dict) -> None:
        if self.ended:
            return
        record = {"tool": tool, **effect}
        self.side_effects.append({"step": step, **record})
        await self.event("side_effect", record, step=step)


def error_message(code: str, message: str, **details: Any) -> dict:
    """A prosper.error message for a call that never started (no call row, no seq)."""
    payload = {"code": code, "message": message, **_jsonable(details)}
    return trace.message("error", payload, call_id=None, seq=None, at=utcnow(), step=None)


def _jsonable(value: Any) -> Any:
    """Best-effort conversion to JSON-safe data (flow state may hold arbitrary objects)."""
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "model_dump"):
        return _jsonable(value.model_dump())
    return str(value)
