#
# Text calls from the UI: a person types the caller's lines.
#
# Each call is a app.text_session.TextCallSession (the same engine the harness drives with
# an LLM caller) kept in this process, keyed by call id. Source "test", Call.meta.mode
# "text". A session ends when the agent reaches an end step, when the UI ends it, or
# after settings.text_idle_s() without a message (reason "idle_timeout").
#
#   out = await start({"agent_id", "version"? | "draft"?, "inputs"?, "record_id"?})   # LaunchError if refused
#   out = await send(call_id, "text")
#   out = await end(call_id)
#   out = {call_id, agent_turns: [{turn_seq, text, step}], events: [...], ended, outcome}
#
# `events` are the same message objects the voice UI gets as RTVI server messages.
#

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Optional

from loguru import logger

from . import tasks
from .settings import text_idle_s
from .text_session import TextCallSession


class NotLive(LookupError):
    """No live text call with that id (never existed, or already ended)."""


@dataclass
class _Live:
    session: TextCallSession
    hold: tasks.Hold
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    watchdog: Optional[asyncio.Task] = None


_live: dict[str, _Live] = {}


def _merge(a: dict, b: dict) -> dict:
    """Two since() results as one: b happened after a."""
    return {
        "call_id": b["call_id"] or a["call_id"],
        "agent_turns": a["agent_turns"] + b["agent_turns"],
        "events": a["events"] + b["events"],
        "ended": b["ended"],
        "outcome": b["outcome"],
    }


def _drop(call_id: str) -> Optional[_Live]:
    """The call is over: forget it and let go of its agent."""
    live = _live.pop(call_id, None)
    if live is not None:
        tasks.release(live.hold)
    return live


async def _finish_if_done(call_id: str, out: dict) -> dict:
    live = _live.get(call_id)
    if live is None or not live.session.done:
        return out
    _drop(call_id)
    if live.watchdog and live.watchdog is not asyncio.current_task():
        live.watchdog.cancel()
    return _merge(out, await live.session.end())


async def _watch(call_id: str) -> None:
    idle_s = text_idle_s()
    while call_id in _live:
        await asyncio.sleep(min(30.0, idle_s))
        live = _live.get(call_id)
        if live is None:
            return
        if not live.lock.locked() and time.monotonic() - live.session.last_used > idle_s:
            logger.info(f"Text call {call_id} idle for {idle_s:.0f}s; ending it")
            _drop(call_id)
            await live.session.end(reason="idle_timeout")
            return


async def start(body: dict) -> dict:
    """Start a text call. Raises app.launch.LaunchError for a refused start (nothing written)."""
    session = TextCallSession(body, source="test", meta={"mode": "text"})
    session.prepare()
    # Held from here: a call still opening (row written, first reply pending) is live too.
    hold = tasks.hold_agent(session.recorder.agent_id, "text", session.recorder)
    try:
        out = await session.start()
    except Exception as e:
        tasks.release(hold)
        logger.exception("Text call failed to start")
        await session.end("error", reason=f"{type(e).__name__}: {e}")
        raise
    live = _Live(session=session, hold=hold)
    _live[session.call_id] = live
    live.watchdog = tasks.spawn(_watch(session.call_id), name=f"text-call-watch-{session.call_id}", kind="text-watch")
    return await _finish_if_done(session.call_id, out)


async def send(call_id: str, text: str) -> dict:
    live = _live.get(call_id)
    if live is None:
        raise NotLive(f"no live text call {call_id}")
    async with live.lock:
        out = await live.session.say(text)
    return await _finish_if_done(call_id, out)


async def end(call_id: str) -> dict:
    live = _drop(call_id)
    if live is None:
        raise NotLive(f"no live text call {call_id}")
    if live.watchdog:
        live.watchdog.cancel()
    async with live.lock:
        return await live.session.end(reason="ended_by_user")


async def close_all() -> None:
    """End every live text call (server shutdown)."""
    for call_id in list(_live):
        try:
            await end(call_id)
        except Exception as e:  # shutting down: log and go on
            logger.warning(f"Could not end text call {call_id}: {e}")
