# Typed text calls: start, send a line, end.

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import text_calls

router = APIRouter()


class TextCallBody(BaseModel):
    # Loosely typed on purpose: resolve_launch refuses bad values with the documented
    # {detail: {code, message}} (bad_request, unknown_version, ...), not a pydantic list.
    version: Any = None
    inputs: Any = None
    record_id: Any = None
    draft: Any = None  # true: talk to the draft as it is, which makes no version
    proposal_id: Any = None  # talk to a proposed change instead of a saved version


class MessageBody(BaseModel):
    text: str


@router.post("/agents/{agent_id}/text-calls")
async def start_text_call(agent_id: str, body: Optional[TextCallBody] = None) -> dict:
    """Start a typed text call; returns the agent's opening. Refused start: 422 {code, message, ...}."""
    body = body or TextCallBody()
    start = {"agent_id": agent_id, **body.model_dump(exclude_none=True)}
    return await text_calls.start(start)


@router.post("/text-calls/{call_id}/messages")
async def text_call_message(call_id: str, body: MessageBody) -> dict:
    if not body.text.strip():
        raise HTTPException(status_code=422, detail="text must not be empty")
    return await text_calls.send(call_id, body.text)


@router.post("/text-calls/{call_id}/end")
async def text_call_end(call_id: str) -> dict:
    return await text_calls.end(call_id)
