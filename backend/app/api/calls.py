# Stored calls: the list and one call with its turns and events.

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlmodel import Session

from .. import store
from ..db import get_session

router = APIRouter()


@router.get("/agents/{agent_id}/calls")
def list_calls(agent_id: str, unsaved: bool = False, session: Session = Depends(get_session)) -> list[dict]:
    """Those on versions and on the draft. `?unsaved=1` adds the calls on proposed changes."""
    return store.list_calls(session, agent_id, unsaved=unsaved)


@router.get("/calls/{call_id}")
def get_call(call_id: str, session: Session = Depends(get_session)) -> dict:
    return store.call_detail(session, call_id)
