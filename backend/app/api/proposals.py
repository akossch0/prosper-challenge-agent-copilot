# Proposals: read, edit, apply, undo, discard, test. The only place a proposal is ever applied.

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlmodel import Session

from copilot import chats, findings, gate, proposals, versions
from copilot.ops import HandOp

from ..db import get_session

router = APIRouter()


class ApplyBody(BaseModel):
    keep: bool = True  # the check it was made for goes in with it, and its callers are saved
    accept: list[str] = []  # what the engineer saw had failed or was skipped (proposals.ACCEPT_WORDS)


class EditBody(BaseModel):
    ops: list[HandOp] = Field(min_length=1)


@router.get("/agents/{agent_id}/proposals")
def list_proposals(agent_id: str, session: Session = Depends(get_session)) -> list[dict]:
    return [proposals.as_dict(session, p) for p in proposals.list_for(session, agent_id)]


@router.get("/proposals/{proposal_id}")
def get_proposal(proposal_id: str, session: Session = Depends(get_session)) -> dict:
    """With the whole changed agent, its diff against the base and its problems."""
    return proposals.as_dict(session, proposals.get(session, proposal_id), full=True)


@router.post("/proposals/{proposal_id}/edit")
async def edit(proposal_id: str, body: EditBody, session: Session = Depends(get_session)) -> dict:
    """The engineer's own edits to what it proposes. 409 while the copilot works in its chat, or once it is decided."""
    chats.refuse_while_running(proposals.get(session, proposal_id).chat_id)
    proposals.edit(session, proposal_id, body.ops)
    session.commit()
    return gate.announce(proposal_id)


@router.post("/proposals/{proposal_id}/apply")
async def apply(proposal_id: str, body: Optional[ApplyBody] = None, session: Session = Depends(get_session)) -> dict:
    body = body or ApplyBody()
    if "calls_stopped" in body.accept:  # applying while they run ends them
        gate.stop(proposal_id)
    row, put, applied = proposals.apply(session, proposal_id, keep=body.keep, accept=body.accept)
    findings.on_applied(session, applied)
    session.commit()
    out = {
        "proposal": proposals.as_dict(session, row),
        **versions.as_dict(session, put),
        "applied": [p.id for p in applied],
    }
    for one in applied:
        gate.announce(one.id)
    gate.draft_changed(put.draft, "apply", proposal_id)
    return out


@router.post("/proposals/{proposal_id}/undo")
async def undo(proposal_id: str, session: Session = Depends(get_session)) -> dict:
    """Put back the draft from before it. 409 not_ready once there is a newer version."""
    row, put = proposals.undo(session, proposal_id)
    session.commit()
    gate.draft_changed(put.draft, "restore", proposal_id)
    return {"proposal": proposals.as_dict(session, row), **versions.as_dict(session, put), "applied": []}


@router.post("/proposals/{proposal_id}/discard")
async def discard(proposal_id: str, session: Session = Depends(get_session)) -> dict:
    gate.stop(proposal_id)
    proposals.discard(session, proposal_id)
    session.commit()
    return gate.announce(proposal_id)


@router.post("/proposals/{proposal_id}/test", status_code=202)
async def test(proposal_id: str) -> dict:
    """Have the simulated callers call, on the change on the current draft. `estimate` said what that takes."""
    gate.start(proposal_id)
    return gate.shown(proposal_id)


@router.post("/proposals/{proposal_id}/test/stop", status_code=202)
async def stop_test(proposal_id: str) -> dict:
    gate.stop(proposal_id)
    return gate.shown(proposal_id)
