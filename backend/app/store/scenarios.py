# Scenarios and their last result.

from __future__ import annotations

from copy import deepcopy
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import Session, select

from ..db import iso, utcnow
from ..models import Call, Scenario, new_id
from .agents import get_agent
from .config import NotFound

SCENARIO_FIELDS = ("name", "brief", "record_id", "max_turns", "expect", "meta")


def get_scenario(session: Session, scenario_id: str) -> Scenario:
    row = session.get(Scenario, scenario_id)
    if row is None:
        raise NotFound(f"scenario {scenario_id} not found")
    return row


def list_scenarios(session: Session, agent_id: Optional[str] = None) -> list[Scenario]:
    q = select(Scenario).order_by(Scenario.agent_id, Scenario.id)
    if agent_id is not None:
        get_agent(session, agent_id)
        q = q.where(Scenario.agent_id == agent_id)
    return list(session.exec(q).all())


def create_scenario(session: Session, agent_id: str, data: dict, *, scenario_id: Optional[str] = None) -> Scenario:
    get_agent(session, agent_id)
    sid = scenario_id or new_id()
    if session.get(Scenario, sid) is not None:
        raise ValueError(f"scenario {sid} already exists")
    # Ids name evidence files: on a case-insensitive filesystem 'trial' and 'Trial' would
    # write the same file, so ids must differ by more than case.
    clash = session.exec(select(Scenario.id).where(func.lower(Scenario.id) == sid.lower())).first()
    if clash is not None:
        raise ValueError(f"scenario {clash} already exists (ids must differ by more than case)")
    row = Scenario(id=sid, agent_id=agent_id, **{k: data[k] for k in SCENARIO_FIELDS if k in data})
    session.add(row)
    session.flush()
    return row


def copy_scenarios(session: Session, from_agent_id: str, to_agent_id: str) -> int:
    """Give an agent its own copies of another's scenarios, in the same order. Results stay behind. Returns how many."""
    rows = list_scenarios(session, from_agent_id)
    for i, row in enumerate(rows):
        data = {k: deepcopy(getattr(row, k)) for k in SCENARIO_FIELDS}
        create_scenario(session, to_agent_id, data, scenario_id=f"{to_agent_id}_{i:03d}")  # lists sort by id
    return len(rows)


def update_scenario(session: Session, scenario_id: str, data: dict) -> Scenario:
    row = get_scenario(session, scenario_id)
    for k in SCENARIO_FIELDS:
        if k in data:
            setattr(row, k, data[k])
            if isinstance(data[k], (dict, list)):
                flag_modified(row, k)  # JSON: True == 1 would skip the write
    row.updated_at = utcnow()
    session.add(row)
    session.flush()
    return row


def delete_scenario(session: Session, scenario_id: str) -> None:
    session.delete(get_scenario(session, scenario_id))
    session.flush()


def scenario_spec(row: Scenario) -> dict:
    """The harness shape (harness.scenarios.Scenario, same as a scenario file)."""
    return {
        "id": row.id,
        "agent": row.agent_id,
        "name": row.name,
        "brief": row.brief,
        "record_id": row.record_id,
        "max_turns": row.max_turns,
        "description": (row.meta or {}).get("description"),
        "expect": row.expect or {},
        "meta": row.meta or {},
    }


def scenario_dict(row: Scenario, *, last_result: Any = False) -> dict:
    out = {
        "id": row.id,
        "agent_id": row.agent_id,
        "name": row.name,
        "description": (row.meta or {}).get("description"),
        "brief": row.brief,
        "record_id": row.record_id,
        "max_turns": row.max_turns,
        "expect": row.expect or {},
        "meta": row.meta or {},
        "created_at": iso(row.created_at),
        "updated_at": iso(row.updated_at),
    }
    if last_result is not False:
        out["last_result"] = last_result
    return out


def last_result(session: Session, scenario: Scenario) -> Optional[dict]:
    """The latest finished run of a scenario: a simulated call with persona = scenario id, on
    the scenario's agent, started after the scenario was created (deleting a scenario keeps
    its calls, so a new scenario reusing the id must not inherit them)."""
    call = session.exec(
        select(Call)
        .where(
            Call.persona == scenario.id,
            Call.agent_id == scenario.agent_id,
            Call.started_at >= scenario.created_at,
            Call.outcome.is_not(None),
        )
        .order_by(Call.ended_at.desc())
        .limit(1)
    ).first()
    if call is None:
        return None
    verdict = (call.meta or {}).get("verdict") or {}
    return {
        "passed": verdict.get("passed"),
        "version": call.version_number,
        "call_id": call.id,
        "outcome": call.outcome,
        "end_step": call.end_step,
        "at": iso(call.ended_at or call.started_at),
        "failed_check": verdict.get("failed_check"),
    }
