# Guideline lines with their checks, and what the copilot works from: raw notes and seeds.

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ValidationError
from sqlmodel import Session

from agent_builder.schema import AgentConfig, Rule
from copilot import callers, chats
from harness.seeds import SeedSpec
from mocks.dataset import get_record

from .. import rule_checks, store
from ..db import get_session
from .common import shape_error, version_ref

router = APIRouter()


class RuleBody(BaseModel):
    rule: Rule
    ref: str = "draft"


class CheckBody(BaseModel):
    model: Optional[str] = None


class SeedRunBody(BaseModel):
    seed_ids: Optional[list[str]] = None  # default: everybody
    draft: bool = False  # true lists their calls on the draft with the others
    proposal_id: Optional[str] = None  # they call this open change, not the draft


class NoteBody(BaseModel):
    title: str = ""
    text: str


@router.get("/agents/{agent_id}/guidelines")
def list_guidelines(agent_id: str, ref: str = Query("draft"), session: Session = Depends(get_session)) -> dict:
    """Every guideline line with its checks: the graph result, what the stored calls show, and both in a sentence.
    `chat_id`: where the copilot checked it by reading calls, or null."""
    in_chats = chats.of_guidelines(session, agent_id)
    lines = rule_checks.guideline_lines(session, agent_id, version_ref(ref))
    return {
        "ref": ref,
        "revision": store.get_draft(session, agent_id).revision,
        "lines": [{**line, "chat_id": in_chats.get(line["id"])} for line in lines],
    }


@router.post("/agents/{agent_id}/guidelines/{guideline_id}/check", status_code=202)
async def check_guideline(agent_id: str, guideline_id: str, body: Optional[CheckBody] = None) -> dict:
    """Have the copilot read calls and judge them, also on what code can't see. It works in a chat."""
    return chats.check_guideline(agent_id, guideline_id, model=body.model if body else None)


@router.post("/agents/{agent_id}/rules/check")
def check_rule(agent_id: str, body: RuleBody, session: Session = Depends(get_session)) -> dict:
    """The same for one rule that isn't saved."""
    config = AgentConfig.from_dict(store.config_at(session, agent_id, version_ref(body.ref)))
    rule = body.rule if body.rule.id else body.rule.model_copy(update={"id": "unsaved"})
    return rule_checks.results(session, agent_id, config, [rule])[0]


# ---- raw notes ------------------------------------------------------------------------


@router.get("/agents/{agent_id}/notes")
def list_notes(agent_id: str, session: Session = Depends(get_session)) -> list[dict]:
    return [store.note_dict(n, with_text=False) for n in store.list_notes(session, agent_id)]


@router.post("/agents/{agent_id}/notes", status_code=201)
def add_note(agent_id: str, body: NoteBody, session: Session = Depends(get_session)) -> dict:
    if not body.text.strip():
        raise HTTPException(status_code=422, detail="text must not be empty")
    note = store.add_note(session, agent_id, title=body.title.strip() or "Note", text=body.text)
    session.commit()
    return store.note_dict(note)


@router.get("/notes/{note_id}")
def get_note(note_id: str, session: Session = Depends(get_session)) -> dict:
    return store.note_dict(store.get_note(session, note_id))


# ---- seeds ----------------------------------------------------------------------------


@router.get("/agents/{agent_id}/seeds")
def list_seeds(agent_id: str, proposal_id: Optional[str] = None, session: Session = Depends(get_session)) -> list[dict]:
    """`?proposal_id=`: also those written for that change, each with their latest call to it."""
    return callers.list_for(session, agent_id, proposal_id)


@router.post("/agents/{agent_id}/seed-runs", status_code=202)
async def run_seeds(agent_id: str, body: Optional[SeedRunBody] = None) -> list[dict]:
    """Have the saved callers call the draft or a proposed change, once each. Watch `seed.updated`."""
    body = body or SeedRunBody()
    return callers.run(agent_id, body.seed_ids, listed=body.draft, proposal_id=body.proposal_id)


@router.post("/agents/{agent_id}/seeds", status_code=201)
def create_seed(agent_id: str, body: dict[str, Any], session: Session = Depends(get_session)) -> dict:
    try:
        spec = SeedSpec.model_validate(body)
    except ValidationError as e:
        raise shape_error(e) from None
    problem = seed_problem(session, agent_id, spec)
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    seed = store.create_seed(session, agent_id, spec.model_dump())
    session.commit()
    return callers.as_dict(session, seed)


@router.delete("/seeds/{seed_id}", status_code=204)
def delete_seed(seed_id: str, session: Session = Depends(get_session)) -> Response:
    store.delete_seed(session, seed_id)
    session.commit()
    return Response(status_code=204)


def seed_problem(session: Session, agent_id: str, spec: SeedSpec) -> Optional[str]:
    """What the shape check cannot see: a record or an end step that isn't there."""
    if spec.record_id and get_record(spec.record_id) is None:
        return f"record {spec.record_id} does not exist"
    config = AgentConfig.from_dict(store.config_at(session, agent_id, "draft"))
    for step_id in spec.expect.end_steps:
        node = config.node_by_id(step_id)
        if node is None or not node.end:
            return f"'{step_id}' is not the id of an end step"
    return None
