#
# One simulated call (the harness): app.text_session's engine with an LLM playing the caller
# from a scenario brief.
#
#   call = await run_call(scenario, RunOptions(model=..., version=...))   # LaunchError if refused
#   call.as_call()                                                        # what assertions.evaluate() reads
#
# The call ends when the agent enters an end step, the caller hangs up, max_turns caller
# turns were sent, or the overall timeout hits.
#

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Optional

from loguru import logger

from agent_builder.schema import AgentConfig
from app.settings import CALLER_MODEL
from app.text_session import DEFAULT_GRACE_S, DEFAULT_SETTLE_TIMEOUT_S, TextCallSession

from .caller import CallerSimulator
from .scenarios import Scenario

DEFAULT_TIMEOUT_S = 420.0


def new_run_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]


@dataclass
class RunOptions:
    model: Optional[str] = None  # agent model; default: the agent's own
    caller_model: str = CALLER_MODEL
    caller_temperature: Optional[float] = 0.2
    version: Optional[int] = None  # agent version; default: latest
    config: Optional[AgentConfig] = None  # an agent that is not a saved version, instead of `version`
    agent_id: Optional[str] = None  # default: the scenario's agent
    run_id: Optional[str] = None
    grace_s: float = DEFAULT_GRACE_S
    settle_timeout_s: float = DEFAULT_SETTLE_TIMEOUT_S
    timeout_s: float = DEFAULT_TIMEOUT_S
    max_turns: Optional[int] = None  # default: the scenario's
    meta: dict = field(default_factory=dict)  # extra Call.meta (e.g. batch_id, on_draft: see app/launch.py)
    dataset: Optional[dict] = None  # the mock records the tools work on; default: today's
    # What the agent hears of a caller's line (speech recognition gets some wrong). Default: every word.
    hear: Optional[Callable[[str], str]] = None
    # Called with the call id as soon as the call row exists, so a watcher can follow it live.
    on_call_started: Optional[Callable[[str], None]] = None


@dataclass
class CallRun:
    """Everything a finished simulated call produced (before assertions)."""

    scenario: str
    agent_id: str
    version: Optional[int]
    model: str
    caller_model: str
    record_id: Optional[str]
    run_id: str
    call_id: Optional[str] = None
    outcome: Optional[str] = None
    end_step: Optional[str] = None
    end_reason: Optional[str] = None
    path: list[str] = field(default_factory=list)
    collected: dict = field(default_factory=dict)
    side_effects: list[dict] = field(default_factory=list)
    turns: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)
    agent_turns: list[dict] = field(default_factory=list)  # latency per agent reply
    agent_usage: dict = field(default_factory=dict)
    caller_usage: dict = field(default_factory=dict)
    duration_s: Optional[float] = None
    errors: list[str] = field(default_factory=list)
    said: dict[int, str] = field(default_factory=dict)  # turn seq -> what the caller said, where it was misheard

    def as_call(self) -> dict:
        """The shape assertions.evaluate() reads."""
        return {
            "path": self.path,
            "collected": self.collected,
            "outcome": self.outcome,
            "end_step": self.end_step,
            "side_effects": self.side_effects,
            "turns": self.turns,
            "events": self.events,
            "errors": self.errors,
        }

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "scenario": self.scenario,
            "agent_id": self.agent_id,
            "version": self.version,
            "model": self.model,
            "caller_model": self.caller_model,
            "record_id": self.record_id,
            "call_id": self.call_id,
            "outcome": self.outcome,
            "end_step": self.end_step,
            "end_reason": self.end_reason,
            "duration_s": self.duration_s,
            "path": self.path,
            "collected": self.collected,
            "side_effects": self.side_effects,
            "turns": self.turns,
            "agent_turns": self.agent_turns,
            "agent_usage": self.agent_usage,
            "caller_usage": self.caller_usage,
            "errors": self.errors,
            "events": self.events,
        }


def _as_spoken(transcript: list[dict], spoken: list[str]) -> list[dict]:
    """The transcript as the caller remembers it: their own lines as they said them, not as they were heard."""
    own = iter(spoken)
    return [{**t, "text": next(own, t["text"])} if t["role"] == "caller" else t for t in transcript]


