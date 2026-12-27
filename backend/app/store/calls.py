# Calls with their turns and events.

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import func, or_
from sqlmodel import Session, select

from ..db import iso, utcnow
from ..models import Call, Event, Turn, new_id
from .agents import get_agent, get_version
from .config import NotFound, canonical, get_snapshot


def create_call(
    session: Session,
    *,
    agent_id: Optional[str],
    version_number: Optional[int],
    source: str = "test",
    inputs: Optional[dict] = None,
    model: Optional[str] = None,
    persona: Optional[str] = None,
    meta: Optional[dict] = None,
    call_id: Optional[str] = None,
) -> Call:
    call = Call(
        id=call_id or new_id(),
        agent_id=agent_id,
        version_number=version_number,
        source=source,
        inputs=dict(inputs or {}),
        model=model,
        persona=persona,
        meta=dict(meta or {}),
    )
    session.add(call)
    session.flush()
    return call


def get_call(session: Session, call_id: str) -> Call:
    call = session.get(Call, call_id)
    if call is None:
        raise NotFound(f"call {call_id} not found")
    return call


def add_turn(session: Session, call_id: str, *, seq: int, role: str, text: str, step: Optional[str]) -> Turn:
    turn = Turn(call_id=call_id, seq=seq, role=role, text=text, step=step)
    session.add(turn)
    session.flush()
    return turn


def add_event(session: Session, call_id: str, *, seq: int, type: str, step: Optional[str], data: dict) -> Event:
    ev = Event(call_id=call_id, seq=seq, type=type, step=step, data=dict(data))
    session.add(ev)
    session.flush()
    return ev


def finish_call(
    session: Session,
    call_id: str,
    *,
    outcome: str,
    end_step: Optional[str],
    collected: Optional[dict] = None,
    meta: Optional[dict] = None,
) -> Call:
    call = get_call(session, call_id)
    call.ended_at = utcnow()
    call.duration_s = round((call.ended_at - call.started_at).total_seconds(), 3)
    call.outcome = outcome
    call.end_step = end_step
    call.collected = dict(collected or {})
    if meta:
        call.meta = {**(call.meta or {}), **meta}
    session.add(call)
    session.flush()
    return call


def on_draft(call: Call) -> bool:
    """A test call somebody made on the draft as it was, and not on a version."""
    return call.version_number is None and bool((call.meta or {}).get("on_draft"))


def call_dict(call: Call) -> dict:
    return {
        "id": call.id,
        "agent_id": call.agent_id,
        "version_number": call.version_number,
        "on_draft": on_draft(call),
        "source": call.source,
        "inputs": call.inputs,
        "model": call.model,
        "started_at": iso(call.started_at),
        "ended_at": iso(call.ended_at),
        "duration_s": call.duration_s,
        "outcome": call.outcome,
        "end_step": call.end_step,
        "collected": call.collected,
        "persona": call.persona,
        # A scenario run (simulated call) carries its scenario id and verdict.
        "scenario_id": call.persona if call.source == "simulated" or on_draft(call) else None,
        "passed": ((call.meta or {}).get("verdict") or {}).get("passed"),
        "meta": call.meta,
    }


def turn_dict(turn: Turn) -> dict:
    return {"seq": turn.seq, "role": turn.role, "text": turn.text, "step": turn.step, "at": iso(turn.at)}


def event_dict(ev: Event) -> dict:
    return {"seq": ev.seq, "type": ev.type, "step": ev.step, "data": ev.data, "at": iso(ev.at)}


def list_calls(session: Session, agent_id: str, *, unsaved: bool = False) -> list[dict]:
    """The agent's calls, newest first, with the test calls on its draft. Calls on an unsaved change (proposals and
    their simulations, dozens at a time) are left out unless asked for."""
    get_agent(session, agent_id)
    query = select(Call).where(Call.agent_id == agent_id)
    if not unsaved:
        query = query.where(or_(Call.version_number.is_not(None), Call.meta["on_draft"].as_boolean().is_(True)))
    calls = session.exec(query.order_by(Call.started_at.desc())).all()
    counts = dict(
        session.exec(
            select(Turn.call_id, func.count())
            .join(Call, Call.id == Turn.call_id)
            .where(Call.agent_id == agent_id)
            .group_by(Turn.call_id)
        ).all()
    )
    return [{**call_dict(c), "turn_count": counts.get(c.id, 0)} for c in calls]


def call_turns(session: Session, call_id: str) -> list[Turn]:
    return list(session.exec(select(Turn).where(Turn.call_id == call_id).order_by(Turn.seq)).all())


def call_events(session: Session, call_id: str) -> list[Event]:
    return list(session.exec(select(Event).where(Event.call_id == call_id).order_by(Event.seq)).all())


def call_detail(session: Session, call_id: str) -> dict[str, Any]:
    """`config`: the agent it ran on, for a call that ran on no version."""
    call = get_call(session, call_id)
    key = (call.meta or {}).get("config_hash") if call.version_number is None else None
    return {
        "call": call_dict(call),
        "config": canonical(get_snapshot(session, key)) if key else None,
        "side_effects": (call.meta or {}).get("side_effects", []),
        "turns": [turn_dict(t) for t in call_turns(session, call_id)],
        "events": [event_dict(e) for e in call_events(session, call_id)],
    }


def call_config(session: Session, call: Call) -> dict:
    """The agent a call ran on: its version, or the unsaved config it was started with."""
    if call.version_number is not None:
        return get_version(session, call.agent_id, call.version_number).config
    return get_snapshot(session, (call.meta or {}).get("config_hash", ""))
