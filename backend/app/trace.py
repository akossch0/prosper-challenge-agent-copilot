#
# One shape for a call, live or stored. A call message is flat:
#
#   {"type": "prosper.<event>", "call_id", "seq", "at", "step", **payload}
#
# The recorder emits it (UI, harness); an Event row keeps the payload under `data`.
# `load_trace` turns a stored call back into flat messages, in the shape the harness's
# assertions and provenance check read, so one checker grades live and stored calls alike.
#

from __future__ import annotations

from typing import Any, Optional

from sqlmodel import Session

from . import store
from .db import iso
from .models import Event

EVENT_PREFIX = "prosper."


def message(
    type_: str, payload: dict, *, call_id: Optional[str], seq: Optional[int], at: Any, step: Optional[str]
) -> dict:
    return {"type": EVENT_PREFIX + type_, "call_id": call_id, "seq": seq, "at": iso(at), "step": step, **payload}


def from_event(ev: Event) -> dict:
    """A stored event as the message it was emitted as."""
    return message(ev.type, ev.data or {}, call_id=ev.call_id, seq=ev.seq, at=ev.at, step=ev.step)


def load_trace(session: Session, call_id: str) -> dict:
    """A stored call as {path, collected, outcome, end_step, side_effects, turns, events, errors}
    (harness.runner.CallRun.as_call()). Raises store.NotFound."""
    call = store.get_call(session, call_id)
    events = [from_event(e) for e in store.call_events(session, call_id)]
    return {
        "path": [e["step"] for e in events if e["type"] == EVENT_PREFIX + "step_entered"],
        "collected": dict(call.collected or {}),
        "outcome": call.outcome,
        "end_step": call.end_step,
        "side_effects": list((call.meta or {}).get("side_effects", [])),
        "turns": [store.turn_dict(t) for t in store.call_turns(session, call_id)],
        "events": events,
        # A service warning (fatal: False) is recorded but did not stop the call.
        "errors": [
            e.get("message", "") for e in events if e["type"] == EVENT_PREFIX + "error" and e.get("fatal", True)
        ],
    }