async def run_call(scenario: Scenario, options: Optional[RunOptions] = None) -> CallRun:
    """Run one simulated text call for a scenario. Raises LaunchError if the agent cannot run."""
    opts = options or RunOptions()
    scenario = scenario.resolved()
    run_id = opts.run_id or new_run_id()
    agent_id = opts.agent_id or scenario.agent
    max_turns = opts.max_turns or scenario.max_turns

    body: dict[str, Any] = {"agent_id": agent_id}
    if opts.version is not None:
        body["version"] = opts.version
    if scenario.record_id:
        body["record_id"] = scenario.record_id
    session = TextCallSession(
        body,
        config=opts.config,
        source="test" if opts.meta.get("on_draft") else "simulated",
        scenario_id=scenario.id,
        model=opts.model,
        meta={
            "run_id": run_id,
            "harness": "text",
            "caller_model": opts.caller_model,
            "record_id": scenario.record_id,
            **opts.meta,
        },
        dataset=opts.dataset,
        grace_s=opts.grace_s,
        settle_timeout_s=opts.settle_timeout_s,
    )
    session.prepare()  # LaunchError: refused, nothing recorded
    recorder = session.recorder
    tracker = session.tracker

    result = CallRun(
        scenario=scenario.id,
        agent_id=agent_id,
        version=recorder.version_number,
        model=session.model,
        caller_model=opts.caller_model,
        record_id=scenario.record_id,
        run_id=run_id,
    )
    sim = CallerSimulator(scenario.brief, model=opts.caller_model, temperature=opts.caller_temperature)

    async def announce() -> None:
        # The call row is created early in start(); tell the watcher before the agent's opening reply.
        while recorder.call_id is None:
            await asyncio.sleep(0.05)
        if opts.on_call_started:
            opts.on_call_started(recorder.call_id)

    async def converse() -> tuple[Optional[str], Optional[str]]:
        watcher = asyncio.create_task(announce()) if opts.on_call_started else None
        try:
            await session.start()
        finally:
            if watcher and not watcher.done():
                await asyncio.sleep(0)
                if recorder.call_id is None:
                    watcher.cancel()
        result.call_id = session.call_id
        caller_turns = 0
        after_caller_seq: Optional[int] = None
        spoken: list[str] = []
        while True:
            result.agent_turns.append({"after_caller_turn": after_caller_seq, **tracker.turn_metrics()})
            if session.done:
                return session.done_outcome, session.done_reason
            if caller_turns >= max_turns:
                return "max_turns", f"stopped after {max_turns} caller turns"
            line = await sim.next_line(_as_spoken(session.transcript(), spoken))
            if line.hang_up:
                if line.text:
                    await recorder.turn("caller", line.text)
                return "hung_up", "caller_hung_up"
            caller_turns += 1
            after_caller_seq = recorder._turn_seq + 1
            heard = opts.hear(line.text) if opts.hear else line.text
            spoken.append(line.text)
            if heard != line.text:
                result.said[after_caller_seq] = line.text
            await session.say(heard)

    outcome: Optional[str] = None
    reason: Optional[str] = None
    t0 = time.monotonic()
    try:
        outcome, reason = await asyncio.wait_for(converse(), timeout=opts.timeout_s)
    except TimeoutError as e:
        outcome, reason = "error", f"timeout: {e or 'overall timeout'}"
        await recorder.error("timeout", str(e) or f"The simulated call took longer than {opts.timeout_s}s.")
    except Exception as e:  # anything else: keep the record, mark the call as an error
        logger.exception("Simulated call failed")
        outcome, reason = "error", f"{type(e).__name__}: {e}"
        await recorder.error("harness_error", str(e))
    finally:
        await session.end(outcome, reason)

    result.call_id = session.call_id
    result.duration_s = round(time.monotonic() - t0, 3)
    result.outcome = recorder.outcome
    result.end_step = recorder.current_step
    result.end_reason = reason
    result.path = list(recorder.path)
    result.collected = dict(recorder.collected)
    result.side_effects = list(recorder.side_effects)
    result.events = list(session.events)
    result.turns = [
        {"seq": e["turn_seq"], "role": e["role"], "text": e["text"], "step": e.get("step"), "at": e.get("at")}
        for e in session.events
        if e.get("type") == "prosper.turn"
    ]
    result.agent_usage = dict(tracker.usage)
    result.caller_usage = dict(sim.usage)
    result.errors = list(tracker.errors)
    return result
