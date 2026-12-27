# Findings: check the stored calls against the guidelines, read what broke, have the copilot look into one.

from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlmodel import Session

from copilot import chats, findings, stream

from ..db import get_session

router = APIRouter()


class InvestigateBody(BaseModel):
    model: Optional[str] = None


class StatusBody(BaseModel):
    status: Literal["open", "resolved", "dismissed"]


@router.get("/agents/{agent_id}/findings")
def list_findings(agent_id: str, session: Session = Depends(get_session)) -> dict:
    return findings.page(session, agent_id)


@router.post("/agents/{agent_id}/findings/run")
def check_calls(agent_id: str, session: Session = Depends(get_session)) -> dict:
    """Under a second for 200 calls, so the answer is the new page."""
    findings.check_calls(session, agent_id)
    session.commit()
    stream.publish(agent_id, "findings.changed")
    return findings.page(session, agent_id)


@router.post("/findings/{finding_id}/investigate", status_code=202)
async def investigate(finding_id: str, body: Optional[InvestigateBody] = None) -> dict:
    """Open a chat on it, or ask again in the one it has. It works while the user does other things."""
    return chats.investigate(finding_id, model=body.model if body else None)


@router.patch("/findings/{finding_id}")
def set_status(finding_id: str, body: StatusBody, session: Session = Depends(get_session)) -> dict:
    row = findings.set_status(session, finding_id, body.status)
    session.commit()
    out = findings.as_dict(session, row)
    stream.publish(row.agent_id, "finding.updated", chat_id=row.chat_id, finding=out)
    return out
