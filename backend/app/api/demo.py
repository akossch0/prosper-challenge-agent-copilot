# The demo menu: the clinic scheduler as it starts, and an agent the copilot has built already (app/demo.py).

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session

from copilot import chats, gate, proposals

from .. import demo, store, tasks
from ..db import get_session
from ..models import Agent

router = APIRouter()


async def _quiet(session: Session) -> None:
    """Nothing is at work on the agent any more. Refused while a call is on."""
    if tasks.holds_on(demo.AGENT_ID):
        raise HTTPException(status_code=409, detail="A call is running on this agent. End it first.")
    if tasks.running("callers"):
        raise HTTPException(status_code=409, detail="Test callers are still calling. Wait for them to finish.")
    await chats.close_all(demo.AGENT_ID)
    if session.get(Agent, demo.AGENT_ID) is not None:
        for p in proposals.list_for(session, demo.AGENT_ID):
            gate.stop(p.id)
        session.expire_all()


@router.post("/demo/start-over")
async def start_over(session: Session = Depends(get_session)) -> dict:
    await _quiet(session)
    demo.start_over(session)
    session.commit()
    gate.draft_changed(store.get_draft(session, demo.AGENT_ID), "restore")
    return {"agent_id": demo.AGENT_ID}


@router.get("/demo/in-use")
def in_use(session: Session = Depends(get_session)) -> dict:
    """Whether starting over would delete something of the user's."""
    return {"in_use": demo.in_use(session)}


@router.post("/demo/finished-fix")
async def finished_fix(session: Session = Depends(get_session)) -> dict:
    await _quiet(session)
    out = demo.finished_fix(session)
    session.commit()
    gate.draft_changed(store.get_draft(session, demo.AGENT_ID), "restore")
    return out


@router.post("/demo/finished-build")
def finished_build(session: Session = Depends(get_session)) -> dict:
    out = demo.finished_build(session)
    session.commit()
    return out
