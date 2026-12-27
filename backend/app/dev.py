#
# DEV=1 maintenance routes. Every route answers 404 unless the
# DEV environment variable is "1" at request time.
#
#   POST /api/dev/reset               drop all tables, seed the three baselines
#   GET  /api/dev/calls/{id}/trace    call, turns, events and the final flow state
#

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session

from . import settings, store
from .db import get_session
from .seed import reset_and_seed


def require_dev() -> None:
    if not settings.dev():
        raise HTTPException(status_code=404, detail="Not Found")


router = APIRouter(prefix="/api/dev", dependencies=[Depends(require_dev)])


@router.post("/reset")
def reset() -> dict:
    ids = reset_and_seed()
    return {"ok": True, "agents": ids}


@router.get("/calls/{call_id}/trace")
def trace(call_id: str, session: Session = Depends(get_session)) -> dict:
    detail = store.call_detail(session, call_id)
    call = detail["call"]
    meta = call.get("meta") or {}
    detail["flow_state"] = meta.get("flow_state", call.get("collected") or {})
    detail["path"] = meta.get("path", [])
    return detail
