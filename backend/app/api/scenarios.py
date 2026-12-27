# Scenarios and batch runs.

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, ValidationError
from sqlmodel import Session

from harness.batch import plan_batch, start_batch
from harness.scenarios import Expect, Scenario, ScenarioError
from mocks.dataset import get_record

from .. import store
from ..db import get_session
from .common import VersionNumber, shape_error

router = APIRouter()


class ScenarioBody(BaseModel):
    id: Optional[str] = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")  # POST only; default: a new id
    name: str
    brief: str
    record_id: Optional[str] = None
    max_turns: int = 12
    expect: dict[str, Any] = {}
    meta: dict[str, Any] = {}


class BatchBody(BaseModel):
    scenario_ids: list[str]
    versions: Optional[list[VersionNumber]] = None  # default: each scenario's agent's latest version
    draft: bool = False  # on the drafts as they are, instead of versions
    model: Optional[str] = None  # agent model override


class ScenarioRunBody(BaseModel):
    version: Optional[VersionNumber] = None
    draft: bool = False
    model: Optional[str] = None


def _scenario_data(body: ScenarioBody) -> dict:
    """Check a scenario body (expect shape, record exists, the whole harness spec). 422 on a problem."""
    try:
        expect = Expect.model_validate(body.expect).model_dump(exclude_defaults=True)
    except ValidationError as e:
        raise shape_error(e) from None
    if body.record_id and get_record(body.record_id) is None:
        raise HTTPException(status_code=422, detail=f"record {body.record_id} does not exist")
    if not body.name.strip() or not body.brief.strip():
        raise HTTPException(status_code=422, detail="name and brief must not be empty")
    if body.max_turns < 1:
        raise HTTPException(status_code=422, detail="max_turns must be at least 1")
    data = {
        "name": body.name.strip(),
        "brief": body.brief,
        "record_id": body.record_id,
        "max_turns": body.max_turns,
        "expect": expect,
        "meta": body.meta,
    }
    # What the harness will load (store.scenario_spec shape); a value it would refuse at
    # run time (meta.description not a string, ...) is refused here instead.
    # resolved() fills {{record.*}} placeholders as a run would: one the record cannot
    # fill (no record_id, or a key the record lacks) is refused now, not at run time.
    try:
        Scenario.model_validate(
            {"id": "check", "agent": "check", "description": (body.meta or {}).get("description"), **data}
        ).resolved()
    except ValidationError as e:
        raise shape_error(e) from None
    except ScenarioError as e:
        raise HTTPException(status_code=422, detail=str(e).replace("Scenario check", "The scenario")) from None
    return data


def _start_batch(scenario_ids: list[str], versions: Optional[list[int]], model: Optional[str], draft: bool) -> dict:
    batch_id = plan_batch(scenario_ids, versions, model, draft=draft)
    start_batch(batch_id)
    return {"batch_id": batch_id}


@router.get("/agents/{agent_id}/scenarios")
def list_scenarios(agent_id: str, session: Session = Depends(get_session)) -> list[dict]:
    """The agent's scenarios, each with its last finished run (or null)."""
    rows = store.list_scenarios(session, agent_id)
    return [store.scenario_dict(r, last_result=store.last_result(session, r)) for r in rows]


@router.post("/agents/{agent_id}/scenarios", status_code=201)
def create_scenario(agent_id: str, body: ScenarioBody, session: Session = Depends(get_session)) -> dict:
    data = _scenario_data(body)
    try:
        row = store.create_scenario(session, agent_id, data, scenario_id=body.id)
    except ValueError as e:  # id taken
        raise HTTPException(status_code=409, detail=str(e)) from None
    session.commit()
    return store.scenario_dict(row, last_result=None)


@router.get("/scenarios/{scenario_id}")
def get_scenario(scenario_id: str, session: Session = Depends(get_session)) -> dict:
    row = store.get_scenario(session, scenario_id)
    return store.scenario_dict(row, last_result=store.last_result(session, row))


@router.put("/scenarios/{scenario_id}")
def update_scenario(scenario_id: str, body: ScenarioBody, session: Session = Depends(get_session)) -> dict:
    data = _scenario_data(body)
    row = store.update_scenario(session, scenario_id, data)
    session.commit()
    return store.scenario_dict(row, last_result=store.last_result(session, row))


@router.delete("/scenarios/{scenario_id}", status_code=204)
def delete_scenario(scenario_id: str, session: Session = Depends(get_session)) -> Response:
    store.delete_scenario(session, scenario_id)
    session.commit()
    return Response(status_code=204)


@router.post("/scenarios/{scenario_id}/runs", status_code=202)
async def run_scenario(scenario_id: str, body: Optional[ScenarioRunBody] = None) -> dict:
    """Run one scenario in text mode: a one-item batch. Poll GET /api/batch-runs/{batch_id}."""
    body = body or ScenarioRunBody()
    return _start_batch([scenario_id], [body.version] if body.version is not None else None, body.model, body.draft)


@router.post("/batch-runs", status_code=202)
async def create_batch_run(body: BatchBody) -> dict:
    """Run scenarios x versions in the background, MAX_PARALLEL at a time."""
    return _start_batch(body.scenario_ids, body.versions, body.model, body.draft)


@router.get("/batch-runs/{batch_id}")
def get_batch_run(batch_id: str, session: Session = Depends(get_session)) -> dict:
    return store.batch_dict(store.get_batch(session, batch_id))
